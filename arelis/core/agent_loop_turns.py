"""Voice lane, look-turn tracking, mid-turn escalation, and forced-final mixin."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from arelis.core.agent_loop_constants import _CloseError, _StoppedError, append_tool_free_nudge
from arelis.core.events import Event, EventType
from arelis.core.json_tools import parse_fallback_payload, strip_thinking_text
from arelis.core.look import (
    LookTurn,
    build_see_record,
    frame_sha256,
    inspect_ocr_text,
    look_answer_refuse,
    look_receipt,
    next_look_call,
    ocr_deferral,
)
from arelis.core.loop_helpers_finish import (
    _exactness_finish_refuse,
    _turn_requested_tools,
    round_limit_notice,
)
from arelis.core.loop_helpers_routing import decide_mid_turn_escalate
from arelis.core.receipts import append_action_ledger, format_action_receipt
from arelis.core.turn_context import TurnContext
from arelis.llm.errors import classify_turn_failure
from arelis.llm.router import ModelRole

if TYPE_CHECKING:
    from arelis.core.bus import EventBus
    from arelis.core.memory import SessionMemory
    from arelis.core.turn_telemetry import TurnTimer
    from arelis.llm.router import ModelRouter


class _AgentLoopTurnsMixin:
    """Voice-lane first pass, look-turn receipts, escalation, and final fallback."""

    if TYPE_CHECKING:
        bus: EventBus
        router: ModelRouter
        memory: SessionMemory
        config: dict[str, Any]
        max_rounds: int
        json_fallback: bool
        tools_used: set[str]
        _timer: TurnTimer | None
        _look: LookTurn | None
        _turn_source: str
        _receipts: list[dict[str, Any]]
        _trace: list[str]
        _expected_tools: set[str]
        _turn_role: ModelRole | None
        _escalated: bool
        _in_close: bool
        _close_requested: bool

        async def _retract(self) -> None: ...
        async def _publish_error(self, message: str, *, detail: str = "") -> None: ...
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
        ) -> tuple[str, list[dict[str, Any]], str]: ...
        async def _finish(
            self,
            text: str,
            sources: list[tuple[str, str]],
            *,
            streamed: str = "",
            fallback_text: str = "",
            passthrough_tool: str = "",
        ) -> None: ...

    def _voice_lane_will_speak(self) -> bool:
        """Same gate _finish uses before it hands a reply to the speaker."""
        voice = self.config.get("voice") or {}
        tts = voice.get("tts") if isinstance(voice, dict) else None
        tts_on = True if not isinstance(tts, dict) else bool(tts.get("enabled", True))
        return (
            bool(voice.get("enabled"))
            and tts_on
            and getattr(self, "_turn_source", "chat") != "mobile"
        )

    async def _speak_voice_lane_filler(self) -> None:
        """Speak a short line before the tool loop. Not stored as the answer."""
        from arelis.core.voice_lane import filler_text

        line = filler_text(self.config)
        await self.bus.publish(
            Event(EventType.THINKING, {"text": f"voice_lane filler={line}"})
        )
        if not self._voice_lane_will_speak():
            return
        await self.bus.publish(Event(EventType.VOICE_SPEAK, {"text": line}))

    async def _maybe_voice_lane(self, ctx: TurnContext) -> bool:
        """Run the short spoken first pass. True when the turn is already finished.

        A direct answer ends the turn here. A tool signal speaks a filler and
        leaves the already-prepared full-tool context for the normal loop.
        Spoken turns that already expect a tool skip the probe, speak the
        same filler, and keep today's tool request so the schema prefix
        stays warm.
        """
        from arelis.core.voice_lane import (
            VOICE_LANE_MAX_TOKENS,
            build_first_pass_messages,
            first_pass_needs_tool,
            should_run_first_pass,
            should_speak_routed_filler,
        )

        if getattr(self, "_look", None) is not None:
            return False
        if should_speak_routed_filler(ctx, self.config) and not should_run_first_pass(
            ctx, self.config
        ):
            await self._speak_voice_lane_filler()
            if self._timer is not None:
                self._timer.mark("voice_lane", result="routed")
            return False
        if not should_run_first_pass(ctx, self.config):
            return False
        messages = await build_first_pass_messages(self, ctx)
        try:
            raw, tool_calls, _streamed = await self._stream_round(
                self._turn_role,
                messages,
                None,
                round_n=0,
                expect_tools=False,
                hold_paint=True,
                num_predict=VOICE_LANE_MAX_TOKENS,
            )
        except (_StoppedError, asyncio.CancelledError, _CloseError):
            raise
        except Exception as exc:
            await self._retract()
            failure = classify_turn_failure(
                exc,
                model=self.router.model_for(self._turn_role),
                role=str(self._turn_role or ""),
                config=self.config,
                backend=getattr(self.router, "provider", None),
            )
            await self._publish_error(failure.chat, detail=failure.detail)
            return True
        content = strip_thinking_text(raw)
        if tool_calls or first_pass_needs_tool(content):
            await self._retract()
            await self._speak_voice_lane_filler()
            if self._timer is not None:
                self._timer.mark("voice_lane", result="handoff")
            return False
        if self._timer is not None:
            self._timer.mark("voice_lane", result="answer")
        await self._finish(content, ctx.sources, streamed="")
        return True

    async def _force_final_answer(self, ctx: TurnContext) -> None:
        """Last round after the loop has spent its budget.

        The tool list stays. The last line tells the model to answer in words.
        A tool call on this round is ignored.
        """
        # Already a wrap-up. Do not let a late ceiling abort this stream.
        self._in_close = True
        self._close_requested = False
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {"text": f"max rounds ({self.max_rounds}) reached, forcing answer"},
            )
        )
        force_msgs = [
            *ctx.messages,
            {
                "role": "user",
                "content": (
                    "Stop calling tools. Provide your best final answer now "
                    "from the information gathered. If the pages you opened "
                    "were listicles or thin, say the sources were weak, do "
                    "not rank or declare a winner from them. If you lack a "
                    "tool warrant for a precise or contingent claim, say you "
                    "do not know."
                ),
            },
        ]
        append_tool_free_nudge(force_msgs)
        try:
            raw_final, _ignored_calls, streamed = await self._stream_round(
                self._turn_role,
                force_msgs,
                ctx.chat_tools or None,
                round_n=self.max_rounds + 1,
                expect_tools=False,
            )
        except (_StoppedError, asyncio.CancelledError):
            raise
        except Exception as exc:
            await self._retract()
            failure = classify_turn_failure(
                exc,
                model=self.router.model_for(self._turn_role),
                role=str(self._turn_role or ""),
                config=self.config,
                backend=getattr(self.router, "provider", None),
            )
            await self._publish_error(failure.chat, detail=failure.detail)
            return

        final_content = strip_thinking_text(raw_final)
        # Force-final often arrives as {"final":"..."} after JSON-fallback
        # prompting; unwrap before shipping so the user never sees the envelope.
        if self.json_fallback:
            parsed_final = parse_fallback_payload(final_content, strict=False)
            if parsed_final and parsed_final["kind"] == "final":
                final_content = parsed_final["text"]
                streamed = ""
        refuse = _exactness_finish_refuse(
            final_content,
            exact_need=ctx.exact_need,
            ledger=ctx.ledger,
            numeric_gate=ctx.numeric_gate,
            evidence_gate=ctx.evidence_gate,
            send_path=ctx.is_send_path(self._expected_tools),
            declined_tools=ctx.declined_tools,
            declined_calls=ctx.declined_calls,
            requested_tools=_turn_requested_tools(self, ctx),
            messages=ctx.messages,
        )
        if refuse is None:
            refuse = self._look_refuse(final_content)
        if refuse is not None:
            await self._retract()
            if self._timer is not None:
                self._timer.mark("exactness", gate="refuse", reason="max_rounds")
            await self._finish(refuse, ctx.sources, streamed="")
            return

        await self._finish(
            final_content,
            ctx.sources,
            streamed=streamed,
            fallback_text=round_limit_notice(
                self.max_rounds,
                last_fail_tool=ctx.last_fail_tool_name,
                last_fail_error=ctx.last_fail_tool_out,
            ),
        )

    def _look_refuse(self, content: str) -> str | None:
        look = self._look
        if look is None:
            return None
        return look_answer_refuse(
            content, act=look.intent.act, record=look.record
        )

    def _note_look_tool(
        self,
        name: str,
        args: dict[str, Any],
        result: Any,
        data_dict: dict[str, Any] | None,
    ) -> None:
        look = self._look
        if look is None:
            return
        data_dict = data_dict or {}
        args = args or {}
        if name == "camera":
            look.camera_snaps += 1
            path = str(data_dict.get("path") or "").strip()
            if path:
                look.path = path.replace("\\", "/")
                look.sha = frame_sha256(look.path)
            return
        if name == "ocr":
            look.ocr_done = True
            empty = bool(data_dict.get("empty"))
            mean_conf = data_dict.get("mean_conf")
            conf = float(mean_conf) if isinstance(mean_conf, (int, float)) else None
            raw = str(result.output or "")
            if empty:
                body = ""
            elif "chars):\n" in raw:
                body = raw.split("chars):\n", 1)[1]
            else:
                body = raw
            inspect = inspect_ocr_text(body, mean_conf=conf)
            look.ocr_text = inspect.text
            look.deferral = ocr_deferral(inspect)
            path = str(data_dict.get("path") or args.get("path") or look.path)
            if path:
                look.path = path.replace("\\", "/")
                look.sha = look.sha or frame_sha256(look.path)
        elif name == "vision":
            look.vision_done = True
            look.vl_text = str(result.output or "").strip()
            path = str(data_dict.get("path") or args.get("path") or look.path)
            if path:
                look.path = path.replace("\\", "/")
                look.sha = look.sha or frame_sha256(look.path)
        nxt = next_look_call(
            look.intent,
            path=look.path,
            camera_done=look.camera_snaps > 0 or bool(look.path),
            ocr_done=look.ocr_done,
            vision_done=look.vision_done,
            deferral=look.deferral,
        )
        if nxt is None and (look.ocr_done or look.vision_done):
            look.record = build_see_record(look)

    def _emit_look_receipt_if_ready(self) -> None:
        look = self._look
        if look is None or look.receipt_done or look.record is None:
            return
        nxt = next_look_call(
            look.intent,
            path=look.path,
            camera_done=look.camera_snaps > 0 or bool(look.path),
            ocr_done=look.ocr_done,
            vision_done=look.vision_done,
            deferral=look.deferral,
        )
        if nxt is not None:
            return
        look.receipt_done = True
        row = look_receipt(
            look.record,
            allow_count=look.allow_count if look.grant_minted else 0,
        )
        self._receipts.append(row)
        receipt_line = format_action_receipt(row)
        self._trace.append(receipt_line)
        if self._timer is not None:
            self._timer.mark("receipt", action="look", ok=True)
        session_id = None
        sink = getattr(self.memory, "sink", None)
        if sink is not None:
            session_id = getattr(sink, "session_id", None)
        append_action_ledger(row, session_id=session_id)

    async def _maybe_escalate(
        self,
        text: str,
        *,
        round_i: int,
        agent_cfg: dict[str, Any],
    ) -> bool:
        """Once per turn: fast → research when expected tools never fire."""
        target = decide_mid_turn_escalate(
            role=self._turn_role,
            text=text,
            round_i=round_i,
            expected=self._expected_tools,
            tools_used=self.tools_used,
            already_escalated=self._escalated,
            escalate_after_rounds=int(agent_cfg.get("escalate_after_rounds", 2)),
            enabled=bool(agent_cfg.get("mid_turn_escalate", True)),
        )
        if target is None:
            return False
        prev_model = self.router.model_for(self._turn_role)
        self._escalated = True
        self._turn_role = target
        new_model = self.router.model_for(target)
        await self.router.ensure_role(target, force=True)
        self.router.mark_sticky(target)
        if self._timer is not None:
            self._timer.mark(
                "escalate",
                from_role="fast",
                to_role=target,
                round=round_i,
                expected=",".join(sorted(self._expected_tools)) or "-",
            )
        await self.bus.publish(
            Event(
                EventType.MODEL_SWITCH,
                {
                    "from": prev_model,
                    "to": new_model,
                    "role": target,
                    "reason": "mid_turn_escalate",
                },
            )
        )
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {"text": f"escalate  fast → {target}  (no expected tools yet)"},
            )
        )
        await self.bus.publish(
            Event(
                EventType.STATUS,
                {"message": f"Escalating to `{target}` model for this turn"},
            )
        )
        return True

    async def _explain_missing_send_sms(self, available_all: set[str]) -> None:
        """Say why a ready SMS cannot be sent, instead of answering in prose.

        There are only two reasons and they need different fixes, so guessing
        wastes an evening: either the tool was never registered because the
        Android Notify credentials are absent, or it is registered and this turn
        hid it because the utterance did not read as a send.
        """
        if "send_sms" in available_all:
            reason = (
                "send_sms is registered but hidden for this turn by the tool "
                "subset, the utterance did not read as an outbound send."
            )
        else:
            reason = (
                "send_sms is not registered: the Android Notify SMS account is "
                "missing (data/secrets.yaml → sms.base_url, sms.username, and "
                "the password or ARELIS_SMS_PASSWORD)."
            )
        await self.bus.publish(Event(EventType.THINKING, {"text": f"sms  {reason}"}))
        await self.bus.publish(Event(EventType.STATUS, {"message": reason}))
