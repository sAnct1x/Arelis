"""Open and drive the user's real browser (no credential entry)."""

from __future__ import annotations

import logging
from typing import Any

from arelis.browser.aliases import resolve_target
from arelis.browser.session import BrowserSession
from arelis.core.preflight import rewrite_browser_action
from arelis.paths import display_path as _project_rel
from arelis.paths import outputs_dir
from arelis.tools.base import ToolResult
from arelis.tools.browser_tool_interact import (
    _looks_like_ref,
    _scroll_amount,
    _to_tool_file,
    run_interact_action,
)
from arelis.tools.browser_tool_nav import (
    _to_tool,
    ensure_browser,
    open_or_navigate,
    revive_once,
    run_nav_action,
)

log = logging.getLogger(__name__)

_ACTIONS = (
    "open",
    "navigate",
    "snapshot",
    "read",
    "maps",
    "search",
    "reserve",
    "click",
    "type",
    "tabs",
    "relaunch",
    "screenshot",
    "scroll",
    "press",
    "select",
    "wait",
    "back",
    "forward",
    "reload",
    "find",
    "download",
    "upload",
    "pdf",
    "hover",
    "dblclick",
    "right_click",
    "drag",
    "watch",
    "batch",
)
_MAX_BATCH_STEPS = 8
# Read/navigation aliases only; never alias click/type/press/upload (gated in policy.py).
_SAFE_ACTION_ALIASES: dict[str, str] = {
    "goto": "navigate",
    "visit": "navigate",
    "go_back": "back",
    "go_forward": "forward",
    "refresh": "reload",
    "capture": "screenshot",
    "list_tabs": "tabs",
    "inspect": "snapshot",
}

__all__ = [
    "_ACTIONS",
    "_SAFE_ACTION_ALIASES",
    "BrowserTool",
    "_looks_like_ref",
    "_project_rel",
    "_scroll_amount",
    "_to_tool",
    "_to_tool_file",
    "outputs_dir",
    "resolve_target",
]


class BrowserTool:
    name = "browser"
    description = (
        "Drive Arelis' own Chrome window (data/browser-profile/), not the "
        "daily browser. You watch it. Prefer this when they ask to pull up / "
        "open / go to a site or click around a page. Use search/scrape when "
        "YOU need to read the web without opening a window. Never type "
        "passwords or OTP codes. If a captcha, sign-in, or Book/Pay/Order "
        "screen appears, stop and tell the user it is their turn, do not "
        "solve captchas or click Pay. "
        "Actions: open (alias or https URL in her window), navigate (same "
        "window), snapshot (visible click targets, ranked, not footer "
        "chrome), read (compact text of the tab she is on, not scrape), "
        "maps (directions in her window + a phone link), "
        "search (Google / YouTube / Amazon results in her window), "
        "reserve (OpenTable / Resy / Google, fills party/date/time; you click Book), "
        "click(ref) or click(text='Sign in') or click(nth=1) for the first "
        "result (clicks immediately; the result includes the new snapshot), "
        "type(text=…, into='search') or type(ref), "
        "type(who=Mom, into=email|phone|name|work_phone) fills that "
        "contacts.yaml field (no street address), "
        "scroll, press(key), select(ref or into, text=option), "
        "wait(seconds) or wait(url=/home) / wait(text=…) / wait(heading=…) "
        "(poll the tab, cap 8s, then snapshot), "
        "back, forward, reload, find(text) lists matches, "
        "tabs (no args lists index|title|url; select=Gmail or select=0; "
        "tab=new|close, close is the current tab only), "
        "screenshot (PNG under outputs/images/, then vision to describe), "
        "download (ref of the save link → outputs/downloads/), "
        "upload (path under workspace roots or outputs/, confirm; "
        "type=file is refused on type), "
        "pdf (this tab → outputs/documents/), "
        "hover / dblclick / right_click / drag on a snapshot ref "
        "(no glow wait; walls still apply). x,y only after screenshot "
        "then vision this turn, not computer-use by default. "
        "watch (poll title/url/text while Arelis is open; Drive says "
        "Watching; Stop cancels; notify on hit), "
        "relaunch (restarts HER window only; optional url opens after). "
        "You plan the drive: search, click the first result, read, go back. "
        "Prefer open when they only asked to pull up a site. Prefer read "
        "when they ask what is on this tab/page. Prefer maps when they ask "
        "for directions, opens Maps in her window and returns a phone link. "
        "Do not scrape for directions. Prefer search when they ask to look "
        "something up on YouTube / Google / Amazon in her window. Add to "
        "cart is fine; stop before Checkout / Pay / Buy now. "
        "Sign in on the current page: click(text='Sign in') or snapshot then "
        "click by ref. There is no goto_sign_in action. Username they "
        "provide can be typed into a non-secret field; never type passwords "
        "or OTP. Prefer reserve when they ask to book a table. That opens "
        "OpenTable (or Resy / Google) with party, date, and time in the URL. "
        "Type remaining non-secret fields. Never click Book / Reserve / "
        "Confirm reservation, that is their turn. "
        "Optional browser=default|chrome|edge|firefox; "
        "private=true for Firefox private; full_page=true for screenshot."
    )
    risk = "side_effect"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(_ACTIONS),
                "description": (
                    "open / navigate / snapshot / read / maps / search / "
                    "reserve / click / type / scroll / press / select / wait / "
                    "back / forward / reload / find / tabs / screenshot / "
                    "download / upload / pdf / hover / dblclick / "
                    "right_click / drag / watch / relaunch / batch"
                ),
            },
            "steps": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "Sequential browser actions to run in one call (max 8). "
                    "Stops on first error or your-turn wall."
                ),
            },
            "snapshot": {
                "type": "boolean",
                "description": (
                    "open: return a compact interactive snapshot immediately "
                    "when you plan to click or type next."
                ),
            },
            "url": {
                "type": "string",
                "description": (
                    "https URL or alias for open/navigate/relaunch "
                    "(youtube, gmail, …). On relaunch, opens after restart."
                ),
            },
            "target": {
                "type": "string",
                "description": "Alias for url (open/navigate/relaunch)",
            },
            "ref": {
                "type": "string",
                "description": "Element ref from snapshot (e.g. e3) for click/type",
            },
            "text": {
                "type": "string",
                "description": (
                    "click/find: visible label (e.g. Sign in). "
                    "type: the string to type. select: the option to pick."
                ),
            },
            "into": {
                "type": "string",
                "description": (
                    "type/select: field label (search, email, party). "
                    "Empty type prefers the search box. "
                    "With who=: name / phone / email / work_phone."
                ),
            },
            "who": {
                "type": "string",
                "description": (
                    "type: contact in contacts.yaml. Fills name, phone, "
                    "email, or work_phone into that field. No street address."
                ),
            },
            "heading": {
                "type": "string",
                "description": "wait: visible h1 / title needle to poll for",
            },
            "nth": {
                "type": "integer",
                "description": "click/find: 1-based result (1 = first)",
            },
            "select": {
                "type": "string",
                "description": (
                    "tabs: 0-based index or title substring. "
                    "Close is the current tab only, not a title."
                ),
            },
            "tab": {
                "type": "string",
                "description": "tabs: new / close (optional url on new)",
            },
            "focus": {
                "type": "string",
                "description": "snapshot: results = short result links only",
            },
            "browser": {
                "type": "string",
                "enum": ["default", "chrome", "edge", "firefox"],
                "description": "Which browser; default = system default",
            },
            "private": {
                "type": "boolean",
                "description": "Firefox private / ephemeral profile only",
            },
            "full_page": {
                "type": "boolean",
                "description": "For screenshot: capture full scrollable page",
            },
            "direction": {
                "type": "string",
                "description": "scroll: up / down / left / right / page",
            },
            "amount": {
                "type": "integer",
                "description": "scroll pixels (default 600)",
            },
            "key": {
                "type": "string",
                "description": "press: Enter, Escape, Tab, arrows, Space",
            },
            "seconds": {
                "type": "number",
                "description": (
                    "wait: cap 0.2-8s. Default 1s to sleep, 8s when "
                    "url/text/heading is set"
                ),
            },
            "destination": {
                "type": "string",
                "description": "maps: place or address to route to",
            },
            "origin": {
                "type": "string",
                "description": "maps: optional start (home, a place). Phone link omits this.",
            },
            "mode": {
                "type": "string",
                "description": "maps: driving / walking / transit / bicycling",
            },
            "query": {
                "type": "string",
                "description": "search: what to look up on Google / YouTube / Amazon",
            },
            "site": {
                "type": "string",
                "description": (
                    "search: google / youtube / amazon; "
                    "reserve: opentable (default) / resy / google"
                ),
            },
            "place": {
                "type": "string",
                "description": "reserve: restaurant or venue name",
            },
            "date": {
                "type": "string",
                "description": "reserve: YYYY-MM-DD (or M/D/YYYY)",
            },
            "time": {
                "type": "string",
                "description": "reserve: HH:MM or 7pm",
            },
            "party": {
                "type": "integer",
                "description": "reserve: party size (default 2)",
            },
            "name": {
                "type": "string",
                "description": "reserve: guest name to type into a non-secret field",
            },
            "phone": {
                "type": "string",
                "description": "reserve: callback number to type (never a card number)",
            },
            "notes": {
                "type": "string",
                "description": "reserve: special requests to type if a notes field exists",
            },
            "path": {
                "type": "string",
                "description": (
                    "upload: file under workspace roots or outputs/. "
                    "download/pdf choose their own dest."
                ),
            },
            "x": {
                "type": "number",
                "description": (
                    "Pixel X. Only after screenshot then vision this turn."
                ),
            },
            "y": {
                "type": "number",
                "description": (
                    "Pixel Y. Only after screenshot then vision this turn."
                ),
            },
            "to": {
                "type": "string",
                "description": "drag: destination snapshot ref",
            },
            "to_x": {
                "type": "number",
                "description": "drag: destination pixel X (with x,y)",
            },
            "to_y": {
                "type": "number",
                "description": "drag: destination pixel Y (with x,y)",
            },
        },
        "required": ["action"],
    }

    def __init__(
        self,
        session: BrowserSession,
        *,
        aliases: dict[str, str] | None = None,
        event_sink: Any | None = None,
        workspace: Any | None = None,
    ) -> None:
        self.session = session
        self.aliases = dict(aliases or {})
        # Optional callable(kind: str, **payload) for Thinking telemetry.
        self._event_sink = event_sink
        self.workspace = workspace
        self._revived = False
        self._playwright_missing = False
        self.pixel_ok = False

    def _emit(self, kind: str, **payload: Any) -> None:
        if self._event_sink is None:
            return
        try:
            self._event_sink(kind, **payload)
        except Exception:
            log.debug("browser event sink failed", exc_info=True)

    async def run(self, **kwargs: Any) -> ToolResult:
        raw_steps = kwargs.get("steps")
        raw_action = str(kwargs.get("action") or "").strip().lower()
        if raw_action == "batch" or isinstance(raw_steps, list):
            return await self._run_batch(kwargs, raw_action, raw_steps)
        return await self._run_one(kwargs)

    async def _run_batch(
        self,
        kwargs: dict[str, Any],
        raw_action: str,
        raw_steps: Any,
    ) -> ToolResult:
        steps: list[dict[str, Any]] = []
        if raw_action and raw_action != "batch":
            first = {k: v for k, v in kwargs.items() if k != "steps"}
            steps.append(first)
        if isinstance(raw_steps, list):
            for item in raw_steps:
                if isinstance(item, dict):
                    steps.append(dict(item))
        if not steps:
            return ToolResult(ok=False, output="batch needs a non-empty steps list.")
        if len(steps) > _MAX_BATCH_STEPS:
            steps = steps[:_MAX_BATCH_STEPS]
        outputs: list[str] = []
        last_res = ToolResult(ok=True, output="Done.")
        ran = 0
        for step in steps:
            res = await self._run_one(step)
            ran += 1
            if res.output:
                outputs.append(res.output)
            last_res = res
            code = str((res.data or {}).get("code") or "")
            if not res.ok or code in {"YOUR_TURN", "SECRET_FIELD"}:
                break
        data = dict(last_res.data or {})
        data["steps_run"] = ran
        return ToolResult(
            ok=last_res.ok,
            output="\n\n".join(outputs).strip() or last_res.output,
            data=data,
        )

    async def _run_one(self, kwargs: dict[str, Any]) -> ToolResult:
        action = str(kwargs.get("action") or "").strip().lower()
        browser = str(kwargs.get("browser") or "default").strip().lower()
        private = bool(kwargs.get("private"))
        # The model invented this action. There is no sign-in state to open.
        # Reject it here so a missing page cannot turn the call into a crash.
        if action == "goto_sign_in":
            return ToolResult(
                ok=False,
                output=(
                    "There is no action 'goto_sign_in'. "
                    "There is no sign-in state to open."
                ),
            )
        rewritten = rewrite_browser_action(action)
        invented_note = ""
        if rewritten is not None:
            invented_note = (
                f"There is no action {action!r}. Snapshot of the current tab. "
                "Next: click the Sign in / Log in control by ref. Do not invent "
                "a receipt. Password/OTP fields are their turn."
            )
            action = rewritten
        else:
            action = _SAFE_ACTION_ALIASES.get(action, action)
        if action not in _ACTIONS or action == "batch":
            return ToolResult(
                ok=False,
                output=(
                    f"Unknown action {action!r}. Use: " + ", ".join(_ACTIONS) + "."
                ),
            )

        self._revived = False

        handled = await run_nav_action(
            self, action, browser, private, invented_note, kwargs
        )
        if handled is not None:
            return handled
        handled = await run_interact_action(
            self, action, browser, private, kwargs
        )
        if handled is not None:
            return handled
        return ToolResult(ok=False, output=f"Unhandled action {action!r}.")

    async def _open_or_navigate(
        self,
        action: str,
        target: str,
        *,
        browser: str,
        private: bool,
        already_ensured: bool = False,
        prefix: str = "",
        want_snapshot: bool = False,
    ) -> ToolResult:
        return await open_or_navigate(
            self,
            action,
            target,
            browser=browser,
            private=private,
            already_ensured=already_ensured,
            prefix=prefix,
            want_snapshot=want_snapshot,
        )

    async def _revive_once(
        self, browser: str, private: bool, prior: ToolResult
    ) -> bool:
        return await revive_once(self, browser, private, prior)

    async def _ensure(self, browser: str, private: bool) -> ToolResult:
        return await ensure_browser(self, browser, private)
