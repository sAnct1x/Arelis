"""Wave 1 regression tests for real-hardware 0.3.5 findings."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from PySide6.QtCore import QMimeData, QRect, Qt, QUrl
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QWidget

from arelis.config import DEFAULT_CONFIG_PATH
from arelis.core import prompt_sections as sections
from arelis.core import turn_prepare as subject
from arelis.core.agent_loop_helpers import _tool_arg_progress_line
from arelis.physics.constants import AU_M
from arelis.ui.filament_desk import FilamentDesk
from arelis.ui.panels.conversation_composer import _ComposerLineEdit
from arelis.ui.reality_bridge import RealitySolarController
from arelis.ui.window_chrome import WindowChrome
from arelis.voice.wake import match_wake


async def test_prepare_turn_keeps_prefix_identical_across_speak_and_typed(monkeypatch) -> None:
    prefixes: list[list[dict[str, str]]] = []
    tails: list[list[dict[str, str]]] = []
    loop = SimpleNamespace(
        persona="PERSONA",
        config={"_reply_language": "en"},
        tools=SimpleNamespace(
            chat_tools=lambda names=None, *, param_hints=False: [],
            get=lambda _name: None,
            names=lambda: [],
        ),
        _expected_tools=set(),
        _active_facts_line=lambda: "FACTS",
        _token_ratios={"model": 4.0},
        _default_max_rounds=8,
        router=SimpleNamespace(model_for=lambda _r: "model", active_model="model"),
        memory=SimpleNamespace(
            add=lambda *_a: None,
            remember_turn_block=lambda b: tails.append(list(b)),
            messages=[],
            chars_per_token=4.0,
            sink=SimpleNamespace(recent_episodes=lambda **_k: []),
        ),
        bus=SimpleNamespace(publish=lambda _e: _noop()),
        _timer=None,
    )

    async def _noop() -> None:
        return None

    async def _messages_for_turn(messages, *_a, turn_tail=None, **_k):
        prefixes.append(list(messages))
        return [*messages, *(turn_tail or [])]

    loop._messages_for_turn = _messages_for_turn
    monkeypatch.setattr(subject, "static_system_prefix", lambda p: [{"role": "system", "content": p}])
    monkeypatch.setattr(sections, "standing_profile_prompt_line", lambda **_: "PROFILE")
    monkeypatch.setattr(sections, "contacts_prompt_line", lambda: "CONTACTS")
    monkeypatch.setattr(sections, "theme_line", lambda: "THEME")
    monkeypatch.setattr(sections, "now_line", lambda _c: "NOW")
    monkeypatch.setattr(subject, "_context_limits", lambda *_a, **_k: _pair())
    monkeypatch.setattr(subject, "context_budget", lambda *_a, **_k: 2048)

    async def _pair() -> tuple[int, int]:
        return (8192, 512)

    async def _empty_mem(*_a, **_k):
        return ""

    monkeypatch.setattr(subject, "memories_prompt_for_turn", _empty_mem)
    monkeypatch.setattr(subject, "_reconstruct_turn_drafts", lambda *_: subject._TurnDrafts(None, None, None, False))

    loop.config["_speak_replies"] = False
    ctx_typed = await subject.prepare_turn(loop, "hello", "fast")
    loop.config["_speak_replies"] = True
    ctx_spoken = await subject.prepare_turn(loop, "hello", "fast")

    assert ctx_typed is not None and ctx_spoken is not None
    assert prefixes[0] == prefixes[1]
    assert not any("speaking aloud" in m["content"] for m in tails[0])
    assert any("speaking aloud" in m["content"] for m in tails[1])


def test_wake_default_silence_is_500ms_and_matches_arelus() -> None:
    cfg = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    assert cfg["voice"]["wake"]["silence_ms"] == 500
    assert match_wake("Hey, Arelus") == ""
    assert match_wake("Arelis") is None


def test_filament_toggle_span_toggles_filled_desk_and_restore(qt_app) -> None:
    class _FakeTitleBar:
        def __init__(self) -> None:
            self.span = 1

        def set_span_choice(self, n: int) -> None:
            self.span = n

        def set_span_available(self, _n: int) -> None:
            return None

        def sync_window_state(self, _w: object) -> None:
            return None

    win = QWidget()
    win.title_bar = _FakeTitleBar()
    win.config = {"ui": {"filament_span": 1}}
    win._filament_span = 1
    win._filament = SimpleNamespace(set_span=lambda _n: None)
    desk = FilamentDesk(win)
    desk._filament_can_claim_desk = lambda: True  # type: ignore[method-assign]
    desk._filament_apply_shape = lambda: None  # type: ignore[method-assign]
    avail = win.screen().availableGeometry()
    desk._filament_pin_home = lambda: QRect(avail)  # type: ignore[method-assign]

    filled = {"called": 0}
    desk._filament_fill_home_desk = lambda pinned: (  # type: ignore[method-assign]
        filled.__setitem__("called", filled["called"] + 1),
        win.setGeometry(pinned),
    )

    win.show()
    win.setGeometry(avail)
    qt_app.processEvents()
    assert desk._filament_is_spanned() is True

    desk._filament_toggle_span()
    assert win.width() < int(avail.width() * 0.92)
    assert desk._filament_is_spanned() is False

    desk._filament_toggle_span()
    assert filled["called"] == 1
    assert desk._filament_is_spanned() is True
    win.close()


def test_composer_paste_local_files_emits_signal(qt_app, tmp_path: Path, monkeypatch) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"png")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(sample))])
    fake_clip = SimpleNamespace(mimeData=lambda: mime)
    monkeypatch.setattr("arelis.ui.panels.conversation_composer.QApplication.clipboard", lambda: fake_clip)

    editor = _ComposerLineEdit()
    seen: list[list[str]] = []
    editor.files_paste_requested.connect(lambda paths: seen.append(list(paths)))

    with patch.object(QKeyEvent, "matches", return_value=True):
        ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        editor.keyPressEvent(ev)

    assert len(seen) == 1
    assert Path(seen[0][0]) == sample
    editor.close()


def test_tool_arg_progress_line_drops_character_count_chatter() -> None:
    assert "characters so far" not in _tool_arg_progress_line("document", 132)
    assert _tool_arg_progress_line("image", 132) == ""


def test_solar_fly_to_sun_zooms_in_and_reset_frames_overview(qt_app) -> None:
    ctrl = RealitySolarController()
    sun = SimpleNamespace(name="Sun", kind="star", radius=696_340_000.0)
    ctrl._system = SimpleNamespace(
        lock="Earth",
        nbody=SimpleNamespace(find=lambda n: sun if n == "Sun" else None),
    )
    ctrl._rebuild_frame_payload = lambda **_k: None  # type: ignore[method-assign]
    flies: list[tuple[float, float, float]] = []
    ctrl.cameraFlyRequested.connect(lambda d, y, p: flies.append((d, y, p)))

    ctrl.flyToBody("Sun")
    assert flies[-1][0] < 1.0 * AU_M
    assert ctrl._cam_dist_m < 1.0 * AU_M

    ctrl.frameOverview()
    assert flies[-1][0] == 26.0 * AU_M
    assert ctrl._cam_dist_m == 26.0 * AU_M


def test_tick_atmosphere_skips_when_world_window_is_visible() -> None:
    class _Dummy(WindowChrome):
        def __init__(self) -> None:
            self._atmosphere_phase = 2.0
            self.world_window = SimpleNamespace(isVisible=lambda: True)

        def isMinimized(self) -> bool:
            return False

        def isVisible(self) -> bool:
            return True

    dummy = _Dummy()
    dummy._tick_atmosphere()
    assert dummy._atmosphere_phase == 2.0
