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
    track_joints,
)

__all__ = [
    "AetherFluidWorker",
    "FluidAnchors",
    "NavierStokesSilkSolver",
    "_TreeRails",
    "_blur",
    "_remap",
    "_remap_numpy",
    "_resize_vel",
    "_smooth01",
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
