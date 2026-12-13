"""Launch line and process lifecycle for the 35B llama-server.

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

import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import httpx

from arelis.llm.llama_launch_args import (
    _CACHE_DEPTH,
    _LOAD_MODES,
    HEADROOM_KEY,
    HEADROOM_SPARE_CORES,
    MMPROJ_FILENAME,
    MODEL_FILENAME,
    TEMPLATE_FILENAME,
    _binary,
    _cache_roots,
    _config_int,
    _config_load_mode,
    _config_override_tensors,
    _config_str,
    _find_named,
    _find_relative,
    _find_weight,
    _flag_value,
    _launch_args_for,
    _listen,
    _model_roots,
    _physical_cores,
    headroom_on,
    headroom_threads,
    launch_args_for,
    llama_server_args,
    locate_mmproj,
    locate_model_gguf,
    locate_template,
    mmproj_beside_running_server,
    mmproj_for,
)
from arelis.llm.llama_launch_mmproj import (
    _CHUNK,
    _CONNECT_TIMEOUT_S,
    _DISK,
    _LATER,
    _MISMATCH,
    _OFFLINE,
    _READ,
    _READ_TIMEOUT_S,
    _STALL_LIMIT_S,
    MMPROJ_BYTES,
    MMPROJ_SHA256,
    MMPROJ_URL,
    Cancel,
    _download_mmproj,
    _ensure_mmproj,
    _MmprojCancelledError,
    _require_space,
    _sha256,
    _stream_into,
)
from arelis.llm.llama_launch_slots import (
    _NO_TOKEN,
    _SLOT_HTTP_TIMEOUT_S,
    _SLOT_ID_TIMEOUT_S,
    _SLOT_SAVE_TIMEOUT_S,
    READY_TIMEOUT_S,
    SLOT_SAVE_FILENAME,
    _health_ok,
    _json_body,
    _post_slot_action,
    _require_decode,
    _slot_id,
    _token_state,
    _wait_ready,
    clear_slot_file,
    decode_probe_state,
    one_token_payload,
    restore_slot,
    save_slot,
    slot_save_dir,
    slot_save_file,
)

__all__ = [
    "HEADROOM_KEY",
    "HEADROOM_SPARE_CORES",
    "MMPROJ_BYTES",
    "MMPROJ_FILENAME",
    "MMPROJ_SHA256",
    "MMPROJ_URL",
    "MODEL_FILENAME",
    "READY_TIMEOUT_S",
    "SLOT_SAVE_FILENAME",
    "TEMPLATE_FILENAME",
    "_CACHE_DEPTH",
    "_CHUNK",
    "_CONNECT_TIMEOUT_S",
    "_DISK",
    "_LATER",
    "_LOAD_MODES",
    "_MISMATCH",
    "_NO_TOKEN",
    "_OFFLINE",
    "_READ",
    "_READ_TIMEOUT_S",
    "_SLOT_HTTP_TIMEOUT_S",
    "_SLOT_ID_TIMEOUT_S",
    "_SLOT_SAVE_TIMEOUT_S",
    "_STALL_LIMIT_S",
    "Cancel",
    "_MmprojCancelledError",
    "_binary",
    "_cache_roots",
    "_config_int",
    "_config_load_mode",
    "_config_override_tensors",
    "_config_str",
    "_download_mmproj",
    "_ensure_mmproj",
    "_find_named",
    "_find_relative",
    "_find_weight",
    "_flag_value",
    "_health_ok",
    "_json_body",
    "_launch_args_for",
    "_listen",
    "_model_roots",
    "_physical_cores",
    "_post_slot_action",
    "_require_decode",
    "_require_space",
    "_sha256",
    "_slot_id",
    "_stream_into",
    "_token_state",
    "_wait_ready",
    "clear_slot_file",
    "decode_probe_state",
    "ensure_server",
    "headroom_on",
    "headroom_threads",
    "httpx",
    "launch_args_for",
    "llama_server_args",
    "locate_mmproj",
    "locate_model_gguf",
    "locate_template",
    "mmproj_beside_running_server",
    "mmproj_for",
    "one_token_payload",
    "remember_launch",
    "restore_args",
    "restore_cwd",
    "restore_slot",
    "save_slot",
    "slot_save_dir",
    "slot_save_file",
    "start_server_nowait",
    "stop_server",
]

log = logging.getLogger(__name__)

_HEALTH_WAIT_S = 180.0
_MISSING_BINARY = "llama-server was not found, so the 35B did not start."
_SLOW = "The 35B server did not finish starting. Try again in a little while."

_lock = threading.Lock()
_proc: subprocess.Popen[bytes] | None = None
# Command line of the server we stopped or last started. Restore uses this
# exact list so a restart does not add flags the original launch did not have.
_saved_args: list[str] | None = None
# Working folder of that process. A hand-started server may use relative paths.
_saved_cwd: str | None = None

# Windows: leave the process outside Arelis's tree and job, like a manual start.
_DETACHED_PROCESS = 0x00000008
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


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


def stop_server(
    base_url: str = "http://127.0.0.1:8080", *, timeout_s: float = 8.0
) -> bool:
    """Stop llama-server so another GPU job can use the card."""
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
    """Spawn llama-server if the chat port is down. Do not wait for ready."""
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
