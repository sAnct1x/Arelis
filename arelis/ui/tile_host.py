"""Closed speech and tool actions for View-menu instrument tiles."""

from __future__ import annotations

_DOCK_TILES = frozenset({"history", "notifications", "camera", "contacts", "calendar"})


def _speak_closed(window, text: str) -> None:
    """Write a closed-verb line so leftover chat from a prior turn is not reused."""
    chat = getattr(window, "chat", None)
    if chat is None or not text:
        return
    try:
        chat.begin_assistant()
        chat.finish_assistant(text)
    except Exception:
        # Best-effort closed-verb chat echo; UI may be mid-teardown or headless stub.
        return


def _apply_desk_speech(window, desk: tuple[str, str]) -> bool:
    kind, arg = desk
    if kind == "span":
        from arelis.ui.filament_desk import filament_set_span

        filament_set_span(window, int(arg))
        _speak_closed(window, f"Span {arg}.")
        return True
    return False


def _dock_toggle(window, key: str):
    """View-menu dock: window_docks.toggle_* if present, else window._toggle_*."""
    docks = None
    try:
        from arelis.ui import window_docks as docks
    except ImportError:
        docks = None
    name = f"toggle_{key}"
    if docks is not None:
        fn = getattr(docks, name, None)
        if callable(fn):
            return lambda show, _fn=fn: _fn(window, show)
    return getattr(window, f"_{name}")


def apply_tile(window, name: str, *, show: bool, page: str = "") -> None:
    """Show or hide a View-menu tile from the tile tool."""
    del page
    from arelis.ui.theme import active_theme

    key = (name or "").strip().lower()
    mapping = {
        "history": window.act_history,
        "notifications": window.act_notifications,
        "camera": window.act_camera,
        "contacts": window.act_contacts,
        "calendar": window.act_calendar,
    }
    if key == "chat":
        if active_theme() == "filament":
            window._filament_set_chat_open(show)
        return
    action = mapping.get(key)
    if action is None:
        return
    action.setChecked(show)
    if key in _DOCK_TILES:
        _dock_toggle(window, key)(show)


def try_tile_speech(window, text: str) -> bool:
    """View-menu tiles and desk chrome."""
    from arelis.core.desk_guide import desk_guide_text, match_desk_guide
    from arelis.core.tile_complete import match_desk_intent, match_tile_intent

    if match_desk_guide(text):
        _speak_closed(window, desk_guide_text())
        return True
    desk = match_desk_intent(text)
    if desk:
        return _apply_desk_speech(window, desk)
    hit = match_tile_intent(text)
    if not hit:
        return False
    action, name = hit
    if not name and action == "close":
        from arelis.ui.filament_desk_layout import front_tile_key

        name = front_tile_key(window)
    if not name or name == "world":
        return False
    show = action == "open"
    from arelis.ui.avatar_actions import orb_frac_for_tile, tile_is_open
    from arelis.ui.sanctuary_presence import reach_and_open, sync_sanctuary_stance

    def _finish_tile() -> None:
        apply_tile(window, name, show=show)
        if show:
            window._filament_front = name
        elif getattr(window, "_filament_front", "") == name:
            window._filament_front = ""
        sync_sanctuary_stance(window)
        verb = "Opened" if show else "Closed"
        _speak_closed(window, f"{verb} the {name} tile.")

    orb_info = orb_frac_for_tile(window, name) if show and not tile_is_open(window, name) else None
    if orb_info is not None:
        orb_tag, _fx, _fy = orb_info
        reach_and_open(window, orb_tag, _finish_tile)
        return True
    _finish_tile()
    return True
