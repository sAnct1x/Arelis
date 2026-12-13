"""Run an allowed tool: call, publish, receipts, finish gates."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any
from uuid import uuid4

from arelis.core.events import Event, EventType
from arelis.core.evidence import classify_fetch_failure
from arelis.core.fail_tags import tool_fail_replan_notice
from arelis.core.look import LOOKING_STATUS
from arelis.core.native_tool_calling import native_tool_calling
from arelis.core.preflight import unasked_desktop_block, unasked_notes_write_block
from arelis.core.turn_context import TurnContext
from arelis.core.turn_execute_finish import (
    finish_or_append_tool_message,
    handle_walls_and_ready_events,
)
from arelis.core.turn_execute_helpers import (  # noqa: F401
    _NUMBER_TOKEN,
    _PATH_TOKEN,
    _SANDBOX_REFUSALS,
    _SHORT_ERROR_KEY,
    _bad_args_key,
    _login_check_hop,
    _pay_checkout_receipt,
    _pin_plain_user,
    _refusal_text,
    _repeated_error_reply,
    _tool_start_event,
)
from arelis.core.turn_execute_outcomes import (
    handle_browser_diagnostics,
    prepare_and_publish_output,
    publish_receipt_and_sources,
    record_ok_tool_state,
)
from arelis.core.turn_prepare import (
    calculator_blocked_for_date_ask,
    python_blocked_for_date_ask,
)
from arelis.core.turn_scratch import RoundScratch


async def execute_call(
    loop: Any,
    ctx: TurnContext,
    r: RoundScratch,
    name: str,
    args: dict[str, Any],
    *,
    summary: str,
    call_fp: str,
    round_i: int,
    call_i: int,
    fanout_results: dict[int, tuple[int, Any]] | None,
) -> bool:
    """Run the allowed tool and publish the result. True ends the turn."""
    text = r.text
    agent_cfg = r.agent_cfg
    available_all = r.available_all
    available = r.available
    visible = r.visible
    tool_names = r.tool_names
    fail_counts = r.fail_counts
    chat_tools = r.chat_tools
    messages = r.messages
    try:
        history = getattr(getattr(loop, "memory", None), "messages", None)
        blocked_early = None
        if name == "desktop":
            drive_live = bool(
                getattr(loop, "_drive_session", False)
                or "desktop" in set(getattr(loop, "tools_used", ()) or ())
            )
            blocked_early = unasked_desktop_block(
                text, history=history, drive_live=drive_live
            )
        elif name == "notes":
            blocked_early = unasked_notes_write_block(text, args)
        # Unasked desktop must not raise the Drive strip, so skip TOOL_START.
        if blocked_early is None:
            await loop.bus.publish(_tool_start_event(loop, name, args))
        if loop._look is not None and name == "vision":
            await loop.bus.publish(
                Event(
                    EventType.THINKING,
                    {"text": LOOKING_STATUS},
                )
            )
        await loop.bus.publish(
            Event(
                EventType.THINKING,
                {
                    "text": (
                        f"round {round_i}/{loop.max_rounds}  "
                        f"tool={name} chars={len(summary)}"
                    )
                },
            )
        )
        unbind_image = None
        if name == "image":
            ctx.image_attempted = True
            image_tool = loop.tools.get("image")
            binder = getattr(image_tool, "set_progress", None)
            if callable(binder):
                from arelis.tools.image import schedule_image_progress

                binder(lambda line: schedule_image_progress(loop.bus, line))
                unbind_image = image_tool
        try:
            if fanout_results is not None:
                ms, result = fanout_results[call_i]
            else:
                t0 = time.perf_counter()
                blocked = blocked_early
                if blocked is None and name == "calculator":
                    blocked = calculator_blocked_for_date_ask(
                        text, str(args.get("expression") or "")
                    )
                elif blocked is None and name == "python":
                    blocked = python_blocked_for_date_ask(
                        text, str(args.get("code") or "")
                    )
                if blocked:
                    from arelis.tools.base import ToolResult

                    result = ToolResult(ok=False, output=blocked)
                    ms = 0
                else:
                    result = await loop.tools.call(name, **args)
                    ms = int((time.perf_counter() - t0) * 1000)
                    if (
                        name == "run_script"
                        and not result.ok
                        and isinstance(result.data, dict)
                        and (
                            "network_hosts" in result.data
                            or "outside_writes" in result.data
                        )
                    ):
                        result, extra_ms = await _maybe_confirm_sandbox_retry(
                            loop, ctx, r, name, args, result
                        )
                        ms += extra_ms
        finally:
            if unbind_image is not None:
                unbind_image.set_progress(None)
        if loop._timer is not None:
            loop._timer.tool_ms += ms
            loop._timer.tools.append(name)
            tool_fields: dict[str, Any] = {
                "name": name,
                "ms": ms,
                "ok": result.ok,
            }
            action = str(args.get("action") or "").strip()
            if action:
                tool_fields["action"] = action
            # Add arg_keys in native mode for telemetry
            if native_tool_calling(agent_cfg):
                tool_fields["arg_keys"] = sorted(args.keys()) if args else []
            loop._timer.mark("tool", **tool_fields)
        data_dict = result.data if isinstance(result.data, dict) else None
        if name == "python":
            # The marker stays until plot is tried. A later python call that
            # has no result field ends the owed plot. The output text is not read.
            from arelis.core.loop_helpers import python_result_returned_data

            owed_plot = ctx.python_result_next_tool == "plot"
            if isinstance(data_dict, dict) and data_dict.get("next_tool") == "plot":
                ctx.python_result_next_tool = "plot"
            if owed_plot:
                ctx.python_plot_data_failed = not python_result_returned_data(
                    result.ok, data_dict
                )
        if name in {"scrape", "web_fetch"} and not result.ok:
            tag = ""
            if isinstance(data_dict, dict):
                tag = str(data_dict.get("fail_class") or "")
            if not tag:
                tag = classify_fetch_failure(str(result.output or ""))
            if tag in {"fail:js_shell", "fail:challenge"}:
                url = ""
                if isinstance(data_dict, dict):
                    url = str(data_dict.get("url") or "").strip()
                if not url.startswith("http"):
                    url = str(args.get("url") or "").strip()
                if url.startswith("http"):
                    if tag == "fail:js_shell":
                        ctx.js_shell_url = url
                    if "browser" in available_all:
                        visible = set(visible) | {"browser"}
                        available = set(available) | {"browser"}
                        ctx.tool_names.clear()
                        ctx.tool_names.update(visible)
                        tool_names = ctx.tool_names
        if result.ok:
            record_ok_tool_state(
                loop, ctx, r, name, args, result, data_dict, call_fp=call_fp
            )
        else:
            fail_counts[call_fp] = fail_counts.get(call_fp, 0) + 1
            typed = _bad_args_key(name, data_dict)
            if typed:
                fail_counts[typed] = fail_counts.get(typed, 0) + 1
            ctx.last_fail_tool_name = name
            ctx.last_fail_tool_out = str(result.output or "")
            loop._think_off_next = True
            if name == "send_sms":
                ctx.sms_failed = True
            if name == "agenda" and str(args.get("action") or "").lower() == "create":
                loop._agenda_create_failed = True
            if loop._look is not None and name == "camera":
                loop._look.camera_snaps += 1
        if (not result.ok) and (
            name == "browser"
            and data_dict
            and str(data_dict.get("code") or "") == "PROFILE_LOCKED"
        ):
            # Attempted browser counts for routing_gap (R9).
            loop.tools_used.add(name)
        if name == "browser" and data_dict:
            await handle_browser_diagnostics(loop, ctx, r, args, data_dict)
        await publish_receipt_and_sources(
            loop, ctx, r, name, args, result, data_dict
        )
        redacted, out, data_dict = await prepare_and_publish_output(
            loop, r, name, args, result, data_dict
        )
        if await handle_walls_and_ready_events(
            loop, ctx, r, name, args, result, data_dict, round_i=round_i, ms=ms
        ):
            return True
        if await finish_or_append_tool_message(
            loop,
            ctx,
            r,
            name,
            args,
            result,
            data_dict,
            redacted=redacted,
            out=out,
            call_i=call_i,
        ):
            return True
        if not result.ok and not loop._fail_replan_used:
            replan = tool_fail_replan_notice(
                name, redacted, ok=False, config=getattr(loop, "config", None)
            )
            if replan:
                loop._fail_replan_used = True
                if loop._timer is not None:
                    loop._timer.mark("fail_replan", tool=name)
                messages.append({"role": "system", "content": replan})
                await loop.bus.publish(
                    Event(
                        EventType.THINKING,
                        {"text": f"fail_replan  {name}"},
                    )
                )
    finally:
        r.available = available
        r.visible = visible
        r.tool_names = tool_names
        r.chat_tools = chat_tools
    return False


async def _maybe_confirm_sandbox_retry(
    loop: Any,
    ctx: TurnContext,
    r: RoundScratch,
    name: str,
    args: dict[str, Any],
    result: Any,
) -> tuple[Any, int]:
    """Prompt the sandbox network/outside-write card immediately and retry once if allowed."""
    req = getattr(loop, "request_confirm", None)
    needs_fn = getattr(loop.tools, "needs_confirm", None)
    if not callable(req) or not callable(needs_fn):
        return result, 0
    needs = needs_fn(
        name,
        args,
        confirm_writes=getattr(loop, "confirm_writes", True),
        confirm_run=getattr(loop, "confirm_run", True),
        allow_writes_this_turn=ctx.allow_writes_this_turn,
        asked=name in getattr(loop, "_expected_tools", ()),
        run_declined=ctx.run_card_declined(),
    )
    if not needs:
        return result, 0
    desc_fn = getattr(loop.tools, "describe_call", None)
    card_text = (
        desc_fn(name, args)
        if callable(desc_fn)
        else f"Let {name} use the requested sandbox access?"
    )
    confirm_t0 = time.perf_counter()
    await loop.bus.publish(
        Event(EventType.THINKING, {"text": f"phase=confirm waiting Allow for {name}"})
    )
    hb_fn = getattr(loop, "_confirm_wait_heartbeat", None)
    heartbeat = asyncio.create_task(hb_fn(name, confirm_t0)) if callable(hb_fn) else None
    try:
        decision = await req(uuid4().hex, name, args, card_text)
    finally:
        if heartbeat is not None:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat
    if decision in {"allow", "allow_turn", "allow_always"}:
        if decision == "allow_turn":
            ctx.allow_writes_this_turn = True
        t1 = time.perf_counter()
        retry = await loop.tools.call(name, **args)
        return retry, int((time.perf_counter() - t1) * 1000)

    tool_obj = loop.tools.get(name)
    clear_sbx = getattr(tool_obj, "clear_sandbox_card", None)
    if callable(clear_sbx):
        clear_sbx(args)
    from arelis.core.turn_confirm import confirm_action_key
    from arelis.tools.base import ToolResult

    ctx.declined_tools.add(name)
    ctx.declined_actions.add(confirm_action_key(name, args))
    ctx.declined_calls.append((name, {}))
    ctx.decline_needs_finish = True
    return ToolResult(ok=False, output="Declined by user.", data={"declined": True}), 0
