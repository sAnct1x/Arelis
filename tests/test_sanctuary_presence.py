"""Tests for Living Sanctuary Spatial Registry, Living Tendril, and Partner Agency."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QObject, QPointF, Signal
from PySide6.QtWidgets import QWidget

from arelis.core.events import Event, EventType
from arelis.ui import event_host, sanctuary_presence
from arelis.ui.persona_face.aether_fluid import FluidAnchors, NavierStokesSilkSolver


class _PartnerPanel(QObject):
    action_reached = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.home_x: list[float] = []
        self.reaches: list[tuple] = []
        self.presences: list[dict] = []
        self.look_points: list[tuple[float, float, float]] = []
        self._allow_walk_for_test = True
        self.web = SimpleNamespace(is_ready=lambda: True)

    def set_home_x(self, x: float) -> bool:
        self.home_x.append(x)
        return True

    def reach_for_target(
        self,
        fx: float,
        fy: float,
        tag: str = "",
        gesture: str = "",
        style: str = "",
    ) -> bool:
        self.reaches.append((fx, fy, tag, gesture, style))
        return True

    def set_presence(self, **kw) -> None:
        self.presences.append(kw)

    def set_look_point(self, pitch: float, yaw: float, weight: float) -> None:
        self.look_points.append((pitch, yaw, weight))

    def is_dancing(self) -> bool:
        return False


def _make_window(panel: _PartnerPanel, qt_app) -> QWidget:
    w = QWidget()
    w.resize(1280, 720)
    w.persona_panel = panel
    w._filament_chat_open = False
    w._filament_front = ""
    w._turn_busy = False
    w._away_resting = False
    w.sentinel_window = None
    for attr in ("history_dock", "calendar_window", "camera_dock", "notify_inbox", "contacts_inbox", "world_window"):
        child = QWidget(w)
        child.hide()
        setattr(w, attr, child)
    mote = QWidget(w)
    mote.setGeometry(40, 610, 76, 64)
    w.sentinel_mote = mote

    pts = {
        "history": QPointF(210.0, 260.0),
        "days": QPointF(500.0, 240.0),
        "camera": QPointF(420.0, 190.0),
        "notify": QPointF(290.0, 200.0),
        "contacts": QPointF(360.0, 170.0),
        "chat": QPointF(380.0, 310.0),
        "reality": QPointF(180.0, 420.0),
    }
    w._filament = SimpleNamespace(
        _hidden=set(),
        _live={"notify"},
        crown_point=lambda name, _rect: pts.get(name),
    )
    w._tendril_log = []
    w._quick_surface = SimpleNamespace(
        hand_point=lambda: QPointF(710.0, 290.0),
        set_tendril=lambda src, active=False, intensity=1.0, style="", external_progress=None: w._tendril_log.append(
            (src, active, intensity, style, external_progress)
        ),
    )
    return w


def test_grounded_registry_never_invents_ungrounded_targets(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)

    assert sanctuary_presence.resolve_target(w, "empty_space") is None
    t = sanctuary_presence.resolve_target(w, "calendar")
    assert t is not None and t.tag == "days" and t.x == 500.0 and t.y == 240.0

    w._filament._hidden.add("reality")
    assert sanctuary_presence.resolve_target(w, "reality") is None

    s = sanctuary_presence.resolve_target(w, "sentinels")
    assert s is not None and s.tag == "sentinels" and s.y > 500.0


def test_tool_to_sanctuary_node_mapping() -> None:
    assert sanctuary_presence.tool_to_sanctuary_node("agenda") == "days"
    assert sanctuary_presence.tool_to_sanctuary_node("schedule") == "days"
    assert sanctuary_presence.tool_to_sanctuary_node("memory") == "history"
    assert sanctuary_presence.tool_to_sanctuary_node("web_search") == "reality"
    assert sanctuary_presence.tool_to_sanctuary_node("browser") == "reality"
    assert sanctuary_presence.tool_to_sanctuary_node("tile", {"name": "calendar"}) == "days"
    assert sanctuary_presence.tool_to_sanctuary_node("unknown_xyz") is None


def test_dynamic_sanctuary_stance_stays_calmly_poised(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)

    assert sanctuary_presence.OPEN_HOME_X == 0.0
    assert sanctuary_presence.YIELD_HOME_X == 0.0
    assert sanctuary_presence.sync_sanctuary_stance(w) == 0.0
    assert panel.home_x[-1] == 0.0

    w._filament_chat_open = True
    assert sanctuary_presence.sync_sanctuary_stance(w) == 0.0
    assert panel.home_x[-1] == 0.0


def test_reach_and_open_uses_living_tendril_and_deferred_bloom(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)

    opened: list[str] = []
    sanctuary_presence.reach_and_open(w, "days", lambda: opened.append("days"))
    assert opened == []
    assert len(panel.reaches) == 1 and panel.reaches[0][2] == "days"
    assert w._tendril_log[-1][1] is True and w._tendril_log[-1][0] == QPointF(500.0, 240.0)

    panel.action_reached.emit("days")
    assert opened == ["days"]


def test_qwen_tool_execution_drives_living_tendril(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)
    w.thinking = SimpleNamespace(append=lambda *_a, **_k: None)
    w.conversation = SimpleNamespace(set_turn_visible=lambda _b: None)

    event_host.dispatch_event(w, Event(EventType.TOOL_START, {"tool": "web_search", "args": {"query": "test"}}))
    assert w._sanctuary_active_node == "reality"
    assert w._tendril_log[-1][1] is True and w._tendril_log[-1][0] == QPointF(180.0, 420.0)

    event_host.dispatch_event(w, Event(EventType.TOOL_RESULT, {"tool": "web_search", "ok": True, "data": {}}))
    # Retract timer scheduled cleanly without throwing
    assert hasattr(w, "_tendril_retract_timer")


def test_fluid_tendril_contact_injects_vortex_swirls(qt_app) -> None:
    solver = NavierStokesSilkSolver(vel_w=96, vel_h=54, dye_w=160, dye_h=90)
    a = FluidAnchors()
    solver.set_tendril_contact(0.68, 0.52, 1.0)
    for _ in range(4):
        solver.step(a, dt=0.033)
    assert np.isfinite(solver.vx).all() and np.isfinite(solver.dye).all()
    roi = solver.dye[int(0.48 * 90) : int(0.56 * 90), int(0.64 * 160) : int(0.72 * 160)]
    assert float(roi.max()) > 0.04


def test_quick_tendril_qml_compiles_cleanly(qt_app) -> None:
    from pathlib import Path

    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

    qml_path = (
        Path(__file__).resolve().parents[1]
        / "arelis"
        / "ui"
        / "persona_face"
        / "qq3d"
        / "QuickTendril.qml"
    )
    engine = QQmlApplicationEngine()
    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
    assert comp.isReady(), f"QuickTendril.qml errors: {[e.toString() for e in comp.errors()]}"


def test_choose_reach_style_maps_semantic_and_height_modes() -> None:
    target_cls = sanctuary_presence.SanctuaryTarget
    assert (
        sanctuary_presence.choose_reach_style(target_cls("reality", 180, 420, 0.14, 0.58))[0]
        == "cradle"
    )
    assert (
        sanctuary_presence.choose_reach_style(target_cls("chat", 380, 310, 0.30, 0.43))[0]
        == "open_palm"
    )
    assert (
        sanctuary_presence.choose_reach_style(target_cls("sentinels", 74, 610, 0.06, 0.84))[0]
        == "gentle_grab"
    )
    assert (
        sanctuary_presence.choose_reach_style(target_cls("days", 500, 240, 0.39, 0.33))[0]
        == "et_point"
    )


def test_hand_choreo_js_compiles_cleanly(qt_app) -> None:
    from pathlib import Path

    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

    mixer_path = (
        Path(__file__).resolve().parents[1]
        / "arelis"
        / "ui"
        / "persona_q3d"
        / "Mixer.qml"
    )
    engine = QQmlApplicationEngine()
    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(mixer_path)))
    assert comp.isReady(), f"Mixer.qml errors: {[e.toString() for e in comp.errors()]}"


def test_bloom_origin_captures_and_spawns_from_hand_with_zero_delay(monkeypatch, qt_app) -> None:
    from PySide6.QtCore import QPoint, QRect

    from arelis.ui import filament_desk_layout

    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)
    w._filament_opacity = {}
    w._filament.spawn_origin = lambda _n, _l, _r: QPoint(240, 240)
    w._filament.bind_tether = lambda _n, _s: None
    w._filament.bead_point = lambda _n, _r: QPoint(500, 240)

    captured = sanctuary_presence.capture_bloom_origin(w, "days")
    assert captured == QPointF(710.0, 290.0)

    calls: list[tuple] = []
    desk = SimpleNamespace(
        window=w,
        _place_filament_floats=lambda: None,
    )
    monkeypatch.setattr(
        filament_desk_layout,
        "play_tile_grow",
        lambda widget, start, dest, opacity=0.8, delay_ms=None: calls.append(
            (start, dest, opacity, delay_ms)
        ),
    )
    tile = QWidget(w)
    filament_desk_layout.spawn_tile(desk, tile, "days", QRect(100, 120, 320, 280))
    assert len(calls) == 1
    assert calls[0][0] == w.mapToGlobal(QPoint(710, 290))
    assert calls[0][3] == 0

    # Second direct spawn falls back to the tree bead with default delay_ms
    filament_desk_layout.spawn_tile(desk, tile, "days", QRect(100, 120, 320, 280))
    assert calls[1][0] == w.mapToGlobal(QPoint(500, 240))
    assert calls[1][3] is None


def test_hover_curiosity_debounces_glances_and_cancels_cleanly(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)

    sanctuary_presence.on_node_hovered(w, "history", delay_ms=40)
    assert panel.look_points == []
    sanctuary_presence.on_node_hovered(w, "")
    qt_app.processEvents()
    assert getattr(w, "_sanctuary_active_reason", "") == ""

    sanctuary_presence.on_node_hovered(w, "chat", delay_ms=40)
    for _ in range(15):
        qt_app.processEvents()
        if getattr(w, "_sanctuary_active_reason", "") == "hover":
            break
        import time

        time.sleep(0.015)
    assert getattr(w, "_sanctuary_active_reason", "") == "hover"
    assert panel.look_points[-1][2] > 0.3
    assert not any(entry[1] for entry in w._tendril_log)

    # Leaving hover withdraws gently and resets look point to user
    sanctuary_presence.on_node_hovered(w, "")
    assert getattr(w, "_sanctuary_active_reason", "") == ""
    assert panel.look_points[-1] == (0.0, 0.0, 0.0)


def test_panel_close_and_rotating_idle_autonomy(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)
    w.isHidden = lambda: False

    sanctuary_presence.on_tool_started(w, "agenda")
    assert panel.presences[-1].get("mood") == "focused"
    assert panel.look_points[-1][2] > 0.6

    sanctuary_presence.react_to_panel_closed(w, "days")
    assert panel.look_points[-1] == (0.0, 0.0, 0.0)
    assert panel.presences[-1].get("gaze") == "user"

    # Cooldown prevents idle pulse right after active work; clearing cooldown fires live-first rotation
    assert sanctuary_presence.sanctuary_idle_tick(w) is None
    w._sanctuary_last_active_t = 0.0
    first = sanctuary_presence.sanctuary_idle_tick(w)
    assert first == "notify"
    w._filament._live.clear()
    w._sanctuary_last_active_t = 0.0
    w._sanctuary_active_node = ""
    second = sanctuary_presence.sanctuary_idle_tick(w)
    w._sanctuary_last_active_t = 0.0
    w._sanctuary_active_node = ""
    third = sanctuary_presence.sanctuary_idle_tick(w)
    assert second is not None and third is not None and second != third


def test_chat_orb_float_click_triggers_react_and_close_reset(monkeypatch, qt_app) -> None:
    from arelis.ui import filament_desk_presence

    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _PartnerPanel()
    w = _make_window(panel, qt_app)
    desk = SimpleNamespace(
        window=w,
        _filament_set_chat_open=lambda on: setattr(w, "_filament_chat_open", bool(on)),
        _filament_plate_open=lambda _p: False,
        _filament_open_reality=lambda: None,
    )

    filament_desk_presence.on_filament_float(desk, "chat")
    assert w._filament_chat_open is True
    assert w._sanctuary_active_node == "chat"
    assert not any(entry[1] for entry in w._tendril_log)

    filament_desk_presence.on_filament_float(desk, "chat")
    assert w._filament_chat_open is False
    assert panel.look_points[-1] == (0.0, 0.0, 0.0)
