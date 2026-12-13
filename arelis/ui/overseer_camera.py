"""Overseer camera math, zoom/pitch curves, lens shift, projection, and HUD masks."""

from __future__ import annotations

import math
from typing import Any

from arelis.ui.overseer_units import FOV_DEG

ZOOM_MIN = 6.0
ZOOM_MAX = 123.2
ZOOM_NOTCH = 1.18
RUBBER = 0.08
PITCH_CLOSE_DEG = 22.0
PITCH_WIDE_DEG = 55.0
# Pass F overview: camera at 126.4 m with barrier 38 (35 / 116.6 missed
# the touching cap). Target and pitch stay (0, -6, -3) and 31.6864 deg.
# k = perimeter / 44, so k stays 1 at the picket line.
DEFAULT_CAMERA_DISTANCE = 126.4
OVERVIEW_PITCH_DEG = 31.6864

PITCH_MID_DEG = 36.0
CLOSE_DISTANCE = 24.0  # frame the complete unit between responsive HUD panels
# coreFocus is a separate preset (orb centre, 22 deg pitch). It does not
# change the default 24 m unit focus or the overview scale.
CORE_FOCUS_PITCH = 22.0
CORE_FOCUS_MIN_DISTANCE = 10.0
CORE_FOCUS_MAX_DISTANCE = 24.0
CORE_FOCUS_BASE_DISTANCE = 15.0
ORB_CENTRE = (0.0, 1.6, 0.0)
MID_DISTANCE = 32.0
WIDE_DISTANCE = 107.52
CLOSE_BAND = (ZOOM_MIN, 9.0)
HIVE_TARGET = (0.0, 0.0, 0.0)
_PITCH_MARKS = (
    (ZOOM_MIN, PITCH_CLOSE_DEG),
    (9.0, PITCH_CLOSE_DEG),
    (MID_DISTANCE, 36.0),
    (WIDE_DISTANCE, PITCH_WIDE_DEG),
    (ZOOM_MAX, PITCH_WIDE_DEG),
)
ZOOM_EASE_NOTCHES = 3.0

# Dock column (Iris rank 3): 360 wide, 24 from the right edge, 16 gap to the well.
DOCK_WIDTH = 360.0
DOCK_GAP = 16.0
HUD_HEADER_H = 72.0
HUD_DISPATCH_H = 48.0 + 20.0 + 12.0


def zoom_t(distance: float) -> float:
    d = max(ZOOM_MIN, min(ZOOM_MAX, float(distance)))
    return math.log(d / ZOOM_MIN) / math.log(ZOOM_MAX / ZOOM_MIN)


def core_focus_distance(view_h: float, free_w: float) -> float:
    """Metres for the coreFocus preset: max(15, 20 * viewH / freeW)."""
    height = max(1.0, float(view_h or 1.0))
    width = max(1.0, float(free_w or 1.0))
    return max(CORE_FOCUS_BASE_DISTANCE, 20.0 * height / width)


def pitch_deg(distance: float) -> float:
    d = max(ZOOM_MIN, min(ZOOM_MAX, float(distance)))
    marks = _PITCH_MARKS
    if d <= marks[0][0]:
        return float(marks[0][1])
    for i in range(1, len(marks)):
        d0, p0 = marks[i - 1]
        d1, p1 = marks[i]
        if d <= d1:
            if d0 <= 0 or d1 <= 0 or d0 == d1:
                return float(p1)
            u = math.log(d / d0) / math.log(d1 / d0)
            return float(p0) + u * (float(p1) - float(p0))
    return float(marks[-1][1])


def zoom_pose(z: float, overview_distance: float) -> tuple[float, float]:
    """Distance and pitch z wheel notches in from the default frame (mirrors
    OverseerView.qml zoomPose): an even pitch ease onto the curve's 55 deg
    wide mark over ZOOM_EASE_NOTCHES, then the approved curve."""
    d0 = float(overview_distance)
    j = min(WIDE_DISTANCE, d0)
    n = ZOOM_EASE_NOTCHES
    if z <= 0:
        return d0, OVERVIEW_PITCH_DEG
    if z < n:
        u = z / n
        return d0 * (j / d0) ** u, OVERVIEW_PITCH_DEG + (pitch_deg(j) - OVERVIEW_PITCH_DEG) * u
    d = j / ZOOM_NOTCH ** (z - n)
    return d, pitch_deg(d)


def framing_name(distance: float) -> str:
    """Name the live distance against the approved bands; do not invent a shot."""
    d = float(distance)
    if CLOSE_BAND[0] <= d <= CLOSE_BAND[1]:
        return "close"
    if 18.0 <= d <= 40.0:
        return "mid"
    if d > 40.0:
        return "wide"
    return "unclassified"


def rubber_band(distance: float) -> float:
    lo = ZOOM_MIN * (1.0 - RUBBER)
    hi = ZOOM_MAX * (1.0 + RUBBER)
    return max(lo, min(hi, float(distance)))


def settle_distance(distance: float) -> float:
    return max(ZOOM_MIN, min(ZOOM_MAX, float(distance)))


def wheel_step(distance: float, notches: float) -> float:
    next_d = float(distance) * (ZOOM_NOTCH ** float(notches))
    return rubber_band(next_d)


def cursor_dolly(
    target: tuple[float, float, float],
    pivot: tuple[float, float, float],
    d_old: float,
    d_new: float,
) -> tuple[float, float, float]:
    if not d_old:
        return target
    s = d_new / d_old
    return (
        pivot[0] + (target[0] - pivot[0]) * s,
        pivot[1] + (target[1] - pivot[1]) * s,
        pivot[2] + (target[2] - pivot[2]) * s,
    )


def camera_eye(
    distance: float,
    pitch: float | None = None,
    target: tuple[float, float, float] | None = None,
) -> tuple[float, float, float]:
    p = math.radians(pitch_deg(distance) if pitch is None else pitch)
    d = float(distance)
    tx, ty, tz = HIVE_TARGET if target is None else target
    return (float(tx), float(ty) + math.sin(p) * d, float(tz) + math.cos(p) * d)


def unit_has_geometry(unit: dict[str, Any] | None) -> bool:
    """True when the snapshot actually sent coordinates (not a default origin)."""
    if not isinstance(unit, dict):
        return False
    pos = unit.get("position")
    if isinstance(pos, (list, tuple)) and len(pos) >= 2:
        return True
    return unit.get("x") is not None or unit.get("z") is not None


def unit_view_pos(unit: dict[str, Any]) -> tuple[float, float, float]:
    pos = unit.get("position") or [unit.get("x") or 0, unit.get("y") or 0, unit.get("z") or 0]
    x, y = float(pos[0]), float(pos[1])
    z = float(pos[2]) if len(pos) > 2 else 0.0
    # Hive kinematics are Y-up: (x, height, z) maps straight into Qt Quick 3D.
    return (x, y, z)


def focus_framing(unit: dict[str, Any] | None) -> dict[str, Any] | None:
    """Local camera focus: look at the unit's snapshot position at close range."""
    if unit is None or not unit_has_geometry(unit):
        return None
    distance = CLOSE_DISTANCE
    return {
        "target": unit_view_pos(unit),
        "distance": distance,
        "pitch": pitch_deg(distance),
    }


def unit_camera_distance(unit: dict[str, Any], eye: tuple[float, float, float]) -> float:
    ux, uy, uz = unit_view_pos(unit)
    return max(0.1, math.dist((ux, uy, uz), eye))


def hud_mask_rects(
    width: int,
    height: int,
    *,
    emp: bool = False,
    badges: bool = False,
    full: bool = False,
    qml_hud: bool = False,
) -> list[tuple[int, int, int, int]]:
    """HUD plates that keep mouse events. The leftover hole is the 3D viewport."""
    w, h = int(width), int(height)
    if full:
        return [(0, 0, w, h)]
    if qml_hud:
        rects: list[tuple[int, int, int, int]] = []
    else:
        rects = [
            (0, 0, w, 86),
            (0, 0, min(440, w), h),
            (max(0, w - 460), 86, min(460, w), min(536, max(0, h - 86))),
            (0, max(0, h - 230), min(1650, w), min(230, h)),
        ]
    if emp:
        rects.append((max(0, w // 2 - 320), 72, min(640, w), 88))
    if badges:
        rects.append((max(0, w // 2 - 240), 90, min(480, w), 44))
    return rects


def _free_viewport_edges(
    width: float,
    height: float,
    inspector_open: bool,
) -> tuple[float, float, float, float]:
    # Mirrors OverseerView.freeViewportRect: full-bleed scene, 2 percent
    # margin, header text on top, Dispatch bar at the bottom, and the dock
    # column on the right only while it is open. The drawers never count.
    w = max(1.0, float(width))
    h = max(1.0, float(height))
    mx = float(round(w * 0.02))
    my = float(round(h * 0.02))
    left = mx
    top = my + HUD_HEADER_H
    right = w - ((mx + DOCK_WIDTH + DOCK_GAP) if inspector_open else mx)
    if right <= left:
        right = w
    bottom = max(top + 1.0, h - my - HUD_DISPATCH_H)
    return left, top, right, bottom


def free_viewport_shift(
    width: float,
    height: float,
    inspector_open: bool,
) -> tuple[float, float]:
    """Lens shift that centres content in the panel-free region (v5 Space)."""
    w = max(1.0, float(width))
    h = max(1.0, float(height))
    left, top, right, bottom = _free_viewport_edges(w, h, inspector_open)
    cx = (left + right) / 2.0
    cy = (top + bottom) / 2.0
    return (-(cx - w / 2.0) / w, (cy - h / 2.0) / h)


def free_viewport_center(
    width: float,
    height: float,
    inspector_open: bool,
) -> tuple[float, float]:
    """Pixel centre of the panel-free well (top-left origin)."""
    left, top, right, bottom = _free_viewport_edges(width, height, inspector_open)
    return ((left + right) / 2.0, (top + bottom) / 2.0)


def lens_shift_offset(
    distance: float,
    pitch: float,
    width: float,
    height: float,
    inspector_open: bool,
) -> tuple[float, float, float]:
    """World-space camera translation matching OverseerView.lensShiftOffset."""
    sx, sy = free_viewport_shift(width, height, inspector_open)
    p = math.radians(float(pitch))
    d = float(distance)
    vis_h = 2.0 * d * math.tan(math.radians(FOV_DEG) / 2.0)
    aspect = (float(width) / float(height)) if height > 1 and width > 1 else (2110.0 / 1306.0)
    vis_w = vis_h * aspect
    return (sx * vis_w, sy * vis_h * math.cos(p), -sy * vis_h * math.sin(p))


def project_world_to_viewport(
    world: tuple[float, float, float],
    distance: float,
    pitch: float | None,
    target: tuple[float, float, float],
    width: float,
    height: float,
    inspector_open: bool,
) -> tuple[float, float]:
    """Project a world point through the product camera (35 deg vertical + lens shift).

    Returns pixel coordinates with origin at the top-left of the view.
    """
    pdeg = pitch_deg(distance) if pitch is None else float(pitch)
    p = math.radians(pdeg)
    eye = camera_eye(distance, pdeg, target=target)
    sh = lens_shift_offset(distance, pdeg, width, height, inspector_open)
    cam = (eye[0] + sh[0], eye[1] + sh[1], eye[2] + sh[2])
    dx = float(world[0]) - cam[0]
    dy = float(world[1]) - cam[1]
    dz = float(world[2]) - cam[2]
    c, s = math.cos(p), math.sin(p)
    vx = dx
    vy = dy * c - dz * s
    vz = dy * s + dz * c
    depth = -vz
    if depth <= 1e-9:
        return (float("nan"), float("nan"))
    half = math.tan(math.radians(FOV_DEG) / 2.0)
    aspect = (float(width) / float(height)) if height > 1 and width > 1 else (2110.0 / 1306.0)
    ndc_x = vx / (depth * half * aspect)
    ndc_y = vy / (depth * half)
    px = (ndc_x * 0.5 + 0.5) * float(width)
    py = (0.5 - ndc_y * 0.5) * float(height)
    return (px, py)


def camera_evidence(
    distance: Any,
    pitch: Any,
    target: tuple[Any, Any, Any] | None = None,
    selected_id: str | None = None,
) -> dict[str, Any]:
    """Report live camera numbers only. Omit anything that was not read."""
    out: dict[str, Any] = {}
    if distance is not None:
        out["cameraDistance"] = float(distance)
        out["framing"] = framing_name(float(distance))
    if pitch is not None:
        out["cameraPitch"] = float(pitch)
    if target is not None:
        out["cameraTargetX"] = float(target[0])
        out["cameraTargetY"] = float(target[1])
        out["cameraTargetZ"] = float(target[2])
    if selected_id is not None:
        out["selectedUnitId"] = str(selected_id)
    return out


def point_in_rects(x: int, y: int, rects: list[tuple[int, int, int, int]]) -> bool:
    for rx, ry, rw, rh in rects:
        if rx <= x < rx + rw and ry <= y < ry + rh:
            return True
    return False
