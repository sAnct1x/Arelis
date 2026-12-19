"""Filament never opens the webcam on its own; only explicit Start camera starts it."""

from __future__ import annotations

from PySide6.QtTest import QTest

FILAMENT = {"default_width": 1400, "default_height": 900, "theme": "filament", "filament_ack": True}


def _spy_camera(monkeypatch) -> list[str]:
    from arelis.ui.panels import camera as cam

    opened: list[str] = []

    def start(self, *_a, **_k) -> None:
        opened.append("start")
        self._running = True

    monkeypatch.setattr(cam.CameraPanel, "start", start)
    monkeypatch.setattr(cam, "QCamera", lambda *_a, **_k: opened.append("QCamera"))
    monkeypatch.setattr(cam, "QMediaCaptureSession", lambda *_a: opened.append("session"))
    return opened


def test_startup_and_filament_layout_never_open_the_camera(arelis_window, monkeypatch) -> None:
    opened = _spy_camera(monkeypatch)
    w = arelis_window({"ui": {**FILAMENT, "hands_chip": True}})
    w.show()
    QTest.qWait(1500)
    w.filament._filament_set_chat_open(True)
    QTest.qWait(300)
    assert opened == []


def test_camera_tile_left_open_last_session_stays_closed_at_launch(
    arelis_window, monkeypatch, tmp_path
) -> None:
    from arelis.ui import layout_store
    from arelis.ui.layout_store import save_window_layout

    monkeypatch.setattr(layout_store, "_settings_path", lambda: tmp_path / "ui_layout.ini")

    opened = _spy_camera(monkeypatch)
    first = arelis_window({"ui": dict(FILAMENT)})
    first.show()
    QTest.qWait(300)
    first.camera_dock.setFloating(True)  # a Filament tile
    first.camera_dock.show()
    QTest.qWait(300)
    save_window_layout(first)
    first.hide()
    opened.clear()
    w = arelis_window({"ui": dict(FILAMENT)})
    w.show()
    QTest.qWait(1000)
    assert opened == []
    assert not w.camera_dock.isVisible()


def test_opening_the_camera_tile_waits_for_start_camera(arelis_window, monkeypatch) -> None:
    from arelis.ui.panels import camera as cam

    opened = _spy_camera(monkeypatch)
    monkeypatch.setattr(cam.CameraPanel, "problem", lambda self: None)
    w = arelis_window({"ui": dict(FILAMENT)})
    w.show()
    QTest.qWait(300)
    w._toggle_camera(True)  # the camera window from the menu or title bar
    QTest.qWait(300)
    assert w.camera_dock.isVisible() and opened == []
    assert w.camera.start_btn.text() == "Start camera"
    w.camera.start_btn.setEnabled(True)
    w.camera.start_btn.click()
    assert opened == ["start"]
