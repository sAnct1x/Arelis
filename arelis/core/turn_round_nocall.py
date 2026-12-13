"""No-call nudge, pre-dispatch rewrites, and finish decision path for a round."""

from __future__ import annotations

import json
from typing import Any

from arelis.core.agent_loop import (
    _MAX_TOOL_NUDGES,
    _WRITE_AFTER_PAGE_NOTICE,
    _WRITE_AFTER_THINK_NOTICE,
    _native_tool_call,
    _tool_followup_fallback,
    write_after_algebra_notice,
)
from arelis.core.claims import document_force_notice
from arelis.core.email_complete import (
    looks_like_bare_confirm,
    rewrite_schedule_calls,
)
from arelis.core.events import Event, EventType
from arelis.core.failure_copy import (
    _CONTENT_PASSTHROUGH_TOOLS,
    answer_is_raw_tool_line,
    followup_passthrough_tool,
    replace_raw_tool_line,
    reply_is_done_without_answer,
    should_nudge_write_after_algebra,
    should_nudge_write_after_page,
)
from arelis.core.json_tools import parse_fallback_payload
from arelis.core.loop_helpers import (
    _MALFORMED_CALL_NOTICE,
    chart_failed_reply,
    python_plot_stop_line,
)
from arelis.core.no_call_finish import NUDGE as FINISH_NUDGE
from arelis.core.no_call_finish import hold_for_owed_tools, run_finish_steps
from arelis.core.preflight import rewrite_desktop_calls
from arelis.core.turn_context import TurnContext
from arelis.core.turn_goal import (
    goal_miss_reply,
    goal_unlock_notice,
    receipt_serves_goal,
)
from arelis.core.turn_round_helpers import (
    _append_assistant_round,
    _ask_for_next_step,
    _ask_for_tool_writeup,
    _asked_to_continue,
)
from arelis.core.turn_scratch import (
    RoundScratch,
    chain_unfinished,
    strip_tool_schemas,
)
from arelis.tools.pdf_pages import ink_vision_walk
from arelis.tools.python_handoff import rewrite_python_to_run_script


async def apply_no_call_path(
    loop: Any, ctx: TurnContext, r: RoundScratch, round_i: int
) -> bool | None:
    """Nudge, inject, or finish when this round has no tool call.

    True ends the turn. False asks another round. None means dispatch
    should run (model already called, or a force-inject filled ``r.calls``).

    Finish decisions live in ``no_call_finish``.
    Everything rebindable is a field on ``r``, so a nudge that takes the tool
    schemas away has already handed that decision to the next round by the
    time this returns, or raises.
    """
    if not r.calls:
        # Plot is still owed and this round called nothing. Stop before a
        # nudge spends another model pass. A python call can keep the round.
        owed = python_plot_stop_line(
            next_tool=ctx.python_result_next_tool,
            ledger=ctx.ledger,
            plot_available="plot" in r.tool_names,
            extra_rounds=ctx.python_plot_extra_rounds,
            python_returned_data=not ctx.python_plot_data_failed,
            idle_round=True,
        )
        if owed:
            await loop._finish(owed, r.sources, streamed="")
            return True
        # The model wrote a call as prose instead of making one, so the
        # strict parser refused it. Executing it anyway is the hole
        # strict mode exists to close, and shipping it means the user
        # gets raw JSON as their answer and no tool ever runs. Neither
        # is acceptable, so ask again and say what went wrong.
        stray = (
            parse_fallback_payload(r.content, strict=False)
            if loop.json_fallback and not ctx.fallback_mode
            else None
        )
        if stray and stray["kind"] == "tool" and ctx.nudges < _MAX_TOOL_NUDGES:
            ctx.nudges += 1
            await loop._retract()
            _append_assistant_round(loop, r.messages, r.content)
            r.messages.append(
                {
                    "role": "user",
                    "content": _MALFORMED_CALL_NOTICE.format(
                        tool=stray["name"],
                        args=json.dumps(stray["args"], default=str),
                    ),
                }
            )
            await loop.bus.publish(
                Event(
                    EventType.THINKING,
                    {"text": "tool call written as prose; asking for a real one"},
                )
            )
            return False

        no_words = not (r.content or "").strip()
        # A failed chart plus a blank bubble used to start another model
        # pass. That pass is the one that can sit until the read times out.
        if no_words and not (ctx.last_ok_tool_out or "").strip():
            reply = chart_failed_reply(ctx.ledger)
            if reply:
                await loop._finish(reply, r.sources, streamed="")
                return True
        # A blank bubble is not an answer. Neither is a bare Done, or
        # Done plus a link, once a tool has already run. A copy of the
        # tool line is the same hole: it is not a written reply.
        pasted = " ".join((r.content or "").split())
        source = " ".join((ctx.last_ok_tool_out or "").split())
        # A paste of the receipt is not a written reply. On an open chain it
        # has to keep going; on a finished ask it is the status-line case.
        echo = answer_is_raw_tool_line(
            ctx.last_ok_tool_name, r.content, ctx.last_ok_tool_out
        ) or bool(pasted and source and pasted == source and chain_unfinished(loop, ctx))
        done_instead = bool(ctx.last_ok_tool_out) and reply_is_done_without_answer(r.content)
        if (no_words or done_instead or echo) and not ctx.fallback_mode:
            # Qwen3.5 often puts the wrap-up in thinking and leaves
            # chat content empty. Native calling still worked, a tool
            # already ran, so do not enter the sticky-note protocol
            # and do not ship the "empty reply / model unloaded" notice.
            # Tools may already be stripped (agenda/SMS/email wrap-up).
            # A long scrape/search must not become the chat line —
            # ask once for a write-up. Short facts (price, agenda)
            # still ship from the tool result.
            if ctx.last_ok_tool_out:
                serves_goal = receipt_serves_goal(
                    ctx.goal, ctx.last_ok_tool_name, ctx.last_ok_tool_out
                )
                owes_file = (
                    serves_goal
                    and ctx.exact_need.needs_document
                    and not ctx.ledger.has_ok("document")
                    and "document" in r.tool_names
                )
                # A search list is not the report. Stripping tools here
                # used to fire before goal-unlock, so scrape / document
                # came back as "Unknown tool".
                if (
                    owes_file
                    and not ctx.document_nudge_used
                    and ctx.nudges < _MAX_TOOL_NUDGES
                    and should_nudge_write_after_page(
                        ctx.last_ok_tool_name, ctx.last_ok_tool_out
                    )
                ):
                    ctx.document_nudge_used = True
                    ctx.nudges += 1
                    await loop._retract()
                    _append_assistant_round(loop, r.messages, r.content)
                    r.messages.append(
                        {"role": "user", "content": document_force_notice()}
                    )
                    await loop.bus.publish(
                        Event(
                            EventType.THINKING,
                            {
                                "text": (
                                    "empty after page; report still needs a file"
                                )
                            },
                        )
                    )
                    return False
                if (
                    serves_goal
                    and not ctx.page_write_nudge_used
                    and ctx.nudges < _MAX_TOOL_NUDGES
                    and should_nudge_write_after_page(
                        ctx.last_ok_tool_name, ctx.last_ok_tool_out
                    )
                ):
                    ctx.page_write_nudge_used = True
                    ctx.nudges += 1
                    strip_tool_schemas(ctx, r)
                    await loop._retract()
                    _append_assistant_round(loop, r.messages, r.content)
                    r.messages.append(
                        {
                            "role": "user",
                            "content": _WRITE_AFTER_PAGE_NOTICE,
                        }
                    )
                    await loop.bus.publish(
                        Event(
                            EventType.THINKING,
                            {"text": ("empty after page; asking for a write-up")},
                        )
                    )
                    return False
                if (
                    not ctx.algebra_write_nudge_used
                    and ctx.nudges < _MAX_TOOL_NUDGES
                    and should_nudge_write_after_algebra(ctx.last_ok_tool_name)
                ):
                    ctx.algebra_write_nudge_used = True
                    ctx.nudges += 1
                    strip_tool_schemas(ctx, r)
                    await loop._retract()
                    _append_assistant_round(loop, r.messages, r.content)
                    r.messages.append(
                        {
                            "role": "user",
                            "content": write_after_algebra_notice(
                                ctx.last_ok_tool_name
                            ),
                        }
                    )
                    await loop.bus.publish(
                        Event(
                            EventType.THINKING,
                            {"text": ("empty after algebra; asking for a write-up")},
                        )
                    )
                    return False
                if not receipt_serves_goal(
                    ctx.goal, ctx.last_ok_tool_name, ctx.last_ok_tool_out
                ):
                    if not ctx.goal_unlock_used and ctx.nudges < _MAX_TOOL_NUDGES:
                        ctx.goal_unlock_used = True
                        ctx.nudges += 1
                        await loop._retract()
                        _append_assistant_round(loop, r.messages, r.content)
                        r.messages.append(
                            {
                                "role": "user",
                                "content": goal_unlock_notice(ctx.goal),
                            }
                        )
                        await loop.bus.publish(
                            Event(
                                EventType.THINKING,
                                {
                                    "text": (
                                        "goal unlock; last receipt does not finish the turn"
                                    )
                                },
                            )
                        )
                        return False
                    await loop.bus.publish(
                        Event(
                            EventType.THINKING,
                            {"text": ("goal miss; not shipping that receipt")},
                        )
                    )
                    await loop._finish(
                        goal_miss_reply(ctx.goal),
                        r.sources,
                        streamed="",
                    )
                    return True
                ink_owes_vision = bool(ctx.ink_page_images and "vision" not in loop.tools_used)
                if ink_owes_vision and "vision" in r.tool_names:
                    pages = list(ctx.ink_page_images)
                    r.calls = ink_vision_walk(pages)
                    r.tool_calls = [_native_tool_call(n, a) for n, a in r.calls]
                    ctx.allow_writes_this_turn = True
                    ctx.ink_vision_nudge_used = True
                    await loop.bus.publish(
                        Event(
                            EventType.THINKING,
                            {
                                "text": (
                                    f"looking at pages 1-{len(pages)} of "
                                    f"{len(pages)}, one at a time"
                                )
                            },
                        )
                    )
                    return None
                if chain_unfinished(loop, ctx) and not _asked_to_continue(r.messages):
                    await _ask_for_next_step(loop, ctx, r)
                    return False
                # Text pulled from a page is not a written answer yet. Ask
                # once. Ship the raw text only if that round is empty too.
                if (
                    ctx.last_ok_tool_name in _CONTENT_PASSTHROUGH_TOOLS
                    and not ctx.page_write_nudge_used
                    and not ctx.algebra_write_nudge_used
                    and not ctx.tool_answer_nudge_used
                ):
                    await _ask_for_tool_writeup(loop, ctx, r)
                    return False
                line = _tool_followup_fallback(
                    ctx.last_ok_tool_out,
                    ctx.last_ok_tool_name,
                    ask=ctx.text,
                    data=ctx.last_ok_tool_data,
                )
                raw = (ctx.last_ok_tool_out or "").strip()
                # Weather / short agenda / price lines already are the answer.
                # Data dumps and formula rewrites still need a write-up round.
                already_plain = bool(
                    line.strip()
                    and (
                        line.strip() == raw
                        or (raw and line.strip() in raw)
                    )
                )
                # Spoken weather is the answer. The dump is not.
                if (
                    ctx.last_ok_tool_name == "weather"
                    and line.strip()
                    and line.strip() != raw
                ):
                    already_plain = True
                # A status line that happens to be a sentence is still the
                # tool's text. Ask for a written reply instead of shipping it.
                if answer_is_raw_tool_line(ctx.last_ok_tool_name, line, raw):
                    already_plain = False
                if (
                    not already_plain
                    and not ctx.page_write_nudge_used
                    and not ctx.algebra_write_nudge_used
                    and not ctx.tool_answer_nudge_used
                ):
                    await _ask_for_tool_writeup(loop, ctx, r)
                    return False
                # Composed plain fallback is her words, not a tool paste.
                line = replace_raw_tool_line(ctx.last_ok_tool_name, line, raw)
                if await hold_for_owed_tools(loop, ctx, r, note_assistant=True):
                    return False
                passthrough = followup_passthrough_tool(
                    ctx.last_ok_tool_name, line, raw
                )
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": ("empty after tool; answering from result")},
                    )
                )
                await loop._finish(
                    line,
                    r.sources,
                    streamed="",
                    passthrough_tool=passthrough,
                )
                return True
            # Thinking ate the reply (LIGO / long proofs). Ask for the
            # chat line once. Skip when a daily inject still owes a
            # tool — weather/SMS/agenda must not become an essay.
            leftover = set(getattr(loop, "_expected_tools", ()) or ()) - {
                "cas",
                "python",
                "calculator",
                "units",
                "plot",
            }
            if (
                not leftover
                and not ctx.think_write_nudge_used
                and ctx.nudges < _MAX_TOOL_NUDGES
                and getattr(loop, "_last_round_thinking", False)
            ):
                ctx.think_write_nudge_used = True
                ctx.nudges += 1
                await loop._retract()
                _append_assistant_round(loop, r.messages, r.content)
                r.messages.append(
                    {
                        "role": "user",
                        "content": _WRITE_AFTER_THINK_NOTICE,
                    }
                )
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": ("empty after think; asking for a write-up")},
                    )
                )
                return False
            if r.chat_tools and loop.json_fallback:
                # First round still blank with no tools yet? JSON fallback.
                await loop._retract()
                ctx.fallback_mode = True
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": "empty tool response; JSON fallback"},
                    )
                )
                return False
        before_sched = list(r.calls)
        stripped_run_now = looks_like_bare_confirm(r.text) and any(
            n == "schedule" and str((a or {}).get("action") or "").lower() == "run_now"
            for n, a in before_sched
        )
        # Bare "yes" strips schedule run_now. That is the approval guard.
        if looks_like_bare_confirm(r.text):
            r.calls = rewrite_schedule_calls(
                r.text,
                r.calls,
                schedule_used="schedule" in loop.tools_used,
                schedule_available="schedule" in r.tool_names,
            )
            if r.calls != before_sched:
                r.tool_calls = [_native_tool_call(n, a) for n, a in r.calls]
                if not before_sched and r.calls:
                    await loop._retract()
                    await loop.bus.publish(
                        Event(
                            EventType.THINKING,
                            {"text": "inject  schedule briefing from intent"},
                        )
                    )
        if stripped_run_now and not r.calls:
            await loop._finish(
                "The job is already scheduled. It will run at the time "
                "you set, no need to fire it now.",
                r.sources,
                streamed="",
            )
            return True

        before_desk = list(r.calls)
        r.calls = rewrite_desktop_calls(r.calls, text=r.text)
        if r.calls != before_desk:
            r.tool_calls = [_native_tool_call(n, a) for n, a in r.calls]
            await loop.bus.publish(
                Event(
                    EventType.THINKING,
                    {"text": "rewrite  desk look snapshot → screenshot"},
                )
            )

        before_py = list(r.calls)
        r.calls = rewrite_python_to_run_script(r.calls)
        if r.calls != before_py:
            r.tool_calls = [_native_tool_call(n, a) for n, a in r.calls]
            await loop.bus.publish(
                Event(
                    EventType.THINKING,
                    {"text": "rewrite  python cell → run_script sandbox"},
                )
            )

        if not r.calls:
            hit = await run_finish_steps(loop, ctx, r, round_i)
            if hit == FINISH_NUDGE:
                return False
            return True

    return None
