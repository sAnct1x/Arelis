"""Model streaming, delta/thinking publishing, embodiment cues, and retract mixin."""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from arelis.core.agent_loop_constants import (
    _CHAT_MAX_TOKENS,
    _CUT_SHORT_NOTE,
    _MAX_THINK_CHARS,
    _CloseError,
    _StoppedError,
)
from arelis.core.agent_loop_helpers import (
    _LiveAnswer,
    _normalize_tool_messages,
    _pin_tool_round_hint,
    _tool_arg_progress_line,
    _tool_intent_label,
    _with_round_gap,
)
from arelis.core.context import TokenRatios, prompt_char_count
from arelis.core.events import Event, EventType
from arelis.llm.router import ModelRole
from arelis.location.privacy import StreamRedactor
from arelis.location.privacy import current as current_redactor
from arelis.location.privacy import redact as redact_location

if TYPE_CHECKING:
    from arelis.core.bus import EventBus
    from arelis.core.memory import SessionMemory
    from arelis.core.turn_telemetry import TurnTimer
    from arelis.llm.router import ModelRouter

log = logging.getLogger(__name__)

_VALID_REASONING_EFFORTS = frozenset({"minimal", "low", "medium", "high"})


def _resolve_reasoning_effort(config: dict[str, Any], role: str) -> str | None:
    """Resolve optional ``agent.reasoning_effort`` for a role (scalar or dict)."""
    agent_cfg = config.get("agent")
    if not isinstance(agent_cfg, dict):
        return None
    raw = agent_cfg.get("reasoning_effort")
    if isinstance(raw, dict):
        raw = raw.get(role) if role in raw else raw.get("default")
    if not isinstance(raw, str):
        return None
    normalized = raw.strip().lower()
    return normalized if normalized in _VALID_REASONING_EFFORTS else None


def _accepts_kwarg(fn: Any, name: str) -> bool:
    """Return True when ``fn`` accepts ``name`` as a keyword argument."""
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        p.name == name or p.kind == inspect.Parameter.VAR_KEYWORD for p in params
    )


class _AgentLoopStreamMixin:
    """Streaming, delta publishing, somatic cues, and retract methods for AgentLoop."""

    if TYPE_CHECKING:
        bus: EventBus
        router: ModelRouter
        memory: SessionMemory
        config: dict[str, Any]
        is_cancelled: Callable[[], bool]
        is_paused: Callable[[], bool]
        model_started: bool
        _cut_short_noted: bool
        _tool_arg_line: str
        _painted: str
        _somatic: Any
        _somatic_emitted: bool
        _round_gap: bool
        _token_ratios: TokenRatios
        _timer: TurnTimer | None
        _turn_num_ctx: int | None
        _last_round_thinking: bool
        _round_reasoning: str
        _think_off_next: bool
        _think_redactor: StreamRedactor
        _last_sent_messages: list[dict[str, Any]] | None

        def _wants_close(self) -> bool: ...
        async def _hold_if_paused(self) -> None: ...

    def _stream_options(
        self,
        *,
        tools: bool = False,
        reply_cap: bool = False,
        num_predict: int | None = None,
    ) -> dict[str, Any] | None:
        """Turn-sticky num_ctx, and cooler temperature on tool rounds.

        Chat rounds pass ``reply_cap`` so llama-server gets max_tokens.
        Without it a chat turn runs until the context window is full. The
        rolling summary calls this helper without that flag: it already has
        a time budget, and the chat cap must not apply there. ``num_predict``
        overrides the chat cap when a short first pass needs a tighter limit.
        """
        opts: dict[str, Any] = {}
        if num_predict is not None:
            opts["num_predict"] = int(num_predict)
        elif reply_cap:
            opts["num_predict"] = _CHAT_MAX_TOKENS
        ctx = getattr(self, "_turn_num_ctx", None)
        if ctx is not None:
            opts["num_ctx"] = int(ctx)
        if tools:
            agent_cfg = self.config.get("agent") or {}
            try:
                temp = float(agent_cfg.get("tool_round_temperature", 0.1))
            except (TypeError, ValueError):
                temp = 0.1
            opts["temperature"] = temp
        return opts or None

    async def _publish_think_stream(self, chunk: str) -> None:
        """Paint one native-thinking slice into the dock. Same as a text turn."""
        text = str(chunk or "")
        if not text:
            return
        self._last_round_thinking = True
        stream = getattr(self, "_think_redactor", None)
        if stream is not None:
            text = stream.feed(text)
            if not text:
                return
        await self.bus.publish(
            Event(EventType.THINKING, {"text": text, "stream": True})
        )

    async def _flush_think_stream(self) -> None:
        """Release a held half-word once the round's thinking has ended."""
        stream = getattr(self, "_think_redactor", None)
        tail = stream.flush() if stream is not None else ""
        if tail:
            await self.bus.publish(
                Event(EventType.THINKING, {"text": tail, "stream": True})
            )
        if getattr(self, "_last_round_thinking", False):
            await self.bus.publish(
                Event(EventType.THINKING, {"text": "\n", "stream": True})
            )

    async def _stream_round(
        self,
        role: ModelRole,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        *,
        round_n: int = 0,
        expect_tools: bool | None = None,
        hold_paint: bool | None = None,
        num_predict: int | None = None,
    ) -> tuple[str, list[dict[str, Any]], str]:
        """Run one model step, painting candidate answer text as it arrives.

        Returns the raw content, the native tool calls, and the text that was
        actually published, which the caller needs in order to retract it or to
        avoid sending it twice.
        """
        live = _LiveAnswer()
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        think_chars = 0
        self._last_round_thinking = False
        # A later round must not reuse this one if the stream fails first.
        self._round_reasoning = ""
        self._think_redactor = StreamRedactor(current_redactor())
        model = self.router.model_for(role)
        # Hold paint on a real tool round so exactness nudges do not retract
        # a half-streamed answer (H5 / R13). Schemas can still ride a chitchat
        # turn for the prefix cache — that is not a tool round.
        agent_cfg = self.config.get("agent") or {}
        raw_think_cap = agent_cfg.get("max_think_chars", _MAX_THINK_CHARS)
        try:
            think_cap = int(raw_think_cap)
        except (TypeError, ValueError):
            think_cap = _MAX_THINK_CHARS
        tool_round = bool(tools) and (
            bool(expect_tools) if expect_tools is not None else True
        )
        if hold_paint is None:
            hold_paint = tool_round and bool(
                agent_cfg.get("stream_answer_after_tools", True)
            )
        if hold_paint and os.environ.get("ARELIS_TEST_STREAM_REPLY") == "1":
            # Test hook: paint a tool round's answer as it streams, so a harness can watch
            # paragraphs land one by one (held, the whole reply appears in one frame).
            hold_paint = False
        # A kept draft is already in the bubble. The next sentence would
        # run on without a break ("...the weather.Boston is clear").
        self._round_gap = bool(self._painted.strip()) and not hold_paint
        if tool_round:
            # Stable spot, just after the user line. A trailing copy would
            # move every round and throw away the previous request.
            _pin_tool_round_hint(messages)
        stream_messages = _normalize_tool_messages(list(messages))
        self._last_sent_messages = copy.deepcopy(stream_messages)
        prompt_chars = prompt_char_count(stream_messages, tools=tools)
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {
                    "text": (
                        f"phase=model role={role} hold_paint={int(hold_paint)}"
                    )
                },
            )
        )
        # Eval/scripted fakes are not ModelRouter. Asking them for the
        # gate used to AttributeError, which the loop treated as a dead
        # model server. No tool calls, no ASSISTANT_DONE.
        if getattr(self.router, "warmup_pending", lambda: False)():
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {
                        "text": (
                            "waiting for the conversation model to finish "
                            "loading: first reply after that is quick"
                        )
                    },
                )
            )
            if self._timer is not None:
                self._timer.mark("warmup_wait")

        if self._wants_close():
            raise _CloseError
        think = False if getattr(self, "_think_off_next", False) else None
        self._think_off_next = False
        # Spoken conversation uses the per-request enable_thinking knob on
        # every model step, not only the first short no-tool ask. Official
        # voice runs still thought on weather and calculator (9-12 s to the
        # tool, then 2-5 s more on the write-up), so the first spoken
        # sentence did not exist until DONE. Typed tool rounds still think.
        if think is not False and bool(self.config.get("_speak_replies")):
            think = False
        stream_kwargs: dict[str, Any] = {
            "tools": tools,
            "options": self._stream_options(
                tools=bool(tools),
                reply_cap=True,
                num_predict=num_predict,
            ),
        }
        if think is not None:
            stream_kwargs["think"] = think
        effort = _resolve_reasoning_effort(self.config, role)
        if (
            effort is not None
            and think is not False
            and _accepts_kwarg(self.router.stream, "reasoning_effort")
        ):
            stream_kwargs["reasoning_effort"] = effort
        async for kind, payload in self.router.stream(
            role,
            stream_messages,
            **stream_kwargs,
        ):
            # Before any await, so a continuation arriving on the next tick
            # sees that the model has already started answering.
            if kind == "cut_short" or (
                kind in {"token", "thinking", "tool_calls", "tool_progress"}
                and payload
            ):
                self.model_started = True
            if self.is_cancelled():
                raise _StoppedError
            if self.is_paused():
                await self._hold_if_paused()
            if kind == "thinking":
                # Raw, not the dock text. The next request has to hand the
                # model its own reasoning, and the dock redacts that.
                chunk_text = str(payload)
                thinking_parts.append(chunk_text)
                think_chars += len(chunk_text)
                await self._publish_think_stream(chunk_text)
                if (
                    think_cap > 0
                    and think_chars >= think_cap
                    and not content_parts
                    and not tool_calls
                ):
                    log.warning(
                        "Thinking cap reached (%d chars) on round %d; ending reasoning pass",
                        think_chars,
                        round_n,
                    )
                    if self._timer is not None:
                        self._timer.mark("think_cap", chars=think_chars, round=round_n)
                    self._think_off_next = True
                    break
            elif kind == "token":
                chunk = str(payload)
                content_parts.append(chunk)
                if hold_paint:
                    continue
                visible, retract = live.feed(chunk)
                if retract:
                    await self._retract()
                if visible:
                    await self._publish_round_text(visible)
            elif kind == "tool_progress":
                await self._publish_tool_arg_progress(payload)
            elif kind == "cut_short":
                await self._publish_cut_short()
            elif kind == "tool_calls":
                tool_calls = list(payload or [])
                if hold_paint and tool_calls:
                    await self._publish_tool_intent(tool_calls)
            elif kind == "metrics":
                if self._timer is not None and isinstance(payload, dict):
                    self._timer.note_engine_metrics(payload, round_n=round_n)
                count = payload.get("prompt_eval_count") if isinstance(payload, dict) else None
                if isinstance(count, int):
                    updated = self._token_ratios.observe(model, prompt_chars, count)
                    if updated is not None:
                        self.memory.chars_per_token = updated

        await self._flush_think_stream()
        self._round_reasoning = "".join(thinking_parts).strip()
        raw = "".join(content_parts).strip()
        if hold_paint:
            # Never paint here: raw may still be a JSON-fallback tool call that
            # the caller parses after return. Final answers are painted in
            # _finish (or a later round with tools=None).
            return raw, tool_calls, ""
        tail = live.flush()
        if tail:
            await self._publish_round_text(tail)
        return raw, tool_calls, live.published

    async def _publish_tool_arg_progress(self, payload: Any) -> None:
        """Chat shimmer while tool arguments are still streaming.

        Not THINKING and not STATUS. STATUS would restart the longer
        first-token allowance, and THINKING paints the dock. The watchdog
        treats this event like a streamed token and restarts the 60s idle
        gap. The absolute cap is unchanged.
        """
        if not isinstance(payload, dict):
            return
        name = str(payload.get("name") or "").strip()
        try:
            chars = int(payload.get("chars") or 0)
        except (TypeError, ValueError):
            return
        if not name or chars <= 0:
            return
        line = _tool_arg_progress_line(name, chars)
        if line == getattr(self, "_tool_arg_line", ""):
            return
        self._tool_arg_line = line
        await self.bus.publish(
            Event(EventType.TOOL_ARG_PROGRESS, {"message": line})
        )

    async def _publish_cut_short(self) -> None:
        """Tell the person the reply hit the length cap. Once per turn."""
        if getattr(self, "_cut_short_noted", False):
            return
        self._cut_short_noted = True
        await self.bus.publish(
            Event(EventType.REPLY_NOTE, {"message": _CUT_SHORT_NOTE})
        )

    async def _publish_tool_intent(self, tool_calls: list[dict[str, Any]]) -> None:
        """Surface a short status as soon as a tool call is parsed (felt latency)."""
        label = redact_location(_tool_intent_label(tool_calls))
        if not label:
            return
        await self.bus.publish(Event(EventType.THINKING, {"text": label}))
        await self.bus.publish(Event(EventType.STATUS, {"message": label}))

    def _archive_open_assistant(
        self, content: str = "", *, seal: bool = False, clear: bool = False
    ) -> None:
        """Write, seal, or drop the in-progress assistant row on the archive sink."""
        sink = getattr(self.memory, "sink", None)
        if sink is None:
            return
        if clear:
            fn = getattr(sink, "clear_open_assistant", None)
            if callable(fn):
                fn()
            return
        if seal:
            fn = getattr(sink, "seal_open_assistant", None)
            if callable(fn):
                fn(content)
            return
        fn = getattr(sink, "on_open_assistant", None)
        if callable(fn):
            fn(content)

    async def _publish_round_text(self, text: str) -> None:
        """Publish answer text. A later round starts its own paragraph."""
        if not text:
            return
        if self._round_gap:
            if self._painted.strip():
                text = _with_round_gap(self._painted, text)
            self._round_gap = False
        await self._publish_delta(text)

    async def _publish_delta(self, text: str) -> None:
        from arelis.core.embodiment import SomaticCueParser
        from arelis.talk_language import keeps_cjk
        from arelis.voice.speech_text import scrub_cjk_runs

        if text and not keeps_cjk(self.config):
            text = scrub_cjk_runs(text, strip=False)
        if not text:
            return
        parser = getattr(self, "_somatic", None)
        if parser is None:
            parser = SomaticCueParser()
            self._somatic = parser
        text, cues = parser.feed(text)
        for cue in cues:
            self._somatic_emitted = True
            await self.bus.publish(Event(EventType.AVATAR_PRESENCE, cue.to_payload()))
        if not text:
            return
        self._painted += text
        if self._timer is not None and text:
            self._timer.note_first_delta()
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive):
            archive(self._painted)
        await self.bus.publish(Event(EventType.ASSISTANT_DELTA, {"text": text}))

    async def _retract(self) -> None:
        """Withdraw everything painted since the last terminal event."""
        from arelis.core.embodiment import SomaticCueParser

        self._round_gap = False
        self._somatic = SomaticCueParser()
        self._somatic_emitted = False
        if not self._painted:
            return
        self._painted = ""
        self._somatic_emitted = False
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive):
            archive(clear=True)
        await self.bus.publish(Event(EventType.ASSISTANT_RETRACT, {}))

    async def _confirm_wait_heartbeat(self, tool: str, started: float) -> None:
        """Periodic thinking while Allow is open (L10)."""
        try:
            while True:
                await asyncio.sleep(5.0)
                elapsed = int(time.perf_counter() - started)
                await self.bus.publish(
                    Event(
                        EventType.THINKING,
                        {
                            "text": (
                                f"phase=confirm waiting for Allow "
                                f"({elapsed}s) tool={tool}"
                            )
                        },
                    )
                )
        except asyncio.CancelledError:
            return

    def _tool_message(self, name: str, content: str) -> dict[str, Any]:
        """Tool result in the shape the model server expects.

        tool_name is included so a round with several calls stays unambiguous.
        Without it the model receives an ordered list of anonymous results and
        has to guess which one answers which call.
        """
        return {"role": "tool", "tool_name": name, "content": content}

    def _remember_sent_follow(self) -> None:
        """Store the tool round that the last request sent after the user line."""
        sent = getattr(self, "_last_sent_messages", None)
        if not sent:
            return
        ask = ""
        for message in reversed(self.memory.messages):
            if message.role == "user":
                ask = message.content
                break
        cut = None
        for index in range(len(sent) - 1, -1, -1):
            if sent[index].get("turn_query"):
                cut = index
                break
        if cut is None:
            for index in range(len(sent) - 1, -1, -1):
                item = sent[index]
                if item.get("role") == "user" and item.get("content") == ask:
                    cut = index
                    break
        if cut is None:
            return
        self.memory.remember_turn_follow(list(sent[cut + 1 :]))
