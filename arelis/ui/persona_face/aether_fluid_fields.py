"""Scene geometry field builders and anchor state for the rolling-smoke fluid solver."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from arelis.ui.persona_face import aether_geometry as geo

try:
    import cv2 as _cv2_mod
    _cv2: Any = _cv2_mod
except Exception:  # pragma: no cover - optional acceleration
    _cv2 = None


@dataclass(slots=True)
class FluidAnchors:
    """Normalized [0..1] window coordinates of Arelis & the Filament tree."""

    her_x: float = 0.82
    her_y: float = 0.56
    feet_x: float = 0.78
    feet_y: float = 0.93
    tree_base_x: float = 0.34
    tree_base_y: float = 0.94
    tree_crown_x: float = 0.34
    tree_crown_y: float = 0.48
    energy: float = 0.35
    pulse: float = 0.0
    # Window shape (w / h) and height in px, and the settled orbit ring (cx, cy, rx, ry,
    # normalized): what the tree's limb Beziers (common.glsl) need to be traced exactly.
    aspect: float = 16.0 / 9.0
    view_h: float = 810.0
    ring: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def geometry_key(self) -> tuple[float, ...]:
        r = self.ring
        return tuple(
            round(v, 3)
            for v in (
                self.her_x, self.her_y, self.tree_base_x, self.tree_base_y,
                self.tree_crown_x, self.tree_crown_y, self.aspect, self.view_h / 1000.0,
                r[0], r[1], r[2], r[3],
            )
        )


def _remap_numpy(field: np.ndarray, map_x: np.ndarray, map_y: np.ndarray) -> np.ndarray:
    h, w = field.shape[:2]
    xc = np.clip(map_x, 0.0, w - 1.001)
    yc = np.clip(map_y, 0.0, h - 1.001)
    x0 = xc.astype(np.int32)
    y0 = yc.astype(np.int32)
    fx = xc - x0
    fy = yc - y0
    if field.ndim == 3:
        fx = fx[..., None]
        fy = fy[..., None]
    v00 = field[y0, x0]
    v10 = field[y0, x0 + 1]
    v01 = field[y0 + 1, x0]
    v11 = field[y0 + 1, x0 + 1]
    return (v00 * (1.0 - fx) + v10 * fx) * (1.0 - fy) + (v01 * (1.0 - fx) + v11 * fx) * fy


def _remap(
    field: np.ndarray, map_x: np.ndarray, map_y: np.ndarray, *, constant: bool
) -> np.ndarray:
    if _cv2 is not None:
        border = _cv2.BORDER_CONSTANT if constant else _cv2.BORDER_REPLICATE
        return _cv2.remap(field, map_x, map_y, _cv2.INTER_LINEAR, borderMode=border)
    return _remap_numpy(field, map_x, map_y)


def _resize_vel(field: np.ndarray, dw: int, dh: int) -> np.ndarray:
    if _cv2 is not None:
        return _cv2.resize(field, (dw, dh), interpolation=_cv2.INTER_LINEAR)
    sh, sw = field.shape
    xs = np.linspace(0.0, sw - 1.001, dw, dtype=np.float32)
    ys = np.linspace(0.0, sh - 1.001, dh, dtype=np.float32)
    gx, gy = np.meshgrid(xs, ys)
    return _remap_numpy(field, gx, gy)


def _blur(img: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur (geometry precompute only, so the NumPy fallback may be slow)."""
    if _cv2 is not None:
        return _cv2.GaussianBlur(img, (0, 0), sigmaX=sigma, sigmaY=sigma)
    r = max(1, int(sigma * 3.0))
    k = np.exp(-0.5 * (np.arange(-r, r + 1, dtype=np.float32) / sigma) ** 2)
    k /= k.sum()
    out = np.apply_along_axis(lambda m: np.convolve(m, k, mode="same"), 0, img)
    return np.apply_along_axis(lambda m: np.convolve(m, k, mode="same"), 1, out).astype(
        np.float32
    )


def _smooth01(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return (x * x * (3.0 - 2.0 * x)).astype(np.float32)


class _TreeRails:
    """The tree's limbs rasterized on a grid: weight, unit direction (base -> tip), position."""

    def __init__(
        self, lines: list[tuple[np.ndarray, float]], w: int, h: int, sigma: float
    ) -> None:
        wt = np.zeros((h, w), dtype=np.float32)
        dx = np.zeros((h, w), dtype=np.float32)
        dy = np.zeros((h, w), dtype=np.float32)
        ss = np.zeros((h, w), dtype=np.float32)
        for pts, thick in lines:
            px = pts[:, 0] * w
            py = pts[:, 1] * h
            seg = np.hypot(np.diff(px), np.diff(py))
            n = max(2, int(seg.sum() * 2.0))
            arc = np.concatenate([[0.0], np.cumsum(seg)])
            t = np.linspace(0.0, arc[-1], n)
            qx = np.interp(t, arc, px)
            qy = np.interp(t, arc, py)
            tx = np.gradient(qx)
            ty = np.gradient(qy)
            tl = np.hypot(tx, ty) + 1e-6
            ix = np.clip(qx.astype(np.int32), 0, w - 1)
            iy = np.clip(qy.astype(np.int32), 0, h - 1)
            wt[iy, ix] = np.maximum(wt[iy, ix], thick)
            dx[iy, ix] = tx / tl * thick
            dy[iy, ix] = ty / tl * thick
            ss[iy, ix] = (t / max(arc[-1], 1e-6)) * thick
        wb = _blur(wt, sigma)
        peak = max(float(wb.max()), 1e-6)
        inv = 1.0 / np.maximum(wb, 1e-6)
        self.weight = np.clip(wb / peak, 0.0, 1.0).astype(np.float32)
        bx = _blur(dx, sigma) * inv
        by = _blur(dy, sigma) * inv
        bl = np.hypot(bx, by) + 1e-6
        self.dir_x = (bx / bl).astype(np.float32)
        self.dir_y = (by / bl).astype(np.float32)
        self.s = np.clip(_blur(ss, sigma) * inv, 0.0, 1.0).astype(np.float32)


def box_bounds(
    bounds: tuple[float, float, float, float], w: int, h: int
) -> tuple[int, int, int, int]:
    u0, u1, v0, v1 = bounds
    x0 = max(1, int(u0 * w))
    x1 = min(w - 1, math.ceil(u1 * w))
    y0 = max(1, int(v0 * h))
    y1 = min(h - 1, math.ceil(v1 * h))
    return y0, max(y0 + 2, y1), x0, max(x0 + 2, x1)


def build_static_fields(solver: Any, anchors: FluidAnchors) -> None:
    """The tree's rails, ink and wrap tubes, and the ambient drift: per anchor geometry."""
    key = anchors.geometry_key()
    if key == solver._geo_key:
        return
    solver._geo_key = key
    solver._body_key = None
    solver._floor_key = None
    vw, vh, dw, dh = solver.vw, solver.vh, solver.dw, solver.dh
    cu = (solver._gx_v + 0.5) / vw
    cv = (solver._gy_v + 0.5) / vh

    # A slow ambient sanctuary current across her torso, hips, thighs and calves toward
    # the tree, tapering off across her spine so her screen-right side can billow softly
    # outward instead of being pinned flat against her right leg.
    drift = np.exp(-np.square((cv - (anchors.her_y + 0.08)) / 0.30))
    drift *= _smooth01((cu - 0.38) / 0.26) * _smooth01((anchors.her_x + 0.005 - cu) / 0.07)
    solver._amb_v = drift.astype(np.float32)

    lines = geo.tree_polylines(anchors)
    solver._tree_lines = lines
    rails_v = _TreeRails(lines, vw, vh, sigma=1.6)
    solver._rail_w = np.clip(rails_v.weight * 1.6, 0.0, 1.0)
    solver._rail_x, solver._rail_y, solver._rail_s = rails_v.dir_x, rails_v.dir_y, rails_v.s

    # Tree ink: faint, thin, along every limb (pulses travel base -> tip)
    rails_d = _TreeRails(lines, dw, dh, sigma=1.4)
    ink = np.clip(rails_d.weight * 1.25, 0.0, 1.0) * _smooth01((0.985 - solver._uv_dy) / 0.05)
    ys, xs = np.nonzero(ink > 0.02)
    if len(ys):
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        solver._ink_box = (y0, y1, x0, x1)
        solver._ink = ink[y0:y1, x0:x1].astype(np.float32)
        solver._ink_s = rails_d.s[y0:y1, x0:x1]
    else:
        solver._ink_box = None

    # Soft wrap tubes along the limbs (the foreground pass weaves smoke in front of them)
    tube = _blur(rails_d.weight, 3.2)
    tube = np.clip(tube / max(float(tube.max()), 1e-6) * 1.3, 0.0, 1.0) * 0.62
    solver._tree_alpha = np.ascontiguousarray((tube * 255.0).astype(np.uint8))
    solver._wrap_alpha = solver._tree_alpha.copy()


def track_joints(solver: Any, anchors: FluidAnchors, dt: float) -> np.ndarray:
    """Her skeleton this step, and its smoothed velocity (normalized units / s)."""
    j = solver._joints if solver._joints is not None else geo.idle_joints(anchors)
    prev = solver._jprev
    if prev is None or prev.shape != j.shape:
        solver._jvel = np.zeros_like(j)
    else:
        raw = (j - prev) / max(dt, 1e-3)
        # A whole-body jump (re-layout, first pose, figureX snap) is a teleport, not motion;
        # single snappy hand/arm gestures are clamped so they carry smoke cleanly without
        # zeroing out the rest of her skeleton.
        if float(np.median(np.abs(raw))) > 1.2:
            raw[:] = 0.0
        else:
            np.clip(raw, -2.5, 2.5, out=raw)
        solver._jvel = solver._jvel * 0.55 + raw * 0.45
    solver._jprev = j.copy()
    return j


def build_floor_fields(solver: Any, anchors: FluidAnchors, joints: np.ndarray) -> None:
    """The base: a smoke rail from her feet along the floor into the tree's roots."""
    foot = joints[[geo.L_FOOT, geo.R_FOOT]]
    key = (round(float(foot[:, 0].min()) * 80.0), round(float(foot[:, 1].max()) * 80.0))
    if key == solver._floor_key:
        return
    solver._floor_key = key
    pts = geo.floor_polyline(anchors, joints)
    solver._floor_pts = pts
    rail_v = _TreeRails([(pts, 1.0)], solver.vw, solver.vh, sigma=2.2)
    solver._floor_w = np.clip(rail_v.weight * 1.4, 0.0, 1.0)
    solver._floor_x, solver._floor_y = rail_v.dir_x, rail_v.dir_y
    rail_d = _TreeRails([(pts, 1.0)], solver.dw, solver.dh, sigma=2.6)
    mist = np.clip(rail_d.weight * 1.3, 0.0, 1.0)
    ys, xs = np.nonzero(mist > 0.02)
    if len(ys):
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        solver._floor_box = (y0, y1, x0, x1)
        solver._floor_mist = mist[y0:y1, x0:x1].astype(np.float32)
        solver._floor_s = rail_d.s[y0:y1, x0:x1]
    else:
        solver._floor_box = None


def build_body_fields(solver: Any, anchors: FluidAnchors, joints: np.ndarray) -> None:
    """Her silhouette from her live skeleton: obstacle, slide, shedding, film, wrap alpha.

    Built only inside her padded bounding box (the dye-grid fields at half resolution,
    upsampled), so it can follow her animation every other step.
    """
    key = (
        tuple(np.round(joints.ravel() * 1600.0).astype(np.int64).tolist()),
        round(anchors.her_x, 4), round(anchors.her_y, 4), round(anchors.aspect, 4),
    )
    moving = float(np.abs(solver._jvel).max()) > 1e-3
    if key == solver._body_key and not (moving or solver._body_moving):
        return
    if solver._body_key is not None and solver._body_age < 2 and key != solver._body_key:
        solver._body_age += 1
        return  # moving: rebuild every other step
    solver._body_key = key
    solver._body_age = 1
    solver._body_moving = moving
    vw, vh, dw, dh = solver.vw, solver.vh, solver.dw, solver.dh
    bounds = geo.body_bounds(anchors, joints, pad=0.22)

    # -- Velocity grid ---------------------------------------------------------------
    y0, y1, x0, x1 = box_bounds(bounds, vw, vh)
    solver._vbox = (y0, y1, x0, x1)
    cu = (solver._gx_v[y0:y1, x0:x1] + 0.5) / vw
    cv = (solver._gy_v[y0:y1, x0:x1] + 0.5) / vh
    sv = geo.body_sdfs(anchors, cu, cv, joints, solver._jvel)
    body = sv["body"]
    solid = _smooth01((0.004 - body) / 0.026)
    gy, gx = np.gradient(body)
    gl = np.hypot(gx, gy) + 1e-6
    nx = (gx / gl).astype(np.float32)
    ny = (gy / gl).astype(np.float32)
    slip = (np.exp(-np.square(np.maximum(body, 0.0) / 0.03)) * (body > -0.06)).astype(
        np.float32
    )
    dy_v = sv["dy"]
    zone = _smooth01((dy_v - geo.BUST_TOP) / 0.08)
    clear = _smooth01((sv["bare"] + 0.002) / 0.012)
    band = np.exp(-np.square((sv["dress"] - 0.020) / 0.030))
    legs_only = _smooth01((dy_v - 0.16) / 0.12)
    lower = _smooth01((dy_v + 0.05) / 0.30) * (1.0 - 0.45 * legs_only)
    hug = band * zone * clear * (0.55 + 0.45 * lower) * (1.0 - 0.35 * legs_only)
    # Tangent along her contour, leaning down-and-toward-the-tree (the ambient drift's
    # way): the film slides around her rather than dripping straight to her feet
    tx, ty = -ny, nx
    flip = (ty * 0.45 - tx) < 0.0
    tx = np.where(flip, -tx, tx)
    ty = np.where(flip, -ty, ty)
    # ... and peels gently outward off her hips & legs: a gossamer train, not a tube
    peel = 0.35 + 0.95 * _smooth01((dy_v + 0.10) / 0.25)
    # Tree-side multi-tiered skirt flare + delicate upper-back/side breeze: hips, thighs and
    # calves billow diagonally down-left while airy wisps drift smoothly off her top/sides.
    upper_left = 0.78 + 0.22 * _smooth01((dy_v + 0.04) / 0.10)
    left_flare = (
        _smooth01((-sv["dx"] - 0.030) / 0.045)
        * np.exp(-np.square(np.maximum(body, 0.0) / 0.14))
        * (1.0 - solid)
        * _smooth01((dy_v - (geo.BUST_TOP - 0.03)) / 0.06)
        * (1.0 - _smooth01((dy_v - 0.38) / 0.09))
        * upper_left
    )
    flare_x = -left_flare * (0.52 + 0.36 * _smooth01((dy_v - 0.08) / 0.16))
    flare_y = left_flare * (0.16 + 0.24 * _smooth01((dy_v - 0.08) / 0.16))
    # Airy screen-right cloak & skirt-hem billow: curves gently outward-and-downward off
    # her upper-right side, hip, thigh and calf hem so the dress flares around both legs
    # without ever pooling stagnant in the elbow-waist gap or streaking against her shin.
    upper_right = 0.75 + 0.25 * _smooth01((dy_v + 0.03) / 0.08)
    right_out = (
        _smooth01((sv["dx"] - 0.030) / 0.045)
        * np.exp(-np.square(np.maximum(body, 0.0) / 0.15))
        * (1.0 - solid)
        * _smooth01((dy_v - (geo.BUST_TOP - 0.03)) / 0.06)
        * (1.0 - _smooth01((dy_v - 0.36) / 0.09))
        * upper_right
    )
    billow_x = right_out * (0.85 + 0.35 * _smooth01((dy_v - 0.04) / 0.18))
    billow_y = right_out * (0.12 + 0.24 * _smooth01((dy_v - 0.04) / 0.18))
    # A slow current circling her torso and hips (up one flank, over, down the other)
    # so shed smoke wraps round her before it trails off toward the tree.
    ex, ey = sv["dx"], (dy_v + 0.02) * 0.48
    er = np.sqrt(ex * ex + ey * ey) + 1e-6
    ring = np.exp(-np.square((er - 0.135) / 0.075)) * (1.0 - solid)
    ring *= _smooth01((body - 0.015) / 0.05)
    ring *= _smooth01((0.36 - dy_v) / 0.12)
    ring *= 1.0 - 0.85 * _smooth01(sv["dx"] / 0.05) * _smooth01((dy_v - 0.02) / 0.12)
    # Her surface velocity in field units (she pushes and carries the smoke as she moves)
    bvx = sv["vx"] * solver._aspect / 0.22
    bvy = sv["vy"] / 0.22
    bsp = np.sqrt(bvx * bvx + bvy * bvy)

    def full(val: float) -> np.ndarray:
        return np.full((vh, vw), val, dtype=np.float32)

    solver._solid_v, solver._nx_v, solver._ny_v, solver._slip_v = (
        full(0), full(0), full(0), full(0)
    )
    solver._hug_x, solver._hug_y, solver._swirl_x, solver._swirl_y = (
        full(0), full(0), full(0), full(0)
    )
    solver._bvx, solver._bvy, solver._carry_v, solver._vort_v = (
        full(0), full(0), full(0), full(1)
    )
    box = (slice(y0, y1), slice(x0, x1))
    solver._solid_v[box] = solid
    solver._nx_v[box], solver._ny_v[box] = nx, ny
    solver._slip_v[box] = slip
    solver._hug_x[box] = hug * (tx + nx * peel) + flare_x * 0.90 + billow_x * 1.85
    solver._hug_y[box] = hug * (ty + ny * peel) + flare_y * 0.90 + billow_y * 1.15
    solver._swirl_x[box] = ring * (-ey / er)
    solver._swirl_y[box] = ring * (ex / er)
    solver._bvx[box], solver._bvy[box] = bvx, bvy
    solver._carry_v[box] = np.maximum(slip, solid) * np.clip(bsp * 3.0, 0.0, 1.0) * 0.35
    # Keep vorticity gentle inside her silhouette so the front veil stays silky, while
    # letting full Kelvin-Helmholtz curls bloom in the billowing skirt train around her.
    solver._vort_v[box] = 1.0 - 0.50 * solid

    # -- Dye grid (half resolution, upsampled) ---------------------------------------
    y0, y1, x0, x1 = box_bounds(geo.body_bounds(anchors, joints, pad=0.09), dw, dh)
    bh, bw = y1 - y0, x1 - x0
    hw_, hh_ = max(2, bw // 2), max(2, bh // 2)
    hu = (x0 + (np.arange(hw_, dtype=np.float32) + 0.5) * (bw / hw_) - 0.5) / dw
    hv = (y0 + (np.arange(hh_, dtype=np.float32) + 0.5) * (bh / hh_) - 0.5) / dh
    gu, gv = np.meshgrid(hu, hv)
    sh = geo.body_sdfs(anchors, gu, gv, joints)

    def up(a: np.ndarray) -> np.ndarray:
        return _resize_vel(np.ascontiguousarray(a, dtype=np.float32), bw, bh)

    dress, bare, dy_d, dx_d, body_d = sh["dress"], sh["bare"], sh["dy"], sh["dx"], sh["body"]
    zone_d = _smooth01((dy_d - geo.BUST_TOP) / 0.04)
    clear_d = _smooth01((bare - 0.003) / 0.016)
    # Sources may sit right beside her arms (her arms occlude the back layer anyway)
    src_clear = _smooth01((bare + 0.002) / 0.010)
    m0, m1 = geo.MIDRIFF
    midriff = _smooth01((dy_d - m0) / 0.05) * _smooth01((m1 - dy_d) / 0.05)
    lower_d = _smooth01((dy_d + 0.05) / 0.30)
    shell = np.exp(-np.square((dress - 0.010) / 0.012))
    # Shedding peaks at her hips & thighs (where the train peels off), present on her bust
    # and waist, tapering down her calves so nothing drips toward her ankles
    hip_peak = np.exp(-np.square((dy_d - 0.08) / 0.22))
    calf_fade = 1.0 - 0.35 * _smooth01((dy_d - 0.30) / 0.14)
    src = shell * zone_d * src_clear * (0.50 + 0.38 * hip_peak) * calf_fade
    src *= 1.0 - 0.30 * midriff
    # Airy, sheer smoke emerging from behind her top, bust sides, and lightly near her
    # armpits without choking the elbow-waist gap solid.
    skirt_shed = _smooth01((dy_d + 0.045) / 0.075)
    arm_gap = (
        (1.0 - _smooth01((bare - 0.008) / 0.040))
        * (1.0 - _smooth01((dy_d + 0.02) / 0.07))
    )
    src *= (0.56 + 0.44 * skirt_shed) * (1.0 - 0.30 * arm_gap)
    # Soft background shawl wisps peeking from behind her upper back & outer upper sides
    # (arms stay crisp in front because _wrap_alpha is zero over bare).
    top_band = (
        _smooth01((dy_d - (geo.BUST_TOP - 0.01)) / 0.045)
        * (1.0 - _smooth01((dy_d + 0.03) / 0.07))
    )
    shawl = (
        np.exp(-np.square((body_d - 0.012) / 0.014))
        * top_band
        * _smooth01((np.abs(dx_d) - 0.055) / 0.035)
        * (1.0 - 0.25 * _smooth01(dx_d / 0.045))
    )
    src = np.maximum(src, shawl * 0.48)
    # Screen-right flank: lighter billowing skirt hem (~52% of the tree-side train) so the
    # dress reads naturally around both legs while the sanctuary current still draws the
    # longest layered train off her left side toward the tree.
    src *= 1.0 - 0.24 * _smooth01(dx_d / 0.045) * (1.0 - _smooth01((dy_d - 0.08) / 0.08))
    src *= 1.0 - 0.54 * _smooth01(dx_d / 0.045) * _smooth01((dy_d - 0.08) / 0.09)
    # Shed mostly from her outer skirt contour, with a gentle sheer whisper across the gap
    # between her knees/calves so both legs connect as one continuous flowing dress.
    outer = _smooth01((np.abs(dx_d) - 0.05) / 0.04)
    src *= 1.0 - (1.0 - outer) * _smooth01((dy_d - 0.03) / 0.05) * 0.65
    solver._shell_box = (y0, y1, x0, x1)
    solver._shell_src = up(src)
    solver._shell_dy, solver._shell_dx = up(dy_d), up(dx_d)
    cand = np.flatnonzero((solver._shell_src > 0.35).ravel() & (solver._shell_dy < 0.16).ravel())
    if len(cand):
        solver._ember_cells = (cand // bw + y0) * dw + (cand % bw + x0)
    else:
        solver._ember_cells = np.array([y0 * dw + x0], dtype=np.int64)

    # Sheer film across her front (inside her dress silhouette, richer toward her outer
    # contour and draped across her pelvis/hips/upper thighs, her midriff bare): the
    # porous body thins it each step, so it stays gossamer.
    skirt_band = _smooth01((dy_d + 0.03) / 0.05) * (1.0 - _smooth01((dy_d - 0.16) / 0.10))
    film = (1.0 - np.exp(-np.square(np.minimum(dress, 0.0) / 0.020))) * (dress < 0.0)
    film_in = 0.40 + 0.32 * skirt_band
    film_edge = np.exp(-np.square(np.minimum(dress, 0.0) / 0.045))
    film = film * (film_in + (1.0 - film_in) * film_edge)
    solver._film = up(film * zone_d * clear_d * (1.0 - midriff) * (0.52 + 0.56 * lower_d))

    # Mist pooling round her feet on the floor (the base she stands in)
    pool = np.zeros_like(dress)
    hh = geo.her_height(anchors)
    for fi in (geo.L_FOOT, geo.R_FOOT):
        fu, fv = joints[fi]
        fv = fv + 0.050 * hh
        du = (gu - fu) * anchors.aspect / hh
        dv = (gv - fv) / hh
        pool = np.maximum(pool, np.exp(-(np.square(du / 0.075) + np.square(dv / 0.018))))
    solver._pool = up(pool * _smooth01(body_d / 0.01))

    # Porous body: only a sheer film of smoke survives across her front; stagnant pockets
    # between her inner lower legs clear gently so smoke never smears into drips there.
    solid_d = _smooth01((-0.004 - body_d) / 0.03)
    pocket = np.exp(-np.square(np.maximum(body_d, 0.0) / 0.032)) * (1.0 - solid_d)
    pocket *= _smooth01((dy_d - 0.14) / 0.10) * (1.0 - _smooth01((dy_d - 0.40) / 0.06))
    pocket *= 1.0 - 0.65 * outer
    arm_pocket = (
        (1.0 - solid_d)
        * (1.0 - _smooth01((bare - 0.005) / 0.050))
        * (1.0 - _smooth01((dress - 0.005) / 0.050))
        * (1.0 - _smooth01((dy_d + 0.02) / 0.07))
    )
    solver._thin_box = up(
        1.0 - 0.068 * solid_d - 0.032 * pocket - 0.030 * arm_pocket
    )[..., None]

    # Foreground wrap alpha: a Fresnel-like shell of her dress silhouette -- sheer across
    # the front of her curves, richest hugging her outer contour, fading off past it --
    # never over her face or arms, her midriff bare (plus the tree's tubes).
    in_floor = 0.34 + 0.46 * skirt_band
    inside = in_floor + (1.0 - in_floor) * np.exp(-np.square(np.minimum(dress, 0.0) / 0.032))
    outside = np.exp(-np.square(np.maximum(dress, 0.0) / 0.034))
    fres = np.where(dress < 0.0, inside, outside)
    core = _smooth01(-dress / 0.025)
    fres = fres * (1.0 - 0.85 * midriff * core) * zone_d * clear_d
    alpha = solver._tree_alpha.copy()
    a_box = (np.clip(up(fres), 0.0, 1.0) * 255.0).astype(np.uint8)
    alpha[y0:y1, x0:x1] = np.maximum(alpha[y0:y1, x0:x1], a_box)
    solver._wrap_alpha = alpha
