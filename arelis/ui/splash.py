"""Launch splash: Harmonic Astrolabe & Keplerian Orrery while Arelis loads.

Pure PySide6 QPainter + math (no QML/GPU cold-start penalty, 60 FPS):
- Warped spacetime geodesic backdrop (Schwarzschild-inspired radial deflection)
- Counter-rotating engraved astrolabe dial with 5-deg ticks & RA markers
- Vogel golden-angle phyllotaxis starfield pulsing with a radial breath wave
- Three 3D-tilted Keplerian orbits solved live via Newton-Raphson (E - e sin E = M)
  with tapered luminous trails and periapsis acceleration
- Shimmering Einstein-ring halo & breathing core
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from PySide6.QtCore import QEventLoop, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QWidget

T = TypeVar("T")

_BREATH_S = 2.4  # one way, as the QML SequentialAnimation
_VOID = (8, 7, 14)
_GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))  # 137.507764... deg

# Precomputed Vogel phyllotaxis unit offsets (r_norm, angle) for 42 star-nodes
_PHYLLO: tuple[tuple[float, float], ...] = tuple(
    (math.sqrt((i + 0.5) / 42.0), i * _GOLDEN_ANGLE) for i in range(42)
)

# Three tilted Keplerian orbits: (a_px, ecc, period_s, tilt_x, tilt_z, phase0, (r, g, b))
_ORBITS: tuple[tuple[float, float, float, float, float, float, tuple[float, float, float]], ...] = (
    (66.0, 0.24, 5.4, 0.56, -0.32, 0.4, (0.68, 0.55, 1.00)),  # luminous violet
    (92.0, 0.32, 8.2, 0.44, 0.42, 2.3, (0.36, 0.88, 0.92)),  # ice cyan
    (112.0, 0.16, 12.6, 0.68, -0.14, 4.7, (0.95, 0.82, 0.66)),  # starlight gold
)


def _solve_kepler(mean_anom: float, ecc: float) -> float:
    """Solve Kepler's equation E - e sin(E) = M via 4 Newton-Raphson iterations."""
    e_anom = mean_anom + ecc * math.sin(mean_anom)
    for _ in range(4):
        f = e_anom - ecc * math.sin(e_anom) - mean_anom
        fp = 1.0 - ecc * math.cos(e_anom)
        e_anom -= f / max(1e-6, fp)
    return e_anom


def _orbit_xy(
    cx: float,
    cy: float,
    a: float,
    ecc: float,
    e_anom: float,
    tilt_x: float,
    tilt_z: float,
) -> tuple[float, float, float]:
    """Project a Keplerian orbital point (x, y, depth_z) onto the 2D splash plane."""
    b = a * math.sqrt(max(0.05, 1.0 - ecc * ecc))
    ox = a * (math.cos(e_anom) - ecc)
    oy = b * math.sin(e_anom)
    # Tilt in 3D (inclination + node angle) for depth & perspective cues
    ct, st = math.cos(tilt_z), math.sin(tilt_z)
    rx = ox * ct - oy * st * tilt_x
    ry = ox * st + oy * ct * tilt_x
    depth = oy * math.sqrt(max(0.0, 1.0 - tilt_x * tilt_x))
    return cx + rx, cy + ry, depth / max(1.0, a)


def breath_at(t: float) -> float:
    """0..1..0 over 2 x 2.4 s, InOutSine both ways (QuickSurface.qml loadingState.breath)."""
    return 0.5 - 0.5 * math.cos(math.pi * (t / _BREATH_S))


def _ui_font(
    pixel_size: int, *, weight: QFont.Weight = QFont.Weight.Normal, display: bool = False
) -> QFont:
    """Resolve Arelis's registered display/body font stack (Zen Kaku / IBM Plex / Segoe)."""
    from arelis.ui.theme import FONTS, font_stack

    font = QFont()
    stack = font_stack(FONTS["display" if display else "body"])
    if stack:
        font.setFamilies(stack)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    return font


def _mono_font(pixel_size: int) -> QFont:
    """Resolve Arelis's registered mono readout stack (Space Mono / IBM Plex Mono)."""
    from arelis.ui.theme import FONTS, font_stack

    font = QFont()
    stack = font_stack(FONTS["mono"])
    if stack:
        font.setFamilies(stack)
    font.setPixelSize(pixel_size)
    return font


def _ease_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    inv = 1.0 - x
    return 1.0 - inv * inv * inv


def _ease_in_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 4.0 * x * x * x if x < 0.5 else 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


SPLASH_TITLE = "Arelis loading"
_RING_GAP = 24  # clear space round the outer ring at full breath: plate edge and status line
_HANDOFF_S = 0.36  # choreographed orbital convergence -> cross-dissolve duration


class LaunchSplash(QWidget):
    """Frameless mathematical astrolabe plate shown before the main window exists."""

    def __init__(self, void: tuple[int, int, int] | None = None) -> None:
        super().__init__(
            None,
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setObjectName("LaunchSplash")
        # An explicit title: with none, Windows shows Qt's applicationDisplayName ('Arelis'),
        # and the installer window-probe would pass on this splash alone. The probe skips
        # exactly this title (scripts/installer_smoke.py SPLASH_TITLE).
        self.setWindowTitle(SPLASH_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(460, 410)
        self._void = QColor(*(void or _VOID))
        self._status = "Starting"
        self._t0 = time.monotonic()
        self.started_at = self._t0
        self.frames = 0
        self._handoff_t0: float | None = None
        self._handoff_window: QWidget | None = None
        self._handoff_on_done: Callable[[], None] | None = None
        # Precompute base geodesic grid points (normalized offsets from centre)
        self._grid_lines: tuple[tuple[tuple[float, float, float], ...], ...] = (
            self._build_grid_cache()
        )
        self._tick = QTimer(self)
        self._tick.setTimerType(Qt.TimerType.PreciseTimer)
        self._tick.setInterval(16)  # 60 FPS silky motion
        self._tick.timeout.connect(self._on_tick)

    def _build_grid_cache(self) -> tuple[tuple[tuple[float, float, float], ...], ...]:
        """Precompute (dx, dy, r) along each geodesic line to keep 60 FPS light on CPU."""
        step = 36.0
        half_w, half_h = self.width() * 0.46, self.height() * 0.42
        lines: list[tuple[tuple[float, float, float], ...]] = []
        for k in range(-6, 7):
            v = k * step
            for vertical in (False, True):
                pts: list[tuple[float, float, float]] = []
                for s in range(-14, 15):
                    u = s * (half_h / 14.0) if vertical else s * (half_w / 14.0)
                    dx, dy = (v, u) if vertical else (u, v)
                    pts.append((dx, dy, math.hypot(dx, dy)))
                lines.append(tuple(pts))
        return tuple(lines)

    def _on_tick(self) -> None:
        if self._handoff_t0 is not None:
            self._advance_handoff()
        self.update()

    def handoff(
        self, window: QWidget, on_done: Callable[[], None] | None = None
    ) -> None:
        """Choreographed orbital bloom + synchronized cross-dissolve into ``window``."""
        from arelis.ui.motion import motion_enabled

        self._status = "Ready"
        if not motion_enabled():
            window.setWindowOpacity(1.0)
            self.finish()
            if on_done is not None:
                on_done()
            return
        self._handoff_window = window
        self._handoff_on_done = on_done
        self._handoff_t0 = time.monotonic()
        self.raise_()
        if not self._tick.isActive():
            self._tick.start()
        self.update()

    def _advance_handoff(self) -> None:
        if self._handoff_t0 is None or self._handoff_window is None:
            return
        p = min(1.0, (time.monotonic() - self._handoff_t0) / _HANDOFF_S)
        # Phase 1 (0..0.18): convergence pulse on splash while window stays at 0.0
        # Phase 2 (0.18..1.0): smooth synchronized cross-dissolve into the app
        if p >= 0.18:
            q = _ease_in_out_cubic((p - 0.18) / 0.82)
            self._handoff_window.setWindowOpacity(q)
            self.setWindowOpacity(max(0.0, 1.0 - q))
        if p >= 1.0:
            win = self._handoff_window
            cb = self._handoff_on_done
            self._handoff_t0 = None
            self._handoff_window = None
            self._handoff_on_done = None
            win.setWindowOpacity(1.0)
            self.finish()
            if cb is not None:
                cb()

    def start(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            box = self.frameGeometry()
            box.moveCenter(screen.availableGeometry().center())
            self.move(box.topLeft())
        self.show()
        self._tick.start()
        self.pump()

    def set_status(self, text: str) -> None:
        self._status = str(text)
        self.update()
        self.pump()

    def note(self, text: str) -> None:
        """Change the line without pumping: for callers already in the event loop."""
        self._status = str(text)
        self.update()

    def status(self) -> str:
        return self._status

    def pump(self) -> None:
        """Paint now. Input is held back: nothing else should run before the window."""
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents, 16)

    def finish(self) -> None:
        self._tick.stop()
        self.close()
        self.deleteLater()

    @staticmethod
    def ring_radius(i: int, breath: float) -> float:
        return 38 + i * 32 + breath * (6 + i * 4)

    def ring_centre(self) -> tuple[float, float]:
        return self.width() * 0.5, self.height() * 0.42

    def status_rect(self) -> QRectF:
        return QRectF(0, self.height() - 48, self.width(), 24)

    def _paint_geodesic_grid(
        self, p: QPainter, cx: float, cy: float, _t: float, breath: float, bloom: float = 0.0
    ) -> None:
        """Draw a subtle Schwarzschild-warped spacetime coordinate grid around the core."""
        r_ein = 30.0 + 4.0 * breath + 18.0 * bloom
        r_ein_sq = r_ein * r_ein * 0.42
        pen = QPen(QColor.fromRgbF(0.56, 0.52, 0.88, 0.075 * (1.0 - 0.7 * bloom)))
        pen.setWidthF(0.8)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for line in self._grid_lines:
            path = QPainterPath()
            first = True
            for dx, dy, r in line:
                defl = r_ein_sq / (r + 22.0)
                scale = (r + defl) / max(1.0, r)
                px, py = cx + dx * scale, cy + dy * scale
                if first:
                    path.moveTo(px, py)
                    first = False
                else:
                    path.lineTo(px, py)
            p.drawPath(path)

    def _paint_astrolabe(
        self, p: QPainter, cx: float, cy: float, t: float, breath: float
    ) -> None:
        """Engraved celestial astrolabe rings, vernier ticks, and RA markers."""
        p.setBrush(Qt.BrushStyle.NoBrush)
        # Breathing harmonic rings (preserves ring_radius contract visually)
        for i in range(3):
            r = self.ring_radius(i, breath)
            alpha = (0.28 - i * 0.06) * (0.65 + 0.35 * breath)
            pen = QPen(QColor.fromRgbF(0.66, 0.56, 1.0, alpha))
            pen.setWidthF(1.0 if i < 2 else 1.25)
            p.setPen(pen)
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # Calibrated outer degree dial (72 ticks = every 5 deg, slow clockwise drift)
        r_dial = self.ring_radius(2, breath) + 12.0
        drift = t * 0.07
        for deg_idx in range(72):
            ang = drift + deg_idx * (2.0 * math.pi / 72.0)
            major = deg_idx % 6 == 0
            cardinal = deg_idx % 18 == 0
            tick_len = 8.0 if cardinal else (5.0 if major else 2.5)
            alpha = 0.44 if cardinal else (0.26 if major else 0.13)
            col = (
                QColor.fromRgbF(0.45, 0.88, 0.94, alpha)
                if cardinal
                else QColor.fromRgbF(0.74, 0.68, 1.0, alpha)
            )
            pen = QPen(col)
            pen.setWidthF(1.2 if cardinal else 0.8)
            p.setPen(pen)
            ca, sa = math.cos(ang), math.sin(ang)
            p.drawLine(
                QPointF(cx + (r_dial - tick_len) * ca, cy + (r_dial - tick_len) * sa),
                QPointF(cx + r_dial * ca, cy + r_dial * sa),
            )

        # Counter-rotating vernier arc (cyan accent)
        r_vern = r_dial + 6.0
        vern_pen = QPen(QColor.fromRgbF(0.36, 0.88, 0.92, 0.28 + 0.14 * breath))
        vern_pen.setWidthF(1.1)
        p.setPen(vern_pen)
        arc_rect = QRectF(cx - r_vern, cy - r_vern, r_vern * 2, r_vern * 2)
        base_deg = (-t * 14.0) % 360.0
        for offset in (0.0, 180.0):
            p.drawArc(arc_rect, int((base_deg + offset) * 16), int(46.0 * 16))

        # Subtle RA coordinate markers around cardinal points (app mono stack)
        p.setFont(_mono_font(10))
        p.setPen(QColor.fromRgbF(0.72, 0.70, 0.96, 0.34))
        for idx, label in enumerate(("0h", "6h", "12h", "18h")):
            ang = drift + idx * (0.5 * math.pi)
            lx = cx + (r_dial + 16.0) * math.cos(ang)
            ly = cy + (r_dial + 16.0) * math.sin(ang)
            p.drawText(
                QRectF(lx - 16, ly - 8, 32, 16),
                int(Qt.AlignmentFlag.AlignCenter),
                label,
            )

    def _paint_phyllotaxis(
        self, p: QPainter, cx: float, cy: float, t: float, breath: float
    ) -> None:
        """Golden-angle Vogel phyllotaxis starfield pulsing with radial phase waves."""
        p.setPen(Qt.PenStyle.NoPen)
        max_r = self.ring_radius(2, breath) * 0.92
        rot = t * 0.045
        for idx, (rn, ang0) in enumerate(_PHYLLO):
            r = (18.0 + rn * (max_r - 18.0)) * (0.97 + 0.04 * breath)
            ang = ang0 + rot
            px = cx + r * math.cos(ang)
            py = cy + r * math.sin(ang)
            wave = 0.5 + 0.5 * math.sin(t * 2.1 - rn * 5.2)
            alpha = (0.14 + 0.34 * wave) * (1.0 - 0.35 * rn)
            rad = 1.0 + 1.15 * wave
            if idx % 5 == 0:
                col = QColor.fromRgbF(0.42, 0.90, 0.96, alpha)
            else:
                col = QColor.fromRgbF(0.84, 0.78, 1.0, alpha)
            p.setBrush(col)
            p.drawEllipse(QPointF(px, py), rad, rad)

    def _paint_kepler_orbits(self, p: QPainter, cx: float, cy: float, t: float) -> None:
        """Three tilted Keplerian orbits with tapered comet trails and live periapsis speed."""
        for a, ecc, period, tilt_x, tilt_z, phase0, (cr, cg, cb) in _ORBITS:
            # 1. Faint full elliptical orbit track
            track = QPainterPath()
            for s in range(73):
                e_a = (2.0 * math.pi * s) / 72.0
                ox, oy, _ = _orbit_xy(cx, cy, a, ecc, e_a, tilt_x, tilt_z)
                if s == 0:
                    track.moveTo(ox, oy)
                else:
                    track.lineTo(ox, oy)
            tpen = QPen(QColor.fromRgbF(cr, cg, cb, 0.16))
            tpen.setWidthF(0.9)
            p.setPen(tpen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(track)

            # 2. Tapered luminous orbital trail behind the moving body
            mean_now = (phase0 + (2.0 * math.pi * t) / period) % (2.0 * math.pi)
            trail_steps = 26
            prev_pt: tuple[float, float] | None = None
            for k in range(trail_steps + 1):
                frac = k / float(trail_steps)  # 0 = tail, 1 = head
                m_k = mean_now - (1.0 - frac) * 1.15
                e_k = _solve_kepler(m_k, ecc)
                px, py, _ = _orbit_xy(cx, cy, a, ecc, e_k, tilt_x, tilt_z)
                if prev_pt is not None:
                    pen = QPen(QColor.fromRgbF(cr, cg, cb, 0.04 + 0.62 * (frac * frac)))
                    pen.setWidthF(0.7 + 1.6 * frac)
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    p.setPen(pen)
                    p.drawLine(QPointF(prev_pt[0], prev_pt[1]), QPointF(px, py))
                prev_pt = (px, py)

            # 3. Glowing orbital body at exact Keplerian position
            e_now = _solve_kepler(mean_now, ecc)
            bx, by, depth = _orbit_xy(cx, cy, a, ecc, e_now, tilt_x, tilt_z)
            size_scale = 1.0 + 0.22 * depth
            halo = QRadialGradient(bx, by, 10.0 * size_scale)
            halo.setColorAt(0.0, QColor.fromRgbF(cr, cg, cb, 0.85))
            halo.setColorAt(0.4, QColor.fromRgbF(cr, cg, cb, 0.28))
            halo.setColorAt(1.0, QColor.fromRgbF(cr, cg, cb, 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(bx, by), 10.0 * size_scale, 10.0 * size_scale)
            p.setBrush(QColor.fromRgbF(0.97, 0.96, 1.0, 0.96))
            p.drawEllipse(QPointF(bx, by), 2.3 * size_scale, 2.3 * size_scale)

    def _paint_einstein_core(
        self, p: QPainter, cx: float, cy: float, t: float, breath: float
    ) -> None:
        """Central relativistic Einstein ring and luminous breathing core."""
        # Soft multi-stop plasma glow
        r_glow = 54.0 + 14.0 * breath
        glow = QRadialGradient(cx, cy, r_glow)
        glow.setColorAt(0.0, QColor.fromRgbF(0.95, 0.92, 1.0, 0.65 + 0.25 * breath))
        glow.setColorAt(0.28, QColor.fromRgbF(0.68, 0.56, 1.0, 0.34 + 0.14 * breath))
        glow.setColorAt(0.62, QColor.fromRgbF(0.32, 0.78, 0.92, 0.11 + 0.06 * breath))
        glow.setColorAt(1.0, QColor.fromRgbF(0.10, 0.08, 0.20, 0.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, cy), r_glow, r_glow)

        # Shimmering Einstein ring
        r_ein = 17.0 + 3.0 * breath
        ring_pen = QPen(QColor.fromRgbF(0.88, 0.86, 1.0, 0.55 + 0.30 * breath))
        ring_pen.setWidthF(1.35)
        p.setPen(ring_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r_ein, r_ein)

        # Bright rotating gravitational caustic arcs along the Einstein ring
        caustic_pen = QPen(QColor.fromRgbF(0.55, 0.95, 1.0, 0.75))
        caustic_pen.setWidthF(1.8)
        caustic_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(caustic_pen)
        crect = QRectF(cx - r_ein, cy - r_ein, r_ein * 2, r_ein * 2)
        c_ang = (t * 28.0) % 360.0
        p.drawArc(crect, int(c_ang * 16), 38 * 16)
        p.drawArc(crect, int((c_ang + 180.0) * 16), 38 * 16)

        # Crisp central star core
        r_core = 6.2 + 2.0 * breath
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor.fromRgbF(0.96, 0.94, 1.0, 0.88 + 0.12 * breath))
        p.drawEllipse(QPointF(cx, cy), r_core, r_core)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        self.frames += 1
        now = time.monotonic()
        t = now - self._t0
        breath = breath_at(t)
        bloom = (
            _ease_out_cubic((now - self._handoff_t0) / _HANDOFF_S)
            if self._handoff_t0 is not None
            else 0.0
        )
        w, h = float(self.width()), float(self.height())
        cx, cy = self.ring_centre()

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Clip everything cleanly to the rounded obsidian glass plate
        plate = QPainterPath()
        plate.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 22.0, 22.0)
        p.setClipPath(plate)

        # Deep obsidian cosmic backdrop with subtle radial nebula lift
        bg = QRadialGradient(cx, cy, max(w, h) * 0.68)
        bg.setColorAt(0.0, QColor(22, 17, 42, 248))
        bg.setColorAt(0.52, QColor(11, 9, 22, 248))
        bg.setColorAt(1.0, QColor(self._void.red(), self._void.green(), self._void.blue(), 248))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawPath(plate)

        # Scientific layers back-to-front (gently bloom outward during handoff)
        self._paint_geodesic_grid(p, cx, cy, t, breath, bloom)
        p.save()
        if bloom > 0.0:
            expand = 1.0 + 0.22 * bloom
            p.translate(cx, cy)
            p.scale(expand, expand)
            p.translate(-cx, -cy)
        self._paint_phyllotaxis(p, cx, cy, t, breath)
        self._paint_astrolabe(p, cx, cy, t + bloom * 1.4, breath)
        self._paint_kepler_orbits(p, cx, cy, t + bloom * 0.9)
        self._paint_einstein_core(p, cx, cy, t + bloom * 1.8, min(1.0, breath + bloom * 0.5))
        p.restore()

        # Corner astrometric reticle ticks
        ret_pen = QPen(QColor.fromRgbF(0.62, 0.58, 0.95, 0.24 * (1.0 - 0.6 * bloom)))
        ret_pen.setWidthF(1.0)
        p.setPen(ret_pen)
        m, tick = 16.0, 10.0
        for x0, dx in ((m, tick), (w - m, -tick)):
            for y0, dy in ((m, tick), (h - m, -tick)):
                p.drawLine(QPointF(x0, y0), QPointF(x0 + dx, y0))
                p.drawLine(QPointF(x0, y0), QPointF(x0, y0 + dy))

        # Wordmark "ARELIS" above the status line (unified app display font)
        text_fade = max(0.0, 1.0 - bloom * 1.6)
        title_font = _ui_font(13, weight=QFont.Weight.DemiBold, display=True)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 6.5)
        p.setFont(title_font)
        p.setPen(QColor.fromRgbF(0.90, 0.87, 1.0, 0.86 * text_fade))
        p.drawText(
            QRectF(0, h - 76, w, 20),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
            "ARELIS",
        )

        # Live loading status line (unified app body font)
        status_font = _ui_font(13)
        status_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
        p.setFont(status_font)
        p.setPen(QColor.fromRgbF(0.76, 0.74, 0.96, (0.58 + 0.30 * breath) * text_fade))
        p.drawText(
            self.status_rect(),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
            self._status,
        )

        # Subtle mathematical formula micro-footer (unified app mono font)
        p.setFont(_mono_font(10))
        p.setPen(QColor.fromRgbF(0.45, 0.84, 0.92, 0.30 * text_fade))
        p.drawText(
            QRectF(0, h - 22, w, 14),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
            "E − e sin E = M   ·   φ = 1.6180339",
        )

        # Iridescent hairline glass border
        p.setClipping(False)
        rim = QLinearGradient(0, 0, w, h)
        rim.setColorAt(0.0, QColor.fromRgbF(0.68, 0.56, 1.0, 0.42))
        rim.setColorAt(0.5, QColor.fromRgbF(0.36, 0.88, 0.92, 0.26))
        rim.setColorAt(1.0, QColor.fromRgbF(0.68, 0.56, 1.0, 0.38))
        rim_pen = QPen(rim, 1.2)
        p.setPen(rim_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(plate)
        p.end()


class _OffUiNotifier(QObject):
    finished = Signal()


def run_off_ui(splash: LaunchSplash | None, status: str, work: Callable[[], T]) -> T:
    """Run work on a worker thread while the splash keeps breathing; its error is re-raised.

    Without a splash (a quiet or background launch, tests) work runs here, as before.
    """
    if splash is None:
        return work()
    splash.set_status(status)
    began = time.monotonic()
    out: dict[str, object] = {}
    loop = QEventLoop()
    notifier = _OffUiNotifier(loop)
    notifier.finished.connect(loop.quit, Qt.ConnectionType.QueuedConnection)
    gate = threading.Lock()
    done = False

    def _run() -> None:
        nonlocal done
        try:
            out["value"] = work()
        except BaseException as exc:  # handed to the UI thread below
            out["error"] = exc
        finally:
            with gate:
                done = True
            notifier.finished.emit()

    worker = threading.Thread(target=_run, name="arelis-launch-load", daemon=True)
    worker.start()
    with gate:
        already_done = done
    if not already_done:
        loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    worker.join()
    logging.getLogger("arelis.startup").info(
        "startup %s took %d ms", status.lower(), int((time.monotonic() - began) * 1000)
    )
    if "error" in out:
        raise out["error"]  # type: ignore[misc]
    return out["value"]  # type: ignore[return-value]
