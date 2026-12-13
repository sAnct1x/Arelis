"""Child process for the Python cell.

Run this file by path (`python -I -B -u python_cell_runner.py`). It must not
import arelis. The parent sends the source on stdin after this process has
imported the numerics libraries and printed a ready line.

The allowlist is the original cell unless the parent sets science_io. That
flag adds corner, csv, seaborn, emcee, and astropy. matplotlib, pyplot, and
savefig stay allowed either way. Ordinary Python writes (open, np.save,
savefig) run in this turn's work folder, which is the process cwd. A write
outside that folder or a writable results folder is refused at run time, so
a path built in a variable still cannot change a file the user named.
Process launchers stay refused. An audit hook also refuses process launch,
network use, ctypes, imports of blocked modules, and reads of files outside
the work folder, workspace roots, results folders, and the interpreter or
library paths, at run time, even when those names come through a library
such as openpyxl or matplotlib. Matplotlib
is imported before the process stubs when a snippet asks for it. The parent
sets MPL_IGNORE_SYSTEM_FONTS, so that import uses the bundled fonts and does
not spawn system_profiler or fc-list.
"""

from __future__ import annotations

import ast
import importlib
import io
import json
import os
import sys
import time
import traceback
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from arelis.tools import python_cell_runner_audit as _audit
    from arelis.tools import python_cell_runner_policy as _policy
elif __package__:
    from arelis.tools import python_cell_runner_audit as _audit
    from arelis.tools import python_cell_runner_policy as _policy
else:
    _tools_dir = str(Path(__file__).resolve().parent)
    sys.path.insert(0, _tools_dir)
    try:
        _policy = importlib.import_module("python_cell_runner_policy")
        _audit = importlib.import_module("python_cell_runner_audit")
    finally:
        if _tools_dir in sys.path:
            sys.path.remove(_tools_dir)

_TIMEOUT_S = _policy._TIMEOUT_S
_MAX_OUTPUT = _policy._MAX_OUTPUT
_READY = _policy._READY
_RESULT = _policy._RESULT
_BASE_IMPORTS = _policy._BASE_IMPORTS
_SCIENCE_IMPORTS = _policy._SCIENCE_IMPORTS
_BASE_CHARTS = _policy._BASE_CHARTS
_SCIENCE_CHARTS_KEPT = _policy._SCIENCE_CHARTS_KEPT
_FORBIDDEN_CALLS = _policy._FORBIDDEN_CALLS
_FORBIDDEN_ATTR_CALLS = _policy._FORBIDDEN_ATTR_CALLS
_ATTR_CALL_ONLY = _policy._ATTR_CALL_ONLY
_ATTR_REFUSAL = _policy._ATTR_REFUSAL
_MATH_TOP = _policy._MATH_TOP
_ALLOWED_PRIVATE_ATTRS = _policy._ALLOWED_PRIVATE_ATTRS
_BASE_LIST = _policy._BASE_LIST
_SCIENCE_LIST = _policy._SCIENCE_LIST

_CellBlocked = _policy._CellBlocked
_CellRefusedError = _policy._CellRefusedError
_CellDeadline = _policy._CellDeadline
_ChartImportError = _policy._ChartImportError

_allowed_imports = _policy._allowed_imports
_chart_imports = _policy._chart_imports
_forbidden_calls = _policy._forbidden_calls
_forbidden_attr_calls = _policy._forbidden_attr_calls
_forbidden_attrs_anywhere = _policy._forbidden_attrs_anywhere
_import_refusal = _policy._import_refusal
_force_agg = _policy._force_agg
_prepare_cache = _policy._prepare_cache
_needs_matplotlib = _policy._needs_matplotlib
_warm_matplotlib = _policy._warm_matplotlib
_wipe_cache = _policy._wipe_cache
_work_dir = _policy._work_dir
_save_open_figures = _policy._save_open_figures
_collect_charts = _policy._collect_charts
_chart_payload = _policy._chart_payload
_assert_safe = _policy._assert_safe

_stub_process_launchers = _audit._stub_process_launchers
_drop_private_native_modules = _audit._drop_private_native_modules
_install_write_guard = _audit._install_write_guard
_write_audit = _audit._write_audit
_system_read_roots = _audit._system_read_roots

_READY_SENT = False
_SCIENCE_IO = False


def _candidate_sites(exe: Path) -> list[Path]:
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    return [
        # Embeddable installer: python.exe beside Lib\\site-packages.
        exe.parent / "Lib" / "site-packages",
        # Virtualenv on Windows: Scripts\\python.exe, site one level up.
        exe.parent.parent / "Lib" / "site-packages",
        # Virtualenv on POSIX.
        exe.parent.parent / "lib" / version / "site-packages",
    ]


def _announce() -> None:
    """Tell the parent the libraries are in. Once."""
    global _READY_SENT
    if _READY_SENT:
        return
    _READY_SENT = True
    sys.stdout.write(_READY)
    sys.stdout.flush()


def _enable_sites() -> None:
    """Put this interpreter's site-packages back. ``-I`` may have dropped it.

    A virtualenv hides packages when pyvenv.cfg is ignored. The Windows
    installer is an embeddable tree: python.exe and Lib\\site-packages are
    siblings, and a ``._pth`` file is what normally puts that folder on the
    path. Adding it here covers both layouts. ``addsitedir`` also runs the
    ``.pth`` files numpy needs to find its libraries.
    """
    import site

    exe = Path(sys.executable).resolve()
    for folder in _candidate_sites(exe):
        if folder.is_dir():
            site.addsitedir(str(folder))


def _set_cwd(raw: Any) -> None:
    """Run the cell in the per-turn work folder the parent created."""
    text = str(raw or "").strip()
    if not text:
        return
    try:
        folder = Path(os.path.abspath(text))
    except OSError:
        return
    if folder.is_dir():
        os.chdir(folder)


def _safe_import(
    name: str,
    globals: Any = None,
    locals: Any = None,
    fromlist: tuple[str, ...] = (),
    level: int = 0,
) -> Any:
    if level:
        raise _CellRefusedError("relative imports are not allowed")
    root = str(name or "").split(".", 1)[0]
    if root not in _allowed_imports():
        _import_refusal(root)
    module = __import__(name, globals, locals, fromlist, 0)
    if root == "matplotlib" or "matplotlib" in sys.modules:
        _force_agg()
    return module


def _namespace() -> dict[str, Any]:
    import cmath
    import collections
    import copy
    import datetime
    import decimal
    import fractions
    import functools
    import itertools
    import json as json_mod
    import math
    import operator
    import re
    import statistics

    safe_builtins: dict[str, Any] = {
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "complex": complex,
        "dict": dict,
        "enumerate": enumerate,
        "filter": filter,
        "float": float,
        "format": format,
        "frozenset": frozenset,
        "int": int,
        "isinstance": isinstance,
        "len": len,
        "list": list,
        "map": map,
        "max": max,
        "min": min,
        "pow": pow,
        "print": print,
        "range": range,
        "repr": repr,
        "reversed": reversed,
        "round": round,
        "set": set,
        "slice": slice,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "vars": vars,
        "zip": zip,
        "True": True,
        "False": False,
        "None": None,
        "Exception": Exception,
        "ValueError": ValueError,
        "TypeError": TypeError,
        "ZeroDivisionError": ZeroDivisionError,
        "ArithmeticError": ArithmeticError,
        "__import__": _safe_import,
        "open": open,
    }
    ns: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "math": math,
        "cmath": cmath,
        "statistics": statistics,
        "fractions": fractions,
        "decimal": decimal,
        "itertools": itertools,
        "functools": functools,
        "collections": collections,
        "operator": operator,
        "copy": copy,
        "json": json_mod,
        "re": re,
        "datetime": datetime,
    }
    for name in _MATH_TOP:
        ns[name] = getattr(math, name)
    try:
        import sympy as sympy_mod

        ns["sympy"] = sympy_mod
        ns["sp"] = sympy_mod
    except ImportError:
        pass
    try:
        import numpy as np

        ns["numpy"] = np
        ns["np"] = np
    except ImportError:
        pass
    try:
        import scipy

        ns["scipy"] = scipy
    except ImportError:
        pass
    if _policy.is_science_io():
        import csv as csv_mod

        ns["csv"] = csv_mod
        try:
            import emcee

            ns["emcee"] = emcee
        except ImportError:
            pass
    try:
        import mpmath

        ns["mpmath"] = mpmath
    except ImportError:
        pass
    return ns


def _trace_deadline(deadline: float) -> Any:
    def _trace(frame: Any, event: str, arg: Any) -> Any:
        if time.monotonic() > deadline:
            raise _CellDeadline()
        return _trace

    return _trace


def _execute(code: str, namespace: dict[str, Any]) -> str:
    tree = ast.parse(code, mode="exec")
    _assert_safe(tree)
    buf = io.StringIO()

    def _print(*args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("file", buf)
        print(*args, **kwargs)

    namespace["print"] = _print
    builtins = namespace["__builtins__"]
    if isinstance(builtins, dict):
        builtins["print"] = _print

    body = list(tree.body)
    last_value: Any = None
    # The clock starts after the libraries are imported. That cost is the
    # parent's import budget, not these 10 seconds.
    sys.settrace(_trace_deadline(time.monotonic() + _TIMEOUT_S))
    try:
        if body and isinstance(body[-1], ast.Expr):
            last = body.pop()
            if body:
                exec(
                    compile(
                        ast.Module(body=body, type_ignores=[]),
                        "<python>",
                        "exec",
                    ),
                    namespace,
                    namespace,
                )
            last_value = eval(
                compile(ast.Expression(last.value), "<python>", "eval"),
                namespace,
                namespace,
            )
        else:
            exec(compile(tree, "<python>", "exec"), namespace, namespace)
    finally:
        sys.settrace(None)

    out = buf.getvalue()
    if last_value is not None:
        shown = str(last_value)
        if out and not out.endswith("\n"):
            out += "\n"
        out += shown
    text = (out or "").strip() or (
        "(no output, print the result, or leave a final expression)"
    )
    if len(text) > _MAX_OUTPUT:
        text = text[:_MAX_OUTPUT] + "\n…(truncated)"
    return text


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(_RESULT + json.dumps(payload) + "\n")
    sys.stdout.flush()


def _failure_text(exc: BaseException) -> str:
    """The snippet's traceback. Runner frames are not the error."""
    tb = exc.__traceback__
    while tb is not None:
        filename = tb.tb_frame.f_code.co_filename
        if _policy.is_runner_file(filename) or filename.startswith("<frozen"):
            tb = tb.tb_next
            continue
        break
    return "".join(traceback.format_exception(type(exc), exc, tb)).rstrip()


def _fail(kind: str, exc: BaseException, **extra: Any) -> None:
    """Error payload. The type is the class name, not the message text."""
    payload: dict[str, Any] = {
        "ok": False,
        "status": "bad_args",
        "kind": kind,
        "error_type": type(exc).__name__,
    }
    payload.update(extra)
    if "message" not in payload and kind != "timeout":
        if kind in {"failed", "syntax"}:
            payload["message"] = _failure_text(exc)
            payload["exc_message"] = str(exc)
        else:
            payload["message"] = str(exc)
    _emit(payload)


def main() -> None:
    global _SCIENCE_IO
    _prepare_cache()
    try:
        _enable_sites()
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except Exception:
            # Older interpreters have no reconfigure. Buffering still follows -u.
            pass
        warnings.filterwarnings("ignore")
        # The parent writes stdin before it waits for READY. Read it first so
        # a cell that never plots does not build the font cache, and so the
        # science flag is known before the namespace is built.
        raw = sys.stdin.read()
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            _announce()
            _fail("failed", exc, message="the cell could not read its input")
            return
        if not isinstance(payload, dict):
            _announce()
            _emit(
                {
                    "ok": False,
                    "status": "bad_args",
                    "kind": "failed",
                    "message": "the cell could not read its input",
                }
            )
            return
        _SCIENCE_IO = bool(payload.get("science_io"))
        _policy.set_science_io(_SCIENCE_IO)
        code = str(payload.get("code") or "")
        namespace = _namespace()
        if _needs_matplotlib(code):
            _warm_matplotlib()
        _set_cwd(payload.get("work"))
        _install_write_guard(payload)
        _stub_process_launchers()
        _drop_private_native_modules()
        _announce()
        try:
            text = _execute(code, namespace)
        except _CellDeadline as exc:
            _fail("timeout", exc)
        except _ChartImportError as exc:
            _fail(
                "refused",
                exc,
                message=str(exc),
                refusal=exc.refusal,
                next_tool=exc.next_tool,
            )
        except _CellBlocked as exc:
            _fail("refused", exc)
        except _CellRefusedError as exc:
            _fail("refused", exc)
        except SyntaxError as exc:
            _fail("syntax", exc)
        except Exception as exc:
            _fail("failed", exc)
        else:
            _save_open_figures()
            result = {"ok": True, "output": text}
            result.update(_chart_payload())
            _emit(result)
    finally:
        _wipe_cache()


if __name__ == "__main__":
    main()
