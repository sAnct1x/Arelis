"""Scene geometry field builders and anchor state for the rolling-smoke fluid solver."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any

import numpy as np

from arelis.ui.persona_face import aether_geometry as geo

try:
    import cv2 as _cv2_mod
    _cv2: Any = _cv2_mod
except Exception:  # pragma: no cover - optional acceleration
    _cv2 = None


FLUID_SMOKE_ENV = "ARELIS_FLUID_SMOKE"


def fluid_smoke_enabled(config: dict[str, Any] | None = None) -> bool:
    """Whether the 2D CPU Navier-Stokes rolling smoke is enabled (default: off)."""
    raw = os.environ.get(FLUID_SMOKE_ENV, "").strip().lower()
    if raw in ("1", "true", "on", "yes"):
        return True
    if raw in ("0", "false", "off", "no"):
        return False
    ui = config.get("ui") if isinstance(config, dict) else None
    return bool(ui.get("sanctuary_smoke", False)) if isinstance(ui, dict) else False


def anchors_from_orbit_state(
    st: Any,
    width: float,
    height: float,
    aura_boost: float,
    motion_boost: float,
) -> FluidAnchors:
    """Build normalized FluidAnchors from an OrbitState instance and viewport size."""
    w = max(1.0, float(width))
    h = max(1.0, float(height))
    hub = st.hub
    feet = st.feet
    tree = st.tree
    ring = st.ring
    weather = str(st.weather or "idle")
    target = st.target or [0.0, 0.08, 0.0, 0.0, 0.0]
    form = float(target[0]) if len(target) > 0 else 0.0
    pulse = float(target[2]) if len(target) > 2 else 0.0
    energy = max(
        0.22,
        min(
            1.45,
            0.36
            + form * 0.55
            + (0.28 if weather == "speak" else 0.0)
            + aura_boost
            + motion_boost * 0.25,
        ),
    )
    return FluidAnchors(
        her_x=(
            max(0.08, min(0.95, float(hub.x()) / w))
            if st.hasHub and hub.x() > 0
            else 0.82
        ),
        her_y=(
            max(0.15, min(0.88, float(hub.y()) / h))
            if st.hasHub and hub.y() > 0
            else 0.56
        ),
        feet_x=max(0.08, min(0.95, float(feet.x()) / w)) if feet.x() > 0 else 0.78,
        feet_y=max(0.55, min(0.98, float(feet.y()) / h)) if feet.y() > 0 else 0.93,
        tree_base_x=max(0.08, min(0.92, float(tree.x()) / w)) if tree.x() > 0 else 0.34,
        tree_base_y=max(0.55, min(0.98, float(tree.y()) / h)) if tree.y() > 0 else 0.94,
        tree_crown_x=max(0.08, min(0.92, float(tree.z()) / w)) if tree.z() > 0 else 0.34,
        tree_crown_y=max(0.12, min(0.75, float(tree.w()) / h)) if tree.w() > 0 else 0.48,
        energy=energy,
        pulse=pulse,
        aspect=w / h,
        view_h=h,
        ring=(
            float(ring.x()) / w,
            float(ring.y()) / h,
            float(ring.z()) / w,
            float(ring.w()) / h,
        ),
    )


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
    field: np.ndarray,
    map_x: np.ndarray,
    map_y: np.ndarray,
    *,
    constant: bool,
    dst: np.ndarray | None = None,
) -> np.ndarray:
    if _cv2 is not None:
        border = _cv2.BORDER_CONSTANT if constant else _cv2.BORDER_REPLICATE
        return _cv2.remap(field, map_x, map_y, _cv2.INTER_LINEAR, dst=dst, borderMode=border)
    out = _remap_numpy(field, map_x, map_y)
    if dst is not None:
        np.copyto(dst, out)
        return dst
    return out


def _resize_vel(
    field: np.ndarray, dw: int, dh: int, *, dst: np.ndarray | None = None
) -> np.ndarray:
    if _cv2 is not None:
        return _cv2.resize(field, (dw, dh), dst=dst, interpolation=_cv2.INTER_LINEAR)
    sh, sw = field.shape
    xs = np.linspace(0.0, sw - 1.001, dw, dtype=np.float32)
    ys = np.linspace(0.0, sh - 1.001, dh, dtype=np.float32)
    gx, gy = np.meshgrid(xs, ys)
    out = _remap_numpy(field, gx, gy)
    if dst is not None:
        np.copyto(dst, out)
        return dst
    return out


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


_F0 = np.float32(0.0)
_F1 = np.float32(1.0)
_F2 = np.float32(2.0)
_F3 = np.float32(3.0)


def _smooth01(x: np.ndarray | float) -> Any:
    if isinstance(x, np.ndarray):
        c = x.clip(_F0, _F1)
        return (c * c * (_F3 - _F2 * c)).astype(np.float32, copy=False)
    c_f = 0.0 if x < 0.0 else (1.0 if x > 1.0 else float(x))
    return np.float32(c_f * c_f * (3.0 - 2.0 * c_f))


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


def _floor_dye_band(
    pts: np.ndarray, dw: int, dh: int, sigma: float = 2.6
) -> tuple[int, int, int, int, np.ndarray, np.ndarray] | None:
    """Rasterize & blur the floor mist strictly inside its bottom-band ROI on the dye grid."""
    pad = math.ceil(3.0 * sigma) + 3
    px = pts[:, 0] * dw
    py = pts[:, 1] * dh
    x0 = max(0, math.floor(float(px.min())) - pad)
    x1 = min(dw, math.ceil(float(px.max())) + pad + 1)
    y0 = max(0, math.floor(float(py.min())) - pad)
    y1 = min(dh, math.ceil(float(py.max())) + pad + 1)
    bw, bh = max(2, x1 - x0), max(2, y1 - y0)
    wt = np.zeros((bh, bw), dtype=np.float32)
    ss = np.zeros((bh, bw), dtype=np.float32)
    seg = np.hypot(np.diff(px), np.diff(py))
    n = max(2, int(seg.sum() * 2.0))
    arc = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.linspace(0.0, arc[-1], n)
    qx = np.interp(t, arc, px) - x0
    qy = np.interp(t, arc, py) - y0
    ix = np.clip(qx.astype(np.int32), 0, bw - 1)
    iy = np.clip(qy.astype(np.int32), 0, bh - 1)
    wt[iy, ix] = 1.0
    ss[iy, ix] = t / max(arc[-1], 1e-6)
    wb = _blur(wt, sigma)
    peak = max(float(wb.max()), 1e-6)
    mist = np.clip((wb / peak) * 1.3, 0.0, 1.0).astype(np.float32)
    ys, xs = np.nonzero(mist > 0.02)
    if not len(ys):
        return None
    sy0, sy1 = int(ys.min()), int(ys.max()) + 1
    sx0, sx1 = int(xs.min()), int(xs.max()) + 1
    s_field = np.clip(_blur(ss, sigma) / np.maximum(wb, 1e-6), 0.0, 1.0).astype(np.float32)
    return (
        y0 + sy0,
        y0 + sy1,
        x0 + sx0,
        x0 + sx1,
        mist[sy0:sy1, sx0:sx1].copy(),
        s_field[sy0:sy1, sx0:sx1].copy(),
    )


def _floor_vel_band(
    pts: np.ndarray, vw: int, vh: int, sigma: float = 2.2
) -> tuple[int, int, int, int, np.ndarray, np.ndarray, np.ndarray] | None:
    """Rasterize & blur the floor rail strictly inside its bottom-band ROI on the vel grid."""
    pad = math.ceil(3.0 * sigma) + 3
    px = pts[:, 0] * vw
    py = pts[:, 1] * vh
    x0 = max(0, math.floor(float(px.min())) - pad)
    x1 = min(vw, math.ceil(float(px.max())) + pad + 1)
    y0 = max(0, math.floor(float(py.min())) - pad)
    y1 = min(vh, math.ceil(float(py.max())) + pad + 1)
    bw, bh = max(2, x1 - x0), max(2, y1 - y0)
    wt = np.zeros((bh, bw), dtype=np.float32)
    dx = np.zeros((bh, bw), dtype=np.float32)
    dy = np.zeros((bh, bw), dtype=np.float32)
    seg = np.hypot(np.diff(px), np.diff(py))
    n = max(2, int(seg.sum() * 2.0))
    arc = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.linspace(0.0, arc[-1], n)
    qx = np.interp(t, arc, px) - x0
    qy = np.interp(t, arc, py) - y0
    tx = np.gradient(qx)
    ty = np.gradient(qy)
    tl = np.hypot(tx, ty) + 1e-6
    ix = np.clip(qx.astype(np.int32), 0, bw - 1)
    iy = np.clip(qy.astype(np.int32), 0, bh - 1)
    wt[iy, ix] = 1.0
    dx[iy, ix] = tx / tl
    dy[iy, ix] = ty / tl
    wb = _blur(wt, sigma)
    peak = max(float(wb.max()), 1e-6)
    inv = 1.0 / np.maximum(wb, 1e-6)
    weight = np.clip(wb / peak * 1.4, 0.0, 1.0).astype(np.float32)
    bx = _blur(dx, sigma) * inv
    by = _blur(dy, sigma) * inv
    bl = np.hypot(bx, by) + 1e-6
    dir_x = (bx / bl).astype(np.float32)
    dir_y = (by / bl).astype(np.float32)
    return y0, y1, x0, x1, weight, dir_x, dir_y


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
    """Tree rails/ink/tubes (rebuilt only on tree changes) & ambient drift (rebuilt on her move)."""
    r = anchors.ring
    tree_key = tuple(
        round(v, 3)
        for v in (
            anchors.tree_base_x, anchors.tree_base_y,
            anchors.tree_crown_x, anchors.tree_crown_y,
            anchors.aspect, anchors.view_h / 1000.0,
            r[0], r[1], r[2], r[3],
        )
    )
    amb_key = (round(anchors.her_x, 3), round(anchors.her_y, 3), round(anchors.aspect, 3))
    tree_changed = tree_key != solver._tree_key
    amb_changed = amb_key != solver._amb_key
    if not tree_changed and not amb_changed:
        return

    solver._geo_key = anchors.geometry_key()
    vw, vh, dw, dh = solver.vw, solver.vh, solver.dw, solver.dh

    if amb_changed:
        solver._amb_key = amb_key
        cu = (solver._gx_v + 0.5) / vw
        cv = (solver._gy_v + 0.5) / vh
        # A slow ambient sanctuary current across her torso, hips, thighs and calves toward
        # the tree, tapering off across her spine so her screen-right side billows softly.
        drift = np.exp(-np.square((cv - (anchors.her_y + 0.08)) / 0.30))
        drift *= _smooth01((cu - 0.38) / 0.26) * _smooth01((anchors.her_x + 0.005 - cu) / 0.07)
        solver._amb_v = drift.astype(np.float32)
        solver._amb_band_v = np.exp(
            -np.square((solver._uv_vy - (anchors.her_y + 0.08)) / 0.30)
        ).astype(np.float32)

    if not tree_changed:
        return

    solver._tree_key = tree_key
    solver._body_key = None
    solver._floor_key = None

    lines = geo.tree_polylines(anchors)
    solver._tree_lines = lines
    rails_v = _TreeRails(lines, vw, vh, sigma=1.6)
    solver._rail_w = np.clip(rails_v.weight * 1.6, 0.0, 1.0)
    solver._rail_x, solver._rail_y, solver._rail_s = rails_v.dir_x, rails_v.dir_y, rails_v.s
    ry, rx = np.nonzero(solver._rail_w > 1e-4)
    solver._rail_iy = ry
    solver._rail_ix = rx
    solver._rail_w1 = np.ascontiguousarray(solver._rail_w[ry, rx], dtype=np.float32)
    solver._rail_x1 = np.ascontiguousarray(solver._rail_x[ry, rx], dtype=np.float32)
    solver._rail_y1 = np.ascontiguousarray(solver._rail_y[ry, rx], dtype=np.float32)
    solver._rail_s1 = np.ascontiguousarray(solver._rail_s[ry, rx], dtype=np.float32)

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
    vband = _floor_vel_band(pts, solver.vw, solver.vh, sigma=2.2)
    if solver._fbox is not None:
        fy0, fy1, fx0, fx1 = solver._fbox
        fsl = (slice(fy0, fy1), slice(fx0, fx1))
        solver._floor_w[fsl] = 0.0
        solver._floor_x[fsl] = 0.0
        solver._floor_y[fsl] = 0.0
    if vband is not None:
        vy0, vy1, vx0, vx1, fw_box, fx_box, fy_box = vband
        solver._fbox = (vy0, vy1, vx0, vx1)
        vsl = (slice(vy0, vy1), slice(vx0, vx1))
        solver._floor_w[vsl] = fw_box
        solver._floor_x[vsl] = fx_box
        solver._floor_y[vsl] = fy_box
        ly, lx = np.nonzero(fw_box > 1e-4)
        solver._fv_iy = ly + vy0
        solver._fv_ix = lx + vx0
        solver._fv_w = np.ascontiguousarray(fw_box[ly, lx], dtype=np.float32)
        solver._fv_x = np.ascontiguousarray(fx_box[ly, lx], dtype=np.float32)
        solver._fv_y = np.ascontiguousarray(fy_box[ly, lx], dtype=np.float32)
    else:
        solver._fbox = None
        solver._fv_iy = solver._fv_ix = np.zeros(0, dtype=np.intp)
        solver._fv_w = solver._fv_x = solver._fv_y = np.zeros(0, dtype=np.float32)
    band = _floor_dye_band(pts, solver.dw, solver.dh, sigma=2.6)
    if band is not None:
        y0, y1, x0, x1, fmist, fs = band
        solver._floor_box = (y0, y1, x0, x1)
        solver._floor_mist = fmist
        solver._floor_s = fs
    else:
        solver._floor_box = None


def build_body_fields(
    solver: Any, anchors: FluidAnchors, joints: np.ndarray, *, force: bool = False
) -> None:
    """Her silhouette from her live skeleton: obstacle, slide, shedding, film, wrap alpha.

    Built only inside her padded bounding box (the dye-grid fields at half resolution,
    upsampled), rebuilding every step during active walk/dance/gesture motion so her
    gossamer dress and obstacle never lag behind her silhouette.
    """
    key = (
        tuple(np.round(joints.ravel() * 1600.0).astype(np.int64).tolist()),
        round(anchors.her_x, 4), round(anchors.her_y, 4), round(anchors.aspect, 4),
    )
    max_jvel = float(np.hypot(solver._jvel[:, 0], solver._jvel[:, 1]).max())
    moving = max_jvel > 1e-3
    fast_motion = max_jvel > 0.035
    if key == solver._body_key and not (moving or solver._body_moving):
        return
    if (
        solver._body_key is not None
        and not force
        and not fast_motion
        and solver._body_age < 2
        and key != solver._body_key
    ):
        solver._body_age += 1
        return  # slow idle sway: rebuild every other step; active motion: every step
    solver._body_key = key
    solver._body_age = 1
    solver._body_moving = moving
    body_u = float(joints[geo.PELVIS, 0])
    body_vx = float(np.median(solver._jvel[:5, 0]))
    body_vy = float(np.median(solver._jvel[:5, 1]))
    body_speed = float(math.hypot(body_vx, body_vy))
    solver._body_u = body_u
    solver._body_vx = body_vx
    solver._body_speed = body_speed
    walk_bias = float(np.clip(-body_vx * 4.5, -1.0, 1.0))
    walk_mag = abs(walk_bias)
    trail_dir = -1.0 if body_vx > 0.0 else 1.0
    vw, vh, dw, dh = solver.vw, solver.vh, solver.dw, solver.dh
    bounds = geo.body_bounds(anchors, joints, pad=0.22)

    # -- Velocity grid ---------------------------------------------------------------
    y0, y1, x0, x1 = box_bounds(bounds, vw, vh)
    prev_vbox = solver._vbox
    if prev_vbox is not None:
        py0, py1, px0, px1 = prev_vbox
        pbox = (slice(py0, py1), slice(px0, px1))
        for arr in (
            solver._solid_v, solver._nx_v, solver._ny_v, solver._slip_v,
            solver._hug_x, solver._hug_y, solver._swirl_x, solver._swirl_y,
            solver._bvx, solver._bvy, solver._carry_v,
        ):
            arr[pbox] = 0.0
        solver._vort_v[pbox] = 1.0
    solver._vbox = (y0, y1, x0, x1)
    box = (slice(y0, y1), slice(x0, x1))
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

    solver._solid_v[box] = solid
    solver._nx_v[box], solver._ny_v[box] = nx, ny
    solver._slip_v[box] = slip
    solver._hug_x[box] = hug * (tx + nx * peel) + flare_x * 0.90 + billow_x * 1.85
    solver._hug_y[box] = hug * (ty + ny * peel) + flare_y * 0.90 + billow_y * 1.15
    if walk_mag >= 0.05:
        trail_zone = (
            np.exp(-np.square(np.maximum(body, 0.0) / 0.16))
            * (1.0 - 0.65 * solid)
            * _smooth01((dy_v - (geo.BUST_TOP - 0.02)) / 0.06)
            * (1.0 - _smooth01((dy_v - 0.38) / 0.10))
        )
        solver._hug_x[box] += trail_dir * walk_mag * 1.15 * trail_zone
        solver._hug_y[box] += walk_mag * 0.22 * trail_zone
    solver._swirl_x[box] = ring * (-ey / er)
    solver._swirl_y[box] = ring * (ex / er)
    solver._bvx[box], solver._bvy[box] = bvx, bvy
    solver._carry_v[box] = np.maximum(slip, solid) * np.clip(bsp * 3.8, 0.0, 1.0) * 0.65
    # Keep vorticity gentle inside her silhouette so the front veil stays silky, while
    # letting full Kelvin-Helmholtz curls bloom in the billowing skirt train around her.
    solver._vort_v[box] = 1.0 - 0.50 * solid

    # -- Dye grid (sampled from velocity-box SDFs when covered; falls back for tiny grids) --
    prev_shell = solver._shell_box
    vy0, vy1, vx0, vx1 = solver._vbox
    y0, y1, x0, x1 = box_bounds(geo.body_bounds(anchors, joints, pad=0.09), dw, dh)
    bh, bw = y1 - y0, x1 - x0
    hw_, hh_ = max(2, bw // 3), max(2, bh // 3)
    hu = (
        x0 + (np.arange(hw_, dtype=np.float32) + np.float32(0.5)) * (bw / hw_) - np.float32(0.5)
    ) / dw
    hv = (
        y0 + (np.arange(hh_, dtype=np.float32) + np.float32(0.5)) * (bh / hh_) - np.float32(0.5)
    ) / dh
    gu, gv = np.meshgrid(hu, hv)

    def up(a: np.ndarray) -> np.ndarray:
        return _resize_vel(np.ascontiguousarray(a, dtype=np.float32), bw, bh)

    if (vx1 - vx0) >= 2 and (vy1 - vy0) >= 2:
        mx = (gu * vw - np.float32(0.5) - vx0).astype(np.float32)
        my = (gv * vh - np.float32(0.5) - vy0).astype(np.float32)
        if _cv2 is not None:
            stk = np.stack((body, sv["dress"], sv["bare"], sv["dx"], dy_v), axis=-1)
            sampled = _cv2.remap(
                stk, mx, my, _cv2.INTER_LINEAR, borderMode=_cv2.BORDER_REPLICATE
            )
            body_d = sampled[..., 0]
            dress = sampled[..., 1]
            bare = sampled[..., 2]
            dx_d = sampled[..., 3]
            dy_d = sampled[..., 4]
        else:
            body_d = _remap_numpy(body, mx, my)
            dress = _remap_numpy(sv["dress"], mx, my)
            bare = _remap_numpy(sv["bare"], mx, my)
            dx_d = _remap_numpy(sv["dx"], mx, my)
            dy_d = _remap_numpy(dy_v, mx, my)
    else:
        sh = geo.body_sdfs(anchors, gu, gv, joints)
        dress, bare, dy_d, dx_d, body_d = (
            sh["dress"], sh["bare"], sh["dy"], sh["dx"], sh["body"]
        )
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
    if walk_mag >= 0.05:
        src *= 1.0 + 0.42 * walk_mag * _smooth01((trail_dir * dx_d) / 0.045)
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

    # Cache sparse 1D active cell arrays so _inject_sources skips ~57% empty bounding-box pixels.
    sy, sx = np.nonzero(
        (solver._shell_src > 1e-4) | (solver._film > 1e-4) | (solver._pool > 1e-4)
    )
    solver._shell_iy = sy + y0
    solver._shell_ix = sx + x0
    solver._shell_src1 = np.ascontiguousarray(solver._shell_src[sy, sx], dtype=np.float32)
    solver._shell_dy1 = np.ascontiguousarray(solver._shell_dy[sy, sx], dtype=np.float32)
    solver._shell_dx1 = np.ascontiguousarray(solver._shell_dx[sy, sx], dtype=np.float32)
    solver._film1 = np.ascontiguousarray(solver._film[sy, sx], dtype=np.float32)
    solver._pool1 = np.ascontiguousarray(solver._pool[sy, sx], dtype=np.float32)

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
    alpha = solver._wrap_alpha
    if prev_shell is not None:
        sy0, sy1, sx0, sx1 = prev_shell
        alpha[sy0:sy1, sx0:sx1] = solver._tree_alpha[sy0:sy1, sx0:sx1]
    a_box = (np.clip(up(fres), 0.0, 1.0) * 255.0).astype(np.uint8)
    alpha[y0:y1, x0:x1] = np.maximum(alpha[y0:y1, x0:x1], a_box)
