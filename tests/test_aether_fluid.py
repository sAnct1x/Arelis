"""Tests for the real-time Navier-Stokes rolling-smoke fluid solver (aether_fluid.py)."""

from __future__ import annotations

import time

import numpy as np
from PySide6.QtGui import QImage

from arelis.ui.persona_face.aether_fluid import (
    AetherFluidWorker,
    FluidAnchors,
    NavierStokesSilkSolver,
)


def test_solver_produces_finite_curling_incompressible_smoke(qt_app) -> None:
    solver = NavierStokesSilkSolver(vel_w=96, vel_h=54, dye_w=160, dye_h=90)
    anchors = FluidAnchors(energy=0.65, pulse=0.25)

    for _ in range(16):
        solver.step(anchors, dt=0.032)

    assert np.isfinite(solver.vx).all()
    assert np.isfinite(solver.vy).all()
    assert np.isfinite(solver.dye).all()
    assert float(solver.dye.max()) > 0.05

    # Verify non-trivial rotational curl (rolling smoke eddies)
    curl = 0.5 * (
        (solver.vy[1:-1, 2:] - solver.vy[1:-1, :-2])
        - (solver.vx[2:, 1:-1] - solver.vx[:-2, 1:-1])
    )
    assert float(np.abs(curl).max()) > 0.01

    img = solver.to_qimage()
    assert not img.isNull()
    assert img.width() == 160 and img.height() == 90
    # rgb: the smoke; alpha: the wrap mask (tagged premultiplied so Qt uploads it untouched)
    assert img.format() == QImage.Format.Format_RGBA8888_Premultiplied


def _capture_anchors() -> FluidAnchors:
    return FluidAnchors(
        her_x=0.82, her_y=0.575, feet_x=0.78, feet_y=0.955,
        tree_base_x=0.3224, tree_base_y=0.955, tree_crown_x=0.3348, tree_crown_y=0.521,
        aspect=16 / 9, view_h=810, ring=(0.33, 0.40, 0.2475, 0.22),
    )


def test_her_silhouette_is_an_obstacle_and_the_wrap_keeps_face_and_arms_clear(qt_app) -> None:
    solver = NavierStokesSilkSolver()
    a = _capture_anchors()
    for _ in range(40):
        solver.step(a, dt=0.033)

    def at(u: float, v: float, grid: np.ndarray) -> float:
        h, w = grid.shape[:2]
        return float(grid[int(v * h), int(u * w)])

    # Hips / thighs are solid in the velocity grid; open room beside her is not.
    assert at(0.818, 0.60, solver._solid_v) > 0.9
    assert at(0.70, 0.60, solver._solid_v) < 0.01
    # Inside her the flow is damped (smoke slides around her rather than through her).
    speed = np.hypot(solver.vx, solver.vy)
    assert at(0.818, 0.62, speed) < at(0.74, 0.62, speed) + 1e-3

    alpha = solver._wrap_alpha
    face = at(0.816, 0.29, alpha)  # her face (hub - 0.33 H)
    left_forearm = at(0.762, 0.47, alpha)
    outer_hip = at(0.775, 0.59, alpha)
    assert face == 0
    assert left_forearm < 40
    assert outer_hip > 150  # richest where smoke hugs her outer contour

    # Smoke is shed from her contour, not from point emitters parked on her bust.
    assert solver._shell_box is not None


def test_tree_rails_follow_the_drawn_limbs(qt_app) -> None:
    from arelis.ui.persona_face.aether_geometry import tree_polylines

    lines = tree_polylines(_capture_anchors())
    assert len(lines) == 12  # trunk + 6 main limbs + 5 minor limbs
    trunk = lines[0][0]
    assert abs(trunk[0, 0] - 0.3224) < 1e-3 and abs(trunk[0, 1] - 0.955) < 1e-3
    assert abs(trunk[-1, 0] - 0.3348) < 1e-3 and abs(trunk[-1, 1] - 0.521) < 1e-3
    for pts, _thick in lines[1:]:
        assert np.isfinite(pts).all()
        assert pts[0, 1] > pts[-1, 1] - 0.35  # limbs leave the trunk and stay in the crown


def test_worker_emits_frames_and_stops_cleanly(qt_app) -> None:
    worker = AetherFluidWorker(prewarm_steps=4)
    frames: list[QImage] = []
    worker.frame_ready.connect(frames.append)
    worker.set_anchors(FluidAnchors(her_x=0.80, her_y=0.55, energy=0.5))

    worker.start()
    try:
        for _ in range(60):
            qt_app.processEvents()
            if frames:
                break
            time.sleep(0.025)
    finally:
        worker.stop()

    assert frames, "AetherFluidWorker did not emit a fluid frame"
    assert frames[0].width() == 640 and frames[0].height() == 360
    assert worker._thread is None


def test_smoke_silhouette_follows_her_live_skeleton(qt_app) -> None:
    """She will be fully animated: the obstacle and wrap mask ride her joints, not a pose."""
    from arelis.ui.persona_face import aether_geometry as geo

    a = _capture_anchors()
    solver = NavierStokesSilkSolver()
    for _ in range(6):
        solver.step(a, dt=0.033)
    hip = (0.818, 0.60)

    def solid_at(u: float, v: float) -> float:
        return float(solver._solid_v[int(v * solver.vh), int(u * solver.vw)])

    assert solid_at(*hip) > 0.9

    # She steps 0.08 of the window to the left: the obstacle and the wrap go with her.
    moved = geo.idle_joints(a) - np.array([0.08, 0.0])
    for _ in range(8):
        solver.set_joints(moved)
        solver.step(a, dt=0.033)
    assert solid_at(*hip) < 0.05
    assert solid_at(hip[0] - 0.08, hip[1]) > 0.9
    alpha = solver._wrap_alpha
    assert int(alpha[int(0.59 * 360), int((0.775 - 0.08) * 640)]) > 150

    # While she moves, the smoke near her is carried with her surface.
    walk = moved.copy()
    for _ in range(4):
        walk = walk - np.array([0.004, 0.0])
        solver.set_joints(walk)
        solver.step(a, dt=0.033)
    assert float(solver._bvx[int(hip[1] * solver.vh), int((hip[0] - 0.09) * solver.vw)]) < 0.0

    # A malformed skeleton is ignored; None falls back to her idle pose.
    solver.set_joints(np.zeros((3, 2)))
    solver.set_joints(None)
    solver.step(a, dt=0.033)
    assert np.isfinite(solver.dye).all()


def test_base_rail_runs_from_her_feet_to_the_tree(qt_app) -> None:
    from arelis.ui.persona_face import aether_geometry as geo

    a = _capture_anchors()
    pts = geo.floor_polyline(a, None)
    assert pts[0, 0] > 0.7 and abs(pts[-1, 0] - a.tree_base_x) < 1e-3
    assert (pts[:, 1] > 0.9).all()


def test_both_legs_shed_asymmetric_flowing_skirt_hem(qt_app) -> None:
    solver = NavierStokesSilkSolver()
    a = _capture_anchors()
    for _ in range(120):
        solver.step(a, dt=0.033)

    h, w = solver.dye.shape[:2]
    # Tree-facing hip/thigh train remains lively
    train = solver.dye[int(0.55 * h) : int(0.72 * h), int(0.65 * w) : int(0.77 * w)]
    assert float(train.max()) > 0.12

    # Screen-right skirt hem billows softly outward without dominating or streaking
    right_hem = solver.dye[int(0.64 * h) : int(0.85 * h), int(0.855 * w) : int(0.91 * w)]
    assert float(right_hem.max()) > 0.04
    assert float(right_hem.mean()) < 0.14
    assert float(right_hem.max()) < float(train.max()) * 0.65

    # Outward breeze right of her thigh/calf carries smoke into billowing curls
    vh, vw = solver.vx.shape
    hug_out = solver._hug_x[int(0.64 * vh) : int(0.82 * vh), int(0.86 * vw) : int(0.91 * vw)]
    out_vx = solver.vx[int(0.64 * vh) : int(0.82 * vh), int(0.86 * vw) : int(0.91 * vw)]
    assert float(hug_out.mean()) > 0.5
    assert float(out_vx.max()) > 0.04


def test_track_joints_guards_teleports_without_dropping_fast_hand_gestures(qt_app) -> None:
    from arelis.ui.persona_face import aether_geometry as geo

    a = _capture_anchors()
    solver = NavierStokesSilkSolver()
    j0 = geo.idle_joints(a)
    solver.set_joints(j0)
    solver._track_joints(a, 0.033)

    # Fast single-hand gesture (~2.4 uv/s) + gentle pelvis sway should be clamped, not zeroed
    j_fast = j0.copy()
    j_fast[geo.L_HAND] += np.array([-0.08, -0.04])
    j_fast[geo.PELVIS] += np.array([-0.01, 0.0])
    solver.set_joints(j_fast)
    solver._track_joints(a, 0.033)
    assert float(solver._jvel[geo.L_HAND, 0]) < -0.5
    assert float(solver._jvel[geo.PELVIS, 0]) < -0.05

    # Whole-body teleport (~9.1 uv/s median across all joints) must reset raw velocity to 0
    solver._jvel[:] = 0.0
    j_jump = j_fast + np.array([0.30, 0.0])
    solver.set_joints(j_jump)
    solver._track_joints(a, 0.033)
    assert float(np.abs(solver._jvel).max()) == 0.0
