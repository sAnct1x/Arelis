"""One model/tool round. AgentLoop._run_round is a lazy delegate.

``run_round`` coordinates: escalate, stream (or preinject), then
``apply_no_call_path`` (nudge / inject / finish) and ``dispatch_calls``
(confirm / execute) in turn_dispatch. Rebound state rides on a
``RoundScratch`` (turn_scratch), so an early return or a raise still hands
the next stage what this one decided. Helpers stay defined on agent_loop
so existing tests that import them do not move.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from arelis.core.agent_loop import (
    _CLOSE_PARTIAL,
    _WRITE_AFTER_TOOL_NOTICE,
    _CloseError,
    _is_tool_object_400,
    _native_tool_call,
    _normalize_tool_messages,
    _StoppedError,
    _tool_followup_fallback,
    append_tool_free_nudge,
)
from arelis.core.events import Event, EventType
from arelis.core.failure_copy import (
    answer_is_raw_tool_line,
    followup_passthrough_tool,
    replace_raw_tool_line,
)
from arelis.core.json_tools import (
    extract_native_tool_calls,
    parse_fallback_payload,
    parse_text_tool_call,
    strip_thinking_text,
)
from arelis.core.loop_helpers import chart_only_failure
from arelis.core.native_tool_calling import native_tool_calling
from arelis.core.tool_subset import is_research_mode, turn_round_budget
from arelis.core.tool_surface import apply_expected, base_surface
from arelis.core.turn_context import TurnContext
from arelis.core.turn_dispatch import dispatch_calls
from arelis.core.turn_round_helpers import (  # noqa: F401
    _CHAIN_STILL_OPEN,
    _CHECKING_AGAIN,
    _DISCARDED_CALL,
    _SIDE_EFFECT_FREE,
    _append_assistant_round,
    _ask_for_next_step,
    _ask_for_tool_writeup,
    _asked_to_continue,
    _chain_continue_notice,
    _keep_bubble_on_retry,
    _keeps_draft_on_reask,
    _record_discarded_round,
    _write_round,
)
from arelis.core.turn_round_nocall import apply_no_call_path
from arelis.core.turn_scratch import (
    RoundScratch,
    close_tools_after_progress,
    closing_call_ok,
    closing_tool_names,
    named_tools_owed,
)
from arelis.llm.errors import classify_turn_failure, is_vram_failure
from arelis.tools.pdf_pages import ink_vision_walk


async def run_round(loop: Any, ctx: TurnContext, round_i: int) -> bool:
    """One model/tool step. True means the turn is over."""
    # Only the names this coordinator rebinds, or that the write-back below
    # has to have bound before the first await. Everything else the round
    # needs is read off ``ctx`` when the scratch is built.
    text = ctx.text
    role = loop._turn_role
    agent_cfg = ctx.agent_cfg
    available_all = ctx.available_all
    available = ctx.available
    visible = ctx.visible
    tool_names = ctx.tool_names
    sources = ctx.sources
    messages = ctx.messages
    offer_tools = ctx.offer_tools
    chat_tools = ctx.chat_tools
    research_mode = ctx.research_mode
    exact_need = ctx.exact_need
    sms_preinject = ctx.sms_preinject
    email_preinject = ctx.email_preinject
    weather_preinject = ctx.weather_preinject
    agenda_preinject = ctx.agenda_preinject
    calculator_preinject = ctx.calculator_preinject
    units_preinject = ctx.units_preinject
    browser_preinject = ctx.browser_preinject
    tile_preinject = ctx.tile_preinject
    workspace_preinject = ctx.workspace_preinject
    run_script_preinject = ctx.run_script_preinject
    r: RoundScratch | None = None
    try:
        await loop._hold_if_paused()

        # A close is one answer from work already in hand, not a model swap
        # and not another search.
        escalated = False
        if not getattr(loop, "_in_close", False):
            escalated = await loop._maybe_escalate(
                text,
                round_i=round_i,
                agent_cfg=agent_cfg,
            )
        role = loop._turn_role
        model = loop.router.model_for(role)
        if escalated:
            research_mode = is_research_mode(role, text)
            loop.max_rounds = max(
                loop.max_rounds,
                turn_round_budget(role, text, agent_cfg, loop._default_max_rounds),
            )
            # active_room was always in scope here; the escalate copy of this
            # just never passed it, so a room's skills survived round one and
            # not round two.
            available, visible = base_surface(
                loop,
                available_all,
                role=role,
                text=text,
                agent_cfg=agent_cfg,
                active_room=ctx.active_room,
            )
            available, visible = apply_expected(
                loop, available, text=text, available_all=available_all
            )
            from arelis.core.tool_surface import session_tool_schemas

            chat_tools = session_tool_schemas(loop.tools, agent_cfg)
            ctx.tool_names.clear()
            ctx.tool_names.update(visible)
            ctx.chat_tools = chat_tools
            ctx.available = set(available)
            ctx.visible = set(visible)
            ctx.research_mode = research_mode
            tool_names = ctx.tool_names

        if round_i > 1 and (
            ctx.email_sent_ok
            or ctx.agenda_create_ok
            or ctx.agenda_open_read_ok
            or ctx.calculator_ok
            or ctx.units_ok
            or ctx.tile_ok
            or ctx.inspect_ok
            or ctx.run_script_ok
            or bool(ctx.sms_sent)
            or ctx.page_write_nudge_used
            or ctx.algebra_write_nudge_used
            or ctx.tool_answer_nudge_used
        ):
            # Only strip tools if all exactness needs are satisfied.
            # Multi-step asks (chains) need tools until all required kinds complete.
            # named_tools_owed still applies in native_tool_calling mode: the flag
            # drops regex injects/nudges, not the "user named these tools" hold.
            missing_kinds = ctx.ledger.missing_kinds(ctx.exact_need.kinds)
            if close_tools_after_progress(
                missing_kinds=missing_kinds,
                owed=named_tools_owed(loop, ctx),
                text=ctx.text,
                trace=getattr(loop, "_trace", ()),
            ):
                # Schemas stay. This round answers in words and does not run a call.
                offer_tools = False
                ctx.offer_tools = False
                ctx.plain_only = True
                ctx.tool_names.clear()
                tool_names = ctx.tool_names

        await loop.bus.publish(
            Event(
                EventType.THINKING,
                {"text": f"round {round_i}/{loop.max_rounds}  model step"},
            )
        )

        if getattr(loop, "_in_close", False):
            keep = closing_tool_names(
                ctx.text,
                getattr(loop, "_trace", ()),
                have_document=loop.tools.get("document") is not None,
                have_workspace=loop.tools.get("workspace") is not None,
            )
            # Closing still steers with the nudge. The schema list stays the
            # session list so this request matches the one before it.
            offer_tools = bool(keep)
            ctx.offer_tools = offer_tools
            if not keep:
                ctx.plain_only = True
                ctx.tool_names.clear()
                tool_names = ctx.tool_names

        # JSON fallback still omits schemas: the server rejected the tool
        # list, or this round is the text protocol. Sending the same list
        # again would repeat that rejection. A plain-answer round is not
        # that case, so it keeps the list and adds one last line.
        tools_arg = None if ctx.fallback_mode else (chat_tools or None)
        if ctx.plain_only and not ctx.fallback_mode:
            append_tool_free_nudge(messages)
        round_ms = 0
        try:
            round_t0 = time.perf_counter()
            raw_content, tool_calls, streamed = await loop._stream_round(
                role,
                messages,
                tools_arg,
                round_n=round_i,
                # Hold paint only until a tool has answered. The write-up
                # round after that streams, so speech can start per sentence.
                expect_tools=(
                    bool(tools_arg)
                    and ctx.expect_tool_round
                    and not ctx.plain_only
                    and not ctx.last_ok_tool_name
                ),
            )
            round_ms = int((time.perf_counter() - round_t0) * 1000)
            if loop._timer is not None:
                loop._timer.rounds += 1
                loop._timer.model_ms += round_ms
        except _StoppedError:
            raise
        except _CloseError:
            # Pre-stream only. A close during the stream no longer raises,
            # so a finished call is not on this exception. Stop still wins
            # if it landed in the same gap. Stubs used by round tests have
            # no cancel flag.
            cancelled = getattr(loop, "is_cancelled", None)
            if callable(cancelled) and cancelled():
                raise _StoppedError
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Some servers reject the tools array outright. Retry once
            # without it and let the JSON protocol carry the call. A dead
            # server is not that case. Do not spend a second stream on JSON
            # fallback while the chip is already red.
            await loop._retract()
            failure = classify_turn_failure(
                exc,
                model=model,
                role=str(loop._turn_role or ""),
                config=getattr(loop, "config", None),
                backend=getattr(getattr(loop, "router", None), "provider", None),
            )
            if (
                ctx.last_ok_tool_out
                and _is_tool_object_400(exc)
                and not failure.skip_tool_fallback
            ):
                # A result is already in hand. Another request does not
                # phrase it: the same 400 comes back. Ship the sentence.
                four_line = _tool_followup_fallback(
                    ctx.last_ok_tool_out,
                    ctx.last_ok_tool_name,
                    ask=ctx.text,
                    data=ctx.last_ok_tool_data,
                )
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": ("tool result rejected; answering from it")},
                    )
                )
                await loop._finish(
                    four_line,
                    sources,
                    streamed="",
                    passthrough_tool=followup_passthrough_tool(
                        ctx.last_ok_tool_name,
                        four_line,
                        ctx.last_ok_tool_out,
                    ),
                )
                return True
            if (
                loop.json_fallback
                and not ctx.fallback_mode
                and chat_tools
                and not failure.skip_tool_fallback
            ):
                ctx.fallback_mode = True
                messages[:] = _normalize_tool_messages(messages)
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": (f"native tools failed ({exc}); JSON fallback")},
                    )
                )
                return False
            if (
                is_vram_failure(exc)
                and ctx.last_ok_tool_out
                and "research_report" in loop.tools_used
            ):
                vram_line = _tool_followup_fallback(
                    ctx.last_ok_tool_out,
                    ctx.last_ok_tool_name,
                    ask=ctx.text,
                    data=ctx.last_ok_tool_data,
                )
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": ("research_report ready; answering from artifact")},
                    )
                )
                await loop._finish(
                    vram_line,
                    sources,
                    streamed="",
                    passthrough_tool=followup_passthrough_tool(
                        ctx.last_ok_tool_name,
                        vram_line,
                        ctx.last_ok_tool_out,
                    ),
                )
                return True
            await loop._publish_error(failure.chat, detail=failure.detail)
            return True

        content = strip_thinking_text(raw_content)
        calls = extract_native_tool_calls(tool_calls)
        # Native calls keep a streamed draft. Text parses do not. The
        # flag is on the parsed dict. The wording of the draft is not
        # what decides it.
        calls_from_text = False
        # When native_tool_calling is enabled and the model wrote a text-form
        # tool call (e.g. <tool_call>{"name":..., "arguments":...}</tool_call>),
        # parse and execute it.
        if (
            not calls
            and native_tool_calling(agent_cfg)
            and content
        ):
            # Names are cleared on a plain round, so pass none and
            # reject the call below instead of missing it.
            text_call = parse_text_tool_call(
                content,
                registered_tools=None if ctx.plain_only else tool_names,
            )
            if (
                text_call
                and text_call.get("kind") == "tool"
                and text_call.get("from_text") is True
            ):
                name = text_call["name"]
                args = text_call["args"]
                calls = [(name, args)]
                tool_calls = [_native_tool_call(name, args)]
                calls_from_text = True

        if not calls and loop.json_fallback:
            # strict while native tool calling is working: only a trailing
            # JSON object counts as an instruction. Scanning prose for
            # embedded JSON would let an answer that merely discusses or
            # demonstrates a tool call execute it.
            parsed = parse_fallback_payload(content, strict=not ctx.fallback_mode)
            if (
                parsed
                and parsed["kind"] == "tool"
                and parsed.get("from_text") is True
            ):
                name = parsed["name"]
                args = parsed["args"]
                calls = [(name, args)]
                tool_calls = [_native_tool_call(name, args)]
                calls_from_text = True
            elif parsed and parsed["kind"] == "final":
                content = parsed["text"]

        # A close pass does not get the re-ask. The block below owns that
        # round, and a menu that progress already closed stays closed.
        if (
            ctx.plain_only
            and not ctx.fallback_mode
            and calls
            and not getattr(loop, "_in_close", False)
        ):
            if not ctx.plain_reask_used:
                ctx.plain_reask_used = True
                # A real user line after the rejected call keeps that call
                # rendering the same way on the next turn. The discarded
                # prose and results are not fed through as if they ran.
                _record_discarded_round(loop, messages, tool_calls)
                messages.append(
                    {"role": "user", "content": _WRITE_AFTER_TOOL_NOTICE}
                )
                append_tool_free_nudge(messages)
                if not _keeps_draft_on_reask(calls, calls_from_text):
                    await _keep_bubble_on_retry(loop)
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": "plain answer round; asking again"},
                    )
                )
                return False
            prose = (content or "").strip()
            if answer_is_raw_tool_line(ctx.last_ok_tool_name, prose, ctx.last_ok_tool_out):
                prose = ""
            if not prose and ctx.last_ok_tool_out:
                ok_sources = {
                    getattr(w, "source", "")
                    for w in (getattr(ctx.ledger, "items", None) or ())
                    if getattr(w, "ok", False)
                }
                if (
                    len(ok_sources) > 1
                    and ctx.last_ok_tool_name in {"units", "calculator", "recall"}
                ):
                    from arelis.core.failure_copy import _DATA_FOLLOWUP

                    prose = _DATA_FOLLOWUP
                else:
                    prose = replace_raw_tool_line(
                        ctx.last_ok_tool_name,
                        _tool_followup_fallback(
                            ctx.last_ok_tool_out,
                            ctx.last_ok_tool_name,
                            ask=ctx.text,
                            data=ctx.last_ok_tool_data,
                        ),
                        ctx.last_ok_tool_out,
                    )
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": "plain answer round; answering from result"},
                    )
                )
                await loop._finish(
                    prose,
                    sources,
                    streamed="",
                    passthrough_tool=followup_passthrough_tool(
                        ctx.last_ok_tool_name,
                        prose,
                        ctx.last_ok_tool_out,
                    ),
                )
                return True
            await loop._finish(prose, sources, streamed="")
            return True

        # A close that arrived while this step was still streaming keeps the
        # calls. They go through the normal confirm and execute path below.
        # The allow-list applies only once the close pass itself is running.
        wants_close = getattr(loop, "_wants_close", None)
        if (
            calls
            and callable(wants_close)
            and wants_close()
            and not getattr(loop, "_in_close", False)
        ):
            loop._close_kept_calls = True
        if getattr(loop, "_in_close", False):
            kept_calls = bool(getattr(loop, "_close_kept_calls", False))
            loop._close_kept_calls = False
            # plain_only means a send (or another finished step) already took
            # the menu. The wrap-up allow-list must not hand it back.
            if ctx.plain_only:
                calls = []
            else:
                calls = [
                    (n, a)
                    for n, a in (calls or [])
                    if closing_call_ok(n, a, ctx.text, getattr(loop, "_trace", ()))
                ]
            if not calls:
                prose = (content or "").strip()
                if not prose:
                    prose = chart_only_failure(ctx.ledger, loop) or ""
                if not prose and kept_calls and ctx.last_ok_tool_out:
                    prose = _tool_followup_fallback(
                        ctx.last_ok_tool_out,
                        ctx.last_ok_tool_name,
                        ask=ctx.text,
                        data=ctx.last_ok_tool_data,
                    )
                if not prose:
                    prose = _CLOSE_PARTIAL
                await loop._finish(prose, sources, streamed=streamed)
                return True
            tool_calls = [_native_tool_call(n, a) for n, a in calls]

        r = RoundScratch(
            text=text,
            agent_cfg=agent_cfg,
            available_all=available_all,
            available=available,
            visible=visible,
            tool_names=tool_names,
            sources=sources,
            ledger=ctx.ledger,
            fail_counts=ctx.fail_counts,
            skip_counts=ctx.skip_counts,
            web_search_ok=ctx.web_search_ok,
            page_ok=ctx.page_ok,
            sms_sent=ctx.sms_sent,
            agenda_created=ctx.agenda_created,
            weather_ok_places=ctx.weather_ok_places,
            weather_days_retried=ctx.weather_days_retried,
            numeric_gate=ctx.numeric_gate,
            evidence_gate=ctx.evidence_gate,
            research_dual=ctx.research_dual,
            research_min_sources=ctx.research_min_sources,
            exact_need=exact_need,
            offer_tools=offer_tools,
            chat_tools=chat_tools,
            messages=messages,
            sms_preinject=sms_preinject,
            email_preinject=email_preinject,
            weather_preinject=weather_preinject,
            agenda_preinject=agenda_preinject,
            agenda_open_read_ok=ctx.agenda_open_read_ok,
            calculator_preinject=calculator_preinject,
            calculator_ok=ctx.calculator_ok,
            units_preinject=units_preinject,
            units_ok=ctx.units_ok,
            browser_preinject=browser_preinject,
            browser_ok=ctx.browser_ok,
            tile_preinject=tile_preinject,
            tile_ok=ctx.tile_ok,
            workspace_preinject=workspace_preinject,
            inspect_ok=ctx.inspect_ok,
            run_script_preinject=run_script_preinject,
            run_script_ok=ctx.run_script_ok,
            sms_draft=ctx.sms_draft,
            email_draft=ctx.email_draft,
            agenda_draft=ctx.agenda_draft,
            research_mode=research_mode,
            preflight_kinds=ctx.preflight_kinds,
            wants_fresh_page=ctx.wants_fresh_page,
            active_room=ctx.active_room,
            content=content,
            streamed=streamed,
            calls=calls,
            tool_calls=tool_calls,
            round_ms=round_ms,
            calls_from_text=calls_from_text,
        )
        done = await apply_no_call_path(loop, ctx, r, round_i)
        if done is not None:
            return done
        done = await dispatch_calls(loop, ctx, r, round_i)
        if (
            done is False
            and ctx.ink_page_images
            and "vision" not in loop.tools_used
            and "vision" in r.tool_names
        ):
            pages = list(ctx.ink_page_images)
            extra = ink_vision_walk(pages)
            r.calls = extra
            r.tool_calls = [_native_tool_call(n, a) for n, a in extra]
            r.calls_from_text = False
            ctx.allow_writes_this_turn = True
            ctx.ink_vision_nudge_used = True
            await loop.bus.publish(
                Event(
                    EventType.THINKING,
                    {"text": (f"looking at pages 1-{len(pages)} of {len(pages)}, one at a time")},
                )
            )
            done = await dispatch_calls(loop, ctx, r, round_i)
        return done
    finally:
        ctx.role = loop._turn_role
        if r is not None:
            _write_round(ctx, r)
        else:
            ctx.available = available
            ctx.visible = visible
            ctx.chat_tools = chat_tools
            ctx.offer_tools = offer_tools
            ctx.research_mode = research_mode
            ctx.sms_preinject = sms_preinject
            ctx.email_preinject = email_preinject
            ctx.weather_preinject = weather_preinject
            ctx.agenda_preinject = agenda_preinject
            ctx.calculator_preinject = calculator_preinject
            ctx.units_preinject = units_preinject
            ctx.browser_preinject = browser_preinject
            ctx.tile_preinject = tile_preinject
            ctx.workspace_preinject = workspace_preinject
            ctx.run_script_preinject = run_script_preinject
            ctx.exact_need = exact_need
