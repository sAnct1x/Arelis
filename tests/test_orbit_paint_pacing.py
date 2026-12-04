"""The orbit must not re-render its vector scene for repaints it did not cause."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QWidget

from arelis.ui import void_idle
from arelis.ui.void_idle import OrbitCanvas, orbit_interval_ms


def test_foreign_repaints_blit_cache_and_tick_is_cost_paced(qapp=None):
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.resize(400, 400)
    orbit = OrbitCanvas(host)
    host.show()
    app.processEvents()
    first = orbit.renders
    # 30 repaints driven by something else (her avatar frames over the orbit).
    for _ in range(30):
        orbit.repaint()
    assert orbit.renders - first <= 1
    # A tick moves the orbit: one fresh render.
    orbit._tick()
    orbit.repaint()
    assert orbit.renders - first <= 2
    assert orbit._timer.isSingleShot()
    assert orbit_interval_ms(10.0) >= 8 * 10.0
    void_idle.set_avatar_warming(True)
    try:
        assert orbit_interval_ms(0.5) >= 250
    finally:
        void_idle.set_avatar_warming(False)
    host.deleteLater()


def test_orbit_timer_stays_stopped_in_filament_or_when_hidden(monkeypatch) -> None:
    """OrbitCanvas must not burn ticks while hidden or under filament theme."""
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.resize(400, 400)
    orbit = OrbitCanvas(host)
    theme = {"name": "filament"}
    monkeypatch.setattr(void_idle, "active_theme", lambda: theme["name"])

    host.show()
    app.processEvents()
    orbit.set_animating(True)
    orbit.set_thinking(True)
    assert not orbit._timer.isActive()
    orbit._tick()
    assert not orbit._timer.isActive()

    theme["name"] = "sodium"
    host.hide()
    app.processEvents()
    orbit._tick()
    assert not orbit._timer.isActive()

    host.show()
    app.processEvents()
    orbit.set_animating(True)
    assert orbit._timer.isActive()
    orbit.set_animating(False)
    host.deleteLater()


def test_pulse_icons_cache_by_integer_glow_and_theme(monkeypatch) -> None:
    """Voice pulse icons reuse cached QIcons when integer glow and theme match."""
    from PySide6.QtGui import QColor

    from arelis.ui import icons

    _app = QApplication.instance() or QApplication([])
    icons.clear_icon_cache()
    palette = {
        "accent": QColor("#33aa88"),
        "accent2": QColor("#226655"),
        "status_white": QColor("#ffffff"),
    }
    monkeypatch.setattr(icons, "color", lambda name: QColor(palette[name]))

    a = icons.conversation_icon(32, live=True, pulse=0.80)
    b = icons.conversation_icon(32, live=True, pulse=0.81)
    assert a is b

    m1 = icons.microphone_icon(24, live=True, pulse=0.80)
    m2 = icons.microphone_icon(24, live=True, pulse=0.81)
    assert m1 is m2

    palette["accent"] = QColor("#cc6622")
    c = icons.conversation_icon(32, live=True, pulse=0.80)
    assert c is not a
    icons.clear_icon_cache()
