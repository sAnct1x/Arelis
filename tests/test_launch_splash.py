"""Launch: the heavy load runs off the UI thread while her splash keeps breathing."""

import threading
import time

from PySide6.QtWidgets import QApplication

from arelis.ui.splash import LaunchSplash, run_off_ui


def test_load_runs_off_ui_while_splash_animates() -> None:
    QApplication.instance() or QApplication([])
    splash = LaunchSplash()
    splash.start()
    seen = splash.frames

    def work():
        time.sleep(0.4)
        return threading.current_thread()

    try:
        ran_on = run_off_ui(splash, "Loading model", work)
        assert ran_on is not threading.main_thread()
        assert splash.status() == "Loading model"
        assert splash.frames - seen >= 3  # it kept painting during the load
    finally:
        splash.finish()


def test_no_window_is_up_before_first_run_setup(monkeypatch, tmp_path) -> None:
    """The installer probe's first titled window must be the welcome dialog, not her splash."""
    QApplication.instance() or QApplication([])
    from arelis.ui import launch as launch_mod

    monkeypatch.setenv("ARELIS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launch_mod, "_second_launch", lambda *_a, **_k: 0)
    from PySide6.QtCore import QEvent, QObject

    class _Shows(QObject):
        def __init__(self) -> None:
            super().__init__()
            self.shown: list[str] = []
            self.open = True

        def eventFilter(self, obj, event) -> bool:
            if self.open and event.type() == QEvent.Type.Show and obj.isWidgetType():
                if obj.isWindow():
                    self.shown.append(obj.windowTitle() or obj.objectName())
            return False

    shows = _Shows()
    QApplication.instance().installEventFilter(shows)

    def _setup(*_a, **_k):
        shows.open = False  # only what came up before setup counts
        return None  # unfinished setup: run_ui stops here

    monkeypatch.setattr(launch_mod, "apply_first_run_glass", _setup)
    monkeypatch.setattr("arelis.ui.dialog.notice", lambda *_a, **_k: None)
    try:
        assert launch_mod.run_ui({}) == 1
    finally:
        QApplication.instance().removeEventFilter(shows)
    assert shows.shown == []


def test_the_rings_keep_clear_of_the_edge_and_the_status_line(qt_app) -> None:
    from arelis.ui.splash import _RING_GAP, LaunchSplash

    splash = LaunchSplash()
    _cx, cy = splash.ring_centre()
    outer = LaunchSplash.ring_radius(2, 1.0)  # outer ring at full breath
    assert cy - outer >= _RING_GAP
    assert splash.status_rect().top() - (cy + outer) >= _RING_GAP
    splash.deleteLater()


def test_importing_launch_does_not_eagerly_import_tools() -> None:
    import subprocess
    import sys

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, arelis.ui.launch; assert 'arelis.tools' not in sys.modules",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_run_off_ui_handles_instant_work_without_deadlock() -> None:
    QApplication.instance() or QApplication([])
    splash = LaunchSplash()
    splash.start()
    try:
        for i in range(10):
            assert run_off_ui(splash, "Starting", lambda v=i: v) == i
    finally:
        splash.finish()


def test_handoff_cross_dissolves_window_and_closes_splash() -> None:
    from PySide6.QtWidgets import QWidget

    app = QApplication.instance() or QApplication([])
    win = QWidget()
    win.setWindowOpacity(0.0)
    win.show()
    splash = LaunchSplash()
    splash.start()
    done = {"called": 0}
    splash.handoff(win, on_done=lambda: done.__setitem__("called", done["called"] + 1))
    deadline = time.monotonic() + 2.0
    while done["called"] == 0 and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.015)
    assert done["called"] == 1
    assert win.windowOpacity() == 1.0
    assert splash.status() == "Ready"
    win.close()
    win.deleteLater()


def test_handoff_reduced_motion_sets_ready_status(monkeypatch) -> None:
    from PySide6.QtWidgets import QWidget

    QApplication.instance() or QApplication([])
    monkeypatch.setattr("arelis.ui.motion.motion_enabled", lambda: False)
    win = QWidget()
    win.setWindowOpacity(0.0)
    win.show()
    splash = LaunchSplash()
    splash.start()
    done = {"called": 0}
    splash.handoff(win, on_done=lambda: done.__setitem__("called", done["called"] + 1))
    assert done["called"] == 1
    assert win.windowOpacity() == 1.0
    assert splash.status() == "Ready"
    win.close()
    win.deleteLater()
