"""Discover and launch installed Windows Store / Start Menu apps via AppsFolder."""

from __future__ import annotations

import json
import re
import sys
import time
from typing import Any

from arelis.desktop.sanctuary import is_denied_exe
from arelis.hidden_proc import hidden_run

_CACHE_TTL_S = 300.0
_CACHE: tuple[float, dict[str, tuple[str, str]]] | None = None

_DENIED_TOKENS = frozenset(
    {
        "cmd",
        "command prompt",
        "powershell",
        "pwsh",
        "windows powershell",
        "regedit",
        "registry editor",
        "taskmgr",
        "task manager",
        "mmc",
        "diskpart",
        "format",
        "bcdedit",
        "netsh",
        "mshta",
        "wscript",
        "cscript",
        "gpedit",
        "secpol",
        "lusrmgr",
        "run as administrator",
    }
)
_SPACE_RE = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _SPACE_RE.sub(" ", (text or "").strip().lower())


def _is_denied_app(name: str, app_id: str) -> bool:
    if is_denied_exe(name) or is_denied_exe(app_id):
        return True
    blob = f"{_norm(name)} {_norm(app_id)}"
    for tok in _DENIED_TOKENS:
        if re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", blob):
            return True
    return False


def _parse_start_apps_json(raw: str) -> dict[str, tuple[str, str]]:
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        parsed: Any = json.loads(text)
    except ValueError:
        return {}
    items = [parsed] if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    apps: dict[str, tuple[str, str]] = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        app_id = str(row.get("AppID") or "").strip()
        if not name or not app_id:
            continue
        if _is_denied_app(name, app_id):
            continue
        key = _norm(name)
        if key and key not in apps:
            apps[key] = (name, app_id)
    return apps


def _query_start_apps() -> dict[str, tuple[str, str]]:
    if sys.platform != "win32":
        return {}
    try:
        proc = hidden_run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except Exception:
        # StartApps probe is optional; fall soft to Start Menu / ShellExecute launch.
        return {}
    if proc.returncode != 0:
        return {}
    return _parse_start_apps_json(proc.stdout or "")


def discover_installed_apps(*, force_refresh: bool = False) -> dict[str, tuple[str, str]]:
    """Return ``{normalized_name: (display_name, app_id)}`` for safe installed Windows apps."""
    global _CACHE
    if sys.platform != "win32":
        return {}
    now = time.monotonic()
    if not force_refresh and _CACHE is not None and (now - _CACHE[0]) < _CACHE_TTL_S:
        return dict(_CACHE[1])
    apps = _query_start_apps()
    _CACHE = (now, apps)
    return dict(apps)


def find_installed_app(
    target: str,
    *,
    apps: dict[str, tuple[str, str]] | None = None,
) -> tuple[str, str] | None:
    """Match ``target`` against discovered StartApps (exact, space-stripped, prefix, word)."""
    needle = _norm(target)
    if not needle:
        return None
    catalog = apps if apps is not None else discover_installed_apps()
    if not catalog:
        return None
    if needle in catalog:
        return catalog[needle]
    compact = needle.replace(" ", "")
    for key, val in catalog.items():
        if key.replace(" ", "") == compact:
            return val
    prefix_hits = [val for key, val in catalog.items() if key.startswith(needle)]
    if prefix_hits:
        return min(prefix_hits, key=lambda item: len(item[0]))
    pat = re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)")
    word_hits = [val for key, val in catalog.items() if pat.search(key)]
    if word_hits:
        return min(word_hits, key=lambda item: len(item[0]))
    return None


def is_known_installed_app(target: str) -> bool:
    """True when ``target`` matches a discovered safe Windows app."""
    if sys.platform != "win32" or not (target or "").strip():
        return False
    return find_installed_app(target) is not None


def launch_app_id(app_id: str) -> None:
    """Launch an AppsFolder AppUserModelID via ShellExecuteW."""
    if sys.platform != "win32":
        raise RuntimeError("AppsFolder launch is Windows-only.")
    clean = (app_id or "").strip()
    if not clean or _is_denied_app(clean, clean):
        raise ValueError(f"Refused AppID: {app_id!r}")
    import ctypes

    hwnd = ctypes.windll.shell32.ShellExecuteW(
        None,
        "open",
        f"shell:AppsFolder\\{clean}",
        None,
        None,
        1,
    )
    if int(hwnd) <= 32:
        raise OSError(f"ShellExecute failed ({hwnd}) for {clean!r}")


def clear_app_cache() -> None:
    """Reset the discovered app cache (used in tests)."""
    global _CACHE
    _CACHE = None
