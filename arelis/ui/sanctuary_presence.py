"""Grounded Sanctuary Spatial Registry & Embodied Partner Controller.

Every interaction, gaze lead, hover whisper, and Living Branch reach is anchored to a
real, visible UI target (a Filament orb on the tree crown, the Sentinels astrolabe mote,
or an active workspace tile) — never empty space. Direct mouse clicks open panels
immediately while Arelis responds naturally as an equal partner; voice/chat actions and
live Qwen4 tool calls grow a Living Branch to her hand and bloom windows straight from her
palm or two-hand cradle.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, QPoint, QPointF, QTimer

from arelis.ui.theme import active_theme

log = logging.getLogger(__name__)

OPEN_HOME_X = -0.28
YIELD_HOME_X = 0.0
HOVER_DEBOUNCE_MS = 180

_FILAMENT_ORBS = frozenset({"history", "days", "camera", "notify", "contacts", "chat", "reality"})
_IDLE_ROTATION: tuple[str, ...] = (
    "history",
    "days",
    "camera",
    "contacts",
    "chat",
    "reality",
    "sentinels",
)
_PANEL_ATTRS: tuple[tuple[str, str], ...] = (
    ("history", "history_dock"),
    ("days", "calendar_window"),
    ("camera", "camera_dock"),
    ("notify", "notify_inbox"),
    ("contacts", "contacts_inbox"),
    ("reality", "world_window"),
    ("sentinels", "sentinel_window"),
)
_TOOL_NODES: dict[str, str] = {
    "agenda": "days",
    "schedule": "days",
    "calendar": "days",
    "tasks": "days",
    "memory": "history",
    "history": "history",
    "notes": "history",
    "recall": "history",
    "vault": "history",
    "contacts": "contacts",
    "send_sms": "contacts",
    "sms": "contacts",
    "email": "contacts",
    "notify": "notify",
    "reminder": "notify",
    "camera": "camera",
    "vision": "camera",
    "sentinel": "sentinels",
    "sentinels": "sentinels",
    "world": "reality",
    "solar": "reality",
    "earth": "reality",
    "browser": "reality",
    "desktop": "reality",
    "web_search": "reality",
    "fetch": "reality",
    "research_report": "reality",
    "shell": "chat",
    "workspace": "chat",
    "analyze": "chat",
}
_TILE_TO_ORB: dict[str, str] = {
    "history": "history",
    "calendar": "days",
    "camera": "camera",
    "notifications": "notify",
    "contacts": "contacts",
    "world": "reality",
    "chat": "chat",
    "sentinels": "sentinels",
}


@dataclass(frozen=True, slots=True)
class SanctuaryTarget:
    """Grounded screen position and normalized coordinates of a live UI element."""

    tag: str
    x: float
    y: float
    frac_x: float
    frac_y: float
    is_open: bool = False


def _widget_visible(widget: Any) -> bool:
    if widget is None:
        return False
    vis = getattr(widget, "isVisible", None)
    hid = getattr(widget, "isHidden", None)
    if callable(vis):
        return bool(vis())
    if callable(hid):
        return not bool(hid())
    return False


def _quick_surface(window: Any) -> Any:
    return getattr(window, "_quick_surface", None)


def _set_surface_tendril(
    window: Any,
    source: QPointF | None,
    *,
    active: bool,
    intensity: float = 1.0,
    style: str = "",
    external_progress: float | None = None,
) -> None:
    surf = _quick_surface(window)
    fn = getattr(surf, "set_tendril", None) if surf is not None else None
    if callable(fn):
        try:
            fn(
                source,
                active=active,
                intensity=intensity,
                style=style,
                external_progress=external_progress,
            )
        except TypeError:
            fn(source, active=active, intensity=intensity)


def _steer_look(
    window: Any,
    target: SanctuaryTarget | None,
    weight: float = 0.65,
) -> None:
    """Direct Arelis's eyes & head smoothly toward ``target``, or return to user when ``None``."""
    panel = getattr(window, "persona_panel", None)
    if panel is None:
        return
    look_fn = getattr(panel, "set_look_point", None)
    if callable(look_fn):
        if target is None or weight <= 0.0:
            look_fn(0.0, 0.0, 0.0)
        else:
            her_fx = 0.72
            pitch = max(-0.22, min(0.24, (target.frac_y - 0.34) * 0.55))
            yaw = max(-0.36, min(0.36, (target.frac_x - her_fx) * 0.80))
            look_fn(pitch, yaw, max(0.0, min(1.0, float(weight))))
        return
    set_p = getattr(panel, "set_presence", None)
    if callable(set_p):
        gaze = "user" if target is None else ("screen" if target.frac_x < 0.6 else "user")
        set_p(gaze=gaze)


def choose_reach_style(target: SanctuaryTarget, avatar_frac_x: float = 0.72) -> tuple[str, str]:
    """Choose the most expressive hand/arm choreography style & clip for ``target``."""
    del avatar_frac_x
    if target.tag == "reality":
        return "cradle", "mx_Thankful"
    if target.tag == "chat":
        return "open_palm", "mx_ReachingOut"
    if target.tag == "sentinels" or target.frac_y >= 0.68:
        return "gentle_grab", "mx_ReachingOut"
    return "et_point", "mx_ReachingOut"


def capture_bloom_origin(window: Any, tag: str) -> QPointF | None:
    """Stash her live palm/cradle pixel coordinates so spawned panels unfold from her hand."""
    if window is None or not tag:
        return None
    surf = _quick_surface(window)
    hand_fn = getattr(surf, "hand_point", None) if surf is not None else None
    pt = hand_fn() if callable(hand_fn) else None
    if pt is None or pt.x() < 0 or pt.y() < 0:
        return None
    pt_copy = QPointF(float(pt.x()), float(pt.y()))
    norm = _TILE_TO_ORB.get(str(tag).strip().lower(), str(tag).strip().lower())
    window._sanctuary_bloom_origin = (norm, pt_copy, time.monotonic())
    return pt_copy


def consume_bloom_origin(window: Any, tag: str, *, max_age_s: float = 1.8) -> QPointF | None:
    """Pop the stashed hand bloom origin for ``tag`` if freshly captured by ``reach_and_open``."""
    if window is None or not tag:
        return None
    stashed = getattr(window, "_sanctuary_bloom_origin", None)
    if not isinstance(stashed, tuple) or len(stashed) != 3:
        return None
    stashed_tag, pt, captured_t = stashed
    norm = _TILE_TO_ORB.get(str(tag).strip().lower(), str(tag).strip().lower())
    if stashed_tag != norm:
        return None
    window._sanctuary_bloom_origin = None
    if time.monotonic() - float(captured_t) > max_age_s:
        return None
    return pt


def resolve_target(window: Any, tag: str) -> SanctuaryTarget | None:
    """Return the live window coordinates of ``tag``, or ``None`` if absent/hidden."""
    if window is None or not tag:
        return None
    norm = _TILE_TO_ORB.get(str(tag).strip().lower(), str(tag).strip().lower())
    w = max(1, int(getattr(window, "width", lambda: 1)()))
    h = max(1, int(getattr(window, "height", lambda: 1)()))

    if norm == "sentinels":
        mote = getattr(window, "sentinel_mote", None)
        if mote is None:
            return None
        win = getattr(window, "sentinel_window", None)
        is_open = _widget_visible(win)
        try:
            mw = max(1, int(mote.width()))
            center = mote.mapTo(window, QPoint(mw // 2, 25))
            cx, cy = float(center.x()), float(center.y())
        except (AttributeError, RuntimeError, TypeError):
            # Test doubles or unparented sentinel motes fall back to bottom-left perch.
            cx, cy = 74.0, float(h) - 108.0
        return SanctuaryTarget(norm, cx, cy, cx / w, cy / h, is_open=is_open)

    if norm not in _FILAMENT_ORBS:
        return None

    open_state = False
    if norm == "chat":
        open_state = bool(getattr(window, "_filament_chat_open", False))
    else:
        for tname, attr in _PANEL_ATTRS:
            if tname == norm:
                open_state = _widget_visible(getattr(window, attr, None))
                break

    floats = getattr(window, "_filament_floats", None)
    btns = getattr(floats, "_buttons", None) if floats is not None else None
    if isinstance(btns, dict) and norm in btns:
        btn = btns[norm]
        if getattr(floats, "isHidden", lambda: False)():
            return None
        rect = btn.geometry()
        cx, cy = float(rect.center().x()), float(rect.center().y())
        return SanctuaryTarget(norm, cx, cy, cx / w, cy / h, is_open=open_state)

    fil = getattr(window, "_filament", None)
    hidden = getattr(fil, "_hidden", set()) if fil is not None else set()
    if norm in hidden:
        return None
    pt = (
        fil.crown_point(norm, window.rect())
        if fil is not None and hasattr(fil, "crown_point")
        else None
    )
    if pt is None:
        return None
    cx, cy = float(pt.x()), float(pt.y())
    return SanctuaryTarget(norm, cx, cy, cx / w, cy / h, is_open=open_state)


def tool_to_sanctuary_node(tool: str, args: dict[str, Any] | None = None) -> str | None:
    """Map an active Qwen4 tool invocation to the grounded sanctuary node that represents it."""
    t = str(tool or "").strip().lower()
    if t == "tile" and isinstance(args, dict):
        name = str(args.get("name") or "").strip().lower()
        return _TILE_TO_ORB.get(name)
    return _TOOL_NODES.get(t)


def any_panel_open(window: Any) -> bool:
    """True when any Filament workspace tile, chat drawer, or Sentinels overlay is open."""
    if window is None:
        return False
    if getattr(window, "_filament_chat_open", False):
        return True
    return any(_widget_visible(getattr(window, attr, None)) for _tag, attr in _PANEL_ATTRS)


def sync_sanctuary_stance(window: Any) -> float:
    """Move Arelis closer to the Tree when the room is open; yield cleanly when a panel opens."""
    if window is None:
        return 0.0
    open_room = active_theme() == "filament" and not any_panel_open(window)
    home = OPEN_HOME_X if open_room else YIELD_HOME_X
    panel = getattr(window, "persona_panel", None)
    fn = getattr(panel, "set_home_x", None) if panel is not None else None
    if callable(fn):
        fn(home)
    return home


def _cancel_hover_timer(window: Any) -> None:
    timer = getattr(window, "_sanctuary_hover_timer", None)
    if timer is not None:
        timer.stop()
    window._sanctuary_hover_pending = ""


def _schedule_retract(window: Any, delay_ms: int, tag: str, *, reason: str = "action") -> None:
    timer = getattr(window, "_tendril_retract_timer", None)
    if timer is None:
        timer = QTimer(window if isinstance(window, QObject) else None)
        timer.setSingleShot(True)

        def _retract(w: Any = window) -> None:
            _set_surface_tendril(w, None, active=False)
            w._sanctuary_active_node = ""
            w._sanctuary_active_reason = ""
            _steer_look(w, None, 0.0)

        timer.timeout.connect(_retract)
        window._tendril_retract_timer = timer
    window._sanctuary_active_node = tag
    window._sanctuary_active_reason = reason
    timer.start(max(120, int(delay_ms)))


def react_to_user_open(window: Any, tag: str) -> bool:
    """Partner reaction to an instant user click: brief tendril resonance, eye glance & stance."""
    if window is None:
        return False
    _cancel_hover_timer(window)
    window._sanctuary_last_active_t = time.monotonic()
    sync_sanctuary_stance(window)
    if active_theme() != "filament":
        return False
    target = resolve_target(window, tag)
    if target is None:
        return False
    style, _ = choose_reach_style(target)
    _set_surface_tendril(
        window,
        QPointF(target.x, target.y),
        active=True,
        intensity=0.85,
        style=style,
        external_progress=-1.0,
    )
    _schedule_retract(window, 620, target.tag, reason="user_open")
    _steer_look(window, target, 0.65)
    return True


def react_to_panel_closed(window: Any, tag: str = "") -> None:
    """Cleanly return gaze, clear stale branch/bloom state, and step back when a panel closes."""
    if window is None:
        return
    _cancel_hover_timer(window)
    window._sanctuary_bloom_origin = None
    norm = _TILE_TO_ORB.get(str(tag or "").strip().lower(), str(tag or "").strip().lower())
    active_node = getattr(window, "_sanctuary_active_node", "")
    if not norm or active_node == norm:
        retract = getattr(window, "_tendril_retract_timer", None)
        if retract is not None:
            retract.stop()
        _set_surface_tendril(window, None, active=False)
        window._sanctuary_active_node = ""
        window._sanctuary_active_reason = ""
    _steer_look(window, None, 0.0)
    panel = getattr(window, "persona_panel", None)
    set_p = getattr(panel, "set_presence", None) if panel is not None else None
    if callable(set_p):
        set_p(gaze="user")
    sync_sanctuary_stance(window)


def _apply_hover_curiosity(window: Any, tag: str) -> None:
    if window is None or active_theme() != "filament":
        return
    if getattr(window, "_sanctuary_hover_pending", "") != tag:
        return
    if (
        getattr(window, "_turn_busy", False)
        or getattr(window, "_away_resting", False)
        or getattr(window, "_walk_pending_tag", "")
        or getattr(window, "_sanctuary_active_reason", "") in ("tool", "reach")
    ):
        return
    target = resolve_target(window, tag)
    if target is None or target.is_open:
        return
    style, _ = choose_reach_style(target)
    window._sanctuary_active_node = target.tag
    window._sanctuary_active_reason = "hover"
    retract = getattr(window, "_tendril_retract_timer", None)
    if retract is not None:
        retract.stop()
    _steer_look(window, target, 0.58)
    _set_surface_tendril(
        window,
        QPointF(target.x, target.y),
        active=True,
        intensity=0.28,
        style=style,
        external_progress=0.32,
    )


def on_node_hovered(window: Any, tag: str, *, delay_ms: int = HOVER_DEBOUNCE_MS) -> None:
    """Gentle 180 ms debounced hover curiosity: eyes glance & a sheer silk bud stirs at ``tag``."""
    if window is None or active_theme() != "filament":
        return
    clean = str(tag or "").strip().lower()
    if not clean:
        _cancel_hover_timer(window)
        if getattr(window, "_sanctuary_active_reason", "") == "hover":
            _set_surface_tendril(window, None, active=False)
            window._sanctuary_active_node = ""
            window._sanctuary_active_reason = ""
            _steer_look(window, None, 0.0)
        return
    if (
        getattr(window, "_turn_busy", False)
        or getattr(window, "_away_resting", False)
        or getattr(window, "_walk_pending_tag", "")
    ):
        return
    panel = getattr(window, "persona_panel", None)
    if panel is not None and callable(getattr(panel, "is_dancing", None)) and panel.is_dancing():
        return
    window._sanctuary_hover_pending = clean
    timer = getattr(window, "_sanctuary_hover_timer", None)
    if timer is None:
        timer = QTimer(window if isinstance(window, QObject) else None)
        timer.setSingleShot(True)
        timer.timeout.connect(
            lambda w=window: _apply_hover_curiosity(
                w, getattr(w, "_sanctuary_hover_pending", "")
            )
        )
        window._sanctuary_hover_timer = timer
    timer.start(max(40, int(delay_ms)))


def reach_and_open(
    window: Any,
    tag: str,
    open_cb: Callable[[], None],
    *,
    gesture: str = "",
) -> None:
    """Voice/chat partner open: grow the Living Branch to her hand, then bloom open."""
    if window is None or active_theme() != "filament":
        open_cb()
        return
    _cancel_hover_timer(window)
    target = resolve_target(window, tag)
    if target is None:
        open_cb()
        return
    panel = getattr(window, "persona_panel", None)
    web = getattr(panel, "web", None) if panel is not None else None
    reach_fn = getattr(panel, "reach_for_target", None) if panel is not None else None
    walk_fn = getattr(panel, "walk_and_touch", None) if panel is not None else None
    mover = reach_fn if callable(reach_fn) else walk_fn
    is_visible = callable(getattr(window, "isVisible", None)) and window.isVisible()
    test_allow = bool(getattr(panel, "_allow_walk_for_test", False))
    ready = web is not None and callable(getattr(web, "is_ready", None)) and web.is_ready()
    if not callable(mover) or not ready or not (is_visible or test_allow):
        open_cb()
        sync_sanctuary_stance(window)
        return

    window._sanctuary_last_active_t = time.monotonic()
    from arelis.ui.avatar_actions import _clear_walk, _finish_walk

    if getattr(window, "_walk_pending_tag", "") == target.tag:
        cancel = getattr(panel, "cancel_walk", None)
        if callable(cancel):
            cancel()
        _clear_walk(window)
        _set_surface_tendril(window, None, active=False)
        open_cb()
        sync_sanctuary_stance(window)
        return

    sig = getattr(panel, "action_reached", None)
    if sig is not None and getattr(window, "_walk_sig_panel", None) is not panel:
        def _on_reached(fired_tag: str, w: Any = window) -> None:
            capture_bloom_origin(w, fired_tag)
            _finish_walk(w, fired_tag)
            p = getattr(w, "persona_panel", None)
            set_p = getattr(p, "set_presence", None) if p is not None else None
            if callable(set_p):
                set_p(mood="warm")
            _schedule_retract(w, 450, fired_tag, reason="reach")
            sync_sanctuary_stance(w)

        sig.connect(_on_reached)
        window._walk_sig_panel = panel

    _clear_walk(window)
    window._walk_pending_tag = target.tag
    window._walk_pending_cb = lambda w=window, cb=open_cb: (cb(), sync_sanctuary_stance(w))

    timer = getattr(window, "_walk_fallback_timer", None)
    if timer is None:
        timer = QTimer(window if isinstance(window, QObject) else None)
        timer.setSingleShot(True)

        def _fallback(w: Any = window) -> None:
            _finish_walk(w, getattr(w, "_walk_pending_tag", ""))
            _set_surface_tendril(w, None, active=False)

        timer.timeout.connect(_fallback)
        window._walk_fallback_timer = timer
    timer.start(2600)

    style, default_gesture = choose_reach_style(target)
    chosen_gesture = gesture or default_gesture
    window._sanctuary_active_node = target.tag
    window._sanctuary_active_reason = "reach"
    _set_surface_tendril(
        window,
        QPointF(target.x, target.y),
        active=True,
        intensity=1.0,
        style=style,
        external_progress=0.0,
    )
    try:
        started = mover(target.frac_x, target.frac_y, target.tag, chosen_gesture, style)
    except TypeError:
        started = mover(target.frac_x, target.frac_y, target.tag, chosen_gesture)
    if not started:
        _clear_walk(window)
        _set_surface_tendril(window, None, active=False)
        window._sanctuary_active_reason = ""
        open_cb()
        sync_sanctuary_stance(window)


def on_tool_started(window: Any, tool: str, args: dict[str, Any] | None = None) -> bool:
    """Connect the Living Branch & focused gaze to the active node during Qwen4 ``tool``."""
    if window is None or active_theme() != "filament":
        return False
    _cancel_hover_timer(window)
    node = tool_to_sanctuary_node(tool, args)
    if not node:
        return False
    target = resolve_target(window, node)
    if target is None:
        return False
    window._sanctuary_last_active_t = time.monotonic()
    retract = getattr(window, "_tendril_retract_timer", None)
    if retract is not None:
        retract.stop()
    window._sanctuary_active_node = target.tag
    window._sanctuary_active_reason = "tool"
    style, _ = choose_reach_style(target)
    _set_surface_tendril(
        window,
        QPointF(target.x, target.y),
        active=True,
        intensity=0.90,
        style=style,
        external_progress=-1.0,
    )
    _steer_look(window, target, 0.72)
    panel = getattr(window, "persona_panel", None)
    set_p = getattr(panel, "set_presence", None) if panel is not None else None
    if callable(set_p):
        set_p(mood="focused")
    return True


def on_tool_finished(window: Any) -> None:
    """Softly retract active tool branch, return gaze warmly, and re-sync stance."""
    if window is None:
        return
    if getattr(window, "_sanctuary_active_node", ""):
        _schedule_retract(window, 480, getattr(window, "_sanctuary_active_node", ""), reason="tool")
    _steer_look(window, None, 0.0)
    panel = getattr(window, "persona_panel", None)
    set_p = getattr(panel, "set_presence", None) if panel is not None else None
    if callable(set_p):
        set_p(mood="warm", gaze="user")
    sync_sanctuary_stance(window)


def sanctuary_idle_tick(window: Any) -> str | None:
    """Quiet partner presence: rotate thoughtfully across closed nodes during calm stretches."""
    if window is None or active_theme() != "filament":
        return None
    if getattr(window, "_turn_busy", False) or getattr(window, "_away_resting", False):
        return None
    if getattr(window, "_walk_pending_tag", "") or getattr(window, "_sanctuary_active_node", ""):
        return None
    if getattr(window, "isHidden", lambda: False)():
        return None
    panel = getattr(window, "persona_panel", None)
    if panel is not None and callable(getattr(panel, "is_dancing", None)) and panel.is_dancing():
        return None
    last = float(getattr(window, "_sanctuary_last_active_t", 0.0) or 0.0)
    if last > 0.0 and time.monotonic() - last < 20.0:
        return None

    fil = getattr(window, "_filament", None)
    live = set(getattr(fil, "_live", set()) or ()) if fil is not None else set()
    idx = int(getattr(window, "_sanctuary_idle_idx", 0) or 0) % len(_IDLE_ROTATION)
    rotated = _IDLE_ROTATION[idx:] + _IDLE_ROTATION[:idx]
    candidates = [*sorted(live), *[c for c in rotated if c not in live]]
    target: SanctuaryTarget | None = None
    for tag in candidates:
        t = resolve_target(window, tag)
        if t is not None and not t.is_open:
            target = t
            break
    if target is None:
        return None

    window._sanctuary_idle_idx = (idx + 1) % len(_IDLE_ROTATION)
    window._sanctuary_last_active_t = time.monotonic()
    style, _ = choose_reach_style(target)
    _steer_look(window, target, 0.52)
    _set_surface_tendril(
        window,
        QPointF(target.x, target.y),
        active=True,
        intensity=0.45,
        style=style,
        external_progress=-1.0,
    )
    _schedule_retract(window, 1750, target.tag, reason="idle")
    return target.tag


def ensure_sanctuary_pulse(window: Any) -> None:
    """Start the gentle 35 s sanctuary presence timer if not already running."""
    if window is None:
        return
    timer = getattr(window, "_sanctuary_pulse_timer", None)
    if timer is None:
        timer = QTimer(window if isinstance(window, QObject) else None)
        timer.setInterval(35_000)
        timer.timeout.connect(lambda w=window: sanctuary_idle_tick(w))
        window._sanctuary_pulse_timer = timer
    if active_theme() == "filament":
        if not timer.isActive():
            timer.start()
    elif timer.isActive():
        timer.stop()


def sanctuary_context_line(window: Any) -> str:
    """Compact grounded summary of Arelis's current stance and open workspace panels."""
    open_names = [tag for tag, attr in _PANEL_ATTRS if _widget_visible(getattr(window, attr, None))]
    if getattr(window, "_filament_chat_open", False):
        open_names.append("chat")
    stance = "yielded-right" if open_names else "open-sanctuary"
    return f"stance={stance}; open={','.join(open_names) or 'none'}"
