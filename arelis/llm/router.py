from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal, Protocol

import httpx

from arelis.llm.errors import is_vram_failure
from arelis.llm.wire import same_model

log = logging.getLogger(__name__)

ModelRole = Literal["fast", "research"]

_HEAVY_ROLES: frozenset[str] = frozenset({"research"})

# Fallback when config omits router.default_keep_alive. Long enough that a
# normal session does not reload 7B between turns; still finite so idle PCs
# can reclaim VRAM overnight.
_DEFAULT_ROLE_KEEP_ALIVE = "30m"

# Retry only transient reachability failures, and only before any token has been
# yielded. Replaying a stream that already spoke would duplicate text into chat.
# An HTTP 400 for a missing model is a RuntimeError and must not retry.
_STREAM_RETRIES = 3
_STREAM_BACKOFF_S = (0.5, 1.0, 2.0)
_RETRYABLE = (httpx.ConnectError, httpx.TimeoutException)
# keep_alive=0 can return before VRAM is actually free.
_UNLOAD_WAIT_S = 20.0
# AMD/Windows can report an empty /api/ps while the driver still holds the
# previous allocation.
_VRAM_SETTLE_S = 3.0
# 14B cold TTFT on the 12GB card is ~18s when VRAM is empty. A multi-minute
# hang with model=0ms means 7B is still resident and 14B is swapping.
_HEAVY_FIRST_TOKEN_S = 90.0
_VRAM_LOCK_NOTICE = (
    "Could not load `{model}` in {seconds:.0f}s. The 12 GB card needs the "
    "previous model fully unloaded first. Say `/role fast` or try again "
    "after GPU memory drops."
)
_VRAM_STUCK_NOTICE = (
    "Could not free VRAM: {still} still resident. The 12 GB card cannot "
    "load another chat model until those are gone. Wait a few seconds and "
    "try again, or start the local model again."
)


def _ps_model_name(row: dict[str, Any]) -> str:
    return str(row.get("name") or row.get("model") or "").strip()


def _ps_size_vram(row: dict[str, Any]) -> int | None:
    """VRAM bytes for one `/api/ps` row, or None when the field is absent.

    None is not zero. Callers evict a row that did not say, which is the
    old behavior. An explicit 0 holds no VRAM and must be left alone.
    """
    if "size_vram" not in row:
        return None
    raw = row.get("size_vram")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _loaded_model_holds_no_vram(name: str, rows: list[dict[str, Any]] | None) -> bool:
    """True when `/api/ps` reports size_vram 0 for this loaded model."""
    if not rows:
        return False
    for row in rows:
        raw = _ps_model_name(row)
        if not raw or not same_model(raw, name):
            continue
        return _ps_size_vram(row) == 0
    return False


class ChatBackend(Protocol):
    """The calls ModelRouter makes. llama.cpp satisfies it."""

    guard_host_vram: bool

    def stream_chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        keep_alive: str | int | None = ...,
        options: dict[str, Any] | None = ...,
        tools: list[dict[str, Any]] | None = ...,
        think: bool | None = ...,
        reasoning_effort: str | None = ...,
    ) -> AsyncIterator[tuple[str, Any]]: ...

    async def chat_with_images(
        self,
        model: str,
        prompt: str,
        images_b64: list[str],
        *,
        keep_alive: str | int = ...,
        options: dict[str, Any] | None = ...,
        on_thinking: Callable[[str], Awaitable[None] | None] | None = ...,
        think: bool | None = ...,
    ) -> str: ...

    async def pin(
        self,
        model: str,
        *,
        keep_alive: str | int = ...,
        options: dict[str, Any] | None = ...,
    ) -> None: ...

    async def unload(self, model: str) -> None: ...

    async def close(self) -> None: ...

    async def sees_images(self, model: str) -> bool: ...

    async def running_ps(self) -> list[dict[str, Any]]: ...

    async def running_models(self) -> list[str]: ...

    async def wait_until_unloaded(
        self,
        models: list[str],
        *,
        timeout_s: float = ...,
    ) -> list[str]: ...


class ModelRouter:
    """Maps roles to chat models and keeps only one hot when switching."""

    def __init__(
        self,
        provider: ChatBackend,
        models: dict[str, str],
        *,
        keep_alive: str | int = "5m",
        default_role: ModelRole = "fast",
        default_keep_alive: str | int = _DEFAULT_ROLE_KEEP_ALIVE,
        warm_on_start: bool = True,
        rewarm_after_switch: bool = True,
        rewarm_delay_s: float = 60.0,
        sticky_hold_s: float | None = None,
        options: dict[str, Any] | None = None,
        role_num_ctx: dict[str, int] | None = None,
    ) -> None:
        self.provider = provider
        self.models = dict(models)
        self.keep_alive = keep_alive
        self.default_role: ModelRole = default_role
        self.default_keep_alive = default_keep_alive
        self.warm_on_start = warm_on_start
        self.rewarm_after_switch = rewarm_after_switch
        self.rewarm_delay_s = max(0.0, float(rewarm_delay_s))
        # H6: absorb auto/fast downgrades onto the last heavy model for this
        # window (defaults to rewarm_delay_s — same clock as delayed 7B pin).
        hold = self.rewarm_delay_s if sticky_hold_s is None else float(sticky_hold_s)
        self.sticky_hold_s = max(0.0, hold)
        # Sent with every request. num_ctx lives here and matters more than it
        # looks: a small context window, and a tool result larger
        # than it is silently dropped from the front of the prompt, so the model
        # answers about a file it never actually saw.
        self.options = dict(options or {})
        # Optional per-role overrides (e.g. research_num_ctx: 8192).
        self.role_num_ctx = {
            str(k): int(v) for k, v in (role_num_ctx or {}).items() if v
        }
        self.active_role: ModelRole | None = None
        self.active_model: str | None = None
        # True after `/role research` until 14B starts (or we recover to 7B).
        # The memory indexer must not load nomic into that gap.
        self.reserve_vram_for_heavy: bool = False
        self._rewarm_task: asyncio.Task[None] | None = None
        self._sticky_role: ModelRole | None = None
        self._sticky_until: float = 0.0
        # Set by the UI/CLI when startup warmup is scheduled. A first turn
        # that does not wait for it races the prefix seed and pays the
        # prefill twice — that is the minute-to-first-token on a cold boot.
        self._pin_gate: asyncio.Event | None = None
        self._warmup_gate: asyncio.Event | None = None
        # Agent loop binds this so a vision look paints thinking live.
        # Pin / unload stay silent — those are not thoughts.
        self.think_sink: Any | None = None

    def options_for(self, role: ModelRole) -> dict[str, Any]:
        """Base options with an optional per-role num_ctx override."""
        merged = dict(self.options)
        if role in self.role_num_ctx:
            merged["num_ctx"] = self.role_num_ctx[role]
        return merged

    def arm_warmup(self) -> None:
        """First stream must wait until mark_warmup_done (startup pin + prefill)."""
        if self._pin_gate is None:
            self._pin_gate = asyncio.Event()
        if self._warmup_gate is None:
            self._warmup_gate = asyncio.Event()

    def mark_pin_done(self) -> None:
        """Release UI startup gate once the model is pinned (prefix seed continues in bg)."""
        if self._pin_gate is not None:
            self._pin_gate.set()

    def pin_pending(self) -> bool:
        """True while startup model pinning is still in flight."""
        gate = self._pin_gate
        return gate is not None and not gate.is_set()

    def mark_warmup_done(self) -> None:
        """Release waiters. Safe to call when warmup was never armed."""
        if self._pin_gate is not None:
            self._pin_gate.set()
        if self._warmup_gate is not None:
            self._warmup_gate.set()

    def warmup_pending(self) -> bool:
        """True when a startup warmup was armed and has not finished."""
        gate = self._warmup_gate
        return gate is not None and not gate.is_set()

    async def wait_warmup(self) -> None:
        """No-op unless the UI/CLI armed a startup warmup."""
        if self._warmup_gate is not None:
            await self._warmup_gate.wait()

    def model_for(self, role: ModelRole | None = None) -> str:
        """Resolve a role to a model name.

        Falls back to the default role, then to any configured model, rather
        than raising. A missing key here used to propagate a KeyError out of the
        agent loop, which killed the turn without producing an error event and
        left the UI stuck in its busy state.
        """
        wanted = role or self.default_role
        model = self.models.get(wanted)
        if model:
            return model
        fallback = self.models.get(self.default_role)
        if fallback:
            return fallback
        if self.models:
            return next(iter(self.models.values()))
        raise RuntimeError("No models configured. Set `models:` in arelis/config/default.yaml.")

    def same_chat_weights(self, a: str, b: str) -> bool:
        """True when two roles resolve to the same model name."""
        try:
            return same_model(self.model_for(a), self.model_for(b))  # type: ignore[arg-type]
        except Exception:
            return False

    def keep_alive_for(self, role: ModelRole) -> str | int:
        """Resident TTL for this role's model after a request."""
        if role == self.default_role:
            return self.default_keep_alive
        return self.keep_alive

    def _cancel_rewarm(self) -> None:
        task = self._rewarm_task
        if task is None or task.done():
            return
        task.cancel()

    def clear_sticky(self) -> None:
        """Drop heavy-model affinity (e.g. `/role fast` or rewarm)."""
        self._sticky_role = None
        self._sticky_until = 0.0

    def sticky_active(self) -> bool:
        role = self._sticky_role
        return bool(role) and time.monotonic() < self._sticky_until

    def mark_sticky(self, role: ModelRole) -> None:
        """Remember a heavy role so auto/fast turns can stay on it (H6)."""
        if role not in _HEAVY_ROLES or self.sticky_hold_s <= 0:
            return
        self._sticky_role = role
        self._sticky_until = time.monotonic() + self.sticky_hold_s

    def apply_sticky(
        self, wanted: ModelRole, reason: str
    ) -> tuple[ModelRole, str]:
        """Absorb fast/default downgrades while a heavy model is sticky.

        File/git work stays on fast (same weights plus skills). Only the
        costly unload-to-conversation path is deferred until the hold expires.
        """
        if not self.sticky_active():
            if self._sticky_role and time.monotonic() >= self._sticky_until:
                self.clear_sticky()
            return wanted, reason
        sticky = self._sticky_role
        assert sticky is not None
        if wanted == sticky:
            return wanted, reason
        if wanted == self.default_role or wanted == "fast":
            log.info(
                "Sticky hold: keeping `%s` instead of `%s` (reason was %s)",
                sticky,
                wanted,
                reason,
            )
            return sticky, "sticky_hold"
        return wanted, reason

    async def prepare_heavy_role(self, role: ModelRole) -> None:
        """Free VRAM for research without loading the heavy model yet.

        `/role research` used to only flip `default_role` while 7B stayed
        pinned for 30m. The next 14B stream then fought 7B for 12GB and hung
        with model=0ms. Evict everything now; the first research ask loads
        14B into an empty card. Same-tag overlays (fast == research) skip this.
        """
        if role not in _HEAVY_ROLES:
            return
        if self.same_chat_weights("fast", role):
            self.active_role = role
            return
        self._cancel_rewarm()
        self.reserve_vram_for_heavy = True
        await self._evict_others(keep=None)
        self.active_role = role
        self.active_model = None

    async def _ps_rows(self) -> list[dict[str, Any]] | None:
        """`/api/ps` model objects, or None when this provider cannot give them.

        A failed read is logged and returns None. Eviction then uses names
        only, which have no size_vram, so a missing field still unloads.
        """
        ps_fn = getattr(self.provider, "running_ps", None)
        if not callable(ps_fn):
            return None
        try:
            raw = await ps_fn()
        except Exception as exc:
            log.warning("Could not read resident models: %s", exc)
            return None
        if not isinstance(raw, list):
            return None
        return [item for item in raw if isinstance(item, dict)]

    async def _loaded_names(self, rows: list[dict[str, Any]] | None) -> list[str]:
        if rows is not None:
            return [name for name in (_ps_model_name(row) for row in rows) if name]
        running_fn = getattr(self.provider, "running_models", None)
        if not callable(running_fn):
            return []
        try:
            found = await running_fn() or []
        except Exception as exc:
            log.warning("Could not list running models: %s", exc)
            return []
        names: list[str] = []
        for name in found:
            raw = str(name or "").strip()
            if raw:
                names.append(raw)
        return names

    def _should_evict(
        self,
        name: str,
        rows: list[dict[str, Any]] | None,
        keep: str | None,
    ) -> bool:
        if keep and same_model(name, keep):
            return False
        # size_vram 0 is resident in system RAM. Unload would not free the
        # card, and waiting for it to leave /api/ps reports VRAM stuck.
        if _loaded_model_holds_no_vram(name, rows):
            return False
        return True

    async def _evict_others(self, *, keep: str | None) -> None:
        """Unload every resident model except `keep`, then wait for /api/ps.

        A loaded model whose `/api/ps` size_vram is 0 holds no VRAM, so it
        stays. A row with no size_vram is evicted, same as before.
        """
        rows = await self._ps_rows()
        loaded = await self._loaded_names(rows)
        names: set[str] = set()
        if self.active_model and self._should_evict(self.active_model, rows, keep):
            names.add(self.active_model)
        for raw in loaded:
            if self._should_evict(raw, rows, keep):
                names.add(raw)
        for name in names:
            try:
                await self.provider.unload(name)
            except Exception as exc:
                log.warning("Unload of %s failed: %s", name, exc)
        wait_fn = getattr(self.provider, "wait_until_unloaded", None)
        if callable(wait_fn) and names:
            still = await wait_fn(list(names), timeout_s=_UNLOAD_WAIT_S)
            if still:
                raise RuntimeError(
                    _VRAM_STUCK_NOTICE.format(still=", ".join(str(x) for x in still))
                )
        guard = bool(getattr(self.provider, "guard_host_vram", False))
        if not guard:
            return
        if names:
            await asyncio.sleep(_VRAM_SETTLE_S)
            fresh_rows = await self._ps_rows()
            fresh = await self._loaded_names(fresh_rows)
            leftover = [
                raw for raw in fresh if self._should_evict(raw, fresh_rows, keep)
            ]
            if leftover:
                raise RuntimeError(
                    _VRAM_STUCK_NOTICE.format(still=", ".join(leftover))
                )
        heavy_models = {
            self.model_for(role)  # type: ignore[arg-type]
            for role in _HEAVY_ROLES
            if role in self.models
        }
        if keep and keep in heavy_models:
            # Shipped overlay: fast == research is the same 9B. The 5 GiB
            # gate is for a 14B cold load, not "research" as a role name.
            if self.same_chat_weights("fast", "research"):
                return
            loaded_now = await self._loaded_names(await self._ps_rows())
            already = any(
                same_model(str(name or ""), keep) for name in loaded_now
            )
            if not already:
                await self._refuse_if_host_vram_full()

    async def _refuse_if_host_vram_full(self) -> None:
        """Fail fast when the card is still full after the server reports empty."""
        try:
            from arelis.llm.vram import host_dedicated_bytes, host_vram_blocks_heavy
        except Exception as exc:
            log.warning("Host VRAM guard could not load: %s", exc)
            return
        try:
            dedicated = await asyncio.to_thread(host_dedicated_bytes)
        except Exception as exc:
            log.warning("Host VRAM probe failed: %s", exc)
            return
        reason = host_vram_blocks_heavy(dedicated)
        if reason:
            raise RuntimeError(reason)

    async def recover_after_heavy_fail(self) -> None:
        """Unload a stuck 14B load and pin 7B so the desktop is usable again."""
        self._cancel_rewarm()
        self.reserve_vram_for_heavy = False
        self.clear_sticky()
        try:
            await self._evict_others(keep=None)
        except Exception as exc:
            log.warning("VRAM recover evict failed: %s", exc)
        self.active_model = None
        self.active_role = None
        try:
            await self.warm_default()
        except Exception as exc:
            log.warning("VRAM recover rewarm failed: %s", exc)

    async def ensure_role(self, role: ModelRole, *, force: bool = False) -> str:
        """Make `role` the active one, evicting the previous model first.

        Heavy roles wait until `/api/ps` shows the old model gone. Loading 14B
        while 7B is still resident pegs a 12GB card and never yields a token.
        Fast switches still try to evict, but a stuck unload is logged rather
        than blocking conversation.

        When ``force`` is false, a sticky heavy role absorbs fast/default
        requests so VRAM is not thrashed mid-hold (H6).
        """
        if not force:
            role, _ = self.apply_sticky(role, "ensure")
        if role != self.default_role:
            # A follow-up research/code turn should not race a pending fast pin.
            self._cancel_rewarm()
        if role in _HEAVY_ROLES and not self.same_chat_weights("fast", role):
            self.reserve_vram_for_heavy = True
        model = self.model_for(role)
        try:
            await self._evict_others(keep=model)
        except Exception as exc:
            if role in _HEAVY_ROLES:
                raise
            log.warning(
                "Unload while switching to %s failed: %s",
                model,
                exc,
            )
        self.active_role = role
        self.active_model = model
        return model

    async def warm_default(self) -> str:
        """Pin the default conversation model in VRAM (no generation)."""
        self.clear_sticky()
        self.reserve_vram_for_heavy = False
        model = await self.ensure_role(self.default_role, force=True)
        # Same window a real turn uses. Pinning without num_ctx lets the server
        # load at its default (often 2k/4k); the prefix seed then rebuilds
        # the runner at 65k and the first message waits on two loads.
        opts = self.options_for(self.default_role)
        await self.provider.pin(
            model,
            keep_alive=self.default_keep_alive,
            options=opts or None,
        )
        return model

    def _schedule_rewarm(self, role: ModelRole) -> None:
        """After research, pin `fast` again, delayed so follow-ups stay warm.

        Immediate re-warm made every research turn pay a cold 14B load. Waiting
        `rewarm_delay_s` keeps the research model resident for back-to-back
        deep questions, then returns VRAM to conversation.
        """
        if (
            role == self.default_role
            or not self.rewarm_after_switch
            or self.same_chat_weights(self.default_role, role)
        ):
            return
        self._schedule_rewarm_default(after=role)

    def _schedule_rewarm_default(self, *, after: str = "detour") -> None:
        """Pin the default conversation model after a VRAM detour (vision, etc.)."""
        if not self.rewarm_after_switch:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._cancel_rewarm()

        async def _run() -> None:
            try:
                if self.rewarm_delay_s > 0:
                    await asyncio.sleep(self.rewarm_delay_s)
                await self.warm_default()
                log.info(
                    "Re-warmed default role `%s` after `%s` (delay=%.0fs)",
                    self.default_role,
                    after,
                    self.rewarm_delay_s,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Could not re-warm default model after %s: %s", after, exc)

        self._rewarm_task = loop.create_task(_run())

    async def run_vision(
        self,
        prompt: str,
        images_b64: list[str],
        *,
        model: str | None = None,
        num_ctx: int = 4096,
        think: bool | None = None,
    ) -> str:
        """Answer about one image, on the chat model when it can see.

        Qwen 3.5 and Gemma 4 take images themselves. For those there is nothing
        to swap: the picture goes to the model that is already hot, at the
        window it is already loaded with, and the turn continues. That is worth
        being deliberate about, the detour below costs an unload, a cold VL
        load, a second unload and a re-warm, which is tens of seconds spent to
        reach a smaller model that answers worse.

        Only a text-only chat tag (DeepSeek R1) still takes the detour.
        """
        chat_model = self.active_model or self.model_for(self.default_role)
        if chat_model and await self._chat_model_sees(chat_model):
            log.info("Vision on the chat model `%s`; no VL swap", chat_model)
            role = self.active_role or self.default_role
            options = self.options_for(role)
            # The chat window, not vision_num_ctx: that 4096 exists to keep a
            # 3B VL off a small card and has nothing to say about a model that
            # is already loaded at its own window.
            options.setdefault("num_ctx", num_ctx)
            return await self.provider.chat_with_images(
                chat_model,
                prompt,
                images_b64,
                keep_alive=self.default_keep_alive,
                options=options,
                on_thinking=self.think_sink if think is not False else None,
                think=think,
            )
        return await self._run_vision_detour(
            prompt, images_b64, model=model, num_ctx=num_ctx, think=think
        )

    async def chat_sees_images(self) -> bool:
        """True when the hot chat tag takes the picture (no 3B detour)."""
        chat_model = self.active_model or self.model_for(self.default_role)
        if not chat_model:
            return False
        return await self._chat_model_sees(chat_model)

    async def _chat_model_sees(self, model: str) -> bool:
        """Whether the hot chat tag takes images. Unknown means no."""
        probe = getattr(self.provider, "sees_images", None)
        if probe is None:
            return False
        try:
            return bool(await probe(model))
        except Exception as exc:
            log.info("Could not tell whether %s sees images: %s", model, exc)
            return False

    async def _run_vision_detour(
        self,
        prompt: str,
        images_b64: list[str],
        *,
        model: str | None = None,
        num_ctx: int = 4096,
        think: bool | None = None,
    ) -> str:
        """Unload chat, run one VL shot, unload VL, schedule fast rewarm.

        The fallback for a chat model that cannot see. Never keeps the vision
        model resident next to the chat model on a small card.
        """
        self._cancel_rewarm()
        if self.active_model:
            try:
                await self.provider.unload(self.active_model)
            except Exception as exc:
                log.warning(
                    "Unload of chat model %s before vision failed: %s",
                    self.active_model,
                    exc,
                )
            self.active_model = None
            self.active_role = None

        vl_model = (model or self.models.get("vision") or "qwen2.5vl:3b").strip()
        options = {"num_ctx": int(num_ctx)}
        try:
            return await self.provider.chat_with_images(
                vl_model,
                prompt,
                images_b64,
                keep_alive=0,
                options=options,
                on_thinking=self.think_sink if think is not False else None,
                think=think,
            )
        finally:
            try:
                await self.provider.unload(vl_model)
            except Exception as exc:
                log.warning("Unload of vision model %s failed: %s", vl_model, exc)
            self._schedule_rewarm_default(after="vision")

    async def _stream_chat_chunks(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        keep_alive: str | int | None,
        options: dict[str, Any] | None,
        tools: list[dict[str, Any]] | None,
        first_token_s: float,
        think: bool | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Proxy `stream_chat`, failing a silent heavy load before it locks VRAM."""
        extra: dict[str, Any] = {}
        if reasoning_effort is not None:
            try:
                params = inspect.signature(self.provider.stream_chat).parameters.values()
                accepts = any(
                    p.name == "reasoning_effort" or p.kind == inspect.Parameter.VAR_KEYWORD
                    for p in params
                )
            except (TypeError, ValueError):
                accepts = False
            if accepts:
                extra["reasoning_effort"] = reasoning_effort
        agen = self.provider.stream_chat(
            model,
            messages,
            keep_alive=keep_alive,
            options=options,
            tools=tools,
            think=think,
            **extra,
        )
        try:
            if first_token_s > 0:
                try:
                    first = await asyncio.wait_for(
                        agen.__anext__(), timeout=first_token_s
                    )
                except StopAsyncIteration:
                    return
                except TimeoutError:
                    try:
                        await self.provider.unload(model)
                    except Exception as exc:
                        log.warning(
                            "Unload of %s after first-token timeout failed: %s",
                            model,
                            exc,
                        )
                    self.active_model = None
                    raise RuntimeError(
                        _VRAM_LOCK_NOTICE.format(
                            model=model, seconds=first_token_s
                        )
                    ) from None
                yield first
            async for item in agen:
                yield item
        finally:
            close = getattr(agen, "aclose", None)
            if callable(close):
                try:
                    await close()
                except Exception:
                    pass

    async def stream(
        self,
        role: ModelRole,
        messages: list[dict[str, Any]],
        *,
        options: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
        force: bool = False,
        think: bool | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Yield (kind, payload) where kind is token|thinking|tool_calls|metrics."""
        await self.wait_warmup()
        if not force:
            role, _ = self.apply_sticky(role, "stream")
        if role != self.default_role:
            self._cancel_rewarm()
        try:
            model = await self.ensure_role(role, force=True)
        except RuntimeError as exc:
            if role in _HEAVY_ROLES and is_vram_failure(exc):
                await self.recover_after_heavy_fail()
            raise
        keep = self.keep_alive_for(role)
        merged = {**self.options_for(role), **(options or {})}
        first_wait = _HEAVY_FIRST_TOKEN_S if role in _HEAVY_ROLES else 0.0
        last_exc: BaseException | None = None
        try:
            for attempt in range(_STREAM_RETRIES):
                yielded = False
                try:
                    async for kind, payload in self._stream_chat_chunks(
                        model,
                        messages,
                        keep_alive=keep,
                        options=merged or None,
                        tools=tools,
                        first_token_s=first_wait,
                        think=think,
                        reasoning_effort=reasoning_effort,
                    ):
                        yielded = True
                        yield (kind, payload)
                    if role in _HEAVY_ROLES:
                        self.mark_sticky(role)
                        self.reserve_vram_for_heavy = False
                    self._schedule_rewarm(role)
                    return
                except RuntimeError as exc:
                    if role in _HEAVY_ROLES and is_vram_failure(exc):
                        await self.recover_after_heavy_fail()
                    raise
                except _RETRYABLE as exc:
                    last_exc = exc
                    if yielded or attempt + 1 >= _STREAM_RETRIES:
                        if role in _HEAVY_ROLES:
                            self.mark_sticky(role)
                        self._schedule_rewarm(role)
                        raise
                    delay = _STREAM_BACKOFF_S[min(attempt, len(_STREAM_BACKOFF_S) - 1)]
                    log.warning(
                        "Model stream failed before first chunk (%s); retry %s/%s in %.1fs",
                        exc,
                        attempt + 1,
                        _STREAM_RETRIES,
                        delay,
                    )
                    await asyncio.sleep(delay)
            if last_exc is not None:
                if role in _HEAVY_ROLES:
                    self.mark_sticky(role)
                self._schedule_rewarm(role)
                raise last_exc
        except (asyncio.CancelledError, GeneratorExit):
            self._schedule_rewarm(role)
            raise

    async def close(self) -> None:
        self._cancel_rewarm()
        if self._rewarm_task is not None:
            try:
                await self._rewarm_task
            except (asyncio.CancelledError, Exception):
                pass
        await self.provider.close()
