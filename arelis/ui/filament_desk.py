"""Filament desk controller. Same HWND as sodium; second GUI, not a hue swap.

Filament is the main theme. Sodium and night are listed as legacy themes.
One opaque desk, never ``WA_TranslucentBackground``. No second process.
Field stays paint (``filament_field``). Tiles stay tiles (``filament_tile``).
``apply_filament_desk`` and the conversation Drive strip stay on conversation.

State lives on the window (``_filament_span``, ``_filament_home``, …).
This object reads and writes those attributes. It does not keep a second span.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QApplication, QDockWidget, QMenu

from arelis.config import merge_local_config
from arelis.ui.dock_surface import apply_dock_chrome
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
from arelis.ui.filament_tile import (
    DEFAULT_OPACITY,
    DEFAULT_SIZES,
    apply_tile_opacity,
    apply_tile_size,
    bind_tile_opacity,
    bind_tile_size,
    flush_tile_geom,
    origin_on_a_desk,
    play_tile_grow,
)
from arelis.ui.glass import seal_tool_window
from arelis.ui.hands_host import apply_hands_face, on_hands_chip
from arelis.ui.theme import active_theme
from arelis.ui.window_resize import place_frameless_rect
from arelis.ui.world_host import world_available


class FilamentDesk:
    """Controller for the Filament face on an existing ArelisWindow."""

    def __init__(self, window) -> None:
        self.window = window
        self._bound = False

    def bind(self) -> None:
        """Wire title-bar span, float chips, Hands, and chat-tile close."""
        if self._bound:
            return
        w = self.window
        bar = getattr(w, "title_bar", None)
        if bar is not None:
            bar.span_requested.connect(self._filament_set_span)
        floats = getattr(w, "_filament_floats", None)
        if floats is not None:
            floats.opened.connect(self._on_filament_float)
            floats.hands_toggled.connect(self._on_hands_toggled)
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

    def _on_hands_toggled(self, on: bool) -> None:
        on_hands_chip(self.window, on)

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
        if app is None:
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
        screen = app.primaryScreen() if app is not None else None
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
        """Grow or shrink to the chosen 1 / 2 / 3 desks."""
        w = self.window
        if not self._filament_can_claim_desk():
            w.title_bar.set_span_choice(w._filament_span)
            return
        home = self._filament_pin_home()
        union, pinned, count = filament_span_geometry(w, w._filament_span, home)
        have = len(filament_row_desks(w, pinned)[0])
        w.title_bar.set_span_choice(w._filament_span)
        w.title_bar.set_span_available(have)
        if pinned is None:
            return
        # Place during __init__ used to take the app down. The HWND is real
        # after show; showEvent already re-places.
        if not w.isVisible() or w.windowHandle() is None:
            self._filament_apply_shape()
            return
        if count <= 1:
            self._filament_fill_home_desk(pinned)
        else:
            placed = place_frameless_rect(w, union)
            if not home_band_in_window(w, pinned).isValid():
                placed = place_frameless_rect(w, union) or placed
            # HWND on the union with a stale Qt cache still counts. Snapping
            # home here is how a working 3-span got thrown away.
            if not placed and not home_band_in_window(w, pinned).isValid():
                self._filament_fill_home_desk(pinned)
        self._filament_apply_shape()
        empty = getattr(getattr(w, "chat", None), "empty", None)
        layout_idle = getattr(empty, "_layout_idle", None)
        if callable(layout_idle):
            layout_idle()
        w.title_bar.sync_window_state(w)
        # dirty_rect is the old band. New desk glass has to void-fill once.
        w.update()

    def _filament_fill_home_desk(self, pinned: QRect) -> None:
        """Sit on the primary work area. showMaximized follows the HWND to the wrong desk."""
        if pinned is None or not pinned.isValid():
            return
        place_frameless_rect(self.window, pinned)

    def _filament_is_spanned(self) -> bool:
        w = self.window
        if w._filament_span >= 2:
            home = self._filament_pin_home()
            if home is None:
                return True
            return w.width() >= int(home.width() * 1.2)
        home = self._filament_pin_home()
        if home is None:
            return bool(w.isMaximized() or w.isFullScreen())
        geo = w.geometry()
        return (
            abs(geo.x() - home.x()) <= 16
            and abs(geo.width() - home.width()) <= 24
            and abs(geo.height() - home.height()) <= 24
        )

    def _filament_toggle_span(self) -> None:
        """Maximize snaps back to the chosen 1 / 2 / 3. It does not cycle
        desks and it does not fullscreen, F11 follows the HWND left."""
        w = self.window
        if w.isFullScreen() or w.isMaximized():
            w.showNormal()
        self._filament_place_entity()

    def _filament_apply_shape(self) -> None:
        w = self.window
        w.clearMask()
        w._filament_home_band = None
        if not self._filament_can_claim_desk():
            w._filament.set_span(w._filament_span)
            self._filament_place_chrome()
            return
        home = self._filament_pin_home()
        union, pinned, desks = filament_chosen_desks(w, w._filament_span, home)
        count = len(desks)
        work = filament_work_region(union, desks)
        if not work.isEmpty() and count >= 2:
            w.setMask(work)
        band = home_band_from_union(union, pinned)
        if not band.isValid() or band.width() < 280:
            band = home_band_in_window(w, pinned)
        win_w = max(1, int(w.width()))
        if band.isValid() and band.width() >= 280:
            desk_left = int(band.x())
            desk_w = int(band.width())
        else:
            desk_left = 0
            desk_w = win_w
        w._filament.set_span(
            max(1, count),
            desk_left=float(desk_left),
            desk_width=float(desk_w),
        )
        # Across 2 or 3 desks she stands on the home desk, inside the mask, not at the
        # far edge of the union (another desk, or cut by the mask on uneven desks).
        w._filament_home_band = QRect(band) if count >= 2 and band.width() >= 280 else None
        stage = getattr(w, "persona_stage", None)
        if stage is not None:
            stage.follow()
        self._filament_place_chrome()

    def _filament_place_chrome(self) -> None:
        """Slim 1/2/3 bar sits on the primary overlap, above the field."""
        w = self.window
        bar = w.title_bar
        bar.set_slim(True)
        home = self._filament_pin_home()
        union, pinned, _count = filament_span_geometry(w, w._filament_span, home)
        glass = QRect(0, 0, max(1, int(w.width())), max(32, int(w.height())))
        band = chrome_band_on_glass(union, pinned, glass)
        if bar.parent() is not w:
            bar.setParent(w)
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar.set_home_band(0, 0, 0)
        bar.setGeometry(band)
        bar.show()
        bar.raise_()
        w.chrome_bar.hide()
        w.readiness_strip.hide()

    def _filament_dock_chrome(self) -> None:
        w = self.window
        bar = w.title_bar
        stack = getattr(w, "_chrome_stack", None)
        bar.set_home_band(0, 0, 0)
        if stack is not None and bar.parent() is not stack:
            lay = stack.layout()
            if lay is not None:
                lay.insertWidget(0, bar)
        bar.set_slim(False)
        w.chrome_bar.show()

    def _filament_lock_tiles(self, on: bool) -> None:
        w = self.window
        docks = {
            "history": w.history_dock,
            "camera": w.camera_dock,
        }
        sides = (
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
        )
        if on:
            if w._filament_dock_areas is None:
                w._filament_dock_areas = {name: dock.allowedAreas() for name, dock in docks.items()}
            for name, dock in docks.items():
                dock.setAllowedAreas(Qt.DockWidgetArea.NoDockWidgetArea)
                bind_tile_opacity(dock, name, w._filament_opacity)
                bind_tile_size(dock, name, w._filament_tile_sizes, w._filament_tile_pos)
                if not getattr(dock, "_filament_afloat_bound", False):
                    dock._filament_afloat_bound = True
                    dock.topLevelChanged.connect(
                        lambda floating, d=dock, n=name: self._filament_refuse_dock(d, n, floating)
                    )
            for widget, name in self._filament_extra_tiles():
                bind_tile_opacity(widget, name, w._filament_opacity)
                bind_tile_size(widget, name, w._filament_tile_sizes, w._filament_tile_pos)
        else:
            parked = w._filament_dock_areas or {}
            w._filament_dock_areas = None
            for name, dock in docks.items():
                dock.setAllowedAreas(parked.get(name, sides))
                apply_tile_opacity(dock, 1.0)
            for widget, _name in self._filament_extra_tiles():
                apply_tile_opacity(widget, 1.0)
            w.calendar_window.setMinimumSize(720, 520)
            # The tile cap is Filament's; Night's calendar takes any size again.
            w.calendar_window.setMaximumSize(16777215, 16777215)

    def _filament_extra_tiles(self) -> list[tuple[object, str]]:
        w = self.window
        extras: list[tuple[object, str]] = [
            (w._filament_chat_tile, "chat"),
            (w.calendar_window, "days"),
            (w.notify_inbox, "notify"),
            (w.contacts_inbox, "contacts"),
        ]
        world = getattr(w, "world_window", None)
        if world is not None:
            extras.append((world, "reality"))
        return extras

    @staticmethod
    def _filament_plate_open(widget) -> bool:
        return widget is not None and not widget.isHidden()

    def _filament_native_hit(self, event_type, message):
        """No HTTRANSPARENT. The desk is an opaque HWND; click-through
        ate the title bar and left holes in the field."""
        return None

    def _filament_wants_click(self, global_pos) -> bool:
        w = self.window
        local = w.mapFromGlobal(global_pos)
        bar = getattr(w, "chrome_bar", None)
        if (
            w._filament_chrome_peek
            and bar is not None
            and bar.isVisible()
            and bar.geometry().contains(local)
        ):
            return True
        if w._filament.hit_band(w.rect()).contains(local):
            return True
        if w._filament.prompt_rect(w.rect()).contains(local):
            return True
        floats = getattr(w, "_filament_floats", None)
        if floats is not None:
            hits = list(floats.chips().values())
            hits.extend(getattr(floats, "_beads", {}).values())
            for btn in hits:
                if not btn.isVisible():
                    continue
                top = QRect(btn.mapTo(w, QPoint(0, 0)), btn.size())
                if top.contains(local):
                    return True
        return False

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
        w = self.window
        if w._filament_parked is not None:
            return
        w.act_fullscreen.setEnabled(False)
        # Capture before showNormal. After it, both flags are false and
        # leave would restore a normal window the user never asked for.
        was_full = w.isFullScreen()
        was_max = w.isMaximized()
        parked_geo = QByteArray(w.saveGeometry())
        if was_full or was_max:
            w.showNormal()
        w._filament_woken = False
        w._filament_home = None
        self._filament_pin_home()
        w.title_bar.set_span_choice(w._filament_span)
        world = getattr(w, "world_window", None)
        w._filament_parked = {
            "geometry": parked_geo,
            "maximized": was_max,
            "fullscreen": was_full,
            "docks": {
                "history": not w.history_dock.isHidden(),
                "camera": not w.camera_dock.isHidden(),
                "notify": not w.notify_inbox.isHidden(),
                "contacts": not w.contacts_inbox.isHidden(),
                "calendar": not w.calendar_window.isHidden(),
                "world": world is not None and not world.isHidden(),
            },
        }
        w._filament_hiding = True
        try:
            w.title_bar.set_slim(True)
            w.readiness_strip.hide()
            w.history_dock.hide()
            w.camera_dock.hide()
            w.notify_inbox.hide()
            w.contacts_inbox.hide()
            w.calendar_window.hide()
            if world is not None:
                world.hide()
        finally:
            w._filament_hiding = False
        self._filament_apply_glass(True)
        self._filament_lock_tiles(True)
        self._filament_place_entity()
        # She is the hub at the bottom left, part of the scene, not a tile.
        from arelis.ui.persona_stage import seat_persona

        seat_persona(w)
        # Load sequence: she is up first, then the ring grows out of her hub.
        panel = w.persona_panel
        w._filament.begin_ring_growth(lambda p=panel: not p.scene_pending())
        apply = getattr(w.conversation, "apply_filament_desk", None)
        if callable(apply):
            apply(True, chat_open=False)
        w._sync_panel_margins()
        w._sync_view_checks()
        from arelis.ui.idle_host import sync_idle_mode

        sync_idle_mode(w)
        self._place_filament_floats()
        self._filament_apply_shape()
        w._flush_glass_surface()
        w.update()

    def _filament_leave_presence(self) -> None:
        w = self.window
        w.act_fullscreen.setEnabled(True)
        parked = w._filament_parked
        w._filament_parked = None
        w._filament_home = None
        w._filament_chrome_peek = False
        self._filament_set_chat_open(False)
        mark = self._leave_mark
        # Tiles the parked layout does not keep go first. Unlocking a visible
        # tile restates its opacity (a native layered-window change) and the
        # calendar's minimum size (a resize and a relayout of its whole tree),
        # all for a window hidden a few lines later.
        self._filament_hide_unparked(parked)
        mark("leave_hide")
        self._filament_lock_tiles(False)
        mark("leave_unlock")
        self._filament_apply_glass(False)
        w.clearMask()
        self._filament_dock_chrome()
        w.readiness_strip.show()
        apply = getattr(w.conversation, "apply_filament_desk", None)
        if callable(apply):
            apply(False)
        mark("leave_chrome")
        if parked is None:
            w._sync_panel_margins()
            from arelis.ui.idle_host import sync_idle_mode

            sync_idle_mode(w)
            return
        docks = parked.get("docks") or {}
        w._filament_hiding = True
        try:
            w.history_dock.setVisible(bool(docks.get("history")))
            w.camera_dock.setVisible(bool(docks.get("camera")))
            if docks.get("notify"):
                w.notify_inbox.show()
            else:
                w.notify_inbox.hide()
            if docks.get("contacts"):
                w.contacts_inbox.show()
            else:
                w.contacts_inbox.hide()
            if docks.get("calendar"):
                w.calendar_window.show()
            else:
                w.calendar_window.hide()
            world = getattr(w, "world_window", None)
            if world is not None:
                if docks.get("world"):
                    world.show()
                else:
                    world.hide()
        finally:
            w._filament_hiding = False
        mark("leave_docks")
        if self._filament_can_claim_desk():
            geo = parked.get("geometry")
            if parked.get("fullscreen"):
                w.showFullScreen()
            elif parked.get("maximized"):
                w.showMaximized()
            else:
                w.showNormal()
                if geo:
                    w.restoreGeometry(geo)
        mark("leave_geometry")
        w._sync_panel_margins()
        w._sync_view_checks()
        from arelis.ui.idle_host import sync_idle_mode

        sync_idle_mode(w)
        w._apply_round_mask()
        w.update()
        mark("leave_mask")

    def _leave_mark(self, phase: str) -> None:
        trace = getattr(self.window, "_theme_trace", None)
        if trace is not None:
            trace.mark(phase)

    def _filament_hide_unparked(self, parked) -> None:
        if parked is None:
            return
        w = self.window
        docks = parked.get("docks") or {}
        tiles = {
            "history": w.history_dock,
            "camera": w.camera_dock,
            "notify": w.notify_inbox,
            "contacts": w.contacts_inbox,
            "calendar": w.calendar_window,
            "world": getattr(w, "world_window", None),
        }
        w._filament_hiding = True
        try:
            for name, tile in tiles.items():
                if tile is not None and not docks.get(name) and not tile.isHidden():
                    tile.hide()
        finally:
            w._filament_hiding = False

    def _sync_filament_face(self) -> None:
        w = self.window
        on = active_theme() == "filament"
        floats = getattr(w, "_filament_floats", None)
        if floats is None:
            return
        if on:
            self.take_hwnd()
            floats.setVisible(True)
            self._place_filament_floats()
            apply_hands_face(w)
        else:
            floats.setVisible(False)
            self.release_hwnd()
            apply_hands_face(w)
        empty = getattr(getattr(w, "chat", None), "empty", None)
        if empty is not None and hasattr(empty, "apply_theme_face"):
            empty.apply_theme_face()

    def _place_filament_floats(self, *, reshape: bool = True) -> None:
        w = self.window
        floats = getattr(w, "_filament_floats", None)
        if floats is None or active_theme() != "filament":
            return
        history = getattr(w, "history_dock", None)
        cal = getattr(w, "calendar_window", None)
        camera = getattr(w, "camera_dock", None)
        notify = getattr(w, "notify_inbox", None)
        contacts = getattr(w, "contacts_inbox", None)
        world = getattr(w, "world_window", None)
        floats.skip("reality", not world_available())
        hidden = set()
        if not world_available():
            hidden.add("reality")
        w._filament.set_hidden_faces(hidden)
        floats.set_open("history", self._filament_plate_open(history))
        floats.set_open("days", self._filament_plate_open(cal))
        floats.set_open("camera", self._filament_plate_open(camera))
        floats.set_open("notify", self._filament_plate_open(notify))
        floats.set_open("contacts", self._filament_plate_open(contacts))
        floats.set_open("reality", self._filament_plate_open(world))
        floats.set_open("chat", bool(w._filament_chat_open))
        live: set[str] = set()
        unread = 0
        center = getattr(w, "notify_center", None)
        if center is not None:
            unread = int(center.unread_count())
        if unread > 0 and not self._filament_plate_open(notify):
            live.add("notify")
        hot = getattr(w, "_filament_hot", None)
        if isinstance(hot, set) and hot:
            plates = {
                "history": history,
                "days": cal,
                "camera": camera,
                "notify": notify,
                "contacts": contacts,
                "reality": world,
                "chat": getattr(w, "_filament_chat_tile", None),
            }
            for name in list(hot):
                if self._filament_plate_open(plates.get(name)):
                    hot.discard(name)
                else:
                    live.add(name)
        w._filament.set_live_faces(live)
        w._filament.set_load("camera" if self._filament_plate_open(camera) else "")
        floats.place(w.rect())
        self._filament_sync_tethers()
        if reshape:
            self._filament_apply_shape()

    def _filament_sync_tethers(self) -> None:
        w = self.window
        tiles = {
            "history": getattr(w, "history_dock", None),
            "days": getattr(w, "calendar_window", None),
            "camera": getattr(w, "camera_dock", None),
            "notify": getattr(w, "notify_inbox", None),
            "contacts": getattr(w, "contacts_inbox", None),
            "reality": getattr(w, "world_window", None),
            "chat": getattr(w, "_filament_chat_tile", None),
        }
        open_faces = {
            name for name, widget in tiles.items() if widget is not None and not widget.isHidden()
        }
        w._filament.set_open_faces(open_faces)
        for name, widget in tiles.items():
            if widget is None or widget.isHidden():
                w._filament.bind_tether(name, None)
                continue
            geo = widget.frameGeometry()
            local = QRect(w.mapFromGlobal(geo.topLeft()), geo.size())
            w._filament.bind_tether(name, w._filament.spawn_origin(name, local, w.rect()))

    def _on_filament_float(self, name: str) -> None:
        w = self.window
        if name == "chat":
            self._filament_set_chat_open(not w._filament_chat_open)
            return
        if name == "history":
            w.act_history.trigger()
        elif name == "days":
            w.act_calendar.trigger()
        elif name == "camera":
            w.act_camera.trigger()
        elif name == "notify":
            w.act_notifications.trigger()
        elif name == "contacts":
            w.act_contacts.trigger()
        elif name == "reality":
            self._filament_open_reality()

    def _filament_open_reality(self) -> None:
        """The particle is the door. Orbit still cannot open the plate."""
        w = self.window
        if not world_available():
            from arelis.ui.world_host import toggle_world

            toggle_world(w, True)
            return
        if self._filament_plate_open(getattr(w, "world_window", None)):
            from arelis.ui.world_host import toggle_world

            toggle_world(w, False)
            return
        from arelis.ui.world_host import toggle_world

        toggle_world(w, True, force=True)

    def _filament_refuse_dock(self, dock: QDockWidget, name: str, floating: bool) -> None:
        if active_theme() != "filament" or floating or dock.isHidden():
            return
        dock.setAllowedAreas(Qt.DockWidgetArea.NoDockWidgetArea)
        dock.setFloating(True)
        apply_dock_chrome(dock, True)

    def _filament_dress_tile(self, widget, name: str) -> None:
        w = self.window
        w._filament_woken = True
        widget.setMinimumSize(240, 180)
        if widget.windowOpacity() > 0.0:  # held unseen until its grow (hold_unseen_until_grow)
            if name == "reality":
                widget.setWindowOpacity(1.0)
            else:
                apply_tile_opacity(widget, w._filament_opacity.get(name, DEFAULT_OPACITY))
        if name != "reality":
            bind_tile_opacity(widget, name, w._filament_opacity)
        apply_tile_size(widget, name, w._filament_tile_sizes)
        bind_tile_size(widget, name, w._filament_tile_sizes, w._filament_tile_pos)

    def _filament_present_tile(self, dock: QDockWidget, name: str) -> None:
        if active_theme() != "filament" or dock.isHidden():
            return
        from arelis.ui.hands_desk import remember_front

        remember_front(self.window, name)
        # Re-floating hides the dock for a moment, and that hide flushed its unplaced
        # geometry over the saved size and spot. Nothing is the user's until it is placed.
        dock._filament_growing = True
        try:
            dock.setAllowedAreas(Qt.DockWidgetArea.NoDockWidgetArea)
            dock.setFloating(True)
            apply_dock_chrome(dock, True)
            self._filament_dress_tile(dock, name)
        finally:
            dock._filament_growing = False
        self._filament_place_near_title(dock, name)

    def _filament_place_near_title(self, widget, name: str) -> None:
        w = self.window
        p = w._filament.title_point(name, w.rect())
        origin = w.mapToGlobal(QPoint(int(p.x()) + 12, int(p.y()) + 24))
        size = w._filament_tile_sizes.get(name) or DEFAULT_SIZES.get(name, (320, 280))
        parked = w._filament_tile_pos.get(name)
        test_rect = _test_chat_rect(w) if name == "chat" else None
        if active_theme() == "filament" and test_rect is not None:
            self._filament_spawn_tile(widget, name, test_rect)
            return
        if active_theme() == "filament":
            if parked is not None and origin_on_a_desk(parked[0], parked[1], size[0], size[1]):
                # The user's own spot and size, as they left it: on a desk is all it needs,
                # even outside the main window or over her. Fitting it back into the window
                # is what made the chat reopen small and pulled tiles back inside.
                dest = QRect(int(parked[0]), int(parked[1]), int(size[0]), int(size[1]))
            else:
                fresh = QRect(origin, QSize(int(size[0]), int(size[1])))
                dest = self._filament_clear_of_hub(self._filament_fit_window(fresh, widget))
            self._filament_spawn_tile(widget, name, dest)
            return
        widget.move(origin)
        widget.show()
        widget.raise_()

    def _filament_fit_window(self, dest: QRect, widget=None) -> QRect:
        """A spot we pick stays inside the window, under the title bar.

        At 1100x800 the title point sat low, so the chat tile hung past the
        window bottom (or, with a tall saved size, over the title bar and off
        the top) and read as clipped.
        """
        w = self.window
        frame = QRect(w.mapToGlobal(QPoint(0, 0)), w.size())
        bar = getattr(w, "title_bar", None)
        top = frame.top()
        if bar is not None and bar.isVisible():
            # The real strip: the slim bar sits on the glass wherever the
            # chrome band put it, so its height alone undercounts it.
            strip = QRect(bar.mapToGlobal(QPoint(0, 0)), bar.size())
            top = max(top, strip.bottom() + 1)
        if widget is not None and widget.isVisible():
            # A framed tile's border sits above its geometry: keep that off the strip too.
            top += max(0, widget.geometry().top() - widget.frameGeometry().top())
        fit = QRect(dest)
        fit.setHeight(min(fit.height(), max(180, frame.bottom() - top + 1)))
        if fit.bottom() > frame.bottom():
            fit.moveBottom(frame.bottom())
        if fit.top() < top:
            fit.moveTop(top)
        return fit

    def _filament_clear_of_hub(self, dest: QRect) -> QRect:
        """A tile we place never lands on her figure: it settles in the space to her left.

        A spot the user chose is theirs.
        """
        w = self.window
        stage = getattr(w, "persona_stage", None)
        if stage is None or stage.isHidden() or stage.parentWidget() is None:
            return dest
        zone = stage.zone()
        hub = QRect(stage.parentWidget().mapToGlobal(zone.topLeft()), zone.size())
        if not dest.intersects(hub):
            return dest
        moved = QRect(dest)
        moved.moveRight(hub.left() - 13)
        home = self._filament_pin_home()
        if home is not None and moved.left() < home.left():
            # No room beside her: keep to the desk's left edge.
            moved.moveLeft(home.left())
        return moved

    def _filament_tiles_clear_hub(self) -> None:
        """Her hub moved (the window shrank): open tiles that now sit on it step aside.

        Floating tiles are top-level, so a smaller window slid her hub under the
        chat tile. The nudge is ours, so it is not saved as the user's spot.
        """
        w = self.window
        if active_theme() != "filament":
            return
        for widget in (
            getattr(w, "_filament_chat_tile", None),
            getattr(w, "history_dock", None),
            getattr(w, "calendar_window", None),
            getattr(w, "camera_dock", None),
            getattr(w, "notify_inbox", None),
            getattr(w, "contacts_inbox", None),
            getattr(w, "world_window", None),
        ):
            if widget is None or not widget.isVisible():
                continue
            if getattr(widget, "_filament_growing", False):
                continue
            if hasattr(widget, "isFloating") and not widget.isFloating():
                continue
            geo = QRect(widget.geometry())
            filt = getattr(widget, "_filament_size_filter", None)
            if filt is not None and filt._name in w._filament_tile_pos:
                continue  # the user moved or sized it: their spot, not ours to nudge
            dest = self._filament_clear_of_hub(geo)
            if dest != geo:
                widget._filament_placed_geo = QRect(dest)
                widget.setGeometry(dest)

    def _filament_spawn_tile(self, widget, name: str, dest: QRect) -> None:
        """Every Filament tile opens here: it grows out of its own node on the tree (its
        bead), not out of the plate's edge nearest her, which read as a random spot."""
        w = self.window
        local = QRect(w.mapFromGlobal(dest.topLeft()), dest.size())
        seed = w._filament.spawn_origin(name, local, w.rect())
        w._filament.bind_tether(name, seed)
        node = w._filament.bead_point(name, w.rect())
        start = w.mapToGlobal(QPoint(int(node.x()), int(node.y())))
        from arelis.ui.persona_face.panel import alog

        alog("tile spawn", name=name, origin=f"{int(node.x())},{int(node.y())}")
        play_tile_grow(
            widget,
            start,
            dest,
            opacity=1.0 if name == "reality" else w._filament_opacity.get(name, DEFAULT_OPACITY),
        )
        self._place_filament_floats()

    def _filament_set_chat_open(self, on: bool) -> None:
        w = self.window
        want = bool(on)
        if want == w._filament_chat_open and (
            want is False or w.conversation.chat.parent() is w._filament_chat_tile.body
        ):
            if want:
                w._filament_chat_tile.show()
                w._filament_chat_tile.raise_()
            self._place_filament_floats()
            return
        if want:
            self._filament_mount_chat()
            w._filament_chat_open = True
            w._filament_front = "chat"
            self._filament_dress_tile(w._filament_chat_tile, "chat")
            self._filament_place_near_title(w._filament_chat_tile, "chat")
        else:
            if active_theme() == "filament":
                flush_tile_geom(w._filament_chat_tile)
            self._filament_unmount_chat()
            w._filament_chat_open = False
            w._filament_chat_tile.hide()
        apply = getattr(w.conversation, "apply_filament_desk", None)
        if callable(apply) and active_theme() == "filament":
            apply(True, chat_open=want)
        self._place_filament_floats()

    def _on_filament_chat_closed(self) -> None:
        if self.window._filament_chat_open:
            self._filament_set_chat_open(False)

    def _filament_mount_confirm(self, conv, tile) -> None:
        """The Allow card lives on the conversation panel; put it on the chat tile.

        Mount used to move only the transcript and the composer, so even a
        shown card stayed on the hidden desk face and never appeared in Filament.
        """
        if conv.confirm.parent() is tile.body:
            return
        lay = conv.layout()
        if lay is not None:
            lay.removeWidget(conv.confirm)
        idx = tile.body_layout.indexOf(conv._composer)
        if idx < 0:
            tile.body_layout.addWidget(conv.confirm)
        else:
            tile.body_layout.insertWidget(idx, conv.confirm)

    def _filament_mount_attach_bar(self, conv, tile) -> None:
        """Keep the attachment preview rail right above the composer on the chat tile."""
        if conv.attach_bar.parent() is tile.body:
            conv.attach_bar.setVisible(conv.attach_bar.count() > 0)
            return
        lay = conv.layout()
        if lay is not None:
            lay.removeWidget(conv.attach_bar)
        idx = tile.body_layout.indexOf(conv._composer)
        if idx < 0:
            tile.body_layout.addWidget(conv.attach_bar)
        else:
            tile.body_layout.insertWidget(idx, conv.attach_bar)
        conv.attach_bar.setVisible(conv.attach_bar.count() > 0)

    def _filament_mount_chat(self) -> None:
        w = self.window
        conv = w.conversation
        tile = w._filament_chat_tile
        if conv.chat.parent() is tile.body:
            self._filament_mount_confirm(conv, tile)
            self._filament_mount_attach_bar(conv, tile)
            return
        lay = conv.layout()
        if lay is not None:
            lay.removeWidget(conv.chat)
            lay.removeWidget(conv._composer)
        tile.body_layout.addWidget(conv.chat, stretch=1)
        tile.body_layout.addWidget(conv._composer)
        self._filament_mount_confirm(conv, tile)
        self._filament_mount_attach_bar(conv, tile)
        conv.chat.setMinimumWidth(0)
        conv._composer.setMinimumWidth(0)
        conv.chat.set_view_parked(False)
        conv.chat.show()
        empty = getattr(conv.chat, "empty", None)
        if empty is not None:
            empty.hide()
        if conv.chat.has_messages:
            conv.chat.view.show()
        else:
            conv.chat.view.hide()
        conv._place_composer(False)
        conv._composer.show()
        apply_tile_size(tile, "chat", w._filament_tile_sizes)

    def _filament_unmount_chat(self) -> None:
        w = self.window
        conv = w.conversation
        tile = w._filament_chat_tile
        if conv.chat.parent() is not tile.body:
            return
        tile.body_layout.removeWidget(conv.chat)
        tile.body_layout.removeWidget(conv.confirm)
        tile.body_layout.removeWidget(conv.attach_bar)
        tile.body_layout.removeWidget(conv._composer)
        lay = conv.layout()
        if lay is not None:
            lay.insertWidget(0, conv.chat, stretch=1)
            lay.insertWidget(1, conv.confirm)
            lay.insertWidget(2, conv.attach_bar)
            lay.addWidget(conv._composer)
        conv.chat.set_view_parked(True)
        conv.chat.hide()
        conv.attach_bar.hide()
        conv._composer.hide()

    def _build_filament_menu(self) -> QMenu:
        """Leave hatch when chrome is gone. Themes first so sodium is one click."""
        w = self.window
        w._sync_view_checks()
        menu = QMenu(w)
        menu.setObjectName("FilamentMenu")
        from arelis.i18n import tr

        themes = QMenu(tr("themes"), menu)
        menu.addMenu(themes)
        for act in w._theme_actions.values():
            themes.addAction(act)
        # The same actions as the View menu, which Filament has no bar for.
        language = QMenu(tr("Language"), menu)
        menu.addMenu(language)
        for act in w._lang_actions.values():
            language.addAction(act)
        menu.addSeparator()
        settings = menu.addAction("settings")
        from arelis.ui.settings_host import open_settings

        settings.triggered.connect(lambda: open_settings(w))
        chat = menu.addAction("chat")
        chat.setCheckable(True)
        chat.setChecked(bool(w._filament_chat_open))
        chat.triggered.connect(lambda c=False: self._filament_set_chat_open(bool(c)))
        desks = QMenu("desks", menu)
        menu.addMenu(desks)
        have = len(filament_row_desks(w, w._filament_home)[0])
        for n, label in ((1, "1 monitor"), (2, "2 monitors"), (3, "3 monitors")):
            act = desks.addAction(label)
            act.setCheckable(True)
            act.setChecked(w._filament_span == n)
            act.setEnabled(n <= max(1, have))
            act.triggered.connect(lambda _c=False, k=n: self._filament_set_span(k))
        menu.addSeparator()
        menu.addAction(w.act_history)
        menu.addAction(w.act_notifications)
        menu.addAction(w.act_camera)
        menu.addAction(w.act_contacts)
        menu.addAction(w.act_calendar)
        menu.addAction(w.act_sentinels)
        if world_available():
            menu.addAction(w.act_world)
        menu.addSeparator()
        menu.addAction(w.act_always_on_top)
        menu.addAction(w.act_shortcuts)
        return menu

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


def _test_chat_rect(w) -> QRect | None:
    """ARELIS_TEST_CHAT_RECT, for a tester to open the chat tile at a known spot: "x,y,w,h" in
    window px, or "tree" for a tile over the orbit tree (the chat-cover fade). Global rect."""
    raw = os.environ.get("ARELIS_TEST_CHAT_RECT", "").strip().lower()
    if not raw:
        return None
    if raw == "tree":
        cx, cy, rx, ry = w._filament.ellipse(w.rect(), settled=True)
        local = QRect(int(cx - rx), int(cy - ry), int(rx * 2), int(ry * 2.6))
    else:
        try:
            x, y, cw, ch = (int(v) for v in raw.split(","))
        except ValueError:
            return None
        local = QRect(x, y, cw, ch)
    return QRect(w.mapToGlobal(local.topLeft()), local.size())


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
