"""WorldWindow (Reality V2 plate): Solar V2, Earth V2, Hands sandbox, and Pause overlay."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent

from arelis.spatial.scene import WorldScene


def test_world_window_enters_solar_earth_and_hands(qt_app, monkeypatch, tmp_path) -> None:
    from arelis.physics.engine import rebound_available
    from arelis.physics.runtime import get_system, set_system
    from arelis.ui.world_window import WorldWindow

    monkeypatch.setenv("ARELIS_DATA_DIR", str(tmp_path))
    set_system(None)
    window = WorldWindow(WorldScene())
    window.show()
    qt_app.processEvents()

    window.enter_solar()
    window.solar_v2.ensure_view()
    assert window.solar_v2._layout.count() <= 1
    assert window.stack.currentWidget() is window.solar_v2
    assert window.solar_active()
    assert window.heading.text() == "solar system"
    if rebound_available():
        assert get_system() is not None

    window.enter_hands()
    assert window.stack.currentWidget() is window.panel
    assert window.hands_active()
    assert window.heading.text() == "hands"

    window.enter_earth()
    assert window.stack.currentWidget() is window.earth_v2
    assert window.earth_active()
    assert window.heading.text() == "earth zone"

    window.hide()
    set_system(None)


def test_esc_opens_pause_menu(qt_app, monkeypatch, tmp_path) -> None:
    from arelis.physics.demo import sun_and_planet
    from arelis.physics.engine import rebound_available
    from arelis.physics.runtime import get_system, set_system
    from arelis.physics.scene import SolarSystem
    from arelis.ui.world_window import WorldWindow

    if not rebound_available():
        pytest.skip("REBOUND is not installed")
    monkeypatch.setenv("ARELIS_DATA_DIR", str(tmp_path))
    set_system(SolarSystem.from_states(sun_and_planet(), tracers=0))
    window = WorldWindow(WorldScene())
    window.show()
    qt_app.processEvents()
    window.enter_solar()

    esc = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
    )
    window.keyPressEvent(esc)
    assert window.pause.isVisible()
    assert window.stack.currentWidget() is window.solar_v2
    system = get_system()
    assert system is not None
    assert system.paused is True

    window.pause.keyPressEvent(esc)
    assert not window.pause.isVisible()

    window.keyPressEvent(esc)
    assert window.pause.isVisible()
    window.pause.exit_btn.click()
    qt_app.processEvents()
    assert not window.pause.isVisible()
    assert window.isHidden()
    set_system(None)


def test_world_window_solar_graceful_without_rebound(qt_app, monkeypatch, tmp_path) -> None:
    from arelis.physics.runtime import get_system, set_system
    from arelis.ui import reality_bridge
    from arelis.ui.world_window import WorldWindow

    monkeypatch.setenv("ARELIS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(reality_bridge, "rebound_available", lambda: False)
    set_system(None)
    window = WorldWindow(WorldScene())
    window.show()
    qt_app.processEvents()
    window.enter_solar()
    assert window.solar_active()
    assert get_system() is None
    window.hide()
    set_system(None)
