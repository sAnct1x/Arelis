"""Real-time float32 Navier-Stokes + Fedkiw Vorticity Confinement rolling-smoke solver.

Computes slow-motion, hypnotic incompressible fluid dynamics (semi-Lagrangian velocity
advection, Fedkiw vorticity confinement for organic Kelvin-Helmholtz smoke curls, warm-started
Jacobi pressure projection, and sharpness-preserving MacCormack advection of a 3-channel
rolling-smoke density field) plus velocity-coupled luminous embers that ride the exact same
fluid currents and continuously feed delicate wisps back into the smoke.

The field *sees* the scene (aether_geometry.py):

* Arelis's silhouette is a soft, porous, free-slip obstacle. Ambient currents part around
  her, a thin boundary layer slides down her contour and peels off her hips and legs as a
  gossamer train; smoke is shed from her outline (never from point emitters on her body),
  and only a sheer film seeps across her front.
* The Filament Tree's trunk and 11 limbs (the exact common.glsl Beziers) are guide rails:
  a slow current runs up the trunk and out along every limb, fed by faint ink along them.

The texture's alpha channel carries the foreground wrap mask (a Fresnel-like shell of her
dress silhouette, clear over her face, arms and midriff, plus soft tubes along the limbs),
so ``orbit/fluid_wrap.frag`` hugs her real form with no extra uniforms.

Runs on a dedicated background daemon thread (~30 FPS, 0.0 ms GUI thread cost; ~10-15 ms/step
via OpenCV AVX2 C++, with a pure-NumPy fallback).
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from arelis.ui.persona_face import aether_geometry as geo

try:
    import cv2 as _cv2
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


class NavierStokesSilkSolver:
    """Float32 2D slow-motion rolling-smoke Navier-Stokes + velocity-coupled ember solver."""

    _EMBER_COUNT = 300

    def __init__(
        self,
        vel_w: int = 192,
        vel_h: int = 108,
        dye_w: int = 640,
        dye_h: int = 360,
    ) -> None:
        self.vw, self.vh = vel_w, vel_h
        self.dw, self.dh = dye_w, dye_h
        self.vx = np.zeros((vel_h, vel_w), dtype=np.float32)
        self.vy = np.zeros((vel_h, vel_w), dtype=np.float32)
        self.p = np.zeros((vel_h, vel_w), dtype=np.float32)
        self.dye = np.zeros((dye_h, dye_w, 3), dtype=np.float32)

        self._gx_v, self._gy_v = np.meshgrid(
            np.arange(vel_w, dtype=np.float32),
            np.arange(vel_h, dtype=np.float32),
        )
        self._gx_d, self._gy_d = np.meshgrid(
            np.arange(dye_w, dtype=np.float32),
            np.arange(dye_h, dtype=np.float32),
        )
        self._uv_vx = self._gx_v / float(vel_w)
        self._uv_vy = self._gy_v / float(vel_h)
        self._uv_dx = self._gx_d / float(dye_w)
        self._uv_dy = self._gy_d / float(dye_h)
        self._aspect = float(vel_w) / float(vel_h)

        # Wide smoothstep perimeter mask (extra generous at top so rising tree smoke blooms softly)
        bx = np.clip(self._uv_dx / 0.06, 0.0, 1.0) * np.clip((1.0 - self._uv_dx) / 0.05, 0.0, 1.0)
        by = np.clip(self._uv_dy / 0.16, 0.0, 1.0) * np.clip((1.0 - self._uv_dy) / 0.04, 0.0, 1.0)
        bx = bx * bx * (3.0 - 2.0 * bx)
        by = by * by * (3.0 - 2.0 * by)
        self._edge_mask = (bx * by)[..., None].astype(np.float32)
        self._decay = np.array([0.9965, 0.9948, 0.9922], dtype=np.float32)

        # Scene geometry (built lazily per anchor geometry: her silhouette + the tree rails)
        self._geo_key: tuple[float, ...] | None = None
        self._wrap_alpha = np.zeros((dye_h, dye_w), dtype=np.uint8)
        self._tree_alpha = self._wrap_alpha
        # Her live skeleton (None: her idle pose), its last step and smoothed velocity
        self._joints: np.ndarray | None = None
        self._jprev: np.ndarray | None = None
        self._jvel = np.zeros((len(geo.JOINT_NAMES), 2), dtype=np.float64)
        self._body_key: object = None
        self._body_age = 0
        self._body_moving = False
        self._floor_key: object = None

        # Unified fluid-coupled luminous embers: ride (vx, vy) and feed delicate wisps into dye
        self._rng = np.random.default_rng(42)
        n = self._EMBER_COUNT
        self._epx = np.zeros(n, dtype=np.float32)
        self._epy = np.zeros(n, dtype=np.float32)
        self._eage = self._rng.uniform(0.0, 1.0, size=n).astype(np.float32)
        self._elife = self._rng.uniform(4.5, 11.0, size=n).astype(np.float32)
        self._ephase = self._rng.uniform(0.0, math.tau, size=n).astype(np.float32)
        self._ebright = self._rng.uniform(0.45, 1.0, size=n).astype(np.float32)
        self._embers_init = False

        self.sim_time = 0.0

    # ---- Scene geometry ---------------------------------------------------------------------

    def set_joints(self, joints: np.ndarray | None) -> None:
        """Her live skeleton (17, 2) in normalized window coords; None: her idle pose."""
        if joints is None:
            self._joints = None
            return
        j = np.asarray(joints, dtype=np.float64).reshape(-1, 2)
        if j.shape[0] != len(geo.JOINT_NAMES) or not np.isfinite(j).all():
            return
        self._joints = j

    def _box(
        self, bounds: tuple[float, float, float, float], w: int, h: int
    ) -> tuple[int, int, int, int]:
        u0, u1, v0, v1 = bounds
        x0 = max(1, int(u0 * w))
        x1 = min(w - 1, math.ceil(u1 * w))
        y0 = max(1, int(v0 * h))
        y1 = min(h - 1, math.ceil(v1 * h))
        return y0, max(y0 + 2, y1), x0, max(x0 + 2, x1)

    def _build_static(self, anchors: FluidAnchors) -> None:
        """The tree's rails, ink and wrap tubes, and the ambient drift: per anchor geometry."""
        key = anchors.geometry_key()
        if key == self._geo_key:
            return
        self._geo_key = key
        self._body_key = None
        self._floor_key = None
        vw, vh, dw, dh = self.vw, self.vh, self.dw, self.dh
        cu = (self._gx_v + 0.5) / vw
        cv = (self._gy_v + 0.5) / vh

        # A slow ambient sanctuary current across her torso, hips, thighs and calves toward
        # the tree, tapering off across her spine so her screen-right side can billow softly
        # outward instead of being pinned flat against her right leg.
        drift = np.exp(-np.square((cv - (anchors.her_y + 0.08)) / 0.30))
        drift *= _smooth01((cu - 0.38) / 0.26) * _smooth01((anchors.her_x + 0.005 - cu) / 0.07)
        self._amb_v = drift.astype(np.float32)

        lines = geo.tree_polylines(anchors)
        self._tree_lines = lines
        rails_v = _TreeRails(lines, vw, vh, sigma=1.6)
        self._rail_w = np.clip(rails_v.weight * 1.6, 0.0, 1.0)
        self._rail_x, self._rail_y, self._rail_s = rails_v.dir_x, rails_v.dir_y, rails_v.s

        # Tree ink: faint, thin, along every limb (pulses travel base -> tip)
        rails_d = _TreeRails(lines, dw, dh, sigma=1.4)
        ink = np.clip(rails_d.weight * 1.25, 0.0, 1.0) * _smooth01((0.985 - self._uv_dy) / 0.05)
        ys, xs = np.nonzero(ink > 0.02)
        if len(ys):
            y0, y1 = int(ys.min()), int(ys.max()) + 1
            x0, x1 = int(xs.min()), int(xs.max()) + 1
            self._ink_box: tuple[int, int, int, int] | None = (y0, y1, x0, x1)
            self._ink = ink[y0:y1, x0:x1].astype(np.float32)
            self._ink_s = rails_d.s[y0:y1, x0:x1]
        else:
            self._ink_box = None

        # Soft wrap tubes along the limbs (the foreground pass weaves smoke in front of them)
        tube = _blur(rails_d.weight, 3.2)
        tube = np.clip(tube / max(float(tube.max()), 1e-6) * 1.3, 0.0, 1.0) * 0.62
        self._tree_alpha = np.ascontiguousarray((tube * 255.0).astype(np.uint8))
        self._wrap_alpha = self._tree_alpha.copy()

    def _track_joints(self, anchors: FluidAnchors, dt: float) -> np.ndarray:
        """Her skeleton this step, and its smoothed velocity (normalized units / s)."""
        j = self._joints if self._joints is not None else geo.idle_joints(anchors)
        prev = self._jprev
        if prev is None or prev.shape != j.shape:
            self._jvel = np.zeros_like(j)
        else:
            raw = (j - prev) / max(dt, 1e-3)
            # A whole-body jump (re-layout, first pose, figureX snap) is a teleport, not motion;
            # single snappy hand/arm gestures are clamped so they carry smoke cleanly without
            # zeroing out the rest of her skeleton.
            if float(np.median(np.abs(raw))) > 1.2:
                raw[:] = 0.0
            else:
                np.clip(raw, -2.5, 2.5, out=raw)
            self._jvel = self._jvel * 0.55 + raw * 0.45
        self._jprev = j.copy()
        return j

    def _build_floor(self, anchors: FluidAnchors, joints: np.ndarray) -> None:
        """The base: a smoke rail from her feet along the floor into the tree's roots."""
        foot = joints[[geo.L_FOOT, geo.R_FOOT]]
        key = (round(float(foot[:, 0].min()) * 80.0), round(float(foot[:, 1].max()) * 80.0))
        if key == self._floor_key:
            return
        self._floor_key = key
        pts = geo.floor_polyline(anchors, joints)
        self._floor_pts = pts
        rail_v = _TreeRails([(pts, 1.0)], self.vw, self.vh, sigma=2.2)
        self._floor_w = np.clip(rail_v.weight * 1.4, 0.0, 1.0)
        self._floor_x, self._floor_y = rail_v.dir_x, rail_v.dir_y
        rail_d = _TreeRails([(pts, 1.0)], self.dw, self.dh, sigma=2.6)
        mist = np.clip(rail_d.weight * 1.3, 0.0, 1.0)
        ys, xs = np.nonzero(mist > 0.02)
        if len(ys):
            y0, y1 = int(ys.min()), int(ys.max()) + 1
            x0, x1 = int(xs.min()), int(xs.max()) + 1
            self._floor_box: tuple[int, int, int, int] | None = (y0, y1, x0, x1)
            self._floor_mist = mist[y0:y1, x0:x1].astype(np.float32)
            self._floor_s = rail_d.s[y0:y1, x0:x1]
        else:
            self._floor_box = None

    def _build_body(self, anchors: FluidAnchors, joints: np.ndarray) -> None:
        """Her silhouette from her live skeleton: obstacle, slide, shedding, film, wrap alpha.

        Built only inside her padded bounding box (the dye-grid fields at half resolution,
        upsampled), so it can follow her animation every other step.
        """
        key = (
            tuple(np.round(joints.ravel() * 1600.0).astype(np.int64).tolist()),
            round(anchors.her_x, 4), round(anchors.her_y, 4), round(anchors.aspect, 4),
        )
        moving = float(np.abs(self._jvel).max()) > 1e-3
        if key == self._body_key and not (moving or self._body_moving):
            return
        if self._body_key is not None and self._body_age < 2 and key != self._body_key:
            self._body_age += 1
            return  # moving: rebuild every other step
        self._body_key = key
        self._body_age = 1
        self._body_moving = moving
        vw, vh, dw, dh = self.vw, self.vh, self.dw, self.dh
        bounds = geo.body_bounds(anchors, joints, pad=0.22)

        # -- Velocity grid ---------------------------------------------------------------
        y0, y1, x0, x1 = self._box(bounds, vw, vh)
        self._vbox = (y0, y1, x0, x1)
        cu = (self._gx_v[y0:y1, x0:x1] + 0.5) / vw
        cv = (self._gy_v[y0:y1, x0:x1] + 0.5) / vh
        sv = geo.body_sdfs(anchors, cu, cv, joints, self._jvel)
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
        bvx = sv["vx"] * self._aspect / 0.22
        bvy = sv["vy"] / 0.22
        bsp = np.sqrt(bvx * bvx + bvy * bvy)

        def full(val: float) -> np.ndarray:
            return np.full((vh, vw), val, dtype=np.float32)

        self._solid_v, self._nx_v, self._ny_v, self._slip_v = full(0), full(0), full(0), full(0)
        self._hug_x, self._hug_y, self._swirl_x, self._swirl_y = full(0), full(0), full(0), full(0)
        self._bvx, self._bvy, self._carry_v, self._vort_v = full(0), full(0), full(0), full(1)
        box = (slice(y0, y1), slice(x0, x1))
        self._solid_v[box] = solid
        self._nx_v[box], self._ny_v[box] = nx, ny
        self._slip_v[box] = slip
        self._hug_x[box] = hug * (tx + nx * peel) + flare_x * 0.90 + billow_x * 1.85
        self._hug_y[box] = hug * (ty + ny * peel) + flare_y * 0.90 + billow_y * 1.15
        self._swirl_x[box] = ring * (-ey / er)
        self._swirl_y[box] = ring * (ex / er)
        self._bvx[box], self._bvy[box] = bvx, bvy
        self._carry_v[box] = np.maximum(slip, solid) * np.clip(bsp * 3.0, 0.0, 1.0) * 0.35
        # Keep vorticity gentle inside her silhouette so the front veil stays silky, while
        # letting full Kelvin-Helmholtz curls bloom in the billowing skirt train around her.
        self._vort_v[box] = 1.0 - 0.50 * solid

        # -- Dye grid (half resolution, upsampled) ---------------------------------------
        y0, y1, x0, x1 = self._box(geo.body_bounds(anchors, joints, pad=0.09), dw, dh)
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
        self._shell_box: tuple[int, int, int, int] | None = (y0, y1, x0, x1)
        self._shell_src = up(src)
        self._shell_dy, self._shell_dx = up(dy_d), up(dx_d)
        cand = np.flatnonzero((self._shell_src > 0.35).ravel() & (self._shell_dy < 0.16).ravel())
        if len(cand):
            self._ember_cells = (cand // bw + y0) * dw + (cand % bw + x0)
        else:
            self._ember_cells = np.array([y0 * dw + x0], dtype=np.int64)

        # Sheer film across her front (inside her dress silhouette, richer toward her outer
        # contour and draped across her pelvis/hips/upper thighs, her midriff bare): the
        # porous body thins it each step, so it stays gossamer.
        skirt_band = _smooth01((dy_d + 0.03) / 0.05) * (1.0 - _smooth01((dy_d - 0.16) / 0.10))
        film = (1.0 - np.exp(-np.square(np.minimum(dress, 0.0) / 0.020))) * (dress < 0.0)
        film_in = 0.40 + 0.32 * skirt_band
        film_edge = np.exp(-np.square(np.minimum(dress, 0.0) / 0.045))
        film = film * (film_in + (1.0 - film_in) * film_edge)
        self._film = up(film * zone_d * clear_d * (1.0 - midriff) * (0.52 + 0.56 * lower_d))

        # Mist pooling round her feet on the floor (the base she stands in)
        pool = np.zeros_like(dress)
        hh = geo.her_height(anchors)
        for fi in (geo.L_FOOT, geo.R_FOOT):
            fu, fv = joints[fi]
            fv = fv + 0.050 * hh
            du = (gu - fu) * anchors.aspect / hh
            dv = (gv - fv) / hh
            pool = np.maximum(pool, np.exp(-(np.square(du / 0.075) + np.square(dv / 0.018))))
        self._pool = up(pool * _smooth01(body_d / 0.01))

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
        self._thin_box = up(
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
        alpha = self._tree_alpha.copy()
        a_box = (np.clip(up(fres), 0.0, 1.0) * 255.0).astype(np.uint8)
        alpha[y0:y1, x0:x1] = np.maximum(alpha[y0:y1, x0:x1], a_box)
        self._wrap_alpha = alpha

    # ---- Embers -------------------------------------------------------------------------------

    def _respawn_embers(self, mask: np.ndarray, anchors: FluidAnchors) -> None:
        idx = np.nonzero(mask)[0]
        count = len(idx)
        if count == 0:
            return
        # 48% shed off her contour, 26% along the floor rail, 26% along the tree's limbs
        u = self._rng.random(count)
        px = np.empty(count, dtype=np.float32)
        py = np.empty(count, dtype=np.float32)

        dress = u < 0.48
        river = (u >= 0.48) & (u < 0.74)
        tree = u >= 0.74

        nd = int(dress.sum())
        if nd:
            cells = self._rng.choice(self._ember_cells, nd)
            px[dress] = (cells % self.dw) / float(self.dw)
            py[dress] = (cells // self.dw) / float(self.dh)
        nr = int(river.sum())
        if nr:
            fp = self._floor_pts
            k = self._rng.integers(0, len(fp), nr)
            px[river] = fp[k, 0] + self._rng.normal(0.0, 0.004, nr)
            py[river] = fp[k, 1] - self._rng.uniform(0.0, 0.035, nr)
        nt = int(tree.sum())
        if nt:
            lines = self._tree_lines
            pick = self._rng.integers(0, len(lines), nt)
            tx = np.empty(nt, dtype=np.float32)
            ty = np.empty(nt, dtype=np.float32)
            for k, li in enumerate(pick):
                pts = lines[int(li)][0]
                j = int(self._rng.integers(0, len(pts)))
                tx[k], ty[k] = pts[j, 0], pts[j, 1]
            px[tree] = tx + self._rng.normal(0.0, 0.006, nt)
            py[tree] = ty + self._rng.normal(0.0, 0.008, nt)

        self._epx[idx] = np.clip(px, 0.04, 0.96)
        self._epy[idx] = np.clip(py, 0.06, 0.96)
        self._eage[idx] = 0.0
        self._elife[idx] = self._rng.uniform(5.0, 12.0, count).astype(np.float32)

    def _step_embers(self, anchors: FluidAnchors, dt: float) -> None:
        if not self._embers_init:
            self._respawn_embers(np.ones(self._EMBER_COUNT, dtype=bool), anchors)
            self._eage[:] = self._rng.uniform(0.0, 0.95, self._EMBER_COUNT).astype(np.float32)
            self._embers_init = True

        # Bilinear sample of the live Navier-Stokes velocity field at each ember's location
        gx = np.clip(self._epx * (self.vw - 1), 0.0, self.vw - 1.001)
        gy = np.clip(self._epy * (self.vh - 1), 0.0, self.vh - 1.001)
        ix = gx.astype(np.int32)
        iy = gy.astype(np.int32)
        fx = gx - ix
        fy = gy - iy

        evx = (
            (self.vx[iy, ix] * (1.0 - fx) + self.vx[iy, ix + 1] * fx) * (1.0 - fy)
            + (self.vx[iy + 1, ix] * (1.0 - fx) + self.vx[iy + 1, ix + 1] * fx) * fy
        )
        evy = (
            (self.vy[iy, ix] * (1.0 - fx) + self.vy[iy, ix + 1] * fx) * (1.0 - fy)
            + (self.vy[iy + 1, ix] * (1.0 - fx) + self.vy[iy + 1, ix + 1] * fx) * fy
        )

        # Match the slow-motion smoke advection rate + tiny buoyant meander
        step_x = dt * 0.21 / self._aspect
        step_y = dt * 0.21
        self._epx += evx * step_x + np.cos(self.sim_time * 0.55 + self._ephase) * 0.0014 * dt
        self._epy += evy * step_y - 0.0030 * dt
        self._eage += dt / self._elife

        # Embers gently feed fine luminous wisps directly back into the rolling smoke!
        alive = (
            (self._eage < 1.0)
            & (self._epx > 0.03)
            & (self._epx < 0.97)
            & (self._epy > 0.04)
            & (self._epy < 0.97)
        )
        if np.any(alive):
            ax = (self._epx[alive] * (self.dw - 3) + 1).astype(np.int32)
            ay = (self._epy[alive] * (self.dh - 3) + 1).astype(np.int32)
            fade = np.sin(np.clip(self._eage[alive], 0.0, 1.0) * math.pi)
            feed = (fade * self._ebright[alive] * dt * 0.30).astype(np.float32)
            np.add.at(self.dye, (ay, ax, 0), feed * 0.72)
            np.add.at(self.dye, (ay, ax, 1), feed * 0.58)
            np.add.at(self.dye, (ay, ax, 2), feed * 0.28)
            np.add.at(self.dye, (ay, ax - 1, 0), feed * 0.28)
            np.add.at(self.dye, (ay, ax + 1, 0), feed * 0.28)
            np.add.at(self.dye, (ay - 1, ax, 1), feed * 0.24)
            np.add.at(self.dye, (ay + 1, ax, 1), feed * 0.24)

        dead = ~alive
        if np.any(dead):
            self._respawn_embers(dead, anchors)

    # ---- Forces & sources --------------------------------------------------------------------

    def _splat_vel(
        self,
        cx: float,
        cy: float,
        fx: float,
        fy: float,
        radius: float,
    ) -> None:
        rx = max(2, int(radius * self.vw / self._aspect * 3.2))
        ry = max(2, int(radius * self.vh * 3.2))
        icx = int(cx * self.vw)
        icy = int(cy * self.vh)
        x0, x1 = max(1, icx - rx), min(self.vw - 1, icx + rx + 1)
        y0, y1 = max(1, icy - ry), min(self.vh - 1, icy + ry + 1)
        if x0 >= x1 or y0 >= y1:
            return
        dx = (self._uv_vx[y0:y1, x0:x1] - cx) * self._aspect
        dy = self._uv_vy[y0:y1, x0:x1] - cy
        w = np.exp(-(dx * dx + dy * dy) / max(radius * radius, 1e-6))
        self.vx[y0:y1, x0:x1] += fx * w
        self.vy[y0:y1, x0:x1] += fy * w

    def _inject_sources(self, anchors: FluidAnchors, dt: float) -> None:
        # Slow-motion time clock: hypnotic, dreamy underwater / zero-G smoke pace
        t = self.sim_time * 0.34
        gain = 0.72 + 0.36 * anchors.energy + 0.38 * anchors.pulse

        # 1. Smoke shed off her actual contour (bust sides, waist, hips, thighs, calves): soft
        #    pulses slide down her outline as discrete wisps, never a jet from one point.
        if self._shell_box is not None:
            y0, y1, x0, x1 = self._shell_box
            dyb, dxb = self._shell_dy, self._shell_dx
            side = np.sign(dxb)
            p1 = 0.5 + 0.5 * np.sin(dyb * 42.0 - t * 2.4 + side * 1.9)
            p2 = 0.5 + 0.5 * np.sin(dyb * 18.0 + t * 1.1 + dxb * 24.0)
            p3 = 0.5 + 0.5 * np.sin(dyb * 72.0 - t * 3.1 - dxb * 16.0)
            mod = p1 * p1 * (0.28 + 0.48 * p2 + 0.24 * p3)
            amt = self._shell_src * mod * (gain * dt * 1.42)
            breath = 0.5 + 0.5 * math.sin(t * 0.8)
            sub = self.dye[y0:y1, x0:x1]
            sub[..., 0] += amt * (0.95 - 0.08 * breath)
            sub[..., 1] += amt * (0.58 + 0.16 * p2)
            sub[..., 2] += amt * (0.18 + 0.12 * breath)
            # Gossamer ribbons wrapping round her: helical bands sweep across her front from
            # her right flank to her left (where they join the train), as if circling her body
            drape = 1.4 * np.sin(dyb * 7.0 + t * 0.35)
            fold1 = 0.5 + 0.5 * np.sin(dxb * 48.0 + dyb * 24.0 + t * 1.85 + drape)
            fold2 = 0.5 + 0.5 * np.sin(dxb * 30.0 - dyb * 34.0 + t * 1.25 - drape * 0.6)
            ribbons = 0.70 * (fold1 * fold1 * fold1) + 0.30 * (fold2 * fold2 * fold2)
            famt = self._film * (0.18 + 0.82 * ribbons) * (gain * dt * 2.55)
            sub[..., 0] += famt * 0.92
            sub[..., 1] += famt * 0.54
            sub[..., 2] += famt * 0.16

        # 2. Faint ink along every limb of the tree, pulses drifting base -> tip like ink
        #    rising lazily through still water.
        if self._ink_box is not None:
            y0, y1, x0, x1 = self._ink_box
            q = 0.5 + 0.5 * np.sin(self._ink_s * 21.0 - t * 1.25)
            amt = self._ink * (0.30 + 0.70 * q * q * q) * (gain * dt * 0.62)
            sub = self.dye[y0:y1, x0:x1]
            sub[..., 0] += amt * 0.66
            sub[..., 1] += amt * 0.80
            sub[..., 2] += amt * 0.40

        # 3. The base: a low mist gliding along the floor from her feet into the tree's roots
        #    (pulses travel toward the tree), and soft mist pooling round her feet.
        if self._floor_box is not None:
            y0, y1, x0, x1 = self._floor_box
            q = 0.5 + 0.5 * np.sin(self._floor_s * 17.0 - t * 1.5)
            amt = self._floor_mist * (0.35 + 0.65 * q * q) * (gain * dt * 0.34)
            sub = self.dye[y0:y1, x0:x1]
            sub[..., 0] += amt * 0.78
            sub[..., 1] += amt * 0.62
            sub[..., 2] += amt * 0.30
        if self._shell_box is not None:
            y0, y1, x0, x1 = self._shell_box
            pq = 0.6 + 0.4 * math.sin(t * 0.9)
            pamt = self._pool * (pq * gain * dt * 0.55)
            sub = self.dye[y0:y1, x0:x1]
            sub[..., 0] += pamt * 0.80
            sub[..., 1] += pamt * 0.60
            sub[..., 2] += pamt * 0.30

        # 4. Gentle slow mid-sanctuary rotational eddies so curls fold organically across 16:9
        s1x = 0.58 + 0.05 * math.sin(t * 0.28)
        s1y = 0.58 + 0.07 * math.cos(t * 0.32)
        ang1 = t * 0.42
        self._splat_vel(
            s1x, s1y, math.cos(ang1) * 0.20 * dt * 1.5, math.sin(ang1) * 0.20 * dt * 1.5, 0.100
        )
        s2x = 0.16 + 0.05 * math.cos(t * 0.25)
        s2y = 0.50 + 0.08 * math.sin(t * 0.30)
        ang2 = -t * 0.38 + 1.4
        self._splat_vel(
            s2x, s2y, math.cos(ang2) * 0.16 * dt * 1.5, math.sin(ang2) * 0.16 * dt * 1.5, 0.105
        )
        s3x = 0.69 + 0.04 * math.sin(t * 0.31 + 1.1)
        s3y = 0.73 + 0.05 * math.cos(t * 0.27)
        ang3 = -t * 0.45 + 0.8
        self._splat_vel(
            s3x, s3y, math.cos(ang3) * 0.15 * dt * 1.5, math.sin(ang3) * 0.15 * dt * 1.5, 0.085
        )

        # 5. Ambient drift through her (parted by her silhouette) + her boundary-layer slide
        # A slow underwater current: mostly toward the tree, now and then easing back
        sway = 0.45 + 0.55 * math.sin(self.sim_time * 0.045 + 0.6)
        self.vx -= self._amb_v * (0.46 * sway * gain * dt)
        self.vy += self._amb_v * (0.10 * math.sin(t * 0.37) * dt)
        hug_k = 0.16 * gain * dt
        self.vx += self._hug_x * hug_k
        self.vy += self._hug_y * hug_k
        swirl_k = (0.30 + 0.12 * math.sin(t * 0.55)) * gain * dt
        self.vx += self._swirl_x * swirl_k
        self.vy += self._swirl_y * swirl_k

        # 6. Tree rails: relax the flow toward a slow current up the trunk and out each limb,
        #    weaving gently from side to side (~30% slower than the old spiral emitters).
        rw = self._rail_w
        weave = 0.09 * np.sin(self._rail_s * 13.0 - t * 0.9)
        tgt_x = self._rail_x * 0.30 - self._rail_y * weave
        tgt_y = self._rail_y * 0.30 + self._rail_x * weave
        relax = rw * min(1.0, 1.4 * dt)
        self.vx += (tgt_x - self.vx) * relax
        self.vy += (tgt_y - self.vy) * relax

        # 7. Floor rail: the base's mist glides slowly toward the roots and rises into the trunk
        fw = self._floor_w * min(1.0, 1.2 * dt)
        self.vx += (self._floor_x * 0.24 - self.vx) * fw
        self.vy += (self._floor_y * 0.24 - self.vy) * fw

    def _apply_obstacle(self) -> None:
        """Her silhouette as a soft porous free-slip obstacle that moves with her.

        Relative to her surface velocity: smoke slips round her, cannot pass into her, and
        near her is carried along as she moves (so it stays wrapped to her animation).
        """
        bvx, bvy = self._bvx, self._bvy
        rvx = self.vx - bvx
        rvy = self.vy - bvy
        vn = rvx * self._nx_v + rvy * self._ny_v
        inward = np.minimum(vn, 0.0) * self._slip_v
        rvx -= inward * self._nx_v
        rvy -= inward * self._ny_v
        keep = (1.0 - 0.82 * self._solid_v) * (1.0 - self._carry_v)
        self.vx = bvx + rvx * keep
        self.vy = bvy + rvy * keep

    def step(self, anchors: FluidAnchors, dt: float = 0.032) -> None:
        dt = max(0.008, min(0.045, float(dt)))
        self.sim_time += dt
        self._build_static(anchors)
        joints = self._track_joints(anchors, dt)
        self._build_floor(anchors, joints)
        self._build_body(anchors, joints)

        # 1. Forces & smoke sources (her contour, the tree's limbs, the floor river)
        self._inject_sources(anchors, dt)

        # 2. Semi-Lagrangian velocity advection (slow dreamy underwater cadence)
        v_scale_x = dt * self.vw / self._aspect * 0.22
        v_scale_y = dt * self.vh * 0.22
        bx = self._gx_v - self.vx * v_scale_x
        by = self._gy_v - self.vy * v_scale_y
        self.vx = _remap(self.vx, bx, by, constant=False) * 0.992
        self.vy = _remap(self.vy, bx, by, constant=False) * 0.992

        # 3. Fedkiw Vorticity Confinement -> lush slow-rolling Kelvin-Helmholtz smoke curls
        curl = np.zeros_like(self.vx)
        curl[1:-1, 1:-1] = 0.5 * (
            (self.vy[1:-1, 2:] - self.vy[1:-1, :-2])
            - (self.vx[2:, 1:-1] - self.vx[:-2, 1:-1])
        )
        ac = np.abs(curl)
        gx_c = np.zeros_like(self.vx)
        gy_c = np.zeros_like(self.vx)
        gx_c[1:-1, 1:-1] = 0.5 * (ac[1:-1, 2:] - ac[1:-1, :-2])
        gy_c[1:-1, 1:-1] = 0.5 * (ac[2:, 1:-1] - ac[:-2, 1:-1])
        mag = np.sqrt(gx_c * gx_c + gy_c * gy_c) + 1e-5
        vort = curl * ((2.4 + 0.8 * anchors.energy) * dt) * self._vort_v
        self.vx += (gy_c / mag) * vort
        self.vy -= (gx_c / mag) * vort

        # 4. Obstacle, then incompressible projection (warm-started 12 Jacobi), then obstacle
        #    again so the projected flow slips around her instead of through her.
        self._apply_obstacle()
        div = np.zeros_like(self.vx)
        div[1:-1, 1:-1] = 0.5 * (
            (self.vx[1:-1, 2:] - self.vx[1:-1, :-2])
            + (self.vy[2:, 1:-1] - self.vy[:-2, 1:-1])
        )
        self.p *= 0.92
        p = self.p
        d_in = div[1:-1, 1:-1]
        for _ in range(12):
            p[1:-1, 1:-1] = 0.25 * (
                p[1:-1, :-2] + p[1:-1, 2:] + p[:-2, 1:-1] + p[2:, 1:-1] - d_in
            )
        self.vx[1:-1, 1:-1] -= 0.5 * (p[1:-1, 2:] - p[1:-1, :-2])
        self.vy[1:-1, 1:-1] -= 0.5 * (p[2:, 1:-1] - p[:-2, 1:-1])
        self._apply_obstacle()

        # Soft wall damping on velocity perimeter
        self.vx[0, :] = self.vx[-1, :] = 0.0
        self.vx[:, 0] = self.vx[:, -1] = 0.0
        self.vy[0, :] = self.vy[-1, :] = 0.0
        self.vy[:, 0] = self.vy[:, -1] = 0.0

        # 5. Advect unified luminous embers through (vx, vy) & feed their wisps into self.dye
        self._step_embers(anchors, dt)

        # 6. High-resolution 640x360 MacCormack advection of 3-channel rolling-smoke dye
        vxd = _resize_vel(self.vx, self.dw, self.dh)
        vyd = _resize_vel(self.vy, self.dw, self.dh)
        d_scale_x = dt * self.dw / self._aspect * 0.22
        d_scale_y = dt * self.dh * 0.22

        dx_b = self._gx_d - vxd * d_scale_x
        dy_b = self._gy_d - vyd * d_scale_y
        phi_hat = _remap(self.dye, dx_b, dy_b, constant=True)

        dx_f = self._gx_d + vxd * d_scale_x
        dy_f = self._gy_d + vyd * d_scale_y
        phi_hat2 = _remap(phi_hat, dx_f, dy_f, constant=True)

        # Clamped MacCormack correction + long slow-motion persistence so curls stay silky;
        # her porous body keeps only a sheer film across her front.
        corr = phi_hat + 0.48 * (self.dye - phi_hat2)
        self.dye = np.clip(corr, 0.0, 1.35) * self._decay
        self.dye *= self._edge_mask
        if self._shell_box is not None:
            y0, y1, x0, x1 = self._shell_box
            self.dye[y0:y1, x0:x1] *= self._thin_box

    def to_qimage(self) -> QImage:
        """Encode the smoke + embers as 640x360 RGBA: rgb the smoke, alpha the wrap mask.

        Tagged premultiplied so Qt uploads the bytes untouched (no premultiply pass would
        darken the smoke): the shaders read rgb and alpha as two independent fields.
        """
        mapped = np.clip(self.dye, 0.0, 1.0).copy()
        if self._embers_init:
            # Stamp delicate glowing ember glints riding the exact same rolling-smoke vortices
            ax = np.clip((self._epx * (self.dw - 3) + 1).astype(np.int32), 1, self.dw - 2)
            ay = np.clip((self._epy * (self.dh - 3) + 1).astype(np.int32), 1, self.dh - 2)
            twinkle = 0.58 + 0.42 * np.sin(self.sim_time * 1.6 + self._ephase)
            fade = np.sin(np.clip(self._eage, 0.0, 1.0) * math.pi)
            g = (fade * twinkle * self._ebright * 0.62).astype(np.float32)
            mapped[ay, ax, 0] = np.minimum(1.0, mapped[ay, ax, 0] + g * 0.38)
            mapped[ay, ax, 1] = np.minimum(1.0, mapped[ay, ax, 1] + g * 0.82)
            mapped[ay, ax, 2] = np.minimum(1.0, mapped[ay, ax, 2] + g * 0.88)
            # Soft round orb halo so glowing embers read smoothly on 1440p/4K displays
            h = g * 0.30
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                mapped[ay + oy, ax + ox, 1] = np.minimum(
                    1.0, mapped[ay + oy, ax + ox, 1] + h * 0.55
                )
                mapped[ay + oy, ax + ox, 2] = np.minimum(1.0, mapped[ay + oy, ax + ox, 2] + h)
            d = g * 0.16
            for ox, oy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                mapped[ay + oy, ax + ox, 1] = np.minimum(
                    1.0, mapped[ay + oy, ax + ox, 1] + d * 0.45
                )
                mapped[ay + oy, ax + ox, 2] = np.minimum(
                    1.0, mapped[ay + oy, ax + ox, 2] + d * 0.85
                )

        buf = np.empty((self.dh, self.dw, 4), dtype=np.uint8)
        buf[..., :3] = (mapped * 255.0).astype(np.uint8)
        buf[..., 3] = self._wrap_alpha
        return QImage(
            buf.data, self.dw, self.dh, self.dw * 4, QImage.Format.Format_RGBA8888_Premultiplied
        ).copy()


class AetherFluidWorker(QObject):
    """Background daemon thread running NavierStokesSilkSolver at ~30 FPS (0 ms GUI cost)."""

    frame_ready = Signal(QImage)

    def __init__(self, parent: QObject | None = None, *, prewarm_steps: int = 120) -> None:
        super().__init__(parent)
        self._solver = NavierStokesSilkSolver()
        self._anchors = FluidAnchors()
        self._joints: np.ndarray | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._prewarm_steps = max(0, int(prewarm_steps))
        self._prewarmed = False

    def set_anchors(self, anchors: FluidAnchors) -> None:
        with self._lock:
            self._anchors = anchors

    def set_joints(self, joints: object) -> None:
        """Her live skeleton (17 (u, v) pairs, normalized window coords) or None."""
        arr: np.ndarray | None = None
        if joints is not None:
            try:
                arr = np.asarray(joints, dtype=np.float64).reshape(-1, 2)
            except (TypeError, ValueError):
                arr = None
            if arr is not None and arr.shape[0] != len(geo.JOINT_NAMES):
                arr = None
        with self._lock:
            self._joints = arr

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="aether-fluid",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None

    def _run(self) -> None:
        # Pre-warm slow-motion steps so Frame 1 already wraps both Arelis and the Filament Tree.
        if not self._prewarmed:
            with self._lock:
                a0 = self._anchors
            for _ in range(self._prewarm_steps):
                if self._stop.is_set():
                    return
                self._solver.step(a0, dt=0.032)
            self._prewarmed = True
            self.frame_ready.emit(self._solver.to_qimage())

        target_dt = 1.0 / 30.0
        last = time.perf_counter()
        while not self._stop.is_set():
            now = time.perf_counter()
            dt = min(0.045, max(0.012, now - last))
            last = now
            with self._lock:
                anchors = self._anchors
                joints = self._joints
            self._solver.set_joints(joints)
            self._solver.step(anchors, dt=dt)
            if self._stop.is_set():
                break
            self.frame_ready.emit(self._solver.to_qimage())
            elapsed = time.perf_counter() - now
            sleep_s = target_dt - elapsed
            if sleep_s > 0.002:
                self._stop.wait(sleep_s)
