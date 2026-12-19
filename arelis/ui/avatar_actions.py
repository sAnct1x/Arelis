"""Sanctuary choreography: Walk-to-Touch, Dance mode, menu catalogs, and chat cues."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer

from arelis.ui.theme import active_theme

log = logging.getLogger(__name__)

DANCE_MENU: tuple[tuple[str, str], ...] = (
    ("shuffle suites", ""),
    ("salsa suite (5)", "salsa"),
    ("hip hop suite (6)", "hiphop"),
    ("belly dance", "belly"),
    ("macarena", "macarena"),
    ("salsa spin", "mx_SalsaDancing2"),
    ("wave hip hop", "mx_WaveHipHopDance"),
    ("snake hip hop", "mx_SnakeHipHopDance"),
    ("locking hip hop", "mx_LockingHipHopDance"),
    ("booty hip hop", "mx_BootyHipHopDance"),
    ("step hip hop", "mx_StepHipHopDance"),
)

GESTURE_MENU: tuple[tuple[str, str], ...] = (
    ("wave", "mx_Waving"),
    ("two-hand wave", "mx_Waving1"),
    ("warm greeting", "mx_StandingGreeting"),
    ("formal bow", "mx_QuickFormalBow"),
    ("salute", "mx_Salute"),
    ("clap", "mx_Clapping"),
    ("spell cast", "mx_MagicSpellCasting"),
    ("wide spell cast", "mx_WideArmSpellCasting"),
    ("stretch arms", "mx_ArmStretching"),
    ("stretch neck", "mx_NeckStretching"),
    ("look around", "mx_LookAround"),
    ("shrug", "mx_Shrugging"),
    ("laugh", "mx_Laughing"),
    ("excited", "mx_Excited"),
    ("surprised", "mx_Surprised"),
    ("thankful", "mx_Thankful"),
)

BLOCKED_GESTURES: frozenset[str] = frozenset(
    {
        "mx_StandUp",
        "mx_Stand",
        "mx_StandingUp",
        "mx_Standing",
        "mx_LeftTurn",
        "mx_RightTurn",
        "mx_WalkingTurn180",
    }
)

MOOD_GESTURES: dict[str, str] = {
    "excited": "mx_Excited",
    "amused": "mx_Laughing",
    "surprised": "mx_Surprised",
    "warm": "mx_Thankful",
    "grateful": "mx_Thankful",
    "playful": "mx_Clapping",
    "concerned": "mx_ThoughtfulHeadShake",
    "apologetic": "mx_Shrugging",
}

TILE_TO_ORB: dict[str, str] = {
    "history": "history",
    "calendar": "days",
    "camera": "camera",
    "notifications": "notify",
    "contacts": "contacts",
    "world": "reality",
}

_TILE_WIDGET_ATTR: dict[str, str] = {
    "history": "history_dock",
    "calendar": "calendar_window",
    "camera": "camera_dock",
    "notifications": "notify_inbox",
    "contacts": "contacts_inbox",
    "world": "world_window",
}

_STOP_DANCE_RE = re.compile(
    r"\b(?:stop|quit|done|enough|end)\s+dancing\b|\bstop\s+(?:the\s+)?dance\b",
    re.I,
)
_INFO_QUERY_RE = re.compile(
    r"\b(?:what(?:'s| is| are)|who(?:'s| is)|when (?:did|was)|where (?:did|is)|"
    r"how (?:do|to|does)|why (?:do|does|is)|explain|define|recipe|history of|lyrics)\b",
    re.I,
)
_POLITE_LEAD_RE = re.compile(r"\b(?:can you|could you|will you|please|let'?s|show me)\b", re.I)

_DANCE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bmacarena\b", re.I), "macarena"),
    (re.compile(r"\bbelly\s*danc\w*\b", re.I), "belly"),
    (re.compile(r"\bsalsa\b", re.I), "salsa"),
    (re.compile(r"\bhip[\s-]*hop\b", re.I), "hiphop"),
    (re.compile(r"\blocking\s+(?:hip[\s-]*hop|dance)\b", re.I), "mx_LockingHipHopDance"),
    (re.compile(r"\bsnake\s+(?:hip[\s-]*hop\s+)?dance\b", re.I), "mx_SnakeHipHopDance"),
    (re.compile(r"\bwave\s+(?:hip[\s-]*hop\s+)?dance\b", re.I), "mx_WaveHipHopDance"),
    (re.compile(r"\bbooty\s+(?:hip[\s-]*hop\s+)?dance\b", re.I), "mx_BootyHipHopDance"),
    (re.compile(r"\bstep\s+(?:hip[\s-]*hop\s+)?dance\b", re.I), "mx_StepHipHopDance"),
    (
        re.compile(
            r"\b(?:dance\s+for\s+me|let'?s\s+dance|can\s+you\s+dance|do\s+a\s+dance|"
            r"start\s+dancing|bust\s+a\s+move)\b|^(?:please\s+)?dance[!?. ]*$",
            re.I,
        ),
        "",
    ),
)

_GESTURE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\btwo[\s-]*hand\w*\s+wave\b", re.I), "mx_Waving1"),
    (
        re.compile(
            r"\b(?:wave\s+(?:to\s+me|hi|hello)|say\s+(?:hi|hello)(?:\s+to\s+me)?)\b|"
            r"^(?:please\s+)?wave[!?. ]*$",
            re.I,
        ),
        "mx_Waving",
    ),
    (
        re.compile(
            r"\b(?:take\s+a\s+bow|bow\s+to\s+me|formal\s+bow)\b|^(?:please\s+)?bow[!?. ]*$",
            re.I,
        ),
        "mx_QuickFormalBow",
    ),
    (
        re.compile(
            r"\b(?:salute\s+me|give\s+(?:me\s+)?a\s+salute)\b|^(?:please\s+)?salute[!?. ]*$",
            re.I,
        ),
        "mx_Salute",
    ),
    (
        re.compile(
            r"\b(?:clap\s+for\s+me|applaud|round\s+of\s+applause)\b|^(?:please\s+)?clap[!?. ]*$",
            re.I,
        ),
        "mx_Clapping",
    ),
    (
        re.compile(r"\b(?:cast\s+a\s+(?:wide\s+)?spell|do\s+(?:some\s+)?magic)\b", re.I),
        "mx_MagicSpellCasting",
    ),
    (
        re.compile(
            r"\b(?:stretch\s+(?:your\s+)?arms|stretch\s+out)\b|^(?:please\s+)?stretch[!?. ]*$",
            re.I,
        ),
        "mx_ArmStretching",
    ),
    (
        re.compile(r"\b(?:do\s+a\s+shrug|shrug(?:\s+your\s+shoulders)?)\b|^shrug[!?. ]*$", re.I),
        "mx_Shrugging",
    ),
    (re.compile(r"\b(?:look\s+around)\b", re.I), "mx_LookAround"),
)


def match_avatar_command(text: str) -> tuple[str, str] | None:
    """Return ``('dance'|'stop_dance'|'gesture', clip_name)`` if text cues an embodied action."""
    clean = " ".join((text or "").strip().split())
    if not clean:
        return None
    if _STOP_DANCE_RE.search(clean):
        return ("stop_dance", "")
    if _INFO_QUERY_RE.search(clean) and not _POLITE_LEAD_RE.search(clean):
        return None
    for pat, clip in _DANCE_RULES:
        if pat.search(clean):
            return ("dance", clip)
    for pat, clip in _GESTURE_RULES:
        if pat.search(clean):
            return ("gesture", clip)
    return None


def handle_chat_cue(window: Any, text: str) -> bool:
    """Fire immediate dance or gesture animation when a user message requests one."""
    cmd = match_avatar_command(text)
    if cmd is None or window is None:
        return False
    now = time.monotonic()
    prev = getattr(window, "_last_avatar_cue", None)
    if isinstance(prev, tuple) and len(prev) == 2 and prev[0] == cmd and now - prev[1] < 1.2:
        return False
    panel = getattr(window, "persona_panel", None)
    if panel is None:
        return False
    kind, clip = cmd
    fired = False
    if kind == "stop_dance":
        fn = getattr(panel, "set_dancing", None)
        fired = bool(fn(False, "")) if callable(fn) else False
    elif kind == "dance":
        fn = getattr(panel, "set_dancing", None)
        fired = bool(fn(True, clip)) if callable(fn) else False
    elif kind == "gesture":
        if clip in BLOCKED_GESTURES:
            return False
        fn = getattr(panel, "trigger_gesture", None)
        fired = bool(fn(clip)) if callable(fn) else False
    if fired:
        window._last_avatar_cue = (cmd, now)
    return fired


def handle_presence_mood(
    window: Any,
    mood: str | None,
    *,
    cooldown_s: float = 12.0,
) -> bool:
    """Subtle expressive reaction to Qwen4's mood cues without interrupting dances/walks."""
    if window is None or not mood:
        return False
    clip = MOOD_GESTURES.get(str(mood).strip().lower())
    if not clip or clip in BLOCKED_GESTURES or getattr(window, "_walk_pending_tag", ""):
        return False
    panel = getattr(window, "persona_panel", None)
    if panel is None:
        return False
    is_dancing = getattr(panel, "is_dancing", None)
    if callable(is_dancing) and is_dancing():
        return False
    now = time.monotonic()
    last = float(getattr(window, "_last_presence_gesture_t", 0.0) or 0.0)
    if last > 0.0 and now - last < cooldown_s:
        return False
    fn = getattr(panel, "trigger_gesture", None)
    if callable(fn) and fn(clip):
        window._last_presence_gesture_t = now
        return True
    return False


def orb_screen_frac(window: Any, orb_name: str) -> tuple[float, float]:
    """Return normalized ``(x, y)`` position of a Filament orb inside ``window``."""
    width = max(1, int(getattr(window, "width", lambda: 1)()))
    height = max(1, int(getattr(window, "height", lambda: 1)()))
    floats = getattr(window, "_filament_floats", None)
    btns = getattr(floats, "_buttons", None)
    if isinstance(btns, dict) and orb_name in btns:
        c = btns[orb_name].geometry().center()
        return c.x() / width, c.y() / height
    fil = getattr(window, "_filament", None)
    pt = fil.crown_point(orb_name, window.rect()) if hasattr(fil, "crown_point") else None
    if pt is not None:
        return pt.x() / width, pt.y() / height
    return 0.35, 0.35


def orb_frac_for_tile(window: Any, tile_name: str) -> tuple[str, float, float] | None:
    """Resolve View-menu tile name to ``(orb_tag, fx, fy)`` if mapped to a Filament orb."""
    orb = TILE_TO_ORB.get(tile_name)
    if not orb or window is None:
        return None
    fx, fy = orb_screen_frac(window, orb)
    return orb, fx, fy


def tile_is_open(window: Any, tile_name: str) -> bool:
    """True when the tile widget for ``tile_name`` exists and is visible."""
    attr = _TILE_WIDGET_ATTR.get(tile_name)
    widget = getattr(window, attr, None) if attr and window is not None else None
    return widget is not None and not widget.isHidden()


def _clear_walk(window: Any) -> None:
    timer = getattr(window, "_walk_fallback_timer", None)
    if timer is not None:
        timer.stop()
    window._walk_pending_tag = ""
    window._walk_pending_cb = None


def _finish_walk(window: Any, tag: str) -> None:
    pending = getattr(window, "_walk_pending_tag", "")
    cb = getattr(window, "_walk_pending_cb", None)
    if not pending or (tag and tag != pending):
        return
    _clear_walk(window)
    if callable(cb):
        cb()


def walk_and_open(
    window: Any,
    tag: str,
    frac_x: float,
    frac_y: float,
    open_cb: Callable[[], None],
    *,
    gesture: str = "",
) -> None:
    """Have Arelis walk to a Filament node, touch/cast it open, then walk home.

    Clicking the same orb again while she is already walking skips straight to open.
    """
    if window is None or active_theme() != "filament":
        open_cb()
        return
    panel = getattr(window, "persona_panel", None)
    web = getattr(panel, "web", None) if panel is not None else None
    walk_fn = getattr(panel, "walk_and_touch", None)
    is_visible = callable(getattr(window, "isVisible", None)) and window.isVisible()
    test_allow = bool(getattr(panel, "_allow_walk_for_test", False))
    ready = web is not None and callable(getattr(web, "is_ready", None)) and web.is_ready()
    if not callable(walk_fn) or not ready or not (is_visible or test_allow):
        open_cb()
        return

    if getattr(window, "_walk_pending_tag", "") == tag:
        cancel = getattr(panel, "cancel_walk", None)
        if callable(cancel):
            cancel()
        _clear_walk(window)
        open_cb()
        return

    sig = getattr(panel, "action_reached", None)
    if sig is not None and getattr(window, "_walk_sig_panel", None) is not panel:
        sig.connect(lambda fired_tag, w=window: _finish_walk(w, fired_tag))
        window._walk_sig_panel = panel

    _clear_walk(window)
    window._walk_pending_tag = tag
    window._walk_pending_cb = open_cb

    timer = getattr(window, "_walk_fallback_timer", None)
    if timer is None:
        timer = QTimer(window if isinstance(window, QObject) else None)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda w=window: _finish_walk(w, getattr(w, "_walk_pending_tag", "")))
        window._walk_fallback_timer = timer
    timer.start(4500)

    if not walk_fn(float(frac_x), float(frac_y), tag, gesture):
        _clear_walk(window)
        open_cb()
