"""Span, shape, chrome placement, and tile positioning helpers for FilamentDesk."""

from __future__ import annotations

import os
import sys
from typing import Any

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QApplication, QDockWidget, QWidget

from arelis.ui.dock_surface import apply_dock_chrome
from arelis.ui.filament_field import (
    chrome_band_on_glass,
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
    origin_on_a_desk,
    play_tile_grow,
)
from arelis.ui.theme import active_theme
from arelis.ui.window_resize import place_frameless_rect

_DESK_DEFAULTS = {
    "active_theme": active_theme,
    "chrome_band_on_glass": chrome_band_on_glass,
    "filament_chosen_desks": filament_chosen_desks,
    "filament_row_desks": filament_row_desks,
    "filament_span_geometry": filament_span_geometry,
    "filament_work_region": filament_work_region,
    "home_band_from_union": home_band_from_union,
    "home_band_in_window": home_band_in_window,
    "play_tile_grow": play_tile_grow,
}


def _desk_attr(name: str, default: Any) -> Any:
    if default is not _DESK_DEFAULTS.get(name):
        return default
    mod = sys.modules.get("arelis.ui.filament_desk")
    return getattr(mod, name, default) if mod is not None else default


def _test_chat_rect(w: Any) -> QRect | None:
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


def place_entity(desk: Any) -> None:
    """Grow or shrink to the chosen 1 / 2 / 3 desks."""
    w = desk.window
    if not desk._filament_can_claim_desk():
        w.title_bar.set_span_choice(w._filament_span)
        return
    home = desk._filament_pin_home()
    union, pinned, count = _desk_attr("filament_span_geometry", filament_span_geometry)(
        w, w._filament_span, home
    )
    have = len(_desk_attr("filament_row_desks", filament_row_desks)(w, pinned)[0])
    w.title_bar.set_span_choice(w._filament_span)
    w.title_bar.set_span_available(have)
    if pinned is None:
        return
    # Place during __init__ used to take the app down. The HWND is real
    # after show; showEvent already re-places.
    if not w.isVisible() or w.windowHandle() is None:
        desk._filament_apply_shape()
        return
    if count <= 1:
        desk._filament_fill_home_desk(pinned)
    else:
        placed = place_frameless_rect(w, union)
        band_fn = _desk_attr("home_band_in_window", home_band_in_window)
        if not band_fn(w, pinned).isValid():
            placed = place_frameless_rect(w, union) or placed
        # HWND on the union with a stale Qt cache still counts. Snapping
        # home here is how a working 3-span got thrown away.
        if not placed and not band_fn(w, pinned).isValid():
            desk._filament_fill_home_desk(pinned)
    desk._filament_apply_shape()
    empty = getattr(getattr(w, "chat", None), "empty", None)
    layout_idle = getattr(empty, "_layout_idle", None)
    if callable(layout_idle):
        layout_idle()
    w.title_bar.sync_window_state(w)
    # dirty_rect is the old band. New desk glass has to void-fill once.
    w.update()


def fill_home_desk(desk: Any, pinned: QRect) -> None:
    """Sit on the primary work area. showMaximized follows the HWND to the wrong desk."""
    if pinned is None or not pinned.isValid():
        return
    place_frameless_rect(desk.window, pinned)


def is_spanned(desk: Any) -> bool:
    w = desk.window
    if w._filament_span >= 2:
        home = desk._filament_pin_home()
        if home is None:
            return True
        return w.width() >= int(home.width() * 1.2)
    home = desk._filament_pin_home()
    if home is None:
        return bool(w.isMaximized() or w.isFullScreen())
    geo = w.geometry()
    return (
        abs(geo.x() - home.x()) <= 16
        and abs(geo.width() - home.width()) <= 24
        and abs(geo.height() - home.height()) <= 24
    )


def apply_shape(desk: Any) -> None:
    w = desk.window
    w.clearMask()
    w._filament_home_band = None
    if not desk._filament_can_claim_desk():
        w._filament.set_span(w._filament_span)
        desk._filament_place_chrome()
        return
    home = desk._filament_pin_home()
    union, pinned, desks = _desk_attr("filament_chosen_desks", filament_chosen_desks)(
        w, w._filament_span, home
    )
    count = len(desks)
    work = _desk_attr("filament_work_region", filament_work_region)(union, desks)
    if not work.isEmpty() and count >= 2:
        w.setMask(work)
    band = _desk_attr("home_band_from_union", home_band_from_union)(union, pinned)
    if not band.isValid() or band.width() < 280:
        band = _desk_attr("home_band_in_window", home_band_in_window)(w, pinned)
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
    desk._filament_place_chrome()


def place_chrome(desk: Any) -> None:
    """Slim 1/2/3 bar sits on the primary overlap, above the field."""
    w = desk.window
    bar = w.title_bar
    bar.set_slim(True)
    home = desk._filament_pin_home()
    union, pinned, _count = _desk_attr("filament_span_geometry", filament_span_geometry)(
        w, w._filament_span, home
    )
    glass = QRect(0, 0, max(1, int(w.width())), max(32, int(w.height())))
    band = _desk_attr("chrome_band_on_glass", chrome_band_on_glass)(union, pinned, glass)
    if bar.parent() is not w:
        bar.setParent(w)
    bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    bar.set_home_band(0, 0, 0)
    bar.setGeometry(band)
    bar.show()
    bar.raise_()
    w.chrome_bar.hide()
    w.readiness_strip.hide()


def dock_chrome(desk: Any) -> None:
    w = desk.window
    bar = w.title_bar
    stack = getattr(w, "_chrome_stack", None)
    bar.set_home_band(0, 0, 0)
    if stack is not None and bar.parent() is not stack:
        lay = stack.layout()
        if lay is not None:
            lay.insertWidget(0, bar)
    bar.set_slim(False)
    w.chrome_bar.show()


def lock_tiles(desk: Any, on: bool) -> None:
    w = desk.window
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
                    lambda floating, d=dock, n=name: desk._filament_refuse_dock(d, n, floating)
                )
        for widget, name in desk._filament_extra_tiles():
            bind_tile_opacity(widget, name, w._filament_opacity)  # type: ignore[arg-type]
            bind_tile_size(
                widget, name, w._filament_tile_sizes, w._filament_tile_pos  # type: ignore[arg-type]
            )
    else:
        parked = w._filament_dock_areas or {}
        w._filament_dock_areas = None
        for name, dock in docks.items():
            dock.setAllowedAreas(parked.get(name, sides))
            apply_tile_opacity(dock, 1.0)
        for widget, _name in desk._filament_extra_tiles():
            apply_tile_opacity(widget, 1.0)  # type: ignore[arg-type]
        w.calendar_window.setMinimumSize(720, 520)
        # The tile cap is Filament's; Night's calendar takes any size again.
        w.calendar_window.setMaximumSize(16777215, 16777215)


def extra_tiles(desk: Any) -> list[tuple[object, str]]:
    w = desk.window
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


def wants_click(desk: Any, global_pos: Any) -> bool:
    w = desk.window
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


def dress_tile(desk: Any, widget: Any, name: str) -> None:
    w = desk.window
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


def present_tile(desk: Any, dock: QDockWidget, name: str) -> None:
    theme_fn = _desk_attr("active_theme", active_theme)
    if theme_fn() != "filament" or dock.isHidden():
        return
    remember_front(desk.window, name)
    # Re-floating hides the dock for a moment, and that hide flushed its unplaced
    # geometry over the saved size and spot. Nothing is the user's until it is placed.
    dock._filament_growing = True  # type: ignore[attr-defined]
    try:
        dock.setAllowedAreas(Qt.DockWidgetArea.NoDockWidgetArea)
        dock.setFloating(True)
        apply_dock_chrome(dock, True)
        desk._filament_dress_tile(dock, name)
    finally:
        dock._filament_growing = False  # type: ignore[attr-defined]
    desk._filament_place_near_title(dock, name)


def place_near_title(desk: Any, widget: Any, name: str) -> None:
    w = desk.window
    p = w._filament.title_point(name, w.rect())
    origin = w.mapToGlobal(QPoint(int(p.x()) + 12, int(p.y()) + 24))
    size = w._filament_tile_sizes.get(name) or DEFAULT_SIZES.get(name, (320, 280))
    parked = w._filament_tile_pos.get(name)
    test_rect = _test_chat_rect(w) if name == "chat" else None
    theme_fn = _desk_attr("active_theme", active_theme)
    if theme_fn() == "filament" and test_rect is not None:
        spawn_tile(desk, widget, name, test_rect)
        return
    if theme_fn() == "filament":
        if parked is not None and origin_on_a_desk(parked[0], parked[1], size[0], size[1]):
            # The user's own spot and size, as they left it: on a desk is all it needs,
            # even outside the main window or over her. Fitting it back into the window
            # is what made the chat reopen small and pulled tiles back inside.
            dest = QRect(int(parked[0]), int(parked[1]), int(size[0]), int(size[1]))
        else:
            fresh = QRect(origin, QSize(int(size[0]), int(size[1])))
            dest = clear_of_hub(desk, fit_window(desk, fresh, widget))
        spawn_tile(desk, widget, name, dest)
        return
    widget.move(origin)
    widget.show()
    widget.raise_()


def fit_window(desk: Any, dest: QRect, widget: Any = None) -> QRect:
    """A spot we pick stays inside the window, under the title bar.

    At 1100x800 the title point sat low, so the chat tile hung past the
    window bottom (or, with a tall saved size, over the title bar and off
    the top) and read as clipped.
    """
    w = desk.window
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


def clear_of_hub(desk: Any, dest: QRect) -> QRect:
    """A tile we place never lands on her figure: it settles in the space to her left.

    A spot the user chose is theirs.
    """
    w = desk.window
    stage = getattr(w, "persona_stage", None)
    if stage is None or stage.isHidden() or stage.parentWidget() is None:
        return dest
    zone = stage.zone()
    hub = QRect(stage.parentWidget().mapToGlobal(zone.topLeft()), zone.size())
    if not dest.intersects(hub):
        return dest
    moved = QRect(dest)
    moved.moveRight(hub.left() - 13)
    home = desk._filament_pin_home()
    if home is not None and moved.left() < home.left():
        # No room beside her: keep to the desk's left edge.
        moved.moveLeft(home.left())
    return moved


def tiles_clear_hub(desk: Any) -> None:
    """Her hub moved (the window shrank): open tiles that now sit on it step aside.

    Floating tiles are top-level, so a smaller window slid her hub under the
    chat tile. The nudge is ours, so it is not saved as the user's spot.
    """
    w = desk.window
    if _desk_attr("active_theme", active_theme)() != "filament":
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
        dest = clear_of_hub(desk, geo)
        if dest != geo:
            widget._filament_placed_geo = QRect(dest)
            widget.setGeometry(dest)


def spawn_tile(desk: Any, widget: Any, name: str, dest: QRect) -> None:
    """Every Filament tile opens here: from her live palm bloom if active, else its tree bead."""
    from arelis.ui.sanctuary_presence import consume_bloom_origin

    w = desk.window
    local = QRect(w.mapFromGlobal(dest.topLeft()), dest.size())
    seed = w._filament.spawn_origin(name, local, w.rect())
    w._filament.bind_tether(name, seed)
    bloom_pt = consume_bloom_origin(w, name)
    node = bloom_pt if bloom_pt is not None else w._filament.bead_point(name, w.rect())
    start = w.mapToGlobal(QPoint(int(node.x()), int(node.y())))
    from arelis.ui.persona_face.panel import alog

    alog("tile spawn", name=name, origin=f"{int(node.x())},{int(node.y())}")
    grow_fn = _desk_attr("play_tile_grow", play_tile_grow)
    opacity = 1.0 if name == "reality" else w._filament_opacity.get(name, DEFAULT_OPACITY)
    try:
        grow_fn(
            widget,
            start,
            dest,
            opacity=opacity,
            delay_ms=0 if bloom_pt is not None else None,
        )
    except TypeError:
        grow_fn(widget, start, dest, opacity=opacity)
    desk._place_filament_floats()


def filament_tiles(window: Any) -> list[tuple[QWidget, str]]:
    """Visible Filament tile widgets paired with their tile key."""
    rows = (
        (getattr(window, "history_dock", None), "history"),
        (getattr(window, "calendar_window", None), "days"),
        (getattr(window, "camera_dock", None), "camera"),
        (getattr(window, "notify_inbox", None), "notify"),
        (getattr(window, "contacts_inbox", None), "contacts"),
        (getattr(window, "world_window", None), "reality"),
        (getattr(window, "_filament_chat_tile", None), "chat"),
    )
    return [(widget, name) for widget, name in rows if widget is not None and not widget.isHidden()]


def remember_front(window: Any, filament_name: str) -> None:
    """Remember the most recently presented or focused Filament tile key."""
    from arelis.core.tile_complete import FILAMENT_TO_TILE

    key = FILAMENT_TO_TILE.get(filament_name, "")
    if key:
        window._filament_front = key


def front_tile_key(window: Any) -> str:
    """The tile 'close this' means. Focus, then the last one we opened or grabbed."""
    from arelis.core.tile_complete import FILAMENT_TO_TILE

    tiles = filament_tiles(window)
    by_id = {id(widget): name for widget, name in tiles}
    cur = QApplication.focusWidget()
    while cur is not None:
        if id(cur) in by_id:
            return FILAMENT_TO_TILE.get(by_id[id(cur)], "")
        cur = cur.parentWidget()
    remembered = str(getattr(window, "_filament_front", "") or "")
    if remembered in FILAMENT_TO_TILE.values():
        for _widget, name in tiles:
            if FILAMENT_TO_TILE.get(name) == remembered:
                return remembered
    if len(tiles) == 1:
        return FILAMENT_TO_TILE.get(tiles[0][1], "")
    return ""
