"""Browser and desktop intent classifiers, blocks, and arg drafters for preflight."""

from __future__ import annotations

import re
from typing import Any

from arelis.core.intent_catalog import (
    BARE_SIGNIN,
    BROWSER_CART,
    BROWSER_CLICK_SIGNIN,
    BROWSER_FIRST,
    BROWSER_MAPS,
    BROWSER_READ,
    BROWSER_RESERVE,
    BROWSER_SEARCH,
    HOWTO_SIGNIN,
    first_unnegated,
)
from arelis.core.sms_complete import looks_like_browser_or_url

# Open/drive the user's real browser (not scrape-for-me).
_BROWSER = re.compile(
    r"(?i)\b("
    r"pull\s+up|"
    r"bring\s+up|"
    r"open\s+up|"
    r"take\s+me\s+to|"
    r"navigate\s+to|"
    r"open\s+(?:in\s+)?(?:the\s+|your\s+|my\s+)?browser|"
    r"open\s+.{0,48}\s+in\s+(?:your|the|my)\s+browser|"
    r"in\s+your\s+browser|"
    r"your\s+browser|"
    r"control\s+(?:your|the)\s+browser|"
    r"drive\s+(?:your|the)\s+browser|"
    r"open\s*x\.?\s*com|"
    r"openx\.com|"
    r"open\s+(?:https?://\S+|(?:[a-z0-9\-]+\.)+(?:com|org|net|io|dev|app|co)\b)|"
    r"open\s+(?:youtube|gmail|github|google|reddit|twitter|x\.com)|"
    r"re-?open\s+(?:https?://\S+|(?:[a-z0-9\-]+\.)+(?:com|org|net|io|dev|app|co)\b|x\.com)|"
    r"go\s+to\s+(?:https?://\S+|youtube|gmail|github|x\.com|(?:[a-z0-9\-]+\.)+(?:com|org|net|io|dev|app|co)\b)|"
    r"(?:in|with|using)\s+(?:chrome|edge|firefox)|"
    r"firefox\s+private|"
    r"private\s+browsing"
    r")\b"
)

# Work after the tab loads, not just "go to x.com / login if needed".
_OPEN_ASK_MORE_WORK = re.compile(
    r"(?i)\b("
    r"add\s+\S.+\s+to\s+(?:(?:the|my)\s+)?(?:cart|bag)|"
    r"and\s+(?:then\s+)?(?:do\s+(?:a|an|us|the)\s+)?"
    r"(?:add|search|click|buy|play|find|type|fill|select|pick|scroll|"
    r"download|upload|hover|book|order)|"
    r"then\s+(?:add|search|click|buy|play|find|type|fill|select|pick|"
    r"scroll|download|upload|hover|book|order)|"
    r"do\s+(?:a|an|us|the)\s+search"
    r")\b"
)

# The ask goes on past the tab loading: it wants something read off the page, a
# picture of it, or a file made from it. "open example.com and tell me the
# heading" is not finished by "The page is open." The older patterns above only
# knew "read this page"; this is the wording that actually shows up after "and".
_OPEN_ASK_WANTS_PAGE = re.compile(
    r"(?i)\b("
    r"tell\s+me|show\s+me|let\s+me\s+know|"
    r"what(?:'s|\s+is|\s+does|\s+do)\b|"
    r"heading|headline|title|summari[sz]e|summary|describe|"
    r"screen\s*shot|screenshot|"
    r"read\s+(?:it|the|that)|"
    r"extract|copy\s+(?:the|its)|"
    r"(?:save|write|put|store)\s+(?:it|that|its|the)\b|"
    r"(?:text|markdown|pdf)\s+document|"
    r"then\s+(?:call|use|run|read|save|write|take|describe|summari[sz]e)"
    r")"
)

# Screenshot the open page then describe via vision (two tools).
# Their monitors / a book on a display are desktop_look, not this.
_BROWSER_SCREENSHOT = re.compile(
    r"(?i)\b("
    r"(?:take\s+a\s+|capture\s+(?:a\s+)?)?screenshot\s+(?:of\s+)?"
    r"(?:this\s+)?(?:page|tab|site|browser)\b|"
    r"screenshot\s+(?:and\s+)?describe\s+(?:this\s+)?(?:page|tab|site)"
    r")"
)

# Look at a monitor or a window on the desk, not her Chrome, not the webcam.
_DESK_SIDE = r"(?:left|right|other|second|2nd|vertical|top|bottom|upper|lower)"
_DESK_ORD = (
    r"(?:\d+(?:st|nd|rd|th)|first|second|third|fourth|fifth|"
    r"sixth|seventh|eighth|ninth|tenth)"
)
_DESK_LOOK = re.compile(
    r"(?i)\b("
    r"look\s+at\s+(?:(?:the|my|this|that)\s+)?"
    rf"(?:{_DESK_SIDE}\s+)?"
    r"(?:screen|monitor|display|desk)\b|"
    r"(?:on|at)\s+(?:my|the|this|that)\s+"
    rf"(?:{_DESK_SIDE}\s+)?"
    r"(?:screen|monitor|display)\b|"
    r"what(?:'s|\s+is)\s+on\s+(?:my|the)\s+"
    rf"(?:{_DESK_SIDE}\s+)?"
    r"(?:screen|monitor|display)\b|"
    r"describe\s+(?:what(?:'s|\s+is)\s+on\s+)?(?:the|my|this)\s+screen\b|"
    r"what(?:'s|\s+is)\s+on\s+(?:the|my)\s+screen\b|"
    r"do\s+you\s+see\s+(?:the\s+)?"
    rf"(?:{_DESK_ORD}\s+paragraph|paragraph\s+\d+|"
    r"problem|question\s+[\d.]+)|"
    r"(?:can\s+you\s+)?(?:see|read|explain)\s+(?:the\s+)?"
    rf"(?:{_DESK_ORD}\s+paragraph|problem\s+[\d.]+)|"
    r"what(?:'s|\s+is)\s+(?:the|that)\s+"
    rf"{_DESK_ORD}\s+paragraph\b|"
    r"look\s+at\s+(?:this|that|the|my)\s+"
    r"(?:book|textbook|pdf|homework|problem|worksheet)\b|"
    r"(?:see|read)\s+(?:this|that|the)\s+"
    r"(?:book|textbook|pdf|homework|problem)\b|"
    r"on\s+(?:the|my)\s+(?:other\s+)?monitor\b|"
    r"(?:take\s+(?:a\s+)?|capture\s+(?:a\s+)?)?screenshot(?:\s+of)?\s+"
    r"(?:(?:the|my|this|that)\s+)?"
    rf"(?:{_DESK_SIDE}|primary|main)\s+"
    r"(?:screen|monitor|display)\b|"
    r"(?:take\s+(?:a\s+)?|capture\s+(?:a\s+)?)?screenshot(?:\s+of)?\s+"
    r"(?:(?:the|my|this|that)\s+)?"
    r"(?:screen|monitor|display)\b"
    r")"
)

# After a desk look: "now the third paragraph" / "and problem 2.23".
_DESK_LOOK_FOLLOWUP = re.compile(
    r"(?i)\b("
    r"(?:now|and|also)\s+(?:the\s+)?"
    rf"(?:{_DESK_ORD}\s+paragraph|paragraph\s+\d+|problem\s+[\d.]+)\b|"
    r"solve\s+problem\s+[\d.]+\b|"
    r"explain\s+(?:that|the|this)\s+paragraph\b|"
    r"(?:can\s+you\s+)?explain\s+that\b|"
    r"how\s+do\s+i\s+solve\s+this\b|"
    r"what\s+about\s+that\b"
    r")"
)

# Invented 7B actions that must become snapshot (then click Sign in by ref).
_INVENTED_SIGNIN_ACTIONS = frozenset(
    {
        "goto_sign_in",
        "go_to_sign_in",
        "goto_signin",
        "sign_in",
        "signin",
        "log_in",
        "login",
        "goto_login",
        "goto_log_in",
        "click_sign_in",
        "click_signin",
        "navigate_sign_in",
    }
)
_BROWSER_REAL_ACTIONS = frozenset(
    {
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
    }
)

_URL_TOKEN = re.compile(
    r"(?i)\b("
    r"(?:https?://|www\.)\S+|"
    r"(?:[a-z0-9\-]+\.)+(?:com|org|net|io|dev|app|co)\b|"
    r"(?:[a-z0-9\-]+)\s+dot\s+(?:com|org|net|io|dev|app|co)\b|"
    r"x\.com"
    r")\b"
)

_BROWSER_ALIASES = (
    ("youtube", "https://www.youtube.com"),
    ("gmail", "https://mail.google.com"),
    ("github", "https://github.com"),
    ("reddit", "https://www.reddit.com"),
    ("twitter", "https://x.com"),
    ("x.com", "https://x.com"),
)


def looks_like_browser_click_signin(text: str) -> bool:
    """True for 'go to sign in' / 'click Sign in', not 'how do I sign in'."""
    raw = text or ""
    if HOWTO_SIGNIN.search(raw):
        return False
    return bool(BROWSER_CLICK_SIGNIN.search(raw) or BARE_SIGNIN.match(raw))


def looks_like_browser_open_ask(text: str) -> bool:
    """True when opening the site (or handing over on login) finishes the ask.

    Cart / search / play-first / maps / reserve / read still need more
    clicks after the tab loads.
    """
    raw = text or ""
    if not raw.strip():
        return False
    if (
        BROWSER_CART.search(raw)
        or BROWSER_SEARCH.search(raw)
        or BROWSER_FIRST.search(raw)
        or BROWSER_MAPS.search(raw)
        or BROWSER_RESERVE.search(raw)
        or BROWSER_READ.search(raw)
        or _BROWSER_SCREENSHOT.search(raw)
        or _OPEN_ASK_MORE_WORK.search(raw)
        or _OPEN_ASK_WANTS_PAGE.search(raw)
    ):
        return False
    return user_asked_for_browser(raw) or looks_like_browser_or_url(raw)


_DESKTOP_APPS = (
    r"notepad|wordpad|calculator|calc|explorer|file\s+explorer|paint|mspaint|"
    r"snipping\s+tool|spotify|discord|steam|vs\s*code|vscode|"
    r"visual\s+studio\s+code|word|excel|powerpoint|onenote|outlook|"
    r"acrobat|kindle|obs|vlc|blender|cursor|terminal|slack|teams|zoom|"
    r"notion|figma|photoshop|gimp|audacity|davinci|premiere|ableton|"
    r"fl\s+studio|whatsapp|telegram|clock|photos"
)
_WINDOW_MANAGED_BROWSERS = r"chrome|edge|firefox"
_DESKTOP = re.compile(
    r"(?i)\b("
    r"(?:open|launch|start|switch\s+to|focus|bring\s+up|maximize|minimize|"
    r"snap(?:\s+left|\s+right)?)\s+"
    r"(?:(?:the|my|our)\s+)?(?:" + _DESKTOP_APPS + r")\b|"
    r"(?:switch\s+to|focus|bring\s+up|maximize|minimize|"
    r"snap(?:\s+left|\s+right)?)\s+"
    r"(?:(?:the|my|our)\s+)?(?:" + _WINDOW_MANAGED_BROWSERS + r")\b|"
    r"(?:type|write|paste)\s+.{0,64}\s+(?:in|into)\s+(?:(?:the|my)\s+)?"
    r"(?:" + _DESKTOP_APPS + r"|(?:active|focused|current|open)\s+window)\b|"
    r"open\s+(?:" + _DESKTOP_APPS + r")\s+and\s+(?:write|type|click)|"
    r"(?:click|double[- ]click|right[- ]click|press)\s+.{0,48}\s+in\s+"
    r"(?:(?:the|my)\s+)?(?:" + _DESKTOP_APPS + r"|(?:active|focused|current|open)\s+window)\b|"
    r"in\s+(?:(?:the|my)\s+)?(?:active|focused|current)\s+window\b|"
    r"press\s+(?:ctrl|alt|win)\s*[+-]\s*[a-z0-9]+\b|"
    r"(?:maximize|minimize|snap\s+(?:left|right))\s+(?:the\s+|this\s+|my\s+)?window\b|"
    r"(?:pause|resume|play|skip|next|previous)\s+(?:the\s+|my\s+)?(?:music|song|track|audio|media)\b|"
    r"(?:turn\s+(?:up|down)|raise|lower)\s+(?:the\s+)?volume\b|"
    r"(?:un)?mute\s+(?:the\s+)?(?:volume|sound|audio|pc|computer)\b|"
    r"on\s+(?:my|the)\s+(?:computer|desktop|pc)\b|"
    r"use\s+(?:my|the)\s+(?:computer|desktop)\b"
    r")"
)
_OPEN_GENERIC_APP = re.compile(
    r"(?i)^\s*(?:please\s+)?(?:open|launch|start)\s+(?:up\s+)?"
    r"(?P<app>[A-Za-z0-9][A-Za-z0-9 .+-]{0,36}?)\s*[.!?]?\s*$"
)
_NON_DESKTOP_OPEN_TARGETS = frozenset(
    {
        "youtube",
        "gmail",
        "github",
        "reddit",
        "twitter",
        "x",
        "google",
        "calendar",
        "maps",
        "chrome",
        "edge",
        "firefox",
        "history",
        "thinking",
        "days",
        "camera",
        "notify",
        "contacts",
        "chat",
        "reality",
        "solar",
        "earth",
        "settings",
        "inbox",
        "notes",
        "tasks",
        "goals",
        "workspace",
        "files",
        "memory",
    }
)
_FILE_EXT_RE = re.compile(r"(?i)\.(?:py|txt|md|pdf|xlsx|csv|json|yaml|yml|docx|png|jpg)$")


def looks_like_desktop_ask(text: str) -> bool:
    """True for 'open notepad' / 'use the computer' / installed app, not a pure browser URL."""
    raw = text or ""
    if first_unnegated(_DESKTOP, raw):
        has_named_app = bool(
            re.search(rf"(?i)\b(?:{_DESKTOP_APPS}|{_WINDOW_MANAGED_BROWSERS})\b", raw)
        )
        if not has_named_app:
            if re.search(r"(?i)\bin\s+(?:your|the|my)\s+browser\b", raw):
                return False
            if _URL_TOKEN.search(raw):
                return False
        return True
    m = _OPEN_GENERIC_APP.match(raw)
    if not m:
        return False
    candidate = " ".join((m.group("app") or "").split())
    low = candidate.lower()
    if (
        not candidate
        or len(candidate.split()) > 3
        or low in _NON_DESKTOP_OPEN_TARGETS
        or _URL_TOKEN.search(candidate)
        or _FILE_EXT_RE.search(candidate)
    ):
        return False
    from arelis.desktop.apps import is_known_installed_app

    return is_known_installed_app(candidate)


def _prior_desk_look(history: list[Any] | None) -> bool:
    """True when a recent user turn already named a desk look."""
    for item in reversed(history or []):
        if hasattr(item, "role"):
            role = str(getattr(item, "role", "") or "")
            content = str(getattr(item, "content", "") or "")
        elif isinstance(item, dict):
            role = str(item.get("role") or "")
            content = str(item.get("content") or "")
        else:
            continue
        if role != "user":
            continue
        if first_unnegated(_DESK_LOOK, content):
            return True
    return False


def declined_desk_look(text: str) -> bool:
    """A desk phrase that was only ever declined ("don't look at my screen")."""
    raw = text or ""
    return bool(_DESK_LOOK.search(raw)) and not first_unnegated(_DESK_LOOK, raw)


def looks_like_desktop_look(
    text: str, history: list[Any] | None = None
) -> bool:
    """True for 'look at my right monitor' / 'do you see problem 2.22'."""
    raw = text or ""
    matched = bool(first_unnegated(_DESK_LOOK, raw))
    if not matched and history and first_unnegated(_DESK_LOOK_FOLLOWUP, raw):
        matched = _prior_desk_look(history)
    if not matched:
        return False
    # A camera noun is a camera look, "desk camera", "problem on the webcam".
    # "look at this book" has no camera word and stays the desk.
    if re.search(r"(?i)\b(?:cameras?|webcams?|cams?)\b", raw):
        return False
    from arelis.core.image_refs import mentions_camera_look

    desk_named = bool(
        re.search(
            r"(?i)\b("
            r"monitor|screen|display|desk|"
            r"book|textbook|pdf|homework|worksheet|"
            r"paragraph|problem\s+[\d.]+"
            r")\b",
            raw,
        )
    )
    if mentions_camera_look(raw) and not desk_named:
        return False
    if re.search(r"(?i)\bin\s+(?:your|the|my)\s+browser\b", raw):
        return False
    if re.search(r"(?i)\b(?:this|the|that)\s+(?:page|tab|site)\b", raw):
        return False
    return True


def user_asked_for_desktop(
    text: str, history: list[Any] | None = None
) -> bool:
    return looks_like_desktop_ask(text) or looks_like_desktop_look(
        text, history=history
    )


# A typed absolute path, so "edit that workbook" still counts via DOCUMENT
# and a follow-up like "Now save it" does not.
_NAMED_FILE = re.compile(
    r"(?:"
    r"[A-Za-z]:[\\/][^\s\"'<>|]+"
    r"|\\\\[^\s\"'<>|]+"
    r"|/(?:Users|home|tmp|var|etc|opt|mnt|media)[^\s\"'<>|]*"
    r")"
)


def _message_role_and_text(item: Any) -> tuple[str, str] | None:
    if hasattr(item, "role"):
        role = str(getattr(item, "role", "") or "")
        content = str(getattr(item, "content", "") or "")
        name = str(getattr(item, "name", "") or "")
    elif isinstance(item, dict):
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")
        name = str(item.get("name") or "")
    else:
        return None
    if role == "tool" and name:
        return role, name
    return role, content


def _is_file_task(text: str, *, require_path: bool = False) -> bool:
    """True for a document/script ask, or a turn that names a file path."""
    raw = text or ""
    named = bool(_NAMED_FILE.search(raw))
    if require_path:
        return named
    if named:
        return True
    from arelis.core.intent_catalog import DOCUMENT, RUN_SCRIPT

    return DOCUMENT.matches(raw) or RUN_SCRIPT.matches(raw)


def _prior_desktop_grant(history: list[Any] | None) -> bool:
    """True when a recent user ask, or a desktop tool turn, already granted drive."""
    users = 0
    for item in reversed(history or []):
        parsed = _message_role_and_text(item)
        if parsed is None:
            continue
        role, content = parsed
        if role == "tool" and content == "desktop":
            return True
        if role != "user":
            continue
        users += 1
        if looks_like_desktop_ask(content) or looks_like_desktop_look(content):
            return True
        if users >= 6:
            break
    return False


def unasked_desktop_block(
    text: str,
    history: list[Any] | None = None,
    *,
    drive_live: bool = False,
) -> str | None:
    """Refuse desktop only on a file task that is not a Windows drive."""
    if user_asked_for_desktop(text, history=history):
        return None
    if drive_live or _prior_desktop_grant(history):
        return None
    if not _is_file_task(text):
        return None
    return (
        "The user did not ask to drive the Windows session or look at a "
        "monitor. To edit a workbook, call document format=xlsx with "
        "from_path; it writes a copy. To change a file they named, use "
        "workspace or run_script. Do not call desktop."
    )


def unasked_notes_write_block(text: str, args: dict[str, Any] | None = None) -> str | None:
    """Refuse notes add only when they asked to change a named file."""
    action = str((args or {}).get("action") or "").strip().lower()
    if action != "add":
        return None
    from arelis.core.intent_catalog import NOTES

    if NOTES.matches(text or ""):
        return None
    if not _is_file_task(text, require_path=True):
        return None
    return (
        "The user did not ask to add a desk note. To change a file they "
        "named, use run_script or workspace. Do not call notes."
    )


def user_asked_for_browser(text: str) -> bool:
    """True when this utterance is already a grant to drive her window.

    Bare URLs in a scrape/summarize ask are not a grant, those still pause
    if she offers the window after a JS shell.
    """
    raw = text or ""
    if looks_like_browser_click_signin(raw):
        return True
    return bool(
        first_unnegated(_BROWSER, raw)
        or BROWSER_SEARCH.search(raw)
        or BROWSER_MAPS.search(raw)
        or BROWSER_CART.search(raw)
        or BROWSER_FIRST.search(raw)
        or _BROWSER_SCREENSHOT.search(raw)
        or BROWSER_READ.search(raw)
    )


_SNAP_EL = re.compile(r"^\[(?P<ref>e\d+)\]\s+(?P<rest>.+)$", re.I | re.M)
_SIGNIN_EXACT = re.compile(r"(?i)^(?:sign[\s-]?in|log[\s-]?in|login)$")
_SIGNIN_LOOSE = re.compile(r"(?i)\b(?:sign[\s-]?in|log[\s-]?in|login)\b")


def signin_ref_from_snapshot(output: str) -> str | None:
    """First snapshot ref whose label is Sign in / Log in, not the sidebar pitch."""
    exact: list[str] = []
    loose: list[str] = []
    for match in _SNAP_EL.finditer(output or ""):
        ref = match.group("ref")
        rest = match.group("rest") or ""
        quoted = re.findall(r"['\"]([^'\"]+)['\"]", rest)
        label = " ".join((quoted[0] if quoted else rest).split())
        if _SIGNIN_EXACT.match(label):
            exact.append(ref)
        elif _SIGNIN_LOOSE.search(label) and len(label) < 24:
            loose.append(ref)
    if exact:
        return exact[0]
    if loose:
        return loose[0]
    return None


def draft_signin_click_args(snapshot: str) -> dict[str, str] | None:
    """click(ref=…) for Sign in after a snapshot, or None if none found."""
    ref = signin_ref_from_snapshot(snapshot)
    if not ref:
        return None
    return {"action": "click", "ref": ref}


def login_check_hop_args(snapshot: str, landed_url: str = "") -> dict[str, str]:
    """One click or /login navigate to put them on the sign-in form."""
    click = draft_signin_click_args(snapshot)
    if click:
        return click
    from arelis.browser.walls import site_login_url

    target = site_login_url(landed_url)
    if target:
        return {"action": "navigate", "url": target}
    return {"action": "click", "text": "Sign in"}


def rewrite_browser_action(action: str) -> str | None:
    """Map invented actions (goto_sign_in, sign_in, goto_*) to snapshot."""
    raw = str(action or "").strip().lower().replace("-", "_")
    if not raw or raw in _BROWSER_REAL_ACTIONS:
        return None
    if raw in _INVENTED_SIGNIN_ACTIONS or raw.startswith("goto_"):
        return "snapshot"
    return None


_DESK_TARGET = re.compile(
    rf"(?i)\b({_DESK_SIDE}|primary|main)\b"
)
_DESK_INDEX = re.compile(r"(?i)\b(?:monitor|display|screen)\s*([1-9])\b")


def draft_desktop_screenshot_args(text: str) -> dict[str, str]:
    """Monitor/window target when they asked to see the desk."""
    raw = text or ""
    indexed = _DESK_INDEX.search(raw)
    if indexed:
        return {"action": "screenshot", "target": indexed.group(1)}
    hit = _DESK_TARGET.search(raw)
    if hit:
        which = hit.group(1).lower()
        if which in {"main", "primary"}:
            which = "primary"
        elif which in {"2nd", "second"}:
            which = "second"
        return {"action": "screenshot", "target": which}
    return {"action": "screenshot", "target": "primary"}


def rewrite_desktop_calls(
    calls: list[tuple[str, dict[str, Any]]],
    *,
    text: str = "",
) -> list[tuple[str, dict[str, Any]]]:
    """A monitor look is screenshot, not UI-Automation snapshot."""
    if not looks_like_desktop_look(text):
        return calls
    drafted = draft_desktop_screenshot_args(text)
    out: list[tuple[str, dict[str, Any]]] = []
    for name, args in calls:
        if name != "desktop":
            out.append((name, args))
            continue
        action = str((args or {}).get("action") or "").strip().lower()
        if action not in {"snapshot", "read"}:
            out.append((name, args))
            continue
        merged = dict(args or {})
        merged["action"] = "screenshot"
        if not str(merged.get("target") or "").strip():
            merged["target"] = drafted["target"]
        out.append(("desktop", merged))
    return out


def draft_browser_args(text: str) -> dict[str, str]:
    """Open/read args when the 7B never called browser."""
    raw = text or ""
    if looks_like_browser_click_signin(raw):
        return {"action": "click", "text": "Sign in"}
    if BROWSER_FIRST.search(raw) and not BROWSER_SEARCH.search(raw):
        from arelis.browser.snapshot import parse_ordinal

        hit = BROWSER_FIRST.search(raw)
        nth = 1
        if hit is not None:
            piece = (hit.group("n") or hit.group("n2") or "first").strip()
            nth = parse_ordinal(piece) or 1
        return {"action": "click", "nth": str(nth)}
    if _BROWSER_SCREENSHOT.search(raw):
        return {"action": "screenshot"}
    if BROWSER_RESERVE.search(raw):
        return {"action": "reserve"}
    if BROWSER_MAPS.search(raw):
        return {"action": "maps"}
    if BROWSER_READ.search(raw):
        return {"action": "read"}
    if BROWSER_SEARCH.search(raw) and not re.search(
        r"(?i)\bsearch\s+the\s+web\b", raw
    ):
        query = raw
        q_m = re.search(
            r"(?i)\bsearch\s+(?:on\s+(?:youtube|google|amazon)\s+)?(?:for\s+)?(.+)$",
            raw,
        )
        if q_m:
            query = (q_m.group(1) or "").strip().rstrip(".!?")
        query = re.sub(
            r"(?i)\s+(?:and\s+)?(?:then\s+)?tell\s+me\s+(?:the\s+)?"
            r"(?:top\s+)?(?:\d+|two|three|four|five|ten)\s+results?\s*$",
            "",
            query,
        )
        query = re.sub(
            r"(?i)\s+in\s+(?:your|the|my)\s+browser\s*$",
            "",
            query,
        )
        query = query.strip().rstrip(".!?")
        site = "youtube" if re.search(
            r"(?i)youtube|you[\s-]*tube|\bvideos?\b|\bplaylist\b", raw
        ) else "google"
        return {"action": "search", "query": query[:200], "site": site}
    match = _URL_TOKEN.search(raw)
    url = (match.group(1) if match else "").rstrip(".,)!?")
    if not url:
        lowered = raw.lower()
        for alias, href in _BROWSER_ALIASES:
            if alias in lowered:
                url = href
                break
    if url and " dot " in url.lower():
        from arelis.browser.aliases import resolve_target

        resolved, err = resolve_target(url)
        if resolved and not err:
            url = resolved
    if url:
        return {"action": "open", "url": url}
    return {"action": "read"}
