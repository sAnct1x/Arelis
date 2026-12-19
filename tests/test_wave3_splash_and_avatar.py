"""Wave 3 regression tests for Avatar.qml NoAA and startup/splash polish."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt

from arelis.llm.router import ModelRouter
from arelis.llm.startup import run_model_warmup
from arelis.ui.startup_gate import hold_until_ready


def test_avatar_qml_disables_msaa_to_prevent_face_z_fighting() -> None:
    src = Path("arelis/ui/persona_face/qq3d/Avatar.qml").read_text(encoding="utf-8")
    assert "antialiasingMode: SceneEnvironment.NoAA" in src
    assert "SceneEnvironment.MSAA" not in src


def test_enter_presence_on_hidden_maximized_window_does_not_show_window(arelis_window) -> None:
    w = arelis_window({"ui": {"default_width": 1000, "default_height": 700, "theme": "sodium"}})
    assert not w.isVisible()
    w.setWindowState(Qt.WindowState.WindowMaximized)
    assert w.isMaximized()
    w.filament.take_hwnd()
    assert not w.isVisible()
    assert not w.isMaximized()


def test_model_router_pin_gate_releases_before_warmup_gate() -> None:
    async def _run() -> None:
        class _DummyProvider:
            async def warm(self, _model: str) -> None:
                return None

        router = ModelRouter(
            _DummyProvider(),  # type: ignore[arg-type]
            {"fast": "qwen4", "research": "qwen4"},
            warm_on_start=True,
        )
        assert not router.pin_pending()
        assert not router.warmup_pending()

        router.arm_warmup()
        assert router.pin_pending()
        assert router.warmup_pending()

        router.mark_pin_done()
        assert not router.pin_pending()
        assert router.warmup_pending()

        router.mark_warmup_done()
        assert not router.pin_pending()
        assert not router.warmup_pending()

    asyncio.run(_run())


def test_run_model_warmup_releases_pin_gate_before_prefix_seed() -> None:
    async def _run() -> None:
        states: dict[str, bool] = {}

        class _DummyBus:
            async def publish(self, _ev) -> None:
                return None

        class _DummyProvider:
            async def warm(self, _model: str) -> None:
                return None

            async def prefill(self, *_a, **_k) -> None:
                return None

        router = ModelRouter(
            _DummyProvider(),  # type: ignore[arg-type]
            {"fast": "qwen4", "research": "qwen4"},
            warm_on_start=True,
        )

        async def _fake_seed(_bus, r, _prefix) -> None:
            states["pin_during_seed"] = r.pin_pending()
            states["warmup_during_seed"] = r.warmup_pending()

        import arelis.llm.startup as startup_mod

        orig_seed = startup_mod.seed_prefix_cache
        startup_mod.seed_prefix_cache = _fake_seed
        try:
            router.arm_warmup()
            prefix = startup_mod.PrefixWarmup(messages=[], tools=[], num_ctx=4096)
            await run_model_warmup(_DummyBus(), router, prefix=prefix)  # type: ignore[arg-type]
        finally:
            startup_mod.seed_prefix_cache = orig_seed

        assert states["pin_during_seed"] is False
        assert states["warmup_during_seed"] is True
        assert router.pin_pending() is False
        assert router.warmup_pending() is False

    asyncio.run(_run())


def test_startup_gate_opens_once_pin_clears_while_warmup_continues(
    arelis_window, qt_app, monkeypatch
) -> None:
    w = arelis_window({"ui": {"default_width": 1000, "default_height": 700, "theme": "night"}})
    w.show()
    qt_app.processEvents()

    pin = {"v": True}
    warmup = {"v": True}
    monkeypatch.setattr(w.persona_panel, "scene_pending", lambda: False)
    monkeypatch.setattr(
        w,
        "router",
        SimpleNamespace(
            pin_pending=lambda: pin["v"],
            warmup_pending=lambda: warmup["v"],
        ),
    )

    focused = {"count": 0}
    monkeypatch.setattr(w, "_focus_composer_after_show", lambda: focused.__setitem__("count", focused["count"] + 1))

    splash = SimpleNamespace(closed=0, note=lambda _t: None)
    splash.finish = lambda: setattr(splash, "closed", splash.closed + 1)
    gate = hold_until_ready(w, splash)
    gate._poll()
    w.repaint()
    gate._poll()
    assert (splash.closed, w.windowOpacity(), focused["count"]) == (0, 0.0, 0)

    pin["v"] = False
    gate._poll()
    w.repaint()
    gate._poll()
    assert (splash.closed, w.windowOpacity(), focused["count"]) == (1, 1.0, 1)
    assert warmup["v"] is True


def test_focus_composer_after_show_skips_until_startup_gate_done(
    arelis_window, monkeypatch
) -> None:
    w = arelis_window({"ui": {"default_width": 1000, "default_height": 700, "theme": "night"}})
    calls = {"count": 0}
    monkeypatch.setattr("arelis.ui.foreground.quiet_launch", lambda _w: False)
    monkeypatch.setattr(
        w.conversation,
        "focus_input",
        lambda: calls.__setitem__("count", calls["count"] + 1),
    )

    w._startup_gate = SimpleNamespace(done=False)
    w._focus_composer_after_show()
    assert calls["count"] == 0

    w._startup_gate.done = True
    w._focus_composer_after_show()
    assert calls["count"] == 1


def test_persona_panel_scene_pending_waits_for_first_shown_frame(qt_app) -> None:
    from arelis.ui.persona_face.panel import PersonaPanel

    panel = PersonaPanel()
    panel.loading.hide()

    # Non-QuickSurface hosts (or tests) without `_shown` clear immediately once loading hides.
    panel.web = SimpleNamespace()
    assert panel.scene_pending() is False

    # QuickSurfaceAvatar hosts stay pending after `loading.hide()` until `_shown()` turns True.
    shown = {"v": False}
    panel.web = SimpleNamespace(_shown=lambda: shown["v"])
    assert panel.scene_pending() is True
    shown["v"] = True
    assert panel.scene_pending() is False

    panel.web = None
    assert panel.scene_pending() is False
    panel.deleteLater()


def test_pipeline_cache_save_after_pose_and_avatar_qml_fingerprint(tmp_path, monkeypatch) -> None:
    from PySide6.QtQuick import QQuickRenderControl, QQuickWindow

    from arelis.ui.persona_face import qq3d_model, qq3d_render

    monkeypatch.setattr(qq3d_model, "_PIPELINE_CACHE_FORMAT", 2)
    fake_entry = tmp_path / "Avatar.qml"
    fake_entry.write_text("Item { property string v: 'a' }\n", encoding="utf-8")
    monkeypatch.setattr(qq3d_model, "ENTRY", fake_entry)

    k1 = qq3d_model.pipeline_cache_key()
    assert k1.startswith("2|")
    fake_entry.write_text("Item { property string v: 'b' }\n", encoding="utf-8")
    k2 = qq3d_model.pipeline_cache_key()
    assert k1 != k2

    ctrl = QQuickRenderControl()
    win = QQuickWindow(ctrl)
    rt = qq3d_render._RenderThread(ctrl, win)
    saves = {"count": 0}
    monkeypatch.setattr(rt, "_save_pipeline_cache", lambda: saves.__setitem__("count", saves["count"] + 1))

    rt.save_cache_after(3)
    assert rt._cache_save_after_seq == 3
    rt._drawn = 2
    rt._maybe_save_posed_cache()
    assert saves["count"] == 0
    rt._drawn = 3
    rt._maybe_save_posed_cache()
    assert saves["count"] == 1
    assert rt._cache_save_after_seq is None

    win.deleteLater()
    ctrl.deleteLater()


def test_body_shell_shaders_tune_cleft_bust_waist_and_calves() -> None:
    root = Path("arelis/assets/qq3d/aether_shaders")
    names = ("L8", "L10", "L12", "L14", "L16", "L17", "L21", "L23", "L29", "L30", "L34", "L35", "L36")
    for n in names:
        src = (root / f"{n}.frag").read_text(encoding="utf-8")
        assert "float cleft = 1.0 - smoothstep(0.025, 0.065, abs(vO.x - uFace.x));" in src
        assert "float fCleft =" in src
        assert "float armMask =" in src
        assert "float obsidianTone =" in src
        assert "float torsoGrad =" in src


def test_filament_crown_title_points_stay_steady_while_beads_breathe() -> None:
    from PySide6.QtCore import QRect

    from arelis.ui.filament_field import FilamentField
    from arelis.ui.filament_field_orbs import FLOATS, FREE_FLOATS

    field = FilamentField()
    field.crown = True
    field._ring_phase = ""
    field.ring_grow = 1.0
    rect = QRect(0, 0, 1400, 900)
    crown_name = next(n for n, _t, _p in FLOATS if n not in FREE_FLOATS)

    t0 = field.title_point(crown_name, rect)
    r0 = field.title_point("reality", rect)
    for _ in range(25):
        field.tick(0.05)
    t1 = field.title_point(crown_name, rect)
    r1 = field.title_point("reality", rect)
    assert t0 == t1
    assert r0 == r1


def test_sentinel_mote_is_in_bottom_left_aligned_with_reality() -> None:
    from arelis.ui.filament_field_orbs import _REALITY_INSET_X
    from arelis.ui.sentinel_presence import MOTE_X, MOTE_Y

    assert MOTE_X == int(_REALITY_INSET_X) == 110
    assert MOTE_Y == 1252


def test_mixer_qml_damps_lower_body_chain_in_lockstep_with_hip() -> None:
    src = Path("arelis/ui/persona_q3d/Mixer.qml").read_text(encoding="utf-8")
    for bone in ("CC_Base_Pelvis", "CC_Base_L_Thigh", "CC_Base_R_Thigh", "CC_Base_L_Calf", "CC_Base_R_Calf"):
        assert bone in src
    assert "_lowerBody" in src
    assert "pose[lidx] = mixValue(pose[lidx], _bones[lidx].rest, hipDamp)" in src


