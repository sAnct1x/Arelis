"""Single-instance activation, window presentation, and platform helpers."""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from collections.abc import MutableMapping
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from arelis.paths import app_icon_path, logs_dir
from arelis.ui.foreground import arm_quiet_launch, quiet_launch, show_without_activating
from arelis.ui.theme import (
    app_font,
    apply_theme,
    install_stylesheet,
    load_fonts,
    theme_from_config,
)
from arelis.ui.window_resize import configure_native_windows

if TYPE_CHECKING:
    from arelis.core.bus import EventBus

log = logging.getLogger(__name__)

_HANDOFF_WAIT_S = 8.0
_HANDOFF_SLICE_S = 0.35
_HANDOFF_MAX_TRIES = 24


def _launch_mod() -> Any:
    return sys.modules.get("arelis.ui.launch")


def _present_at_startup(window: Any) -> None:
    """Show the glass at launch without taking keyboard focus."""
    state = window.windowState() & ~Qt.WindowState.WindowMinimized
    # A maximized restore is SW_SHOWMAXIMIZED, which activates. A quiet
    # launch stays at normal size until the user asks for the window.
    mod = _launch_mod()
    is_quiet = getattr(mod, "quiet_launch", quiet_launch) if mod is not None else quiet_launch
    if is_quiet(window):
        state &= ~Qt.WindowState.WindowMaximized
    window.setWindowState(state)
    show_without_activating(window)
    _settle_maximized_surface(window)


def _settle_maximized_surface(window: Any, *, tries: int = 50) -> None:
    """Give a maximized launch one real resize once Windows exposes it.

    Mapped maximized without activation, the HWND is not exposed at show, and Qt's
    raster surface is never presented until a real geometry change: Night and Sodium
    stayed black (Filament got its resize from placing itself on the desk). A 1 px
    round trip after the first expose is that geometry change.
    """
    if window.isHidden() or not window.isMaximized():
        return
    handle = window.windowHandle()
    if handle is None or not handle.isExposed():
        if tries > 0:
            QTimer.singleShot(
                100, lambda: _settle_maximized_surface(window, tries=tries - 1)
            )
        return
    size = window.size()
    window.resize(size.width() - 1, size.height())
    QTimer.singleShot(200, lambda: window.resize(size))


def _open_ui_reason(msg: object) -> str:
    """Map a core open_ui payload to an activation reason."""
    if not isinstance(msg, dict):
        return "open_ui"
    reason = str(msg.get("reason") or "")
    return reason if reason else "open_ui"


def _mark_launch(window: Any, background: bool) -> None:
    """Remember a quiet launch, then drop the flag once the person uses the window."""
    window._launched_in_background = bool(background)
    if not background:
        return
    arm_quiet_launch(window)


def _core_open_ui_handler(window: Any) -> Any:
    """Core IPC open_ui callback: map the payload, then ask the window on the Qt thread."""
    return lambda msg: QTimer.singleShot(
        0,
        lambda m=msg: window._on_activation_request(_open_ui_reason(m)),
    )


def _start_activation_listener(
    window: Any,
    bus: EventBus,
    loop: asyncio.AbstractEventLoop,
    presence_cfg: dict[str, Any],
) -> None:
    """Second shortcut click raises this glass, even when a core owns ingest."""
    if not bool(presence_cfg.get("ipc_enabled", True)):
        return
    mod = _launch_mod()
    if mod is not None:
        ipc_server_cls = mod._dep("IpcServer")
    else:
        from arelis.presence.ipc_server import IpcServer

        ipc_server_cls = IpcServer
    try:
        window.ipc_server = ipc_server_cls(
            bus,
            host=str(presence_cfg.get("ipc_host") or "127.0.0.1"),
            port=int(presence_cfg.get("ipc_port") or 8766),
            on_open_ui=lambda reason: QTimer.singleShot(
                0, lambda r=reason: window._on_activation_request(str(r or ""))
            ),
            seat="ui",
        )
    except ValueError as exc:
        log.warning("UI activation listener not started: %s", exc)
        return

    async def _serve_activation() -> None:
        assert window.ipc_server is not None
        try:
            await window.ipc_server.start()
        except OSError as exc:
            # Not fatal: everything else about this launch works. The next
            # double-click falls back to the tray icon.
            log.warning("UI activation listener could not bind: %s", exc)
            window.ipc_server = None

    asyncio.run_coroutine_threadsafe(_serve_activation(), loop)


def force_windows_qt_platform(env: MutableMapping[str, str]) -> None:
    """Insist on the real Windows Qt backend, whatever the environment says.

    ARELIS_ALLOW_OFFSCREEN is the way out, for headless checks that mean it.
    """
    if sys.platform != "win32":
        return
    if env.get("ARELIS_ALLOW_OFFSCREEN"):
        return
    if env.get("QT_QPA_PLATFORM", "windows").lower() != "windows":
        env["QT_QPA_PLATFORM"] = "windows"


def _raise_running_instance(config: dict[str, Any]) -> int:
    """Second launch: put the Arelis that is already running back on screen."""
    from arelis.presence.activate import activate_existing_ui
    from arelis.ui.dialog import notice

    if activate_existing_ui(config):
        log.info("second launch: asked the running Arelis to show itself")
        return 0
    log.warning("second launch: UI lock held but no Arelis answered on IPC")
    try:
        configure_native_windows()
        inst = QApplication.instance()
        app = inst if isinstance(inst, QApplication) else QApplication([])
        app.setApplicationName("Arelis")
        icon_path = app_icon_path()
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
        apply_theme(theme_from_config(config))
        app.setFont(app_font(load_fonts()))
        install_stylesheet()
        notice(
            None,
            "Arelis is already running",
            "Arelis is already open, but it did not answer the request to come "
            "to the front.",
            detail=(
                "Look for the Arelis icon in the notification area, Windows "
                "often keeps it in the overflow behind the chevron, and choose "
                f"Open Arelis. If it is not responding at all, {logs_dir()}"
                "\\arelis.log has the last thing it did."
            ),
            warning=True,
        )
    except Exception:
        log.exception("second launch: could not show the already-running notice")
    return 1


def _second_launch(config: dict[str, Any], ui_lock: Any) -> int | None:
    """Ask the living glass to show, or wait for it to finish quitting."""
    from arelis.presence.activate import activate_existing_ui
    from arelis.presence.lock import lock_file_pid, pid_is_alive

    if activate_existing_ui(config):
        log.info("second launch: asked the running Arelis to show itself")
        return 0
    deadline = time.monotonic() + _HANDOFF_WAIT_S
    tries = 0
    while tries < _HANDOFF_MAX_TRIES and time.monotonic() < deadline:
        time.sleep(_HANDOFF_SLICE_S)
        tries += 1
        if activate_existing_ui(config):
            log.info("second launch: running Arelis answered on the retry")
            return 0
        if ui_lock.acquire():
            log.info("second launch: previous Arelis exited; this copy will open")
            return None
        path = getattr(ui_lock, "path", None)
        if path is not None:
            pid = lock_file_pid(path)
            if pid is not None and not pid_is_alive(pid) and ui_lock.acquire():
                log.info("second launch: lock holder is gone; this copy will open")
                return None
    mod = _launch_mod()
    raise_fn = (
        getattr(mod, "_raise_running_instance", _raise_running_instance)
        if mod is not None
        else _raise_running_instance
    )
    return raise_fn(config)
