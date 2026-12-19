"""Terminal turn finish, embodiment flush, pause/wall waits, cancel, and errors."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from arelis.core.agent_loop_constants import _StoppedError
from arelis.core.agent_loop_helpers import _kept_draft, _restates
from arelis.core.dash_filter import clean_dashes_counted
from arelis.core.events import Event, EventType
from arelis.core.json_tools import parse_fallback_payload, strip_thinking_text
from arelis.core.loop_helpers_finish import (
    _EMPTY_REPLY_NOTICE,
    declined_memory_unverified,
    declined_run_unverified,
    memory_save_skipped_line,
    run_script_state_finish,
)
from arelis.core.loop_helpers_summary import _append_sources
from arelis.core.memory import tool_passthrough_note, tool_trace_note

if TYPE_CHECKING:
    from arelis.core.bus import EventBus
    from arelis.core.memory import SessionMemory
    from arelis.core.turn_context import TurnContext
    from arelis.core.turn_telemetry import TurnTimer
    from arelis.tools.base import ToolRegistry


class _AgentLoopFinishMixin:
    """Turn completion, somatic cue flushing, hold/pause, cancel, and error mixin."""

    if TYPE_CHECKING:
        bus: EventBus
        tools: ToolRegistry
        memory: SessionMemory
        config: dict[str, Any]
        is_cancelled: Callable[[], bool]
        is_paused: Callable[[], bool]
        json_fallback: bool
        terminal_sent: bool
        tools_used: set[str]
        _agenda_create_ok: bool
        _agenda_create_failed: bool
        _agenda_create_where: str
        _image_ready_ok: bool
        _painted: str
        _somatic: Any
        _somatic_emitted: bool
        _trace: list[str]
        _horizons_distance_text: str
        _horizons_distance_ask: str
        _timer: TurnTimer | None
        _turn_source: str
        _expected_tools: set[str]
        _active_turn: TurnContext | None

        async def _publish_delta(self, text: str) -> None: ...
        async def _retract(self) -> None: ...
        def _remember_sent_follow(self) -> None: ...
        def _archive_open_assistant(
            self, content: str = "", *, seal: bool = False, clear: bool = False
        ) -> None: ...

    async def _finish(
        self,
        text: str,
        sources: list[tuple[str, str]],
        *,
        streamed: str = "",
        fallback_text: str = "",
        passthrough_tool: str = "",
    ) -> None:
        """Publish the single terminal event for this turn.

        Everything that must happen exactly once per turn lives here: citation
        append, memory write, whatever delta is still owed, ASSISTANT_DONE, and
        the optional voice hand-off.

        `passthrough_tool` names the tool when `text` is that tool's own output
        rather than a written answer. The bubble is unchanged; the memory note
        is what stops the next turn reading it as her prose.
        """
        final = strip_thinking_text(text).strip()
        from arelis.core.claims import (
            guard_false_calendar_add,
            guard_false_image_ready,
            guard_local_calendar_destination,
        )

        revised = guard_false_image_ready(
            final,
            produced=bool(getattr(self, "_image_ready_ok", False)),
        )
        if revised != final:
            final = revised
            streamed = ""
        revised = guard_false_calendar_add(
            final,
            created=bool(getattr(self, "_agenda_create_ok", False)),
            failed=bool(getattr(self, "_agenda_create_failed", False)),
        )
        if revised != final:
            final = revised
            streamed = ""
        placed = guard_local_calendar_destination(
            final,
            where=str(getattr(self, "_agenda_create_where", "") or ""),
        )
        if placed != final:
            final = placed
            streamed = ""
        if not final:
            # An empty model reply used to end the turn with an empty bubble:
            # no answer, no error, no explanation. Say something actionable.
            final = fallback_text or _EMPTY_REPLY_NOTICE
        # Last-chance unwrap: any path that still holds a {"final":"..."}
        # envelope must not paint it into chat.
        if self.json_fallback and final.startswith("{") and '"final"' in final:
            parsed_final = parse_fallback_payload(final, strict=False)
            if parsed_final and parsed_final["kind"] == "final":
                final = (parsed_final["text"] or "").strip() or final
                streamed = ""
        locked_src = getattr(self, "_horizons_distance_text", "") or ""
        if locked_src:
            from arelis.tools.catalog import chat_line_for_distance

            revised = chat_line_for_distance(
                locked_src,
                final,
                ask=getattr(self, "_horizons_distance_ask", "") or "",
            )
            if revised != final:
                final = revised
                streamed = ""
                if not passthrough_tool:
                    passthrough_tool = "catalog"
            self._horizons_distance_text = ""
            self._horizons_distance_ask = ""
        # Clean model prose before Sources so third-party titles stay intact.
        if not passthrough_tool:
            final, n_dash = clean_dashes_counted(final)
            if n_dash > 0 and self._timer is not None:
                self._timer.mark("dash_filter", replaced=n_dash)
        unverified: list[str] = []
        turn = getattr(self, "_active_turn", None)
        if turn is not None:
            unverified = declined_memory_unverified(
                turn.declined_tools, turn.ledger
            )
            unverified.extend(
                declined_run_unverified(turn.declined_tools, turn.ledger)
            )
            # A skipped or failed script replaces the model reply. A
            # declined memory save still appends its own line.
            state = run_script_state_finish(
                unverified,
                turn.declined_tools,
                turn.declined_calls,
                turn.ledger,
            )
            if state is not None:
                final = state
                streamed = ""
            else:
                skipped = memory_save_skipped_line(unverified)
                if skipped and skipped not in final:
                    final = (
                        f"{final.rstrip()}\n{skipped}" if final.strip() else skipped
                    )
                    streamed = ""
        final = _append_sources(final, sources)

        # Preflight expected a tool but none of those succeeded this turn.
        if self._expected_tools and not (self.tools_used & self._expected_tools):
            if self._timer is not None:
                self._timer.mark(
                    "routing_gap",
                    expected=",".join(sorted(self._expected_tools)),
                    used=",".join(sorted(self.tools_used)) or "-",
                )
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {
                        "text": (
                            "routing_gap  expected "
                            + ",".join(sorted(self._expected_tools))
                            + "  used "
                            + (",".join(sorted(self.tools_used)) or "-")
                        )
                    },
                )
            )

        note = tool_trace_note(self._trace)
        if passthrough_tool:
            passthrough = tool_passthrough_note(passthrough_tool)
            note = f"{note}\n{passthrough}" if note else passthrough
        self._remember_sent_follow()

        from arelis.core.embodiment import SomaticCueParser, strip_somatic_cues

        parser = getattr(self, "_somatic", None)
        if parser is not None:
            rem_text, rem_cues = parser.flush()
            for cue in rem_cues:
                self._somatic_emitted = True
                await self.bus.publish(Event(EventType.AVATAR_PRESENCE, cue.to_payload()))
            if rem_text:
                self._painted += rem_text
                await self.bus.publish(Event(EventType.ASSISTANT_DELTA, {"text": rem_text}))
            self._somatic = SomaticCueParser()
        final, final_cues = strip_somatic_cues(final)
        streamed, _ = strip_somatic_cues(streamed)
        if not getattr(self, "_somatic_emitted", False):
            for cue in final_cues:
                await self.bus.publish(Event(EventType.AVATAR_PRESENCE, cue.to_payload()))
        self._somatic_emitted = False

        # Catch up the bubble before writing the finished row. memory.add
        # updates the open assistant row and clears its id, so a remainder
        # or a retract-and-resend after that write would start a second row
        # that is never sealed.
        already = streamed.strip()
        if already and final.startswith(already):
            # A draft from an earlier round can still sit above this one
            # (#259: the worked steps, then a short wrap-up). DONE replaces
            # the bubble, so the reply has to carry it or the steps vanish.
            kept = _kept_draft(self._painted, already)
            remainder = final[len(already) :]
            if remainder.strip():
                await self._publish_delta(remainder)
            if kept and not _restates(kept, final):
                final = f"{kept}\n\n{final}"
        else:
            await self._retract()
            await self._publish_delta(final)

        self.memory.add("assistant", final, note=note)

        self.terminal_sent = True
        self._painted = ""
        self._somatic_emitted = False
        if self._timer is not None:
            blurb = self._timer.finish("ok")
            await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
        voice = self.config.get("voice", {})
        will_speak = (
            bool(voice.get("enabled"))
            and bool(voice.get("tts", {}).get("enabled", True))
            and getattr(self, "_turn_source", "chat") != "mobile"
        )
        # speak tells the UI that a spoken reply follows. Streaming TTS may
        # already have armed on the first clip; this covers the gap when the
        # first sentence was held until VOICE_SPEAK. Other producers of
        # ASSISTANT_DONE (slash commands, the cancel notice) omit it.
        done_payload: dict[str, Any] = {"text": final, "speak": will_speak}
        if unverified:
            done_payload["unverified"] = unverified
        await self.bus.publish(Event(EventType.ASSISTANT_DONE, done_payload))
        # The answer goes out as written. Reducing it to something speakable is
        # the voice service's job, not the loop's: the bus carries the real
        # text, and only the branch that ends in a speaker changes it.
        if will_speak:
            await self.bus.publish(Event(EventType.VOICE_SPEAK, {"text": final}))

    async def _hold_if_paused(self) -> None:
        """Freeze between steps while the Drive strip is on Pause."""
        while self.is_paused() and not self.is_cancelled():  # noqa: ASYNC110
            await asyncio.sleep(0.12)
        if self.is_cancelled():
            raise _StoppedError

    async def _await_your_turn(self, kind: str, *, tool_name: str = "browser") -> None:
        """Hold until the wall is gone (captcha/login/uac) or they hit Go."""
        from arelis.browser.hold import is_paused, set_paused

        tool = self.tools.get("browser") if tool_name == "browser" else None
        session = getattr(tool, "session", None)
        auto = tool_name == "browser" and kind in {"captcha", "login"}
        auto_uac = tool_name == "desktop" and kind == "uac"
        while not self.is_cancelled():
            if not is_paused() and not self.is_paused():
                return
            cleared = False
            if auto and session is not None:
                probe = getattr(session, "probe_wall", None)
                wall = None
                if callable(probe):
                    try:
                        wall = await probe()
                    except Exception:
                        # Best-effort wall probe; stay paused until user resumes or wall clears.
                        wall = None
                cleared = wall is None
            elif auto_uac:
                from arelis.desktop.sanctuary import is_uac_title
                from arelis.desktop.windows import foreground_title

                cleared = not is_uac_title(foreground_title())
            if cleared:
                set_paused(False)
                await self.bus.publish(
                    Event(
                        EventType.TURN_RESUME,
                        {"reason": "wall_cleared", "kind": kind},
                    )
                )
                will_speak_fn = getattr(self, "_voice_lane_will_speak", None)
                if (
                    callable(will_speak_fn)
                    and will_speak_fn()
                    and bool((self.config or {}).get("_speak_replies"))
                ):
                    await self.bus.publish(
                        Event(EventType.VOICE_SPEAK, {"text": "Got it, continuing."})
                    )
                return
            await asyncio.sleep(0.8)
        raise _StoppedError

    def _on_watch_hit(self, data: dict[str, Any]) -> None:
        """Background watch hit, STATUS so Drive / notify update after the turn."""
        line = str(data.get("output") or "Watch hit.")
        self.bus.publish_nowait(
            Event(
                EventType.STATUS,
                {
                    "message": line,
                    "watch_hit": True,
                    "url": str(data.get("url") or ""),
                    "title": str(data.get("title") or ""),
                    "output": line,
                },
            )
        )

    async def _cancel_notice(self) -> None:
        """End a stopped turn, keeping whatever was already written.

        Discarding a half-finished answer is the wrong default: the user pressed
        stop because they had seen enough, not because they wanted it erased.
        The partial text is deliberately not added to memory, since a truncated
        answer is a poor thing for the next turn to build on.
        """
        if self.terminal_sent:
            return
        browser = self.tools.get("browser")
        session = getattr(browser, "session", None)
        cancel = getattr(session, "cancel_watch", None)
        if callable(cancel):
            cancel()
        self.terminal_sent = True
        partial = self._painted.strip()
        self._painted = ""
        self._somatic_emitted = False
        from arelis.i18n import tr

        word = tr("Stopped.")
        text = f"{partial}\n\n_{word}_" if partial else word
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive):
            archive(text, seal=True)
        # publish_nowait, not publish: this also runs while a CancelledError is
        # propagating, and anything that suspends there can be interrupted
        # again, which would lose the terminal event and hang the composer.
        self.bus.publish_nowait(Event(EventType.THINKING, {"text": "cancelled"}))
        self.bus.publish_nowait(Event(EventType.ASSISTANT_DONE, {"text": text}))
        self.memory.mark_last_user_cancelled()

    async def _publish_error(self, message: str, *, detail: str = "") -> None:
        self.terminal_sent = True
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive) and self._painted.strip():
            archive(self._painted, seal=True)
        self._painted = ""
        self._somatic_emitted = False
        if detail:
            await self.bus.publish(Event(EventType.THINKING, {"text": detail}))
        if self._timer is not None:
            blurb = self._timer.finish("error")
            await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
        payload: dict[str, Any] = {"message": message}
        if detail:
            payload["detail"] = detail
        await self.bus.publish(Event(EventType.ERROR, payload))
