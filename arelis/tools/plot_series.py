"""Series and subplot data-preparation helpers for PlotTool."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from arelis.tools.plot_parse import (
    _DEFAULT_SAMPLES,
    _as_nested_lists,
    _inline_pair,
    _looks_like_formulas,
    _missing_inline,
    _parse_labels,
    _parse_numbers,
    _plot_bounds,
    _read_panels,
    _semicolon_series,
    _split_plot_expressions,
    parse_range_call,
    sample_expression,
)
from arelis.tools.plot_render import _PanelDraw
from arelis.tools.plot_style import (
    _MAX_ROWS,
    _TABLE_SUFFIXES,
    _looks_like_chart_out,
    _numpy,
)
from arelis.tools.plot_tables import (
    _column,
    _column_labels,
    _load_table,
    resolve_table_path,
)
from arelis.workspace import WorkspaceRoots

if TYPE_CHECKING:
    import numpy as np


def build_xy_series(
    workspace: WorkspaceRoots, kwargs: dict[str, Any]
) -> tuple[np.ndarray, np.ndarray, str, str, str]:
    path_str = str(kwargs.get("path") or "").strip()
    png_as_path = bool(path_str and _looks_like_chart_out(path_str))
    if png_as_path:
        if not str(kwargs.get("out") or "").strip():
            kwargs["out"] = Path(path_str.replace("\\", "/")).name
        path_str = ""
    if path_str:
        resolved = resolve_table_path(workspace, path_str)
        path = resolved.path
        if not path.is_file():
            raise ValueError(f"Not a file: {path_str}")
        suffix = path.suffix.lower()
        if suffix not in _TABLE_SUFFIXES:
            raise ValueError(
                "plot reads CSV, TSV, JSON or Excel. "
                "For a picture use vision; for text use workspace."
            )
        frame = _load_table(path)
        x_name = str(kwargs.get("x") or "").strip()
        y_name = str(kwargs.get("y") or "").strip()
        if not x_name or not y_name:
            cols = ", ".join(str(c) for c in frame.columns[:12])
            raise ValueError(f"path needs x and y column names. Columns: {cols}.")
        x = _column(frame, x_name)
        y = _column(frame, y_name)
        np = _numpy()
        mask = np.isfinite(x) & np.isfinite(y)
        x, y = x[mask], y[mask]
        if len(x) < 2:
            raise ValueError("Need at least two numeric rows after dropping blanks.")
        if len(x) > _MAX_ROWS:
            x, y = x[:_MAX_ROWS], y[:_MAX_ROWS]
        display = resolved.qualified(multi=len(workspace) > 1)
        return x, y, x_name, y_name, display
    exprs = _split_plot_expressions(kwargs.get("expr"))
    if exprs:
        if len(exprs) != 1:
            raise ValueError(
                "Send one expression for this chart, or subplots with "
                "one expression per panel."
            )
        lo, hi = _plot_bounds(kwargs.get("xmin", ""), kwargs.get("xmax", ""))
        var = str(kwargs.get("var") or "x").strip() or "x"
        try:
            samples = int(kwargs.get("samples") or _DEFAULT_SAMPLES)
        except (TypeError, ValueError):
            samples = _DEFAULT_SAMPLES
        expr = exprs[0]
        x, y = sample_expression(expr, var=var, lo=lo, hi=hi, samples=samples)
        return x, y, var, expr, f"{expr} over [{lo:g}, {hi:g}]"
    xs = _inline_pair(kwargs, primary="xs", alias="x")
    ys = _inline_pair(kwargs, primary="ys", alias="y")
    missing_xs = _missing_inline(xs)
    missing_ys = _missing_inline(ys)
    if missing_xs or missing_ys:
        if png_as_path:
            raise ValueError(
                'path is the PNG name. Use out= for the file and '
                'xs="1,2,3", ys="1,4,9" (or xs/ys lists), or path= to a '
                "CSV with x and y columns."
            )
        if missing_xs and missing_ys:
            raise ValueError(
                'Need xs and ys. Use xs="1,2,3", ys="1,4,9" (or xs/ys '
                "lists), or a CSV via path= with x and y column names. "
                "The PNG name is out=, not path=."
            )
        if missing_xs:
            raise ValueError(
                'Missing xs. Use xs="1,2,3" (or an xs list) together with ys.'
            )
        raise ValueError(
            'Missing ys. Use ys="1,4,9" (or a ys list) together with xs.'
        )
    ranged = parse_range_call(xs, name="xs")
    x = ranged if ranged is not None else _parse_numbers(xs, name="xs")
    if _looks_like_formulas(ys):
        raise ValueError(
            'ys is a formula, not numbers. Use expr="sin(x), cos(x)" '
            "with xmin=0, xmax=2*pi. Example: plot(action=line, "
            'expr="sin(x), cos(x)", xmin=0, xmax=2*pi).'
        )
    y = _parse_numbers(ys, name="ys")
    if len(x) != len(y):
        raise ValueError(
            f"xs and ys must be the same length "
            f"(got {len(x)} in xs, {len(y)} in ys). "
            'Pass matching lists, or use expr="sin(x), cos(x)", '
            "xmin=0, xmax=2*pi instead of pasting python output."
        )
    if len(x) < 2:
        raise ValueError("Need at least two points in xs/ys.")
    return x, y, "x", "y", "inline"


def build_histogram_series(
    workspace: WorkspaceRoots, kwargs: dict[str, Any]
) -> tuple[np.ndarray, str, str]:
    path_str = str(kwargs.get("path") or "").strip()
    png_as_path = bool(path_str and _looks_like_chart_out(path_str))
    if png_as_path:
        if not str(kwargs.get("out") or "").strip():
            kwargs["out"] = Path(path_str.replace("\\", "/")).name
        path_str = ""
    if path_str:
        resolved = resolve_table_path(workspace, path_str)
        path = resolved.path
        if not path.is_file():
            raise ValueError(f"Not a file: {path_str}")
        suffix = path.suffix.lower()
        if suffix not in _TABLE_SUFFIXES:
            raise ValueError(
                "plot reads CSV, TSV, JSON or Excel. "
                "For a picture use vision; for text use workspace."
            )
        frame = _load_table(path)
        y_name = str(kwargs.get("y") or "").strip()
        x_name = str(kwargs.get("x") or "").strip()
        col_name = str(kwargs.get("column") or kwargs.get("col") or "").strip()
        cols_lower = {str(c).strip().lower() for c in frame.columns}
        target = y_name
        if not target or (
            target.lower() in {"count", "counts", "freq", "frequency", "density"}
            and target.lower() not in cols_lower
            and (x_name or col_name)
        ):
            target = x_name or col_name
        if not target:
            cols = ", ".join(str(c) for c in frame.columns[:12])
            raise ValueError(f"histogram needs a y column name. Columns: {cols}.")
        values = _column(frame, target)
        np = _numpy()
        values = values[np.isfinite(values)]
        if len(values) < 1:
            raise ValueError("Need at least one numeric value in the y column.")
        if len(values) > _MAX_ROWS:
            values = values[:_MAX_ROWS]
        display = resolved.qualified(multi=len(workspace) > 1)
        return values, target, display
    ys = _inline_pair(kwargs, primary="ys", alias="y")
    if _missing_inline(ys):
        ys = _inline_pair(kwargs, primary="xs", alias="x")
    if _missing_inline(ys):
        raise ValueError(
            'histogram needs ys="1,2,3" (or a ys list), or a table path '
            "with y= column name."
        )
    values = _parse_numbers(ys, name="ys")
    if len(values) < 1:
        raise ValueError("Need at least one number in ys.")
    return values, "count", "inline"


def build_bar_series(
    workspace: WorkspaceRoots, kwargs: dict[str, Any]
) -> tuple[list[str], np.ndarray, str, str, str]:
    path_str = str(kwargs.get("path") or "").strip()
    png_as_path = bool(path_str and _looks_like_chart_out(path_str))
    if png_as_path:
        if not str(kwargs.get("out") or "").strip():
            kwargs["out"] = Path(path_str.replace("\\", "/")).name
        path_str = ""
    if path_str:
        resolved = resolve_table_path(workspace, path_str)
        path = resolved.path
        if not path.is_file():
            raise ValueError(f"Not a file: {path_str}")
        suffix = path.suffix.lower()
        if suffix not in _TABLE_SUFFIXES:
            raise ValueError(
                "plot reads CSV, TSV, JSON or Excel. "
                "For a picture use vision; for text use workspace."
            )
        frame = _load_table(path)
        x_name = str(kwargs.get("x") or "").strip()
        y_name = str(kwargs.get("y") or "").strip()
        if not x_name or not y_name:
            cols = ", ".join(str(c) for c in frame.columns[:12])
            raise ValueError(f"bar needs x and y column names. Columns: {cols}.")
        cats = _column_labels(frame, x_name)
        values = _column(frame, y_name)
        np = _numpy()
        mask = np.isfinite(values)
        cats = [cats[i] for i in range(len(cats)) if mask[i]]
        values = values[mask]
        if len(values) < 1:
            raise ValueError("Need at least one category with a numeric value.")
        if len(values) > _MAX_ROWS:
            cats = cats[:_MAX_ROWS]
            values = values[:_MAX_ROWS]
        display = resolved.qualified(multi=len(workspace) > 1)
        return cats, values, x_name, y_name, display
    cats_raw = kwargs.get("categories")
    vals_raw = kwargs.get("values")
    if _missing_inline(cats_raw) or _missing_inline(vals_raw):
        which = []
        if _missing_inline(cats_raw):
            which.append("categories")
        if _missing_inline(vals_raw):
            which.append("values")
        raise ValueError(
            f"bar is missing {', '.join(which)}. Use "
            'categories="a,b", values="1,2" (or lists), or a table path '
            "with x and y column names."
        )
    cats = _parse_labels(cats_raw, name="categories")
    values = _parse_numbers(vals_raw, name="values")
    if len(cats) != len(values):
        raise ValueError("categories and values must be the same length.")
    if len(cats) < 1:
        raise ValueError("Need at least one bar.")
    return cats, values, "category", "value", "inline"


def sample_lines(
    kwargs: dict[str, Any], exprs: list[str]
) -> tuple[list[tuple[Any, Any, str]], float, float]:
    lo, hi = _plot_bounds(kwargs.get("xmin", ""), kwargs.get("xmax", ""))
    var = str(kwargs.get("var") or "x").strip() or "x"
    try:
        samples = int(kwargs.get("samples") or _DEFAULT_SAMPLES)
    except (TypeError, ValueError):
        samples = _DEFAULT_SAMPLES
    lines: list[tuple[Any, Any, str]] = []
    for expr in exprs:
        x, y = sample_expression(expr, var=var, lo=lo, hi=hi, samples=samples)
        lines.append((x, y, expr))
    return lines, lo, hi


def build_subplot_series(
    workspace: WorkspaceRoots, kwargs: dict[str, Any], panels: list[str]
) -> tuple[np.ndarray, np.ndarray, list[str] | None, str, str, str]:
    needs_xy = any(k in {"line", "scatter"} for k in panels)
    needs_hist = "histogram" in panels
    needs_bar = "bar" in panels
    if needs_bar and not needs_xy:
        cats, values, xlabel, ylabel, source = build_bar_series(workspace, kwargs)
        x = _numpy().arange(len(values), dtype=float)
        return x, values, cats, xlabel, ylabel, source
    if needs_hist and not needs_xy and not needs_bar:
        values, ylabel, source = build_histogram_series(workspace, kwargs)
        x = _numpy().arange(len(values), dtype=float)
        return x, values, None, "index", ylabel, source
    x, y, xlabel, ylabel, source = build_xy_series(workspace, kwargs)
    bar_cats: list[str] | None = None
    if needs_bar:
        path_str = str(kwargs.get("path") or "").strip()
        if path_str and not _looks_like_chart_out(path_str):
            frame = _load_table(resolve_table_path(workspace, path_str).path)
            x_name = str(kwargs.get("x") or "").strip()
            if x_name and x_name in frame.columns:
                raw_cats = _column_labels(frame, x_name)
                np = _numpy()
                mask = np.isfinite(y)
                bar_cats = [raw_cats[i] for i in range(len(raw_cats)) if mask[i]]
        elif not _missing_inline(kwargs.get("categories")):
            bar_cats = _parse_labels(kwargs.get("categories"), name="categories")
    return x, y, bar_cats, xlabel, ylabel, source


def build_subplot_draws(
    workspace: WorkspaceRoots, kwargs: dict[str, Any]
) -> tuple[list[_PanelDraw], str]:
    kinds, specs = _read_panels(kwargs.get("panels"))
    if specs is not None:
        draws = [
            panel_from_spec(workspace, kind, spec, kwargs)
            for kind, spec in zip(kinds, specs, strict=True)
        ]
        return draws, "inline"
    ys_raw = _inline_pair(kwargs, primary="ys", alias="y")
    xs_raw = _inline_pair(kwargs, primary="xs", alias="x")
    nested_ys = _as_nested_lists(ys_raw)
    if nested_ys is None:
        nested_ys = _semicolon_series(ys_raw)
    nested_xs = _as_nested_lists(xs_raw)
    if nested_xs is None:
        nested_xs = _semicolon_series(xs_raw)
    if nested_ys is None and nested_xs is None:
        exprs = _split_plot_expressions(kwargs.get("expr"))
        if len(exprs) > 1:
            if len(exprs) != len(kinds):
                raise ValueError(
                    f"expr has {len(exprs)} expressions and panels has {len(kinds)}. "
                    "Send one expression per panel."
                )
            draws = []
            for kind, one in zip(kinds, exprs, strict=True):
                local = dict(kwargs)
                local["expr"] = one
                local.pop("path", None)
                draws.append(one_panel(workspace, kind, local))
            return draws, "inline"
        x, y, cats, xlabel, ylabel, source = build_subplot_series(
            workspace, kwargs, kinds
        )
        draws = [
            _PanelDraw(kind, x, y, cats, xlabel, ylabel) for kind in kinds
        ]
        return draws, source
    if nested_ys is not None and len(nested_ys) != len(kinds):
        raise ValueError(
            f"ys has {len(nested_ys)} lists and panels has {len(kinds)}. "
            "Send one ys list per panel, or one flat list for every panel."
        )
    if nested_xs is not None and len(nested_xs) != len(kinds):
        raise ValueError(
            f"xs has {len(nested_xs)} lists and panels has {len(kinds)}. "
            "Send one xs list per panel, or one flat list for every panel."
        )
    draws = []
    for index, kind in enumerate(kinds):
        local = dict(kwargs)
        local.pop("path", None)
        if nested_ys is not None:
            local["ys"] = nested_ys[index]
            local.pop("y", None)
        if nested_xs is not None:
            local["xs"] = nested_xs[index]
            local.pop("x", None)
        draws.append(one_panel(workspace, kind, local))
    return draws, "inline"


def panel_from_spec(
    workspace: WorkspaceRoots, kind: str, spec: dict[str, Any], kwargs: dict[str, Any]
) -> _PanelDraw:
    local = dict(kwargs)
    own = False
    for key in ("xs", "ys", "x", "y", "categories", "values", "expr", "xmin", "xmax"):
        if key in spec and not _missing_inline(spec.get(key)):
            local[key] = spec[key]
            if key in {"xs", "ys", "x", "y", "categories", "values", "expr"}:
                own = True
    if own:
        local.pop("path", None)
    return one_panel(workspace, kind, local)


def one_panel(
    workspace: WorkspaceRoots, kind: str, kwargs: dict[str, Any]
) -> _PanelDraw:
    if kind == "histogram":
        values, ylabel, _source = build_histogram_series(workspace, kwargs)
        x = _numpy().arange(len(values), dtype=float)
        return _PanelDraw(kind, x, values, None, "index", ylabel)
    if kind == "bar":
        cats, values, xlabel, ylabel, _source = build_bar_series(workspace, kwargs)
        x = _numpy().arange(len(values), dtype=float)
        return _PanelDraw(kind, x, values, cats, xlabel, ylabel)
    x, y, xlabel, ylabel, _source = build_xy_series(workspace, kwargs)
    return _PanelDraw(kind, x, y, None, xlabel, ylabel)
