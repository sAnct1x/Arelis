"""Small helpers and checkout/login hops for turn_execute."""

from __future__ import annotations

import re
import sys
import time
from typing import Any

from arelis.core.events import Event, EventType
from arelis.core.preflight import login_check_hop_args
from arelis.core.same_call import record_same_call
from arelis.core.tool_results import publish_tool_result
from arelis.core.turn_context import TurnContext
from arelis.core.turn_scratch import chain_unfinished
from arelis.tools.safety import redact_secrets

# The cell's own refusals. A NameError or a plot ValueError is not one of
# these, and stays on the class key from #271.
_SANDBOX_REFUSALS = frozenset(
    {"_CellRefusedError", "_CellBlocked", "_ChartImportError"}
)
# Absolute paths, drive paths, and any token that contains a slash.
_PATH_TOKEN = re.compile(
    r"""(?:[A-Za-z]:[\\/]|\\\\|[/\\])[^\s'"]+|\b[\w.-]+[/\\][\w./\\-]*"""
)
_NUMBER_TOKEN = re.compile(r"\d+")


def _resolve_execute_symbol(name: str, default: Any) -> Any:
    """Resolve a monkeypatchable symbol via arelis.core.turn_execute if loaded."""
    mod = sys.modules.get("arelis.core.turn_execute")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def _tool_start_event(loop: Any, tool: str, args: dict[str, Any]) -> Event:
    """TOOL_START. draft_speech only when this turn already streamed a draft.

    Slash commands and SMS ingest publish TOOL_START without that flag, so
    they do not cancel an earlier reply that is still being spoken. A phone
    turn can set the flag, and the voice handler still skips it.
    """
    payload: dict[str, Any] = {"tool": tool, "args": args}
    if str(getattr(loop, "_painted", "") or "").strip():
        payload["draft_speech"] = True
    return Event(EventType.TOOL_START, payload)


def _refusal_text(raw: str) -> str:
    """Collapse whitespace, then drop numbers and paths.

    Two refusals that differ only by a count or a path are the same
    failure. The reply still shows the original sentence.
    """
    text = redact_secrets(raw)
    text = _PATH_TOKEN.sub(" ", text)
    text = _NUMBER_TOKEN.sub(" ", text)
    return " ".join(text.split())


def _bad_args_key(name: str, data: dict[str, Any] | None) -> str | None:
    """Count key for one repeated failure.

    A real exception keeps ``{tool}|bad_args|{Class}``. A sandbox refusal
    is keyed on its own text, with whitespace collapsed and numbers and
    paths removed, so a message that only changes a number still repeats.
    """
    if not isinstance(data, dict) or data.get("status") != "bad_args":
        return None
    error_type = data.get("error_type")
    if isinstance(error_type, str) and error_type in _SANDBOX_REFUSALS:
        raw = data.get("exc_message")
        if not isinstance(raw, str) or not raw.strip():
            return None
        message = _refusal_text(raw)
        if not message:
            return None
        return f"{name}|{message}"
    if (
        isinstance(error_type, str)
        and error_type.isidentifier()
        and len(error_type) <= 64
    ):
        return f"{name}|bad_args|{error_type}"
    return None


# The cell's own exception text, without the traceback frames. Other tools
# ship their output and let _finish rewrite a failed script.
_SHORT_ERROR_KEY = {"python": "exc_message"}


def _repeated_error_reply(
    name: str,
    redacted: str,
    data: dict[str, Any] | None,
    ctx: TurnContext,
) -> str:
    """Existing line for a repeated bad-args stop. No new sentence.

    A repeated cell error or refusal uses the fixed code line plus that
    message. A failed chart uses the chart line. Anything else is the tool
    output. The caller passes it through ``_finish``, so the dash filter
    and the script-state check still run.
    """
    from arelis.core.loop_helpers import chart_failed_reply, code_kept_failing_reply

    key = _SHORT_ERROR_KEY.get(name)
    if key and isinstance(data, dict):
        short = data.get(key)
        if isinstance(short, str) and short.strip():
            return code_kept_failing_reply(redact_secrets(short).strip())
    chart = chart_failed_reply(ctx.ledger)
    if chart:
        return chart
    return (redacted or "").strip()


def _pin_plain_user(
    messages: list[dict[str, Any]],
    ctx: TurnContext,
    name: str,
    out: str,
    loop: Any,
) -> None:
    """Put the write-up line on this request, after the tool result.

    A later request that adds it would move the last real user line, and
    the tool call above would render differently. A result that is already
    a sentence does not need one.

    Goal kind none is not a finished lookup. Pinning there tells the next
    step of a chain not to call anything. An open chain is the same even
    when the goal kind is specific: the receipt does not cover the rest.
    """
    from arelis.core.agent_loop import _WRITE_AFTER_TOOL_NOTICE, _tool_followup_fallback
    from arelis.core.failure_copy import (
        should_nudge_write_after_algebra,
        should_nudge_write_after_page,
    )
    from arelis.core.turn_goal import receipt_serves_goal

    if getattr(ctx.goal, "kind", "none") == "none":
        return
    if chain_unfinished(loop, ctx):
        return
    if should_nudge_write_after_page(name, out) or should_nudge_write_after_algebra(name):
        return
    if not receipt_serves_goal(ctx.goal, name, out):
        return
    line = _tool_followup_fallback(
        out, name, ask=ctx.text, data=ctx.last_ok_tool_data
    )
    raw = (out or "").strip()
    shipped = line.strip()
    if shipped and (shipped == raw or (raw and shipped in raw)):
        return
    if any(item.get("content") == _WRITE_AFTER_TOOL_NOTICE for item in messages):
        return
    messages.append({"role": "user", "content": _WRITE_AFTER_TOOL_NOTICE})
    # Same request as the tool call, so the next prompt extends that call
    # instead of starting a system line where the previous one ended.
    from arelis.core.agent_loop import append_tool_free_nudge

    append_tool_free_nudge(messages)


async def _pay_checkout_receipt(
    loop: Any,
    ctx: TurnContext,
    data_dict: dict[str, Any] | None,
) -> str:
    """Read the checkout tab once. No second tool call / Allow card."""
    from arelis.browser.walls import checkout_receipt

    data = data_dict or {}
    title = str(data.get("title") or "")
    url = str(data.get("url") or ctx.last_browser_url or "")
    heading = ""
    body = ""
    tool = loop.tools.get("browser")
    session = getattr(tool, "session", None)
    reader = getattr(session, "read", None)
    if callable(reader):
        try:
            read = await reader()
        except Exception:
            read = None
        if read is not None and getattr(read, "ok", False):
            got = read.data if isinstance(read.data, dict) else {}
            title = str(got.get("title") or title)
            url = str(got.get("url") or url)
            heading = str(got.get("heading") or "")
            body = str(read.output or "")
    return checkout_receipt(url=url, title=title, heading=heading, body=body)


async def _login_check_hop(
    loop: Any,
    ctx: TurnContext,
    text: str,
    *,
    snapshot: str,
    landed_url: str,
    sources: list[tuple[str, str]],
) -> bool:
    """Open login once, then stop so they can type the password."""
    from arelis.core.turn_goal import LOGIN_READY_REPLY

    ctx.browser_login_hop = True
    hop = login_check_hop_args(snapshot, landed_url)
    await loop.bus.publish(
        Event(EventType.THINKING, {"text": "login check; opening sign-in"})
    )
    tool_start_event = _resolve_execute_symbol("_tool_start_event", _tool_start_event)
    await loop.bus.publish(tool_start_event(loop, "browser", hop))
    t0 = time.perf_counter()
    result = await loop.tools.call("browser", **hop)
    ms = int((time.perf_counter() - t0) * 1000)
    if loop._timer is not None:
        loop._timer.tool_ms += ms
        loop._timer.tools.append("browser")
    data = result.data if isinstance(result.data, dict) else {}
    if result.ok:
        record_same_call(ctx.same_ok, "browser", hop)
        landed = str(data.get("url") or "").strip()
        if landed:
            ctx.last_browser_url = landed
        ctx.last_browser_snapshot = str(result.output or "")
        if str(hop.get("action") or "").strip().lower() == "click":
            ctx.browser_clicked = True
    await publish_tool_result(loop.bus, "browser", result)
    wall = str(data.get("wall") or "")
    if str(data.get("code") or "") in {"YOUR_TURN", "SECRET_FIELD"}:
        await loop.bus.publish(
            Event(
                EventType.TURN_PAUSE,
                {"reason": "your_turn", "kind": wall or "login"},
            )
        )
    await loop._finish(
        LOGIN_READY_REPLY if result.ok else (
            "I could not open the login page. The tab is still there."
        ),
        sources,
        streamed="",
    )
    return True
