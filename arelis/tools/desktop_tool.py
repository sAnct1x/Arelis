"""Drive the user's Windows session (no shell, no OS trees)."""

from __future__ import annotations

import logging
import re
from typing import Any

from arelis.browser.pixels import parse_xy
from arelis.desktop.session import DesktopSession
from arelis.tools.base import ToolResult

log = logging.getLogger(__name__)

_ACTIONS = (
    "open",
    "windows",
    "monitors",
    "focus",
    "snapshot",
    "read",
    "click",
    "type",
    "press",
    "hotkey",
    "scroll",
    "screenshot",
    "wait",
)
_ACTION_ALIASES: dict[str, str] = {
    "look": "screenshot",
    "capture": "screenshot",
    "screen": "screenshot",
    "launch": "open",
    "start": "open",
    "run": "open",
    "list_windows": "windows",
    "list_monitors": "monitors",
    "displays": "monitors",
    "screens": "monitors",
    "switch": "focus",
    "activate": "focus",
    "sleep": "wait",
    "shortcut": "hotkey",
    "combo": "hotkey",
    "press_key": "press",
    "type_text": "type",
    "input": "type",
    "write": "type",
}
_INT_LEADING = re.compile(r"[-+]?\d+")
_FLOAT_LEADING = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)")


class DesktopTool:
    name = "desktop"
    description = (
        "Drive the user's Windows session, open apps, switch windows, "
        "type, click. Not a shell and not her Chrome (use browser for the web). "
        "Prefer this when they ask to open a Windows app, or to look at "
        "something on a monitor (a book, a problem, a window). "
        "Actions: open (app name / Start Menu title, never a raw .exe path), "
        "windows (list titles), monitors (list displays), "
        "focus (bring one forward), "
        "snapshot (named controls in the focused window, not a "
        "monitor grab), "
        "read (compact visible names), "
        "click(ref or text or nth; x,y only after screenshot then vision "
        "this turn), type(text, optional into= field), press(key), "
        "hotkey(ctrl+s), scroll, screenshot (monitor or window title"
        "grabs then reads text; use this when they ask to see the "
        "screen / a monitor; vision only for a diagram), wait. "
        "You plan the drive: open notepad, type hello. "
        "Never start cmd, PowerShell, regedit, or anything that wants "
        "Administrator. Never type passwords. Stop on Pay / delete / "
        "Empty Recycle Bin / Uninstall / Format, that is their turn."
    )
    risk = "side_effect"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(_ACTIONS),
                "description": (
                    "open / windows / monitors / focus / snapshot / read / "
                    "click / type / press / hotkey / scroll / screenshot / wait"
                ),
            },
            "target": {
                "type": "string",
                "description": (
                    "open/focus: app or window name. "
                    "screenshot: monitor (1, left, right, primary) or a "
                    "window title (the book, Adobe, Kindle)."
                ),
            },
            "find": {
                "type": "string",
                "description": (
                    "screenshot: problem number or paragraph to resolve "
                    "on the still (e.g. 2.22, second paragraph)."
                ),
            },
            "ref": {
                "type": "string",
                "description": "Control ref from snapshot (e.g. d3).",
            },
            "text": {
                "type": "string",
                "description": "click: visible label. type: string to type.",
            },
            "into": {
                "type": "string",
                "description": "type: field label to focus first.",
            },
            "key": {
                "type": "string",
                "description": "press: Enter, Escape, Tab, arrows, Space.",
            },
            "keys": {
                "type": "string",
                "description": "hotkey: ctrl+s, alt+f4 (refused if destructive).",
            },
            "nth": {
                "type": "integer",
                "description": "click: 1-based match.",
            },
            "direction": {
                "type": "string",
                "description": "scroll: up / down.",
            },
            "amount": {
                "type": "integer",
                "description": "scroll notches (default 3).",
            },
            "seconds": {
                "type": "number",
                "description": "wait: 0.2-8s (default 1).",
            },
            "x": {
                "type": "number",
                "description": "Pixel X. Only after screenshot then vision this turn.",
            },
            "y": {
                "type": "number",
                "description": "Pixel Y. Only after screenshot then vision this turn.",
            },
        },
        "required": ["action"],
    }

    def __init__(
        self,
        session: DesktopSession | None = None,
        *,
        aliases: dict[str, str] | None = None,
    ) -> None:
        self.session = session or DesktopSession(aliases=aliases)
        if aliases:
            self.session.aliases.update(aliases)
        self.pixel_ok = False

    async def run(self, **kwargs: Any) -> ToolResult:
        raw_action = str(kwargs.get("action") or "").strip().lower().replace("-", "_")
        pointer_aliases = {
            "dblclick": "dblclick",
            "double_click": "dblclick",
            "doubleclick": "dblclick",
            "right_click": "right_click",
            "rightclick": "right_click",
            "hover": "hover",
        }
        arrange_aliases = {
            "maximize": "maximize",
            "minimize": "minimize",
            "restore": "restore",
            "snap_left": "snap_left",
            "snap_right": "snap_right",
        }
        target = _first_str(
            kwargs, ("target", "app", "window", "title", "name", "monitor", "url")
        )
        if raw_action in arrange_aliases:
            result = await self.session.arrange(arrange_aliases[raw_action], target=target)
            return ToolResult(ok=result.ok, output=result.output, data=result.data)
        if raw_action == "drag":
            x, y = parse_xy(kwargs)
            to_x = kwargs.get("to_x")
            to_y = kwargs.get("to_y")
            try:
                tx = float(to_x) if to_x is not None else None
                ty = float(to_y) if to_y is not None else None
            except (TypeError, ValueError):
                tx, ty = None, None
            result = await self.session.drag(
                ref=str(kwargs.get("ref") or ""),
                text=str(kwargs.get("text") or ""),
                to=str(kwargs.get("to") or kwargs.get("into") or target),
                x=x,
                y=y,
                to_x=tx,
                to_y=ty,
                pixel_ok=self.pixel_ok,
            )
            return ToolResult(ok=result.ok, output=result.output, data=result.data)
        mapped = _ACTION_ALIASES.get(raw_action, raw_action)
        pointer_verb = pointer_aliases.get(mapped, "click")
        action = "click" if mapped in pointer_aliases else mapped
        if action not in _ACTIONS:
            return ToolResult(
                ok=False,
                output="Unknown action {!r}. Use: {}.".format(
                    raw_action, ", ".join(_ACTIONS)
                ),
            )
        try:
            if action == "open":
                result = await self.session.open(target)
            elif action == "windows":
                result = await self.session.windows()
            elif action == "monitors":
                result = await self.session.monitors()
            elif action == "focus":
                if target.lower().replace("-", "_") in arrange_aliases:
                    result = await self.session.arrange(target.lower().replace("-", "_"))
                else:
                    result = await self.session.focus(target)
            elif action == "snapshot":
                result = await self.session.snapshot()
            elif action == "read":
                result = await self.session.read()
            elif action == "type":
                text = _first_str(kwargs, ("text", "value", "content"))
                if not text:
                    return ToolResult(ok=False, output="type needs text.")
                into = _first_str(kwargs, ("into", "field")) or target
                result = await self.session.type_into(
                    text,
                    into=into,
                    ref=str(kwargs.get("ref") or ""),
                    clear=bool(kwargs.get("clear", False)),
                )
            elif action == "press":
                key = str(kwargs.get("key") or kwargs.get("text") or "").strip()
                if not key:
                    return ToolResult(ok=False, output="press needs key.")
                result = await self.session.press(key)
            elif action == "hotkey":
                combo = _hotkey_combo(kwargs)
                if not combo:
                    return ToolResult(ok=False, output="hotkey needs keys (e.g. ctrl+s).")
                result = await self.session.hotkey(combo)
            elif action == "click":
                x, y = parse_xy(kwargs)
                nth = _parse_int(kwargs.get("nth"), 0)
                result = await self.session.click(
                    ref=str(kwargs.get("ref") or ""),
                    text=str(kwargs.get("text") or ""),
                    nth=nth,
                    x=x,
                    y=y,
                    pixel_ok=self.pixel_ok,
                    verb=pointer_verb,
                )
            elif action == "scroll":
                raw_amount = kwargs.get("amount")
                if raw_amount is None:
                    raw_amount = kwargs.get("clicks")
                amount = _parse_int(raw_amount, 3)
                raw_dir = kwargs.get("direction")
                direction = str(raw_dir or "down")
                if amount < 0 and not str(raw_dir or "").strip():
                    direction = "up"
                    amount = abs(amount)
                result = await self.session.scroll(
                    direction,
                    amount=amount,
                )
            elif action == "screenshot":
                result = await self.session.screenshot(
                    target,
                    find=str(kwargs.get("find") or ""),
                )
            else:
                result = await self.session.wait(
                    _parse_float(kwargs.get("seconds"), 1.0)
                )
        except Exception as exc:
            log.debug("desktop %s failed", action, exc_info=True)
            return ToolResult(ok=False, output=str(exc))
        return ToolResult(ok=result.ok, output=result.output, data=result.data)


def _first_str(kwargs: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = kwargs.get(key)
        if val is None:
            continue
        text = str(val).strip()
        if text:
            return text
    return ""


def _hotkey_combo(kwargs: dict[str, Any]) -> str:
    for key in ("keys", "shortcut", "combo", "key"):
        val = kwargs.get(key)
        if val is None:
            continue
        if isinstance(val, (list, tuple)):
            parts = [str(part).strip() for part in val if str(part).strip()]
            if parts:
                return "+".join(parts)
        else:
            text = str(val).strip()
            if text:
                return text
    return ""


def _parse_int(raw: Any, default: int) -> int:
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, (int, float)):
        return int(raw)
    hit = _INT_LEADING.search(str(raw).strip())
    if hit:
        try:
            return int(hit.group(0))
        except ValueError:
            return default
    return default


def _parse_float(raw: Any, default: float) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, (int, float)):
        return float(raw)
    hit = _FLOAT_LEADING.search(str(raw).strip())
    if hit:
        try:
            return float(hit.group(0))
        except ValueError:
            return default
    return default
