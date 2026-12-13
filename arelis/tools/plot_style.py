"""Plot constants, lazy scientific imports, looks/palettes, and figure/save helpers."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

_ACTIONS = frozenset({"line", "scatter", "residuals", "histogram", "bar", "subplots"})
_LOOKS = ("default", "poster", "paper", "slide")
# Okabe-Ito. Black is left out so a line does not vanish into the axes.
_COLORBLIND = (
    "#0072B2",
    "#E69F00",
    "#009E73",
    "#D55E00",
    "#CC79A7",
    "#56B4E9",
    "#F0E442",
)
# title, axis label, tick. All larger than Matplotlib's 12 / 10 / 10.
# Default is the chat PNG: 8 in by 5 in at 120 dpi (960x600). Those stock
# sizes vanish when the bubble shrinks the file, so default type is closer
# to a poster than to the library.
_LOOK_FONTS = {
    "default": (20, 18, 16),
    "poster": (22, 18, 16),
    "paper": (16, 14, 12),
    "slide": (26, 20, 18),
}
_SUBPLOT_KINDS = frozenset({"line", "scatter", "histogram", "bar"})
_MAX_SUBPLOTS = 4
_MAX_ROWS = 20_000
_MAX_INLINE = 2_000
_TABLE_SUFFIXES = {".csv", ".tsv", ".tab", ".json", ".xlsx", ".xls", ".npy", ".npz", ".txt"}
_CHART_OUT_SUFFIXES = {".png", ".pdf", ".jpg", ".jpeg", ".webp", ".svg"}
_SAFE_STEM = re.compile(r"[^a-zA-Z0-9._-]+")

_np_mod: Any = None
_pd_mod: Any = None


def _numpy() -> Any:
    global _np_mod
    if _np_mod is None:
        import numpy as np

        _np_mod = np
    return _np_mod


def _pandas() -> Any:
    global _pd_mod
    if _pd_mod is None:
        import pandas as pd

        _pd_mod = pd
    return _pd_mod


def _figure() -> tuple[Any, Any]:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    return Figure, FigureCanvasAgg


def _parse_look(raw: Any) -> str:
    look = str(raw or "default").strip().lower()
    if not look:
        return "default"
    if look not in _LOOKS:
        raise ValueError("look must be default, poster, paper, or slide.")
    return look


def _look_rc(look: str) -> dict[str, Any]:
    title, label, tick = _LOOK_FONTS[look]
    fonts = {
        "font.size": tick,
        "axes.titlesize": title,
        "axes.labelsize": label,
        "xtick.labelsize": tick,
        "ytick.labelsize": tick,
        "legend.fontsize": label,
    }
    if look == "default":
        return fonts
    from cycler import cycler

    return {
        **fonts,
        "axes.prop_cycle": cycler(color=list(_COLORBLIND)),
    }


@contextmanager
def _look_context(look: str) -> Iterator[None]:
    from matplotlib import rc_context

    with rc_context(cast(Any, _look_rc(look))):
        yield


def _figure_size(look: str, *, tall: bool = False) -> tuple[float, float]:
    """Inches. Poster keeps the screen size so 300 dpi is the only scale-up."""
    if look == "paper":
        return (6.5, 5.8) if tall else (6.5, 4.2)
    if look == "slide":
        return (13.333, 7.5)
    return (8.0, 7.0) if tall else (8.0, 5.0)


def _open_figure(figsize: tuple[float, float], look: str) -> Any:
    figure_cls, canvas_cls = _figure()
    dpi = 300 if look != "default" else 120
    fig = figure_cls(figsize=figsize, dpi=dpi)
    canvas_cls(fig)
    return fig


def _mark_color(look: str, index: int = 0) -> dict[str, str]:
    if look == "default":
        return {}
    return {"color": _COLORBLIND[index % len(_COLORBLIND)]}


def _stroke(look: str) -> tuple[float, float]:
    """Line width and marker size. Print looks are heavier so they read across a room."""
    if look in {"poster", "slide"}:
        return 2.0, 5.5
    if look == "paper":
        return 1.6, 4.0
    return 1.4, 3.5


def _save_figure(fig: Any, dest: Path, look: str) -> str:
    """Write the PNG (or the asked suffix) and, for a print look, SVG and PDF."""
    dpi = 300 if look != "default" else 120
    fig.savefig(dest, dpi=dpi)
    if look == "default":
        return ""
    names: list[str] = []
    for suffix in (".svg", ".pdf"):
        sibling = dest.with_suffix(suffix)
        if sibling.resolve() == dest.resolve():
            continue
        fig.savefig(sibling, dpi=dpi)
        names.append(sibling.name)
    if dest.suffix.lower() != ".png":
        png = dest.with_suffix(".png")
        if png.resolve() != dest.resolve():
            fig.savefig(png, dpi=dpi)
            names.append(png.name)
    if not names:
        return ""
    return f"Also wrote {', '.join(names)} at 300 dpi ({look} look)."


def _unique_dest(directory: Path, stem: str, suffix: str) -> Path:
    candidate = directory / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    n = 2
    while True:
        alt = directory / f"{stem}-{n}{suffix}"
        if not alt.exists():
            return alt
        n += 1


def _looks_like_chart_out(path_str: str) -> bool:
    """True when path= was used as the PNG name (a 9B mix-up)."""
    leaf = Path(str(path_str).replace("\\", "/")).name
    return Path(leaf).suffix.lower() in _CHART_OUT_SUFFIXES


def _contained(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except (ValueError, OSError):
        return False
