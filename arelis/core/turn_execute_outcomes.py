"""Post-execution state updates, browser diagnostics, receipts, and output prep."""

from __future__ import annotations

from typing import Any

from arelis.core.events import Event, EventType
from arelis.core.look import format_see_record
from arelis.core.memory import tool_trace_entry
from arelis.core.native_tool_calling import native_tool_calling
from arelis.core.preflight import looks_like_browser_click_signin
from arelis.core.receipts import (
    action_receipt,
    append_action_ledger,
    format_action_receipt,
)
from arelis.core.same_call import record_same_call
from arelis.core.search_loop import mark_page_opened, note_search_hits
from arelis.core.tool_results import (
    PreparedToolOutput,
    prepare_tool_output,
    publish_tool_result,
)
from arelis.core.turn_context import TurnContext
from arelis.core.turn_scratch import RoundScratch
from arelis.core.untrusted import frame_external_tool_output
from arelis.tools.inbox import INBOX_PEEK_ACTIONS, inbox_peek_was_empty
from arelis.tools.safety import redact_secrets, truncate_tool_output


def record_ok_tool_state(
    loop: Any,
    ctx: TurnContext,
    r: RoundScratch,
    name: str,
    args: dict[str, Any],
    result: Any,
    data_dict: dict[str, Any] | None,
    *,
    call_fp: str,
) -> None:
    """Update turn/round state, drafts, and pixel flags after a successful call."""
    text = r.text
    fail_counts = r.fail_counts
    web_search_ok = r.web_search_ok
    page_ok = r.page_ok
    sms_sent = r.sms_sent
    agenda_created = r.agenda_created

    ctx.private_marks.record(
        name,
        args if isinstance(args, dict) else {},
        str(result.output or ""),
    )
    loop.tools_used.add(name)
    fail_counts.pop(call_fp, None)
    record_same_call(ctx.same_ok, name, args)
    ctx.last_ok_tool_out = str(result.output or "")
    ctx.last_ok_tool_name = name
    ctx.last_ok_tool_data = dict(data_dict) if isinstance(data_dict, dict) else {}
    if name == "doc_extract" and isinstance(data_dict, dict):
        images = data_dict.get("page_images") or []
        if str(data_dict.get("source") or "") == "ink" and images:
            ctx.ink_page_images = [str(p) for p in images]
    if name == "inbox" and str(args.get("action") or "").lower() in {
        "trash",
        "archive",
        "delete",
    }:
        ctx.inbox_mutated_ok = True
    if (
        name == "inbox"
        and str(args.get("action") or "").lower() in INBOX_PEEK_ACTIONS
        and inbox_peek_was_empty(data_dict)
    ):
        ctx.inbox_empty_ok = True
    if name == "browser":
        # Captured before a click flips the flag. A sign-in line
        # that has not clicked yet stays open so try_browser_signin
        # can still run on a later round.
        signin_needs_later_round = (
            looks_like_browser_click_signin(text) and not ctx.browser_clicked
        )
        b_act = str(args.get("action") or "").strip().lower()
        if b_act == "snapshot" or (
            b_act in {"open", "navigate"}
            and data_dict
            and data_dict.get("snapshot")
        ):
            ctx.last_browser_snapshot = str(result.output or "")
        if data_dict:
            landed = str(data_dict.get("url") or "").strip()
            if landed:
                ctx.last_browser_url = landed
        if b_act == "click":
            ctx.browser_clicked = True
        if b_act == "screenshot":
            ctx.browser_screenshot_ok = True
        if not signin_needs_later_round:
            ctx.browser_ok = True
            r.browser_ok = True
    if name == "vision":
        ctx.vision_ok = True
    if name == "desktop":
        d_act = str(args.get("action") or "").strip().lower()
        if d_act == "screenshot":
            ctx.desktop_screenshot_ok = True
    if ctx.browser_screenshot_ok and ctx.vision_ok:
        browser = loop.tools.get("browser")
        if browser is not None:
            browser.pixel_ok = True
    if getattr(ctx, "desktop_screenshot_ok", False) and ctx.vision_ok:
        desktop = loop.tools.get("desktop")
        if desktop is not None:
            desktop.pixel_ok = True
    if name == "web_search":
        q = str(args.get("query") or "").strip().casefold()
        if q:
            web_search_ok.add(q)
        note_search_hits(ctx, (data_dict or {}).get("results") or [])
    if name in {"scrape", "web_fetch"}:
        page = str(args.get("url") or "").strip().casefold()
        if page:
            page_ok.add(page)
            mark_page_opened(ctx, page)
    if name == "send_sms":
        sent_to = str(args.get("to") or "").strip()
        if sent_to:
            sms_sent.add(sent_to)
    if name == "send_email":
        ctx.email_sent_ok = True
        sent_to = str(args.get("to") or "").strip()
        if not sent_to and isinstance(data_dict, dict):
            sent_to = str(data_dict.get("to") or "").strip()
        if sent_to:
            ctx.email_sent.add(sent_to)
    if name == "agenda" and str(args.get("action") or "").lower() == "create":
        from arelis.calendar.models import create_fingerprint

        agenda_created.add(
            create_fingerprint(
                args.get("provider"),
                args.get("summary"),
                args.get("start"),
            )
        )
        ctx.agenda_create_ok = True
        loop._agenda_create_ok = True
        event = data_dict.get("event") if isinstance(data_dict, dict) else None
        if isinstance(event, dict):
            landed = str(event.get("provider") or "").strip().lower()
            if landed:
                loop._agenda_create_where = landed
    if (
        name == "agenda"
        and str(args.get("action") or "").lower()
        in {"open", "today", "tomorrow", "list"}
    ):
        ctx.agenda_open_read_ok = True
        r.agenda_open_read_ok = True
    if name == "calculator":
        ctx.calculator_ok = True
        r.calculator_ok = True
    if name == "units":
        ctx.units_ok = True
        r.units_ok = True
    if name == "tile":
        ctx.tile_ok = True
        r.tile_ok = True
    if (
        name == "workspace"
        and str(args.get("action") or "").strip().lower() == "read"
    ):
        ctx.inspect_ok = True
        r.inspect_ok = True
    if name == "run_script":
        ctx.run_script_ok = True
        r.run_script_ok = True
    if loop._look is not None:
        loop._note_look_tool(name, args, result, data_dict)


async def handle_browser_diagnostics(
    loop: Any,
    ctx: TurnContext,
    r: RoundScratch,
    args: dict[str, Any],
    data_dict: dict[str, Any],
) -> None:
    """Publish browser status thinking line and one-shot relaunch nudge if needed."""
    mode = str(data_dict.get("mode") or "").strip()
    code = str(data_dict.get("code") or "").strip()
    bits = ["browser"]
    if mode:
        bits.append(mode)
    if code:
        bits.append(code)
    action = str(args.get("action") or "").strip()
    if action:
        bits.append(action)
    await loop.bus.publish(Event(EventType.THINKING, {"text": "  ".join(bits)}))
    if (
        code
        in {
            "PROFILE_LOCKED",
            "RELAUNCH_FAILED",
            "CDP_TIMEOUT",
            "CDP_DEAD",
        }
        and not ctx.browser_relaunch_nudge_used
        and bool(r.agent_cfg.get("browser_relaunch_force", True))
    ):
        ctx.browser_relaunch_nudge_used = True
        pending_url = str(args.get("url") or args.get("target") or "").strip()
        url_bit = f", url={pending_url!r}" if pending_url else ""
        r.messages.append(
            {
                "role": "user",
                "content": (
                    "Browser connect/control failed "
                    f"({code}). If the user only asked to "
                    "pull up a site, call browser(action=open"
                    f"{url_bit}), that is a plain OS open "
                    "(no Chrome restart). For click/snapshot/"
                    "navigate when CDP is down, call "
                    f"browser(action=relaunch{url_bit}) after "
                    "Allow, or ask them to close extra Chrome "
                    "windows. Do not screenshot until connected."
                ),
            }
        )
        await loop.bus.publish(
            Event(
                EventType.THINKING,
                {"text": (f"browser {code}; one-shot relaunch-then-open nudge")},
            )
        )
        if loop._timer is not None:
            loop._timer.mark("exactness", gate="browser_relaunch", action="nudge")


async def publish_receipt_and_sources(
    loop: Any,
    ctx: TurnContext,
    r: RoundScratch,
    name: str,
    args: dict[str, Any],
    result: Any,
    data_dict: dict[str, Any] | None,
) -> None:
    """Append trace, evidence ledger, action receipt, and cited web sources."""
    resolved = None
    if data_dict:
        resolved = data_dict.get("abs_path") or data_dict.get("path")
    loop._trace.append(tool_trace_entry(name, args, result.ok, resolved_path=resolved))
    r.ledger.record_tool(
        name,
        ok=result.ok,
        output=str(result.output or ""),
        data=data_dict,
        args=args if isinstance(args, dict) else None,
        native_tools=native_tool_calling(r.agent_cfg),
    )
    receipt = action_receipt(
        name,
        ok=result.ok,
        args=args if isinstance(args, dict) else None,
        data=data_dict,
    )
    if loop._look is not None and name in {"vision", "ocr", "camera"}:
        receipt = None
        loop._emit_look_receipt_if_ready()
    if receipt is not None:
        loop._receipts.append(receipt)
        receipt_line = format_action_receipt(receipt)
        loop._trace.append(receipt_line)
        if loop._timer is not None:
            loop._timer.mark(
                "receipt",
                action=str(receipt.get("action") or name),
                ok=True,
            )
        await loop.bus.publish(Event(EventType.THINKING, {"text": receipt_line}))
        session_id = None
        sink = getattr(loop.memory, "sink", None)
        if sink is not None:
            session_id = getattr(sink, "session_id", None)
        append_action_ledger(receipt, session_id=session_id)

    sources = r.sources
    if (
        name in {"web_fetch", "scrape"}
        or (
            name == "browser"
            and result.ok
            and str(args.get("action") or "").strip().lower() == "read"
        )
    ) and result.ok:
        url = str((data_dict or {}).get("url") or args.get("url") or "").strip()
        if (url.startswith("http://") or url.startswith("https://")) and all(
            url != known for _, known in sources
        ):
            title = str((data_dict or {}).get("title") or "").strip()
            sources.append((title, url))
    if name == "research_report" and result.ok and data_dict:
        for item in data_dict.get("sources") or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not (url.startswith("http://") or url.startswith("https://")):
                continue
            if any(url == known for _, known in sources):
                continue
            title = str(item.get("title") or "").strip()
            sources.append((title, url))


async def prepare_and_publish_output(
    loop: Any,
    r: RoundScratch,
    name: str,
    args: dict[str, Any],
    result: Any,
    data_dict: dict[str, Any] | None,
) -> tuple[str, str, dict[str, Any] | None]:
    """Redact, summarize, truncate, frame, annotate, and publish TOOL_RESULT."""
    agent_cfg = r.agent_cfg
    redacted = redact_secrets(result.output)
    if bool(agent_cfg.get("tool_summary_inject", True)):
        prepared = prepare_tool_output(
            name,
            redacted,
            data=data_dict,
            max_inject_chars=min(loop.tool_output_chars, 4000),
            force=False,
        )
    else:
        prepared = PreparedToolOutput(
            inject=redacted,
            full_ref=None,
            summarized=False,
            original_chars=len(redacted),
        )
    if prepared.summarized:
        if loop._timer is not None:
            loop._timer.mark(
                "tool_summary",
                tool=name,
                orig=prepared.original_chars,
                ref=prepared.full_ref or "-",
            )
        await loop.bus.publish(
            Event(
                EventType.THINKING,
                {
                    "text": (
                        f"tool_summary  {name}  "
                        f"{prepared.original_chars} chars → card"
                        + (f"  ref={prepared.full_ref}" if prepared.full_ref else "")
                    )
                },
            )
        )
        if data_dict is not None and prepared.full_ref:
            data_dict = {**data_dict, "full_ref": prepared.full_ref}
    out, trunc = truncate_tool_output(prepared.inject, loop.tool_output_chars)
    out = frame_external_tool_output(
        name,
        out,
        action=str(args.get("action") or "") if isinstance(args, dict) else "",
    )
    if native_tool_calling(agent_cfg):
        from arelis.core.native_tool_calling import append_native_task_hint

        out = append_native_task_hint(name, args, result.ok, out)
    if (
        loop._look is not None
        and name in {"ocr", "vision"}
        and loop._look.record is not None
        and result.ok
    ):
        out = f"{out}\n\n{format_see_record(loop._look.record)}"
    if trunc.truncated:
        if loop._timer is not None:
            loop._timer.mark(
                "truncate",
                tool=name,
                orig=trunc.original_chars,
                kept=trunc.kept_chars,
            )
        await loop.bus.publish(
            Event(
                EventType.THINKING,
                {
                    "text": (
                        f"truncated  {name}  "
                        f"{trunc.original_chars}->{trunc.kept_chars} chars"
                    )
                },
            )
        )
    await publish_tool_result(
        loop.bus,
        name,
        result,
        output=out,
        truncated=trunc.truncated,
        original_chars=trunc.original_chars,
        kept_chars=trunc.kept_chars,
    )
    return redacted, out, data_dict
