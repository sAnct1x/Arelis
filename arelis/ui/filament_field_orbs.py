"""Shared constants, color tone helpers, and radial orb stamps for FilamentField."""

from __future__ import annotations

import math
from typing import Literal

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QRadialGradient
from PySide6.QtWidgets import QApplication

from arelis.ui.aether_look import aether_rgb
from arelis.ui.theme_tokens import _FILAMENT_PLATE

_AETHER = aether_rgb()
FILAMENT_VOID = _FILAMENT_PLATE["seal"][:3]

Weather = Literal["idle", "awake", "listen", "think", "speak"]

# Arelis's own colours (aether_look reads them from the web scene's config.js):
# the current runs from her lilac to her violet, the bead is her spark.
_VOID = QColor(*FILAMENT_VOID)
_ICE = _AETHER["lilac"]
_GOLD = _AETHER["violet"]
_CORE = _AETHER["spark"]

_WEATHER = {
    "idle": {"form": 0.00, "speed": 0.08, "pulse": 0.00, "warm": 0.00, "words": 0.00},
    "awake": {"form": 1.00, "speed": 0.10, "pulse": 0.03, "warm": 0.08, "words": 0.00},
    "listen": {"form": 0.55, "speed": 0.11, "pulse": 0.05, "warm": 0.04, "words": 0.00},
    "think": {"form": 1.00, "speed": 0.13, "pulse": 0.08, "warm": 0.28, "words": 0.00},
    "speak": {"form": 1.00, "speed": 0.17, "pulse": 0.04, "warm": 0.06, "words": 1.00},
}

# t walks the current left->right. On a 3-span the bands are desks:
# left history/notify/contacts, home chat/thinking/camera,
# right days. Reality is not on the current, it sits
# alone in the top-left corner of the primary. pad is radial px outside the light.
# On the quick surface (crown) the six sit at CROWN_DEG round the tree's crown instead.
FLOATS = (
    ("history", 0.10, 58),
    ("notify", 0.18, 58),
    ("contacts", 0.26, 58),
    ("chat", 0.42, 62),
    ("camera", 0.58, 58),
    ("days", 0.74, 58),
    ("reality", 0.00, 0),
)
FREE_FLOATS = frozenset({"reality"})
# Each tile's place round the tree's crown, degrees on the settled ring (screen y down, so
# 270 is the top), in FLOATS order. common.glsl crownTip has the same table and arithmetic.
CROWN_DEG = (172.0, 214.0, 252.0, 290.0, 328.0, 8.0)
# Atmosphere ticks between stacking refreshes of the floats (about 1 s).
_RESTACK_TICKS = 30

# Mini-world off the home corner. Rings are distinct radii so they read
# as orbits, not one smudged ellipse. It sits in the top-left corner of the
# home desk, at the end of its own limb of the tree.
_REALITY_RX = 42.5
_REALITY_RY = 21.25
_REALITY_RINGS = (
    0.55,
    0.88,
    1.22,
    1.58,
)
# From the home desk's top-left: clear of the caption bar, its title above the rings.
_REALITY_INSET_X = 110.0
_REALITY_INSET_Y = 140.0
_REALITY_HIT = 65.0
_REALITY_TITLE_LIFT = 45.0
_REALITY_BEAD = 70

_STRANDS = 4
_DUST = 1100

RING_GROW_S = 1.8
CAPTURE_CHAT_ENV = "ARELIS_CAPTURE_CHAT"
RING_WAIT_MAX_S = 6.0
# Tile titles and beads fade in at their spot once the ring settles, with the node flares
# (QuickOrbit.qml nodeShow): same start, same InOutSine, same length.
TITLE_FADE_S = 0.75

PROMPT_INSET_X = 200  # the ask cluster's centre, in from the window's right edge
PROMPT_INSET_Y = 56  # its top, down from the window's top (under the slim title bar)


def _alog(event: str, **fields: object) -> None:
    from arelis.ui.persona_face.panel import alog

    alog(event, **fields)


def _mix(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _ease(current: float, target: float, dt: float, sec: float) -> float:
    k = 1.0 - math.exp(-dt / max(0.05, sec))
    return current + (target - current) * k


_DR_ICE_GOLD = _GOLD[0] - _ICE[0]
_DG_ICE_GOLD = _GOLD[1] - _ICE[1]
_DB_ICE_GOLD = _GOLD[2] - _ICE[2]


def _tone(t: float, warmth: float) -> tuple[int, int, int]:
    raw = t + warmth * 0.25
    u = 0.0 if raw <= 0.0 else (1.0 if raw >= 1.0 else raw)
    return (
        int(_ICE[0] + _DR_ICE_GOLD * u),
        int(_ICE[1] + _DG_ICE_GOLD * u),
        int(_ICE[2] + _DB_ICE_GOLD * u),
    )


def _lit(rgb: tuple[int, int, int], alpha: float) -> QColor:
    a = int(alpha * 255)
    return QColor(rgb[0], rgb[1], rgb[2], 0 if a <= 0 else (255 if a >= 255 else a))


# QImage, not QPixmap: the stamps are built and drawn on the filament-paint worker,
# and QPixmap is only safe on the GUI thread. That was why warm_orb_stamps used to
# run on the GUI thread (FieldRenderer init and every _paint), stalling startup.
_ORB_CACHE: dict[tuple[int, ...], QImage] = {}


def _orb_key(
    radius: float,
    rgb: tuple[int, int, int],
    core: float,
    pin: float,
) -> tuple[int, ...]:
    return (
        max(2, round(float(radius))),
        rgb[0] // 16,
        rgb[1] // 16,
        rgb[2] // 16,
        max(0, round(float(core))),
        1 if pin > 0.2 else 0,
    )


def clear_orb_stamps() -> None:
    _ORB_CACHE.clear()


def _paint_orb_direct(
    painter: QPainter,
    p: QPointF,
    radius: float,
    rgb: tuple[int, int, int],
    glow: float,
    *,
    core: float = 0.0,
    pin: float = 0.0,
) -> None:
    """Radial bake. Used once per stamp, not per grain."""
    if radius > 0.6:
        halo = QRadialGradient(p, radius)
        peak = min(0.55, max(0.0, glow) * 0.38)
        halo.setColorAt(0.0, _lit(rgb, peak))
        halo.setColorAt(0.28, _lit(rgb, peak * 0.55))
        halo.setColorAt(0.62, _lit(rgb, peak * 0.16))
        halo.setColorAt(1.0, _lit(rgb, 0.0))
        painter.setBrush(QBrush(halo))
        painter.drawEllipse(p, radius, radius)
    if core > 0.35:
        body = QRadialGradient(p, core)
        body.setColorAt(0.0, _lit(_CORE, min(1.0, glow)))
        body.setColorAt(0.40, _lit(rgb, min(0.72, glow * 0.62)))
        body.setColorAt(1.0, _lit(rgb, 0.0))
        painter.setBrush(QBrush(body))
        painter.drawEllipse(p, core, core)
    if pin > 0.2:
        painter.setBrush(_lit(_CORE, min(1.0, 0.85 + glow * 0.15)))
        painter.drawEllipse(p, pin, pin)


def _orb_stamp(
    radius: float,
    rgb: tuple[int, int, int],
    *,
    core: float = 0.0,
    pin: float = 0.0,
) -> QImage:
    """Bake one glow into RAM. Same look, no per-frame gradient build."""
    key = _orb_key(radius, rgb, core, pin)
    hit = _ORB_CACHE.get(key)
    if hit is not None:
        return hit
    r = float(key[0])
    side = max(4, math.ceil(r * 2 + 4))
    img = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    qp = QPainter(img)
    qp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    qp.setPen(Qt.PenStyle.NoPen)
    _paint_orb_direct(
        qp,
        QPointF(side * 0.5, side * 0.5),
        r,
        rgb,
        1.0,
        core=float(key[4]),
        pin=0.85 if key[5] else 0.0,
    )
    qp.end()
    _ORB_CACHE[key] = img
    return img


def warm_orb_stamps() -> None:
    """First-paint hitch is worse than a few dozen stamps up front."""
    if _ORB_CACHE:
        return
    if QApplication.instance() is None:
        return
    for rgb in (_ICE, _GOLD, _CORE):
        for radius, core, pin in (
            (4.0, 1.2, 0.45),
            (8.0, 2.4, 0.85),
            (12.0, 3.6, 0.9),
            (16.0, 4.8, 1.6),
            (22.0, 8.2, 1.6),
            (28.0, 8.2, 1.6),
        ):
            _orb_stamp(radius, rgb, core=core, pin=pin)


def _paint_soft_orb_xy(
    painter: QPainter,
    x: float,
    y: float,
    radius: float,
    rgb: tuple[int, int, int],
    glow: float,
    *,
    core: float = 0.0,
    pin: float = 0.0,
    lean: bool = False,
    pt: QPointF | None = None,
    restore_opacity: bool = True,
) -> None:
    """Light that dies at the rim using scalar coordinates and an optional scratch QPointF."""
    q = pt if pt is not None else QPointF()
    if lean:
        if restore_opacity:
            painter.setOpacity(1.0)
        q.setX(x)
        q.setY(y)
        body = max(core, min(radius * 0.22, 2.4), 0.9)
        painter.setBrush(_lit(rgb, min(0.55, max(0.0, glow) * 0.42)))
        painter.drawEllipse(q, body, body)
        if pin > 0.2:
            painter.setBrush(_lit(_CORE, min(1.0, 0.85 + glow * 0.15)))
            painter.drawEllipse(q, pin, pin)
        return
    stamp = _orb_stamp(radius, rgb, core=core, pin=pin)
    if stamp.isNull():
        q.setX(x)
        q.setY(y)
        _paint_orb_direct(painter, q, radius, rgb, glow, core=core, pin=pin)
        return
    painter.setOpacity(0.0 if glow <= 0.0 else (1.0 if glow >= 1.0 else glow))
    half = stamp.width() * 0.5
    q.setX(x - half)
    q.setY(y - half)
    painter.drawImage(q, stamp)
    if restore_opacity:
        painter.setOpacity(1.0)


def _paint_soft_orb(
    painter: QPainter,
    p: QPointF,
    radius: float,
    rgb: tuple[int, int, int],
    glow: float,
    *,
    core: float = 0.0,
    pin: float = 0.0,
    lean: bool = False,
) -> None:
    """Light that dies at the rim. Flat ellipses read as plastic disks."""
    _paint_soft_orb_xy(
        painter,
        p.x(),
        p.y(),
        radius,
        rgb,
        glow,
        core=core,
        pin=pin,
        lean=lean,
    )
