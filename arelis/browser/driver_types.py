"""Shared browser driver protocol, data models, constants, and pure helpers."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

# Input types we refuse to fill — never handle credentials.
_SECRET_INPUT_TYPES = frozenset(
    {
        "password",
        "otp",
        "tel-otp",
        "one-time-code",
    }
)
_SECRET_AUTOCOMPLETE = re.compile(
    r"(?i)(current-password|new-password|one-time-code|otp|cc-number|cc-csc)"
)


@dataclass
class ElementInfo:
    ref: str
    tag: str
    role: str = ""
    type: str = ""
    name: str = ""
    text: str = ""
    href: str = ""
    autocomplete: str = ""
    region: str = ""
    state: str = ""
    value: str = ""

    def is_secret_field(self) -> bool:
        if self.type.lower() in _SECRET_INPUT_TYPES:
            return True
        if _SECRET_AUTOCOMPLETE.search(self.autocomplete or ""):
            return True
        if self.name.lower() in {"password", "passwd", "otp", "totp"}:
            return True
        return False

    def is_file_field(self) -> bool:
        return self.type.lower() == "file"

    def line(self) -> str:
        bits = [f"[{self.ref}]", self.tag]
        if self.role:
            bits.append(f"role={self.role}")
        if self.type:
            bits.append(f"type={self.type}")
        if self.state:
            bits.append(f"state={self.state}")
        if self.region and self.region != "main":
            bits.append(self.region)
        if self.text:
            bits.append(repr(self.text[:60]))
        if self.value and not self.is_secret_field() and self.value != self.text:
            short_val = " ".join(self.value.split())[:60]
            if short_val:
                bits.append(f"value={short_val!r}")
        if self.href:
            bits.append(self.href[:80])
        return " ".join(bits)


@dataclass
class ActionResult:
    ok: bool
    output: str
    data: dict[str, Any] = field(default_factory=dict)


class BrowserDriver(Protocol):
    async def ensure(
        self,
        browser: str,
        *,
        private: bool = False,
        relaunch: bool = False,
    ) -> ActionResult: ...

    async def open_url(self, url: str) -> ActionResult: ...

    async def open_url_os(self, url: str, browser: str = "chrome") -> ActionResult: ...

    async def navigate(self, url: str) -> ActionResult: ...

    async def snapshot(
        self, *, max_chars: int = 6000, focus: str = ""
    ) -> ActionResult: ...

    async def read(self, *, max_chars: int = 3500) -> ActionResult: ...

    async def click(self, ref: str) -> ActionResult: ...

    async def hover(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult: ...

    async def dblclick(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult: ...

    async def right_click(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult: ...

    async def drag(
        self,
        ref: str = "",
        *,
        to: str = "",
        x: float | None = None,
        y: float | None = None,
        to_x: float | None = None,
        to_y: float | None = None,
    ) -> ActionResult: ...

    async def type_text(self, ref: str, text: str) -> ActionResult: ...

    async def tabs(
        self,
        *,
        select: int | str | None = None,
        op: str = "",
        url: str = "",
    ) -> ActionResult: ...

    async def screenshot(
        self, path: str, *, full_page: bool = False
    ) -> ActionResult: ...

    async def scroll(
        self,
        *,
        direction: str = "down",
        amount: int = 600,
        ref: str = "",
    ) -> ActionResult: ...

    async def press(self, key: str) -> ActionResult: ...

    async def select_option(self, ref: str, value: str) -> ActionResult: ...

    async def wait(
        self,
        seconds: float = 1.0,
        *,
        url: str = "",
        text: str = "",
        heading: str = "",
    ) -> ActionResult: ...

    async def watch(
        self,
        *,
        url: str = "",
        text: str = "",
        heading: str = "",
    ) -> ActionResult: ...

    async def download(self, path: str, *, ref: str = "") -> ActionResult: ...

    async def upload(self, ref: str, path: str) -> ActionResult: ...

    async def pdf(self, path: str) -> ActionResult: ...

    async def back(self) -> ActionResult: ...

    async def forward(self) -> ActionResult: ...

    async def reload(self) -> ActionResult: ...

    async def settle(self, *, timeout_s: float = 4.0) -> ActionResult: ...

    async def close(self) -> None: ...


def _same_open_url(current: str, wanted: str) -> bool:
    """True when the tab is already on this open target (ignore trailing slash).

    A results URL is not the site home: youtube.com must not count as already
    being /results?search_query=…, and opening youtube.com while already on
    /results must navigate.
    """
    a = (current or "").strip().lower()
    b = (wanted or "").strip().lower()
    if not a or not b:
        return False
    if a.startswith("chrome://") or a.startswith("about:"):
        return False
    a_base, _, a_q = a.partition("?")
    b_base, _, b_q = b.partition("?")
    a_base = a_base.rstrip("/")
    b_base = b_base.rstrip("/")
    if b_q:
        return a_base == b_base and a_q == b_q
    return a_base == b_base


# Outline wait. 0: she clicks immediately. The old 0.4s beat used a
# document.querySelector that misses shadow DOM and iframes, so the
# outline often never painted and the drive still paid the wait.
GLOW_S = 0
# Action ceiling. A covered or detached node used to sit for 10s, then
# the model spent another round. Fail fast and restamp once instead.
CLICK_TIMEOUT_MS = 2_000
NAV_TIMEOUT_MS = 8_000

_CDP_DEAD_TIPS = (
    "target closed",
    "target crashed",
    "connection closed",
    "browser has been closed",
    "browser closed",
    "disconnected",
    "protocol error",
    "websocket",
    "cdp",
)
# How long to keep retrying the connect while Chrome starts.
_CDP_CONNECT_BUDGET_S = 18.0
_CDP_CONNECT_BACKOFF_S = 0.25
_CDP_CONNECT_BACKOFF_CAP_S = 2.0
SETTLE_S = 1.0
SETTLE_POLL_S = 0.2

_PRESS_KEYS = {
    "enter": "Enter",
    "return": "Enter",
    "escape": "Escape",
    "esc": "Escape",
    "tab": "Tab",
    "space": "Space",
    "backspace": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "arrowup": "ArrowUp",
    "up": "ArrowUp",
    "arrowdown": "ArrowDown",
    "down": "ArrowDown",
    "arrowleft": "ArrowLeft",
    "left": "ArrowLeft",
    "arrowright": "ArrowRight",
    "right": "ArrowRight",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "f1": "F1",
    "f2": "F2",
    "f3": "F3",
    "f4": "F4",
    "f5": "F5",
    "f6": "F6",
    "f7": "F7",
    "f8": "F8",
    "f9": "F9",
    "f10": "F10",
    "f11": "F11",
    "f12": "F12",
}

_PRESS_MODIFIERS = {
    "ctrl": "Control",
    "control": "Control",
    "alt": "Alt",
    "shift": "Shift",
    "meta": "Meta",
    "cmd": "Meta",
    "win": "Meta",
}


def compact_visible_text(raw: str) -> str:
    """Collapse noisy innerText into short readable lines."""
    lines: list[str] = []
    for line in (raw or "").splitlines():
        line = " ".join(line.split())
        if line:
            lines.append(line)
    return "\n".join(lines)


def format_tab_read(
    *,
    title: str,
    url: str,
    heading: str = "",
    body: str = "",
    max_chars: int = 3500,
) -> str:
    """Compact title / url / heading / body for the model (not a scrape dump)."""
    bits = [f"title: {(title or '').strip()}", f"url: {(url or '').strip()}"]
    head = (heading or "").strip()
    if head:
        bits.append(f"heading: {head[:160]}")
    bits.append("")
    bits.append(compact_visible_text(body))
    text = "\n".join(bits).strip()
    if len(text) > max_chars:
        text = text[: max_chars - 22] + "\n…(tab text truncated)"
    return text


def normalize_press_key(key: str) -> str | None:
    raw = (key or "").strip()
    if not raw:
        return None
    if "+" in raw:
        parts = [p.strip() for p in raw.split("+") if p.strip()]
        if len(parts) < 2:
            return None
        mods: list[str] = []
        for mod in parts[:-1]:
            mapped_mod = _PRESS_MODIFIERS.get(mod.lower())
            if not mapped_mod:
                return None
            mods.append(mapped_mod)
        tail = parts[-1]
        mapped_tail = _PRESS_KEYS.get(tail.lower())
        if mapped_tail:
            return "+".join([*mods, mapped_tail])
        if len(tail) == 1 and (tail.isalnum() or tail in "-=/.,;[]\\`'"):
            return "+".join([*mods, tail.lower()])
        return None
    mapped = _PRESS_KEYS.get(raw.lower())
    if mapped:
        return mapped
    if raw in set(_PRESS_KEYS.values()):
        return raw
    if len(raw) == 1 and (raw.isalnum() or raw in "-=/.,;[]\\`'"):
        return raw
    return None


def _is_cdp_dead(exc: BaseException) -> bool:
    lowered = (str(exc).strip() or type(exc).__name__).lower()
    return any(tip in lowered for tip in _CDP_DEAD_TIPS)


def _playwright_fail(exc: BaseException) -> ActionResult:
    """Map a mid-turn Playwright/CDP crash to a stable tool result (not a turn kill)."""
    msg = str(exc).strip() or type(exc).__name__
    dead = _is_cdp_dead(exc)
    code = "CDP_DEAD" if dead else "BROWSER_ERROR"
    tip = (
        "Call browser(action=relaunch, url=…) after Allow, or close extra Chrome "
        "windows and retry. Prefer browser(action=open) when you only need to "
        "show a page (no restart). Do not invent page contents."
        if dead
        else "Retry once, or use browser(action=open) for a plain OS open."
    )
    return ActionResult(
        ok=False,
        output=f"[fail:browser] Browser control failed ({msg}). {tip}",
        data={"code": code},
    )


def _ensure_parent_dir(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _write_bytes_sync(path: str, data: bytes) -> str:
    _ensure_parent_dir(path)
    with open(path, "wb") as fh:
        fh.write(data)
    return os.path.abspath(path)


def _file_size_sync(path: str) -> int:
    return os.path.getsize(path) if os.path.isfile(path) else 0
