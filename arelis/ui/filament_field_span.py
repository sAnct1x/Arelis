"""Multi-monitor desk row geometry, span selection, and chrome band placement for Filament."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QApplication, QWidget


def clamp_filament_span(value: object) -> int:
    try:
        return max(1, min(3, int(value)))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 1


def filament_row_desks(
    window: QWidget, home: QRect | None = None
) -> tuple[list[QRect], QRect]:
    """Monitors on the same horizontal band as home, left to right.

    Windows display numbers are ignored. The row is physical x-order, so a
    left-hand "monitor 3" still sits at index 0.
    """
    app = QApplication.instance()
    fallback = QRect(window.geometry()) if window is not None else QRect(0, 0, 1280, 800)
    if not isinstance(app, QApplication) or window is None:
        base = QRect(home) if home is not None else QRect(fallback)
        return [base], base
    pinned = QRect(home) if home is not None else None
    if pinned is None:
        screen = app.primaryScreen() or window.screen()
        pinned = (
            QRect(screen.availableGeometry()) if screen is not None else QRect(fallback)
        )
    row: list[QRect] = []
    band = max(80, pinned.height() // 4)
    for screen in app.screens():
        geo = QRect(screen.availableGeometry())
        if abs(geo.center().y() - pinned.center().y()) <= band:
            row.append(geo)
    if not row:
        row = [pinned]
    row.sort(key=lambda geo: geo.x())
    return row, pinned


def _home_desk_index(row: list[QRect], home: QRect) -> int:
    """Nearest desk by center-x. Exact x/width fails when the taskbar insets."""
    if not row:
        return 0
    hx = home.center().x()
    best = 0
    best_d = 10**9
    for i, geo in enumerate(row):
        d = abs(geo.center().x() - hx)
        if d < best_d:
            best, best_d = i, d
    return best


def choose_span_desks(row: list[QRect], home: QRect, want: int) -> list[QRect]:
    """How many desks, from the primary: 1, primary+right, then the whole row.

    Shrinks the same way. Never steals the left desk to fake a 2-span.
    """
    if not row:
        return [QRect(home)]
    want = clamp_filament_span(want)
    idx = _home_desk_index(row, home)
    home_desk = QRect(row[idx])
    if want <= 1:
        return [home_desk]
    right = QRect(row[idx + 1]) if idx + 1 < len(row) else None
    if want == 2:
        return [home_desk, right] if right is not None else [home_desk]
    left = QRect(row[idx - 1]) if idx > 0 else None
    desks = [home_desk]
    if left is not None:
        desks.insert(0, left)
    if right is not None:
        desks.append(right)
    return desks


def _union_desks(desks: list[QRect], home: QRect | None = None) -> QRect:
    """True union of the chosen desks.

    Y is not snapped to home. Windows can register a side desk higher
    (this machine: left at -74). Pinning y to the primary left a gap on
    that desk. Chrome uses home_band_from_union so the bar still sits
    on the primary, not in the extra strip.
    """
    if not desks:
        return QRect(home) if home is not None else QRect()
    union = QRect(desks[0])
    for geo in desks[1:]:
        union = union.united(geo)
    return union


def filament_row_geometry(window: QWidget) -> tuple[QRect, QRect, int]:
    """Horizontal desk row: union, home monitor, how many desks (1–3).

    Span API for the filament sitting. Not dead if nothing calls it yet
    1/2/3 and chrome_band_on_glass go through filament_row_desks /
    home_band_from_union; this is the one-tuple form of that row.
    """
    row, home = filament_row_desks(window)
    return _union_desks(row, home), home, min(3, len(row))


def home_band_from_union(union: QRect, home: QRect) -> QRect:
    """Primary desk in HWND-local coords, assuming the HWND is `union`.

    mapFromGlobal follows Qt's cached origin. After a 2->3 grow-left that
    cache can sit at x=0 while the HWND is at -2560, which pins chrome on
    the left desk. Subtracting the union does not.

    y is not always 0: a left desk can sit higher (this machine: -74), so
    the HWND top is above the primary. A bar at local y=0 lives in that
    gap and is on no monitor.
    """
    if not union.isValid() or not home.isValid():
        return QRect()
    return QRect(
        int(home.x() - union.x()),
        int(home.y() - union.y()),
        int(home.width()),
        int(home.height()),
    )


def chrome_band_on_glass(union: QRect, home: QRect, glass: QRect) -> QRect:
    """Slim bar rect, always inside `glass`. Never off the widget."""
    intended = home_band_from_union(union, home)
    if glass.width() < 32 or glass.height() < 32:
        return QRect(0, 0, max(1, glass.width()), 32)
    hit = intended.intersected(glass) if intended.isValid() else QRect()
    if hit.width() >= 280:
        y = max(0, min(int(hit.y()), max(0, glass.height() - 32)))
        return QRect(int(hit.x()), y, int(hit.width()), 32)
    y = 0
    if intended.isValid() and 0 <= intended.y() <= glass.height() - 32:
        y = int(intended.y())
    return QRect(0, y, max(320, glass.width()), 32)


def home_band_in_window(window: QWidget, home: QRect) -> QRect:
    """Where the primary desk overlaps this HWND. Empty if we missed home."""
    if window is None or not home.isValid():
        return QRect(window.rect()) if window is not None else QRect()
    local = QRect(window.mapFromGlobal(home.topLeft()), home.size())
    hit = local.intersected(window.rect())
    if hit.width() < 280:
        return QRect()
    return hit


def filament_span_geometry(
    window: QWidget, want: int, home: QRect | None = None
) -> tuple[QRect, QRect, int]:
    """Geometry for a 1 / 2 / 3 desk span, shrinking or growing from home."""
    row, pinned = filament_row_desks(window, home)
    desks = choose_span_desks(row, pinned, want)
    return _union_desks(desks, pinned), pinned, len(desks)


def filament_chosen_desks(
    window: QWidget, want: int, home: QRect | None = None
) -> tuple[QRect, QRect, list[QRect]]:
    row, pinned = filament_row_desks(window, home)
    desks = choose_span_desks(row, pinned, want)
    return _union_desks(desks, pinned), pinned, desks


def filament_work_region(union: QRect, desks: list[QRect]) -> QRegion:
    """Visible glass = each desk's Windows work area, in HWND-local coords.

    The HWND has to be the bounding box (one rectangle). The region is the
    actual rcWork tiles, so a 74px Windows offset cannot cover a taskbar.
    """
    region = QRegion()
    if not union.isValid():
        return region
    for desk in desks:
        local = QRect(
            int(desk.x() - union.x()),
            int(desk.y() - union.y()),
            int(desk.width()),
            int(desk.height()),
        )
        if local.isValid():
            region = region.united(QRegion(local))
    return region


def attach_on_rect(rect: QRect, from_pt: QPointF) -> QPointF:
    """Closest point on the plate, so the strand meets the glass."""
    if rect.width() <= 0 or rect.height() <= 0:
        return QPointF(from_pt)
    x = min(max(from_pt.x(), float(rect.left())), float(rect.right()))
    y = min(max(from_pt.y(), float(rect.top())), float(rect.bottom()))
    return QPointF(x, y)
