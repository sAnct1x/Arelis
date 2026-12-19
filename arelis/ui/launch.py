"""Glass process launch. ArelisWindow stays in app.py; this is the seat around it."""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import sys
import threading
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from arelis.config import load_config
from arelis.paths import app_icon_path
from arelis.ui.foreground import quiet_launch  # noqa: F401 — test monkeypatch target
from arelis.ui.launch_instance import (  # noqa: F401
    _HANDOFF_MAX_TRIES,
    _HANDOFF_SLICE_S,
    _HANDOFF_WAIT_S,
    _core_open_ui_handler,
    _mark_launch,
    _open_ui_reason,
    _present_at_startup,
    _raise_running_instance,
    _second_launch,
    _settle_maximized_surface,
    _start_activation_listener,
    force_windows_qt_platform,
)
from arelis.ui.launch_lifecycle import (  # noqa: F401
    _INBOUND_JOIN_S,
    _await_owned_inbound_stop,
    _drain_event_loop,
    _flush_pending_writes,
    _start_sentinel_child,
    run_app_shutdown,
)
from arelis.ui.launch_setup import (  # noqa: F401
    _LAZY_IMPORTS,
    _reload_after_first_run,
    apply_first_run_glass,
    build_memory_indexer,
    first_run_blocks_main,
    wire_presence,
)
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
    from arelis.workspace import WorkspaceRoots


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


def run_ui(config: dict[str, Any] | None = None, *, background: bool = False) -> int:
    # Before any QApplication — a native child HWND is the offset ghost, and
    # this attribute is what stops one winId() from promoting every sibling.
    configure_native_windows()
    # Remembered because first run may need to reload from disk, and a config
    # handed in by a caller (tests, harnesses) must not be silently replaced
    # when the glasses did not run.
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
    os.environ.setdefault("QT_QPA_FONTDIR", str(qt_font_directory()))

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
    if QApplication.instance() is None:
        # The three.js avatar fallback's QWebEngineView needs a shared GL context,
        # and Qt only honours this before QApplication exists. Skipped when
        # WebEngine is not installed.
        import importlib.util

        try:
            has_webengine = importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None
        except (ImportError, ValueError):
            has_webengine = False
        if has_webengine:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    inst = QApplication.instance()
    app = inst if isinstance(inst, QApplication) else QApplication([])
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
    from arelis.ui.filament_field import FILAMENT_VOID
    from arelis.ui.live_threads import drain_parked_threads
    from arelis.ui.splash import LaunchSplash, run_off_ui

    splash = None

    # First run: workspace folder, then model setup. Needs QApplication.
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
        drain_parked_threads()
        _release_ui_lock()
        return 1
    config = refreshed
    # After first-run setup: its dialogs (and the installer smoke probe) see no splash.
    if not background:
        splash = LaunchSplash(cast(tuple[int, int, int], FILAMENT_VOID))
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
        transcribe._stt = voice.stt  # type: ignore[attr-defined]
    config["_stt"] = voice.stt
    indexer = build_memory_indexer(config, store, router, workspace)

    # Qt owns the main thread, so the whole async side runs on its own loop.
    loop = asyncio.new_event_loop()

    def loop_thread() -> None:
        asyncio.set_event_loop(loop)
        bus_task = loop.create_task(bus.run())
        loop.bus_task = bus_task  # type: ignore[attr-defined]
        loop.run_forever()

    thread = threading.Thread(target=loop_thread, name="arelis-asyncio", daemon=True)
    thread.start()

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
            on_step=splash.pump if splash is not None else None,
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
    presence_cfg = config.get("presence") or {}
    wire_presence(window, bus, loop, config, presence_cfg)
    if splash is not None:
        splash.pump()

    window.setup_tray(app)
    if splash is not None:
        splash.pump()

    from arelis.i18n import apply_language
    from arelis.talk_language import session_code

    apply_language(window, session_code(config))
    # Start the 35B model load after the window & scene setup finish so it never
    # stalls GUI thread initialization or races Ellah_aether.qml's first compile.
    asyncio.run_coroutine_threadsafe(_startup_models(), loop)
    if splash is not None:
        splash.pump()
        from arelis.ui.startup_gate import hold_until_ready

        splash.pump()
        window.setWindowOpacity(0.0)
        _present_at_startup(window)
        splash.raise_()
        hold_until_ready(window, splash, splash.started_at)
    else:
        _present_at_startup(window)

    def _deferred_memory_backup() -> None:
        if store is None:
            return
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

    from arelis.ui.update_prompt import schedule_update_check

    schedule_update_check(window)
    _start_sentinel_child()
    try:
        code = app.exec()
        run_app_shutdown(
            window=window,
            bus=bus,
            router=router,
            tools=tools,
            store=store,
            indexer=indexer,
            backup_thread=backup_thread,
            loop=loop,
            thread=thread,
            release_ui_lock=_release_ui_lock,
        )
        return code
    finally:
        from arelis.sentinel_control import stop as stop_sentinel

        stop_sentinel()
        drain_parked_threads()
        _release_ui_lock()
