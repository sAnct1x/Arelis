"""Filament desk controller. Same HWND as sodium; second GUI, not a hue swap.

Filament is the main theme. Sodium and night are listed as legacy themes.
One opaque desk, never ``WA_TranslucentBackground``. No second process.
Field stays paint (``filament_field``). Tiles stay tiles (``filament_tile``).
``apply_filament_desk`` and the conversation Drive strip stay on conversation.

State lives on the window (``_filament_span``, ``_filament_home``, ...).
This object reads and writes those attributes. It does not keep a second span.
"""

from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QDockWidget, QMenu

from arelis.config import merge_local_config
from arelis.ui import filament_desk_layout as _layout
from arelis.ui import filament_desk_presence as _presence
from arelis.ui.dock_surface import apply_dock_chrome
from arelis.ui.filament_desk_layout import _test_chat_rect
from arelis.ui.filament_field import (
    chrome_band_on_glass,
    clamp_filament_span,
    filament_chosen_desks,
    filament_row_desks,
    filament_span_geometry,
    filament_work_region,
    home_band_from_union,
    home_band_in_window,
)
from arelis.ui.filament_tile import play_tile_grow
from arelis.ui.glass import seal_tool_window
from arelis.ui.theme import active_theme
from arelis.ui.world_host import world_available

__all__ = [
    "FilamentDesk",
    "_of",
    "_test_chat_rect",
    "active_theme",
    "bind",
    "build_filament_menu",
    "chrome_band_on_glass",
    "clamp_filament_span",
    "filament_apply_glass",
    "filament_apply_shape",
    "filament_can_claim_desk",
    "filament_chosen_desks",
    "filament_dock_chrome",
    "filament_dress_tile",
    "filament_enter_presence",
    "filament_extra_tiles",
    "filament_fill_home_desk",
    "filament_is_spanned",
    "filament_leave_presence",
    "filament_lock_tiles",
    "filament_mount_chat",
    "filament_native_hit",
    "filament_note_face",
    "filament_on_mouse_move",
    "filament_open_reality",
    "filament_pin_home",
    "filament_place_chrome",
    "filament_place_entity",
    "filament_place_near_title",
    "filament_plate_open",
    "filament_present_tile",
    "filament_refuse_dock",
    "filament_row_desks",
    "filament_set_chat_open",
    "filament_set_chrome_peek",
    "filament_set_span",
    "filament_span_geometry",
    "filament_sync_tethers",
    "filament_tiles_clear_hub",
    "filament_toggle_span",
    "filament_unmount_chat",
    "filament_wants_click",
    "filament_weather",
    "filament_work_region",
    "home_band_from_union",
    "home_band_in_window",
    "on_filament_chat_closed",
    "on_filament_float",
    "place_filament_floats",
    "play_tile_grow",
    "popup_filament_menu",
    "release_hwnd",
    "sync_filament_face",
    "take_hwnd",
    "world_available",
]


class FilamentDesk:
    """Controller for the Filament face on an existing ArelisWindow."""

    def __init__(self, window) -> None:
        self.window = window
        self._bound = False

    def bind(self) -> None:
        """Wire title-bar span, float chips, and chat-tile close."""
        if self._bound:
            return
        w = self.window
        bar = getattr(w, "title_bar", None)
        if bar is not None:
            bar.span_requested.connect(self._filament_set_span)
        floats = getattr(w, "_filament_floats", None)
        if floats is not None:
            floats.opened.connect(self._on_filament_float)
            hovered = getattr(floats, "hovered", None)
            if hovered is not None:
                hovered.connect(self._on_filament_hover)
        tile = getattr(w, "_filament_chat_tile", None)
        if tile is not None:
            tile.closed.connect(self._on_filament_chat_closed)
        self._bound = True

    def take_hwnd(self) -> None:
        """Enter Filament on the existing HWND. Sodium chrome parks."""
        self._filament_enter_presence()

    def release_hwnd(self) -> None:
        """Leave to sodium. Seal the desk and unmount chat."""
        self._filament_leave_presence()

    def _filament_weather(self) -> str:
        w = self.window
        conv = getattr(w, "conversation", None)
        if conv is None:
            return "idle"
        if getattr(conv, "_speaking", False):
            w._filament_woken = True
            return "speak"
        if getattr(conv, "_busy", False) or getattr(w, "_turn_busy", False):
            w._filament_woken = True
            return "think"
        if conv.conversation_btn.isChecked() or conv.mic_btn.isChecked():
            w._filament_woken = True
            return "listen"
        if getattr(w, "_away_resting", False):
            w._filament_woken = False
            return "idle"
        if not getattr(w, "_filament_woken", False):
            return "idle"
        return "awake"

    def _filament_can_claim_desk(self) -> bool:
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            return False
        return str(app.platformName()) != "offscreen"

    def _filament_apply_glass(self, _on: bool) -> None:
        """Enter and leave both seal. The desk HWND is never layered.

        WA_TranslucentBackground stacked every glyph (a second history
        header, a second orbit). Opacity lives on the floating plates.
        """
        seal_tool_window(self.window)

    def _filament_pin_home(self) -> QRect | None:
        """Always the OS primary desk. Never the screen the HWND drifted onto."""
        w = self.window
        app = QApplication.instance()
        screen = app.primaryScreen() if isinstance(app, QApplication) else None
        if screen is None:
            screen = w.screen()
        if screen is None:
            return QRect(w._filament_home) if w._filament_home is not None else None
        w._filament_home = QRect(screen.availableGeometry())
        return QRect(w._filament_home)

    def _filament_set_span(self, n: int) -> None:
        w = self.window
        want = clamp_filament_span(n)
        w._filament_span = want
        w.title_bar.set_span_choice(want)
        w.config.setdefault("ui", {})["filament_span"] = want
        merge_local_config({"ui": {"filament_span": want}})
        if active_theme() == "filament":
            self._filament_place_entity()

    def _filament_place_entity(self) -> None:
        _layout.place_entity(self)

    def _filament_fill_home_desk(self, pinned: QRect) -> None:
        _layout.fill_home_desk(self, pinned)

    def _filament_is_spanned(self) -> bool:
        return _layout.is_spanned(self)

    def _filament_toggle_span(self) -> None:
        """Toggle between the chosen 1 / 2 / 3 desk span and a normal resizable window."""
        w = self.window
        scr = w.screen() or QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr is not None else QRect(0, 0, 1280, 800)
        fills_desk = (
            w.width() >= int(avail.width() * 0.92)
            and w.height() >= int(avail.height() * 0.92)
        )
        if w.isFullScreen() or w.isMaximized() or self._filament_is_spanned() or fills_desk:
            if w.isFullScreen() or w.isMaximized():
                w.showNormal()
            saved = getattr(w, "_filament_restore_geo", None)
            if (
                isinstance(saved, QRect)
                and saved.isValid()
                and saved.width() < int(avail.width() * 0.92)
            ):
                dest = QRect(saved)
            else:
                rw = max(720, int(avail.width() * 0.78))
                rh = max(540, int(avail.height() * 0.80))
                dest = QRect(
                    avail.x() + (avail.width() - rw) // 2,
                    avail.y() + (avail.height() - rh) // 2,
                    rw,
                    rh,
                )
            w.setGeometry(dest)
            self._filament_apply_shape()
            return
        w._filament_restore_geo = QRect(w.geometry())
        self._filament_place_entity()

    def _filament_apply_shape(self) -> None:
        _layout.apply_shape(self)

    def _filament_place_chrome(self) -> None:
        _layout.place_chrome(self)

    def _filament_dock_chrome(self) -> None:
        _layout.dock_chrome(self)

    def _filament_lock_tiles(self, on: bool) -> None:
        _layout.lock_tiles(self, on)

    def _filament_extra_tiles(self) -> list[tuple[object, str]]:
        return _layout.extra_tiles(self)

    @staticmethod
    def _filament_plate_open(widget) -> bool:
        return widget is not None and not widget.isHidden()

    def _filament_native_hit(self, event_type, message):
        """No HTTRANSPARENT. The desk is an opaque HWND; click-through
        ate the title bar and left holes in the field."""
        return None

    def _filament_wants_click(self, global_pos) -> bool:
        return _layout.wants_click(self, global_pos)

    def _filament_on_mouse_move(self, event) -> None:
        """Sodium used to peek chrome on hover. Filament keeps the slim bar."""
        return

    def _filament_set_chrome_peek(self, on: bool) -> None:
        w = self.window
        if active_theme() != "filament":
            return
        w._filament_chrome_peek = bool(on)
        bar = getattr(w, "chrome_bar", None)
        if bar is None:
            return
        bar.setVisible(on)
        if on:
            bar.raise_()

    def _filament_enter_presence(self) -> None:
        _presence.enter_presence(self)

    def _filament_leave_presence(self) -> None:
        _presence.leave_presence(self)

    def _leave_mark(self, phase: str) -> None:
        trace = getattr(self.window, "_theme_trace", None)
        if trace is not None:
            trace.mark(phase)

    def _filament_hide_unparked(self, parked) -> None:
        _presence.hide_unparked(self, parked)

    def _sync_filament_face(self) -> None:
        _presence.sync_filament_face(self)

    def _place_filament_floats(self, *, reshape: bool = True) -> None:
        _presence.place_filament_floats(self, reshape=reshape)

    def _filament_sync_tethers(self) -> None:
        _presence.sync_tethers(self)

    def _on_filament_float(self, name: str) -> None:
        _presence.on_filament_float(self, name)

    def _on_filament_hover(self, name: str) -> None:
        from arelis.ui.sanctuary_presence import on_node_hovered

        on_node_hovered(self.window, name)

    def _filament_open_reality(self) -> None:
        _presence.open_reality(self)

    def _filament_refuse_dock(self, dock: QDockWidget, name: str, floating: bool) -> None:
        if active_theme() != "filament" or floating or dock.isHidden():
            return
        from PySide6.QtCore import Qt

        dock.setAllowedAreas(Qt.DockWidgetArea.NoDockWidgetArea)
        dock.setFloating(True)
        apply_dock_chrome(dock, True)

    def _filament_dress_tile(self, widget, name: str) -> None:
        _layout.dress_tile(self, widget, name)

    def _filament_present_tile(self, dock: QDockWidget, name: str) -> None:
        _layout.present_tile(self, dock, name)

    def _filament_place_near_title(self, widget, name: str) -> None:
        _layout.place_near_title(self, widget, name)

    def _filament_fit_window(self, dest: QRect, widget=None) -> QRect:
        return _layout.fit_window(self, dest, widget)

    def _filament_clear_of_hub(self, dest: QRect) -> QRect:
        return _layout.clear_of_hub(self, dest)

    def _filament_tiles_clear_hub(self) -> None:
        _layout.tiles_clear_hub(self)

    def _filament_spawn_tile(self, widget, name: str, dest: QRect) -> None:
        _layout.spawn_tile(self, widget, name, dest)

    def _filament_set_chat_open(self, on: bool) -> None:
        _presence.set_chat_open(self, on)

    def _on_filament_chat_closed(self) -> None:
        if self.window._filament_chat_open:
            self._filament_set_chat_open(False)
            from arelis.ui.sanctuary_presence import react_to_panel_closed

            react_to_panel_closed(self.window, "chat")

    def _filament_mount_confirm(self, conv, tile) -> None:
        _presence.mount_confirm(conv, tile)

    def _filament_mount_attach_bar(self, conv, tile) -> None:
        _presence.mount_attach_bar(conv, tile)

    def _filament_mount_chat(self) -> None:
        _presence.mount_chat(self)

    def _filament_unmount_chat(self) -> None:
        _presence.unmount_chat(self)

    def _build_filament_menu(self) -> QMenu:
        return _presence.build_filament_menu(self)

    def _popup_filament_menu(self, global_pos) -> None:
        self._build_filament_menu().exec(global_pos)


def _of(window) -> FilamentDesk:
    for name in ("filament", "desk"):
        desk = getattr(window, name, None)
        if isinstance(desk, FilamentDesk) and desk.window is window:
            return desk
    return FilamentDesk(window)


def filament_weather(window) -> str:
    return _of(window)._filament_weather()


def filament_can_claim_desk(window) -> bool:
    return _of(window)._filament_can_claim_desk()


def filament_apply_glass(window, on: bool) -> None:
    _of(window)._filament_apply_glass(on)


def filament_pin_home(window) -> QRect | None:
    return _of(window)._filament_pin_home()


def filament_note_face(window, name: str) -> None:
    """Sodium would have popped this dock. Light the bead until the plate is up."""
    face = (name or "").strip()
    if not face:
        return
    hot = getattr(window, "_filament_hot", None)
    if not isinstance(hot, set):
        hot = set()
        window._filament_hot = hot
    hot.add(face)
    place = getattr(window, "_place_filament_floats", None)
    if callable(place):
        place(reshape=False)


def filament_set_span(window, n: int) -> None:
    _of(window)._filament_set_span(n)


def filament_place_entity(window) -> None:
    _of(window)._filament_place_entity()


def filament_fill_home_desk(window, pinned: QRect) -> None:
    _of(window)._filament_fill_home_desk(pinned)


def filament_is_spanned(window) -> bool:
    return _of(window)._filament_is_spanned()


def filament_toggle_span(window) -> None:
    _of(window)._filament_toggle_span()


def filament_apply_shape(window) -> None:
    _of(window)._filament_apply_shape()


def filament_place_chrome(window) -> None:
    _of(window)._filament_place_chrome()


def filament_dock_chrome(window) -> None:
    _of(window)._filament_dock_chrome()


def filament_lock_tiles(window, on: bool) -> None:
    _of(window)._filament_lock_tiles(on)


def filament_extra_tiles(window) -> list[tuple[object, str]]:
    return _of(window)._filament_extra_tiles()


def filament_plate_open(widget) -> bool:
    return FilamentDesk._filament_plate_open(widget)


def filament_native_hit(window, event_type, message):
    return _of(window)._filament_native_hit(event_type, message)


def filament_wants_click(window, global_pos) -> bool:
    return _of(window)._filament_wants_click(global_pos)


def filament_on_mouse_move(window, event) -> None:
    _of(window)._filament_on_mouse_move(event)


def filament_set_chrome_peek(window, on: bool) -> None:
    _of(window)._filament_set_chrome_peek(on)


def filament_enter_presence(window) -> None:
    _of(window).take_hwnd()


def filament_leave_presence(window) -> None:
    _of(window).release_hwnd()


def take_hwnd(window) -> None:
    _of(window).take_hwnd()


def release_hwnd(window) -> None:
    _of(window).release_hwnd()


def bind(window) -> None:
    _of(window).bind()


def sync_filament_face(window) -> None:
    _of(window)._sync_filament_face()


def filament_tiles_clear_hub(window) -> None:
    _of(window)._filament_tiles_clear_hub()


def place_filament_floats(window, *, reshape: bool = True) -> None:
    _of(window)._place_filament_floats(reshape=reshape)


def filament_sync_tethers(window) -> None:
    _of(window)._filament_sync_tethers()


def on_filament_float(window, name: str) -> None:
    _of(window)._on_filament_float(name)


def filament_open_reality(window) -> None:
    _of(window)._filament_open_reality()


def filament_refuse_dock(window, dock: QDockWidget, name: str, floating: bool) -> None:
    _of(window)._filament_refuse_dock(dock, name, floating)


def filament_dress_tile(window, widget, name: str) -> None:
    _of(window)._filament_dress_tile(widget, name)


def filament_present_tile(window, dock: QDockWidget, name: str) -> None:
    _of(window)._filament_present_tile(dock, name)


def filament_place_near_title(window, widget, name: str) -> None:
    _of(window)._filament_place_near_title(widget, name)


def filament_set_chat_open(window, on: bool) -> None:
    _of(window)._filament_set_chat_open(on)


def on_filament_chat_closed(window) -> None:
    _of(window)._on_filament_chat_closed()


def filament_mount_chat(window) -> None:
    _of(window)._filament_mount_chat()


def filament_unmount_chat(window) -> None:
    _of(window)._filament_unmount_chat()


def build_filament_menu(window) -> QMenu:
    return _of(window)._build_filament_menu()


def popup_filament_menu(window, global_pos) -> None:
    _of(window)._popup_filament_menu(global_pos)
