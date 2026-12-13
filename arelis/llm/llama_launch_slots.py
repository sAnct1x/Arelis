"""KV-slot save/restore and HTTP health/one-token decode probes."""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from arelis.llm.errors import restart_error, restart_notice

log = logging.getLogger(__name__)

# A cold first token on this card can take most of a minute. A dead device
# answers in well under a second, so this wait is not a retry loop.
READY_TIMEOUT_S = 60.0
_NO_TOKEN = "The 35B server did not answer a one token check."

SLOT_SAVE_FILENAME = "chat.bin"
# Restore can wait this long. Save is capped separately so a stuck
# llama-server cannot stall the picture start for a full minute.
_SLOT_HTTP_TIMEOUT_S = 60.0
_SLOT_SAVE_TIMEOUT_S = 10.0
_SLOT_ID_TIMEOUT_S = 2.0
_saved_slot_id = 0


def _ll_mod() -> Any:
    return sys.modules.get("arelis.llm.llama_launch")


def slot_save_dir() -> Path:
    """Directory passed to llama-server --slot-save-path, under Arelis data."""
    from arelis.paths import user_data_dir

    path = user_data_dir() / "cache" / "llama-slots"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        log.warning("Could not create the llama-server slot folder", exc_info=True)
    return path


def slot_save_file() -> Path:
    mod = _ll_mod()
    dir_fn = getattr(mod, "slot_save_dir", slot_save_dir) if mod else slot_save_dir
    return Path(dir_fn()) / SLOT_SAVE_FILENAME


def clear_slot_file() -> None:
    """Remove a leftover slot file. Failures are ignored."""
    mod = _ll_mod()
    dir_fn = getattr(mod, "slot_save_dir", slot_save_dir) if mod else slot_save_dir
    path = Path(dir_fn()) / SLOT_SAVE_FILENAME
    try:
        path.unlink(missing_ok=True)
    except OSError:
        log.info("Could not remove the saved chat slot file", exc_info=True)


def _slot_id(base_url: str, *, timeout: float = _SLOT_ID_TIMEOUT_S) -> int:
    url = base_url.rstrip("/") + "/slots"
    try:
        response = httpx.get(url, timeout=max(0.01, timeout))
    except httpx.HTTPError:
        return 0
    if response.status_code >= 400:
        return 0
    body = _json_body(response)
    if isinstance(body, list):
        for item in body:
            if not isinstance(item, dict):
                continue
            raw = item.get("id", item.get("id_slot"))
            if raw is None:
                continue
            try:
                return int(raw)
            except (TypeError, ValueError):
                continue
    return 0


def _post_slot_action(
    base_url: str,
    slot_id: int,
    action: str,
    *,
    timeout: float = _SLOT_HTTP_TIMEOUT_S,
) -> bool:
    url = f"{base_url.rstrip('/')}/slots/{slot_id}?action={action}"
    try:
        response = httpx.post(
            url,
            json={"filename": SLOT_SAVE_FILENAME},
            timeout=max(0.01, timeout),
        )
    except httpx.HTTPError:
        log.info("llama-server slot %s is not available", action)
        return False
    if response.status_code >= 400:
        log.info(
            "llama-server slot %s returned %s",
            action,
            response.status_code,
        )
        return False
    return True


def save_slot(base_url: str) -> bool:
    """Save the live chat KV cache. False means the next turn may be cold.

    The whole save is capped at about ten seconds. A timeout or error
    is a quiet cold turn, not a user-facing failure.
    """
    global _saved_slot_id
    mod = _ll_mod()
    clear_fn = getattr(mod, "clear_slot_file", clear_slot_file) if mod else clear_slot_file
    clear_fn()
    started = time.monotonic()
    slot_id = _slot_id(
        base_url,
        timeout=min(_SLOT_ID_TIMEOUT_S, _SLOT_SAVE_TIMEOUT_S),
    )
    remaining = _SLOT_SAVE_TIMEOUT_S - (time.monotonic() - started)
    if remaining <= 0 or not _post_slot_action(
        base_url, slot_id, "save", timeout=remaining
    ):
        clear_fn()
        return False
    _saved_slot_id = slot_id
    return True


def restore_slot(base_url: str) -> bool:
    """Reload a saved chat KV cache. Always removes the file afterwards."""
    global _saved_slot_id
    mod = _ll_mod()
    dir_fn = getattr(mod, "slot_save_dir", slot_save_dir) if mod else slot_save_dir
    clear_fn = getattr(mod, "clear_slot_file", clear_slot_file) if mod else clear_slot_file
    path = Path(dir_fn()) / SLOT_SAVE_FILENAME
    if not path.is_file():
        return False
    slot_id = _saved_slot_id
    try:
        return _post_slot_action(base_url, slot_id, "restore")
    finally:
        clear_fn()
        _saved_slot_id = 0


def one_token_payload(model: str = "") -> dict[str, Any]:
    """Readiness body. One token, no tools. /health cannot see a dead GPU."""
    payload: dict[str, Any] = {
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1,
    }
    name = (model or "").strip()
    if name:
        payload["model"] = name
    return payload


def decode_probe_state(status_code: int) -> str:
    """``ok``, ``dead``, or ``down``. HTTP 500 fails again until a restart."""
    try:
        code = int(status_code)
    except (TypeError, ValueError):
        return "down"
    if code == 500:
        return "dead"
    if 0 < code < 400:
        return "ok"
    return "down"


def _health_ok(base_url: str) -> bool:
    url = base_url.rstrip("/") + "/health"
    try:
        response = httpx.get(url, timeout=2.0)
    except httpx.HTTPError:
        return False
    return response.status_code < 400


def _json_body(response: httpx.Response) -> object:
    try:
        return response.json()
    except (UnicodeDecodeError, ValueError):
        return None


def _token_state(base_url: str, timeout_s: float) -> str:
    url = base_url.rstrip("/") + "/v1/chat/completions"
    try:
        response = httpx.post(url, json=one_token_payload(), timeout=timeout_s)
    except httpx.HTTPError:
        return "down"
    state = decode_probe_state(response.status_code)
    if state == "dead":
        payload = _json_body(response)
        raise restart_error(restart_notice(payload), payload)
    return state


def _require_decode(base_url: str, timeout_s: float) -> None:
    """The process is listening. One token has to come back."""
    state = _token_state(base_url, timeout_s)
    if state == "ok":
        return
    raise RuntimeError(_NO_TOKEN)


def _wait_ready(base_url: str, proc: Any, timeout_s: float) -> bool:
    """Wait until the new process can decode one token.

    A compute failure is raised immediately. Polling ``/health`` only tells
    us the process has finished loading.
    """
    mod = _ll_mod()
    health_fn = getattr(mod, "_health_ok", _health_ok) if mod else _health_ok
    token_fn = getattr(mod, "_token_state", _token_state) if mod else _token_state
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        if health_fn(base_url):
            left = max(0.1, deadline - time.monotonic())
            state = token_fn(base_url, min(READY_TIMEOUT_S, left))
            if state == "ok":
                return True
        time.sleep(0.5)
    return False
