"""Presence transitions, float sync, chat mounting, and menu for FilamentDesk."""

from __future__ import annotations

import sys
from typing import Any

from PySide6.QtCore import QByteArray, QRect, Qt
from PySide6.QtWidgets import QMenu

from arelis.ui.filament_field import filament_row_desks
from arelis.ui.filament_tile import apply_tile_size, flush_tile_geom
from arelis.ui.theme import active_theme
from arelis.ui.world_host import world_available

_DESK_DEFAULTS = {
    "active_theme": active_theme,
    "filament_row_desks": filament_row_desks,
    "world_available": world_available,
}


def _desk_attr(name: str, default: Any) -> Any:
    if default is not _DESK_DEFAULTS.get(name):
        return default
    mod = sys.modules.get("arelis.ui.filament_desk")
    return getattr(mod, name, default) if mod is not None else default


def enter_presence(desk: Any) -> None:
    w = desk.window
    if w._filament_parked is not None:
        return
    w.act_fullscreen.setEnabled(False)
    # Capture before showNormal. After it, both flags are false and
    # leave would restore a normal window the user never asked for.
    was_full = w.isFullScreen()
    was_max = w.isMaximized()
    parked_geo = QByteArray(w.saveGeometry())
    if was_full or was_max:
        if w.isVisible():
            w.showNormal()
        else:
            w.setWindowState(
                w.windowState()
                & ~(Qt.WindowState.WindowFullScreen | Qt.WindowState.WindowMaximized)
            )
    w._filament_woken = False
    w._filament_home = None
    desk._filament_pin_home()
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
    desk._filament_apply_glass(True)
    desk._filament_lock_tiles(True)
    desk._filament_place_entity()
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
    desk._place_filament_floats()
    desk._filament_apply_shape()
    from arelis.ui.sanctuary_presence import ensure_sanctuary_pulse, sync_sanctuary_stance

    sync_sanctuary_stance(w)
    ensure_sanctuary_pulse(w)
    w._flush_glass_surface()
    w.update()


def leave_presence(desk: Any) -> None:
    w = desk.window
    w.act_fullscreen.setEnabled(True)
    parked = w._filament_parked
    w._filament_parked = None
    w._filament_home = None
    w._filament_chrome_peek = False
    desk._filament_set_chat_open(False)
    mark = desk._leave_mark
    # Tiles the parked layout does not keep go first. Unlocking a visible
    # tile restates its opacity (a native layered-window change) and the
    # calendar's minimum size (a resize and a relayout of its whole tree),
    # all for a window hidden a few lines later.
    hide_unparked(desk, parked)
    mark("leave_hide")
    desk._filament_lock_tiles(False)
    mark("leave_unlock")
    desk._filament_apply_glass(False)
    w.clearMask()
    desk._filament_dock_chrome()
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
        for attr, key in (
            ("notify_inbox", "notify"),
            ("contacts_inbox", "contacts"),
            ("calendar_window", "calendar"),
            ("world_window", "world"),
        ):
            widget = getattr(w, attr, None)
            if widget is None:
                continue
            if docks.get(key):
                widget.show()
            else:
                widget.hide()
    finally:
        w._filament_hiding = False
    mark("leave_docks")
    if desk._filament_can_claim_desk():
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


def hide_unparked(desk: Any, parked: Any) -> None:
    if parked is None:
        return
    w = desk.window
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


def sync_filament_face(desk: Any) -> None:
    w = desk.window
    on = _desk_attr("active_theme", active_theme)() == "filament"
    floats = getattr(w, "_filament_floats", None)
    if floats is None:
        return
    if on:
        desk.take_hwnd()
        floats.setVisible(True)
        desk._place_filament_floats()
    else:
        floats.setVisible(False)
        desk.release_hwnd()
    empty = getattr(getattr(w, "chat", None), "empty", None)
    if empty is not None and hasattr(empty, "apply_theme_face"):
        empty.apply_theme_face()


def place_filament_floats(desk: Any, *, reshape: bool = True) -> None:
    w = desk.window
    floats = getattr(w, "_filament_floats", None)
    if floats is None or _desk_attr("active_theme", active_theme)() != "filament":
        return
    history = getattr(w, "history_dock", None)
    cal = getattr(w, "calendar_window", None)
    camera = getattr(w, "camera_dock", None)
    notify = getattr(w, "notify_inbox", None)
    contacts = getattr(w, "contacts_inbox", None)
    world = getattr(w, "world_window", None)
    world_ok = bool(_desk_attr("world_available", world_available)())
    floats.skip("reality", not world_ok)
    hidden = set()
    if not world_ok:
        hidden.add("reality")
    w._filament.set_hidden_faces(hidden)
    floats.set_open("history", desk._filament_plate_open(history))
    floats.set_open("days", desk._filament_plate_open(cal))
    floats.set_open("camera", desk._filament_plate_open(camera))
    floats.set_open("notify", desk._filament_plate_open(notify))
    floats.set_open("contacts", desk._filament_plate_open(contacts))
    floats.set_open("reality", desk._filament_plate_open(world))
    floats.set_open("chat", bool(w._filament_chat_open))
    live: set[str] = set()
    unread = 0
    center = getattr(w, "notify_center", None)
    if center is not None:
        unread = int(center.unread_count())
    if unread > 0 and not desk._filament_plate_open(notify):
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
            if desk._filament_plate_open(plates.get(name)):
                hot.discard(name)
            else:
                live.add(name)
    w._filament.set_live_faces(live)
    w._filament.set_load("camera" if desk._filament_plate_open(camera) else "")
    floats.place(w.rect())
    desk._filament_sync_tethers()
    from arelis.ui.sanctuary_presence import ensure_sanctuary_pulse, sync_sanctuary_stance

    sync_sanctuary_stance(w)
    ensure_sanctuary_pulse(w)
    if reshape:
        desk._filament_apply_shape()


def sync_tethers(desk: Any) -> None:
    w = desk.window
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


def on_filament_float(desk: Any, name: str) -> None:
    from arelis.ui.sanctuary_presence import react_to_panel_closed, react_to_user_open

    w = desk.window
    if name == "chat":
        was_open = bool(w._filament_chat_open)
        desk._filament_set_chat_open(not was_open)
        if not was_open:
            react_to_user_open(w, "chat")
        else:
            react_to_panel_closed(w, "chat")
        return
    actions = {
        "history": w.act_history,
        "days": w.act_calendar,
        "camera": w.act_camera,
        "notify": w.act_notifications,
        "contacts": w.act_contacts,
    }
    plates = {
        "history": getattr(w, "history_dock", None),
        "days": getattr(w, "calendar_window", None),
        "camera": getattr(w, "camera_dock", None),
        "notify": getattr(w, "notify_inbox", None),
        "contacts": getattr(w, "contacts_inbox", None),
        "reality": getattr(w, "world_window", None),
    }
    if name not in actions and name != "reality":
        return

    def do_open() -> None:
        if name == "reality":
            desk._filament_open_reality()
        else:
            actions[name].trigger()

    was_open = desk._filament_plate_open(plates.get(name))
    do_open()
    if not was_open:
        react_to_user_open(w, name)
    else:
        react_to_panel_closed(w, name)


def open_reality(desk: Any) -> None:
    """The particle is the door. Orbit still cannot open the plate."""
    from arelis.ui.world_host import toggle_world

    w = desk.window
    if not _desk_attr("world_available", world_available)():
        toggle_world(w, True)
        return
    if desk._filament_plate_open(getattr(w, "world_window", None)):
        toggle_world(w, False)
        return
    toggle_world(w, True, force=True)


def set_chat_open(desk: Any, on: bool) -> None:
    w = desk.window
    want = bool(on)
    theme_fn = _desk_attr("active_theme", active_theme)
    if want == w._filament_chat_open and (
        want is False or w.conversation.chat.parent() is w._filament_chat_tile.body
    ):
        if want:
            w._filament_chat_tile.show()
            w._filament_chat_tile.raise_()
        desk._place_filament_floats()
        return
    if want:
        desk._filament_mount_chat()
        w._filament_chat_open = True
        w._filament_front = "chat"
        desk._filament_dress_tile(w._filament_chat_tile, "chat")
        desk._filament_place_near_title(w._filament_chat_tile, "chat")
    else:
        if theme_fn() == "filament":
            flush_tile_geom(w._filament_chat_tile)
        desk._filament_unmount_chat()
        w._filament_chat_open = False
        w._filament_chat_tile.hide()
    apply = getattr(w.conversation, "apply_filament_desk", None)
    if callable(apply) and theme_fn() == "filament":
        apply(True, chat_open=want)
    desk._place_filament_floats()


def _mount_above_composer(conv: Any, tile: Any, widget: Any) -> None:
    if widget.parent() is tile.body:
        return
    lay = conv.layout()
    if lay is not None:
        lay.removeWidget(widget)
    idx = tile.body_layout.indexOf(conv._composer)
    if idx < 0:
        tile.body_layout.addWidget(widget)
    else:
        tile.body_layout.insertWidget(idx, widget)


def mount_confirm(conv: Any, tile: Any) -> None:
    """The Allow card lives on the conversation panel; put it on the chat tile.

    Mount used to move only the transcript and the composer, so even a
    shown card stayed on the hidden desk face and never appeared in Filament.
    """
    _mount_above_composer(conv, tile, conv.confirm)


def mount_attach_bar(conv: Any, tile: Any) -> None:
    """Keep the attachment preview rail right above the composer on the chat tile."""
    _mount_above_composer(conv, tile, conv.attach_bar)
    conv.attach_bar.setVisible(conv.attach_bar.count() > 0)


def mount_chat(desk: Any) -> None:
    w = desk.window
    conv = w.conversation
    tile = w._filament_chat_tile
    if conv.chat.parent() is tile.body:
        mount_confirm(conv, tile)
        mount_attach_bar(conv, tile)
        return
    lay = conv.layout()
    if lay is not None:
        lay.removeWidget(conv.chat)
        lay.removeWidget(conv._composer)
    tile.body_layout.addWidget(conv.chat, stretch=1)
    tile.body_layout.addWidget(conv._composer)
    mount_confirm(conv, tile)
    mount_attach_bar(conv, tile)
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


def unmount_chat(desk: Any) -> None:
    w = desk.window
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


def build_filament_menu(desk: Any) -> QMenu:
    """Leave hatch when chrome is gone. Themes first so sodium is one click."""
    w = desk.window
    w._sync_view_checks()
    menu = QMenu(w)
    menu.setObjectName("FilamentMenu")
    from arelis.i18n import tr
    from arelis.ui.avatar_actions import DANCE_MENU, GESTURE_MENU
    from arelis.ui.settings_host import open_settings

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
    settings.triggered.connect(lambda: open_settings(w))
    chat = menu.addAction("chat")
    chat.setCheckable(True)
    chat.setChecked(bool(w._filament_chat_open))
    chat.triggered.connect(lambda c=False: desk._filament_set_chat_open(bool(c)))
    panel = getattr(w, "persona_panel", None)
    dance_menu = QMenu("dance", menu)
    menu.addMenu(dance_menu)
    dancing_now = bool(panel is not None and getattr(panel, "is_dancing", lambda: False)())
    toggle_dance = dance_menu.addAction("dance (shuffle)")
    toggle_dance.setCheckable(True)
    toggle_dance.setChecked(dancing_now)
    toggle_dance.triggered.connect(
        lambda c=False, p=panel: p.set_dancing(bool(c), "") if p is not None else None
    )
    dance_menu.addSeparator()
    for label, clip in DANCE_MENU:
        if not clip:
            continue
        d_act = dance_menu.addAction(label)
        d_act.triggered.connect(
            lambda _c=False, p=panel, cl=clip: p.set_dancing(True, cl) if p is not None else None
        )
    if dancing_now:
        stop_act = dance_menu.addAction("stop dancing")
        stop_act.triggered.connect(
            lambda _c=False, p=panel: p.set_dancing(False, "") if p is not None else None
        )
    gesture_menu = QMenu("gestures", menu)
    menu.addMenu(gesture_menu)
    for label, clip in GESTURE_MENU:
        g_act = gesture_menu.addAction(label)
        g_act.triggered.connect(
            lambda _c=False, p=panel, cl=clip: p.trigger_gesture(cl) if p is not None else None
        )
    desks = QMenu("desks", menu)
    menu.addMenu(desks)
    have = len(_desk_attr("filament_row_desks", filament_row_desks)(w, w._filament_home)[0])
    for n, label in ((1, "1 monitor"), (2, "2 monitors"), (3, "3 monitors")):
        act = desks.addAction(label)
        act.setCheckable(True)
        act.setChecked(w._filament_span == n)
        act.setEnabled(n <= max(1, have))
        act.triggered.connect(lambda _c=False, k=n: desk._filament_set_span(k))
    menu.addSeparator()
    menu.addAction(w.act_history)
    menu.addAction(w.act_notifications)
    menu.addAction(w.act_camera)
    menu.addAction(w.act_contacts)
    menu.addAction(w.act_calendar)
    menu.addAction(w.act_sentinels)
    if _desk_attr("world_available", world_available)():
        menu.addAction(w.act_world)
    menu.addSeparator()
    menu.addAction(w.act_always_on_top)
    menu.addAction(w.act_shortcuts)
    return menu
