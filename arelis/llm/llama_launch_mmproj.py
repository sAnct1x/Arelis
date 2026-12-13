"""One-time resumable download and verification for the Q8 mmproj projector."""

from __future__ import annotations

import hashlib
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from arelis import __version__
from arelis.llm.llama_launch_args import MMPROJ_FILENAME

# ggml-org LFS oid. Same repo that published this Q8 projector.
MMPROJ_SHA256 = "904cbf8c8e876220066ab3bf676c7efa40f3da372276fdaf8b01d2fb2a37a51d"
MMPROJ_BYTES = 614_194_304
MMPROJ_URL = (
    "https://huggingface.co/ggml-org/Qwen3.6-35B-A3B-GGUF/resolve/main/"
    + MMPROJ_FILENAME
)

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

_READ_TIMEOUT_S = 1.0
_CONNECT_TIMEOUT_S = 5.0
_STALL_LIMIT_S = 90.0
_READ = 64 * 1024
_CHUNK = 1024 * 1024

Cancel = Callable[[], bool]


class _MmprojCancelledError(Exception):
    """First-run cancel. The unfinished picture file stays."""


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
