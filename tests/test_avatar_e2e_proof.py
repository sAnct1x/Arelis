"""End-to-end proof covering Prompts, Voice/Mobile, Tile Verbs, Orbs, Menu, Moods, and QML."""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QEventLoop, QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from arelis.core.events import Event, EventType
from arelis.ui import avatar_actions, event_host, tile_host
from arelis.ui.filament_desk_presence import build_filament_menu, on_filament_float
from arelis.ui.persona_face import qq3d_avatar, qq3d_model
from arelis.ui.sentinel_host import SentinelMote
from arelis.ui.window_turn import WindowTurn
from tools.retarget_mixamo import ASSETS_QQ3D_DIR


class _StubPanel(QObject):
    action_reached = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._allow_walk_for_test = True
        self.web = SimpleNamespace(is_ready=lambda: True)
        self.dancing = False
        self.calls: list[tuple] = []

    def walk_and_touch(self, fx: float, fy: float, tag: str, gesture: str = "") -> bool:
        self.calls.append(("walk", round(fx, 3), round(fy, 3), tag, gesture))
        return True

    def cancel_walk(self) -> None:
        self.calls.append(("cancel_walk",))

    def trigger_gesture(self, name: str) -> bool:
        self.calls.append(("gesture", name))
        return True

    def set_dancing(self, on: bool, style: str = "") -> bool:
        self.dancing = bool(on)
        self.calls.append(("dance", bool(on), style))
        return True

    def is_dancing(self) -> bool:
        return self.dancing

    def set_presence(self, **_kw) -> None:
        pass


class _FakeWindow(QWidget):
    def __init__(self, panel: _StubPanel) -> None:
        super().__init__()
        self.resize(1280, 720)
        self.persona_panel = panel
        self.loop = None
        self.bus = SimpleNamespace(publish=lambda _ev: None)
        self.voice_controller = SimpleNamespace(notify_utterance_dropped=lambda: None)
        self.workspace_roots = SimpleNamespace(grant_external_read=lambda _p: None)
        self.conversation = SimpleNamespace(
            insert_dictation=lambda _t: None,
            set_turn_visible=lambda _b: None,
        )
        self.chat = SimpleNamespace(
            add_user=lambda _t, attachments=None: None,
            begin_assistant=lambda: None,
            finish_assistant=lambda _t: None,
        )
        self.thinking = SimpleNamespace(append=lambda *_a, **_k: None)
        self.sentinel_window = None
        self._filament_front = ""
        self._sync_view_checks = lambda: None
        self._theme_actions: dict = {}
        self._lang_actions: dict = {}
        self._filament_chat_open = False
        self._filament_home = None
        self._filament_span = 1
        self._try_tile_speech = lambda t: tile_host.try_tile_speech(self, t)
        for act_name in (
            "act_history",
            "act_notifications",
            "act_camera",
            "act_contacts",
            "act_calendar",
            "act_sentinels",
            "act_world",
            "act_always_on_top",
            "act_shortcuts",
        ):
            setattr(self, act_name, QAction(act_name, self))

    def isVisible(self) -> bool:
        return True


def _dummy_turn_window(panel: _StubPanel) -> SimpleNamespace:
    return SimpleNamespace(
        _overseer_chat_suspend=None,
        _idle_tick=0,
        _current_role="default",
        _try_physics_verb=lambda _t: False,
        _try_tile_speech=lambda _t: False,
        _set_busy=lambda _b: None,
        _show_model_loading=lambda _r: None,
        persona_panel=panel,
        chat=SimpleNamespace(add_user=lambda _t, attachments=None: None),
        bus=SimpleNamespace(publish=lambda _e: "coro"),
        loop=SimpleNamespace(),
        conversation=SimpleNamespace(),
    )


def test_prompts_via_window_turn_trigger_dances_and_gestures(monkeypatch) -> None:
    import arelis.ui.window_turn as wt_mod

    monkeypatch.setattr(wt_mod, "note_engagement", lambda _w: None)
    monkeypatch.setattr(wt_mod, "sync_idle_mode", lambda _w: None)
    monkeypatch.setattr(wt_mod.asyncio, "run_coroutine_threadsafe", lambda c, _l: c)

    panel = _StubPanel()
    w = _dummy_turn_window(panel)

    prompts = [
        "dance",
        "do the macarena",
        "let's salsa",
        "stop dancing",
        "wave to me",
        "two-handed wave",
        "take a bow",
        "salute",
        "clap for me",
        "cast a spell",
        "stretch",
        "look around",
        "shrug",
        "what is a salsa recipe?",
    ]
    for idx, p in enumerate(prompts):
        w._last_avatar_cue = None if idx < len(prompts) - 1 else w._last_avatar_cue
        WindowTurn._on_submit(w, p, "default")

    assert panel.calls == [
        ("dance", True, ""),
        ("dance", True, "macarena"),
        ("dance", True, "salsa"),
        ("dance", False, ""),
        ("gesture", "mx_Waving"),
        ("gesture", "mx_Waving1"),
        ("gesture", "mx_QuickFormalBow"),
        ("gesture", "mx_Salute"),
        ("gesture", "mx_Clapping"),
        ("gesture", "mx_MagicSpellCasting"),
        ("gesture", "mx_ArmStretching"),
        ("gesture", "mx_LookAround"),
        ("gesture", "mx_Shrugging"),
    ]


def test_voice_mobile_and_mood_presence_via_event_host(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(avatar_actions, "active_theme", lambda: "filament")
    panel = _StubPanel()
    win = _FakeWindow(panel)
    win._set_busy = lambda _b: None

    # Dictation does NOT trigger body animation
    event_host.dispatch_event(
        win, Event(EventType.VOICE_TRANSCRIPT, {"text": "dance", "deliver": "dictate"})
    )
    assert panel.calls == []

    # Live voice transcript + immediate matching USER_MESSAGE dedupes to 1 fire
    event_host.dispatch_event(win, Event(EventType.VOICE_TRANSCRIPT, {"text": "do the macarena"}))
    event_host.dispatch_event(
        win, Event(EventType.USER_MESSAGE, {"source": "voice", "text": "do the macarena"})
    )
    assert panel.calls == [("dance", True, "macarena")]

    # Stop dancing via voice, then mobile prompt gesture
    event_host.dispatch_event(
        win, Event(EventType.USER_MESSAGE, {"source": "voice", "text": "stop dancing"})
    )
    event_host.dispatch_event(
        win, Event(EventType.USER_MESSAGE, {"source": "mobile", "text": "wave to me"})
    )
    assert panel.calls[-2:] == [("dance", False, ""), ("gesture", "mx_Waving")]

    # Qwen4 AVATAR_PRESENCE mood reaction + cooldown + suppressed when dancing
    panel.calls.clear()
    event_host.dispatch_event(win, Event(EventType.AVATAR_PRESENCE, {"mood": "excited"}))
    event_host.dispatch_event(win, Event(EventType.AVATAR_PRESENCE, {"mood": "amused"}))
    assert panel.calls == [("gesture", "mx_Excited")]

    panel._last_check = None
    win._last_presence_gesture_t = 0.0
    panel.dancing = True
    event_host.dispatch_event(win, Event(EventType.AVATAR_PRESENCE, {"mood": "amused"}))
    assert len(panel.calls) == 1


def test_tile_verb_and_orb_clicks_walk_then_open(monkeypatch, qt_app) -> None:
    from arelis.ui import sanctuary_presence

    monkeypatch.setattr(avatar_actions, "active_theme", lambda: "filament")
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _StubPanel()
    win = _FakeWindow(panel)
    win.act_calendar.triggered.connect(lambda: applied.append("calendar_action"))
    win._filament = SimpleNamespace(crown_point=lambda _n, _r: QPointF(240.0, 320.0))
    tendril_calls: list[tuple] = []
    win._quick_surface = SimpleNamespace(
        set_tendril=lambda src, active=False, intensity=1.0: tendril_calls.append(
            (src, active, intensity)
        )
    )
    desk = SimpleNamespace(
        window=win,
        _filament_plate_open=lambda _w: False,
        _filament_open_reality=lambda: applied.append("reality_open"),
        _filament_set_chat_open=lambda _b: None,
    )

    # 1. Tile verb "open calendar" via event_host -> grows tendril & reaches, then opens on action_reached
    applied: list[str] = []
    monkeypatch.setattr(tile_host, "apply_tile", lambda _w, n, **_k: applied.append(f"tile:{n}"))
    event_host.dispatch_event(win, Event(EventType.TILE_VERB, {"text": "open calendar"}))
    assert panel.calls[-1][0] == "walk" and panel.calls[-1][3] == "days"
    assert tendril_calls[-1][1] is True
    assert applied == []
    panel.action_reached.emit("days")
    assert applied == ["tile:calendar"]

    # 2. Direct Filament orb click -> snappy immediate open + partner tendril resonance
    on_filament_float(desk, "reality")
    assert "reality_open" in applied
    assert tendril_calls[-1][1] is True


def test_sentinel_mote_and_filament_menu_actions(monkeypatch, qt_app) -> None:
    from arelis.ui import sanctuary_presence

    monkeypatch.setattr(avatar_actions, "active_theme", lambda: "filament")
    monkeypatch.setattr(sanctuary_presence, "active_theme", lambda: "filament")
    panel = _StubPanel()
    owner = QWidget()
    owner.resize(1280, 720)
    owner.persona_panel = panel
    owner.sentinel_window = None
    opened: list[str] = []

    import arelis.ui.sentinel_host as sh

    monkeypatch.setattr(sh, "open_sentinel_window", lambda _o: opened.append("sentinels"))
    mote = SentinelMote(owner)
    owner.sentinel_mote = mote
    tendril_calls: list[tuple] = []
    owner._quick_surface = SimpleNamespace(
        set_tendril=lambda src, active=False, intensity=1.0: tendril_calls.append(
            (src, active, intensity)
        )
    )
    ev = QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease,
        QPointF(10, 10),
        QPointF(10, 10),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    mote.mouseReleaseEvent(ev)
    assert opened == ["sentinels"]
    # Calm partner reaction on direct click: clears tendrils instead of flaring them.
    assert tendril_calls[-1][1] is False

    # Right-click menu has dance + gestures submenus wired directly to panel
    win = _FakeWindow(panel)
    desk = SimpleNamespace(
        window=win,
        _filament_set_span=lambda _k: None,
        _filament_set_chat_open=lambda _b: None,
    )
    menu = build_filament_menu(desk)
    sub_titles = [a.menu().title() for a in menu.actions() if a.menu() is not None]
    assert "dance" in sub_titles and "gestures" in sub_titles
    dance_menu = next(a.menu() for a in menu.actions() if a.menu() and a.menu().title() == "dance")
    gest_menu = next(a.menu() for a in menu.actions() if a.menu() and a.menu().title() == "gestures")
    next(a for a in dance_menu.actions() if a.text() == "macarena").trigger()
    next(a for a in gest_menu.actions() if a.text() == "formal bow").trigger()
    assert ("dance", True, "macarena") in panel.calls
    assert ("gesture", "mx_QuickFormalBow") in panel.calls


def test_live_qq3d_avatar_full_walk_touch_return_and_dance_cycle(monkeypatch, qt_app) -> None:
    monkeypatch.setenv("ARELIS_AVATAR_ENGINE", "qq3d")
    monkeypatch.setenv("ARELIS_AVATAR_QQ3D_DIR", str(ASSETS_QQ3D_DIR))
    monkeypatch.setattr(qq3d_model, "model_dir", lambda: ASSETS_QQ3D_DIR)
    app = QApplication.instance() or QApplication([])
    av = qq3d_avatar.QQ3DAvatar()
    av.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    av.resize(640, 480)
    av.show()

    def wait_until(pred, ms: int = 25000) -> bool:
        elapsed = 0
        while elapsed < ms and not pred():
            loop = QEventLoop()
            QTimer.singleShot(25, loop.quit)
            loop.exec()
            app.processEvents()
            elapsed += 25
        return bool(pred())

    assert wait_until(av.is_ready), "QQ3DAvatar did not become ready"
    root = av.root
    assert int(root.property("clipCount")) == 55
    mixer = root.findChild(QObject, "mixer")
    assert mixer is not None
    mixer.setProperty("running", False)

    reached: list[str] = []
    av.action_reached.connect(reached.append)

    # Distance-smart summon on distant orb (0.20, 0.45): steps ~0.95m, aims, points, opens <=1.4s
    assert av.walk_and_touch(0.20, 0.45, "days", "")
    assert str(root.property("walkPhase")) == "walk_to"
    for _ in range(18):
        mixer.tick(1.0 / 30.0)
        mixer.ticked.emit(1.0 / 30.0)
    assert str(mixer.property("clip")) == "mx_FemaleWalk"
    assert float(root.property("walkWorldX")) < -0.25

    for _ in range(180):
        mixer.tick(1.0 / 30.0)
        mixer.ticked.emit(1.0 / 30.0)
        app.processEvents()
        if str(root.property("walkPhase")) == "idle" and reached:
            break
    assert reached == ["days"]
    assert str(root.property("walkPhase")) == "idle"
    assert abs(float(root.property("walkWorldX"))) < 1e-4

    # Selective head yield activates for neck stretch / bow, 0 for BreathingIdle
    assert av.trigger_gesture("mx_QuickFormalBow")
    for _ in range(25):
        mixer.tick(1.0 / 30.0)
        mixer.ticked.emit(1.0 / 30.0)
    assert float(mixer.property("clipHeadWeight")) > 0.70

    # Salsa suite starts mx_SalsaDancing
    assert av.set_dancing(True, "salsa")
    for _ in range(5):
        mixer.tick(1.0 / 30.0)
        mixer.ticked.emit(1.0 / 30.0)
    assert av.is_dancing() is True
    assert str(mixer.property("clip")) == "mx_SalsaDancing"
    assert av.set_dancing(False, "")
    assert av.is_dancing() is False
    av.close()
