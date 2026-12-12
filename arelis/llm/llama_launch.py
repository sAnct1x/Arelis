"""Launch line for the 35B llama-server.

Config C at ncmoe 32. Q8 mmproj, flash attention off, 1024 image tokens,
f16 KV, context 32768, batch 4096, ubatch 512. 512 was measured on the
target machine. 1024 used 11.88 GB at peak, over the 11.2 GB memory budget.
Q3 was measured at -ub 2048: prompt 2.2x faster than 512, same generation
speed, lower VRAM (short prompt).
The patched template stays: ``--jinja``, and ``qwen36_35b_insys.jinja``
beside the weights when that file is already there.

The picture file sits in the same directory as the model GGUF. If it is
missing, it is downloaded there once. Arelis starts llama-server only when
the chat port is down. Built launch lines include
``--slot-save-path`` so a picture can save and reload the chat cache.
A replayed command is left unchanged.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from arelis import __version__
from arelis.llm.errors import restart_error, restart_notice
from arelis.llm.legacy import SHIPPED_GGUF_NAME

log = logging.getLogger(__name__)

MODEL_FILENAME = SHIPPED_GGUF_NAME
MMPROJ_FILENAME = "mmproj-Qwen3.6-35B-A3B-Q8_0.gguf"
TEMPLATE_FILENAME = "qwen36_35b_insys.jinja"
# ggml-org LFS oid. Same repo that published this Q8 projector.
MMPROJ_SHA256 = "904cbf8c8e876220066ab3bf676c7efa40f3da372276fdaf8b01d2fb2a37a51d"
MMPROJ_BYTES = 614_194_304
MMPROJ_URL = (
    "https://huggingface.co/ggml-org/Qwen3.6-35B-A3B-GGUF/resolve/main/"
    + MMPROJ_FILENAME
)
_HEALTH_WAIT_S = 180.0
# A cold first token on this card can take most of a minute. A dead device
# answers in well under a second, so this wait is not a retry loop.
READY_TIMEOUT_S = 60.0
_CACHE_DEPTH = 5

_OFFLINE = (
    "Arelis could not download the picture file. Check that this PC is online, "
    "then try again."
)
_MISMATCH = (
    "The picture file did not match what we expected. Try the download again."
)
_DISK = "This computer does not have enough free space for the picture file."
_LATER = (
    "The picture file download stopped. Try again in a little while."
)
_MISSING_BINARY = "llama-server was not found, so the 35B did not start."
_SLOW = "The 35B server did not finish starting. Try again in a little while."
_NO_TOKEN = "The 35B server did not answer a one token check."

_READ_TIMEOUT_S = 1.0
_CONNECT_TIMEOUT_S = 5.0
_STALL_LIMIT_S = 90.0
_READ = 64 * 1024
_CHUNK = 1024 * 1024

_lock = threading.Lock()
_proc: subprocess.Popen[bytes] | None = None
# Command line of the server we stopped or last started. Restore uses this
# exact list so a restart does not add flags the original launch did not have.
_saved_args: list[str] | None = None
# Working folder of that process. A hand-started server may use relative paths.
_saved_cwd: str | None = None
Cancel = Callable[[], bool]

# Windows: leave the process outside Arelis's tree and job, like a manual start.
_DETACHED_PROCESS = 0x00000008
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


class _MmprojCancelledError(Exception):
    """First-run cancel. The unfinished picture file stays."""


def mmproj_for(model: Path) -> Path:
    """Q8 projector next to the model GGUF. Same directory, no second store."""
    return model.parent / MMPROJ_FILENAME


def _config_str(section: dict[str, Any], key: str, default: str = "") -> str:
    raw = section.get(key)
    if raw is None or isinstance(raw, bool):
        return default
    text = str(raw).strip()
    return text if text else default


def _config_override_tensors(lc: dict[str, Any]) -> list[str]:
    raw = lc.get("override_tensor")
    if raw is None or isinstance(raw, bool):
        return []
    if isinstance(raw, str):
        text = raw.strip()
        return [text] if text else []
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for item in raw:
            text = str(item or "").strip()
            if text:
                out.append(text)
        return out
    return []


def locate_mmproj(config: dict[str, Any], model: Path) -> Path:
    """Configured mmproj path, or the shipped Q8 projector beside the model."""
    lc = config.get("llamacpp") if isinstance(config, dict) else None
    explicit = _config_str(lc, "mmproj") if isinstance(lc, dict) else ""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_absolute():
            path = model.parent / path
        return path.resolve()
    return mmproj_for(model).resolve()


def _config_int(section: dict[str, Any], key: str, default: int) -> int:
    raw = section.get(key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value <= 0:
        return default
    return value


HEADROOM_KEY = "avatar_headroom"
HEADROOM_SPARE_CORES = 2
_LOAD_MODES = frozenset({"auto", "none", "mmap", "mlock", "mmap+mlock", "dio"})


def _config_load_mode(lc: dict[str, Any]) -> str | None:
    if "load_mode" not in lc:
        return None
    raw = lc.get("load_mode")
    if raw is False or raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    mode = str(raw).strip().lower()
    if mode in _LOAD_MODES:
        return mode
    log.warning("Ignoring unknown llamacpp.load_mode %r", raw)
    return None


def headroom_threads(physical: int | None = None) -> int:
    """llama-server threads that leave two physical cores for the GUI and her render thread.

    During generation llama-server keeps every core busy, so the GUI and render threads
    are scheduled late (Atria frametrace: frames over 33 ms went from 3% idle to 17-27%
    while generating, with only 4-12 ms of render work per frame).
    """
    if physical is None:
        physical = _physical_cores()
    return max(1, int(physical or 1) - HEADROOM_SPARE_CORES)


def _physical_cores() -> int:
    try:
        import psutil  # type: ignore

        count = psutil.cpu_count(logical=False)
    except ImportError:
        count = None
    if not count:
        logical = os.cpu_count() or 2
        count = max(1, logical // 2)
    return int(count)


def headroom_on(config: dict[str, Any] | None) -> bool:
    """``llamacpp.avatar_headroom``: on unless set to false."""
    lc = config.get("llamacpp") if isinstance(config, dict) else None
    return not (isinstance(lc, dict) and lc.get(HEADROOM_KEY) is False)


SLOT_SAVE_FILENAME = "chat.bin"
# Restore can wait this long. Save is capped separately so a stuck
# llama-server cannot stall the picture start for a full minute.
_SLOT_HTTP_TIMEOUT_S = 60.0
_SLOT_SAVE_TIMEOUT_S = 10.0
_SLOT_ID_TIMEOUT_S = 2.0
_saved_slot_id = 0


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
    return slot_save_dir() / SLOT_SAVE_FILENAME


def clear_slot_file() -> None:
    """Remove a leftover slot file. Failures are ignored."""
    path = slot_save_dir() / SLOT_SAVE_FILENAME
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
    clear_slot_file()
    started = time.monotonic()
    slot_id = _slot_id(
        base_url,
        timeout=min(_SLOT_ID_TIMEOUT_S, _SLOT_SAVE_TIMEOUT_S),
    )
    remaining = _SLOT_SAVE_TIMEOUT_S - (time.monotonic() - started)
    if remaining <= 0 or not _post_slot_action(
        base_url, slot_id, "save", timeout=remaining
    ):
        clear_slot_file()
        return False
    _saved_slot_id = slot_id
    return True


def restore_slot(base_url: str) -> bool:
    """Reload a saved chat KV cache. Always removes the file afterwards."""
    global _saved_slot_id
    path = slot_save_dir() / SLOT_SAVE_FILENAME
    if not path.is_file():
        return False
    slot_id = _saved_slot_id
    try:
        return _post_slot_action(base_url, slot_id, "restore")
    finally:
        clear_slot_file()
        _saved_slot_id = 0


def llama_server_args(

    *,
    binary: str,
    model: str,
    mmproj: str,
    template: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8080,
    config: dict[str, Any] | None = None,
) -> list[str]:
    """Argv for the 35B server. This is the only place those flags are built.

    ``--n-cpu-moe``, ``-c``, and ``-ub`` come from config when set. Same
    defaults for Q3 and Q4: 32, 32768, 512. Q3 setup pins catalog ubatch 2048.
    """
    lc = config.get("llamacpp") if isinstance(config, dict) else None
    if not isinstance(lc, dict):
        lc = {}
    ctx = _config_int(lc, "default_cap", 32768)
    n_cpu_moe = _config_int(lc, "n_cpu_moe", 32)
    ubatch = _config_int(lc, "ubatch", 512)
    raw_fa = lc.get("flash_attn")
    if raw_fa is True:
        flash_attn = "on"
    elif raw_fa is False or raw_fa is None:
        flash_attn = "off"
    else:
        flash_attn = str(raw_fa).strip().lower()
        if flash_attn not in {"on", "off", "auto"}:
            flash_attn = "off"
    cache_k = _config_str(lc, "cache_type_k", "f16")
    cache_v = _config_str(lc, "cache_type_v", "f16")
    args = [
        binary,
        "-m",
        model,
        "--mmproj",
        mmproj,
        "-ngl",
        "99",
        "-fa",
        flash_attn,
        "-c",
        str(ctx),
        "-np",
        "1",
        "--n-cpu-moe",
        str(n_cpu_moe),
        # 512 was measured on the target machine. 1024 used 11.88 GB
        # at peak, over the 11.2 GB memory budget.
        # Q3 was measured at -ub 2048: prompt 2.2x faster than 512,
        # same generation speed, lower VRAM (short prompt).
        "-ub",
        str(ubatch),
        "-b",
        "4096",
        "--cache-type-k",
        cache_k,
        "--cache-type-v",
        cache_v,
        "--image-max-tokens",
        "1024",
        "--jinja",
    ]
    for ot in _config_override_tensors(lc):
        args.extend(["-ot", ot])
    spec_type = _config_str(lc, "spec_type")
    if spec_type:
        args.extend(["--spec-type", spec_type])
    spec_n_max = _config_int(lc, "spec_draft_n_max", 0)
    if spec_n_max > 0:
        args.extend(["--spec-draft-n-max", str(spec_n_max)])
    moe_cache_mib = _config_int(lc, "moe_cache_mib", 0)
    if moe_cache_mib > 0:
        args.extend(["--moe-cache-mib", str(moe_cache_mib)])
    if template:
        # --jinja has to come first or llama-server ignores the file.
        args.extend(["--chat-template-file", template])
    if headroom_on(config):
        # _spawn also starts the server at below normal priority when --threads is set.
        args.extend(["--threads", str(headroom_threads())])
    load_mode = _config_load_mode(lc)
    if load_mode:
        args.extend(["--load-mode", load_mode])
    # Slot save/restore after a picture. Replayed commands are not rewritten.
    args.extend(["--slot-save-path", str(slot_save_dir())])
    args.extend(["--host", host, "--port", str(port)])
    return args


def launch_args_for(config: dict[str, Any] | None) -> list[str] | None:
    """Args for the configured 35B, or None when the weights are not on disk."""
    try:
        return _launch_args_for(config or {})
    except OSError as exc:
        log.warning("Could not build llama-server args: %s", exc)
        return None


def restore_args(config: dict[str, Any] | None) -> list[str] | None:
    """The command we stopped or started, unchanged. Built args only if none."""
    with _lock:
        saved = list(_saved_args) if _saved_args else None
    if saved:
        return saved
    return launch_args_for(config)


def restore_cwd() -> str | None:
    """Working folder of the server we stopped or last started, if known."""
    with _lock:
        return _saved_cwd


def remember_launch(args: list[str] | None, *, cwd: str | None = None) -> None:
    """Keep a command and working folder for the next restore."""
    _remember_args(args, cwd=cwd)


def _remember_args(args: list[str] | None, *, cwd: str | None = None) -> None:
    global _saved_args, _saved_cwd
    if not args:
        return
    _saved_args = list(args)
    _saved_cwd = str(cwd) if cwd else None


def _cmdline_for_pid(pid: int) -> list[str] | None:
    try:
        import psutil
    except ImportError:
        return None
    try:
        cmd = psutil.Process(int(pid)).cmdline()
    except Exception:
        # The process may already have exited; keep the last saved command.
        return None
    if not cmd:
        return None
    return [str(part) for part in cmd]


def _cwd_for_pid(pid: int) -> str | None:
    try:
        import psutil
    except ImportError:
        return None
    try:
        folder = psutil.Process(int(pid)).cwd()
    except Exception:
        # The process may already have exited; keep the last saved folder.
        return None
    if not folder:
        return None
    return str(folder)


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
    """``ok``, ``dead``, or ``down``. HTTP 500 fails again until a restart.

    Callers stop instead of posting the prompt again. The graphics-card
    line depends on the error object, not on this status alone.
    """
    try:
        code = int(status_code)
    except (TypeError, ValueError):
        return "down"
    if code == 500:
        return "dead"
    if 0 < code < 400:
        return "ok"
    return "down"


def ensure_server(
    base_url: str,
    args: list[str] | None,
    config: dict[str, Any] | None = None,
) -> None:
    """Start llama-server when the chat port is down.

    A listening port is not enough. ``/health`` stays ok after the graphics
    device is lost, so one generated token has to succeed before this
    returns. A compute failure raises, and does not start a second server.
    """
    if not args:
        return
    with _lock:
        if _health_ok(base_url):
            _require_decode(base_url, READY_TIMEOUT_S)
            return
        mmproj = _flag_value(args, "--mmproj")
        if mmproj:
            mmproj_path = Path(mmproj)
            if mmproj_path.name == MMPROJ_FILENAME or not mmproj_path.is_file():
                _ensure_mmproj(mmproj_path)
        global _proc
        if _proc is not None and _proc.poll() is None:
            proc = _proc
        else:
            proc = _spawn(args, cwd=_saved_cwd)
            _proc = proc
        if _wait_ready(base_url, proc, _HEALTH_WAIT_S):
            return
        # A hand-started server with relative paths dies if we replay it
        # from Arelis's folder. Try the built launch line once.
        if proc.poll() is not None:
            fallback = launch_args_for(config)
            if fallback and list(fallback) != list(args):
                log.warning(
                    "Saved llama-server command exited before it was ready; "
                    "trying the built launch line"
                )
                proc = _spawn(fallback, cwd=None)
                _proc = proc
                if _wait_ready(base_url, proc, _HEALTH_WAIT_S):
                    return
        raise RuntimeError(_SLOW)


def stop_server(base_url: str = "http://127.0.0.1:8080", *, timeout_s: float = 8.0) -> bool:
    """Stop llama-server so another GPU job can use the card.

    Stops the process Arelis started, then a leftover listener on that
    local port only. Launch arguments are not changed. Returns True if a
    process was stopped.
    """
    stopped = False
    with _lock:
        global _proc
        proc = _proc
        _proc = None
        if proc is not None and proc.poll() is None:
            remembered = _cmdline_for_pid(int(proc.pid))
            folder = _cwd_for_pid(int(proc.pid))
            if remembered:
                _remember_args(remembered, cwd=folder)
            log.info("Stopping llama-server (pid=%s) to free the GPU", proc.pid)
            stopped = _terminate_proc(proc, timeout_s=timeout_s) or stopped
    host, port = _listen(base_url)
    if host not in {"127.0.0.1", "localhost", "::1"}:
        return stopped
    if not _health_ok(base_url):
        return stopped
    return _kill_local_port(port) or stopped


def start_server_nowait(base_url: str, args: list[str] | None) -> None:
    """Spawn llama-server if the chat port is down. Do not wait for ready.

    Used when the app is quitting and must not leave chat dead, but also
    must not block on a full model load.
    """
    if not args:
        return
    with _lock:
        if _health_ok(base_url):
            return
        global _proc
        if _proc is not None and _proc.poll() is None:
            return
        _proc = _spawn(args, cwd=_saved_cwd)


def _terminate_proc(proc: subprocess.Popen[bytes], *, timeout_s: float) -> bool:
    try:
        proc.terminate()
        try:
            proc.wait(timeout=max(1.0, float(timeout_s)))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
    except Exception:
        log.warning(
            "Could not stop llama-server pid %s",
            getattr(proc, "pid", "?"),
            exc_info=True,
        )
        return False
    return True


def _kill_local_port(port: int) -> bool:
    """Terminate listeners on a loopback port."""
    if port <= 0 or port > 65535:
        return False
    pids = _pids_on_port(port)
    if not pids:
        return False
    self_pid = os.getpid()
    killed = False
    for pid in pids:
        if pid <= 0 or pid == self_pid:
            continue
        remembered = _cmdline_for_pid(int(pid))
        folder = _cwd_for_pid(int(pid))
        if remembered:
            _remember_args(remembered, cwd=folder)
        log.info("Stopping leftover llama-server listener pid=%s port=%s", pid, port)
        if _terminate_pid(pid):
            killed = True
    return killed


def _pids_on_port(port: int) -> list[int]:
    try:
        import psutil
    except ImportError:
        return []
    pids: list[int] = []
    try:
        for conn in psutil.net_connections(kind="tcp"):
            laddr = getattr(conn, "laddr", None)
            if laddr is None:
                continue
            if int(getattr(laddr, "port", 0) or 0) != int(port):
                continue
            status = str(getattr(conn, "status", "") or "").upper()
            if status not in {"LISTEN", "NONE"}:
                continue
            pid = getattr(conn, "pid", None)
            if pid:
                pids.append(int(pid))
    except Exception:
        log.warning("Could not list listeners on port %s", port, exc_info=True)
        return []
    return pids


def _terminate_pid(pid: int) -> bool:
    try:
        import psutil

        proc = psutil.Process(pid)
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except psutil.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        return True
    except Exception:
        log.warning("Could not stop pid %s", pid, exc_info=True)
        return False


def _launch_args_for(config: dict[str, Any]) -> list[str] | None:
    model = locate_model_gguf(config)
    if model is None:
        return None
    model = model.resolve()
    template_path = locate_template(config, model)
    lc = config.get("llamacpp") or {}
    host, port = _listen(str(lc.get("base_url") or "http://127.0.0.1:8080"))
    return llama_server_args(
        binary=_binary(config),
        model=str(model),
        mmproj=str(locate_mmproj(config, model)),
        template=str(template_path.resolve()) if template_path else None,
        host=host,
        port=port,
        config=config,
    )


def locate_model_gguf(config: dict[str, Any]) -> Path | None:
    """The UD-Q4_K_M file, from config or the same folders other weights use.

    A bare file name is looked up beside the other weights. A relative path
    is resolved from the data directory, not from the process working
    directory, so a Start-menu launch and a shell launch find the same file.
    A full path that is not on disk stays missing: no server, no exception.
    """
    lc = config.get("llamacpp") or {}
    explicit = str(lc.get("model") or "").strip()
    if not explicit:
        return _find_weight(MODEL_FILENAME)
    path = Path(explicit).expanduser()
    if path.is_file():
        return path
    if path.is_absolute():
        return None
    found = _find_relative(path)
    if found is not None:
        return found
    if path.parent == Path("."):
        return _find_weight(path.name)
    return None


def _model_roots() -> list[Path]:
    """Folders that hold a bare GGUF name. The installed profile is included.

    A checkout, or a fresh data dir, does not own the weights the installed
    copy already has. Voice files already fall back there. The 35B does too.
    """
    from arelis.paths import models_dir, published_data_dir

    roots = [models_dir()]
    published = published_data_dir()
    if published is not None:
        extra = published / "models"
        if extra not in roots:
            roots.append(extra)
    return roots


def _find_weight(name: str) -> Path | None:
    """One file name in the model folder, its llm subfolder, or the cache."""
    for folder in _model_roots():
        for candidate in (folder / name, folder / "llm" / name):
            if candidate.is_file():
                return candidate
    for root in _cache_roots():
        found = _find_named(root, name)
        if found is not None:
            return found
    return None


def _find_relative(path: Path) -> Path | None:
    """A relative model path, from the data dir rather than the working dir."""
    from arelis.paths import published_data_dir, user_data_dir

    bases = [user_data_dir()]
    published = published_data_dir()
    if published is not None:
        bases.append(published)
    for base in bases:
        candidate = base / path
        if candidate.is_file():
            return candidate
    parts = path.parts
    if len(parts) > 1 and parts[0] == "models":
        return _find_weight(str(Path(*parts[1:])))
    return None


def mmproj_beside_running_server(config: dict[str, Any]) -> bool:
    """Picture file next to the GGUF a live llama-server already loaded.

    ``ensure_server`` leaves a healthy port alone. A fresh profile with no
    model path still talks to that process. ``/props`` names the GGUF it
    loaded (``model_path``, the same ``-m`` the launcher would pass). Vision
    is on only when the Q8 file sits next to that GGUF. A missing file stays
    off, including when ``modalities.vision`` is true.
    """
    lc = config.get("llamacpp") or {}
    explicit = str(lc.get("model") or "").strip()
    if explicit and Path(explicit).expanduser().is_absolute():
        return False
    base = str(lc.get("base_url") or "").strip()
    if not base:
        return False
    url = base.rstrip("/") + "/props"
    try:
        response = httpx.get(url, timeout=0.4, follow_redirects=False)
    except httpx.HTTPError:
        return False
    if response.status_code >= 400:
        return False
    try:
        payload = response.json()
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    raw = str(payload.get("model_path") or "").strip()
    if not raw:
        return False
    model = Path(raw).expanduser()
    if not model.is_file():
        return False
    return mmproj_for(model).is_file()


def locate_template(config: dict[str, Any], model: Path) -> Path | None:
    """Patched jinja beside the weights, or the path already set in config."""
    lc = config.get("llamacpp") or {}
    raw = lc.get("template")
    if raw is False:
        return None
    explicit = str(raw or "").strip()
    if explicit.lower() in {"none", "off"}:
        return None
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path
    sibling = model.parent / TEMPLATE_FILENAME
    if sibling.is_file():
        return sibling
    return None


def _binary(config: dict[str, Any]) -> str:
    lc = config.get("llamacpp") or {}
    explicit = str(lc.get("binary") or "").strip()
    if explicit:
        return explicit
    found = shutil.which("llama-server")
    return found or "llama-server"


def _listen(base_url: str) -> tuple[str, int]:
    parsed = urlparse((base_url or "").strip() or "http://127.0.0.1:8080")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8080
    return host, port


def _cache_roots() -> list[Path]:
    roots: list[Path] = []
    env = os.environ.get("LLAMA_CACHE", "").strip()
    if env:
        roots.append(Path(env).expanduser())
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        roots.append(Path(local) / "llama.cpp")
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        roots.append(Path(xdg).expanduser() / "llama.cpp")
    else:
        roots.append(Path.home() / ".cache" / "llama.cpp")
    return roots


def _find_named(root: Path, name: str, max_depth: int = _CACHE_DEPTH) -> Path | None:
    if not root.is_dir():
        return None
    base = root.resolve()
    for dirpath, dirnames, filenames in os.walk(base):
        depth = len(Path(dirpath).relative_to(base).parts)
        if depth >= max_depth:
            dirnames[:] = []
        if name in filenames:
            return Path(dirpath) / name
    return None


def _flag_value(args: list[str], flag: str) -> str | None:
    try:
        index = args.index(flag)
    except ValueError:
        return None
    if index + 1 >= len(args):
        return None
    return args[index + 1]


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


def _wait_ready(base_url: str, proc: subprocess.Popen[bytes], timeout_s: float) -> bool:
    """Wait until the new process can decode one token.

    A compute failure is raised immediately. Polling ``/health`` only tells
    us the process has finished loading.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        if _health_ok(base_url):
            left = max(0.1, deadline - time.monotonic())
            state = _token_state(base_url, min(READY_TIMEOUT_S, left))
            if state == "ok":
                return True
        time.sleep(0.5)
    return False


def _log_path() -> Path | None:
    try:
        from arelis.paths import ensure, logs_dir

        return ensure(logs_dir()) / "llama-server.log"
    except OSError:
        return None


def _spawn(args: list[str], *, cwd: str | None = None) -> subprocess.Popen[bytes]:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.STDOUT,
    }
    if cwd:
        kwargs["cwd"] = cwd
    handle = None
    log_path = _log_path()
    if log_path is not None:
        handle = log_path.open("ab")
        kwargs["stdout"] = handle
    breakaway = False
    if sys.platform == "win32":
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        flags = no_window | new_group | _DETACHED_PROCESS | _CREATE_BREAKAWAY_FROM_JOB
        if "--threads" in args:  # only llama_server_args with avatar headroom on adds it
            flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        kwargs["creationflags"] = flags
        breakaway = True
    else:
        kwargs["start_new_session"] = True
    _remember_args(args, cwd=cwd)
    log.info("Starting llama-server")
    try:
        try:
            return subprocess.Popen(args, **kwargs)
        except FileNotFoundError as exc:
            raise RuntimeError(_MISSING_BINARY) from exc
        except OSError:
            flags = int(kwargs.get("creationflags") or 0)
            if not breakaway or not (flags & _CREATE_BREAKAWAY_FROM_JOB):
                raise
            kwargs["creationflags"] = flags & ~_CREATE_BREAKAWAY_FROM_JOB
            log.warning(
                "llama-server could not break away from the job; "
                "starting without that flag"
            )
            try:
                return subprocess.Popen(args, **kwargs)
            except FileNotFoundError as exc:
                raise RuntimeError(_MISSING_BINARY) from exc
    finally:
        if handle is not None:
            handle.close()


def _ensure_mmproj(dest: Path, cancelled: Cancel | None = None) -> None:
    try:
        _download_mmproj(dest, cancelled=cancelled)
    except _MmprojCancelledError as exc:
        raise RuntimeError(
            "The download was stopped. The unfinished file is still here, "
            "so the next try can continue."
        ) from exc


def _download_mmproj(dest: Path, cancelled: Cancel | None = None) -> None:
    if dest.is_file() and _sha256(dest, cancelled=cancelled) == MMPROJ_SHA256:
        return
    dest.unlink(missing_ok=True)
    _require_space(dest.parent, MMPROJ_BYTES + 64 * 1024 * 1024)
    partial = dest.with_name(dest.name + ".partial")
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_byte_at = time.monotonic()
    timeout = httpx.Timeout(
        connect=_CONNECT_TIMEOUT_S,
        read=_READ_TIMEOUT_S,
        write=15.0,
        pool=15.0,
    )
    restarted_from_416 = False
    try:
        while True:
            if cancelled is not None and cancelled():
                raise _MmprojCancelledError()
            if time.monotonic() - last_byte_at >= _STALL_LIMIT_S:
                raise RuntimeError(_LATER)
            have = partial.stat().st_size if partial.is_file() else 0
            if have < 0:
                have = 0
            headers = {"User-Agent": f"arelis/{__version__}"}
            if have:
                headers["Range"] = f"bytes={have}-"
            try:
                with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                    with client.stream("GET", MMPROJ_URL, headers=headers) as response:
                        if (
                            response.status_code == 416
                            and have
                            and not restarted_from_416
                        ):
                            partial.unlink(missing_ok=True)
                            restarted_from_416 = True
                            continue
                        response.raise_for_status()
                        if have and response.status_code == 200:
                            have = 0
                        last_byte_at = _stream_into(
                            response,
                            partial,
                            have=have,
                            cancelled=cancelled,
                            last_byte_at=last_byte_at,
                        )
            except httpx.TimeoutException:
                if cancelled is not None and cancelled():
                    raise _MmprojCancelledError() from None
                continue
            break
    except RuntimeError:
        raise
    except httpx.TransportError as exc:
        raise RuntimeError(_OFFLINE) from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(_LATER) from exc
    if _sha256(partial, cancelled=cancelled) != MMPROJ_SHA256:
        partial.unlink(missing_ok=True)
        raise RuntimeError(_MISMATCH)
    partial.replace(dest)


def _stream_into(
    response: httpx.Response,
    dest: Path,
    *,
    have: int = 0,
    cancelled: Cancel | None = None,
    last_byte_at: float = 0.0,
) -> float:
    total = have
    mode = "ab" if have else "wb"
    chunks = response.iter_bytes(_READ)
    with dest.open(mode) as handle:
        if have == 0:
            handle.truncate(0)
        while True:
            if cancelled is not None and cancelled():
                raise _MmprojCancelledError()
            try:
                chunk = next(chunks)
            except StopIteration:
                break
            total += len(chunk)
            if total > MMPROJ_BYTES:
                raise RuntimeError(_LATER)
            handle.write(chunk)
            last_byte_at = time.monotonic()
    if total != MMPROJ_BYTES:
        raise RuntimeError(_MISMATCH)
    return last_byte_at


def _sha256(path: Path, cancelled: Cancel | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            if cancelled is not None and cancelled():
                raise _MmprojCancelledError()
            digest.update(chunk)
    return digest.hexdigest()


def _require_space(folder: Path, need: int) -> None:
    probe = folder
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            break
        probe = parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError as exc:
        raise RuntimeError(_DISK) from exc
    if free < need:
        raise RuntimeError(_DISK)
