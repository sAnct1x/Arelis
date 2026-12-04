"""mtime-cached YAML loader for ``data/secrets.yaml``."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import yaml

_lock = threading.Lock()
_CACHE: dict[str, tuple[int, int, int, dict[str, Any]]] = {}


def clear_secrets_cache() -> None:
    """Clear cached ``secrets.yaml`` payloads."""
    with _lock:
        _CACHE.clear()


def load_secrets_yaml(path: Path) -> dict[str, Any]:
    """Read and parse a YAML secrets file, caching by stat signature."""
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size, st.st_ctime_ns)
    key = str(path.resolve())
    with _lock:
        cached = _CACHE.get(key)
        if cached is not None and cached[:3] == stamp:
            return cached[3]
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data: dict[str, Any] = raw if isinstance(raw, dict) else {}
    with _lock:
        _CACHE[key] = (*stamp, data)
    return data
