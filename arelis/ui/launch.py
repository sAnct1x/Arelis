"""Glass process launch. ArelisWindow stays in app.py; this is the seat around it."""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import sys
import threading
import time
from collections.abc import MutableMapping
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from arelis.config import load_config
from arelis.paths import app_icon_path, logs_dir
from arelis.ui.foreground import arm_quiet_launch, quiet_launch, show_without_activating
from arelis.ui.scale import configure_display_scale
from arelis.ui.theme import (
    app_font,
    apply_theme,
    install_stylesheet,
    load_fonts,
    qt_font_directory,
    theme_from_config,
)
from arelis.ui.window_resize import configure_native_windows

if TYPE_CHECKING:
    from arelis.core.bus import EventBus
    from arelis.memory import MemoryIndexer, MemoryStore
    from arelis.presence.inbound_runtime import InboundRuntime
    from arelis.workspace import WorkspaceRoots

# Deferred until needed (after the splash opens) so importing launch.py does
# not drag in tools, LLM clients, memory, voice, or presence before Qt paints.
_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    "EventBus": ("arelis.core.bus", "EventBus"),
    "Event": ("arelis.core.events", "Event"),
    "EventType": ("arelis.core.events", "EventType"),
    "prefix_warmup_for": ("arelis.llm", "prefix_warmup_for"),
    "run_auto_lessons": ("arelis.llm", "run_auto_lessons"),
    "run_model_preflight": ("arelis.llm", "run_model_preflight"),
    "run_model_warmup": ("arelis.llm", "run_model_warmup"),
    "load_account": ("arelis.mail", "load_account"),
    "DEFAULT_EMBED_MODEL": ("arelis.memory", "DEFAULT_EMBED_MODEL"),
    "MemoryIndexer": ("arelis.memory", "MemoryIndexer"),
    "MemoryStore": ("arelis.memory", "MemoryStore"),
    "flush_background_writes": ("arelis.memory", "flush_background_writes"),
    "ConfirmPersister": ("arelis.presence.confirm_persist", "ConfirmPersister"),
    "install_owned_inbound_off_ui": (
        "arelis.presence.glass_inbound",
        "install_owned_inbound_off_ui",
    ),
    "start_orphan_watch": ("arelis.presence.glass_inbound", "start_orphan_watch"),
    "InboundRuntime": ("arelis.presence.inbound_runtime", "InboundRuntime"),
    "IpcClient": ("arelis.presence.ipc_client", "IpcClient"),
    "IpcServer": ("arelis.presence.ipc_server", "IpcServer"),
    "external_core_available": ("arelis.presence.lock", "external_core_available"),
    "needs_model_setup": ("arelis.setup.state", "needs_model_setup"),
    "try_quiet_complete_model_setup": (
        "arelis.setup.state",
        "try_quiet_complete_model_setup",
    ),
    "prompt_for_workspace_root": ("arelis.ui.first_run", "prompt_for_workspace_root"),
    "prompt_for_model_setup": ("arelis.ui.setup_wizard", "prompt_for_model_setup"),
    "VoiceService": ("arelis.voice", "VoiceService"),
    "WorkspaceRoots": ("arelis.workspace", "WorkspaceRoots"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def _dep(name: str) -> Any:
    """Resolve a lazily imported dependency, honouring any monkeypatched global."""
    g = globals()
    if name in g:
        return g[name]
    return __getattr__(name)

log = logging.getLogger(__name__)


def _flush_pending_writes(
    *,
    store: MemoryStore | None,
    indexer: MemoryIndexer | None,
    backup_thread: threading.Thread | None,
    timeout_s: float,
) -> None:
    """One quit side-work pass, one deadline. Writes first, then owned Chrome.

    Leftover time after that parks Comfy. That used to run inside
    closeEvent and freeze the glass.
    """
    try:
        budget = max(0.0, float(timeout_s))
    except (TypeError, ValueError):
        budget = 3.0
    deadline = time.monotonic() + budget
    if backup_thread is not None:
        backup_thread.join(timeout=max(0.0, deadline - time.monotonic()))
    _dep("flush_background_writes")(
        store=store,
        indexer=indexer,
        timeout_s=max(0.0, deadline - time.monotonic()),
    )
    from arelis.browser.launch import stop_owned_browser

    stop_owned_browser(timeout_s=max(0.0, deadline - time.monotonic()))
    from arelis.sentinel_control import stop as stop_sentinel

    stop_sentinel(timeout_s=max(0.2, min(1.5, deadline - time.monotonic())))
    from arelis.tools.gpu_lease import release_on_quit

    # Always try, even if the leftover budget is gone: do not leave chat dead.
    try:
        release_on_quit()
    except Exception:
        log.warning("Image GPU lease release on quit failed", exc_info=True)
    leftover = max(0.0, deadline - time.monotonic())
    if leftover <= 0:
        return
    from arelis.tools.comfy_lifecycle import park_comfy

    worker = threading.Thread(
        target=park_comfy,
        name="arelis-park-comfy",
        daemon=True,
    )
    worker.start()
    worker.join(timeout=leftover)


def _start_sentinel_child() -> threading.Thread:
    """Launch hook: start the Sentinel child off the caller thread."""
    from arelis.sentinel_control import start

    thread = threading.Thread(
        target=start,
        name="arelis-sentinel-start",
        daemon=True,
    )
    thread.start()
    return thread


# InboundIngestServer.stop joins the listener thread for this long.
_INBOUND_JOIN_S = 5.0


async def _await_owned_inbound_stop(runtime: InboundRuntime | None) -> None:
    """Wait until owned inbound is down, including the ingest thread.

    closeEvent must not wait on this. Tray Quit hides first. Shutdown
    awaits this before it cancels other tasks, so that join is not
    abandoned and the listener thread is not left behind.
    """
    if runtime is None or not runtime.owned:
        return
    await runtime.stop()


def first_run_blocks_main() -> bool:
    """True while model setup is still unfinished. Mute main glass must wait."""
    return _dep("needs_model_setup")()


def _reload_after_first_run(
    config: dict[str, Any], *, config_was_given: bool
) -> dict[str, Any]:
    """Pick up pins first-run glass wrote to config.local.yaml.

    When the caller did not hand us a config, reload from disk (default + local).
    When they did (tests, ``--config``), merge the on-disk local overlay into
    that dict so we do not throw away the caller's base settings.
    """
    if not config_was_given:
        return load_config()
    from arelis.config import (
        LOCAL_CONFIG_PATH,
        _parse_workspace_roots,
        deep_merge,
        ensure_package_inspect_root,
    )

    if not LOCAL_CONFIG_PATH.is_file():
        return config
    try:
        import yaml

        local = yaml.safe_load(LOCAL_CONFIG_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        # Corrupt or unreadable local overlay: keep the caller's config rather
        # than aborting launch after the person already finished first-run glass.
        log.warning("could not re-read local config after first-run", exc_info=True)
        return config
    if not isinstance(local, dict) or not local:
        return config
    deep_merge(config, local)
    named = _parse_workspace_roots(
        (config.get("workspace") or {}).get("roots", ["."])
    )
    named = ensure_package_inspect_root(named)
    config.setdefault("workspace", {})
    config["workspace"]["named_roots"] = named
    config["workspace"]["roots"] = [entry["path"] for entry in named]
    return config


def apply_first_run_glass(
    config: dict[str, Any], *, config_was_given: bool = False
) -> dict[str, Any] | None:
    """Workspace then model glass. Always ask when needed, even if config was given.

    Returns the (possibly refreshed) config when it is safe to open the main
    window, or None when model setup is still unfinished after one dialog
    attempt. Incomplete close shows the existing notice and exits; the next
    launch asks again. No loop.
    """
    # Do not gate on config_was_given. Main always passes a config for the
    # normal installer path; that flag only means "do not silently replace the
    # caller dict" when refreshing after a prompt actually ran.
    if _dep("prompt_for_workspace_root")() is not None:
        config = _reload_after_first_run(config, config_was_given=config_was_given)

    # Upgraders who already have the engine and the shipped default model:
    # mark complete quietly. Do not open the wizard or pull a different tag.
    _dep("try_quiet_complete_model_setup")()
    if _dep("needs_model_setup")():
        tag = _dep("prompt_for_model_setup")()
        if tag is not None:
            config = _reload_after_first_run(config, config_was_given=config_was_given)
    if first_run_blocks_main():
        return None
    return config


def _present_at_startup(window: Any) -> None:
    """Show the glass at launch without taking keyboard focus."""
    state = window.windowState() & ~Qt.WindowState.WindowMinimized
    # A maximized restore is SW_SHOWMAXIMIZED, which activates. A quiet
    # launch stays at normal size until the user asks for the window.
    if quiet_launch(window):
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
            QTimer.singleShot(100, lambda: _settle_maximized_surface(window, tries=tries - 1))
        return
    size = window.size()
    window.resize(size.width() - 1, size.height())
    QTimer.singleShot(200, lambda: window.resize(size))


def _open_ui_reason(msg: object) -> str:
    """Map a core open_ui payload to an activation reason.

    Missing or empty reason is not a user open. Matches what IpcServer already
    does for requests without a reason.
    """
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
    """Second shortcut click raises this glass, even when a core owns ingest.

    The listener speaks the same handshake as the core bridge, with seat=ui
    so a scanning IpcClient will not mistake it for a live core.
    """
    if not bool(presence_cfg.get("ipc_enabled", True)):
        return
    try:
        window.ipc_server = _dep("IpcServer")(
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

    A stray QT_QPA_PLATFORM is a process that starts, runs, logs normally and
    never shows a window, the worst shape a failure can take, because there is
    nothing to look at while you work out why. offscreen is the value that
    actually gets set by accident, exported by a test run and inherited by the
    next launch from the same shell, but minimal and vnc go wrong identically.

    This used to be run_ui.ps1's job, and it no longer has one: the desktop
    shortcut points straight at pythonw.exe so that no console is ever created
    for a shell to hide, which means there is no shell left to clear the variable
    before Python starts.

    ARELIS_ALLOW_OFFSCREEN is the way out, for headless checks that mean it.
    """
    if sys.platform != "win32":
        return
    if env.get("ARELIS_ALLOW_OFFSCREEN"):
        return
    if env.get("QT_QPA_PLATFORM", "windows").lower() != "windows":
        env["QT_QPA_PLATFORM"] = "windows"


async def _drain_event_loop(
    loop: asyncio.AbstractEventLoop, *, budget_s: float
) -> None:
    """Stop what is still running before the loop is taken out from under it.

    Stopping the loop with work in flight is not free, whatever the exit code
    says. The visible symptom was tidy enough to ignore, "Task was destroyed but
    it is pending" for EventBus.run and MemoryIndexer.run_batch, then an
    "Indexed 3 workspace file(s)" line arriving two and a half seconds after quit
    had finished, but the second half of that is the part that matters. The
    indexer does its writing in ``asyncio.to_thread``, so cancelling the task
    only abandons the *await*: the worker thread carries on into memory.db while
    the interpreter is shutting down around it. A process exiting during a SQLite
    write is how an archive of every conversation someone has had becomes a file
    that no longer opens.

    So the order here is deliberate. Cancel first, so nothing new is started;
    wait for the cancellations to land, so tasks unwind through their own finally
    blocks; then wait on the default executor, which is the only way to know that
    the last statement has been written rather than merely that nobody is waiting
    for it. Async generators go last because closing them can await.

    Every wait is bounded. A shutdown that hangs is worse than one that leaves a
    warning in the log, and the caller passes a tighter ceiling for tray Quit
    than for an ordinary close.
    """
    current = asyncio.current_task()
    pending = [t for t in asyncio.all_tasks(loop) if t is not current and not t.done()]
    for task in pending:
        task.cancel()
    if pending:
        _done, still = await asyncio.wait(pending, timeout=budget_s)
        if still:
            log.info(
                "loop drain: %d task(s) did not stop within %.2fs", len(still), budget_s
            )
    # asyncio.wait rather than wait_for throughout, and that is the whole reason
    # the ceilings above are real. wait_for cancels what it is waiting on and then
    # waits for *that* to finish, so a task which swallows CancelledError — a bare
    # `except Exception` around an await is enough — turns the bound into a hang.
    # asyncio.wait just stops waiting.
    executor_stopped = asyncio.ensure_future(loop.shutdown_default_executor())
    _done, still = await asyncio.wait([executor_stopped], timeout=budget_s)
    if still:
        # Giving up here means the process may still exit with a write in flight,
        # which is the thing this function exists to prevent. It is the lesser
        # evil: a quit that never returns is a program the user has to kill, and
        # they will then be exiting mid-write anyway with no record of why.
        log.warning(
            "loop drain: background writes still running after %.2fs, exiting anyway",
            budget_s,
        )
    try:
        await loop.shutdown_asyncgens()
    except Exception:
        log.debug("loop drain: asyncgen shutdown failed", exc_info=True)


_HANDOFF_WAIT_S = 8.0
_HANDOFF_SLICE_S = 0.35
_HANDOFF_MAX_TRIES = 24


def _raise_running_instance(config: dict[str, Any]) -> int:
    """Second launch: put the Arelis that is already running back on screen.

    The UI lock is held, so this copy must not open a window, two glasses over
    one memory.db is not a thing anyone wants. But refusing quietly is worse than
    it sounds: the running instance is usually hidden in the tray, so the visible
    result of double-clicking Arelis was nothing at all, and the honest response
    to that is to click it again. Every launch/close/relaunch complaint about this
    program has started there.

    A held lock always means a living process. Windows releases both the named
    mutex and the byte lock when a process ends, however it ends, so there is no
    such thing here as a stale lock left by a crash, if the lock is held, someone
    is home. The wait-and-retry lives in ``_second_launch``; this function is the
    last-resort notice after that wait has already asked and the other copy still
    did not answer.
    """
    from arelis.presence.activate import activate_existing_ui
    from arelis.ui.dialog import notice

    if activate_existing_ui(config):
        log.info("second launch: asked the running Arelis to show itself")
        return 0
    # Held lock, no answer. Nothing here may kill the other process — it is the
    # one holding the conversation, the memory and possibly an unsent draft — so
    # say so and name where to look, which is the one outcome that is neither a
    # second window nor silence.
    log.warning("second launch: UI lock held but no Arelis answered on IPC")
    try:
        configure_native_windows()
        app = QApplication.instance() or QApplication([])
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
    """Ask the living glass to show, or wait for it to finish quitting.

    Returns an exit code if this process should stop, or None if it now holds
    the UI lock and should open a window. The gap this covers is Quit: IPC is
    already down, the lock is still held, and a shortcut click in that window
    used to either show the already-running dialog or (if the lock then dropped
    mid-click) open a second glass on top of the dying one.
    """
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
    return _raise_running_instance(config)


def run_ui(config: dict[str, Any] | None = None, *, background: bool = False) -> int:
    # Before any QApplication — a native child HWND is the offset ghost, and
    # this attribute is what stops one winId() from promoting every sibling.
    configure_native_windows()
    # Remembered because first run may need to reload from disk, and a config
    # handed in by a caller (tests, harnesses) must not be silently replaced
    # when the glasses did not run. The glasses themselves always run when
    # needed; this flag only controls how we refresh config afterward.
    config_was_given = config is not None
    config = config or load_config()
    # Per-monitor DPI + optional ui.scale. Must land before QApplication.
    configure_display_scale(config)
    # Single glass: a second launch raises the first rather than opening again.
    from arelis.presence.ipc_token import claim_session_token
    from arelis.presence.lock import PresenceLock, core_lock_path, ui_lock_path

    ui_lock = PresenceLock(ui_lock_path(config))
    if not ui_lock.acquire():
        handed = _second_launch(config, ui_lock)
        if handed is not None:
            return handed
    # First process of the session rotates the token. A glass that starts
    # while a core is already up reads the file the core wrote.
    claim_session_token(PresenceLock(core_lock_path(config)))

    _ui_lock_gate = threading.Lock()
    _ui_lock_out = False

    def _release_ui_lock() -> None:
        nonlocal _ui_lock_out
        with _ui_lock_gate:
            if _ui_lock_out:
                return
            _ui_lock_out = True
            ui_lock.release()

    def _bind_workspace(cfg: dict[str, Any]) -> WorkspaceRoots:
        from arelis.core.seat import bind_workspace

        return bind_workspace(cfg)

    workspace = _bind_workspace(config)
    force_windows_qt_platform(os.environ)
    from arelis.ui.solar_gl import prepare_desktop_gl

    prepare_desktop_gl(os.environ)
    os.environ.setdefault("QT_QPA_FONTDIR", str(qt_font_directory()))

    # A scheduled task holds the absolute path it was created with, so installing a
    # packaged build after running from a checkout leaves every job pointing at an
    # interpreter that has moved. Costs a small file read when nothing has changed.
    from arelis.jobs.schedule import repoint_moved_tasks_on_launch

    repoint_moved_tasks_on_launch()

    # Group taskbar buttons (python.exe vs pythonw.exe otherwise diverge).
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
                "Arelis.Desktop"
            )
        except Exception:
            pass

    configure_native_windows()
    # Before QtWebEngine starts: keep her view out of Windows occlusion.
    from arelis.ui.persona_face import chromium_flags

    chromium_flags.apply()
    chromium_flags.apply_rhi()
    from arelis.ui import idle_ab

    idle_ab.load()
    from arelis.ui.solar_gl import gl_wanted

    if gl_wanted():
        QApplication.setAttribute(
            Qt.ApplicationAttribute.AA_UseDesktopOpenGL, True
        )
    elif QApplication.instance() is None:
        # The three.js avatar's QWebEngineView needs a shared GL context, and Qt only
        # honours this before QApplication exists. Never with desktop GL (the AMD
        # abort above); skipped when WebEngine is not installed.
        import importlib.util

        try:
            has_webengine = importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None
        except (ImportError, ValueError):
            has_webengine = False
        if has_webengine:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    # Cesium is a child process when the solar lab uses GPU. Do not create
    # a Qt share group or import QWebEngineView here — that is the AMD abort
    # (globalShareContext stays alive after park()). In-process WebEngine
    # stays for pytest / no solar GL.
    app = QApplication.instance() or QApplication([])
    from arelis.ui.persona_face import qq3d_avatar

    qq3d_avatar.surface_format()
    app.setApplicationName("Arelis")
    icon_path = app_icon_path()
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    apply_theme(theme_from_config(config))
    from arelis.ui.theme_tokens import active_theme

    qq3d_avatar.log_engine_choice(active_theme())
    from arelis.ui.persona_face import quick_surface

    quick_surface.log_surface_choice()
    families = load_fonts()
    app.setFont(app_font(families))
    install_stylesheet()
    # Her breathing light while the seat, voice and window load (started after first-run
    # setup); a quiet launch has none.
    from arelis.ui.filament_field import FILAMENT_VOID
    from arelis.ui.splash import LaunchSplash, run_off_ui

    splash = None

    from arelis.ui.live_threads import drain_parked_threads

    # First run: workspace folder, then model setup. Needs QApplication.
    # Always ask when needed. Do not skip because main passed a config dict.
    refreshed = apply_first_run_glass(config, config_was_given=config_was_given)
    if refreshed is None:
        from arelis.ui.dialog import notice

        notice(
            None,
            "Setup is not finished",
            "Arelis needs a chat model on this PC before it can open.",
            detail="Run Arelis again when you are ready to finish setup.",
            warning=True,
        )
        # Cancel then join. A parked download that never sees cancelled()
        # stays in the 90s stall after this return, with no window.
        drain_parked_threads()
        _release_ui_lock()
        return 1
    config = refreshed
    # After first-run setup: its dialogs (and the installer smoke probe) see no splash.
    if not background:
        splash = LaunchSplash(FILAMENT_VOID)
        splash.start()
    workspace = _bind_workspace(config)
    # Required so hiding the last window to the tray does not kill the process.
    presence_cfg_early = (config or {}).get("presence") or {}
    if bool(presence_cfg_early.get("close_to_tray", True)):
        app.setQuitOnLastWindowClosed(False)

    bus = _dep("EventBus")()
    bridge_box: list[Any] = []
    early_events: list[Any] = []
    bridge_lock = threading.Lock()

    async def mirror(event: Any) -> None:
        with bridge_lock:
            b = bridge_box[0] if bridge_box else None
            if b is None:
                early_events.append(event)
                return
        b.feed(event)

    bus.subscribe(None, mirror)
    from arelis.core.seat import build_seat

    # Cold glass launch is a new conversation. Jobs use profile="job"
    # (no sink). CLI restores the last thread.
    try:
        seat = run_off_ui(
            splash, "Loading model", lambda: build_seat(config, profile="ui", bus=bus)
        )
        voice = run_off_ui(
            splash, "Starting voice", lambda: _dep("VoiceService")(bus, config)
        )
    except BaseException:
        if splash is not None:
            splash.finish()
        raise
    router = seat.router
    store = seat.store
    tools = seat.tools
    orchestrator = seat.orchestrator
    transcribe = tools.get("transcribe")
    if transcribe is not None:
        transcribe._stt = voice.stt
    config["_stt"] = voice.stt
    embed_model = str(
        (config.get("memory") or {}).get("embed_model") or _dep("DEFAULT_EMBED_MODEL")
    )
    docs_cfg = (config.get("memory") or {}).get("docs") or {}
    mail_cfg = (config.get("memory") or {}).get("mail") or {}
    email_cfg = (config.get("tools") or {}).get("email") or {}
    mail_account = _dep("load_account")() if mail_cfg.get("enabled", False) else None
    indexer = _dep("MemoryIndexer")(
        store,
        router.provider,
        model=embed_model,
        workspace=workspace,
        index_docs=bool(docs_cfg.get("enabled", True)),
        max_file_bytes=int(docs_cfg.get("max_file_bytes", 524288)),
        chunk_chars=int(docs_cfg.get("chunk_chars", 1200)),
        chunk_overlap=int(docs_cfg.get("chunk_overlap", 200)),
        index_mail=bool(mail_cfg.get("enabled", False)),
        mail_account=mail_account,
        mail_host=str(email_cfg.get("imap_host", "imap.gmail.com")),
        mail_port=int(email_cfg.get("imap_port", 993)),
        mail_timeout_s=float(email_cfg.get("timeout_s", 30)),
        mail_max_messages=int(mail_cfg.get("max_messages", 40)),
        mail_retention_days=int(mail_cfg.get("retention_days", 30)),
        mail_max_body_chars=int(mail_cfg.get("max_body_chars", 4000)),
        mail_min_interval_s=float(mail_cfg.get("min_interval_s", 900)),
    )

    # Qt owns the main thread, so the whole async side (bus, orchestrator,
    # Model streaming, tools) runs on its own loop in a background thread.
    # Everything crossing back into Qt goes through BusBridge's signal, and
    # everything crossing out goes through run_coroutine_threadsafe. Touching
    # widgets directly from the async side would be a data race.
    loop = asyncio.new_event_loop()

    def loop_thread() -> None:
        asyncio.set_event_loop(loop)
        # Held in a local for the lifetime of the loop. A bare create_task is
        # only weakly referenced and can be collected while still running.
        bus_task = loop.create_task(bus.run())
        loop.bus_task = bus_task  # type: ignore[attr-defined]
        loop.run_forever()

    thread = threading.Thread(target=loop_thread, name="arelis-asyncio", daemon=True)
    thread.start()

    # Non-blocking for the window: a slow or absent server must not delay
    # Qt. The first chat turn does wait — otherwise it races this warmup
    # and pays the prefix prefill twice. Started before importing the UI
    # modules so model load / prefix prefill overlaps UI import.
    router.arm_warmup()

    async def _startup_models() -> None:
        try:
            from arelis.tools.gpu_lease import recover_paused_server

            await asyncio.to_thread(recover_paused_server, config)
            await _dep("run_model_preflight")(
                bus, router.provider, config.get("models")
            )
            await _dep("run_model_warmup")(
                bus, router, prefix=_dep("prefix_warmup_for")(config, tools, store=store)
            )
            agent_cfg = config.get("agent") or {}
            await _dep("run_auto_lessons")(
                bus, enabled=bool(agent_cfg.get("auto_lessons", True))
            )
        finally:
            router.mark_warmup_done()

    asyncio.run_coroutine_threadsafe(_startup_models(), loop)

    def _import_app() -> tuple[Any, Any]:
        from arelis.ui.app import ArelisWindow, BusBridge

        return ArelisWindow, BusBridge

    try:
        window_cls, bridge_cls = run_off_ui(splash, "Building her", _import_app)
    except BaseException:
        if splash is not None:
            splash.finish()
        raise
    bridge = bridge_cls()
    with bridge_lock:
        bridge_box.append(bridge)
        queued = list(early_events)
        early_events.clear()
    for ev in queued:
        bridge.feed(ev)

    if splash is not None:
        splash.set_status("Building her")
    try:
        window = window_cls(
            config,
            bridge,
            loop,
            bus,
            voice,
            store=store,
            restore_session_id=None,
            indexer=indexer,
            router=router,
        )
    except Exception:
        logging.getLogger(__name__).exception("Arelis window failed to start")
        if splash is not None:
            splash.finish()
        drain_parked_threads()
        _release_ui_lock()
        raise
    _mark_launch(window, background)
    window.orchestrator = orchestrator
    # Inbound: by default the UI owns ingest. Close-to-tray keeps it alive when
    # the window hides; `arelis --core` can own ingest instead.
    presence_cfg = config.get("presence") or {}
    spawn_attach = os.environ.get("ARELIS_ATTACH_CORE", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    # Attach only when a detached --core holds the lock, or this process was
    # spawned by one. Another window's ingest is not a core.
    core_up = _dep("external_core_available")(config)
    attach_now = core_up or spawn_attach
    close_to_tray = bool(presence_cfg.get("close_to_tray", True))
    persister = _dep("ConfirmPersister")(bus, window._pending_store)
    persister.start()
    stay_hint = (
        "close to tray keeps listening; Quit from the tray to stop"
        if close_to_tray
        else "Arelis must stay open"
    )
    window._orphan_ingest_stop = None
    event_cls = _dep("Event")
    event_type = _dep("EventType")
    if attach_now:
        window.inbound_runtime = _dep("InboundRuntime")(owned=False)
        if bool(presence_cfg.get("ipc_enabled", True)):
            try:
                window.ipc_client = _dep("IpcClient")(
                    bus,
                    host=str(presence_cfg.get("ipc_host") or "127.0.0.1"),
                    port=int(presence_cfg.get("ipc_port") or 8766),
                    on_open_ui=_core_open_ui_handler(window),
                    # Our own core may have fallen forward past the configured
                    # port because another account on this PC holds it. The
                    # handshake names the account, so scanning cannot attach us
                    # to the wrong one.
                    search_ports=True,
                )

                async def _start_ipc() -> None:
                    assert window.ipc_client is not None
                    window.ipc_client.start()

                asyncio.run_coroutine_threadsafe(_start_ipc(), loop)
            except ValueError as exc:
                asyncio.run_coroutine_threadsafe(
                    bus.publish(
                        event_cls(
                            event_type.STATUS,
                            {"message": f"Core IPC client not started: {exc}"},
                        )
                    ),
                    loop,
                )
        asyncio.run_coroutine_threadsafe(
            bus.publish(
                event_cls(
                    event_type.STATUS,
                    {
                        "message": (
                            "Waiting on a detached Arelis core for inbound "
                            "notify. If it does not answer, this window opens "
                            "the phone door itself."
                        )
                    },
                )
            ),
            loop,
        )
        window._orphan_ingest_stop = _dep("start_orphan_watch")(
            window,
            bus,
            loop,
            config,
            hint=stay_hint,
        )
    else:
        # Off the GUI thread: the "is our ingest already up?" scan is blocking urllib.
        _dep("install_owned_inbound_off_ui")(
            window, bus, loop, config, hint=stay_hint
        )
    # Always: a second shortcut click has someone to talk to, whether a core
    # owns ingest or this glass does.
    _start_activation_listener(window, bus, loop, presence_cfg)

    window.setup_tray(app)
    parked = window._pending_store.list()
    if parked:
        window.queue_pending_confirms(parked)
        asyncio.run_coroutine_threadsafe(
            bus.publish(
                event_cls(
                    event_type.STATUS,
                    {
                        "message": (
                            f"{len(parked)} pending send confirm(s) waiting, "
                            "allow or skip in the card (nothing was sent while away)."
                        )
                    },
                )
            ),
            loop,
        )

    from arelis.i18n import apply_language
    from arelis.talk_language import session_code

    apply_language(window, session_code(config))
    if splash is not None:
        # The splash stays until the model, Arelis, the tree and a full frame
        # are ready, then hands off in one step: no half-drawn window shows.
        from arelis.ui.startup_gate import hold_until_ready

        window.setWindowOpacity(0.0)
        _present_at_startup(window)
        hold_until_ready(window, splash, splash.started_at)
    else:
        _present_at_startup(window)

    def _deferred_memory_backup() -> None:
        try:
            from arelis.memory.backup import backup_memory_db

            backup_memory_db(store.path)
        except Exception:
            log.debug("deferred memory backup failed", exc_info=True)

    backup_thread = threading.Thread(
        target=_deferred_memory_backup,
        name="arelis-memory-backup",
        daemon=True,
    )
    backup_thread.start()

    # After the window, not before: this reaches the network, and the first seconds of a
    # launch belong to the person who double-clicked something. Declines to do anything at
    # all unless this copy came from the installer, so a checkout is never offered a
    # release that would overwrite the code being edited.
    from arelis.ui.update_prompt import schedule_update_check

    schedule_update_check(window)
    _start_sentinel_child()
    try:
        code = app.exec()

        # Tray Quit is meant to feel instant, so every wait below is a ceiling
        # rather than a duration, and the force-quit ceilings are the tighter of
        # the two — the same distinction closeEvent already draws.
        force = bool(window._force_quit)
        drain_budget_s = 0.75 if force else 3.0

        write_timeout_s = 3.0 if force else 5.0

        async def shutdown() -> None:
            # Inbound first, and wait it out. The ingest listener is a
            # daemon thread; abandoning the join leaves it mid-request.
            # Do this before cancel so a closeEvent leftover cannot be
            # cancelled out from under the join.
            try:
                await _await_owned_inbound_stop(window.inbound_runtime)
            except Exception:
                log.warning("inbound stop failed during quit", exc_info=True)
            if window.inbound_runtime is not None and window.inbound_runtime.owned:
                window.sms_ingest = None
                window.sms_watcher = None
                window.sms_auto_reply = None
            # Cancel so run_batch cannot start another disk write after
            # we join. Then one flush, off this loop thread, one deadline.
            current = asyncio.current_task()
            pending = [
                t for t in asyncio.all_tasks(loop) if t is not current and not t.done()
            ]
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=drain_budget_s)
            await asyncio.to_thread(
                _flush_pending_writes,
                store=store,
                indexer=indexer,
                backup_thread=backup_thread,
                timeout_s=write_timeout_s,
            )
            stop_watch = getattr(window, "_orphan_ingest_stop", None)
            if stop_watch is not None:
                stop_watch.set()
            if window.ipc_client is not None:
                await window.ipc_client.stop()
                window.ipc_client = None
            if window.ipc_server is not None:
                try:
                    await asyncio.wait_for(window.ipc_server.stop(), timeout=1.0)
                except Exception:
                    pass
                window.ipc_server = None
            # IPC and ingest are down. Drop the single-instance lock before
            # model unload / browser close so a shortcut click during Quit
            # can take over instead of stacking a second glass or waiting on
            # a lock the dying copy still holds.
            _release_ui_lock()
            bus.stop()
            # Do not await model unload forever — just drop the HTTP client.
            try:
                await asyncio.wait_for(router.close(), timeout=2.0)
            except Exception:
                pass
            try:
                browser = tools.get("browser")
                session = getattr(browser, "session", None) if browser else None
                if session is not None:
                    await asyncio.wait_for(session.close(), timeout=2.0)
            except Exception:
                pass
            await _drain_event_loop(loop, budget_s=drain_budget_s)

        fut = asyncio.run_coroutine_threadsafe(shutdown(), loop)
        try:
            # Write flush is 3s on force quit; inbound join is 5s; 2s leftover
            # covers ipc/router after both land. The old 2s outer cap made
            # the write bound fake and could cut the ingest join short.
            fut.result(timeout=write_timeout_s + _INBOUND_JOIN_S + 2.0)
        except Exception:
            log.warning("shutdown did not finish in time", exc_info=True)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        return code
    finally:
        from arelis.sentinel_control import stop as stop_sentinel

        stop_sentinel()
        drain_parked_threads()
        _release_ui_lock()
