"""Pure Matplotlib figure renderers for PlotTool."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from arelis.paths import display_path, ensure
from arelis.tools.plot_parse import _parse_bins
from arelis.tools.plot_style import (
    _COLORBLIND,
    _figure_size,
    _look_context,
    _mark_color,
    _numpy,
    _open_figure,
    _pandas,
    _save_figure,
    _stroke,
)

if TYPE_CHECKING:
    import numpy as np


class _PanelDraw:
    """One panel's own series. Shared charts copy the same arrays onto each."""

    def __init__(
        self,
        kind: str,
        x: Any,
        y: Any,
        cats: list[str] | None,
        xlabel: str,
        ylabel: str,
    ) -> None:
        self.kind = kind
        self.x = x
        self.y = y
        self.cats = cats
        self.xlabel = xlabel
        self.ylabel = ylabel


def _apply_axis_labels(draws: list[_PanelDraw], kwargs: dict[str, Any]) -> None:
    xlabel = str(kwargs.get("xlabel") or "").strip()
    ylabel = str(kwargs.get("ylabel") or "").strip()
    if not xlabel and not ylabel:
        return
    for draw in draws:
        if xlabel:
            draw.xlabel = xlabel
        if ylabel:
            draw.ylabel = ylabel


def _subplot_grid(n: int) -> tuple[int, int]:
    if n == 2:
        return 1, 2
    if n == 3:
        return 1, 3
    return 2, 2


def _draw_panel(
    ax: Any,
    kind: str,
    x: np.ndarray,
    y: np.ndarray,
    *,
    cats: list[str] | None,
    bins: int | None,
    xlabel: str,
    ylabel: str,
    look: str = "default",
) -> None:
    color = _mark_color(look)
    width, marker = _stroke(look)
    if kind == "histogram":
        ax.hist(y, bins=bins, edgecolor="0.3", linewidth=0.6, **color)
        ax.set_xlabel(ylabel or "value")
        ax.set_ylabel("count")
        ax.grid(True, alpha=0.3, axis="y")
        return
    if kind == "bar":
        labels = cats if cats is not None else [str(v) for v in x]
        np = _numpy()
        positions = np.arange(len(y))
        ax.bar(positions, y, width=0.65, edgecolor="0.3", linewidth=0.6, **color)
        ax.set_xticks(positions)
        ax.set_xticklabels(labels[: len(y)])
        ax.set_xlabel(xlabel or "category")
        ax.set_ylabel(ylabel or "value")
        ax.grid(True, alpha=0.3, axis="y")
        return
    if kind == "scatter":
        ax.scatter(x, y, s=18 if look == "default" else 28, alpha=0.85, **color)
    else:
        ax.plot(x, y, marker="o", linewidth=width, markersize=marker, **color)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(True, alpha=0.3)


def _residuals_figure(
    dest: Path,
    x: np.ndarray,
    y: np.ndarray,
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    look: str = "default",
) -> str:
    if len(x) < 3:
        raise ValueError("residuals needs at least three numeric points.")
    np = _numpy()
    pd = _pandas()
    slope, intercept = np.polyfit(x, y, 1)
    yhat = slope * x + intercept
    resid = y - yhat
    ss_res = float(np.sum(resid**2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    fit_color = "C1" if look == "default" else _COLORBLIND[1]
    with _look_context(look):
        fig = _open_figure(_figure_size(look, tall=True), look)
        ax = fig.add_subplot(211)
        ax.scatter(
            x,
            y,
            s=18 if look == "default" else 28,
            alpha=0.85,
            label="data",
            **_mark_color(look),
        )
        order = np.argsort(x)
        ax.plot(x[order], yhat[order], color=fit_color, label="fit")
        ax.set_title(title or "Fit")
        ax.set_ylabel(ylabel)
        ax.legend(frameon=False)
        ax.grid(True, alpha=0.3)
        bx = fig.add_subplot(212, sharex=ax)
        bx.axhline(0.0, color="0.5", linewidth=0.8)
        bx.scatter(
            x,
            resid,
            s=18 if look == "default" else 28,
            alpha=0.85,
            **_mark_color(look),
        )
        bx.set_xlabel(xlabel)
        bx.set_ylabel("residual")
        bx.grid(True, alpha=0.3)
        fig.tight_layout()
        note = _save_figure(fig, dest, look)
    table = dest.with_suffix(".csv")
    pd.DataFrame({"x": x, "y": y, "yhat": yhat, "residual": resid}).to_csv(table, index=False)
    shown = display_path(table)
    text = (
        f"Least-squares line y = {slope:.6g} x + {intercept:.6g}; "
        f"R^2 = {r2:.4f}. Residuals table: {shown}."
    )
    if note:
        text = f"{text} {note}"
    return text


def render_histogram(
    dest: Path,
    values: np.ndarray,
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    look: str,
    bins: Any,
) -> str:
    ensure(dest.parent)
    parsed_bins = _parse_bins(bins)
    with _look_context(look):
        fig = _open_figure(_figure_size(look), look)
        ax = fig.add_subplot(111)
        ax.hist(
            values,
            bins=parsed_bins,
            edgecolor="0.3",
            linewidth=0.6,
            **_mark_color(look),
        )
        if title:
            ax.set_title(title)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel or "count")
        ax.grid(True, alpha=0.3, axis="y")
        fig.tight_layout()
        return _save_figure(fig, dest, look)


def render_bar(
    dest: Path,
    cats: list[str],
    values: np.ndarray,
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    look: str,
) -> str:
    ensure(dest.parent)
    with _look_context(look):
        fig = _open_figure(_figure_size(look), look)
        ax = fig.add_subplot(111)
        positions = _numpy().arange(len(cats))
        ax.bar(
            positions,
            values,
            width=0.65,
            edgecolor="0.3",
            linewidth=0.6,
            **_mark_color(look),
        )
        ax.set_xticks(positions)
        ax.set_xticklabels(cats, rotation=0 if len(cats) <= 6 else 25, ha="center")
        if title:
            ax.set_title(title)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.grid(True, alpha=0.3, axis="y")
        fig.tight_layout()
        return _save_figure(fig, dest, look)


def render_subplots(
    dest: Path,
    draws: list[_PanelDraw],
    *,
    title: str,
    look: str,
    bins: Any,
) -> str:
    ensure(dest.parent)
    rows, cols = _subplot_grid(len(draws))
    parsed_bins = _parse_bins(bins)
    with _look_context(look):
        fig = _open_figure((4.2 * cols, 4.0 * rows), look)
        for idx, draw in enumerate(draws):
            ax = fig.add_subplot(rows, cols, idx + 1)
            _draw_panel(
                ax,
                draw.kind,
                draw.x,
                draw.y,
                cats=draw.cats,
                bins=parsed_bins,
                xlabel=draw.xlabel,
                ylabel=draw.ylabel,
                look=look,
            )
        if title:
            fig.suptitle(title)
        fig.tight_layout()
        note = _save_figure(fig, dest, look)
    panels_note = f"Panels: {', '.join(draw.kind for draw in draws)}."
    if note:
        panels_note = f"{panels_note} {note}"
    return panels_note


def render_xy(
    dest: Path,
    action: str,
    x: np.ndarray,
    y: np.ndarray,
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    look: str,
) -> str:
    ensure(dest.parent)
    if action == "residuals":
        return _residuals_figure(
            dest, x, y, title=title, xlabel=xlabel, ylabel=ylabel, look=look
        )
    width, marker = _stroke(look)
    with _look_context(look):
        fig = _open_figure(_figure_size(look), look)
        ax = fig.add_subplot(111)
        if action == "scatter":
            ax.scatter(
                x,
                y,
                s=18 if look == "default" else 28,
                alpha=0.85,
                **_mark_color(look),
            )
        else:
            ax.plot(
                x,
                y,
                marker="o",
                linewidth=width,
                markersize=marker,
                **_mark_color(look),
            )
        if title:
            ax.set_title(title)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.grid(True, alpha=0.3)
        fig.tight_layout()
        return _save_figure(fig, dest, look)


def render_lines(
    dest: Path,
    action: str,
    lines: list[tuple[Any, Any, str]],
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    look: str,
) -> str:
    ensure(dest.parent)
    width, marker = _stroke(look)
    with _look_context(look):
        fig = _open_figure(_figure_size(look), look)
        ax = fig.add_subplot(111)
        for index, (x, y, label) in enumerate(lines):
            style = _mark_color(look, index)
            if action == "scatter":
                ax.scatter(
                    x,
                    y,
                    s=18 if look == "default" else 28,
                    alpha=0.85,
                    label=label,
                    **style,
                )
            else:
                ax.plot(
                    x,
                    y,
                    marker="o",
                    linewidth=width,
                    markersize=marker,
                    label=label,
                    **style,
                )
        if len(lines) > 1:
            ax.legend()
        if title:
            ax.set_title(title)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.grid(True, alpha=0.3)
        fig.tight_layout()
        return _save_figure(fig, dest, look)
