"""User-browser control: attach/launch + drive (no credential entry)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from arelis.browser.aliases import resolve_target
    from arelis.browser.session import BrowserSession, playwright_available

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "BrowserSession": ("arelis.browser.session", "BrowserSession"),
    "playwright_available": ("arelis.browser.session", "playwright_available"),
    "resolve_target": ("arelis.browser.aliases", "resolve_target"),
}

__all__ = [
    "BrowserSession",
    "playwright_available",
    "resolve_target",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value
