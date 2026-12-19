"""Sentinels window: inset frameless host for the bridge Overseer page.

Hosts the bridge's Overseer in a QWebEngineView. The session token rides in
the URL fragment and is never logged. When the Sentinel child is down the
window shows "Sentinel offline" with a Start button. Theme colours follow
the active Arelis theme. Opening fades Arelis and the orbit tree to 20
percent and hides and disables chat; close, quit, or an error restores
the fade, and closing the window restores chat.
"""

from __future__ import annotations

import logging
import threading
import weakref
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QRadialGradient, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from arelis import sentinel_control
from arelis.ui import overseer_runtime
from arelis.ui.sentinel_host_hud import _SentinelHudMixin
from arelis.ui.sentinel_host_scene import (
    _reduced_motion,
    _save_pipeline_cache,
    _SentinelSceneMixin,
    _use_pipeline_cache,
    overseer_pipeline_cache_path,
)
from arelis.ui.sentinel_presence import (
    PresenceController,
    inset_geometry,
    mote_pos,
    restore_chat_after_overseer,
    suspend_chat_for_overseer,
)
from arelis.ui.theme_tokens import COLORS, active_theme

__all__ = [
    "SentinelMote",
    "SentinelWindow",
    "_reduced_motion",
    "_save_pipeline_cache",
    "_use_pipeline_cache",
    "attach_sentinel_mote",
    "open_sentinel_window",
    "overseer_pipeline_cache_path",
    "teardown_sentinel_window",
]

log = logging.getLogger(__name__)

_POLL_MS = 500
_POLL_TRIES = 24


class SentinelMote(QWidget):
    """Filament astrolabe orb in the bottom-left corner. Click opens the Sentinels window."""

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner)
        self.setObjectName("SentinelMote")
        self.setFixedSize(76, 64)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Sentinels")
        self._hovered = False
        self._owner = owner
        owner.installEventFilter(self)
        self.show()
        self.raise_()
        self.reposition()

    def reposition(self) -> None:
        if self._owner is None:
            return
        x, y = mote_pos(self._owner.width(), self._owner.height())
        self.move(QPoint(max(0, x - self.width() // 2), max(0, y - self.height() // 2)))

    def enterEvent(self, event: Any) -> None:
        self._hovered = True
        self.update()
        if self._owner is not None:
            from arelis.ui.sanctuary_presence import on_node_hovered

            on_node_hovered(self._owner, "sentinels")
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        self._hovered = False
        self.update()
        if self._owner is not None:
            from arelis.ui.sanctuary_presence import on_node_hovered

            on_node_hovered(self._owner, "")
        super().leaveEvent(event)

    def eventFilter(self, watched: QObject, event: Any) -> bool:
        if watched is self._owner and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
            QEvent.Type.Show,
        ):
            self.reposition()
        return super().eventFilter(watched, event)

    def mouseReleaseEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            from arelis.ui.sanctuary_presence import (
                react_to_panel_closed,
                react_to_user_open,
            )

            win = getattr(self._owner, "sentinel_window", None)
            was_open = win is not None and isValid(win) and win.isVisible()
            open_sentinel_window(self._owner)
            if not was_open:
                react_to_user_open(self._owner, "sentinels")
            else:
                react_to_panel_closed(self._owner, "sentinels")
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() * 0.5, 25.0
        hover = 1.0 if self._hovered else 0.0

        # Soft cosmic violet/cyan halo
        r_halo = 22.0 + 2.0 * hover
        halo = QRadialGradient(cx, cy, r_halo)
        halo.setColorAt(0.0, QColor(200, 185, 255, int(110 + 55 * hover)))
        halo.setColorAt(0.38, QColor(145, 112, 255, int(68 + 38 * hover)))
        halo.setColorAt(0.72, QColor(92, 225, 235, int(24 + 20 * hover)))
        halo.setColorAt(1.0, QColor(18, 12, 36, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), r_halo, r_halo)

        # Outer astrolabe ring + cardinal ticks
        outer_pen = QPen(QColor(178, 152, 255, int(115 + 75 * hover)), 1.0)
        painter.setPen(outer_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        r_out = 15.5
        painter.drawEllipse(QPointF(cx, cy), r_out, r_out)
        for dx, dy in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
            painter.drawLine(
                QPointF(cx + (r_out - 2.5) * dx, cy + (r_out - 2.5) * dy),
                QPointF(cx + (r_out + 1.5) * dx, cy + (r_out + 1.5) * dy),
            )

        # Inner luminous cyan-lilac ring
        inner_pen = QPen(QColor(110, 230, 240, int(130 + 70 * hover)), 1.0)
        painter.setPen(inner_pen)
        painter.drawEllipse(QPointF(cx, cy), 8.2, 8.2)

        # Starlight core
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(244, 238, 255, int(220 + 35 * hover)))
        painter.drawEllipse(QPointF(cx, cy), 3.0 + 0.4 * hover, 3.0 + 0.4 * hover)

        # Readable bottom-left caption matching Reality
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.8)
        painter.setFont(font)
        painter.setPen(QColor(232, 224, 255, int(198 + 52 * hover)))
        painter.drawText(
            QRectF(0.0, 46.0, float(self.width()), 16.0),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
            "sentinels",
        )


class _IoRelay(QObject):
    """Hands worker results to a window on the GUI thread, by weak reference only.

    A worker that held the window could drop its last reference and free it on the
    worker thread. Qt cannot stop a QWidget's timers from there, so they fired later
    into freed memory.
    """

    finished = Signal(object, str, object)

    def __init__(self) -> None:
        super().__init__()
        self.finished.connect(self._deliver)

    @Slot(object, str, object)
    def _deliver(self, window_ref: Any, kind: str, result: Any) -> None:
        window = window_ref()
        if window is not None and isValid(window):  # deleteLater may have run first
            window._on_io_finished(kind, result)


_io_relay: _IoRelay | None = None


def _relay() -> _IoRelay:
    """Created on the GUI thread by the first request, then kept for the whole run."""
    global _io_relay
    if _io_relay is None:
        _io_relay = _IoRelay()
    return _io_relay


class SentinelWindow(QWidget, _SentinelSceneMixin, _SentinelHudMixin):
    """Top-level inset Sentinels window: Overseer page, or the offline card."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(None)
        self._io_pending: set[str] = set()
        self._owner = parent
        self.presence = PresenceController()
        self.setObjectName("SentinelWindow")
        self.setWindowTitle("Sentinels")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self._view: Any = None
        self._scene: Any = None
        self._live: Any = None
        self._loaded_url: str | None = None
        self._tries = 0
        self._error = ""
        self._refreshing = False
        self._overlay_flags: dict[str, Any] = {}
        self._prev_lods: dict[str, int] = {}
        self._log_session = overseer_runtime.LogSession()
        self._scene_pushed: Any = None
        self._freeflow: Any = None
        self._hud_pushed: dict[str, Any] | None = None
        self._hud_counts_pushed: tuple[int, ...] | None = None
        # Dispatches sent from this open Overseer: the inspector names them as
        # a task's origin ("task from Dispatch at ...").
        self._dispatches: list[dict[str, Any]] = []
        self._tok_rate_pushed = -1
        self._particle_paths: list[Any] = []
        self._entry_reverse = False
        self._entry_timer = QTimer(self)
        self._entry_timer.setInterval(16)
        self._entry_timer.timeout.connect(self._entry_tick)
        self._snap_timer = QTimer(self)
        self._snap_timer.setInterval(80)
        self._snap_timer.timeout.connect(self._poll_snapshot)
        self._mask_timer = QTimer(self)
        self._mask_timer.setInterval(250)
        self._mask_timer.timeout.connect(self._read_overlay_flags)

        self._stack = QStackedWidget(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._stack)

        self._offline = QWidget(self)
        off = QVBoxLayout(self._offline)
        off.addStretch(1)
        self.offline_label = QLabel("Sentinel offline", self._offline)
        self.offline_label.setObjectName("SentinelOfflineLabel")
        self.start_button = QPushButton("Start", self._offline)
        self.start_button.setObjectName("SentinelStartButton")
        self.start_button.clicked.connect(self.start_sentinel)
        off.addWidget(self.offline_label, 0, alignment=Qt.AlignmentFlag.AlignCenter)
        off.addWidget(self.start_button, 0, alignment=Qt.AlignmentFlag.AlignCenter)
        off.addStretch(1)
        self._stack.addWidget(self._offline)

        self._close_mote = QPushButton("x", self)
        self._close_mote.setObjectName("SentinelCloseMote")
        self._close_mote.setToolTip("Close (Esc)")
        self._close_mote.setFixedSize(28, 28)
        self._close_mote.clicked.connect(self.close)
        self._close_mote.raise_()

        self._hud_bar = QWidget(self)
        self._hud_bar.setObjectName("SentinelHudBar")
        self._hud_bar.setFixedHeight(36)
        hud_row = QHBoxLayout(self._hud_bar)
        hud_row.setContentsMargins(16, 4, 72, 4)
        hud_row.setSpacing(14)
        self._hud_labels: dict[str, QLabel] = {}
        for key, title in (
            ("units", "Units"),
            ("warden", "Warden"),
            ("stalker", "Stalker"),
            ("harvester", "Harvest"),
            ("sanitizer", "Sanitize"),
            ("tripwire", "Tripwire"),
        ):
            lab = QLabel(f"{title} 0", self._hud_bar)
            lab.setObjectName(f"SentinelHud_{key}")
            lab.setAccessibleName(f"{title} 0")
            self._hud_labels[key] = lab
            hud_row.addWidget(lab)
        hud_row.addStretch(1)
        self._hud_bar.move(8, 8)
        self._hud_bar.raise_()

        self._poll = QTimer(self)
        self._poll.setInterval(_POLL_MS)
        self._poll.timeout.connect(self._poll_tick)
        esc = QShortcut(QKeySequence("Esc"), self)
        esc.activated.connect(self.close)
        if parent is not None:
            parent.installEventFilter(self)
        self.apply_theme()
        self._sync_inset()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._owner and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
        ):
            self._sync_inset()
        return super().eventFilter(watched, event)

    def _sync_inset(self) -> None:
        owner = self._owner
        if owner is None:
            self.resize(1200, 780)
            self._place_hud(1200)
            return
        geo = owner.geometry()
        x, y, w, h = inset_geometry(geo.width(), geo.height())
        self.setGeometry(geo.x() + x, geo.y() + y, w, h)
        self._close_mote.move(max(8, w - 46), 48)
        self._place_hud(w)

    def apply_theme(self) -> None:
        bg = COLORS.get("bg0", "#0b0714")
        text = COLORS.get("text", "#e0d4ff")
        accent = COLORS.get("accent", "#a78bfa")
        well = COLORS.get("well", "rgba(14, 9, 32, 255)")
        theme = active_theme()
        self.setProperty("sentinelTheme", theme)
        self.setStyleSheet(
            f"#SentinelWindow, QStackedWidget, QWidget {{ background: {bg}; color: {text}; }}"
            f"#SentinelOfflineLabel {{ font-size: 18px; qproperty-alignment: AlignCenter; }}"
            f"#SentinelStartButton {{ background: {well}; color: {text};"
            f" border: 1px solid {accent}; padding: 6px 18px; }}"
            f"#SentinelCloseMote {{ background: #d9ccff; color: #1c1430;"
            f" border: 2px solid {accent}; border-radius: 14px; }}"
            f"#SentinelHudBar {{ background: rgba(14, 9, 32, 180); color: {text}; }}"
            f"#SentinelHudBar QLabel {{ color: {text}; font-size: 13px; }}"
        )
        self._push_theme_to_page(theme)

    def _push_theme_to_page(self, theme: str) -> None:
        view = self._view
        if view is None:
            return
        page = getattr(view, "page", lambda: None)()
        if page is None or not hasattr(page, "runJavaScript"):
            return
        safe = theme.replace("\\", "").replace('"', "")
        page.runJavaScript(
            f'document.documentElement.setAttribute("data-theme","{safe}");'
            f'window.dispatchEvent(new CustomEvent("arelis-theme",{{detail:"{safe}"}}));'
            'var c=document.getElementById("overseer-canvas");'
            'if(c){c.style.display="none";}'
            "['hud-topbar','hud-left','hud-right','hud-console'].forEach("
            "function(id){var el=document.getElementById(id);if(el)el.style.display='none';});"
        )

    def is_offline(self) -> bool:
        return self._stack.currentWidget() is self._offline

    def last_error(self) -> str:
        return self._error

    def refresh(self) -> None:
        """Show the Overseer if the child is up, else the offline card."""
        # The first native scene child added to this shown window makes Qt
        # recreate the native window, which sends a nested showEvent from inside it.
        # Without this guard that nested refresh built a second Overseer scene.
        if self._refreshing:
            return
        self._refreshing = True
        try:
            self._refresh()
        finally:
            self._refreshing = False

    def _refresh(self) -> None:
        url = sentinel_control.overseer_url()
        if not url:
            self.offline_label.setText("Sentinel offline")
            self._stack.setCurrentWidget(self._offline)
            return
        view = self._ensure_view()
        if view is None:
            self._error = "Sentinel is running, but this window can't show it right now"
            self.offline_label.setText(self._error)
            self._stack.setCurrentWidget(self._offline)
            self._restore_presence("error")
            return
        self._error = ""
        if url != self._loaded_url:
            self._loaded_url = url
            if self._view is not None:
                self._view.setUrl(QUrl(url))
        self._stack.setCurrentWidget(view)
        self._push_theme_to_page(active_theme())
        self.start_entry_sequence()

    def _start_io(self, kind: str, operation: Any) -> bool:
        """Keep bounded bridge HTTP waits off the GUI thread; one request per kind."""
        if kind in self._io_pending:
            return False
        self._io_pending.add(kind)
        relay, window_ref = _relay(), weakref.ref(self)

        def run() -> None:
            try:
                result = (True, operation())
            except Exception:
                log.warning("Sentinels window: %s request failed", kind)
                result = (False, None)
            relay.finished.emit(window_ref, kind, result)

        threading.Thread(target=run, name=f"sentinel-{kind}", daemon=True).start()
        return True

    @Slot(str, object)
    def _on_io_finished(self, kind: str, result: Any) -> None:
        self._io_pending.discard(kind)
        ok, body = result
        if kind == "snapshot":
            if ok and isinstance(body, dict):
                self.apply_snapshot(body)
            else:
                log.warning("Sentinels window: snapshot poll failed")
            return
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        if root is not None:
            root.setProperty("hudCommandStatus", overseer_runtime.command_status(ok, body))
        self._poll_snapshot()

    def _poll_snapshot(self) -> None:
        if "snapshot" in self._io_pending:
            return
        target = sentinel_control.bridge_target()
        if target is None:
            return
        host, port, token = target
        self._start_io(
            "snapshot", lambda: overseer_runtime.fetch_snapshot(host, port, token)
        )

    def start_sentinel(self) -> None:
        """Run the normal start path off the UI thread, then poll for the URL."""
        self.start_button.setEnabled(False)
        self.offline_label.setText("Starting Sentinel")
        threading.Thread(
            target=sentinel_control.start,
            name="arelis-sentinel-start",
            daemon=True,
        ).start()
        self._tries = 0
        self._poll.start()

    def _poll_tick(self) -> None:
        self._tries += 1
        if sentinel_control.overseer_url() or self._tries >= _POLL_TRIES:
            self._poll.stop()
            self.start_button.setEnabled(True)
            self.offline_label.setText("Sentinel offline")
            self.refresh()

    def _fade_owner(self) -> None:
        owner = self._owner
        if owner is None:
            return
        surface = getattr(owner, "_quick_surface", None)
        self.presence.open_window(reduced=_reduced_motion())
        self.presence.apply_to(surface)
        suspend_chat_for_overseer(owner)
        mote = getattr(owner, "sentinel_mote", None)
        if mote is not None:
            mote.hide()

    def _restore_presence(self, reason: str = "close") -> None:
        self._dispatches = []  # "from Dispatch" covers one open Overseer only
        owner = self._owner
        surface = getattr(owner, "_quick_surface", None) if owner is not None else None
        self.presence.restore(reason, reduced=_reduced_motion())
        self.presence.apply_to(surface)
        mote = getattr(owner, "sentinel_mote", None) if owner is not None else None
        if mote is not None:
            mote.show()
            mote.reposition()

    def showEvent(self, event: Any) -> None:
        self.apply_theme()
        self._sync_inset()
        self.refresh()
        self._fade_owner()
        super().showEvent(event)
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        if root is not None:
            root.setProperty("paused", False)

    def closeEvent(self, event: Any) -> None:
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        if root is not None and hasattr(root, "startExit"):
            root.startExit(_reduced_motion())
            self._entry_timer.start()
        self._snap_timer.stop()
        self._mask_timer.stop()
        if self.presence.open:
            self._restore_presence("close")
        restore_chat_after_overseer(self._owner)
        from arelis.ui.sanctuary_presence import sync_sanctuary_stance

        sync_sanctuary_stance(self._owner)
        super().closeEvent(event)

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        if root is not None:
            root.setProperty("paused", True)
        # The scene window hides after this event, with its children.
        QTimer.singleShot(0, self._save_pipeline_cache_if_hidden)

    def resizeEvent(self, event: Any) -> None:
        if not self._entry_timer.isActive():
            self._close_mote.move(max(8, self.width() - 46), 48)
        self._place_hud(self.width())
        self.apply_hud_mask()
        super().resizeEvent(event)


def teardown_sentinel_window(window: Any) -> None:
    """Quit: restore presence, stop polling, unload the page, then close."""
    win = getattr(window, "sentinel_window", None)
    if win is None:
        return
    window.sentinel_window = None
    win._poll.stop()
    win._snap_timer.stop()
    win._mask_timer.stop()
    win._entry_timer.stop()
    win._restore_presence("quit")
    restore_chat_after_overseer(window)
    if win._view is not None:
        win._view.setUrl(QUrl("about:blank"))
    win.close()
    win.deleteLater()


def attach_sentinel_mote(window: Any) -> SentinelMote | None:
    """Filament entry mote below the orbit. Safe to call more than once."""
    existing = getattr(window, "sentinel_mote", None)
    if existing is not None:
        existing.reposition()
        return existing
    mote = SentinelMote(window)
    window.sentinel_mote = mote
    return mote


def open_sentinel_window(window: Any) -> SentinelWindow:
    """View -> Sentinels, or the entry mote. One window per main window."""
    win = getattr(window, "sentinel_window", None)
    if win is None:
        win = SentinelWindow(window)
        window.sentinel_window = win
    win.show()
    win.raise_()
    win.activateWindow()
    return win
