"""Always-on presence: core process, tray, pending confirms, inbound runtime.

See docs/architecture.md (core / tray).
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    "run_core": ("arelis.presence.core", "run_core"),
    "InboundRuntime": ("arelis.presence.inbound_runtime", "InboundRuntime"),
    "attach_inbound": ("arelis.presence.inbound_runtime", "attach_inbound"),
    "IpcClient": ("arelis.presence.ipc_client", "IpcClient"),
    "IpcServer": ("arelis.presence.ipc_server", "IpcServer"),
    "PresenceLock": ("arelis.presence.lock", "PresenceLock"),
    "core_lock_path": ("arelis.presence.lock", "core_lock_path"),
    "external_core_available": ("arelis.presence.lock", "external_core_available"),
    "find_my_ingest_port": ("arelis.presence.lock", "find_my_ingest_port"),
    "probe_ingest_health": ("arelis.presence.lock", "probe_ingest_health"),
    "ui_lock_path": ("arelis.presence.lock", "ui_lock_path"),
    "ensure_ui_open": ("arelis.presence.open_ui", "ensure_ui_open"),
    "spawn_ui_subprocess": ("arelis.presence.open_ui", "spawn_ui_subprocess"),
    "PendingConfirmStore": ("arelis.presence.pending_confirms", "PendingConfirmStore"),
    "pending_confirms_path": ("arelis.presence.pending_confirms", "pending_confirms_path"),
    "ChipLevel": ("arelis.presence.readiness", "ChipLevel"),
    "ReadinessChip": ("arelis.presence.readiness", "ReadinessChip"),
    "ReadinessSnapshot": ("arelis.presence.readiness", "ReadinessSnapshot"),
    "probe_readiness": ("arelis.presence.readiness", "probe_readiness"),
    "CoreTray": ("arelis.presence.tray", "CoreTray"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value

__all__ = [
    "ChipLevel",
    "CoreTray",
    "InboundRuntime",
    "IpcClient",
    "IpcServer",
    "PendingConfirmStore",
    "PresenceLock",
    "ReadinessChip",
    "ReadinessSnapshot",
    "attach_inbound",
    "core_lock_path",
    "ensure_ui_open",
    "external_core_available",
    "find_my_ingest_port",
    "pending_confirms_path",
    "probe_ingest_health",
    "probe_readiness",
    "run_core",
    "spawn_ui_subprocess",
    "ui_lock_path",
]
