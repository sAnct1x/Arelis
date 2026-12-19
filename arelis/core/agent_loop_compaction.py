"""Context-window fitting, history dropping, and rolling summarization mixin."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from arelis.core.agent_loop_constants import (
    _HISTORY_MIN_RECENT,
    _MAX_SUMMARY_CHARS,
    _SUMMARY_RESERVE_TOKENS,
    _SUMMARY_SYSTEM,
    _SUMMARY_USER,
    _StoppedError,
)
from arelis.core.agent_loop_helpers import _drop_prompt_block, _place_turn_tail
from arelis.core.compaction import COMPACTION_MARKER, compaction_prompt_line
from arelis.core.context import allocate_history, message_tokens, split_recent_history
from arelis.core.events import Event, EventType
from arelis.core.facts import facts_prompt_line
from arelis.core.loop_helpers_summary import _format_transcript, _parse_summary_response

if TYPE_CHECKING:
    from arelis.core.bus import EventBus
    from arelis.core.memory import SessionMemory
    from arelis.core.turn_telemetry import TurnTimer
    from arelis.llm.router import ModelRole, ModelRouter

log = logging.getLogger(__name__)


class _AgentLoopCompactionMixin:
    """Prompt assembly, history windowing, and rolling compaction for AgentLoop."""

    if TYPE_CHECKING:
        bus: EventBus
        router: ModelRouter
        memory: SessionMemory
        config: dict[str, Any]
        is_cancelled: Callable[[], bool]
        _timer: TurnTimer | None

        def _stream_options(
            self,
            *,
            tools: bool = False,
            reply_cap: bool = False,
            num_predict: int | None = None,
        ) -> dict[str, Any] | None: ...

    def _active_facts_line(self) -> str:
        """Approved facts from the archive, if this session has a sink."""
        sink = self.memory.sink
        if sink is None:
            return ""
        from arelis.memory.store import MemoryStore

        if not isinstance(sink, MemoryStore):
            return ""
        try:
            texts = sink.active_fact_texts()
        except Exception:
            log.exception("Could not load active facts")
            return ""
        return facts_prompt_line(texts)

    async def _messages_for_turn(
        self,
        system_messages: list[dict[str, Any]],
        budget: int,
        ratio: float,
        role: ModelRole,
        *,
        user_text: str = "",
        turn_tail: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Pin system content, fold overflow into a summary, return the prompt.

        Summarization uses the turn's own role so a research or code turn does
        not bounce through the fast model and pay a VRAM swap before it starts.
        On the common fast path that is the warm model already.

        ``turn_tail`` is this turn's volatile system text (clock, preflight,
        goal, lessons, world state). It is inserted after history and before
        the latest user line so a later turn can keep the bytes in front of it.
        """
        agent_cfg = self.config.get("agent") or {}
        # Not named tail: split_recent_history assigns that name below.
        turn_lines = [dict(item) for item in (turn_tail or [])]

        def _with_tail(
            pinned_msgs: list[dict[str, Any]],
            kept_msgs: list[dict[str, Any]],
        ) -> list[dict[str, Any]]:
            return _place_turn_tail([*pinned_msgs, *kept_msgs], turn_lines)

        pinned = list(system_messages)
        if self.memory.summary:
            pinned.append(
                {
                    "role": "system",
                    "content": compaction_prompt_line(self.memory.summary),
                }
            )
        # Message-count backstop. The token budget is the real limit. A tool
        # turn is about a dozen prompt rows, so a small cap trips after a
        # handful of questions and then shaves the front every turn. When
        # the cap or the budget trips, drop a block down to about half.
        try:
            max_msgs = int(agent_cfg.get("history_max_messages", 600) or 0)
        except (TypeError, ValueError):
            max_msgs = 600
        try:
            min_recent = int(
                agent_cfg.get("history_min_recent", _HISTORY_MIN_RECENT)
                or _HISTORY_MIN_RECENT
            )
        except (TypeError, ValueError):
            min_recent = _HISTORY_MIN_RECENT
        min_recent = max(1, min_recent)
        notes = not bool(self.config.get("_speak_replies"))

        def _live_history() -> list[dict[str, Any]]:
            return self.memory.as_chat(
                include_notes=notes,
                include_latest_block=False,
            )

        pinned_cost = sum(message_tokens(m, chars_per_token=ratio) for m in pinned) + sum(
            message_tokens(m, chars_per_token=ratio) for m in turn_lines
        )
        kept_groups, capped_drop = _drop_prompt_block(
            self.memory.prompt_groups(include_notes=notes, include_latest_block=False),
            max_rows=max_msgs,
            token_budget=max(0, budget - pinned_cost),
            chars_per_token=ratio,
            min_groups=min_recent,
        )
        history = [row for group in kept_groups for row in group]
        older, tail = split_recent_history(history, min_recent)
        tail_cost = sum(message_tokens(m, chars_per_token=ratio) for m in tail)
        remaining = budget - pinned_cost - tail_cost
        if remaining <= 0 or not older:
            dropped = list(older)
            kept = list(tail)
        else:
            kept_older, dropped = allocate_history(
                older, remaining, chars_per_token=ratio
            )
            kept = [*kept_older, *tail]
        if capped_drop:
            dropped = [*capped_drop, *dropped]
        if self._timer is not None:
            self._timer.history_kept = len(kept)
            self._timer.history_dropped = len(dropped)
            if dropped:
                self._timer.mark(
                    "history_window",
                    kept=len(kept),
                    dropped=len(dropped),
                    max_messages=max_msgs,
                )
        if not dropped:
            return _with_tail(pinned, kept)

        # Re-allocate against a smaller budget, because a summary pin is about to
        # take room the first pass did not reserve. Same older/tail split: the
        # history has not changed, only what it has to fit inside. Speak, slash,
        # research and timeout folds inject that pin too, so they share this
        # reserve; otherwise a window packed on the first pass can overflow.
        remaining = budget - pinned_cost - tail_cost - _SUMMARY_RESERVE_TOKENS
        if remaining <= 0 or not older:
            dropped = list(older)
            kept = list(tail)
        else:
            kept, dropped = allocate_history(
                older,
                max(0, remaining),
                chars_per_token=ratio,
            )
            kept = [*kept, *tail]
        if capped_drop:
            dropped = [*capped_drop, *dropped]
        if not dropped:
            return _with_tail(pinned, kept)

        def _fitted_after_pin() -> list[dict[str, Any]]:
            # Once the pin is known, fit the remaining history to the real cost
            # so a tighter ratio cannot still overflow the reserved slack.
            pinned_now = self._pinned_with_summary(system_messages)
            pin_cost = sum(message_tokens(m, chars_per_token=ratio) for m in pinned_now) + sum(
                message_tokens(m, chars_per_token=ratio) for m in turn_lines
            )
            remaining_history = _live_history()
            older_now, tail_now = split_recent_history(remaining_history, min_recent)
            tail_now_cost = sum(message_tokens(m, chars_per_token=ratio) for m in tail_now)
            room = budget - pin_cost - tail_now_cost
            if room <= 0 or not older_now:
                kept_now = list(tail_now)
            else:
                kept_older, _more = allocate_history(older_now, max(0, room), chars_per_token=ratio)
                kept_now = [*kept_older, *tail_now]
            return _with_tail(pinned_now, kept_now)

        # Conversation mode: a second model pass to fold two old turns costs
        # ~1-2s and shows up in turns.log every spoken reply. The archive
        # already has those messages; drop them and keep answering.
        # Slash commands also skip the model summarize (H1 / L7).
        skip_summarize = bool(self.config.get("_speak_replies")) or (
            bool(agent_cfg.get("summarize_skip_slash", True))
            and (user_text or "").lstrip().startswith("/")
        ) or (role or "").strip().lower() == "research"
        if skip_summarize:
            n_drop = len(dropped)
            await self._fold_dropped_rows(dropped, include_notes=notes)
            if self.config.get("_speak_replies"):
                mode = "speak"
            elif (role or "").strip().lower() == "research":
                mode = "research"
            else:
                mode = "slash"
            if self._timer is not None:
                self._timer.mark("drop", dropped=n_drop, mode=mode)
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {"text": f"phase=drop dropped={n_drop} mode={mode}"},
                )
            )
            return _fitted_after_pin()

        await self.bus.publish(
            Event(
                EventType.STATUS,
                {"message": "Compressing earlier chat so the next reply fits…"},
            )
        )
        await self.bus.publish(
            Event(EventType.THINKING, {"text": "phase=summarize starting"})
        )
        summarize_t0 = time.perf_counter()
        max_ms = int(agent_cfg.get("summarize_max_ms", 8000) or 8000)
        summary, facts = await self._summarize_dropped(
            dropped, role, timeout_s=max(1.0, max_ms / 1000.0)
        )
        summarize_ms = int((time.perf_counter() - summarize_t0) * 1000)
        if self._timer is not None:
            self._timer.summarize_ms += summarize_ms
            self._timer.mark(
                "summarize",
                ms=summarize_ms,
                dropped=len(dropped),
                alert="over_budget" if summarize_ms > 15000 else "ok",
            )
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {"text": f"phase=summarize ms={summarize_ms}"},
            )
        )
        if not summary and dropped:
            # Budget/timeout: no model paragraph, but verbatim values still
            # fold into the pin so exact numbers are not discarded.
            n_drop = len(dropped)
            await self._fold_dropped_rows(dropped, include_notes=notes)
            if self._timer is not None:
                self._timer.mark("drop", dropped=n_drop, mode="summarize_timeout")
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {
                        "text": (
                            f"phase=drop dropped={n_drop} mode=summarize_timeout"
                        )
                    },
                )
            )
            return _fitted_after_pin()
        if summary:
            # Dropped prefix is now in the pin; keeping it in messages would
            # re-send it every turn and trigger another summarize immediately.
            # The archive sink has already stored those messages; only the
            # in-process working set shrinks.
            await self._fold_dropped_rows(
                dropped, include_notes=notes, narrative=summary
            )
        for fact in facts:
            self.memory.add_pending_fact(fact)

        return _fitted_after_pin()

    def _pinned_with_summary(
        self, system_messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        pinned = list(system_messages)
        line = compaction_prompt_line(self.memory.summary)
        if line:
            pinned.append({"role": "system", "content": line})
        return pinned

    async def _fold_dropped_rows(
        self,
        dropped: list[dict[str, Any]],
        *,
        include_notes: bool,
        narrative: str = "",
    ) -> None:
        """Shrink the working set and keep a verbatim pin plus a chat marker."""
        self.memory.drop_prompt_prefix(len(dropped), include_notes=include_notes)
        self.memory.fold_dropped(dropped, narrative=narrative)
        await self._publish_compaction()

    async def _publish_compaction(self) -> None:
        payload: dict[str, Any] = {"text": COMPACTION_MARKER}
        if self.memory.summary:
            payload["summary"] = self.memory.summary
        sink = getattr(self.memory, "sink", None)
        session_id = getattr(sink, "session_id", None) if sink is not None else None
        getter = getattr(sink, "get_messages", None) if sink is not None else None
        if session_id and callable(getter):
            payload["session_id"] = session_id
            payload["messages"] = [
                {
                    "role": str(row.get("role") or ""),
                    "content": str(row.get("content") or ""),
                    "note": str(row.get("note") or ""),
                }
                for row in getter(session_id)
            ]
        await self.bus.publish(Event(EventType.CHAT_COMPACTED, payload))

    async def _summarize_dropped(
        self,
        dropped: list[dict[str, Any]],
        role: ModelRole,
        *,
        timeout_s: float = 8.0,
    ) -> tuple[str, list[str]]:
        """Compress dropped turns with the turn's model. No tools, nothing painted."""
        excerpt = _format_transcript(dropped)
        previous = self.memory.summary or "(none)"
        messages = [
            {"role": "system", "content": _SUMMARY_SYSTEM},
            {
                "role": "user",
                "content": _SUMMARY_USER.format(
                    previous=previous,
                    excerpt=excerpt,
                    max_chars=_MAX_SUMMARY_CHARS,
                ),
            },
        ]
        parts: list[str] = []

        async def _consume() -> None:
            # Thinking stays off. Left on, the chat model spends summarize_max_ms
            # on thinking tokens and the drop lands with no summary. router.stream
            # has no think argument, so this calls the provider the way the
            # prefix seed does. The fold stays on this path: moving it to after
            # ASSISTANT_DONE would also have to rebuild the prefix and re-seed
            # the cache once the turn is idle.
            router = self.router
            model = getattr(router, "active_model", None) or router.model_for(role)
            stream = router.provider.stream_chat(
                model,
                messages,
                tools=None,
                keep_alive=getattr(router, "default_keep_alive", None),
                options=self._stream_options(),
                think=False,
            )
            try:
                async for kind, payload in stream:
                    if self.is_cancelled():
                        raise _StoppedError
                    if kind == "token":
                        parts.append(str(payload))
            finally:
                close = getattr(stream, "aclose", None)
                if callable(close):
                    try:
                        await close()
                    except Exception:
                        # The stream is already finished or cancelled. A close
                        # error is not a failed summary, and it must not hide one.
                        pass

        try:
            await asyncio.wait_for(_consume(), timeout=max(1.0, float(timeout_s)))
        except TimeoutError:
            log.info(
                "Rolling summary hit %ss budget; dropping without fold",
                timeout_s,
            )
            return "", []
        except _StoppedError:
            raise
        except Exception:
            # A failed summarize must not kill the turn: fall back to dropping
            # the overflow the way Phase 2 already did.
            log.exception("Rolling summary failed; continuing without it")
            return "", []
        return _parse_summary_response("".join(parts))
