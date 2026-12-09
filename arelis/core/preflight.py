"""Deterministic intent hints, close the knowing-doing gap for clear cases.

Does **not** call tools or bypass confirm. It only injects a short system nudge
when the user's text already names who/what clearly enough that a 7B still
sometimes chats instead of calling the tool (session evidence + research on
small-model tool mismatch).
"""

from __future__ import annotations

import re
from typing import Any

from arelis.attachments import (
    attachment_kinds_from_turn,
    continue_prior_attachment_ask,
    is_short_affirmation,
    route_tool,
    split_attachments_turn,
    wants_image_edit,
    wants_image_text,
)
from arelis.core.agenda_complete import (
    agenda_preflight_nudge,
    agenda_read_action,
    complete_agenda_draft,
    looks_like_calendar_close,
    looks_like_calendar_create,
    looks_like_calendar_delete,
    looks_like_calendar_open,
    looks_like_calendar_read,
)
from arelis.core.email_complete import (
    complete_email_draft,
    email_preflight_nudge,
    looks_like_mailbox_mutate,
    looks_like_schedule_manage,
    looks_like_scheduled_send,
)
from arelis.core.image_refs import (
    CAMERA_FRESH_S,
    latest_camera_image_file,
    latest_generated_image_path,
)
from arelis.core.intent_catalog import (
    AUTO_HINTS,
    BARE_SIGNIN,
    BROWSER_CART,
    BROWSER_CLICK_SIGNIN,
    BROWSER_FIRST,
    BROWSER_MAPS,
    BROWSER_MAPS_SEND,
    BROWSER_READ,
    BROWSER_RESERVE,
    BROWSER_SEARCH,
    DOC_ASK,
    GOALS,
    HOWTO_SIGNIN,
    INBOX,
    IntentHint,
    corrects_a_path,
    first_unnegated,
    inspect_preflight_nudge,
    mentions_tabular_data,
)
from arelis.core.look import classify_look, look_preflight_nudge
from arelis.core.sms_complete import (
    complete_sms_draft,
    looks_like_browser_or_url,
    looks_like_closing_chitchat,
    looks_like_contacts_followup,
    looks_like_contacts_utterance,
    looks_like_image_gen,
    looks_like_stale_sms_skip,
    looks_like_workspace_write,
    sms_preflight_nudge,
)
from arelis.core.tile_complete import match_tile_intent

__all__ = [
    "IntentHint",
    "declined_desk_look",
    "detect_intents",
    "draft_browser_args",
    "draft_desktop_screenshot_args",
    "draft_signin_click_args",
    "login_check_hop_args",
    "looks_like_browser_click_signin",
    "looks_like_browser_open_ask",
    "looks_like_desktop_look",
    "preflight_system_message",
    "rewrite_browser_action",
    "rewrite_desktop_calls",
    "signin_ref_from_snapshot",
    "unasked_desktop_block",
    "unasked_notes_write_block",
    "user_asked_for_browser",
    "user_asked_for_desktop",
]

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

_EMAIL_SEND_VERB = re.compile(
    r"(?i)^\s*(?:e-?mail|send\s+(?:an?\s+)?(?:e-?mail|mail)|"
    r"compose\s+(?:an?\s+)?(?:e-?mail|mail)|"
    r"send\s+(?:the\s+)?(?:e-?mail|mail|it))\b"
)

_GRAPH_ASK = re.compile(
    r"(?i)\b(?:show|make|draw|plot)\s+(?:me\s+)?(?:a\s+)?(?:graph|plot|chart)\b"
)


def _skip_compose_for_other_work(raw: str) -> bool:
    """True when this turn is plot/weather/files/catalog/tasks/math, not mail."""
    from arelis.core.other_work import looks_like_other_work

    return looks_like_other_work(raw) or bool(_GRAPH_ASK.search(raw or ""))

_EXPLICIT_SMS_VERB = re.compile(
    r"(?i)^\s*(?:text|sms|txt|send\s+(?:a\s+)?(?:text|sms|message))\b"
)

# See one local image (VL), not Comfy generate.
# "analyze" is in here because it is the word the user actually says for this, 
# "analyze the picture I sent you", and it used to route nowhere. It is also the
# name of the table tool, so an image ask reached a pandas reader that answers
# "Unsupported file type: .png". The verb only counts next to an image noun, which
# leaves "analyze sales.csv" with the table tool where it belongs.
_VISION = re.compile(
    r"(?i)\b("
    r"(?:what(?:'s|\s+is)\s+in|describe|look\s+at|analys?[ez]e?|analyz)\s+"
    r"(?:(?:this|the|that|your|my)\s+)?"
    r"(?:image|screenshot|screen\s+shot|photo|photograph|diagram|picture|pic)|"
    r"(?:describe|look\s+at)\s+(?:(?:this|the|that)\s+)?"
    r"(?:image|picture|photo|puppy).{0,40}"
    r"(?:you\s+)?(?:just\s+)?(?:generated|made|created|drew|saved)|"
    r"(?:answer|solve|do)\s+(?:the\s+)?(?:question|problem)\s+"
    r"in\s+(?:this|the|that)\s+(?:photo|image|picture|screenshot)|"
    r"(?:question|problem)\s+in\s+(?:this|the|that)\s+"
    r"(?:photo|image|picture|screenshot)|"
    r"outputs[/\\]images[/\\]\S+\.(?:png|jpe?g|webp|gif)"
    r")\b"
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
    r"acrobat|kindle|obs|vlc"
)
_DESKTOP = re.compile(
    r"(?i)\b("
    r"(?:open|launch|start|switch\s+to|focus|bring\s+up|maximize|minimize|"
    r"snap(?:\s+left|\s+right)?)\s+"
    r"(?:(?:the|my|our)\s+)?(?:" + _DESKTOP_APPS + r")\b|"
    r"(?:type|write|paste)\s+.{0,64}\s+(?:in|into)\s+(?:(?:the|my)\s+)?"
    r"(?:" + _DESKTOP_APPS + r"|(?:active|focused|current|open)\s+window)\b|"
    r"open\s+(?:" + _DESKTOP_APPS + r")\s+and\s+(?:write|type|click)|"
    r"(?:click|double[- ]click|right[- ]click|press)\s+.{0,48}\s+in\s+"
    r"(?:(?:the|my)\s+)?(?:" + _DESKTOP_APPS + r"|(?:active|focused|current|open)\s+window)\b|"
    r"in\s+(?:(?:the|my)\s+)?(?:active|focused|current)\s+window\b|"
    r"press\s+(?:ctrl|alt|win)\s*[+-]\s*[a-z0-9]+\b|"
    r"(?:maximize|minimize|snap\s+(?:left|right))\s+(?:the\s+|this\s+|my\s+)?window\b|"
    r"on\s+(?:my|the)\s+(?:computer|desktop|pc)\b|"
    r"use\s+(?:my|the)\s+(?:computer|desktop)\b"
    r")"
)


def looks_like_desktop_ask(text: str) -> bool:
    """True for 'open notepad' / 'use the computer', not a pure browser URL."""
    raw = text or ""
    if not first_unnegated(_DESKTOP, raw):
        return False
    has_named_app = bool(
        re.search(rf"(?i)\b(?:{_DESKTOP_APPS})\b", raw)
    )
    if not has_named_app:
        if re.search(r"(?i)\bin\s+(?:your|the|my)\s+browser\b", raw):
            return False
        if _URL_TOKEN.search(raw):
            return False
    return True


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


def _turn_ask(raw: str) -> str:
    """User ask with the attachments boilerplate stripped, when present."""
    _block, ask = split_attachments_turn(raw or "")
    return (ask or raw or "").strip() or (raw or "")


_DETECT_CACHE: (
    tuple[str, int, int, tuple[str, ...], bool, tuple[IntentHint, ...]] | None
) = None

_DATA_CELL_NUDGE = (
    "Intent preflight: this question is about a data file. "
    "Call data_cell, not weather, not analyze, not plot, not workspace. "
    'files= the file names. code calls read_table("name.csv") or '
    'read_fits("name.fits"). The argument is name, not path. '
    "read_fits returns header, shape, and columns. "
    'A chart is save_png(fig, "chart.png"). print the answer.'
)


def detect_intents(
    text: str,
    *,
    history: list[Any] | None = None,
    folder_files: set[str] | None = None,
    offer_data_cell: bool | None = None,
) -> list[IntentHint]:
    """Return zero or more high-confidence intent hints for this user turn.

    ``offer_data_cell`` False leaves weather and analyze alone. None follows
    the config flag.
    """
    global _DETECT_CACHE
    from arelis.core.intent_catalog import (
        data_cell_enabled,
        data_file_ask,
        live_workspace_filenames,
    )

    raw = (text or "").strip()
    if not raw:
        return []
    flag_on = data_cell_enabled()
    if offer_data_cell is None:
        offered = flag_on
    else:
        offered = bool(offer_data_cell) and flag_on
    hist = history or []
    names = {
        str(item).lower()
        for item in (folder_files if folder_files is not None else live_workspace_filenames())
        if str(item).strip()
    }
    name_key = tuple(sorted(names))
    cache_key = (
        raw,
        id(hist) if history is not None else 0,
        len(hist),
        name_key,
        offered,
    )
    cached = _DETECT_CACHE
    if (
        cached is not None
        and cached[0] == cache_key[0]
        and cached[1] == cache_key[1]
        and cached[2] == cache_key[2]
        and cached[3] == cache_key[3]
        and cached[4] == cache_key[4]
    ):
        return list(cached[5])
    hints: list[IntentHint] = []

    for item in AUTO_HINTS:
        if item.kind == "weather":
            from arelis.core.intent_catalog import weather_intent_matches

            if weather_intent_matches(raw, data_cell=offered):
                hints.append(item.to_hint())
            continue
        if item.kind == "recall":
            from arelis.core.intent_catalog import looks_like_recall_utterance

            if looks_like_recall_utterance(raw):
                hints.append(item.to_hint())
            continue
        if item.matches(raw):
            hints.append(item.to_hint())
    if any(h.kind == "research" for h in hints):
        hints = [h for h in hints if h.kind != "weather"]

    # Catalog owns the matcher and the nudge template. Stamp the mapped path.
    if any(h.kind == "inspect" for h in hints):
        named = inspect_preflight_nudge(raw)
        hints = [
            IntentHint(
                kind="inspect",
                expected_tools=("workspace",),
                nudge=named,
            )
            if h.kind == "inspect"
            else h
            for h in hints
            if h.kind != "research"
        ]

    if mentions_tabular_data(raw):
        from arelis.core.email_complete import looks_like_compose_email

        if not looks_like_compose_email(raw) and not corrects_a_path(raw):
            from arelis.core.document_refs import latest_document_path, resolve_drop_file

            table_path = latest_document_path(history) or resolve_drop_file(
                raw,
                suffixes={".csv", ".tsv", ".tab", ".xlsx", ".xls", ".json"},
            )
            path_bit = f" Use path={table_path}." if table_path else ""
            hints.append(
                IntentHint(
                    kind="analyze",
                    expected_tools=("analyze",),
                    nudge=(
                        "Intent preflight: this message refers to a local table "
                        "(csv/xlsx/tsv or a path-like file). Call the analyze tool "
                        "with the path (action=summary unless they asked for head "
                        "or describe)."
                        f"{path_bit} The shared drop tray is outputs/documents/. "
                        "Do not invent row counts or column stats, "
                        "and do not ask permission in chat."
                    ),
                )
            )

    # Only the narrow ask pattern forces doc_extract. The DOCS spec also matches a
    # bare mention of "pdf", which turns up in "email me the pdf" and "save it as
    # a pdf", neither is a request to read one, so that half stays a hint to the
    # subset rather than an expected call.
    if DOC_ASK.search(raw):
        hints.append(
            IntentHint(
                kind="docs",
                expected_tools=("doc_extract",),
                # The closing clause is not boilerplate. Written without it, this
                # nudge routed correctly and the 7B still answered in prose three
                # times out of three, it hedged about needing access instead of
                # calling. Every sibling nudge in this file ends the same way.
                nudge=(
                    "Intent preflight: this message asks about the contents of a "
                    "document. Call doc_extract now with the path. Do not call "
                    "analyze, that reads spreadsheets only, and do not quote the "
                    "document before the tool returns. Prefer the newest PDF in "
                    "outputs/documents/ that you wrote this session, not an older "
                    "file from another chat. Allow still applies, do "
                    "not ask permission in chat."
                ),
            )
        )

    if looks_like_desktop_look(raw, history=history):
        from arelis.desktop.observe import look_needles

        needles = look_needles(raw)
        find_bit = f" find={needles[0]}." if needles else ""
        hints.append(
            IntentHint(
                kind="desktop_look",
                expected_tools=("desktop",),
                nudge=(
                    "Intent preflight: they want you to see something on a "
                    "monitor or window on this PC, a book, a problem, a "
                    "paragraph, not the webcam and not her Chrome. Call "
                    "desktop(action=screenshot, target=1|left|the window "
                    f"title).{find_bit} That grab already reads the text. "
                    "Answer from it. Call vision only for a diagram. Do not "
                    "invent the page. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif _BROWSER_SCREENSHOT.search(raw):
        hints.append(
            IntentHint(
                kind="browser_vision",
                expected_tools=("browser", "vision"),
                nudge=(
                    "Intent preflight: this message asks to see what is on the "
                    "open browser page. Call browser(action=screenshot) first, "
                    "then vision with the Saved path from that result. Do not "
                    "invent pixel contents. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif BROWSER_MAPS.search(raw):
        send = bool(BROWSER_MAPS_SEND.search(raw))
        hints.append(
            IntentHint(
                kind="browser_maps",
                expected_tools=("browser", "send_sms") if send else ("browser",),
                nudge=(
                    "Intent preflight: this message asks for directions. Call "
                    "browser(action=maps, destination=the place). That opens "
                    "Google Maps in her window and returns a phone link. "
                    + (
                        "They asked to text it, then send_sms to me/myself "
                        "with that phone link. "
                        if send
                        else "Only call send_sms if they asked to text the link. "
                    )
                    + "Do not scrape. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif BROWSER_RESERVE.search(raw):
        hints.append(
            IntentHint(
                kind="browser_reserve",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to book a table. Call "
                    "browser(action=reserve, place=the restaurant, date=YYYY-MM-DD, "
                    "time=7pm, party=2, site=opentable). That opens the search "
                    "with party/date/time in the URL. Do not scrape. Type remaining "
                    "non-secret fields after they pick a time. Never click Book / "
                    "Reserve / Confirm, that is their turn. Allow still applies, "
                    "do not ask permission in chat."
                ),
            )
        )
    elif BROWSER_SEARCH.search(raw) and not re.search(
        r"(?i)\bsearch\s+the\s+web\b", raw
    ):
        hints.append(
            IntentHint(
                kind="browser_search",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to search in her "
                    "browser. Call browser(action=search, query=…, site="
                    "youtube|google|amazon). That opens results in her window. "
                    "Do not scrape or web_search instead. Then click(nth=1) "
                    "if they asked to play/open the first result, or click "
                    "by text. Allow still applies, do not ask permission "
                    "in chat."
                ),
            )
        )
    elif BROWSER_CART.search(raw):
        hints.append(
            IntentHint(
                kind="browser_cart",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to add something to "
                    "a cart. Call browser(action=click, text='Add to cart'). "
                    "Do not click Checkout / Pay / Buy now, that is their "
                    "turn. Allow still applies, do not ask permission in chat."
                ),
            )
        )
    elif looks_like_browser_click_signin(raw):
        hints.append(
            IntentHint(
                kind="browser_click",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to open Sign in on "
                    "the tab she is already on. Call "
                    "browser(action=click, text='Sign in'), or snapshot then "
                    "click the header Sign in by ref, not the sidebar pitch. "
                    "Do not stop after snapshot to list refs. There is no "
                    "goto_sign_in or sign_in action, do not invent a URL or a "
                    "receipt. If they give a username or email, type it into a "
                    "non-secret field after snapshot. "
                    "Never type a password or OTP, that is their turn. Allow "
                    "still applies, do not ask permission in chat."
                ),
            )
        )
    elif BROWSER_FIRST.search(raw):
        from arelis.browser.snapshot import parse_ordinal

        hit = BROWSER_FIRST.search(raw)
        nth = 1
        if hit is not None:
            piece = (hit.group("n") or hit.group("n2") or "first").strip()
            nth = parse_ordinal(piece) or 1
        hints.append(
            IntentHint(
                kind="browser_click",
                expected_tools=("browser",),
                nudge=(
                    f"Intent preflight: they want result #{nth} on this tab. "
                    f"Call browser(action=click, nth={nth}). Do not invent a URL. "
                    "Allow still applies, do not ask permission in chat."
                ),
            )
        )
    elif BROWSER_READ.search(raw):
        hints.append(
            IntentHint(
                kind="browser_read",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks what is on the open "
                    "tab. Call browser(action=read) for compact text of that "
                    "page as it is now. Answer from that text, describe the "
                    "tab (title, Sign in, ads, sidebar); do not recap a previous "
                    "search list unless the read still shows those titles. Do "
                    "not scrape or web_fetch instead. Use screenshot + vision "
                    "only if they asked to see pixels. Allow still applies, "
                    "do not ask permission in chat."
                ),
            )
        )
    elif looks_like_desktop_ask(raw):
        also_browser = bool(first_unnegated(_BROWSER, raw)) and not looks_like_calendar_open(raw)
        hints.append(
            IntentHint(
                kind="desktop",
                expected_tools=("browser", "desktop") if also_browser else ("desktop",),
                nudge=(
                    "Intent preflight: this message asks to use an app on "
                    "the Windows session. Call desktop(action=open, "
                    "target=notepad), or the app they named, then type / "
                    "click / press. "
                    + (
                        "They also asked for the browser; use browser for the web "
                        "step and desktop for the native app. "
                        if also_browser
                        else "Do not call browser for a native app. "
                    )
                    + "Do not call run_script or a shell. Never start cmd or "
                    "PowerShell. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif first_unnegated(_BROWSER, raw) and not looks_like_calendar_open(raw):
        hints.append(
            IntentHint(
                kind="browser",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to open a site in "
                    "Arelis' Chrome. Call browser(action=open, url or "
                    "alias like youtube), that opens the URL in her window. "
                    "Use browser=firefox and private=true only if they "
                    "asked for Firefox private; otherwise leave browser=default. "
                    "Do not scrape instead of opening. Do not call relaunch "
                    "unless they need click/screenshot control. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )

    cam = latest_camera_image_file(max_age_s=CAMERA_FRESH_S)
    look = classify_look(raw, fresh_path=cam, history=history)
    if look:
        if look.path or cam:
            expected = (
                ("ocr", "vision")
                if look.act in {"read", "translate"}
                else ("vision",)
            )
        else:
            expected = (
                ("camera", "ocr", "vision")
                if look.act in {"read", "translate"}
                else ("camera", "vision")
            )
        hints.append(
            IntentHint(
                kind="vision",
                expected_tools=expected,
                nudge=look_preflight_nudge(look),
            )
        )
    elif _VISION.search(raw) and not _BROWSER_SCREENSHOT.search(raw):
        last_path = latest_generated_image_path(history)
        path_hint = (
            f" Use path={last_path}."
            if last_path
            else " Use the path from the prior image tool result or outputs/images/."
        )
        hints.append(
            IntentHint(
                kind="vision",
                expected_tools=("vision",),
                nudge=(
                    "Intent preflight: this message asks what is in a local "
                    "image/screenshot/diagram. Call vision with the path (and "
                    "optional question). Do not invent pixel contents."
                    f"{path_hint} Use image only to generate via ComfyUI. "
                    "Allow still applies, do not ask permission in chat."
                ),
            )
        )

    ask_text = _turn_ask(raw)
    image_attached = "image" in attachment_kinds_from_turn(raw)
    image_route = route_tool("image", ask_text) if image_attached else ""
    if image_attached and image_route == "vision" and not any(
        h.kind == "vision" for h in hints
    ):
        hints.append(
            IntentHint(
                kind="vision",
                expected_tools=("vision",),
                nudge=(
                    "Intent preflight: an image is attached and they asked "
                    "what is in it. Call vision with the staged path. Do not "
                    "send_sms. Do not invent pixel contents. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )

    if (
        wants_image_edit(ask_text)
        or image_route == "image_edit"
    ) and not wants_image_text(ask_text):
        hints.append(
            IntentHint(
                kind="image_edit",
                expected_tools=("image_edit",),
                nudge=(
                    "Intent preflight: this message asks to change an existing "
                    "picture (size, crop, strength, or a text overlay). Call "
                    "image_edit with the staged path or the latest "
                    "outputs/images/ file if they said 'the picture you just "
                    "created'. For 'add text … that says X' pass text=X, that "
                    "is not send_sms. Crop the left/right half or crop to the "
                    "center is crop=left/right/center. Pass width= (height "
                    "optional) to resize, and format=jpg/png/webp/tiff/bmp to "
                    "convert format. Upscale / make it bigger "
                    "/ 2x is scale=2. Do not call the calculator for a "
                    "resolution. Do not call image, that generates a new "
                    "picture from a prompt. Do not call vision. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )
    elif looks_like_image_gen(ask_text) and not _VISION.search(ask_text):
        hints.append(
            IntentHint(
                kind="image_gen",
                expected_tools=("image",),
                nudge=(
                    "Intent preflight: this message asks to generate or restyle "
                    "an image via ComfyUI. Call the image tool with a clear "
                    "prompt (include happier / less sad / cute if they asked). "
                    "For 'make this look like' / 'in the style of' pass path= "
                    "the existing file (or the latest outputs/images/ file) and "
                    "a style. Four versions / variations is n=4. Cut-out / "
                    "remove the background is remove_background=true + path. "
                    "Extend the canvas / outpaint / uncrop is outpaint=all + "
                    "path. Change the left/right/top/bottom/center of the "
                    "picture is mask_region= + path. Do not web_search for "
                    "stock photos. Do not claim you cannot generate images. "
                    "Do not invent a file path for a new picture. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )

    if (
        looks_like_workspace_write(raw)
        and not _EXPLICIT_SMS_VERB.match(raw)
        and not looks_like_desktop_ask(raw)
    ):
        hints.append(
            IntentHint(
                kind="workspace_write",
                expected_tools=("workspace",),
                nudge=(
                    "Intent preflight: this message asks to create or edit a "
                    "file under the workspace. Call workspace with "
                    "action=write or action=edit (path + content/old/new). "
                    "Do not use send_sms or contacts. Allow still applies, "
                    "do not ask permission in chat."
                ),
            )
        )

    if INBOX.matches(raw) and not _EMAIL_SEND_VERB.match(raw):
        hints.append(INBOX.to_hint())

    # Affirmation after an attachment turn, keep the model on the prior file ask.
    # Orchestrator may already have expanded "yea" into a Continue… block; match both.
    attachment_continue = (
        "Continue the prior request about these attachments" in raw
        or (
            is_short_affirmation(raw)
            and continue_prior_attachment_ask(raw, history=history) is not None
        )
    )
    if attachment_continue:
        hints.append(
            IntentHint(
                kind="attachment_continue",
                # Tool varies by kind (workspace/vision/doc_extract/analyze).
                expected_tools=(),
                nudge=(
                    "Intent preflight: the user affirmed a prior attachment "
                    "offer. Call the tool after → on each listed path and "
                    "complete that prior ask. Do not reset into a generic "
                    "greeting or ask what they meant."
                ),
            )
        )

    # Calendar create/reminder wins over nested "text my wife" SMS parses.
    if looks_like_calendar_create(raw):
        agenda_draft = complete_agenda_draft(raw, history=history)
        hints.append(
            IntentHint(
                kind="agenda_create",
                expected_tools=("agenda",),
                nudge=agenda_preflight_nudge(agenda_draft),
            )
        )
    elif looks_like_calendar_delete(raw):
        hints.append(
            IntentHint(
                kind="agenda_delete",
                expected_tools=("agenda",),
                nudge=(
                    "Intent preflight: delete/cancel a calendar event now. "
                    "Call agenda with action=delete and the event title "
                    "(and time if known). The tool resolves the id, do not "
                    "ask the user to paste a Google event id. To remove the "
                    "named event, pass keep=0. Only pass keep=1 when they "
                    "asked to delete extra copies of the same title+time. "
                    "Do not web_search. The confirm card is the Allow step."
                ),
            )
        )
        if looks_like_calendar_close(raw):
            hints.append(
                IntentHint(
                    kind="agenda_close",
                    expected_tools=("agenda",),
                    nudge=(
                        "Intent preflight: after deleting, hide the Arelis "
                        "calendar tile. Call agenda with action=close. Do not "
                        "call browser."
                    ),
                )
            )
    elif looks_like_calendar_close(raw):
        hints.append(
            IntentHint(
                kind="agenda_close",
                expected_tools=("agenda", "tile"),
                nudge=(
                    "Intent preflight: this message asks to hide the Arelis "
                    "calendar tile. Call agenda now with action=close. If "
                    "agenda is unavailable, call tile(action=close, "
                    "name=calendar). Do not delete events. Do not call browser."
                ),
            )
        )
    elif looks_like_calendar_open(raw):
        hints.append(
            IntentHint(
                kind="agenda_open",
                expected_tools=("agenda", "tile"),
                nudge=(
                    "Intent preflight: this message asks to open the Arelis "
                    "calendar tile. Call agenda now with action=open. If "
                    "agenda is unavailable, call tile(action=open, "
                    "name=calendar). Do not call browser with the calendar "
                    "alias unless they asked for calendar.google.com or to "
                    "open it in Chrome/the browser."
                ),
            )
        )
    elif looks_like_calendar_read(raw):
        action = agenda_read_action(raw)
        hints.append(
            IntentHint(
                kind="agenda_read",
                expected_tools=("agenda",),
                nudge=(
                    "Intent preflight: this message asks what is on the "
                    f"calendar. Call agenda now with action={action}. "
                    "Summarize the tool output (time, title, place, one-line "
                    "notes). Never invent meetings. Never ask for a Google "
                    "event id. Do not web_search."
                ),
            )
        )

    tile_hit = match_tile_intent(raw)
    if tile_hit is not None and tile_hit[1] != "calendar":
        action, name = tile_hit
        label = name or "the last tile"
        if action == "close":
            hints.append(
                IntentHint(
                    kind="tile_close",
                    expected_tools=("tile",),
                    nudge=(
                        "Intent preflight: hide an Arelis tile. Call tile "
                        f"with action=close and name={label}. Do not call "
                        "browser. Calendar events still use agenda."
                    ),
                )
            )
        else:
            hints.append(
                IntentHint(
                    kind="tile_open",
                    expected_tools=("tile",),
                    nudge=(
                        "Intent preflight: show an Arelis tile. Call tile "
                        f"with action=open and name={label}. Do not call "
                        "browser."
                    ),
                )
            )

    if looks_like_scheduled_send(raw):
        hints.append(
            IntentHint(
                kind="schedule",
                expected_tools=("schedule",),
                    nudge=(
                        "Intent preflight: this message asks to run something later "
                        "or on a timer. Call schedule now: create_briefing for the "
                        "canned morning digest, or create with a stand-alone prompt "
                        "for any other recurring job. Do not send_email, send_sms, "
                        "or weather this turn, those run when the job fires. "
                        "Allow still applies, do not ask permission in chat."
                    ),
            )
        )

    # Goals / file-write / image-gen / calendar / browser / look turns win over
    # a stale pending SMS draft (and over "text …" buried inside a calendar reminder).
    skip_sms = (
        (
            looks_like_stale_sms_skip(raw, history)
            or bool(GOALS.matches(raw))
            or looks_like_workspace_write(raw)
            or looks_like_image_gen(raw)
            or wants_image_edit(ask_text)
            or looks_like_calendar_create(raw)
            or looks_like_calendar_delete(raw)
            or looks_like_calendar_close(raw)
            or looks_like_calendar_open(raw)
            or looks_like_calendar_read(raw)
            or looks_like_browser_or_url(raw)
            or looks_like_browser_click_signin(raw)
            or looks_like_scheduled_send(raw)
            or looks_like_schedule_manage(raw)
            or any(
                h.kind
                in {
                    "analyze",
                    "vision",
                    "image_edit",
                    "browser_click",
                    "inspect",
                    "inspect_write",
                }
                for h in hints
            )
            or (image_attached and not _EXPLICIT_SMS_VERB.match(raw))
        )
        and not _EXPLICIT_SMS_VERB.match(raw)
    )
    draft = None if skip_sms else complete_sms_draft(raw, history=history)
    if draft is not None:
        hints.append(
            IntentHint(
                kind="sms_send",
                expected_tools=("send_sms",),
                nudge=sms_preflight_nudge(draft),
            )
        )

    # Inbox / analyze / vision / calendar / image / schedule must not revive a compose.
    skip_email = looks_like_scheduled_send(raw) or looks_like_schedule_manage(raw) or (
        (
            bool(INBOX.matches(raw))
            or looks_like_mailbox_mutate(raw)
            or any(
                h.kind
                in {
                    "analyze",
                    "vision",
                    "image_edit",
                    "schedule",
                    "inspect",
                    "inspect_write",
                }
                for h in hints
            )
            or looks_like_image_gen(raw)
            or looks_like_calendar_create(raw)
            or looks_like_calendar_delete(raw)
            or looks_like_calendar_close(raw)
            or looks_like_calendar_open(raw)
            or looks_like_calendar_read(raw)
            or looks_like_browser_or_url(raw)
            or looks_like_browser_click_signin(raw)
            or looks_like_closing_chitchat(raw)
            or match_tile_intent(raw) is not None
            or _skip_compose_for_other_work(raw)
        )
        and not _EMAIL_SEND_VERB.search(raw)
    )
    email_draft = None if skip_email else complete_email_draft(raw, history=history)
    if email_draft is not None:
        hints.append(
            IntentHint(
                kind="compose_email",
                expected_tools=("send_email",),
                nudge=email_preflight_nudge(email_draft),
            )
        )

    if looks_like_scheduled_send(raw):
        hints = [
            h
            for h in hints
            if h.kind not in {"weather", "compose_email", "sms_send"}
        ]
        if not any(h.kind == "schedule" for h in hints):
            hints.append(
                IntentHint(
                    kind="schedule",
                    expected_tools=("schedule",),
                    nudge=(
                        "Intent preflight: this message asks to run something "
                        "later or on a timer. Call schedule now. Do not "
                        "send_email, send_sms, or weather this turn."
                    ),
                )
            )

    if looks_like_schedule_manage(raw):
        hints = [
            h
            for h in hints
            if h.kind not in {"weather", "compose_email", "sms_send"}
        ]
        if not any(h.kind == "schedule" for h in hints):
            hints.append(
                IntentHint(
                    kind="schedule",
                    expected_tools=("schedule",),
                    nudge=(
                        "Intent preflight: this message asks to list or change "
                        "a saved job. Call schedule (list or delete). Do not "
                        "weather, send_email, or send_sms this turn, a word "
                        "in a job name is not the ask."
                    ),
                )
            )

    if looks_like_contacts_utterance(raw) or looks_like_contacts_followup(
        raw, history
    ):
        hints.append(
            IntentHint(
                kind="contacts",
                expected_tools=("contacts",),
                nudge=(
                    "Intent preflight: look up the person in the contacts "
                    "book now. Call contacts with action=get and who= the "
                    "alias (wife, mom, …). Read the SMS phone line from the "
                    "tool. Do not invent a number or reuse another contact's "
                    "email. Do not offer to send a message unless they asked."
                ),
            )
        )

    if offered and data_file_ask(raw, names):
        from arelis.core.intent_catalog import data_file_names

        listed = data_file_names(names)
        nudge = _DATA_CELL_NUDGE
        if listed:
            nudge += " Data files: " + ", ".join(listed) + "."
        hints = [hint for hint in hints if hint.kind not in {"weather", "analyze"}]
        hints.append(
            IntentHint(
                kind="data_cell",
                expected_tools=("data_cell",),
                nudge=nudge,
            )
        )

    _DETECT_CACHE = (
        cache_key[0],
        cache_key[1],
        cache_key[2],
        name_key,
        offered,
        tuple(hints),
    )
    return hints


def preflight_system_message(
    text: str,
    *,
    history: list[Any] | None = None,
) -> str | None:
    """Single system block combining all nudges, or None if nothing matched."""
    hints = detect_intents(text, history=history)
    if not hints:
        return None
    return "\n".join(h.nudge for h in hints)
