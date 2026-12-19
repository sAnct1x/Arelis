from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime  # noqa: F401
from typing import TYPE_CHECKING, Any

from arelis.core.agent_loop_compaction import _AgentLoopCompactionMixin
from arelis.core.agent_loop_constants import (  # noqa: F401
    _BROWSER_WANDER,
    _CHAT_MAX_TOKENS,
    _CLOSE_NUDGE,
    _CLOSE_PARTIAL,
    _CUT_SHORT_NOTE,
    _DAILY_WANDER,
    _DRAFT_TERM,
    _FILE_ANSWER_TOOLS,
    _HIDE_WANDER_FOR,
    _HISTORY_MIN_RECENT,
    _JS_SHELL_BROWSER_NOTICE,
    _LOCAL_STORE,
    _MAX_PROPOSED_FACTS,
    _MAX_SUMMARY_CHARS,
    _MAX_THINK_CHARS,
    _MAX_THINKING_SNIPPET,
    _MAX_TOOL_NUDGES,
    _OUTBOUND_LOCK,
    _RESTATED_SHARE,
    _RETRY_NOTE,
    _SEE_NO_SMS_REDIRECT,
    _SEE_TOOLS,
    _SMS_WANDER,
    _SPEAK_TOOL_OUTPUT_CHARS,
    _STREAM_DECIDE_CHARS,
    _SUMMARY_RESERVE_TOKENS,
    _SUMMARY_SYSTEM,
    _SUMMARY_USER,
    _TOOL_ARG_LABELS,
    _TOOL_FREE_NUDGE,
    _TOOL_ROUND_HINT,
    _WEATHER_WANDER,
    _WEB_TOOLS,
    _WRITE_AFTER_ALGEBRA_NOTICE,
    _WRITE_AFTER_CALC_NOTICE,
    _WRITE_AFTER_PAGE_NOTICE,
    _WRITE_AFTER_THINK_NOTICE,
    _WRITE_AFTER_TOOL_NOTICE,
    STATIC_TOOL_POLICY,
    TOOL_POLICY,
    ConfirmFn,
    _CloseError,
    _StoppedError,
    append_tool_free_nudge,
    static_prefix_text,
    static_system_prefix,
    write_after_algebra_notice,
)
from arelis.core.agent_loop_finish import _AgentLoopFinishMixin
from arelis.core.agent_loop_helpers import (  # noqa: F401
    _draft_terms,
    _drop_prompt_block,
    _group_rows,
    _group_tokens,
    _hide_daily_wander,
    _is_openai_content_parts,
    _is_tool_object_400,
    _kept_draft,
    _LiveAnswer,
    _native_tool_call,
    _normalize_tool_messages,
    _offer_expected,
    _pin_tool_round_hint,
    _place_turn_tail,
    _restates,
    _tool_arg_progress_line,
    _tool_followup_fallback,
    _tool_intent_label,
    _with_round_gap,
    now_line,
    should_redirect_wander_to_sms,
    theme_line,
    theme_reply_if_needed,
)
from arelis.core.agent_loop_stream import _AgentLoopStreamMixin
from arelis.core.agent_loop_turns import _AgentLoopTurnsMixin
from arelis.core.bus import EventBus
from arelis.core.context import TokenRatios
from arelis.core.events import Event, EventType
from arelis.core.look import LookTurn
from arelis.core.memory import SessionMemory
from arelis.core.turn_context import TurnContext
from arelis.core.turn_telemetry import TurnTimer
from arelis.tools.base import ToolRegistry

if TYPE_CHECKING:
    from arelis.llm.router import ModelRole, ModelRouter

log = logging.getLogger(__name__)


class AgentLoop(
    _AgentLoopCompactionMixin,
    _AgentLoopStreamMixin,
    _AgentLoopTurnsMixin,
    _AgentLoopFinishMixin,
):
    """One user turn: alternate model steps and tool calls until an answer.

    Invariants the rest of the app relies on:
    - Exactly one terminal event per turn (ASSISTANT_DONE or ERROR). The desktop
      UI clears its busy state on those, so an early return without one leaves
      the composer disabled. terminal_sent records that it happened, so the
      orchestrator does not add a second one on top.
    - Answer text is streamed as it arrives. A native tool call leaves that
      draft on screen until the final answer replaces it. A call parsed from
      the text is retracted. A plain re-ask retracts that draft only to
      swap in a short wait note, so the bubble is never empty.
      ASSISTANT_RETRACT is also for a failed stream, and a final answer
      that does not extend what was already painted. The next round's
      text starts a new paragraph when a draft is still up.
    - Confirmation is requested before a write or image call, never after.
    """

    def __init__(
        self,
        bus: EventBus,
        router: ModelRouter,
        tools: ToolRegistry,
        memory: SessionMemory,
        persona: str,
        config: dict[str, Any],
        *,
        request_confirm: ConfirmFn,
        is_cancelled: Callable[[], bool],
        is_paused: Callable[[], bool] | None = None,
    ) -> None:
        self.bus = bus
        self.router = router
        if hasattr(router, "think_sink"):
            router.think_sink = self._publish_think_stream
        self.tools = tools
        # The registry outlives this loop. A later turn builds a new loop
        # and must still see the groups load_tools recorded.
        shared = getattr(self.tools, "loaded_groups", None)
        self.loaded_groups: list[str] = shared if isinstance(shared, list) else []
        self.memory = memory
        self.persona = persona
        self.config = config
        self.request_confirm = request_confirm
        self.is_cancelled = is_cancelled
        self.is_paused = is_paused or (lambda: False)
        agent = config.get("agent") or {}
        self._default_max_rounds = int(agent.get("max_rounds", 8))
        self.max_rounds = self._default_max_rounds
        self.tool_output_chars = int(agent.get("tool_output_chars", 14000))
        self.confirm_writes = bool(agent.get("confirm_writes", True))
        self.confirm_image = bool(agent.get("confirm_image", True))
        self.confirm_send = bool(agent.get("confirm_send", True))
        self.confirm_browser = bool(agent.get("confirm_browser", True))
        self.confirm_desktop = bool(agent.get("confirm_desktop", True))
        self.confirm_vision = bool(agent.get("confirm_vision", True))
        self.confirm_run = bool(agent.get("confirm_run", True))
        self.ask_is_grant = bool(agent.get("ask_is_grant", True))
        run_tool = self.tools.get("run_script")
        if run_tool is not None:
            run_tool.is_cancelled = is_cancelled
        vision_tool = self.tools.get("vision")
        if vision_tool is not None:
            vision_tool.is_cancelled = is_cancelled
        image_tool = self.tools.get("image")
        if image_tool is not None:
            image_tool.is_cancelled = is_cancelled
        self.json_fallback = bool(agent.get("json_fallback", True))
        self.terminal_sent = False
        # First model token, thinking chunk, tool call, or argument progress
        # of this turn. Voice merge is allowed only while this is still false.
        self.model_started = False
        self._cut_short_noted = False
        self._tool_arg_line = ""
        # Set when a continuation cancels this call to rerun it combined.
        # The cancel must not paint "Stopped."
        self.restart_quietly = False
        # Tools that have actually run this turn. The orchestrator reads this
        # while building a confirm card, to warn when a send is being approved
        # in the same turn that read the inbox.
        self.tools_used: set[str] = set()
        # Set from agenda create results this turn. _finish uses them so a
        # reply cannot say the event was added after every create failed.
        self._agenda_create_ok = False
        self._agenda_create_failed = False
        self._agenda_create_where = ""
        self._image_ready_ok = False
        # What is currently painted in the chat bubble, so a hard cancel can
        # keep it instead of replacing a half-written answer with "Stopped."
        self._painted = ""
        self._somatic_emitted = False
        # The next publish of a later round inserts a blank line when this
        # is set. A tool round that keeps the draft sets it. A retract clears it.
        self._round_gap = False
        # One line per tool call, carried into memory so the next turn knows
        # which file was written or which page was read.
        self._trace: list[str] = []
        # Last Horizons distance summary this turn. _finish uses it so a
        # later reply cannot invent a closest or farthest.
        self._horizons_distance_text = ""
        self._horizons_distance_ask = ""
        # Learned chars-per-token per model. Starts at 4.0 and corrects from
        # prompt_eval_count so fit_messages does not stay a permanent guess.
        self._token_ratios = TokenRatios()
        self._timer: TurnTimer | None = None
        self._look: LookTurn | None = None
        self._turn_source = "chat"
        self._receipts: list[dict[str, Any]] = []
        self._expected_tools: set[str] = set()
        self._turn_role: ModelRole | None = None
        self._escalated = False
        self._turn_num_ctx: int | None = None
        self._last_round_thinking = False
        # Thinking from the round in progress. dispatch_calls copies it
        # onto the tool-call row so the next request can send it back.
        self._round_reasoning = ""
        self._fail_replan_used = False
        # After a tool error the next model step must retry or answer, not
        # spend a thinking budget that keeps the hung clock alive.
        self._think_off_next = False
        self._active_plan = None
        # Ceiling asked for a close. _in_close means that pass is running,
        # so the same flag does not abort the answer it just asked for.
        self._close_requested = False
        self._in_close = False
        # Set when a close lands on a step that already has complete calls.
        # The close pass reads it so that work is not replaced by the partial.
        self._close_kept_calls = False
        self._active_turn: TurnContext | None = None
        from arelis.browser.live import set_hit_sink

        set_hit_sink(self._on_watch_hit)

    async def run(
        self,
        text: str,
        role: ModelRole,
        *,
        source: str = "chat",
        route_reason: str = "default",
        stopped_ask: str = "",
        typed_text: str | None = None,
        staged_files: Any = None,
    ) -> None:
        try:
            await self._run(
                text,
                role,
                source=source,
                route_reason=route_reason,
                stopped_ask=stopped_ask,
                typed_text=typed_text,
                staged_files=staged_files,
            )
        except _StoppedError:
            if self.restart_quietly:
                self.restart_quietly = False
                self.terminal_sent = True
                return
            if self._timer is not None:
                blurb = self._timer.finish("stopped")
                await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
            await self._cancel_notice()
        except asyncio.CancelledError:
            # A continuation is restarting this call. Do not paint
            # "Stopped." and do not mark the fragment cancelled. That row
            # stays, and the next voice turn reads it with the new line.
            if self.restart_quietly:
                self.restart_quietly = False
                self.terminal_sent = True
                raise
            # Hard cancel from the stop button. Close the turn out properly on
            # the way past so the UI is not left with an orphaned draft, then
            # let the cancellation continue up to the orchestrator.
            if self._timer is not None:
                blurb = self._timer.finish("cancelled")
                await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
            await self._cancel_notice()
            raise
        finally:
            from arelis.look_scratch import keep_look_files, sweep_look_scratch

            sweep_look_scratch(keep=keep_look_files(text))

    async def _run(
        self,
        text: str,
        role: ModelRole,
        *,
        source: str = "chat",
        route_reason: str = "default",
        stopped_ask: str = "",
        typed_text: str | None = None,
        staged_files: Any = None,
    ) -> None:
        self._horizons_distance_text = ""
        self._horizons_distance_ask = ""
        self._last_sent_messages = None
        self._close_kept_calls = False
        ctx = await self._prepare_turn(
            text,
            role,
            source=source,
            route_reason=route_reason,
            stopped_ask=stopped_ask,
            typed_text=typed_text,
            staged_files=staged_files,
        )
        if ctx is None:
            return
        self._active_turn = ctx
        try:
            if await self._maybe_voice_lane(ctx):
                return
            for round_i in range(1, self.max_rounds + 1):
                if self._wants_close():
                    await self._close_from_gathered(ctx)
                    return
                try:
                    if await self._run_round(ctx, round_i):
                        return
                except _CloseError:
                    await self._close_from_gathered(ctx)
                    return
            if self._wants_close():
                await self._close_from_gathered(ctx)
                return
            await self._force_final_answer(ctx)
        finally:
            self._active_turn = None

    def request_close(self) -> None:
        """Finish from work already in hand. Stop still cancels outright."""
        if self._in_close or self.terminal_sent:
            return
        self._close_requested = True

    def _wants_close(self) -> bool:
        return bool(self._close_requested) and not self._in_close

    async def _close_from_gathered(self, ctx: TurnContext) -> None:
        """One pass, no more searches. Document only if they asked for a file."""
        from arelis.core.loop_helpers import chart_only_failure

        # A chart that never drew does not need another model pass. That
        # pass is what used to end as "I did not finish every source."
        reply = chart_only_failure(ctx.ledger, self)
        if reply:
            self._in_close = True
            self._close_requested = False
            await self._finish(reply, ctx.sources, streamed="")
            return
        self._in_close = True
        self._close_requested = False
        await self.bus.publish(
            Event(EventType.THINKING, {"text": "closing with what I have"})
        )
        nudge = _CLOSE_NUDGE
        from arelis.core.turn_scratch import read_back_still_owed

        if read_back_still_owed(ctx.text, getattr(self, "_trace", ())):
            nudge = (
                nudge
                + " They asked to read a file back. That one workspace read"
                " is still allowed. Call workspace with action read on that"
                " file, then quote what it says. Do not call anything else."
            )
        ctx.messages.append({"role": "user", "content": nudge})
        done = await self._run_round(ctx, self.max_rounds + 1)
        # Native tools rejected: one JSON-fallback pass, still inside the close.
        if not done and not self.terminal_sent and ctx.fallback_mode:
            done = await self._run_round(ctx, self.max_rounds + 1)
        if done:
            return
        if ctx.last_ok_tool_name == "document" and ctx.last_ok_tool_out:
            note = _tool_followup_fallback(
                ctx.last_ok_tool_out,
                ctx.last_ok_tool_name,
                ask=ctx.text,
                data=ctx.last_ok_tool_data,
            )
        else:
            note = _CLOSE_PARTIAL
        await self._finish(note, ctx.sources, streamed="")

    async def _prepare_turn(
        self,
        text: str,
        role: ModelRole,
        *,
        source: str = "chat",
        route_reason: str = "default",
        stopped_ask: str = "",
        typed_text: str | None = None,
        staged_files: Any = None,
    ) -> TurnContext | None:
        from arelis.core.turn_prepare import prepare_turn

        return await prepare_turn(
            self,
            text,
            role,
            source=source,
            route_reason=route_reason,
            stopped_ask=stopped_ask,
            typed_text=typed_text,
            staged_files=staged_files,
        )

    async def _run_round(self, ctx: TurnContext, round_i: int) -> bool:
        from arelis.core.turn_round import run_round

        return await run_round(self, ctx, round_i)


from arelis.core.loop_helpers import (  # noqa: E402, F401
    _EMPTY_REPLY_NOTICE,
    _EVIDENCE_KINDS,
    _MALFORMED_CALL_NOTICE,
    _NEWS_FRESH_MARKERS,
    _PROJECT_CONTEXT_SKILLS,
    _PROJECT_CONTEXT_TOOLS,
    _ROUND_LIMIT_NOTICE,
    _SKIP_NOTICE,
    _TODAY_NEWS,
    _TRANSIENT_FACT_MARKERS,
    _answer_has_quote_span,
    _append_fact,
    _append_sources,
    _exactness_finish_refuse,
    _format_transcript,
    _looks_like_durable_fact,
    _parse_summary_response,
    _tool_fail_fingerprint,
    _turn_requested_tools,
    _wants_project_context,
    decide_mid_turn_escalate,
    disconnected_integration_reply,
    round_limit_notice,
    should_offer_tools,
    turn_expects_tool_round,
    wants_fresh_page_ask,
)
