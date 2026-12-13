"""First-run onboarding, lazy import table, and runtime service wiring."""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import sys
from typing import TYPE_CHECKING, Any

from arelis.config import load_config
from arelis.ui.launch_instance import _core_open_ui_handler, _start_activation_listener

if TYPE_CHECKING:
    from arelis.core.bus import EventBus
    from arelis.memory import MemoryIndexer, MemoryStore
    from arelis.workspace import WorkspaceRoots

log = logging.getLogger(__name__)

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


def _launch_mod() -> Any:
    return sys.modules.get("arelis.ui.launch")


def _dep_from_launch(name: str) -> Any:
    mod = _launch_mod()
    if mod is not None:
        return mod._dep(name)
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    return getattr(importlib.import_module(mod_name), attr_name)


def first_run_blocks_main() -> bool:
    """True while model setup is still unfinished. Mute main glass must wait."""
    return bool(_dep_from_launch("needs_model_setup")())


def _reload_after_first_run(
    config: dict[str, Any], *, config_was_given: bool
) -> dict[str, Any]:
    """Pick up pins first-run glass wrote to config.local.yaml."""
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
    """Workspace then model glass. Always ask when needed, even if config was given."""
    if _dep_from_launch("prompt_for_workspace_root")() is not None:
        config = _reload_after_first_run(config, config_was_given=config_was_given)

    # Upgraders who already have the engine and the shipped default model:
    # mark complete quietly. Do not open the wizard or pull a different tag.
    _dep_from_launch("try_quiet_complete_model_setup")()
    if _dep_from_launch("needs_model_setup")():
        tag = _dep_from_launch("prompt_for_model_setup")()
        if tag is not None:
            config = _reload_after_first_run(config, config_was_given=config_was_given)
    mod = _launch_mod()
    blocks = (
        getattr(mod, "first_run_blocks_main", first_run_blocks_main)
        if mod is not None
        else first_run_blocks_main
    )
    if blocks():
        return None
    return config


def build_memory_indexer(
    config: dict[str, Any],
    store: MemoryStore | None,
    router: Any,
    workspace: WorkspaceRoots,
) -> MemoryIndexer:
    """Construct MemoryIndexer from launch config using lazy dependencies."""
    embed_model = str(
        (config.get("memory") or {}).get("embed_model")
        or _dep_from_launch("DEFAULT_EMBED_MODEL")
    )
    docs_cfg = (config.get("memory") or {}).get("docs") or {}
    mail_cfg = (config.get("memory") or {}).get("mail") or {}
    email_cfg = (config.get("tools") or {}).get("email") or {}
    mail_account = (
        _dep_from_launch("load_account")() if mail_cfg.get("enabled", False) else None
    )
    return _dep_from_launch("MemoryIndexer")(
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


def wire_presence(
    window: Any,
    bus: EventBus,
    loop: asyncio.AbstractEventLoop,
    config: dict[str, Any],
    presence_cfg: dict[str, Any],
) -> None:
    """Attach ConfirmPersister, inbound runtime / core IPC, and activation listener."""
    spawn_attach = os.environ.get("ARELIS_ATTACH_CORE", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    # Attach only when a detached --core holds the lock, or this process was
    # spawned by one. Another window's ingest is not a core.
    core_up = _dep_from_launch("external_core_available")(config)
    attach_now = core_up or spawn_attach
    close_to_tray = bool(presence_cfg.get("close_to_tray", True))
    persister = _dep_from_launch("ConfirmPersister")(bus, window._pending_store)
    persister.start()
    stay_hint = (
        "close to tray keeps listening; Quit from the tray to stop"
        if close_to_tray
        else "Arelis must stay open"
    )
    window._orphan_ingest_stop = None
    event_cls = _dep_from_launch("Event")
    event_type = _dep_from_launch("EventType")
    if attach_now:
        window.inbound_runtime = _dep_from_launch("InboundRuntime")(owned=False)
        if bool(presence_cfg.get("ipc_enabled", True)):
            try:
                window.ipc_client = _dep_from_launch("IpcClient")(
                    bus,
                    host=str(presence_cfg.get("ipc_host") or "127.0.0.1"),
                    port=int(presence_cfg.get("ipc_port") or 8766),
                    on_open_ui=_core_open_ui_handler(window),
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
        window._orphan_ingest_stop = _dep_from_launch("start_orphan_watch")(
            window,
            bus,
            loop,
            config,
            hint=stay_hint,
        )
    else:
        # Off the GUI thread: the "is our ingest already up?" scan is blocking urllib.
        _dep_from_launch("install_owned_inbound_off_ui")(
            window, bus, loop, config, hint=stay_hint
        )
    mod = _launch_mod()
    start_listener = (
        getattr(mod, "_start_activation_listener", _start_activation_listener)
        if mod is not None
        else _start_activation_listener
    )
    start_listener(window, bus, loop, presence_cfg)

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
