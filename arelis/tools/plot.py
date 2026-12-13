"""Named charts, a PNG on disk, not Python the model recites.

A 9B cannot be given matplotlib as a programming language. This tool draws
named chart kinds (line, scatter, residuals, histogram, bar, subplots), reads
a table the same way analyze does, and writes a new file. It never evals user
code. risk=read: it only writes a fresh PNG inside the Arelis workspace, so
no confirm card (#281). Unattended jobs still do not get this tool.

Orbit (no room, or a room with no folder) lands under outputs/plots/.
A room with a real project folder lands under that project's plots/.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any

from arelis.paths import display_path, ensure, outputs_dir
from arelis.tools.arg_error import arg_error as _arg_error
from arelis.tools.base import ToolResult
from arelis.tools.plot_parse import (
    _DEFAULT_SAMPLES as _DEFAULT_SAMPLES,
)
from arelis.tools.plot_parse import (
    _MAX_SAMPLES as _MAX_SAMPLES,
)
from arelis.tools.plot_parse import (
    _as_nested_lists as _as_nested_lists,
)
from arelis.tools.plot_parse import (
    _inline_pair as _inline_pair,
)
from arelis.tools.plot_parse import (
    _literal_structure as _literal_structure,
)
from arelis.tools.plot_parse import (
    _looks_like_formulas as _looks_like_formulas,
)
from arelis.tools.plot_parse import (
    _missing_inline as _missing_inline,
)
from arelis.tools.plot_parse import (
    _parse_bins as _parse_bins,
)
from arelis.tools.plot_parse import (
    _parse_labels as _parse_labels,
)
from arelis.tools.plot_parse import (
    _parse_numbers as _parse_numbers,
)
from arelis.tools.plot_parse import (
    _parse_panels as _parse_panels,
)
from arelis.tools.plot_parse import (
    _plot_bounds as _plot_bounds,
)
from arelis.tools.plot_parse import (
    _promote_range_args as _promote_range_args,
)
from arelis.tools.plot_parse import (
    _read_panels as _read_panels,
)
from arelis.tools.plot_parse import (
    _semicolon_series as _semicolon_series,
)
from arelis.tools.plot_parse import (
    _split_plot_expressions as _split_plot_expressions,
)
from arelis.tools.plot_parse import (
    normalize_plot_args as normalize_plot_args,
)
from arelis.tools.plot_parse import (
    parse_range_call as parse_range_call,
)
from arelis.tools.plot_parse import (
    plot_range_value as plot_range_value,
)
from arelis.tools.plot_parse import (
    sample_expression as sample_expression,
)
from arelis.tools.plot_render import (
    _apply_axis_labels as _apply_axis_labels,
)
from arelis.tools.plot_render import (
    _draw_panel as _draw_panel,
)
from arelis.tools.plot_render import (
    _PanelDraw as _PanelDraw,
)
from arelis.tools.plot_render import (
    _residuals_figure as _residuals_figure,
)
from arelis.tools.plot_render import (
    _subplot_grid as _subplot_grid,
)
from arelis.tools.plot_render import (
    render_bar,
    render_histogram,
    render_lines,
    render_subplots,
    render_xy,
)
from arelis.tools.plot_series import (
    build_bar_series,
    build_histogram_series,
    build_subplot_draws,
    build_subplot_series,
    build_xy_series,
    one_panel,
    panel_from_spec,
    sample_lines,
)
from arelis.tools.plot_style import (
    _ACTIONS as _ACTIONS,
)
from arelis.tools.plot_style import (
    _COLORBLIND as _COLORBLIND,
)
from arelis.tools.plot_style import (
    _LOOK_FONTS as _LOOK_FONTS,
)
from arelis.tools.plot_style import (
    _LOOKS as _LOOKS,
)
from arelis.tools.plot_style import (
    _MAX_ROWS as _MAX_ROWS,
)
from arelis.tools.plot_style import (
    _SAFE_STEM as _SAFE_STEM,
)
from arelis.tools.plot_style import (
    _TABLE_SUFFIXES as _TABLE_SUFFIXES,
)
from arelis.tools.plot_style import (
    _contained as _contained,
)
from arelis.tools.plot_style import (
    _figure_size as _figure_size,
)
from arelis.tools.plot_style import (
    _look_context as _look_context,
)
from arelis.tools.plot_style import (
    _look_rc as _look_rc,
)
from arelis.tools.plot_style import (
    _looks_like_chart_out as _looks_like_chart_out,
)
from arelis.tools.plot_style import (
    _numpy as _numpy,
)
from arelis.tools.plot_style import (
    _parse_look as _parse_look,
)
from arelis.tools.plot_style import (
    _unique_dest as _unique_dest,
)
from arelis.tools.plot_tables import (
    _column as _column,
)
from arelis.tools.plot_tables import (
    _column_labels as _column_labels,
)
from arelis.tools.plot_tables import (
    _load_table as _load_table,
)
from arelis.tools.plot_tables import (
    resolve_table_path,
)
from arelis.workspace import ResolvedPath, WorkspaceRoots

if TYPE_CHECKING:
    import numpy as np


class PlotTool:
    name = "plot"
    description = (
        "Draw a chart from a local table or a short list of numbers and write "
        "a PNG. The file lands in the project's plots/ directory when one "
        "is open, otherwise under outputs/plots/. Actions: "
        "line, scatter, residuals, histogram, bar, subplots. For a "
        "CSV/TSV/Excel file pass path plus column names: x and y for line or "
        "scatter; y alone for histogram; x (categories) and y (values) for bar. "
        "For a tiny series pass xs and ys as comma-separated numbers "
        "(or a JSON/[1,2,3] list; x/y are aliases for xs/ys when there is "
        "no path), or ys alone for histogram, or categories and values "
        "for bar. To draw a "
        "formula (sin(x), x^2) pass expr with xmin and xmax, never type the "
        "numbers out yourself. path= is the table, never the PNG, that name "
        "is out=. histogram takes one numeric series (y or ys) with optional "
        "bins. bar draws categories against values, not a line chart. "
        "subplots combines two or more panels in one figure, pass panels as "
        "comma-separated kinds (e.g. line,histogram) with the same data. "
        "look=poster, paper, or slide is 300 dpi, larger type, a colour-blind "
        "palette, and an SVG and a PDF beside the PNG. "
        "residuals fits a straight line (least squares) and plots data+fit "
        "plus residuals, do not invent a trend or draw an ASCII chart. This "
        "is not Python: do not pass code or matplotlib. Do not use image (Comfy) for data."
    )
    risk = "read"

    @staticmethod
    def _arg_fail(exc: BaseException, *, fail_class: str = "fail:args") -> ToolResult:
        return _arg_error(exc, output=str(exc).strip(), fail_class=fail_class)

    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "line",
                    "scatter",
                    "residuals",
                    "histogram",
                    "bar",
                    "subplots",
                ],
                "description": "Chart kind (default line)",
            },
            "path": {
                "type": "string",
                "description": (
                    "Table file under a workspace root (CSV/TSV/JSON/Excel). "
                    "Not the PNG, that is out="
                ),
            },
            "x": {
                "type": "string",
                "description": (
                    "Column name for the horizontal axis, or (with no path) "
                    "inline x numbers as an alias for xs"
                ),
            },
            "y": {
                "type": "string",
                "description": (
                    "Column name for the vertical axis, or the only column "
                    "for histogram; with no path, inline y numbers as an "
                    "alias for ys"
                ),
            },
            "categories": {
                "type": "string",
                "description": (
                    "Category labels for bar when there is no file "
                    "(comma-separated, or a JSON/list string)"
                ),
            },
            "values": {
                "type": "string",
                "description": (
                    "Numbers for bar when there is no file "
                    "(comma-separated, JSON array, or [1, 2, 3])"
                ),
            },
            "bins": {
                "type": "integer",
                "description": "Bin count for histogram (optional)",
            },
            "panels": {
                "type": "string",
                "description": (
                    "For subplots: comma-separated panel kinds, e.g. "
                    "line,histogram or scatter,bar"
                ),
            },
            "expr": {
                "type": "string",
                "description": (
                    "A one-variable formula to draw, e.g. sin(x) or x^2-3*x. "
                    "Needs xmin and xmax. Use this instead of typing the "
                    "numbers out yourself"
                ),
            },
            "xmin": {
                "type": "string",
                "description": "Start of the range for expr. Accepts pi, 2pi, pi/2",
            },
            "xmax": {
                "type": "string",
                "description": "End of the range for expr. Accepts pi, 2pi, pi/2",
            },
            "samples": {
                "type": "integer",
                "description": "Points to evaluate for expr (default 400)",
            },
            "var": {
                "type": "string",
                "description": "Variable name in expr (default x)",
            },
            "xs": {
                "type": "string",
                "description": (
                    "X numbers when there is no file (comma-separated, "
                    "JSON array, or [1, 2, 3])"
                ),
            },
            "ys": {
                "type": "string",
                "description": (
                    "Y numbers when there is no file (comma-separated, "
                    "JSON array, or [1, 2, 3])"
                ),
            },
            "title": {"type": "string", "description": "Chart title"},
            "xlabel": {"type": "string", "description": "Horizontal axis label"},
            "ylabel": {"type": "string", "description": "Vertical axis label"},
            "out": {
                "type": "string",
                "description": (
                    "Output file name only (png). Lands in the room's plots/ "
                    "folder, or outputs/plots/ in orbit. poster, paper, and "
                    "slide also write svg and pdf beside it"
                ),
            },
            "look": {
                "type": "string",
                "enum": ["default", "poster", "paper", "slide"],
                "description": (
                    "default, poster, paper, or slide. Print looks are 300 dpi "
                    "plus SVG and PDF."
                ),
            },
        },
        "required": [],
    }

    def __init__(
        self,
        workspace: WorkspaceRoots,
        rooms: Any = None,
    ) -> None:
        self.workspace = workspace
        self.rooms = rooms

    def drop_dir(self) -> Path:
        return ensure(outputs_dir() / "plots")

    def room_plots_dir(self) -> Path | None:
        """Project/plots when a room with a live folder is open."""
        room = None if self.rooms is None else self.rooms.active
        if room is None or not room.root or self.workspace is None:
            return None
        entry = self.workspace.root_named(room.root)
        if entry is None:
            return None
        return ensure(entry.path / "plots")

    def out_dir(self) -> tuple[Path, str]:
        """(folder, short where-it-landed note)."""
        room_dir = self.room_plots_dir()
        if room_dir is not None:
            return room_dir, "the project's plots folder"
        room = None if self.rooms is None else self.rooms.active
        if room is not None and room.root:
            return (
                self.drop_dir(),
                "the shared drop tray",
            )
        if room is not None:
            return (
                self.drop_dir(),
                "the shared drop tray",
            )
        return self.drop_dir(), "the shared drop tray (outputs/plots)"

    def preview_path(self, args: dict[str, Any] | None = None) -> Path:
        """Where this call will write, without writing it."""
        args = args or {}
        action = str(args.get("action") or "line").strip().lower()
        if action not in _ACTIONS:
            action = "line"
        folder, _where = self.out_dir()
        return self._dest(args, action, folder)

    async def run(self, **kwargs: Any) -> ToolResult:
        return await asyncio.to_thread(self._run, kwargs)

    def _run(self, kwargs: dict[str, Any]) -> ToolResult:
        kwargs = normalize_plot_args(dict(kwargs))
        try:
            kwargs = _promote_range_args(kwargs)
        except (ValueError, TypeError) as exc:
            return self._arg_fail(exc)
        action = str(kwargs.get("action") or "line").strip().lower()
        if action not in _ACTIONS:
            return self._arg_fail(
                ValueError(
                    "Unknown action. Use line, scatter, residuals, histogram, "
                    "bar, or subplots."
                ),
                fail_class="fail:action",
            )
        try:
            look = _parse_look(kwargs.get("look"))
        except ValueError as exc:
            return self._arg_fail(exc)
        kwargs["look"] = look
        title = str(kwargs.get("title") or "").strip()
        try:
            if action == "histogram":
                values, ylabel, source = self._histogram_series(kwargs)
                xlabel = str(kwargs.get("xlabel") or "").strip() or "bin"
                ylabel = str(kwargs.get("ylabel") or ylabel).strip() or ylabel
                n = len(values)

                def _draw() -> tuple:
                    return self._draw_histogram(
                        values,
                        title=title,
                        xlabel=xlabel,
                        ylabel=ylabel,
                        kwargs=kwargs,
                    )

            elif action == "bar":
                cats, values, xlabel, ylabel, source = self._bar_series(kwargs)
                xlabel = str(kwargs.get("xlabel") or xlabel).strip() or xlabel
                ylabel = str(kwargs.get("ylabel") or ylabel).strip() or ylabel
                n = len(values)

                def _draw() -> tuple:
                    return self._draw_bar(
                        cats,
                        values,
                        title=title,
                        xlabel=xlabel,
                        ylabel=ylabel,
                        kwargs=kwargs,
                    )

            elif action == "subplots":
                draws, source = self._subplot_draws(kwargs)
                _apply_axis_labels(draws, kwargs)
                n = max(len(draw.y) for draw in draws)

                def _draw() -> tuple:
                    return self._draw_subplots(draws, title=title, kwargs=kwargs)

            else:
                path_str = str(kwargs.get("path") or "").strip()
                if path_str and _looks_like_chart_out(path_str):
                    path_str = ""
                exprs = (
                    _split_plot_expressions(kwargs.get("expr")) if not path_str else []
                )
                if len(exprs) > 1 and action in {"line", "scatter"}:
                    lines, lo, hi = self._sample_lines(kwargs, exprs)
                    xlabel = str(kwargs.get("xlabel") or kwargs.get("var") or "x").strip() or "x"
                    ylabel = str(kwargs.get("ylabel") or "").strip() or ", ".join(
                        label for _x, _y, label in lines
                    )
                    n = max(len(x) for x, _y, _label in lines)
                    source = "; ".join(
                        f"{label} over [{lo:g}, {hi:g}]" for _x, _y, label in lines
                    )

                    def _draw() -> tuple:
                        return self._draw_lines(
                            action,
                            lines,
                            title=title,
                            xlabel=xlabel,
                            ylabel=ylabel,
                            kwargs=kwargs,
                        )

                else:
                    x, y, xlabel, ylabel, source = self._series(kwargs)
                    xlabel = str(kwargs.get("xlabel") or xlabel).strip() or xlabel
                    ylabel = str(kwargs.get("ylabel") or ylabel).strip() or ylabel
                    n = len(x)

                    def _draw() -> tuple:
                        return self._draw(
                            action,
                            x,
                            y,
                            title=title,
                            xlabel=xlabel,
                            ylabel=ylabel,
                            kwargs=kwargs,
                        )
        except (ValueError, TypeError, PermissionError, OSError) as exc:
            return self._arg_fail(exc)
        try:
            dest, extra = _draw()
        except ValueError as exc:
            return self._arg_fail(exc, fail_class="fail:draw")
        except Exception as exc:
            return ToolResult(
                ok=False,
                output=f"Could not draw that chart: {exc}",
                data={"fail_class": "fail:other"},
            )
        shown = display_path(dest)
        _folder, where = self.out_dir()
        kind = f"{action}, {n} points"
        if look != "default":
            kind = f"{kind}, {look} look"
        bits = [f"Wrote {shown} ({kind}) in {where}."]
        if extra:
            bits.append(extra)
        bits.append("Open that file, that chart is from this turn, not a picture I imagined.")
        return ToolResult(
            ok=True,
            output=" ".join(bits),
            data={
                "action": action,
                "path": shown,
                "abs_path": str(dest.resolve()),
                "n": n,
                "source": source,
                "where": where,
                "look": look,
                "dpi": 300 if look != "default" else 120,
            },
        )

    def _resolve_table(self, path_str: str) -> ResolvedPath:
        return resolve_table_path(self.workspace, path_str)

    def _series(self, kwargs: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, str, str, str]:
        return build_xy_series(self.workspace, kwargs)

    def _histogram_series(self, kwargs: dict[str, Any]) -> tuple[np.ndarray, str, str]:
        return build_histogram_series(self.workspace, kwargs)

    def _bar_series(
        self, kwargs: dict[str, Any]
    ) -> tuple[list[str], np.ndarray, str, str, str]:
        return build_bar_series(self.workspace, kwargs)

    def _sample_lines(
        self, kwargs: dict[str, Any], exprs: list[str]
    ) -> tuple[list[tuple[Any, Any, str]], float, float]:
        return sample_lines(kwargs, exprs)

    def _subplot_series(
        self, kwargs: dict[str, Any], panels: list[str]
    ) -> tuple[np.ndarray, np.ndarray, list[str] | None, str, str, str]:
        return build_subplot_series(self.workspace, kwargs, panels)

    def _subplot_draws(self, kwargs: dict[str, Any]) -> tuple[list[_PanelDraw], str]:
        return build_subplot_draws(self.workspace, kwargs)

    def _panel_from_spec(
        self, kind: str, spec: dict[str, Any], kwargs: dict[str, Any]
    ) -> _PanelDraw:
        return panel_from_spec(self.workspace, kind, spec, kwargs)

    def _one_panel(self, kind: str, kwargs: dict[str, Any]) -> _PanelDraw:
        return one_panel(self.workspace, kind, kwargs)

    def _draw_histogram(
        self,
        values: np.ndarray,
        *,
        title: str,
        xlabel: str,
        ylabel: str,
        kwargs: dict[str, Any],
    ) -> tuple[Path, str]:
        folder, _where = self.out_dir()
        dest = self._dest(kwargs, "histogram", folder)
        look = str(kwargs.get("look") or "default")
        note = render_histogram(
            dest,
            values,
            title=title,
            xlabel=xlabel,
            ylabel=ylabel,
            look=look,
            bins=kwargs.get("bins"),
        )
        return dest, note

    def _draw_bar(
        self,
        cats: list[str],
        values: np.ndarray,
        *,
        title: str,
        xlabel: str,
        ylabel: str,
        kwargs: dict[str, Any],
    ) -> tuple[Path, str]:
        folder, _where = self.out_dir()
        dest = self._dest(kwargs, "bar", folder)
        look = str(kwargs.get("look") or "default")
        note = render_bar(
            dest,
            cats,
            values,
            title=title,
            xlabel=xlabel,
            ylabel=ylabel,
            look=look,
        )
        return dest, note

    def _draw_subplots(
        self,
        draws: list[_PanelDraw],
        *,
        title: str,
        kwargs: dict[str, Any],
    ) -> tuple[Path, str]:
        folder, _where = self.out_dir()
        dest = self._dest(kwargs, "subplots", folder)
        look = str(kwargs.get("look") or "default")
        panels_note = render_subplots(
            dest,
            draws,
            title=title,
            look=look,
            bins=kwargs.get("bins"),
        )
        return dest, panels_note

    def _draw(
        self,
        action: str,
        x: np.ndarray,
        y: np.ndarray,
        *,
        title: str,
        xlabel: str,
        ylabel: str,
        kwargs: dict[str, Any],
    ) -> tuple[Path, str]:
        folder, _where = self.out_dir()
        dest = self._dest(kwargs, action, folder)
        look = str(kwargs.get("look") or "default")
        extra = render_xy(
            dest,
            action,
            x,
            y,
            title=title,
            xlabel=xlabel,
            ylabel=ylabel,
            look=look,
        )
        return dest, extra

    def _draw_lines(
        self,
        action: str,
        lines: list[tuple[Any, Any, str]],
        *,
        title: str,
        xlabel: str,
        ylabel: str,
        kwargs: dict[str, Any],
    ) -> tuple[Path, str]:
        """Several expressions on one chart. No new argument: expr already held them."""
        folder, _where = self.out_dir()
        dest = self._dest(kwargs, action, folder)
        look = str(kwargs.get("look") or "default")
        extra = render_lines(
            dest,
            action,
            lines,
            title=title,
            xlabel=xlabel,
            ylabel=ylabel,
            look=look,
        )
        return dest, extra

    def _dest(self, kwargs: dict[str, Any], action: str, folder: Path) -> Path:
        raw = str(kwargs.get("out") or "").strip().replace("\\", "/")
        leaf = Path(raw).name if raw else f"plot-{action}.png"
        stem = _SAFE_STEM.sub("-", Path(leaf).stem).strip(".-") or f"plot-{action}"
        suffix = Path(leaf).suffix.lower() if raw else ".png"
        if suffix not in {".png", ".pdf"}:
            suffix = ".png"
        dest = _unique_dest(folder, stem, suffix)
        if not _contained(dest, folder):
            dest = _unique_dest(folder, f"plot-{action}", ".png")
        return dest
