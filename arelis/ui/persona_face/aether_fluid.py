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

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from arelis.ui.persona_face import aether_geometry as geo
from arelis.ui.persona_face.aether_fluid_fields import (
    FLUID_SMOKE_ENV,
    FluidAnchors,
    _blur,
    _remap,
    _remap_numpy,
    _resize_vel,
    _smooth01,
    _TreeRails,
    box_bounds,
    build_body_fields,
    build_floor_fields,
    build_static_fields,
    fluid_smoke_enabled,
    track_joints,
)

__all__ = [
    "FLUID_SMOKE_ENV",
    "AetherFluidWorker",
    "FluidAnchors",
    "NavierStokesSilkSolver",
    "_TreeRails",
    "_blur",
    "_remap",
    "_remap_numpy",
    "_resize_vel",
    "_smooth01",
    "fluid_smoke_enabled",
]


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
        self._decay_edge = (self._edge_mask * self._decay).astype(np.float32)
        self._vxd = np.empty((dye_h, dye_w), dtype=np.float32)
        self._vyd = np.empty((dye_h, dye_w), dtype=np.float32)
        self._off_x = np.empty((dye_h, dye_w), dtype=np.float32)
        self._off_y = np.empty((dye_h, dye_w), dtype=np.float32)
        self._map_x = np.empty((dye_h, dye_w), dtype=np.float32)
        self._map_y = np.empty((dye_h, dye_w), dtype=np.float32)
        self._phi1 = np.empty((dye_h, dye_w, 3), dtype=np.float32)
        self._phi2 = np.empty((dye_h, dye_w, 3), dtype=np.float32)
        self._mapped = np.empty((dye_h, dye_w, 3), dtype=np.float32)
        self._rgba_buf = np.empty((dye_h, dye_w, 4), dtype=np.uint8)
        self._ember_accum = np.zeros(dye_w * dye_h, dtype=np.float32)
        self._ember_offs_f = np.array([-1, 0, 1, 2], dtype=np.float32)
        self._ember_offs_i = np.array([-1, 0, 1, 2], dtype=np.int32)
        self._ember_tint = np.array([0.30, 0.72, 0.85], dtype=np.float32)

        # Scene geometry (built lazily per anchor geometry: her silhouette + the tree rails)
        self._geo_key: tuple[float, ...] | None = None
        self._tree_key: tuple[float, ...] | None = None
        self._amb_key: tuple[float, float, float] | None = None
        self._fbox: tuple[int, int, int, int] | None = None
        self._wrap_alpha = np.zeros((dye_h, dye_w), dtype=np.uint8)
        self._tree_alpha = self._wrap_alpha
        # Her live skeleton (None: her idle pose), its last step and smoothed velocity
        self._joints: np.ndarray | None = None
        self._jprev: np.ndarray | None = None
        self._jvel = np.zeros((len(geo.JOINT_NAMES), 2), dtype=np.float64)
        self._body_key: object = None
        self._body_age = 0
        self._body_moving = False
        self._body_u = 0.82
        self._body_vx = 0.0
        self._body_speed = 0.0
        self._motion_energy = 0.0
        self._tendril_u = 0.0
        self._tendril_v = 0.0
        self._tendril_strength = 0.0
        self._tendril_src_u = -1.0
        self._tendril_src_v = -1.0
        self._tendril_progress = 0.0
        self._floor_key: object = None
        self._ink_box: tuple[int, int, int, int] | None = None
        self._floor_box: tuple[int, int, int, int] | None = None
        self._shell_box: tuple[int, int, int, int] | None = None
        self._vbox: tuple[int, int, int, int] | None = None
        self._tree_lines: list[tuple[np.ndarray, float]] = []
        self._floor_pts = np.zeros((0, 2), dtype=np.float32)
        self._ember_cells = np.zeros(1, dtype=np.int64)
        self._amb_v = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._rail_w = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._rail_x = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._rail_y = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._rail_s = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._floor_w = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._floor_x = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._floor_y = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._rail_iy = np.zeros(0, dtype=np.intp)
        self._rail_ix = np.zeros(0, dtype=np.intp)
        self._rail_w1 = np.zeros(0, dtype=np.float32)
        self._rail_x1 = np.zeros(0, dtype=np.float32)
        self._rail_y1 = np.zeros(0, dtype=np.float32)
        self._rail_s1 = np.zeros(0, dtype=np.float32)
        self._fv_iy = np.zeros(0, dtype=np.intp)
        self._fv_ix = np.zeros(0, dtype=np.intp)
        self._fv_w = np.zeros(0, dtype=np.float32)
        self._fv_x = np.zeros(0, dtype=np.float32)
        self._fv_y = np.zeros(0, dtype=np.float32)
        self._bx_v = np.empty((vel_h, vel_w), dtype=np.float32)
        self._by_v = np.empty((vel_h, vel_w), dtype=np.float32)
        self._vx_tmp = np.empty((vel_h, vel_w), dtype=np.float32)
        self._vy_tmp = np.empty((vel_h, vel_w), dtype=np.float32)
        self._curl = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._ac = np.empty((vel_h, vel_w), dtype=np.float32)
        self._gx_c = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._gy_c = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._mag = np.empty((vel_h, vel_w), dtype=np.float32)
        self._div = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._jacobi_tmp = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._solid_v = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._nx_v = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._ny_v = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._slip_v = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._hug_x = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._hug_y = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._swirl_x = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._swirl_y = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._bvx = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._bvy = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._carry_v = np.zeros((vel_h, vel_w), dtype=np.float32)
        self._vort_v = np.ones((vel_h, vel_w), dtype=np.float32)
        self._ink = np.zeros((0, 0), dtype=np.float32)
        self._ink_s = np.zeros((0, 0), dtype=np.float32)
        self._floor_mist = np.zeros((0, 0), dtype=np.float32)
        self._floor_s = np.zeros((0, 0), dtype=np.float32)
        self._shell_src = np.zeros((0, 0), dtype=np.float32)
        self._shell_dy = np.zeros((0, 0), dtype=np.float32)
        self._shell_dx = np.zeros((0, 0), dtype=np.float32)
        self._film = np.zeros((0, 0), dtype=np.float32)
        self._pool = np.zeros((0, 0), dtype=np.float32)
        self._shell_iy = np.zeros(0, dtype=np.intp)
        self._shell_ix = np.zeros(0, dtype=np.intp)
        self._shell_src1 = np.zeros(0, dtype=np.float32)
        self._shell_dy1 = np.zeros(0, dtype=np.float32)
        self._shell_dx1 = np.zeros(0, dtype=np.float32)
        self._film1 = np.zeros(0, dtype=np.float32)
        self._pool1 = np.zeros(0, dtype=np.float32)
        self._thin_box = np.zeros((0, 0, 1), dtype=np.float32)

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

    def set_motion(self, energy: float) -> None:
        """Live locomotion/dance/gesture energy (0..1) from the avatar host."""
        try:
            val = float(energy)
        except (TypeError, ValueError):
            val = 0.0
        self._motion_energy = max(0.0, min(1.0, val if math.isfinite(val) else 0.0))

    def set_tendril_contact(self, u: float, v: float, strength: float) -> None:
        """Set normalized (u, v) and strength (0..1.5) for Living Tendril fingertip swirls."""
        try:
            fu, fv, fs = float(u), float(v), float(strength)
        except (TypeError, ValueError):
            self._tendril_strength = 0.0
            return
        if not (math.isfinite(fu) and math.isfinite(fv) and math.isfinite(fs)):
            self._tendril_strength = 0.0
            return
        self._tendril_u = max(-0.05, min(1.05, fu))
        self._tendril_v = max(-0.05, min(1.05, fv))
        self._tendril_strength = max(0.0, min(1.5, fs))
        if self._tendril_strength <= 0.01:
            self._tendril_progress = 0.0

    def set_tendril_span(
        self,
        src_u: float,
        src_v: float,
        dst_u: float,
        dst_v: float,
        progress: float,
        strength: float,
    ) -> None:
        """Set normalized Living Branch curve endpoints, growth (0..1), and strength (0..1.5)."""
        try:
            su, sv = float(src_u), float(src_v)
            du, dv = float(dst_u), float(dst_v)
            pr, st = float(progress), float(strength)
        except (TypeError, ValueError):
            self._tendril_strength = 0.0
            self._tendril_progress = 0.0
            return
        vals = (su, sv, du, dv, pr, st)
        if not all(math.isfinite(v) for v in vals):
            self._tendril_strength = 0.0
            self._tendril_progress = 0.0
            return
        self._tendril_src_u = max(-0.05, min(1.05, su))
        self._tendril_src_v = max(-0.05, min(1.05, sv))
        self._tendril_u = max(-0.05, min(1.05, du))
        self._tendril_v = max(-0.05, min(1.05, dv))
        self._tendril_progress = max(0.0, min(1.0, pr))
        self._tendril_strength = max(0.0, min(1.5, st))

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
        return box_bounds(bounds, w, h)

    def _build_static(self, anchors: FluidAnchors) -> None:
        build_static_fields(self, anchors)

    def _track_joints(self, anchors: FluidAnchors, dt: float) -> np.ndarray:
        return track_joints(self, anchors, dt)

    def _build_floor(self, anchors: FluidAnchors, joints: np.ndarray) -> None:
        build_floor_fields(self, anchors, joints)

    def _build_body(self, anchors: FluidAnchors, joints: np.ndarray) -> None:
        build_body_fields(self, anchors, joints)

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
            if abs(self._body_vx) > 0.04:
                px[dress] += float(self._body_vx) * 0.010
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
            fx_pos = np.clip(self._epx[alive] * (self.dw - 3) + 1.0, 1.0, self.dw - 2.001)
            fy_pos = np.clip(self._epy[alive] * (self.dh - 3) + 1.0, 1.0, self.dh - 2.001)
            ax = fx_pos.astype(np.int32)
            ay = fy_pos.astype(np.int32)
            tx = (fx_pos - ax).astype(np.float32)
            ty = (fy_pos - ay).astype(np.float32)
            fade = np.sin(np.clip(self._eage[alive], 0.0, 1.0) * math.pi)
            feed = (fade * self._ebright[alive] * dt * 0.30).astype(np.float32)
            for ox, wx in ((0, 1.0 - tx), (1, tx)):
                for oy, wy in ((0, 1.0 - ty), (1, ty)):
                    w = feed * wx * wy
                    np.add.at(self.dye, (ay + oy, ax + ox, 0), w * 1.15)
                    np.add.at(self.dye, (ay + oy, ax + ox, 1), w * 0.95)
                    np.add.at(self.dye, (ay + oy, ax + ox, 2), w * 0.35)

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

    def _splat_dye(self, cx: float, cy: float, strength: float, radius: float) -> None:
        if strength <= 1e-5:
            return
        rx = max(2, int(radius * self.dw / self._aspect * 3.0))
        ry = max(2, int(radius * self.dh * 3.0))
        icx = int(cx * self.dw)
        icy = int(cy * self.dh)
        x0, x1 = max(1, icx - rx), min(self.dw - 1, icx + rx + 1)
        y0, y1 = max(1, icy - ry), min(self.dh - 1, icy + ry + 1)
        if x0 >= x1 or y0 >= y1:
            return
        dx = (self._uv_dx[y0:y1, x0:x1] - cx) * self._aspect
        dy = self._uv_dy[y0:y1, x0:x1] - cy
        w = np.exp(-(dx * dx + dy * dy) / max(radius * radius, 1e-6)) * strength
        sub = self.dye[y0:y1, x0:x1]
        sub[..., 0] += w * 0.90
        sub[..., 1] += w * 0.72
        sub[..., 2] += w * 0.36

    def _inject_motion_wakes(self, joints: np.ndarray, dt: float) -> None:
        """Inject soft vorticity wakes & wisps off actively moving hands, limbs & feet."""
        tracked = (
            (geo.L_HAND, True), (geo.R_HAND, True),
            (geo.L_FORE, False), (geo.R_FORE, False),
            (geo.PELVIS, False),
            (geo.L_FOOT, True), (geo.R_FOOT, True),
        )
        vel_k = min(1.0, 2.2 * dt)
        dye_k = min(1.0, dt * 30.0)
        for idx, is_extremity in tracked:
            ju, jv = float(joints[idx, 0]), float(joints[idx, 1])
            if not (-0.05 <= ju <= 1.05 and -0.05 <= jv <= 1.05):
                continue
            jvx, jvy = float(self._jvel[idx, 0]), float(self._jvel[idx, 1])
            spd = math.hypot(jvx * self._aspect, jvy)
            if spd <= 0.06:
                continue
            scale = 0.42 if is_extremity else 0.24
            imp_x = max(-2.2, min(2.2, jvx * self._aspect / 0.22)) * vel_k * scale
            imp_y = max(-2.2, min(2.2, jvy / 0.22)) * vel_k * scale
            self._splat_vel(ju, jv, imp_x, imp_y, 0.036 if is_extremity else 0.048)
            ux, uy = jvx * self._aspect / spd, jvy / spd
            px, py = -uy, ux
            curl_s = min(0.55, spd * 0.35) * vel_k
            off_u, off_v = px * 0.022 / self._aspect, py * 0.022
            self._splat_vel(ju + off_u, jv + off_v, ux * curl_s, uy * curl_s, 0.026)
            self._splat_vel(ju - off_u, jv - off_v, -ux * curl_s * 0.65, -uy * curl_s * 0.65, 0.026)
            if is_extremity and spd > 0.14:
                wisp_s = min(0.11, spd * 0.045) * dye_k
                self._splat_dye(ju, jv, wisp_s, 0.018)
        ts = self._tendril_strength
        if ts > 0.02 and 0.0 <= self._tendril_u <= 1.0 and 0.0 <= self._tendril_v <= 1.0:
            tu, tv = self._tendril_u, self._tendril_v
            su, sv = self._tendril_src_u, self._tendril_src_v
            prog = self._tendril_progress
            tip_u, tip_v = tu, tv
            if 0.0 <= su <= 1.0 and 0.0 <= sv <= 1.0 and prog > 0.05:
                dx = (tu - su) * self._aspect
                dy = tv - sv
                dist = max(0.01, math.hypot(dx, dy))
                ux, uy = dx / dist, dy / dist
                px, py = -uy, ux
                arch = min(0.14, max(0.03, dist * 0.24))
                c1x = su + (ux * (dist * 0.33) + px * arch * 0.92) / self._aspect
                c1y = sv + uy * (dist * 0.33) + py * arch * 0.92 - arch * 0.36
                c2x = tu - (ux * (dist * 0.29) + px * arch * 0.78) / self._aspect
                c2y = tv - uy * (dist * 0.29) - py * arch * 0.78 + arch * 0.24
                for idx_s in range(1, 6):
                    s_val = (idx_s / 5.0) * prog
                    o = 1.0 - s_val
                    w0, w1, w2, w3 = o * o * o, 3 * o * o * s_val, 3 * o * s_val * s_val, s_val**3
                    bu = w0 * su + w1 * c1x + w2 * c2x + w3 * tu
                    bv = w0 * sv + w1 * c1y + w2 * c2y + w3 * tv
                    if 0.0 <= bu <= 1.0 and 0.0 <= bv <= 1.0:
                        vx_imp = ux * 0.14 * ts * vel_k
                        vy_imp = uy * 0.14 * ts * vel_k
                        self._splat_vel(bu, bv, vx_imp, vy_imp, 0.024)
                        self._splat_dye(bu, bv, 0.024 * ts * dye_k, 0.018)
                    if idx_s == 5:
                        tip_u, tip_v = bu, bv
            ang = self.sim_time * 1.8
            swirl = 0.36 * ts * vel_k
            off = 0.020
            cx, sy = math.cos(ang), math.sin(ang)
            if 0.0 <= tip_u <= 1.0 and 0.0 <= tip_v <= 1.0:
                self._splat_vel(tip_u + off / self._aspect, tip_v, -sy * swirl, cx * swirl, 0.028)
                self._splat_vel(tip_u - off / self._aspect, tip_v, sy * swirl, -cx * swirl, 0.028)
                self._splat_dye(tip_u, tip_v, 0.045 * ts * dye_k, 0.022)

    def _inject_sources(self, anchors: FluidAnchors, dt: float) -> None:
        # Slow-motion time clock: hypnotic, dreamy underwater / zero-G smoke pace
        t = self.sim_time * 0.34
        gain = 0.72 + 0.36 * anchors.energy + 0.38 * anchors.pulse
        move_boost = 1.0 + min(0.85, self._body_speed * 2.6 + self._motion_energy * 0.35)

        # 1. Smoke shed off her active silhouette cells only (skips ~57% zero box cells).
        if self._shell_iy.size:
            siy, six = self._shell_iy, self._shell_ix
            dyb, dxb = self._shell_dy1, self._shell_dx1
            side = np.sign(dxb)
            t_f = np.float32(t)
            p1 = np.float32(0.5) + np.float32(0.5) * np.sin(
                dyb * np.float32(42.0) - t_f * np.float32(2.4) + side * np.float32(1.9)
            )
            p2 = np.float32(0.5) + np.float32(0.5) * np.sin(
                dyb * np.float32(18.0) + t_f * np.float32(1.1) + dxb * np.float32(24.0)
            )
            p3 = np.float32(0.5) + np.float32(0.5) * np.sin(
                dyb * np.float32(72.0) - t_f * np.float32(3.1) - dxb * np.float32(16.0)
            )
            mod = p1 * p1 * (np.float32(0.28) + np.float32(0.48) * p2 + np.float32(0.24) * p3)
            amt = self._shell_src1 * mod * np.float32(gain * move_boost * dt * 1.42)
            breath = 0.5 + 0.5 * math.sin(t * 0.8)
            drape = np.float32(1.4) * np.sin(dyb * np.float32(7.0) + t_f * np.float32(0.35))
            fold1 = np.float32(0.5) + np.float32(0.5) * np.sin(
                dxb * np.float32(48.0) + dyb * np.float32(24.0) + t_f * np.float32(1.85) + drape
            )
            fold2 = np.float32(0.5) + np.float32(0.5) * np.sin(
                dxb * np.float32(30.0)
                - dyb * np.float32(34.0)
                + t_f * np.float32(1.25)
                - drape * np.float32(0.6)
            )
            ribbons = np.float32(0.70) * (fold1 * fold1 * fold1) + np.float32(0.30) * (
                fold2 * fold2 * fold2
            )
            famt = (
                self._film1
                * (np.float32(0.18) + np.float32(0.82) * ribbons)
                * np.float32(gain * move_boost * dt * 2.55)
            )
            pq = 0.6 + 0.4 * math.sin(t * 0.9)
            pamt = self._pool1 * np.float32(pq * gain * dt * 0.55)
            self.dye[siy, six, 0] += (
                amt * np.float32(0.95 - 0.08 * breath)
                + famt * np.float32(0.92)
                + pamt * np.float32(0.80)
            )
            self.dye[siy, six, 1] += (
                amt * (np.float32(0.58) + np.float32(0.16) * p2)
                + famt * np.float32(0.54)
                + pamt * np.float32(0.60)
            )
            self.dye[siy, six, 2] += (
                amt * np.float32(0.18 + 0.12 * breath)
                + famt * np.float32(0.16)
                + pamt * np.float32(0.30)
            )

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
        # A slow underwater current: mostly toward the tree, dynamically tracking her live pelvis u
        sway = 0.45 + 0.55 * math.sin(self.sim_time * 0.045 + 0.6)
        amb = self._amb_v
        if abs(self._body_u - anchors.her_x) > 0.03:
            span = max(0.08, self._body_u - (anchors.tree_base_x + 0.04))
            amb_u = _smooth01(
                (self._uv_vx - (anchors.tree_base_x + 0.03)) / min(0.26, span)
            ) * _smooth01((self._body_u + 0.005 - self._uv_vx) / 0.07)
            amb = (
                self._amb_band_v
                * amb_u
                * _smooth01((self._body_u - anchors.tree_base_x - 0.05) / 0.10)
            )
        self.vx -= amb * (0.46 * sway * gain * dt)
        self.vy += amb * (0.10 * math.sin(t * 0.37) * dt)
        hug_k = 0.16 * gain * dt
        self.vx += self._hug_x * hug_k
        self.vy += self._hug_y * hug_k
        swirl_k = (0.30 + 0.12 * math.sin(t * 0.55)) * gain * dt
        self.vx += self._swirl_x * swirl_k
        self.vy += self._swirl_y * swirl_k

        # 6. Tree rails (sparse active cells): relax flow toward trunk and limb currents.
        if self._rail_iy.size:
            riy, rix = self._rail_iy, self._rail_ix
            weave = np.float32(0.09) * np.sin(
                self._rail_s1 * np.float32(13.0) - np.float32(t * 0.9)
            )
            tgt_x = self._rail_x1 * np.float32(0.30) - self._rail_y1 * weave
            tgt_y = self._rail_y1 * np.float32(0.30) + self._rail_x1 * weave
            relax = self._rail_w1 * np.float32(min(1.0, 1.4 * dt))
            self.vx[riy, rix] += (tgt_x - self.vx[riy, rix]) * relax
            self.vy[riy, rix] += (tgt_y - self.vy[riy, rix]) * relax

        # 7. Floor rail (sparse active cells): base mist glides toward tree roots.
        if self._fv_iy.size:
            fiy, fix = self._fv_iy, self._fv_ix
            fw = self._fv_w * np.float32(min(1.0, 1.2 * dt))
            self.vx[fiy, fix] += (self._fv_x * np.float32(0.24) - self.vx[fiy, fix]) * fw
            self.vy[fiy, fix] += (self._fv_y * np.float32(0.24) - self.vy[fiy, fix]) * fw

    def _apply_obstacle(self) -> None:
        """Her silhouette as a soft porous free-slip obstacle inside her active velocity ROI.

        Relative to her surface velocity: smoke slips round her, cannot pass into her, and
        near her is carried along as she moves (so it stays wrapped to her animation).
        """
        vbox = self._vbox
        if vbox is None:
            return
        y0, y1, x0, x1 = vbox
        box = (slice(y0, y1), slice(x0, x1))
        bvx, bvy = self._bvx[box], self._bvy[box]
        vx_b, vy_b = self.vx[box], self.vy[box]
        nx, ny = self._nx_v[box], self._ny_v[box]
        rvx = vx_b - bvx
        rvy = vy_b - bvy
        vn = rvx * nx + rvy * ny
        inward = np.minimum(vn, np.float32(0.0)) * self._slip_v[box]
        rvx -= inward * nx
        rvy -= inward * ny
        keep = (np.float32(1.0) - np.float32(0.82) * self._solid_v[box]) * (
            np.float32(1.0) - self._carry_v[box]
        )
        vx_b[:] = bvx + rvx * keep
        vy_b[:] = bvy + rvy * keep

    def step(self, anchors: FluidAnchors, dt: float = 0.032) -> None:
        dt = max(0.008, min(0.045, float(dt)))
        self.sim_time += dt
        self._build_static(anchors)
        joints = self._track_joints(anchors, dt)
        self._build_floor(anchors, joints)
        self._build_body(anchors, joints)

        # 1. Forces & smoke sources (her contour, the tree's limbs, the floor river, moving wakes)
        self._inject_sources(anchors, dt)
        self._inject_motion_wakes(joints, dt)

        # 2. Semi-Lagrangian velocity advection (zero alloc, slow dreamy underwater cadence)
        v_scale_x = np.float32(dt * self.vw / self._aspect * 0.22)
        v_scale_y = np.float32(dt * self.vh * 0.22)
        bx, by = self._bx_v, self._by_v
        np.multiply(self.vx, v_scale_x, out=self._vx_tmp)
        np.multiply(self.vy, v_scale_y, out=self._vy_tmp)
        np.subtract(self._gx_v, self._vx_tmp, out=bx)
        np.subtract(self._gy_v, self._vy_tmp, out=by)
        _remap(self.vx, bx, by, constant=False, dst=self._vx_tmp)
        _remap(self.vy, bx, by, constant=False, dst=self._vy_tmp)
        np.multiply(self._vx_tmp, np.float32(0.992), out=self.vx)
        np.multiply(self._vy_tmp, np.float32(0.992), out=self.vy)

        # 3. Fedkiw Vorticity Confinement -> lush slow-rolling Kelvin-Helmholtz smoke curls
        curl = self._curl
        curl[1:-1, 1:-1] = np.float32(0.5) * (
            (self.vy[1:-1, 2:] - self.vy[1:-1, :-2])
            - (self.vx[2:, 1:-1] - self.vx[:-2, 1:-1])
        )
        ac = self._ac
        np.abs(curl, out=ac)
        gx_c, gy_c = self._gx_c, self._gy_c
        gx_c[1:-1, 1:-1] = np.float32(0.5) * (ac[1:-1, 2:] - ac[1:-1, :-2])
        gy_c[1:-1, 1:-1] = np.float32(0.5) * (ac[2:, 1:-1] - ac[:-2, 1:-1])
        mag = self._mag
        np.multiply(gx_c, gx_c, out=mag)
        mag += gy_c * gy_c
        np.sqrt(mag, out=mag)
        mag += np.float32(1e-5)
        vort_s = np.float32((2.4 + 0.8 * anchors.energy) * dt)
        curl *= vort_s
        curl *= self._vort_v
        curl /= mag
        self.vx += gy_c * curl
        self.vy -= gx_c * curl

        # 4. Obstacle, then incompressible projection (warm-started 12 Jacobi), then obstacle
        #    again so the projected flow slips around her instead of through her.
        self._apply_obstacle()
        div = self._div
        div[1:-1, 1:-1] = np.float32(0.5) * (
            (self.vx[1:-1, 2:] - self.vx[1:-1, :-2])
            + (self.vy[2:, 1:-1] - self.vy[:-2, 1:-1])
        )
        self.p *= np.float32(0.92)
        p = self.p
        p_in = p[1:-1, 1:-1]
        d_in = div[1:-1, 1:-1]
        jtmp = self._jacobi_tmp[1:-1, 1:-1]
        for _ in range(12):
            np.add(p[1:-1, :-2], p[1:-1, 2:], out=jtmp)
            jtmp += p[:-2, 1:-1]
            jtmp += p[2:, 1:-1]
            jtmp -= d_in
            jtmp *= np.float32(0.25)
            p_in[:] = jtmp
        self.vx[1:-1, 1:-1] -= np.float32(0.5) * (p[1:-1, 2:] - p[1:-1, :-2])
        self.vy[1:-1, 1:-1] -= np.float32(0.5) * (p[2:, 1:-1] - p[:-2, 1:-1])
        self._apply_obstacle()

        # Soft wall damping on velocity perimeter
        self.vx[0, :] = self.vx[-1, :] = 0.0
        self.vx[:, 0] = self.vx[:, -1] = 0.0
        self.vy[0, :] = self.vy[-1, :] = 0.0
        self.vy[:, 0] = self.vy[:, -1] = 0.0

        # 5. Advect unified luminous embers through (vx, vy) & feed their wisps into self.dye
        self._step_embers(anchors, dt)

        # 6. High-resolution MacCormack advection of 3-channel rolling-smoke dye (zero alloc)
        _resize_vel(self.vx, self.dw, self.dh, dst=self._vxd)
        _resize_vel(self.vy, self.dw, self.dh, dst=self._vyd)
        d_scale_x = np.float32(dt * self.dw / self._aspect * 0.22)
        d_scale_y = np.float32(dt * self.dh * 0.22)

        np.multiply(self._vxd, d_scale_x, out=self._off_x)
        np.multiply(self._vyd, d_scale_y, out=self._off_y)
        np.subtract(self._gx_d, self._off_x, out=self._map_x)
        np.subtract(self._gy_d, self._off_y, out=self._map_y)
        _remap(self.dye, self._map_x, self._map_y, constant=True, dst=self._phi1)

        np.add(self._gx_d, self._off_x, out=self._map_x)
        np.add(self._gy_d, self._off_y, out=self._map_y)
        _remap(self._phi1, self._map_x, self._map_y, constant=True, dst=self._phi2)

        # Clamped MacCormack correction + long slow-motion persistence so curls stay silky
        np.subtract(self.dye, self._phi2, out=self._phi2)
        self._phi2 *= np.float32(0.48)
        self._phi1 += self._phi2
        np.clip(self._phi1, np.float32(0.0), np.float32(1.35), out=self.dye)
        self.dye *= self._decay_edge
        if self._shell_box is not None:
            y0, y1, x0, x1 = self._shell_box
            self.dye[y0:y1, x0:x1] *= self._thin_box

    def to_qimage(self) -> QImage:
        """Encode the smoke + embers as RGBA: rgb the smoke, alpha the wrap mask.

        Tagged premultiplied so Qt uploads the bytes untouched (no premultiply pass would
        darken the smoke): the shaders read rgb and alpha as two independent fields.
        """
        mapped = self._mapped
        np.clip(self.dye, np.float32(0.0), np.float32(1.0), out=mapped)
        if self._embers_init:
            # Sparse 4x4 subpixel Gaussian ember splats accumulated strictly at touched cells.
            fx_pos = np.clip(self._epx * (self.dw - 5) + 2.0, 1.5, self.dw - 3.001)
            fy_pos = np.clip(self._epy * (self.dh - 5) + 2.0, 1.5, self.dh - 3.001)
            ax = fx_pos.astype(np.int32)
            ay = fy_pos.astype(np.int32)
            tx = (fx_pos - ax).astype(np.float32)
            ty = (fy_pos - ay).astype(np.float32)
            twinkle = np.float32(0.65) + np.float32(0.35) * np.sin(
                np.float32(self.sim_time * 1.4) + self._ephase
            )
            fade = np.sin(np.clip(self._eage, 0.0, 1.0) * np.float32(math.pi))
            g = fade * twinkle * self._ebright * np.float32(0.32)
            inv_2s2 = np.float32(-1.0 / (2.0 * 1.05 * 1.05))
            wx = np.exp(np.square(self._ember_offs_f[:, None] - tx[None, :]) * inv_2s2)
            wy = np.exp(np.square(self._ember_offs_f[:, None] - ty[None, :]) * inv_2s2)
            w16 = (wy[:, None, :] * wx[None, :, :] * g[None, None, :]).ravel()
            yy = ay[None, None, :] + self._ember_offs_i[:, None, None]
            xx = ax[None, None, :] + self._ember_offs_i[None, :, None]
            flat_idx = (yy * self.dw + xx).ravel()
            accum = self._ember_accum
            np.add.at(accum, flat_idx, w16)
            u_idx = np.unique(flat_idx)
            flat_m = mapped.reshape(-1, 3)
            flat_m[u_idx] = np.minimum(
                np.float32(1.0),
                flat_m[u_idx] + accum[u_idx, None] * self._ember_tint[None, :],
            )
            accum[u_idx] = np.float32(0.0)

        buf = self._rgba_buf
        mapped *= np.float32(255.0)
        np.copyto(buf[..., :3], mapped, casting="unsafe")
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
        self._motion_energy = 0.0
        self._tendril_contact: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._tendril_span: tuple[float, float, float, float, float, float] | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._prewarm_steps = max(0, int(prewarm_steps))
        self._prewarmed = False

    def set_anchors(self, anchors: FluidAnchors) -> None:
        with self._lock:
            self._anchors = anchors

    def set_motion(self, energy: float) -> None:
        """Live locomotion/dance/gesture energy (0..1) from the avatar host."""
        with self._lock:
            self._motion_energy = max(0.0, min(1.0, float(energy)))

    def set_tendril_contact(self, u: float, v: float, strength: float) -> None:
        """Live normalized hand contact point + strength for Living Tendril fluid swirls."""
        with self._lock:
            self._tendril_span = None
            self._tendril_contact = (float(u), float(v), max(0.0, min(1.5, float(strength))))

    def set_tendril_span(
        self,
        src_u: float,
        src_v: float,
        dst_u: float,
        dst_v: float,
        progress: float,
        strength: float,
    ) -> None:
        """Live normalized curve span + growth + strength for Living Branch smoke ribbon."""
        with self._lock:
            self._tendril_span = (
                float(src_u),
                float(src_v),
                float(dst_u),
                float(dst_v),
                float(progress),
                max(0.0, min(1.5, float(strength))),
            )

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
                motion = self._motion_energy
                tc = self._tendril_contact
                ts_span = self._tendril_span
            self._solver.set_joints(joints)
            self._solver.set_motion(motion)
            if ts_span is not None:
                self._solver.set_tendril_span(*ts_span)
            else:
                self._solver.set_tendril_contact(*tc)
            self._solver.step(anchors, dt=dt)
            if self._stop.is_set():
                break
            self.frame_ready.emit(self._solver.to_qimage())
            elapsed = time.perf_counter() - now
            sleep_s = target_dt - elapsed
            if sleep_s > 0.002:
                self._stop.wait(sleep_s)
