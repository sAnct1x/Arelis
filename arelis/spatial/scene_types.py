"""Constants, sensor-to-world mapping, and Disc body model for WorldScene."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache

NEAR_SLACK = 0.04
TRAIL_WINDOW = 0.10
# Keep the flick even if unpinch lands late.
PEAK_HOLD = 0.40
REGRAB_LOCK = 0.16
# World is 0-1. A still hand jitters well below this; a flick does not.
STILL_SPEED = 0.45
RESTITUTION = 0.72
MASS = 1.0
MASS_MIN = 0.25
MASS_MAX = 8.0
MASS_STEP = 1.6
# Last released body still counts as "this" for a spoken verb.
LAST_BIND = 2.0
# World is 0–1, +y is down (image space). 2.4 makes a drop from center
# take ~0.6 s and a flick arc before the floor — not 9.81 in fake metres.
GRAVITY = 2.4
# After a bounce, park if the outgoing normal speed is this small.
# Stops gravity+restitution from micro-bouncing on the floor forever.
REST_SPEED = 0.15
# Take 20260823T215537Z: six pose gaps > 80 ms, max 208 ms. Held
# bodies sat still, then jumped. Keep last pointer velocity for
# that beat. Do not invent motion after a quarter second.
HITCH_GAP = 0.045
HITCH_HOLD = 0.25
# World units / s. Caps a resume teleport; ordinary motion fits.
XY_SLEW = 2.0
RADIUS_MIN = 0.035
RADIUS_MAX = 0.28
SCALE_SPAN_MIN = 0.02
# Two pinch points closer than this are the same hand (MediaPipe Left+Right).
SCALE_PAIR_MIN = 0.10
# Per finished frame, not vs the join span. Join-relative scale
# made grow easy and shrink after a grow almost impossible.
SCALE_RATIO_MIN = 0.92
SCALE_RATIO_MAX = 1.08
# How far past the disc a pinch may sit and still count. 0.34 used to
# pair a ghost second hand across a third of the world.
SCALE_REACH = 0.12
# One dropped scaler frame must not end the stretch — MediaPipe does that.
SCALE_HOLD = 0.12
# Pinch the rim, not the face. Band grows with the disc so a small
# one stays hittable and a large one still has an interior miss.
RIM_BAND = 0.04
RIM_FRAC = 0.50
# C920 FOV is wide; 1:1 image→world feels like a low-DPI mouse.
REACH_DEFAULT = 1.45
REACH_MIN = 1.00
REACH_MAX = 2.50
BODY_CAP = 12
# Regular n-gons. Sphere stays a circle (sides 0).
SPAWN_KINDS: tuple[tuple[str, int], ...] = (
    ("triangle", 3),
    ("square", 4),
    ("pentagon", 5),
    ("hexagon", 6),
    ("octagon", 8),
    ("sphere", 0),
)


def clamp_reach(reach: float) -> float:
    return min(REACH_MAX, max(REACH_MIN, float(reach)))


@lru_cache(maxsize=64)
def _gain_k(gain: float) -> float:
    """k such that the tanh remap has slope `gain` at the frame center.

    0.5 * k / tanh(k/2) = gain. Linear gain + clamp used to park the
    outer ~15% of the C920 on the world wall (take 20260823T054502Z).
    """
    if gain <= 1.0:
        return 0.0
    target = 2.0 * gain
    k = 2.0 * gain
    for _ in range(16):
        half = 0.5 * k
        th = math.tanh(half)
        if abs(th) < 1e-12:
            return 0.0
        sech2 = 1.0 - th * th
        f = k / th - target
        df = (th - half * sech2) / (th * th)
        if abs(df) < 1e-12:
            break
        k -= f / df
        if k < 1e-6:
            k = 1e-6
        if abs(f) < 1e-12:
            break
    return k


def _remap_axis(u: float, gain: float) -> float:
    """Map a 0–1 sensor axis onto 0–1. Center slope is gain; the rim still moves."""
    v = min(1.0, max(0.0, float(u)))
    if gain <= 1.0 + 1e-9:
        return v
    k = _gain_k(gain)
    scale = math.tanh(0.5 * k)
    if scale < 1e-12:
        return v
    return 0.5 + 0.5 * math.tanh(k * (v - 0.5)) / scale


def image_to_world(
    x: float, y: float, *, reach: float = REACH_DEFAULT
) -> tuple[float, float]:
    """Sensor x → operator x.

    The C920 is not a mirror. You face it, so image +x is your right.
    The world is your body: move left, the disc goes left. Invert x.
    y stays sensor-up (image +y is down; we keep that so a raised
    hand still goes up once the preview is also mirrored).

    reach > 1 amplifies around the frame center so a small hand move
    covers more of the plane. The curve still uses the whole sensor —
    linear gain used to clamp the rim to the wall. Mouse on the world
    is still 1:1 pixels.
    """
    gain = clamp_reach(reach)
    return (
        _remap_axis(1.0 - float(x), gain),
        _remap_axis(float(y), gain),
    )


def _starter_bodies() -> list[Disc]:
    """One sphere. The plane discs were rung 1–2. This body can fall."""
    return [Disc(x=0.50, y=0.50, z=0.42, radius=0.14, kind="sphere")]


@dataclass
class Disc:
    x: float = 0.50
    y: float = 0.50
    z: float = 0.50
    radius: float = 0.08
    kind: str = "disc"
    attached: bool = False
    holder: str = ""
    scaler: str = ""
    vx: float = 0.0
    vy: float = 0.0
    last_release_speed: float = 0.0
    mass: float = MASS
    frozen: bool = False
    size_locked: bool = False
    axes_on: bool = False
    _trail: deque[tuple[float, float, float]] = field(
        default_factory=lambda: deque(maxlen=24)
    )
    _peak_vx: float = 0.0
    _peak_vy: float = 0.0
    _peak_speed: float = 0.0
    _peak_t: float = 0.0
    _released_at: float = -1.0
    _last_holder: str = ""
    _scale_last: float = 0.0
    _scale_seen: set[str] = field(default_factory=set)
    _hold_dx: float = 0.0
    _hold_dy: float = 0.0
    _hold_dz: float = 0.0
    _scaler_lost_at: float = -1.0
    _pointer_t: float = -1.0
    _pointer_wall: float = -1.0
    _hitch_vx: float = 0.0
    _hitch_vy: float = 0.0
    sides: int = 0
    angle: float = 0.0
    tilt: float = 0.0
    _spin_last: float | None = None
    _orbit_last: float | None = None
    _tilt_last: float | None = None


def polygon_xy(body: Disc) -> list[tuple[float, float]]:
    """Regular n-gon in the plane. Empty for a circle."""
    n = int(body.sides)
    if n < 3:
        return []
    pts: list[tuple[float, float]] = []
    r = float(body.radius)
    spin = float(body.angle) - math.pi / 2.0
    for i in range(n):
        a = spin + 2.0 * math.pi * i / n
        pts.append((body.x + r * math.cos(a), body.y + r * math.sin(a)))
    return pts


def _wrap(delta: float) -> float:
    while delta > math.pi:
        delta -= 2.0 * math.pi
    while delta < -math.pi:
        delta += 2.0 * math.pi
    return delta
