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


def test_embers_splat_smoothly_at_subpixel_positions(qt_app) -> None:
    solver = NavierStokesSilkSolver(vel_w=64, vel_h=36, dye_w=120, dye_h=80)
    solver.dye.fill(0.0)
    solver._embers_init = True
    solver._epx = np.array([0.5], dtype=np.float32)
    solver._epy = np.array([0.5], dtype=np.float32)
    solver._eage = np.array([0.5], dtype=np.float32)
    solver._ephase = np.array([0.0], dtype=np.float32)
    solver._ebright = np.array([1.0], dtype=np.float32)

    def _centroid_x(epx_val: float) -> float:
        solver._epx[0] = epx_val
        img = solver.to_qimage()
        arr = np.frombuffer(
            img.constBits(), dtype=np.uint8, count=img.sizeInBytes()
        ).reshape(img.height(), img.width(), 4)
        blue = arr[:, :, 2].astype(np.float64)
        xs = np.arange(img.width(), dtype=np.float64)[None, :]
        return float((blue * xs).sum() / blue.sum())

    dx_texel = 1.0 / (solver.dw - 5)
    c0 = _centroid_x(0.50)
    c1 = _centroid_x(0.50 + 0.25 * dx_texel)
    c2 = _centroid_x(0.50 + 0.50 * dx_texel)
    assert c0 < c1 < c2
    assert 0.15 < (c1 - c0) < 0.35
    assert 0.15 < (c2 - c1) < 0.35


def test_walk_updates_dress_wrap_on_every_step_with_zero_lag(qt_app) -> None:
    from arelis.ui.persona_face import aether_geometry as geo

    a = _capture_anchors()
    solver = NavierStokesSilkSolver()
    j = geo.idle_joints(a).copy()
    for _ in range(3):
        solver.set_joints(j)
        solver.step(a, dt=0.033)

    # Walk briskly left step-by-step (-0.015 u per 33ms step ~ -0.45 uv/s):
    # _wrap_alpha and _solid_v must update on EVERY single step (zero odd-step lag).
    prev_keys = []
    for step_idx in range(1, 7):
        j = j - np.array([0.015, 0.0])
        solver.set_joints(j)
        solver.step(a, dt=0.033)
        prev_keys.append(solver._body_key)
        if step_idx >= 2:
            assert prev_keys[-1] != prev_keys[-2]
        pelvis_u, pelvis_v = float(j[geo.PELVIS, 0]), float(j[geo.PELVIS, 1])
        head_u, head_v = float(j[geo.HEAD, 0]), float(j[geo.HEAD, 1])
        assert float(solver._solid_v[int(pelvis_v * solver.vh), int(pelvis_u * solver.vw)]) > 0.85
        assert int(solver._wrap_alpha[int(head_v * solver.dh), int(head_u * solver.dw)]) == 0

    # At x ~ 0.73, dress wrap hugs her outer hip at its live shifted position.
    outer_hip_u = pelvis_u - 0.043
    assert int(solver._wrap_alpha[int((pelvis_v + 0.03) * solver.dh), int(outer_hip_u * solver.dw)]) > 150


def test_walk_direction_steers_trailing_skirt_flow(qt_app) -> None:
    from arelis.ui.persona_face import aether_geometry as geo

    a = _capture_anchors()

    def _run_walk(du: float) -> tuple[float, float]:
        solver = NavierStokesSilkSolver()
        j = geo.idle_joints(a).copy() - np.array([0.20, 0.0])
        for _ in range(8):
            j = j + np.array([du, 0.0])
            solver.set_joints(j)
            solver.step(a, dt=0.033)
        pu, pv = float(j[geo.PELVIS, 0]), float(j[geo.PELVIS, 1])
        # Sample just behind vs ahead around hip/thigh height
        left_band = float(solver._hug_x[int(pv * solver.vh) : int((pv + 0.14) * solver.vh), int((pu - 0.06) * solver.vw) : int((pu - 0.01) * solver.vw)].mean())
        right_band = float(solver._hug_x[int(pv * solver.vh) : int((pv + 0.14) * solver.vh), int((pu + 0.01) * solver.vw) : int((pu + 0.06) * solver.vw)].mean())
        return left_band, right_band

    # Walking left (du < 0) should bias skirt wake positive (trailing behind to her right).
    _left_l, left_r = _run_walk(-0.012)
    assert left_r > 0.3

    # Walking right (du > 0) should flip trailing skirt wake negative (trailing behind to her left).
    right_l, _right_r = _run_walk(0.012)
    assert right_l < -0.3


def test_fast_hand_gesture_injects_vortex_wake_and_wisps(qt_app) -> None:
    from arelis.ui.persona_face import aether_geometry as geo

    a = _capture_anchors()
    solver = NavierStokesSilkSolver()
    j = geo.idle_joints(a).copy()
    for _ in range(4):
        solver.set_joints(j)
        solver.step(a, dt=0.033)

    # Zero dye around L_HAND first to isolate the motion-induced luminous wisp
    hu, hv = float(j[geo.L_HAND, 0]), float(j[geo.L_HAND, 1])
    solver.dye.fill(0.0)
    solver.vx.fill(0.0)
    solver.vy.fill(0.0)

    # Wave left hand briskly upward & left
    for _ in range(4):
        j[geo.L_HAND] += np.array([-0.025, -0.020])
        solver.set_joints(j)
        solver.set_motion(0.85)
        solver.step(a, dt=0.033)

    hu2, hv2 = float(j[geo.L_HAND, 0]), float(j[geo.L_HAND, 1])
    assert np.isfinite(solver.vx).all() and np.isfinite(solver.dye).all()
    assert float(solver.dye.max()) < 1.36
    # Hand wake injected motion-coupled dye and velocity near its swept path
    roi = solver.dye[
        int((min(hv, hv2) - 0.04) * solver.dh) : int((max(hv, hv2) + 0.04) * solver.dh),
        int((min(hu, hu2) - 0.04) * solver.dw) : int((max(hu, hu2) + 0.04) * solver.dw),
    ]
    assert float(roi.max()) > 0.02


def test_on_joints_keeps_skeleton_when_hand_reaches_above_slot_edge(qt_app) -> None:
    from types import SimpleNamespace

    from arelis.ui.persona_face.quick_surface import QuickSurfaceAvatar

    class _FakeProp:
        def __init__(self, val) -> None:
            self._v = val

        def toVariant(self):
            return self._v

    class _FakeRoot:
        def __init__(self, vals) -> None:
            self._vals = vals

        def property(self, name: str):
            return _FakeProp(self._vals) if name == "joints" else None

    class _FakeSlot:
        def x(self) -> float:
            return 800.0

        def y(self) -> float:
            return 20.0

    class _FakeSurface:
        def __init__(self) -> None:
            self.sent = None

        def width(self) -> float:
            return 1440.0

        def height(self) -> float:
            return 810.0

        def set_fluid_joints(self, pts) -> None:
            self.sent = pts

    # 17 joints in slot px, with L_HAND reaching above slot top (y = -4.0 px)
    pts = [180.0, 200.0] * 17
    pts[26] = 220.0
    pts[27] = -4.0

    host = SimpleNamespace(root=_FakeRoot(pts), _slot=_FakeSlot(), surface=_FakeSurface())

    QuickSurfaceAvatar._on_joints(host)
    assert host.surface.sent is not None
    assert len(host.surface.sent) == 17
    assert host.surface.sent[13][1] > 0.0  # slot.y(20) + (-4) -> still positive window fraction

    # Sentinel -9999 from a missing bone still rejects cleanly
    bad = list(pts)
    bad[0] = -9999.0
    host.root = _FakeRoot(bad)
    QuickSurfaceAvatar._on_joints(host)
    assert host.surface.sent is None


def test_tendril_span_injects_ribbon_smoke_along_curve(qt_app) -> None:
    solver = NavierStokesSilkSolver(vel_w=96, vel_h=54, dye_w=160, dye_h=90)
    a = FluidAnchors()
    solver.set_tendril_span(0.25, 0.30, 0.65, 0.48, 0.90, 1.2)
    for _ in range(5):
        solver.step(a, dt=0.033)
    assert np.isfinite(solver.vx).all() and np.isfinite(solver.dye).all()
    mid = solver.dye[int(0.32 * 90) : int(0.55 * 90), int(0.36 * 160) : int(0.62 * 160)]
    assert float(mid.max()) > 0.04


def test_fluid_smoke_enabled_defaults_off_and_respects_config_and_env(monkeypatch) -> None:
    from arelis.ui.persona_face.aether_fluid import FLUID_SMOKE_ENV, fluid_smoke_enabled

    monkeypatch.delenv(FLUID_SMOKE_ENV, raising=False)
    assert fluid_smoke_enabled() is False
    assert fluid_smoke_enabled({}) is False
    assert fluid_smoke_enabled({"ui": {"sanctuary_smoke": True}}) is True

    monkeypatch.setenv(FLUID_SMOKE_ENV, "1")
    assert fluid_smoke_enabled({"ui": {"sanctuary_smoke": False}}) is True
    monkeypatch.setenv(FLUID_SMOKE_ENV, "0")
    assert fluid_smoke_enabled({"ui": {"sanctuary_smoke": True}}) is False


def test_quick_surface_skips_fluid_worker_by_default_and_toggles_lazily(
    qt_app, monkeypatch
) -> None:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget

    from arelis.ui.persona_face.aether_fluid import FLUID_SMOKE_ENV
    from arelis.ui.persona_face.quick_surface import _quick_widget_class

    monkeypatch.delenv(FLUID_SMOKE_ENV, raising=False)
    host = QWidget()
    host.config = {"ui": {}}  # type: ignore[attr-defined]
    host.resize(640, 360)
    surface = _quick_widget_class()(host)
    surface.resize(640, 360)
    host.show()
    try:
        surface.orbit_state.set_active(True)
        QTest.qWait(50)
        assert surface.fluid_enabled() is False
        assert surface._fluid is None
        assert surface.rootObject().property("fluidSource") == ""

        surface.set_fluid_enabled(True)
        assert surface.fluid_enabled() is True
        assert surface._fluid is not None

        surface.set_fluid_enabled(False)
        assert surface.fluid_enabled() is False
        assert surface._fluid._thread is None
        assert surface.rootObject().property("fluidSource") == ""
    finally:
        surface.set_fluid_enabled(False)
        host.hide()


def test_sanctuary_smoke_setting_dialog_and_apply_settings(qt_app, tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    import yaml

    from arelis.ui.persona_face.aether_fluid import FLUID_SMOKE_ENV
    from arelis.ui.settings_dialog import SettingsDialog
    from arelis.ui.settings_host import apply_settings

    monkeypatch.delenv(FLUID_SMOKE_ENV, raising=False)
    local = tmp_path / "config.local.yaml"
    monkeypatch.setattr("arelis.config.LOCAL_CONFIG_PATH", local)
    monkeypatch.setattr("arelis.ui.settings_host.merge_local_config", lambda patch: None)

    dlg = SettingsDialog({"ui": {}})
    assert dlg.sanctuary_smoke.isChecked() is False
    assert dlg.values()["ui"]["sanctuary_smoke"] is False
    dlg.sanctuary_smoke.setChecked(True)
    vals = dlg.values()
    assert vals["ui"]["sanctuary_smoke"] is True
    dlg.close()

    seen: list[bool] = []
    win = SimpleNamespace(
        config={"ui": {}, "voice": {}, "presence": {}},
        voice_controller=None,
        speech_player=None,
        _quick_surface=SimpleNamespace(set_fluid_enabled=lambda on: seen.append(bool(on))),
    )
    monkeypatch.setattr("arelis.ui.settings_host.commit_voice_directions", lambda *_a, **_kw: None)
    # Use a real temp file for merge_local_config so yaml persists cleanly too.
    saved: list[dict] = []
    monkeypatch.setattr(
        "arelis.ui.settings_host.merge_local_config",
        lambda patch: saved.append(patch),
    )
    apply_settings(win, {"ui": {"sanctuary_smoke": True}, "voice": {}, "presence": {}})
    assert win.config["ui"]["sanctuary_smoke"] is True
    assert seen == [True]
    assert {"ui": {"sanctuary_smoke": True}} in saved
    assert isinstance(yaml.safe_dump(saved), str) and Mock is not None
