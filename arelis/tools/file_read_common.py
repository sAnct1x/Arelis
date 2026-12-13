"""Shared types, constants, format detection, and preview/markdown helpers for file_read."""

from __future__ import annotations

import hashlib
import io
import math
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

# Excel's row limit, less the header. csv uses the same cap so the two
# targets of one conversion always hold the same rows.
MAX_TABLE_ROWS = 1_048_575
_PREVIEW_ROWS = 20
_SHEET_ROWS = 200
_MAX_FORMULAS = 20
_MAX_ATTRS = 24
_MAX_PREVIEWS = 3
_STATS_SAMPLE = 10_000_000
# Classic NetCDF header ceilings (netCDF NC_MAX_* for dims/vars/name;
# attrs and payload capped so a crafted file cannot hang or allocate).
_NC_MAX_DIMS = 1024
_NC_MAX_ATTRS = 8192
_NC_MAX_VARS = 8192
_NC_MAX_NAME = 256
_NC_MAX_VAR_DIMS = 1024
_NC_MAX_ATTR_BYTES = 4 * 1024 * 1024

_SUFFIX_KIND: dict[str, str] = {
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".csv": "csv",
    ".tsv": "csv",
    ".tab": "csv",
    ".md": "md",
    ".markdown": "md",
    ".txt": "md",
    ".tex": "tex",
    ".fits": "fits",
    ".fit": "fits",
    ".fts": "fits",
    ".h5": "hdf5",
    ".hdf5": "hdf5",
    ".he5": "hdf5",
    ".hdf": "hdf5",
    ".nc": "netcdf",
    ".nc4": "netcdf",
    ".cdf": "netcdf",
}
SUFFIXES = frozenset(_SUFFIX_KIND)
_HDF5_MAGIC = b"\x89HDF\r\n\x1a\n"


class ReadError(ValueError):
    """A file this module was asked for and could not read, said plainly."""


@dataclass
class Table:
    """One table out of a file. ``rows(limit)`` opens the file and streams."""

    name: str
    columns: list[str]
    total: int
    rows: Callable[[int], Iterator[list[Any]]]
    note: str = ""


@dataclass
class Described:
    body: str
    previews: list[str] = field(default_factory=list)


def kind_of(path: Path) -> str | None:
    """Content first, suffix second. A NetCDF-4 file is HDF5 inside."""
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        head = b""
    suffix = path.suffix.lower()
    if head.startswith(b"CDF") and head[3:4] in {b"\x01", b"\x02", b"\x05"}:
        return "netcdf"
    if head.startswith(_HDF5_MAGIC):
        return "netcdf" if _SUFFIX_KIND.get(suffix) == "netcdf" else "hdf5"
    if head.startswith(b"SIMPLE  ="):
        return "fits"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as zf:
                if "xl/workbook.xml" in zf.namelist():
                    return "xlsx"
        except (OSError, zipfile.BadZipFile):
            return None
        return None
    return _SUFFIX_KIND.get(suffix)


def split_selector(raw: str, exists: Callable[[str], bool]) -> tuple[str, str]:
    """``data.h5#/obs/flux`` -> (``data.h5``, ``/obs/flux``).

    A ``#`` that is part of a real file name stays in the name.
    """
    text = (raw or "").strip()
    if "#" not in text or exists(text):
        return text, ""
    head, _, tail = text.rpartition("#")
    return head, tail.strip()


def _py(value: Any) -> Any:
    """numpy scalar or bytes to a plain value csv and openpyxl both take."""
    if isinstance(value, np.ndarray):
        if value.dtype.kind in "SU" and value.ndim == 1:
            return "".join(_py(v) for v in value.tolist()).rstrip("\x00 ")
        return " ".join(str(_py(v)) for v in value.ravel().tolist())
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").rstrip("\x00 ")
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _fmt(value: Any) -> str:
    value = _py(value)
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _stats(data: Any) -> str:
    try:
        arr = np.asarray(data)
        if arr.dtype.kind not in "iufb" or arr.size == 0:
            return ""
        flat = arr.ravel()[:_STATS_SAMPLE].astype("float64", copy=False)
        finite = flat[np.isfinite(flat)]
        if finite.size == 0:
            return "all values missing"
        sampled = " (first 10M values)" if arr.size > _STATS_SAMPLE else ""
        return (
            f"min {finite.min():.6g}, max {finite.max():.6g}, "
            f"mean {finite.mean():.6g}{sampled}"
        )
    except Exception:
        # Stats are a hint beside the data; an odd dtype just goes without them.
        return ""


def _attr_lines(attrs: dict[str, Any], indent: str = "  ") -> list[str]:
    lines = []
    for idx, (key, value) in enumerate(attrs.items()):
        if idx >= _MAX_ATTRS:
            lines.append(f"{indent}... {len(attrs) - _MAX_ATTRS} more")
            break
        text = _fmt(value)
        if len(text) > 120:
            text = text[:117] + "..."
        lines.append(f"{indent}{key}: {text}")
    return lines


def _preview_png(arr: Any, dest: Path, title: str, *, origin: str) -> str:
    """Quick-look image of 2-D data, 1st to 99th percentile stretch."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    from matplotlib.figure import Figure

    data = np.asarray(arr)
    if data.dtype.kind not in "iufb":
        return ""
    # Peel extra axes before the float64 copy so a cube cannot OOM.
    while data.ndim > 2:
        data = data[0]
    data = data.astype("float64")
    finite = data[np.isfinite(data)]
    if finite.size == 0:
        return ""
    lo, hi = np.percentile(finite, [1.0, 99.0])
    if hi <= lo:
        lo, hi = float(finite.min()), float(finite.max()) or 1.0
    fig = Figure(figsize=(6, 5), dpi=100)
    ax = fig.add_subplot(1, 1, 1)
    shown = ax.imshow(data, origin=origin, cmap="gray", vmin=lo, vmax=hi, aspect="auto")
    fig.colorbar(shown, ax=ax)
    ax.set_title(title[:60])
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(dest)
    return str(dest)


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()[:8]


def _safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.") or "data"


def _lead(shape: tuple[int, ...], values: int) -> int | None:
    """Leading rows holding about ``values`` values, or None for all of it."""
    if not shape or int(np.prod(shape, dtype=np.int64)) <= values:
        return None
    per_row = max(1, int(np.prod(shape[1:], dtype=np.int64)))
    return max(1, -(-values // per_row))


def _matrix_heads(arr: Any) -> tuple[list[str], int]:
    """2-D: one row per image row. Other shapes: one row per value."""
    if arr.ndim == 1:
        return ["value"], int(arr.shape[0])
    if arr.ndim == 2:
        return [f"c{i}" for i in range(arr.shape[1])], int(arr.shape[0])
    return [f"i{d}" for d in range(arr.ndim)] + ["value"], int(arr.size)


def _matrix_rows(arr: Any, limit: int) -> Iterator[list[Any]]:
    if arr.ndim == 1:
        for value in arr[:limit]:
            yield [_py(value)]
    elif arr.ndim == 2:
        for row in arr[:limit]:
            yield [_py(v) for v in row]
    else:
        for n, index in enumerate(np.ndindex(arr.shape)):
            if n >= limit:
                return
            yield [*index, _py(arr[index])]


_TEX_HEAD = [
    (re.compile(r"\\section\*?\{([^}]*)\}"), "# "),
    (re.compile(r"\\subsection\*?\{([^}]*)\}"), "## "),
    (re.compile(r"\\subsubsection\*?\{([^}]*)\}"), "### "),
]


def tex_to_markdown(source: str) -> tuple[str, str]:
    """(title, markdown) from LaTeX source. Structure, not typesetting.

    Sections become headings, itemize/enumerate become bullets, display math
    stays as $$...$$ so document writes it the way it writes any equation.
    """
    text = source.replace("\r\n", "\n")
    text = re.sub(r"(?<!\\)%.*", "", text)
    title_match = re.search(r"\\title\{([^}]*)\}", text)
    title = title_match.group(1).strip() if title_match else ""
    body_match = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", text, re.S)
    if body_match:
        text = body_match.group(1)
    text = re.sub(r"\\(?:maketitle|tableofcontents|newpage|clearpage|centering)\b", "", text)
    text = re.sub(r"\\(?:label|ref|cite|eqref)\{[^}]*\}", "", text)
    for pattern, mark in _TEX_HEAD:
        text = pattern.sub(lambda m, mark=mark: f"\n\n{mark}{m.group(1).strip()}\n\n", text)
    text = re.sub(
        r"\\begin\{(equation|align|gather|displaymath)\*?\}(.*?)\\end\{\1\*?\}",
        lambda m: f"\n\n$${m.group(2).strip()}$$\n\n",
        text,
        flags=re.S,
    )
    text = re.sub(r"\\\[(.*?)\\\]", lambda m: f"\n\n$${m.group(1).strip()}$$\n\n", text, flags=re.S)
    text = re.sub(r"\\begin\{(?:itemize|enumerate)\}", "\n\n", text)
    text = re.sub(r"\\end\{(?:itemize|enumerate)\}", "\n\n", text)
    text = re.sub(r"\s*\\item\s+", "\n- ", text)
    text = re.sub(r"\\textbf\{([^}]*)\}", r"**\1**", text)
    text = re.sub(r"\\(?:textit|emph|texttt|underline)\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\begin\{[a-zA-Z*]+\}(?:\[[^\]]*\])?|\\end\{[a-zA-Z*]+\}", "", text)
    lines = [ln.strip() for ln in text.split("\n")]
    joined = "\n".join(lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined).strip()
    return title, joined


def markdown_table(tab: Table, limit: int) -> str:
    """The first ``limit`` rows as a markdown table, for pdf, docx and md."""
    buf = io.StringIO()
    width = len(tab.columns) or 1
    heads = tab.columns or ["value"]
    buf.write("| " + " | ".join(h.replace("|", "/") for h in heads) + " |\n")
    buf.write("|" + "---|" * width + "\n")
    for row in tab.rows(limit):
        cells = [_fmt(v).replace("|", "/") for v in row]
        buf.write("| " + " | ".join(cells) + " |\n")
    return buf.getvalue()
