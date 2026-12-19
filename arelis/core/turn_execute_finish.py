"""Walls, ready events, and early-finish checks after a tool call."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from arelis.browser.walls import your_turn_spoken
from arelis.contacts import format_contact_spoken
from arelis.core.agenda_complete import looks_like_calendar_delete
from arelis.core.events import Event, EventType
from arelis.core.sms_complete import (
    looks_like_contact_email_ask,
    looks_like_contact_phone_ask,
    looks_like_contacts_followup,
    looks_like_contacts_utterance,
)
from arelis.core.tool_results import image_ready_event
from arelis.core.turn_context import TurnContext
from arelis.core.turn_execute_helpers import (
    _bad_args_key,
    _login_check_hop,
    _pay_checkout_receipt,
    _pin_plain_user,
    _repeated_error_reply,
    _resolve_execute_symbol,
)
from arelis.core.turn_goal import NEED_LOGIN, browser_errand_done
from arelis.core.turn_scratch import RoundScratch


async def handle_walls_and_ready_events(
    loop: Any,
    ctx: TurnContext,
    r: RoundScratch,
    name: str,
    args: dict[str, Any],
    result: Any,
    data_dict: dict[str, Any] | None,
    *,
    round_i: int,
    ms: int,
) -> bool:
    """Handle browser/desktop walls, login hop, image/file ready events. True ends turn."""
    text = r.text
    sources = r.sources
    ledger = r.ledger
    wall_kind = ""
    if name in {"browser", "desktop"} and data_dict:
        wall_code = str(data_dict.get("code") or "")
        wall_kind = str(data_dict.get("wall") or "")
        if wall_code in {"YOUR_TURN", "SECRET_FIELD"}:
            eff_kind = str(
                wall_kind or ("login" if wall_code == "SECRET_FIELD" else "")
            )
            await loop.bus.publish(
                Event(
                    EventType.TURN_PAUSE,
                    {
                        "reason": "your_turn",
                        "tool": name,
                        "kind": eff_kind,
                        "url": str(data_dict.get("url") or ""),
                    },
                )
            )
            if name == "browser" and wall_kind == "pay":
                pay_fn = _resolve_execute_symbol("_pay_checkout_receipt", _pay_checkout_receipt)
                checkout_text = await pay_fn(loop, ctx, data_dict)
                await loop._finish(checkout_text, sources, streamed="")
                return True
            if name == "desktop" and wall_kind in {"pay", "delete", "uac"}:
                await loop._finish(str(result.output or "").strip(), sources, streamed="")
                return True
            will_speak_fn = getattr(loop, "_voice_lane_will_speak", None)
            if callable(will_speak_fn) and will_speak_fn():
                wall_target = str(
                    data_dict.get("url")
                    or data_dict.get("title")
                    or data_dict.get("target")
                    or ""
                )
                await loop.bus.publish(
                    Event(
                        EventType.VOICE_SPEAK,
                        {
                            "text": your_turn_spoken(
                                eff_kind, tool=name, target=wall_target
                            )
                        },
                    )
                )
            await loop._await_your_turn(wall_kind, tool_name=name)
            wall_kind = ""
    if name == "browser" and result.ok:
        b_act = str(args.get("action") or "").strip().lower()
        errand = browser_errand_done(
            text,
            action=b_act,
            requested_url=str(args.get("url") or args.get("target") or ""),
            landed_url=str((data_dict or {}).get("url") or ctx.last_browser_url),
            wall=wall_kind,
            snapshot=str(result.output or ""),
            signed_in=bool((data_dict or {}).get("signed_in")),
        )
        if errand.status == NEED_LOGIN and not ctx.browser_login_hop:
            login_hop = _resolve_execute_symbol("_login_check_hop", _login_check_hop)
            ended = await login_hop(
                loop,
                ctx,
                text,
                snapshot=str(result.output or ""),
                landed_url=str((data_dict or {}).get("url") or ctx.last_browser_url),
                sources=sources,
            )
            if ended:
                return True
    await loop.bus.publish(
        Event(
            EventType.THINKING,
            {
                "text": (
                    f"round {round_i}/{loop.max_rounds}  "
                    f"{'ok' if result.ok else 'fail'}  {name}  {ms}ms"
                )
            },
        )
    )
    ready = image_ready_event(name, result)
    if ready is not None:
        loop._image_ready_ok = True
        await loop.bus.publish(ready)
        # A finished generate ends the turn. Otherwise the model
        # re-calls image and spams Allow, the same class as a double send.
        # An edit or a diagram stays open so the model can write it up.
        # Mark the line as tool output so the next turn does not treat
        # "Image ready: <path>" as her writing and invent a path.
        if name == "image" and data_dict and data_dict.get("path"):
            path = str(data_dict["path"])
            await loop._finish(
                f"Image ready: {path}.",
                sources,
                streamed="",
                passthrough_tool="image",
            )
            return True
    if (
        name == "browser"
        and result.ok
        and data_dict
        and data_dict.get("file_ready")
        and data_dict.get("abs_path")
    ):
        await loop.bus.publish(
            Event(
                EventType.FILE_READY,
                {
                    "path": str(data_dict.get("path") or ""),
                    "abs_path": str(data_dict.get("abs_path") or ""),
                    "format": str(data_dict.get("format") or ""),
                    "title": str(data_dict.get("title") or ""),
                    "kind": str(data_dict.get("kind") or "download"),
                    "source": "browser",
                    "show_card": True,
                    "open": False,
                },
            )
        )
    if (
        name in {"document", "plot", "data_cell", "python", "run_script"}
        and result.ok
        and data_dict
        and data_dict.get("abs_path")
        # A project script's abs_path is the script. Only sandbox charts show.
        and (name != "run_script" or data_dict.get("charts"))
    ):
        ready_rows: list[dict[str, Any]] = [data_dict]
        if name in {"python", "run_script"}:
            charts = data_dict.get("charts")
            picked = []
            if isinstance(charts, list):
                picked = [
                    item
                    for item in charts
                    if isinstance(item, dict) and str(item.get("abs_path") or "").strip()
                ]
            if picked:
                ready_rows = picked
            # The cell figure is the plot file for this turn.
            loop.tools_used.add("plot")
            ledger.add(
                source=name,
                kind="plot",
                span=str(ready_rows[0].get("abs_path") or "")[:300],
                ok=True,
            )
        for item in ready_rows:
            abs_ready = str(item.get("abs_path") or "")
            await loop.bus.publish(
                Event(
                    EventType.FILE_READY,
                    {
                        "path": str(item.get("path") or item.get("name") or ""),
                        "abs_path": abs_ready,
                        "format": str(
                            item.get("format")
                            or Path(abs_ready).suffix.lower().lstrip(".")
                        ),
                        "title": str(item.get("title") or Path(abs_ready).stem),
                        "kind": "document" if name == "document" else "plot",
                        "source": name,
                        "show_card": True,
                        "open": False,
                    },
                )
            )
    if name == "research_report" and result.ok and data_dict:
        raw_path = str(
            data_dict.get("abs_path") or data_dict.get("path") or ""
        ).strip()
        if raw_path:
            report = Path(raw_path)
            abs_report = str(report.resolve()) if report.exists() else str(report)
            await loop.bus.publish(
                Event(
                    EventType.FILE_READY,
                    {
                        "path": raw_path,
                        "abs_path": abs_report,
                        "title": report.stem.replace("-", " "),
                        "kind": "research",
                        "source": "document",
                        "show_card": True,
                        "open": False,
                    },
                )
            )
    return False


async def finish_or_append_tool_message(
    loop: Any,
    ctx: TurnContext,
    r: RoundScratch,
    name: str,
    args: dict[str, Any],
    result: Any,
    data_dict: dict[str, Any] | None,
    *,
    redacted: str,
    out: str,
    call_i: int,
) -> bool:
    """Append tool message to prompt or finish early on terminal tool results."""
    text = r.text
    sources = r.sources
    fail_counts = r.fail_counts
    sms_sent = r.sms_sent
    messages = r.messages
    sms_draft = r.sms_draft
    email_draft = r.email_draft

    if (
        name == "schedule"
        and result.ok
        and str(args.get("action") or "").lower() in {"create", "create_briefing"}
    ):
        # Keep [job.id] in the transcript. The 7B otherwise
        # paraphrases the tool output and the id vanishes.
        await loop._finish(str(result.output).strip(), sources, streamed="")
        return True
    if (
        name == "catalog"
        and result.ok
        and isinstance(data_dict, dict)
        and data_dict.get("mode") == "now"
    ):
        from arelis.tools.catalog import (
            DISTANCE_MODEL_NOTE,
            should_ship_distance_line,
        )

        summary = str(result.output or "").strip()
        loop._horizons_distance_text = summary
        loop._horizons_distance_ask = text
        later = 0
        calls = getattr(r, "calls", None) or []
        if isinstance(calls, list):
            later = max(0, len(calls) - call_i - 1)
        if should_ship_distance_line(text, later_calls=later):
            await loop._finish(
                summary,
                sources,
                streamed="",
                passthrough_tool="catalog",
            )
            return True
        if DISTANCE_MODEL_NOTE not in out:
            out = f"{out.rstrip()}\n\n{DISTANCE_MODEL_NOTE}"
    if (
        name == "weather"
        and isinstance(data_dict, dict)
        and str(data_dict.get("status") or "") == "not_found"
    ):
        from arelis.core.claims import exactness_after_unresolved_weather

        ctx.weather_lookup = "not_found"
        ctx.exact_need = exactness_after_unresolved_weather(ctx.exact_need)
        r.exact_need = ctx.exact_need
        line = str(result.output or "").strip()
        await loop._finish(
            line,
            sources,
            streamed="",
            passthrough_tool="weather",
        )
        return True
    bad_args_fn = _resolve_execute_symbol("_bad_args_key", _bad_args_key)
    typed = bad_args_fn(name, data_dict if not result.ok else None)
    if typed and fail_counts.get(typed, 0) >= 2:
        rep_fn = _resolve_execute_symbol("_repeated_error_reply", _repeated_error_reply)
        reply = rep_fn(name, redacted, data_dict, ctx)
        if reply:
            await loop._finish(reply, sources, streamed="")
            return True
    messages.append(loop._tool_message(name, out))
    if result.ok:
        pin_fn = _resolve_execute_symbol("_pin_plain_user", _pin_plain_user)
        pin_fn(messages, ctx, name, out, loop)
    if (
        name == "schedule"
        and result.ok
        and str(args.get("action") or "").lower() in {"list", "delete"}
    ):
        ctx.schedule_managed_ok = True
    # Successful SMS to every draft recipient → confirm and stop.
    # Otherwise the model re-opens Allow and double-texts.
    if (
        name == "send_sms"
        and result.ok
        and sms_draft is not None
        and sms_draft.complete
    ):
        sent_l = {s.lower() for s in sms_sent}
        still = [
            a
            for a in (sms_draft.resolved_aliases or sms_draft.all_tos)
            if a and a.lower() not in sent_l
        ]
        if not still:
            who = ", ".join(sms_draft.all_tos) or "them"
            await loop._finish(
                f"Sent your text to {who}.",
                sources,
                streamed="",
            )
            return True
    if (
        name == "send_email"
        and result.ok
        and email_draft is not None
        and email_draft.complete
    ):
        from arelis.core.email_complete import email_remaining

        still = email_remaining(email_draft, ctx.email_sent)
        if not still:
            who = ", ".join(email_draft.all_tos) or (
                email_draft.tool_to or email_draft.to or "them"
            )
            await loop._finish(
                f"Sent email to {who}.",
                sources,
                streamed="",
            )
            return True
    if (
        name == "contacts"
        and result.ok
        and "send_sms" not in loop._expected_tools
        and (
            looks_like_contacts_utterance(text)
            or looks_like_contacts_followup(text, loop.memory.messages)
            or "contacts" in loop._expected_tools
        )
    ):
        data = result.data if isinstance(result.data, dict) else {}
        if looks_like_contact_phone_ask(text):
            field = "phone"
        elif looks_like_contact_email_ask(text):
            field = "email"
        else:
            field = "who"
        spoken = format_contact_spoken(data, field=field)
        await loop._finish(
            spoken or out.strip() or "No contact matched.",
            sources,
            streamed="",
        )
        return True
    # A store listing is already the answer, so handing it back beats
    # letting the 7B paraphrase a list it will pad. Only once nothing
    # else is outstanding, though: "what are my deadlines? pack my
    # week" expects tasks *and* agenda, and finishing on tasks meant
    # the calendar half of the ask was silently dropped.
    if (
        name in {"tasks", "goals"}
        and result.ok
        and name in loop._expected_tools
        and not (loop._expected_tools - loop.tools_used - {name})
    ):
        await loop._finish(
            out.strip() or f"{name} done.",
            sources,
            streamed="",
        )
        return True
    if (
        name == "agenda"
        and result.ok
        and looks_like_calendar_delete(text)
        and str(args.get("action") or "").strip().lower() == "delete"
    ):
        await loop._finish(
            out.strip() or "Calendar delete finished.",
            sources,
            streamed="",
        )
        return True
    return False
