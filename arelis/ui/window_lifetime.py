"""Dispose, close-to-tray, park, and Quit.

Mixin on ArelisWindow. Same HWND. Not a second QMainWindow.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QIcon,
)
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QSystemTrayIcon,
    QWidget,
)

from arelis.core.bus import bind_app_bus
from arelis.paths import app_icon_path
from arelis.ui.foreground import (
    flash_taskbar,
    quiet_launch,
    release_quiet_launch,
    show_without_activating,
)
from arelis.ui.idle_host import wake_from_away_rest
from arelis.ui.layout_store import (
    save_window_layout,
)
from arelis.ui.theme import (
    SHELL,
    active_theme,
)
from arelis.ui.voice_host import stop_speech
from arelis.ui.window_resize import (
    invalidate_window_surface,
)

log = logging.getLogger(__name__)

# open_ui / tray reasons that mean the owner asked for the glass.
USER_OPEN_REASONS = frozenset({"", "second_instance", "core_tray", "tray"})

_PANEL_OUTER = SHELL["outer"]
_PANEL_HALF = SHELL["half"]
_PANEL_TOP = SHELL["top"]
_PANEL_BOTTOM = SHELL["bottom"]


class WindowLifetime:
    def _later(self, ms: int, fn: Callable[[], Any]) -> None:
        """A single-shot this window will drop if it is gone by the time it fires.

        Building the window schedules seven of these, at 0, 40, 80 and 250ms, to
        settle layout and focus after the first event-loop pass. That is fine in
        the app, where the window outlives them by hours. It is not fine anywhere
        the window is short-lived: the callback arrives later, touches widgets
        whose C++ halves have since been deleted, and takes the process with it.

        ``QTimer.singleShot`` cannot be cancelled, so the shot still fires, it
        just finds a disposed window and returns. That is the whole mechanism.
        """
        QTimer.singleShot(
            ms,
            lambda: None if self._disposed or getattr(self, "_force_quit", False) else fn(),
        )

    def dispose(self) -> None:
        """Release everything that outlives a hidden window. Idempotent.

        ``closeEvent`` is the app's teardown and does much more than this, layout
        save, asyncio shutdown, tray, model unload, but it stops only four of the
        nine timers and never removes the application-wide event filter, because
        the process was about to end anyway.

        A test process is not about to end. It builds sixteen of these windows and
        only hides them, so the filters stack up, the atmosphere timers keep
        repainting, and pending single-shots land on widgets a later drain has
        already deleted. That is the access violation that moved around the suite
        depending on file order: not a flake, an accumulation.
        """
        if self._disposed:
            return
        self._disposed = True
        bind_app_bus(None)

        app = QApplication.instance()
        if app is not None:
            from arelis.ui import app_filters

            app_filters.remove(app, self)

        for timer in self.findChildren(QTimer):
            try:
                timer.stop()
            except RuntimeError:
                # Already deleted by Qt. Nothing left to stop.
                pass

        # Devices Qt will not release on its own, and Windows keeps claimed.
        for release in (
            lambda: self.spatial.stop_track(),
            lambda: self.camera.stop(),
            lambda: self.voice_controller.stop_all() if self.voice_controller is not None else None,
            lambda: stop_speech(self),
            # The orbit's paint thread: aboutToQuit only fires from app.exec(), so a
            # window torn down without it left the QThread running into Qt's abort.
            lambda: self._filament_render.stop(),
        ):
            try:
                release()
            except Exception:
                log.debug("dispose: release step failed", exc_info=True)

        # Top-level children are not reparented by hiding the window, so they
        # would survive it and keep their own timers and filters.
        for child in list(self.findChildren(QWidget)):
            try:
                if child.isWindow() and child is not self:
                    child.hide()
                    child.deleteLater()
            except RuntimeError:
                pass

        try:
            self.hide()
        except RuntimeError:
            pass
        self.deleteLater()

    def closeEvent(self, event) -> None:
        # Close-to-tray: keep ingest / bus alive; Quit from the tray fully exits.
        if (
            self._close_to_tray
            and not self._force_quit
            and self._tray is not None
            and self._tray.isVisible()
        ):
            self._persist_window_layout()
            # Keep the ear. stop_all used to kill Hey Arelis until a full
            # Quit — the opposite of "close to tray keeps listening".
            if self.voice_controller is not None:
                self.voice_controller.set_conversation(False)
                self.voice_controller.set_dictate(False)
                self.voice_controller.resume_wake()
            stop_speech(self)
            try:
                self.camera.stop()
            except Exception:
                pass
            self._remember_window_state()
            self._park_floating_docks()
            self.hide()
            self._tray.showMessage(
                "Arelis",
                "Still running in the tray, inbound texts keep working. "
                "Quit from the tray menu to stop fully.",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
            event.ignore()
            return

        self._quit_teardown()
        super().closeEvent(event)

    def _quit_teardown(self) -> None:
        """Quit's teardown, once: from closeEvent, or from Quit if its close never came."""
        if getattr(self, "_quit_started", False):
            return
        self._quit_started = True
        quit_t0 = time.monotonic()
        log.info("quit_begin force=%s", self._force_quit)
        bind_app_bus(None)
        self._persist_window_layout()
        # Hide first. Waiting here on inbound stop, indexer flush, or Comfy
        # park froze the window for about 2.5 s: hide() cannot paint while
        # this thread is blocked. Writes and park share the leftover #384
        # deadline after exec() returns. Shutdown also stops inbound.
        self._park_floating_docks()
        chat_tile = getattr(self, "_filament_chat_tile", None)
        if chat_tile is not None:
            try:
                chat_tile.hide()
            except RuntimeError:
                pass
        for tile in (getattr(self, "_filament_tiles", None) or {}).values():
            if tile is not None:
                try:
                    tile.hide()
                except RuntimeError:
                    pass
        if self._tray is not None:
            try:
                self._tray.hide()
            except RuntimeError:
                pass
        try:
            self.hide()
        except RuntimeError:
            pass
        # Release the microphone and the audio device before the window goes.
        # Qt will not do it for us and Windows keeps both claimed.
        if self.voice_controller is not None:
            self.voice_controller.stop_all()
        stop_speech(self)
        try:
            self.camera.stop()
        except Exception:
            log.debug("camera stop on quit failed", exc_info=True)
        self._index_timer.stop()
        self._atmosphere_timer.stop()
        self._notify_timer.stop()
        self._calendar_sync_timer.stop()
        self._calendar_sync_watchdog.stop()
        self._job_tick.stop()
        from arelis.ui.sentinel_host import teardown_sentinel_window

        teardown_sentinel_window(self)
        # Do not wait on inbound here. Shutdown awaits the full stop
        # (including the ingest thread join) after this returns.
        if self.inbound_runtime is not None and self.inbound_runtime.owned:
            self.sms_ingest = None
            self.sms_watcher = None
            self.sms_auto_reply = None
        try:
            from arelis.tools.comfy_lifecycle import cancel_comfy_idle

            cancel_comfy_idle()
        except Exception:
            log.debug("Comfy idle cancel on quit failed", exc_info=True)
        try:
            self.workspace_roots.clear_external_reads()
        except Exception:
            pass
        log.info("quit_end_ms=%.0f", (time.monotonic() - quit_t0) * 1000)

    def setup_tray(self, app: QApplication) -> None:
        """OS tray icon: Show window / Quit Arelis."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self._close_to_tray = False
            return
        icon_path = app_icon_path()
        icon = QIcon(str(icon_path)) if icon_path.is_file() else self.windowIcon()
        tray = QSystemTrayIcon(icon, app)
        menu = QMenu()
        act_show = QAction("Open Arelis", menu)
        act_quit = QAction("Quit Arelis", menu)
        act_show.triggered.connect(self._on_activation_request)
        act_quit.triggered.connect(self.quit_from_tray)
        menu.addAction(act_show)
        menu.addSeparator()
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.setToolTip("Arelis")
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _park_floating_docks(self) -> None:
        """Take floating instruments with the glass when it leaves the screen.

        A docked instrument is a child widget and disappears with its parent. A
        floating one is a top-level window of its own, ``apply_dock_chrome``
        gives it ``Qt.Window``, where every other companion surface here is a
        ``Qt.Tool`` and so is hidden by Qt along with its parent. The panel
        therefore stayed on screen with the glass in the tray, and the next launch
        painted a whole new Arelis underneath an orphan still sitting on top:
        two of them, stacked, which is what the ghosting reports were.

        Parked rather than closed, because coming back to a different set of
        instruments than you left would be its own small betrayal.
        """
        for dock in (
            self.history_dock,
            self.camera_dock,
        ):
            if dock.isFloating() and dock.isVisible():
                dock._arelis_parked = True
                dock.hide()
        cal = getattr(self, "calendar_window", None)
        if cal is not None and not cal.isHidden():
            cal._arelis_parked = True
            cal.hide()
        world = getattr(self, "world_window", None)
        if world is not None and not world.isHidden():
            world._arelis_parked = True
            world.hide()
        sentinels = getattr(self, "sentinel_window", None)
        if sentinels is not None and not sentinels.isHidden():
            sentinels._arelis_parked = True
            sentinels.hide()

    def _unpark_floating_docks(self) -> None:
        """Bring parked floating instruments back with the glass."""
        # raise_() activates. A quiet launch may show the docks again, but
        # must not pull the foreground over to do it.
        quiet = quiet_launch(self)

        def _back(dock: Any) -> None:
            dock._arelis_parked = False
            dock.show()
            if not quiet:
                dock.raise_()

        for dock in (
            self.history_dock,
            self.camera_dock,
        ):
            if not getattr(dock, "_arelis_parked", False):
                continue
            _back(dock)
            invalidate_window_surface(dock)
        cal = getattr(self, "calendar_window", None)
        if cal is not None and getattr(cal, "_arelis_parked", False):
            _back(cal)
        world = getattr(self, "world_window", None)
        if world is not None and getattr(world, "_arelis_parked", False):
            _back(world)
        sentinels = getattr(self, "sentinel_window", None)
        if sentinels is not None and getattr(sentinels, "_arelis_parked", False):
            _back(sentinels)

    def _remember_window_state(self) -> None:
        """Record maximized/full-screen before hiding, ignoring Minimized.

        Minimized is never worth coming back to, somebody asking for the window
        wants to see it, and it is also what the OS leaves set if the glass was
        minimized on its way to the tray.
        """
        state = self.windowState()
        state &= ~Qt.WindowState.WindowMinimized
        self._tray_window_state = state

    def _on_activation_request(self, reason: object = "") -> None:
        """Second-launch IPC / tray Open. No-op once Quit has started.

        User reasons bring the glass forward. Automatic reasons (tool_confirm
        and anything unknown) show without stealing focus and flash the taskbar.
        The tray menu's triggered signal passes a bool, which counts as a user
        open.
        """
        if self._force_quit or self._disposed:
            return
        if not isinstance(reason, str) or reason in USER_OPEN_REASONS:
            self.show_from_tray(activate=True)
            return
        self.show_from_tray(activate=False)
        flash_taskbar(self)

    def show_from_tray(self, *, activate: bool = True) -> None:
        if self._force_quit or self._disposed:
            return
        if self.isVisible():
            # Asking for a window that is already up means "bring it to me", not
            # "resize it". Take what it is now as the state to come back to —
            # which also un-minimizes it, since Minimized is stripped there.
            self._remember_window_state()
        # setWindowState before show, so the window is only ever mapped once and
        # at its final size. Showing first and correcting afterwards is what put
        # a full-screen frame on screen underneath a restored-size one.
        state = self._tray_window_state
        if not activate and quiet_launch(self):
            state &= ~Qt.WindowState.WindowMaximized
        self.setWindowState(state)
        if activate:
            # Second shortcut / tray Open is the user asking. Unlock before
            # the raise, or the quiet lock keeps the glass in the back.
            release_quiet_launch(self)
            self.show()
            self.raise_()
            self.activateWindow()
        else:
            show_without_activating(self)
        # Inbound texts and readiness keep moving while the glass is hidden.
        # Repaint this window and every float — each is its own HWND.
        invalidate_window_surface(self)
        self._unpark_floating_docks()
        self._show_next_pending_confirm()
        if self.voice_controller is not None:
            self.voice_controller.resume_wake()

    def quit_from_tray(self) -> None:
        """Full exit. Force-quit first so nothing can raise the glass again."""
        if self._disposed:
            app = QApplication.instance()
            if app is not None:
                app.quit()
            return
        if self._force_quit:
            # A second click must not close() again while the first teardown
            # is still in inbound-stop. Just ask the loop to leave.
            app = QApplication.instance()
            if app is not None:
                app.quit()
            return
        self._force_quit = True
        log.info("quit_requested")
        # When attached to --core, ask core to stop too (full Quit Arelis).
        if self.ipc_client is not None:
            try:
                self._publish_bus_coro(self.ipc_client.send_shutdown(reason="ui_tray_quit"))
            except Exception:
                pass
        # Cancel an in-flight turn so Quit is not blocked on model/tools.
        # Do not schedule the next Allow card — that used to show the window.
        try:
            self._cancel_turn(schedule_next=False, reason="quit")
        except Exception:
            log.exception("quit cancel failed")
        try:
            self.close()
        except Exception:
            log.exception("quit close failed")
        if not getattr(self, "_quit_started", False):
            # Qt can drop a close event without a word (a window it counts as blocked,
            # or one mid-handoff at startup), and app.quit() then asks every window
            # to close again and gives up the same way: the click was simply lost.
            log.warning("quit: the window's close never came; tearing down directly")
            self._quit_teardown()
        app = QApplication.instance()
        if app is not None:
            # exit(), not quit(): quit() is refused when a window will not close.
            app.exit(0)

    def _publish_bus_coro(self, coro: object) -> None:
        loop = self.loop
        if loop is None or not loop.is_running():
            return
        try:
            asyncio.run_coroutine_threadsafe(coro, loop)  # type: ignore[arg-type]
        except Exception:
            log.debug("async quit step skipped", exc_info=True)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in {
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        }:
            self._on_activation_request()

    def _persist_window_layout(self) -> None:
        """Write geometry. Rest must not persist a collapsed window."""
        if self._away_resting:
            wake_from_away_rest(self)
        if getattr(self, "_filament_parked", None) is not None and active_theme() == "filament":
            return
        save_window_layout(self)
