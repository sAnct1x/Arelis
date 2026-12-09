"""Short scientific Python, in a child process.

The pocket calculator is one expression. This tool runs a short cell:
assignments, prints, math, sympy, numpy. It is not a general interpreter.
os and subprocess stay out. Relative writes go to the per-turn work folder.

The cell used to run in this process, on a thread. A tracer stopped a
Python loop, and a C call that held the GIL froze the whole app, because
the thread could not be killed. The cell now runs under ``python -I -B``
with a hard kill. The 10 second limit starts after numpy and sympy have
imported. On Windows that import is a new interpreter and can take longer
than it does here, so a hung import is killed on its own budget instead of
being counted against the cell, and instead of waiting forever.

The AST checks live in the child. Name rules still refuse the obvious
spellings. Process launchers are stubbed. The cell cwd is this turn's
work folder, so relative saves land where plot and analyze look first.
Matplotlib stays on the Agg backend.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from arelis.core.cell_work import cell_work_dir
from arelis.tools.arg_error import arg_error
from arelis.tools.base import ToolResult
from arelis.tools.child_proc import _close_job, _spawn, child_env
from arelis.tools.run_script import _kill_tree

_MAX_CHARS = 8_000
_TIMEOUT_S = 10.0
# The child enforces the 10s tracer. This extra second lets that tracer
# report a clean timeout before the parent kills a Python loop.
_WORK_GRACE_S = 1.0
# A cold Windows interpreter spends this on numpy and sympy before the cell
# runs a line. The work limit stays 10s. This cap only stops a child that
# never finishes importing.
_IMPORT_BUDGET_S = 30.0
# Windows job cap. The data cell keeps its own 2 GB limit.
_MEMORY_BYTES = 1024 * 1024 * 1024
_TIMEOUT_OUTPUT = "The Python cell timed out (10s). I will not guess the result."
_MEMORY_OUTPUT = "That used too much memory, so I stopped it."
# Windows job kill codes. Same set the data cell treats as out of memory.
_MEMORY_CODES = {
    0xC0000017,
    0xC000009A,
    0xC000012D,
    -1073741801,
    -1073741670,
    -1073741515,
}
_RUNNER = Path(__file__).with_name("python_cell_runner.py")


def _workspace_payload(workspace: Any) -> list[dict[str, Any]]:
    """Absolute workspace roots the cell may read.

    A writable root also gets a results folder so a science_io cell can
    write there by absolute path. Relative writes use the work folder.
    Session external_read grants are appended strictly read-only.
    """
    payload: list[dict[str, Any]] = []
    seen: set[Path] = set()
    roots = getattr(workspace, "roots", None)
    if roots:
        for entry in roots:
            raw = getattr(entry, "path", None)
            if raw is None:
                continue
            try:
                path = Path(raw).resolve()
            except OSError:
                continue
            writable = not bool(getattr(entry, "read_only", False))
            if writable:
                try:
                    (path / "results").mkdir(parents=True, exist_ok=True)
                except OSError:
                    writable = False
            seen.add(path)
            payload.append({"path": str(path), "write": writable})
    external_reads = getattr(workspace, "_external_reads", None) or ()
    for raw in external_reads:
        try:
            path = Path(raw).resolve()
        except OSError:
            continue
        if path in seen:
            continue
        seen.add(path)
        payload.append({"path": str(path), "write": False})
    return payload


def _cell_work_dir() -> str:
    """Per-turn ``outputs/work/<id>/``. plot/analyze read this first, then #327."""
    try:
        return str(cell_work_dir().resolve())
    except OSError:
        return ""


class PythonTool:
    name = "python"
    # Subclasses that skip __init__ keep an empty list. No workspace, no writes.
    # science_io stays off unless the caller or the registry turns it on.
    _workspace: Any = None
    _root_payload: list[dict[str, Any]] = []
    _science_io: bool = False

    def __init__(self, workspace: Any = None, *, science_io: bool = False) -> None:
        self._workspace = workspace
        self._root_payload = _workspace_payload(workspace)
        self._science_io = bool(science_io)
    description = (
        "Run a short Python cell for numerics, kinematics, linear algebra, or "
        "a multi-step derivation. math is preloaded (sin, cos, radians, sqrt, "
        "pi). sympy is `sp`, numpy is `np` when installed. Assignments and "
        "print() work; the last expression is shown. Do not import os, "
        "subprocess, or open files. sympify/lambdify/parse_expr are refused"
        "build expressions from sp.Symbol, not from strings. Timeout 10s. "
        "Use calculator for a single "
        "arithmetic expression; use cas for one symbolic integrate/diff/solve; "
        "use this when you need a script (projectile range, quadratic time of "
        "flight, systems of equations). matplotlib.pyplot is allowed; "
        "plt.savefig('name.png') saves a chart into the work folder and "
        "displays it in chat. For network access, editing files outside the "
        "work folder, or packages not in this cell (urllib, PIL, astropy, "
        "h5py), use run_script(code=...) instead."
    )
    risk = "read"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": (
                    "Python source. Example: g=9.81; v=5; th=radians(45); "
                    "then print the range."
                ),
            },
            "source": {
                "type": "string",
                "description": "Alias for code.",
            },
            "script": {
                "type": "string",
                "description": "Alias for code.",
            },
        },
        "required": ["code"],
    }

    async def run(self, **kwargs: Any) -> ToolResult:
        raw = str(
            kwargs.get("code")
            or kwargs.get("source")
            or kwargs.get("script")
            or kwargs.get("expression")
            or ""
        ).strip()
        code = _strip_code_fences(raw)
        if not code:
            return ToolResult(
                ok=False,
                output="Missing code. Pass a Python snippet in `code`.",
            )
        if len(code) > _MAX_CHARS:
            return ToolResult(
                ok=False,
                output=f"Code is longer than {_MAX_CHARS} characters.",
            )
        roots = (
            _workspace_payload(self._workspace)
            if self._workspace is not None
            else self._root_payload
        )
        return await _run_in_child(code, roots, self._science_io)


def _strip_code_fences(raw: str) -> str:
    """Unwrap an outer markdown ```python ... ``` fence if the model emitted one."""
    text = raw.strip()
    if not text.startswith("```"):
        return text
    first_nl = text.find("\n")
    if first_nl < 0:
        return text
    header = text[3:first_nl].strip().lower()
    if header and header not in {"python", "py", "python3"}:
        return text
    rest = text[first_nl + 1 :]
    if rest.rstrip().endswith("```"):
        end_idx = rest.rfind("```")
        return rest[:end_idx].strip()
    return text


async def _run_in_child(
    code: str, roots: list[dict[str, Any]], science_io: bool
) -> ToolResult:
    """Run the cell off the event loop, and do not leave that thread behind."""
    loop = asyncio.get_running_loop()
    done = asyncio.Event()
    box: dict[str, ToolResult] = {}

    def _target() -> None:
        try:
            box["result"] = _run_in_child_sync(code, roots, science_io)
        except Exception as exc:
            box["result"] = arg_error(exc)
        finally:
            loop.call_soon_threadsafe(done.set)

    worker = threading.Thread(target=_target, name="arelis-python-cell", daemon=True)
    worker.start()
    await done.wait()
    worker.join(timeout=2)
    return box.get("result") or ToolResult(
        ok=False, output="Python failed: the cell stopped."
    )


def _run_in_child_sync(
    code: str, roots: list[dict[str, Any]], science_io: bool
) -> ToolResult:
    scratch = Path(tempfile.mkdtemp(prefix="arelis-py-"))
    work_dir = _cell_work_dir()
    cwd = Path(work_dir) if work_dir else scratch
    # Stamp taken when this cell starts, not when the turn starts.
    # A later cell that leaves the png alone must not show it again.
    before_pngs = _png_stamps(cwd) if work_dir else {}
    env = child_env(
        {
            "TEMP": str(scratch),
            "TMP": str(scratch),
            "TMPDIR": str(scratch),
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "MPLBACKEND": "Agg",
            # Agg ships DejaVu. Without this, macOS matplotlib spawns
            # system_profiler to list fonts, and every cell has a new cache,
            # so the scan runs again. A test that imports matplotlib a few
            # times then sits past pytest's 90s limit. The timeout thread
            # calls os._exit(1) in the xdist worker: no signal, no
            # traceback, and the cell process is still alive.
            "MPL_IGNORE_SYSTEM_FONTS": "1",
        }
    )
    proc: subprocess.Popen[str] | None = None
    job: int | None = None
    threads: list[threading.Thread] = []
    killed = False
    lines: list[str] = []
    errors: list[str] = []
    try:
        proc, job = _spawn(
            sys.executable,
            cwd,
            env,
            runner=_RUNNER,
            memory_bytes=_MEMORY_BYTES,
            extra_args=("-u",),
        )
        if proc is None or proc.stdin is None or proc.stdout is None or proc.stderr is None:
            return ToolResult(ok=False, output="Python failed: the cell could not start.")
        ready, lines, errors, threads = _attach_readers(proc)
        try:
            proc.stdin.write(
                json.dumps(
                    {
                        "code": code,
                        "roots": roots,
                        "science_io": science_io,
                        "work": work_dir,
                    }
                )
            )
            proc.stdin.close()
        except Exception:
            # The child already exited, so the pipe is gone. The caller is told.
            killed = True
            _kill_tree(proc)
            return ToolResult(ok=False, output="Python failed: the cell could not start.")
        # communicate() would flush a closed stdin and raise. Drop the handle.
        proc.stdin = None
        if not ready.wait(_IMPORT_BUDGET_S):
            killed = True
            _kill_tree(proc)
            _finish_io(proc, threads)
            threads = []
            return _startup_failure(errors)
        deadline = time.monotonic() + _TIMEOUT_S + _WORK_GRACE_S
        while proc.poll() is None:
            if time.monotonic() >= deadline:
                killed = True
                _kill_tree(proc)
                break
            time.sleep(0.05)
        _finish_io(proc, threads)
        threads = []
        if proc.poll() is None:
            # A child that already printed its result can still be flushing
            # savefig during shutdown. Reap it, then look for the png.
            _kill_tree(proc)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        new_pngs = _changed_png_charts(cwd, before_pngs) if work_dir else []
        payload = _parse_result("".join(lines))
        if payload is not None:
            return _tool_result(code, payload, new_pngs)
        if _memory_death(proc):
            return arg_error(
                output=_MEMORY_OUTPUT,
                error_type="MemoryError",
                extra={"exc_message": _MEMORY_OUTPUT},
            )
        if killed:
            return arg_error(
                output=_TIMEOUT_OUTPUT,
                error_type="TimeoutError",
                extra={"exc_message": _TIMEOUT_OUTPUT},
            )
        return _startup_failure(errors)
    finally:
        if proc is not None and proc.poll() is None:
            _kill_tree(proc)
        if proc is not None and threads:
            _finish_io(proc, threads)
        _close_job(job)
        shutil.rmtree(scratch, ignore_errors=True)


def _attach_readers(
    proc: subprocess.Popen[str],
) -> tuple[threading.Event, list[str], list[str], list[threading.Thread]]:
    """Read both pipes on their own threads so a full stderr cannot stall the child.

    ``_drain`` uses communicate(), which would fight these readers. The
    Python cell waits on the threads instead.
    """
    ready = threading.Event()
    lines: list[str] = []
    errors: list[str] = []

    def _read_out() -> None:
        try:
            if proc.stdout is None:
                return
            for line in proc.stdout:
                lines.append(line)
                if line.startswith("ARELIS_PY_READY"):
                    ready.set()
        finally:
            ready.set()

    def _read_err() -> None:
        try:
            if proc.stderr is None:
                return
            errors.append(proc.stderr.read())
        except Exception:
            # The pipe closed because the child died. Empty stderr is the report.
            errors.append("")

    threads = [
        threading.Thread(target=_read_out, name="arelis-python-cell-out", daemon=True),
        threading.Thread(target=_read_err, name="arelis-python-cell-err", daemon=True),
    ]
    for thread in threads:
        thread.start()
    return ready, lines, errors, threads


def _finish_io(proc: subprocess.Popen[str], threads: list[threading.Thread]) -> None:
    deadline = time.monotonic() + 2.0
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    for stream in (proc.stdout, proc.stderr):
        if stream is None:
            continue
        try:
            stream.close()
        except Exception:
            # The reader thread may have closed this pipe already.
            pass
    for thread in threads:
        thread.join(timeout=2)


def _memory_death(proc: subprocess.Popen[str]) -> bool:
    code = proc.returncode
    if code is None:
        return False
    return code in _MEMORY_CODES or (code & 0xFFFFFFFF) in _MEMORY_CODES


def _parse_result(text: str) -> dict[str, Any] | None:
    for line in text.splitlines():
        if not line.startswith("ARELIS_PY_RESULT "):
            continue
        try:
            parsed = json.loads(line[len("ARELIS_PY_RESULT ") :])
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _error_type(payload: dict[str, Any]) -> str | None:
    """The exception class on a bad_args payload. The message is not read."""
    if payload.get("status") != "bad_args":
        return None
    exc_type = payload.get("error_type")
    if isinstance(exc_type, str) and exc_type.isidentifier() and len(exc_type) <= 64:
        return exc_type
    return None


def _png_stamps(folder: Path) -> dict[str, tuple[int, int]]:
    """Resolved png path to (mtime_ns, size) for files directly in ``folder``."""
    found: dict[str, tuple[int, int]] = {}
    if not folder.is_dir():
        return found
    try:
        entries = list(folder.iterdir())
    except OSError:
        return found
    for path in entries:
        try:
            if not path.is_file() or path.suffix.lower() != ".png":
                continue
            stat = path.stat()
            found[str(path.resolve())] = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            continue
    return found


def _changed_png_charts(
    folder: Path, before: dict[str, tuple[int, int]]
) -> list[dict[str, str]]:
    """Pngs this cell added or rewrote. An untouched png stays put."""
    charts: list[dict[str, str]] = []
    for text, stamp in sorted(_png_stamps(folder).items()):
        if before.get(text) == stamp:
            continue
        hit = Path(text)
        charts.append({"name": hit.name, "abs_path": str(hit)})
    return charts


def _figure_data(charts: list[dict[str, str]]) -> dict[str, Any]:
    """Same abs_path keys plot uses so FILE_READY can show the cell figure."""
    if not charts:
        return {}
    first = charts[0]
    return {
        "path": first["name"],
        "abs_path": first["abs_path"],
        "format": Path(first["name"]).suffix.lower().lstrip("."),
        "title": Path(first["name"]).stem,
        "charts": charts,
    }


def _tool_result(
    code: str,
    payload: dict[str, Any],
    new_pngs: list[dict[str, str]] | None = None,
) -> ToolResult:
    if payload.get("ok"):
        text = str(payload.get("output") or "")
        data: dict[str, Any] = {"code": code, "result": text}
        # Only a png this cell added or rewrote. The child also lists older
        # files in the same folder, and attaching those shows the chart again.
        shown = _figure_data(new_pngs or [])
        if shown:
            data.update(shown)
        return ToolResult(ok=True, output=text, data=data)
    kind = str(payload.get("kind") or "")
    message = str(payload.get("message") or "")
    error_type = _error_type(payload)
    extra: dict[str, Any] = {}
    if kind == "timeout":
        output = _TIMEOUT_OUTPUT
        extra["exc_message"] = _TIMEOUT_OUTPUT
    elif kind == "refused":
        # Copied from the child payload. The message text is not inspected.
        next_tool = payload.get("next_tool")
        if isinstance(next_tool, str) and next_tool:
            extra["next_tool"] = next_tool
        refusal = payload.get("refusal")
        if isinstance(refusal, str) and refusal:
            extra["refusal"] = refusal
        output = f"Python refused: {message}"
        if message.strip():
            extra["exc_message"] = message.strip()
    else:
        output = message or "the cell stopped."
    short = payload.get("exc_message")
    if isinstance(short, str) and short.strip():
        extra["exc_message"] = short.strip()
    if error_type:
        return arg_error(output=output, error_type=error_type, extra=extra or None)
    return ToolResult(ok=False, output=output, data=extra)


def _startup_failure(errors: list[str]) -> ToolResult:
    text = "\n".join(part.strip() for part in errors if part and part.strip())
    line = ""
    for item in reversed(text.splitlines()):
        if item.strip():
            line = item.strip()
            break
    if line:
        return ToolResult(ok=False, output=f"Python failed: {line[:300]}")
    return ToolResult(ok=False, output="Python failed: the cell could not start.")
