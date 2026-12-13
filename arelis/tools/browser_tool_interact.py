"""Page interaction, screenshot, download, upload, and PDF handlers for BrowserTool."""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from arelis.paths import display_path as _project_rel
from arelis.paths import outputs_dir
from arelis.tools.base import ToolResult
from arelis.tools.browser_tool_nav import _to_tool


def _scroll_amount(raw: Any, default: int = 600) -> int:
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, (int, float)):
        return int(raw) or default
    text = str(raw).strip().lower()
    if text.endswith("px"):
        text = text[:-2].strip()
    if not text:
        return default
    try:
        return int(float(text)) or default
    except (TypeError, ValueError):
        return default


def _looks_like_ref(raw: str) -> bool:
    text = (raw or "").strip().lower()
    return len(text) >= 2 and text[0] == "e" and text[1:].isdigit()


def _to_tool_file(result: Any) -> ToolResult:
    tool = _to_tool(result)
    if not tool.ok:
        return tool
    mod = sys.modules.get("arelis.tools.browser_tool")
    rel_fn = getattr(mod, "_project_rel", _project_rel) if mod is not None else _project_rel
    raw = str((tool.data or {}).get("abs_path") or (tool.data or {}).get("path") or "")
    if raw:
        short = rel_fn(raw)
        tool.data["path"] = short
        tool.data["abs_path"] = raw
        if short not in tool.output:
            tool.output = f"{tool.output}\nSaved: {short}"
    return tool


async def run_interact_action(
    tool: Any,
    action: str,
    browser: str,
    private: bool,
    kwargs: dict[str, Any],
) -> ToolResult | None:
    """Dispatch click, type, screenshot, scroll, press, select, find, files, and pointer actions."""
    if action == "click":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            if await tool._revive_once(browser, private, ensured):
                ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        ref = str(kwargs.get("ref") or "").strip()
        text = str(kwargs.get("text") or "").strip()
        try:
            nth = int(kwargs.get("nth") or 0)
        except (TypeError, ValueError):
            nth = 0
        if not ref and not text and nth < 1:
            return ToolResult(
                ok=False,
                output=(
                    "click needs ref, text (the visible label), or nth=1 "
                    "for the first result."
                ),
            )
        result = await tool.session.click(ref, text=text, nth=nth)
        if not result.ok and await tool._revive_once(
            browser, private, _to_tool(result)
        ):
            result = await tool.session.click(ref, text=text, nth=nth)
        tool._emit("browser_click", ref=ref or text or f"nth={nth}", ok=result.ok)
        return _to_tool(result)

    if action == "type":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        ref = str(kwargs.get("ref") or "").strip()
        text = str(kwargs.get("text") or "")
        into = str(kwargs.get("into") or kwargs.get("target") or "").strip()
        who = str(kwargs.get("who") or "").strip()
        if ref and not _looks_like_ref(ref) and not into:
            into, ref = ref, ""
        fill_data: dict[str, Any] = {}
        if who:
            from arelis.browser.fill import fill_from_who

            filled, fill_data = fill_from_who(who, into=into)
            if fill_data.get("error"):
                return ToolResult(
                    ok=False,
                    output=str(fill_data["error"]),
                    data=fill_data,
                )
            text = filled
        elif text == "" and "text" not in kwargs:
            return ToolResult(ok=False, output="type needs text.")
        result = await tool.session.type_text(ref, text, into=into)
        if result.ok and fill_data:
            data = dict(result.data or {})
            data.update(
                {k: v for k, v in fill_data.items() if k != "error"}
            )
            result.data = data
        tool._emit("browser_type", ref=ref or into or "field", ok=result.ok)
        return _to_tool(result)

    if action == "screenshot":
        # Never write a PNG until the session is connected (R10 / S12).
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            code = str((ensured.data or {}).get("code") or "")
            if code == "PROFILE_LOCKED":
                return ToolResult(
                    ok=False,
                    output=(
                        ensured.output
                        + "\nScreenshot skipped, connect or Allow relaunch first "
                        "(no image file written)."
                    ),
                    data=dict(ensured.data or {}),
                )
            return ensured
        full_page = bool(kwargs.get("full_page"))
        mod = sys.modules.get("arelis.tools.browser_tool")
        out_fn = getattr(mod, "outputs_dir", outputs_dir) if mod is not None else outputs_dir
        rel_fn = getattr(mod, "_project_rel", _project_rel) if mod is not None else _project_rel
        out_dir = str(out_fn() / "images")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = os.path.join(
            out_dir, f"browser_{stamp}_{uuid4().hex[:8]}.png"
        )
        result = await tool.session.screenshot(path, full_page=full_page)
        tool._emit(
            "browser_screenshot",
            path=path,
            full_page=full_page,
            ok=result.ok,
        )
        res = _to_tool(result)
        if res.ok:
            from arelis.look_scratch import note_look_scratch

            note_look_scratch(str(res.data.get("path") or path))
            # Built under the outputs directory, so this shortens rather than
            # falling back to an absolute path.
            res.data["path"] = rel_fn(str(res.data.get("path") or path))
            res.output = (
                f"{res.output}\nSaved: {res.data['path']}\n"
                "Call vision with this path to describe what is on screen."
            )
        return res

    if action == "scroll":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        result = await tool.session.scroll(
            direction=str(kwargs.get("direction") or "down"),
            amount=_scroll_amount(kwargs.get("amount"), 600),
            ref=str(kwargs.get("ref") or "").strip(),
        )
        tool._emit("browser_scroll", ok=result.ok)
        return _to_tool(result)

    if action == "press":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        key = str(kwargs.get("key") or kwargs.get("text") or "").strip()
        if not key:
            return ToolResult(ok=False, output="press needs key (Enter, Escape, Tab).")
        result = await tool.session.press(key)
        tool._emit("browser_press", key=key, ok=result.ok)
        return _to_tool(result)

    if action == "select":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        ref = str(kwargs.get("ref") or "").strip()
        value = str(kwargs.get("text") or kwargs.get("value") or "").strip()
        into = str(kwargs.get("into") or "").strip()
        if ref and not _looks_like_ref(ref) and not into:
            into, ref = ref, ""
        if not value:
            return ToolResult(ok=False, output="select needs text (the option).")
        result = await tool.session.select_option(ref, value, into=into)
        tool._emit("browser_select", ref=ref or into or "select", ok=result.ok)
        return _to_tool(result)

    if action == "find":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        text = str(kwargs.get("text") or kwargs.get("query") or "").strip()
        try:
            nth = int(kwargs.get("nth") or 0)
        except (TypeError, ValueError):
            nth = 0
        result = await tool.session.find(text, nth=nth)
        tool._emit("browser_find", text=text, ok=result.ok)
        return _to_tool(result)

    if action == "download":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        from arelis.browser.files import downloads_dir, safe_filename

        ref = str(kwargs.get("ref") or "").strip()
        text = str(kwargs.get("text") or "").strip()
        try:
            nth = int(kwargs.get("nth") or 0)
        except (TypeError, ValueError):
            nth = 0
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        dest = downloads_dir() / safe_filename(
            text or ref or "download",
            fallback=f"browser_{stamp}_{uuid4().hex[:8]}",
        )
        result = await tool.session.download(
            str(dest), ref=ref, text=text, nth=nth
        )
        tool._emit("browser_download", ok=result.ok, path=str(dest))
        return _to_tool_file(result)

    if action == "upload":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        from arelis.browser.files import resolve_upload_path

        raw_path = str(kwargs.get("path") or kwargs.get("url") or "").strip()
        allowed, err = resolve_upload_path(
            raw_path, workspace=tool.workspace
        )
        if allowed is None:
            return ToolResult(
                ok=False,
                output=err,
                data={"code": "UPLOAD_PATH"},
            )
        ref = str(kwargs.get("ref") or "").strip()
        into = str(kwargs.get("into") or kwargs.get("text") or "").strip()
        if ref and not _looks_like_ref(ref) and not into:
            into, ref = ref, ""
        result = await tool.session.upload(
            ref, str(allowed), into=into
        )
        tool._emit("browser_upload", ok=result.ok, path=str(allowed))
        return _to_tool(result)

    if action == "pdf":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        from arelis.browser.files import documents_dir, safe_filename

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        dest = documents_dir() / safe_filename(
            str(kwargs.get("text") or "tab"),
            fallback=f"browser_{stamp}_{uuid4().hex[:8]}",
            suffix=".pdf",
        )
        result = await tool.session.pdf(str(dest))
        tool._emit("browser_pdf", ok=result.ok, path=str(dest))
        return _to_tool_file(result)

    if action in {"hover", "dblclick", "right_click", "drag"}:
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        from arelis.browser.pixels import parse_to_xy, parse_xy, xy_refused

        x, y = parse_xy(kwargs)
        if (x is not None or y is not None) and not tool.pixel_ok:
            return ToolResult(
                ok=False,
                output=xy_refused(),
                data={"code": "PIXEL_GATE"},
            )
        ref = str(kwargs.get("ref") or "").strip()
        text = str(kwargs.get("text") or "").strip()
        try:
            nth = int(kwargs.get("nth") or 0)
        except (TypeError, ValueError):
            nth = 0
        if action == "hover":
            result = await tool.session.hover(
                ref, text=text, nth=nth, x=x, y=y
            )
        elif action == "dblclick":
            result = await tool.session.dblclick(
                ref, text=text, nth=nth, x=x, y=y
            )
        elif action == "right_click":
            result = await tool.session.right_click(
                ref, text=text, nth=nth, x=x, y=y
            )
        else:
            to_x, to_y = parse_to_xy(kwargs)
            result = await tool.session.drag(
                ref,
                to=str(kwargs.get("to") or "").strip(),
                text=text,
                nth=nth,
                x=x,
                y=y,
                to_x=to_x,
                to_y=to_y,
            )
        tool._emit(f"browser_{action}", ref=ref or "xy", ok=result.ok)
        return _to_tool(result)

    return None
