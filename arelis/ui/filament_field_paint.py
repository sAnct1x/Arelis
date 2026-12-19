"""QPainter rendering routines for FilamentField strands, dust, beads, stems, and tethers."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QLineF, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from arelis.ui.filament_field_orbs import (
    _CORE,
    _GOLD,
    _REALITY_RINGS,
    _REALITY_RX,
    _REALITY_RY,
    _STRANDS,
    _VOID,
    FLOATS,
    FREE_FLOATS,
    _lit,
    _mix,
    _paint_soft_orb,
    _paint_soft_orb_xy,
    _tone,
)

if TYPE_CHECKING:
    from arelis.ui.filament_field import FilamentField


def _edge_fade_fast(x: float, w: float, left: float, margin: float) -> float:
    if margin <= 0.0 or w <= 0.0:
        return 0.0
    local = x - left
    if local < margin:
        t = 0.0 if local <= 0.0 else local / margin
        return t ** 1.6
    if local > w - margin:
        rem = w - local
        t = 0.0 if rem <= 0.0 else rem / margin
        return t ** 1.6
    return 1.0


def _path_fade_fast(t: float) -> float:
    if t < 0.08:
        return 0.0 if t <= 0.0 else (t / 0.08) ** 1.5
    if t > 0.92:
        rem = 1.0 - t
        return 0.0 if rem <= 0.0 else (rem / 0.08) ** 1.5
    return 1.0


def _draw_segment(
    painter: QPainter,
    pen: QPen,
    col: QColor,
    line: QLineF,
    rgb: tuple[int, int, int],
    alpha: float,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> None:
    a = int(alpha * 255)
    col.setRgb(rgb[0], rgb[1], rgb[2], 0 if a <= 0 else (255 if a >= 255 else a))
    pen.setColor(col)
    painter.setPen(pen)
    line.setLine(x0, y0, x1, y1)
    painter.drawLine(line)


def paint_field(field: FilamentField, painter: QPainter, rect: QRect) -> None:
    w, h = rect.width(), rect.height()
    if w <= 0 or h <= 0:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.fillRect(rect, _VOID)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

    now = field.time
    warm = field.warm
    words = field.words
    word_beat = max(0.0, math.sin(now * 1.55)) ** 8 * words
    speak_head = (now * 0.14) % 1.0
    pulse_t = (math.sin(now * 1.15) * 0.5 + 0.5) * field.pulse + word_beat * 0.85
    steps = field.strand_steps(w)

    painter.setBrush(Qt.BrushStyle.NoBrush)
    point = field._point_fn(rect)
    left = rect.left()
    margin = field._fade_margin(w)
    inv_steps = 1.0 / steps
    pen = QPen()
    col = QColor()
    line = QLineF()
    for s in range(_STRANDS):
        fs = float(s)
        alpha_base = 0.10 + s * 0.016
        pen.setWidthF(2.8 - s * 0.22)
        prev_x = 0.0
        prev_y = 0.0
        has_prev = False
        prev_fade = 0.0
        for i in range(steps + 1):
            t = i * inv_steps
            px, py = point(t, fs)
            ef = _edge_fade_fast(px, w, left, margin)
            pf = _path_fade_fast(t)
            p_fade = ef if ef < pf else pf
            if has_prev:
                fade = p_fade if p_fade < prev_fade else prev_fade
                if fade > 0.12:
                    rgb = _tone(t, warm)
                    _draw_segment(
                        painter, pen, col, line, rgb, alpha_base * fade, prev_x, prev_y, px, py
                    )
            prev_x, prev_y = px, py
            prev_fade = p_fade
            has_prev = True

    painter.setPen(Qt.PenStyle.NoPen)
    cx, cy, _rx, _ry = field.ellipse(rect)
    stride = field.dust_draw_stride(w)
    lean = stride > 1
    sin = math.sin
    cos = math.cos
    hypot = math.hypot
    orb_pt = QPointF()
    for i, d in enumerate(field.dust):
        if i % stride:
            continue
        dt = d["t"]
        px, py = point(dt, float(d.get("strand", 2.0)))
        ef = _edge_fade_fast(px, w, left, margin)
        pf = _path_fade_fast(dt)
        lf = min(1.0, d["life"] * 2.2)
        fade = ef if ef < pf else pf
        if lf < fade:
            fade = lf
        if fade < 0.14:
            continue
        along = max(0.0, 1.0 - abs(dt - speak_head) / 0.07) if words else 0.0
        ndx, ndy = px - cx, py - cy
        nlen = hypot(ndx, ndy) or 1.0
        off = d["s"] * 18.0
        dsz = d["size"]
        sway = sin(now * 0.55 + d["life"] * 7 + d["z"] * 5)
        x = px + ndx / nlen * off + sway * (1.6 + dsz * 0.6)
        y = py + ndy / nlen * off + cos(now * 0.4 + dt * 10) * (1.2 + dsz * 0.6)
        hot = bool(d.get("hot"))
        rgb = _CORE if hot or dsz > 2.8 else _tone(dt, warm)
        glow = (0.34 + d["z"] * 0.52 + pulse_t * 0.22 + along * 0.7) * fade
        if hot:
            glow = min(1.35, glow * 1.85)
        halo = dsz * (3.8 if hot else 2.6)
        core = dsz * (0.70 if hot else 0.48)
        pin = 0.85 if hot or dsz > 2.6 else (0.45 if dsz > 1.4 else 0.0)
        _paint_soft_orb_xy(
            painter,
            x,
            y,
            halo,
            rgb,
            glow,
            core=core,
            pin=pin,
            lean=lean and not hot,
            pt=orb_pt,
            restore_opacity=False,
        )
    painter.setOpacity(1.0)

    field._paint_beads(painter, rect)
    field._paint_stems(painter, rect)
    field._paint_hub_threads(painter, rect)
    field._paint_tethers(painter, rect)
    painter.restore()


def paint_unported_field(field: FilamentField, painter: QPainter, rect: QRect) -> None:
    """ARELIS_SURFACE=quick: only what QuickOrbit.qml does not draw yet, on clear.

    The void, the strands, the dust and the hub threads are on the GPU there; the beads
    (with the reality orbit), the stems and the tethers are still this paint, added onto
    a transparent layer the surface adds over the GPU orbit, as _paint adds them.
    """
    if rect.width() <= 0 or rect.height() <= 0:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.fillRect(rect, Qt.GlobalColor.transparent)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    field._paint_beads(painter, rect)
    field._paint_stems(painter, rect)
    field._paint_tethers(painter, rect)
    painter.restore()


def paint_beads(field: FilamentField, painter: QPainter, rect: QRect) -> None:
    """One particle per tile, off the dust, same path-speed as the word."""
    painter.setPen(Qt.PenStyle.NoPen)
    show = field.title_show()
    if show <= 0.0:
        return
    for name, t, _pad in FLOATS:
        if name in field._hidden:
            continue
        p = field.float_points(name, rect)[0]
        open_ = name in field._open
        pulse = 0.5 + 0.5 * math.sin(field.time * 1.7 + t * 8.0)
        if name in FREE_FLOATS:
            field._paint_reality_orbit(painter, p, show)
            lure = 0.5 + 0.5 * math.sin(field.time * 1.15)
            if open_:
                halo, core, glow = 17.5, 5.8, 0.62 + lure * 0.08
            else:
                halo, core, glow = 35.0 + lure * 6.2, 13.0, 1.04 + lure * 0.12
            if name in field._hot:
                halo *= 1.28
                glow = min(1.4, glow + 0.22)
            _paint_soft_orb(
                painter,
                p,
                halo,
                _CORE,
                glow * show,
                core=core,
                pin=1.8 if not open_ else 0.9,
            )
            continue
        if name in field._live:
            breath = field.live_breath()
            # Closed is the call: look at this bead. Open just keeps time.
            if open_:
                halo = 12.0 + breath * 6.0
                core = 4.2 + breath * 1.2
                glow = 0.62 + breath * 0.22
            else:
                halo = 24.0 + breath * 16.0
                core = 8.0 + breath * 3.2
                glow = 0.78 + breath * 0.42
        elif open_:
            halo, core, glow = 10.0, 3.6, 0.50 + pulse * 0.08
        else:
            halo, core, glow = 22.0 + pulse * 2.0, 8.2, 0.92 + pulse * 0.08
        if name in field._hot:
            halo *= 1.35
            core *= 1.2
            glow = min(1.4, glow + 0.28)
        rgb = _tone(t, field.warm)
        _paint_soft_orb(
            painter,
            p,
            halo,
            rgb,
            glow * show,
            core=core,
            pin=1.6 if not open_ else 0.9,
        )


def paint_reality_orbit(
    field: FilamentField, painter: QPainter, center: QPointF, show: float = 1.0
) -> None:
    """A little world of its own. Not a stem back to the current."""
    rx, ry = _REALITY_RX, _REALITY_RY
    steps = 32
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen()
    col = QColor()
    line = QLineF()
    cx0, cy0 = center.x(), center.y()
    for s, scale in enumerate(_REALITY_RINGS):
        prev_x = 0.0
        prev_y = 0.0
        has_prev = False
        phase = field.time * (0.72 + s * 0.11) + s * 0.55
        pen.setWidthF(1.80 - s * 0.14)
        base_alpha = (0.14 + s * 0.05) * show
        for i in range(steps + 1):
            t = i / steps
            ang = t * math.tau + phase
            wobble = 0.97 + 0.03 * math.sin(t * math.tau * 2.0 + s)
            px = cx0 + math.cos(ang) * rx * scale * wobble
            py = cy0 + math.sin(ang) * ry * scale * wobble
            if has_prev:
                fade = _path_fade_fast(t)
                if fade > 0.12:
                    _draw_segment(
                        painter, pen, col, line, _GOLD, base_alpha * fade, prev_x, prev_y, px, py
                    )
            prev_x, prev_y = px, py
            has_prev = True
    painter.setPen(Qt.PenStyle.NoPen)
    outer = _REALITY_RINGS[-2]
    q = QPointF()
    for i in range(8):
        ang = field.time * 0.85 + i * (math.tau / 8)
        _paint_soft_orb_xy(
            painter,
            cx0 + math.cos(ang) * rx * outer,
            cy0 + math.sin(ang) * ry * outer,
            3.2,
            _CORE,
            0.56 * show,
            core=1.1,
            pin=0.5,
            pt=q,
        )


def paint_hub_threads(field: FilamentField, painter: QPainter, rect: QRect) -> None:
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen()
    pen.setWidthF(1.4)
    col = QColor()
    line = QLineF()
    for start, end in field.hub_threads(rect):
        prev: QPointF | None = None
        for i in range(25):
            u = i / 24
            p = field._tether_point(start, end, u)
            if prev is not None:
                _draw_segment(
                    painter,
                    pen,
                    col,
                    line,
                    _GOLD,
                    0.10 + 0.14 * u,
                    prev.x(),
                    prev.y(),
                    p.x(),
                    p.y(),
                )
            prev = p


def paint_stems(field: FilamentField, painter: QPainter, rect: QRect) -> None:
    """Short strand from the light to each closed title, on the settled ring with it."""
    show = field.title_show()
    if show <= 0.0:
        return
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pin, field._pin = field._pin, True
    try:
        field._paint_stem_lines(painter, rect, show)
    finally:
        field._pin = pin


def paint_stem_lines(
    field: FilamentField, painter: QPainter, rect: QRect, show: float
) -> None:
    pen = QPen()
    pen.setWidthF(1.6)
    col = QColor()
    line = QLineF()
    for name, _t, _pad in FLOATS:
        if name in FREE_FLOATS:
            continue
        if name in field._open or name in field._tethers:
            continue
        a = field.anchor_point(name, rect)
        mid = field.bead_point(name, rect)
        b = field.title_point(name, rect)
        for src, dst in ((a, mid), (mid, b)):
            prev_x = src.x()
            prev_y = src.y()
            for i in range(1, 6):
                u = i / 5
                px = _mix(src.x(), dst.x(), u)
                py = _mix(src.y(), dst.y(), u)
                _draw_segment(
                    painter, pen, col, line, _GOLD, (0.16 + u * 0.10) * show, prev_x, prev_y, px, py
                )
                prev_x, prev_y = px, py


def paint_tethers(field: FilamentField, painter: QPainter, rect: QRect) -> None:
    """Grown, very faint current from the light into an open plate."""
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen()
    col = QColor()
    line = QLineF()
    for name, tether in field._tethers.items():
        grow = float(tether["grow"])
        if grow < 0.02:
            continue
        start = field.thread_start(name, rect)
        end = tether["end"]
        steps = 28
        prev: QPointF | None = None
        for i in range(steps + 1):
            u = (i / steps) * grow
            p = field._tether_point(start, end, u)
            if prev is not None:
                fade = (1.0 - u) * 0.22 + 0.04
                pen.setWidthF(2.2 - u * 1.1)
                _draw_segment(
                    painter, pen, col, line, _CORE, fade * 0.55, prev.x(), prev.y(), p.x(), p.y()
                )
                pen.setWidthF(1.1)
                _draw_segment(
                    painter, pen, col, line, _GOLD, fade * 0.28, prev.x(), prev.y(), p.x(), p.y()
                )
            prev = p
        if grow > 0.2:
            painter.setPen(Qt.PenStyle.NoPen)
            for k in range(7):
                u = ((k + 0.5) / 7) * grow
                p = field._tether_point(start, end, u)
                painter.setBrush(_lit(_CORE, 0.10 * (1.0 - u)))
                painter.drawEllipse(p, 2.4, 2.4)


def tether_point(start: QPointF, end: QPointF, u: float) -> QPointF:
    dx, dy = end.x() - start.x(), end.y() - start.y()
    length = math.hypot(dx, dy) or 1.0
    sag = min(70.0, length * 0.18)
    px, py = -dy / length * sag, dx / length * sag
    c1 = QPointF(start.x() + dx * 0.32 + px, start.y() + dy * 0.32 + py)
    c2 = QPointF(start.x() + dx * 0.68 + px * 0.45, start.y() + dy * 0.68 + py * 0.45)
    omt = 1.0 - u
    return QPointF(
        omt**3 * start.x()
        + 3 * omt**2 * u * c1.x()
        + 3 * omt * u**2 * c2.x()
        + u**3 * end.x(),
        omt**3 * start.y()
        + 3 * omt**2 * u * c1.y()
        + 3 * omt * u**2 * c2.y()
        + u**3 * end.y(),
    )
