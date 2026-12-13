"""Policy, AST validation, and matplotlib cache/chart helpers for python_cell_runner."""

from __future__ import annotations

import ast
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, NoReturn

_TIMEOUT_S = 10.0
_MAX_OUTPUT = 8_000
_READY = "ARELIS_PY_READY\n"
_RESULT = "ARELIS_PY_RESULT "

# The cell on main. science_io adds the names below. It does not add these.
_BASE_IMPORTS = frozenset(
    {
        "math",
        "cmath",
        "statistics",
        "fractions",
        "decimal",
        "itertools",
        "functools",
        "collections",
        "operator",
        "copy",
        "json",
        "re",
        "datetime",
        "sympy",
        "numpy",
        "scipy",
        "openpyxl",
        "mpmath",
        "matplotlib",
    }
)
# MCMC extras. Off until python_cell.science_io is set. matplotlib is already
# in the base set; the flag still adds the names below.
_SCIENCE_IMPORTS = frozenset(
    {"matplotlib", "corner", "csv", "seaborn", "emcee", "astropy"}
)
_SCIENCE_IO = False

# seaborn and the other chart names still redirect to plot. matplotlib does not.
_BASE_CHARTS = frozenset({"pylab", "seaborn", "plotly"})
# science_io widens imports. These names stay chart refusals either way.
_SCIENCE_CHARTS_KEPT = frozenset({"pylab", "plotly"})

_FORBIDDEN_CALLS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        # vars() stays callable. vars(numpy)["lo"+"ad"] is not an Attribute
        # node, so a denylist cannot see it.
        "input",
        "breakpoint",
        "help",
        "exit",
        "quit",
        "memoryview",
        "classmethod",
        "staticmethod",
        "type",
        "super",
    }
)

_FORBIDDEN_ATTR_CALLS = frozenset(
    {
        "sympify",
        "parse_expr",
        "parse_latex",
        "lambdify",
        "S",
        "eval",
        "exec",
        "evalf_",
        "preview",
        "run",
        "system",
        "popen",
        "spawn",
        "check_output",
        "check_call",
        "attrgetter",
        "methodcaller",
        "genfromtxt",
        "fromfile",
        "tofile",
        "memmap",
        "savemat",
        "mmwrite",
        "imsave",
        "imwrite",
        "to_csv",
        "to_excel",
        "to_pickle",
        "dump",
        "mkdir",
        "makedirs",
        "remove",
        "unlink",
        "rename",
        "rmtree",
    }
)

_ATTR_CALL_ONLY = frozenset({"S"})

_ATTR_REFUSAL = (
    "{name!r} is not allowed here, it evaluates text or touches the disk. "
    "Compute with expressions, and use the workspace tool for files."
)

_MATH_TOP = (
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "atan2",
    "sqrt",
    "log",
    "log10",
    "exp",
    "radians",
    "degrees",
    "hypot",
    "floor",
    "ceil",
    "pi",
    "e",
)

# Matplotlib's font cache and library temp files. Not the work folder.
_CACHE_ROOT: Path | None = None
_AGG_LOCKED = False
_CHART_SUFFIXES = {".png", ".svg"}

_RUNNER_DIR = Path(__file__).resolve().parent
_RUNNER_FILES = frozenset(
    os.path.normcase(os.path.abspath(str(_RUNNER_DIR / name)))
    for name in (
        "python_cell_runner.py",
        "python_cell_runner_policy.py",
        "python_cell_runner_audit.py",
    )
)


def is_runner_file(filename: str) -> bool:
    """True when ``filename`` belongs to the cell runner itself."""
    if not filename or filename.startswith("<"):
        return False
    return os.path.normcase(os.path.abspath(filename)) in _RUNNER_FILES


class _CellBlocked(BaseException):
    """Raised by a process stub. BaseException so the cell cannot swallow it."""


class _CellRefusedError(ValueError):
    """A sandbox rule. A ValueError from the snippet is not one of these."""


class _CellDeadline(BaseException):
    """Raised by the line tracer. BaseException for the same reason."""


class _ChartImportError(ValueError):
    """Chart library import. The parent copies these fields onto the tool result.

    The message still tells the model what to do. The loop does not read it.
    """

    refusal = "chart_import"
    next_tool = "plot"

    def __init__(self, name: str) -> None:
        self.import_name = name
        super().__init__(
            f"import {name!r} is not allowed in this cell. "
            "Call plot with the data: pass xs and ys as comma-separated numbers "
            "and out='name.png'. path= is a CSV table, not the PNG."
        )


_BASE_LIST = (
    "math, cmath, statistics, fractions, decimal, itertools, functools, "
    "collections, operator, copy, json, re, datetime, sympy, numpy, scipy, "
    "openpyxl, and mpmath"
)
_SCIENCE_LIST = (
    "math, cmath, statistics, fractions, decimal, itertools, functools, "
    "collections, operator, copy, json, re, datetime, sympy, numpy, scipy, "
    "openpyxl, emcee, astropy, matplotlib, corner, csv, seaborn, and mpmath"
)


def set_science_io(enabled: bool) -> None:
    global _SCIENCE_IO
    _SCIENCE_IO = bool(enabled)


def is_science_io() -> bool:
    return _SCIENCE_IO


def get_cache_root() -> Path | None:
    return _CACHE_ROOT


def _allowed_imports() -> frozenset[str]:
    if _SCIENCE_IO:
        return _BASE_IMPORTS | _SCIENCE_IMPORTS
    return _BASE_IMPORTS


def _chart_imports() -> frozenset[str]:
    if _SCIENCE_IO:
        return _SCIENCE_CHARTS_KEPT
    return _BASE_CHARTS


def _forbidden_calls() -> frozenset[str]:
    return _FORBIDDEN_CALLS


def _forbidden_attr_calls() -> frozenset[str]:
    return _FORBIDDEN_ATTR_CALLS


def _forbidden_attrs_anywhere() -> frozenset[str]:
    return _forbidden_attr_calls() - _ATTR_CALL_ONLY


_ALLOWED_PRIVATE_ATTRS = frozenset({"_charts"})


def _import_refusal(name: str) -> NoReturn:
    if name in _chart_imports():
        raise _ChartImportError(name)
    listed = _SCIENCE_LIST if _SCIENCE_IO else _BASE_LIST
    raise _CellRefusedError(
        f"import {name!r} is not allowed. "
        f"{listed} are allowed. os and subprocess are not. "
        "For network, file I/O, or packages like urllib, PIL, astropy, or h5py, "
        "call run_script(code=...) instead."
    )


def _force_agg() -> None:
    """Keep matplotlib on Agg. A later use() call cannot switch it."""
    global _AGG_LOCKED
    os.environ["MPLBACKEND"] = "Agg"
    if _AGG_LOCKED or "matplotlib" not in sys.modules:
        return
    import matplotlib

    matplotlib.use("Agg", force=True)
    real = matplotlib.use

    def _locked(*_args: Any, **_kwargs: Any) -> Any:
        return real("Agg", force=True)

    matplotlib.use = _locked
    _AGG_LOCKED = True


def _prepare_cache() -> None:
    """Private folder for the font cache and library temp files.

    The path is a fresh temp directory, not the working directory, so a
    relative ``savefig("fig.png")`` does not land here.
    """
    global _CACHE_ROOT
    cache = Path(tempfile.mkdtemp(prefix="arelis-mpl-"))
    root = Path(os.path.abspath(cache))
    _CACHE_ROOT = root
    text = str(root)
    os.environ["MPLBACKEND"] = "Agg"
    os.environ["MPLCONFIGDIR"] = text
    os.environ["HOME"] = text
    os.environ["USERPROFILE"] = text
    os.environ["APPDATA"] = text
    os.environ["LOCALAPPDATA"] = text
    os.environ["XDG_CACHE_HOME"] = text
    os.environ["XDG_CONFIG_HOME"] = text
    os.environ["TMPDIR"] = text
    os.environ["TMP"] = text
    os.environ["TEMP"] = text
    # mkdtemp cached the system temp dir. astropy's mmap probe calls
    # mkstemp() with no directory, and that write has to stay in this cache.
    tempfile.tempdir = text


def _needs_matplotlib(code: str) -> bool:
    """True when the snippet imports matplotlib, corner, or seaborn.

    A cell that does not plot should not pay for the matplotlib import.
    That import builds the font cache, so it has to finish before launchers
    are stubbed.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name.split(".", 1)[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".", 1)[0]
            if root:
                names = [root]
        if "matplotlib" in names or "corner" in names or "seaborn" in names:
            return True
    return False


def _warm_matplotlib() -> None:
    """Import pyplot before launchers are stubbed, on the bundled fonts.

    The parent sets ``MPL_IGNORE_SYSTEM_FONTS``. Without it, macOS lists
    fonts by spawning ``system_profiler``, and a fresh cache per cell
    repeats that scan until a test outlives pytest's 90s limit.
    """
    try:
        import matplotlib

        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as pyplot

        del pyplot
    except Exception:
        # No matplotlib: the cell still runs.
        return
    _force_agg()


def _wipe_cache() -> None:
    """Delete the private cache."""
    root = _CACHE_ROOT
    if root is None or not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            try:
                os.remove(os.path.join(dirpath, name))
            except OSError:
                pass
        for name in dirnames:
            try:
                os.rmdir(os.path.join(dirpath, name))
            except OSError:
                pass
    try:
        os.rmdir(root)
    except OSError:
        pass


def _work_dir() -> Path | None:
    try:
        folder = Path(os.getcwd())
    except OSError:
        return None
    return folder if folder.is_dir() else None


def _save_open_figures() -> None:
    """Write leftover matplotlib figures into the work folder as PNG.

    savefig already landed a file, so those figures stay as the cell left
    them. A plot that was never saved still has to show up as the turn figure.
    """
    if "matplotlib" not in sys.modules:
        return
    folder = _work_dir()
    if folder is None:
        return
    try:
        existing = [
            path
            for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in _CHART_SUFFIXES
        ]
    except OSError:
        return
    if existing:
        return
    try:
        import matplotlib.pyplot as plt
    except Exception:
        # No pyplot: there is no leftover figure to save.
        return
    try:
        numbers = list(plt.get_fignums())
    except Exception:
        # A broken matplotlib still must not fail the cell.
        return
    for index, number in enumerate(numbers, start=1):
        name = "figure.png" if index == 1 else f"figure-{index}.png"
        try:
            plt.figure(number).savefig(folder / name)
        except Exception:
            # One bad figure is skipped; the others still show.
            continue


def _collect_charts() -> list[dict[str, str]]:
    folder = _work_dir()
    if folder is None:
        return []
    found: list[dict[str, str]] = []
    try:
        paths = list(folder.iterdir())
    except OSError:
        return []
    for path in paths:
        try:
            if not path.is_file() or path.suffix.lower() not in _CHART_SUFFIXES:
                continue
            found.append({"name": path.name, "abs_path": str(path.resolve())})
        except OSError:
            continue
    found.sort(
        key=lambda item: (0 if item["name"].lower().endswith(".png") else 1, item["name"])
    )
    return found


def _chart_payload() -> dict[str, Any]:
    """Same abs_path keys plot puts on a successful chart."""
    charts = _collect_charts()
    if not charts:
        return {}
    first = charts[0]
    suffix = Path(first["name"]).suffix.lower()
    return {
        "path": first["name"],
        "abs_path": first["abs_path"],
        "format": suffix.lstrip("."),
        "title": Path(first["name"]).stem,
        "charts": charts,
    }


def _assert_safe(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name.split(".", 1)[0] for alias in node.names]
            else:
                root = (node.module or "").split(".", 1)[0]
                if root:
                    names = [root]
            for name in names:
                if name not in _allowed_imports():
                    _import_refusal(name)
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in _forbidden_attr_calls():
                        raise _CellRefusedError(_ATTR_REFUSAL.format(name=alias.name))
        if (
            isinstance(node, ast.Attribute)
            and str(node.attr).startswith("_")
            and str(node.attr) not in _ALLOWED_PRIVATE_ATTRS
        ):
            raise _CellRefusedError("private attributes are not allowed")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise _CellRefusedError(f"name {node.id!r} is not allowed")
        if isinstance(node, ast.Attribute):
            if str(node.attr) in _forbidden_attrs_anywhere():
                raise _CellRefusedError(_ATTR_REFUSAL.format(name=node.attr))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _forbidden_calls():
                raise _CellRefusedError(f"call {node.func.id!r} is not allowed")
            if node.func.id in _forbidden_attr_calls():
                raise _CellRefusedError(_ATTR_REFUSAL.format(name=node.func.id))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if str(node.func.attr) in _ATTR_CALL_ONLY:
                raise _CellRefusedError(_ATTR_REFUSAL.format(name=node.func.attr))
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "__" in node.value:
                raise _CellRefusedError(
                    "a string containing '__' is not allowed, that is how an "
                    "attribute name gets smuggled past the checks"
                )
        if isinstance(node, ast.JoinedStr):
            for piece in node.values:
                if (
                    isinstance(piece, ast.Constant)
                    and isinstance(piece.value, str)
                    and "__" in piece.value
                ):
                    raise _CellRefusedError(
                        "a string containing '__' is not allowed, that is how "
                        "an attribute name gets smuggled past the checks"
                    )
        if isinstance(
            node,
            (
                ast.AsyncFunctionDef,
                ast.AsyncFor,
                ast.AsyncWith,
                ast.Await,
                ast.Yield,
                ast.YieldFrom,
            ),
        ):
            raise _CellRefusedError("async/yield is not allowed")
