"""Table path resolution and DataFrame/column loading for PlotTool."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from arelis.core.cell_work import resolve_cell_work_file
from arelis.core.document_refs import resolve_drop_file, resolve_reported_document_path
from arelis.tools.analyze import frame_from_numpy
from arelis.tools.plot_style import (
    _MAX_ROWS,
    _TABLE_SUFFIXES,
    _numpy,
    _pandas,
)
from arelis.workspace import ResolvedPath, WorkspaceRoots

if TYPE_CHECKING:
    import numpy as np
    import pandas as pd


def resolve_table_path(workspace: WorkspaceRoots, path_str: str) -> ResolvedPath:
    """This turn's cell work folder, then workspace, then the drop tray.

    Same order as analyze. Cell writes land under outputs/work/<id>/.
    Document writes still land in the drop tray, which sits outside the
    project, so a bare workspace read joins that string onto the project
    and misses the file. Parent segments are refused by the reported-path
    check, same as analyze.
    """
    work = resolve_cell_work_file(path_str, suffixes=set(_TABLE_SUFFIXES))
    if work:
        path = Path(work)
        return ResolvedPath(path=path, root_name="outputs", root=path.parent)
    try:
        hit = workspace.resolve_read(path_str)
    except Exception as first:
        drop = resolve_drop_file(path_str, suffixes=set(_TABLE_SUFFIXES))
        if drop:
            path = Path(drop)
            return ResolvedPath(path=path, root_name="outputs", root=path.parent)
        raise first
    if hit.path.is_file():
        return hit
    reported = resolve_reported_document_path(path_str)
    if reported:
        path = Path(reported)
        return ResolvedPath(path=path, root_name="outputs", root=path.parent)
    drop = resolve_drop_file(path_str, suffixes=set(_TABLE_SUFFIXES))
    if drop:
        path = Path(drop)
        return ResolvedPath(path=path, root_name="outputs", root=path.parent)
    return hit


def _column_labels(frame: pd.DataFrame, name: str) -> list[str]:
    if name not in frame.columns:
        cols = ", ".join(str(c) for c in frame.columns[:12])
        raise ValueError(f"No column {name!r}. Columns: {cols}.")
    return [str(v) for v in frame[name].tolist()]


def _first_data_line(path: Path) -> str:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for _ in range(40):
                line = handle.readline()
                if not line:
                    break
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    return stripped
    except OSError:
        return ""
    return ""


def _whitespace_text(path: Path) -> bool:
    """True when the table is spaces, not commas or tabs."""
    line = _first_data_line(path)
    if not line:
        return False
    return "," not in line and ";" not in line and "\t" not in line


def _frame_from_whitespace(path: Path) -> pd.DataFrame:
    """np.loadtxt, then genfromtxt, then the same 1-D / 2-D frame npy uses."""
    np = _numpy()
    pd = _pandas()
    try:
        data = np.loadtxt(path)
    except Exception:
        # loadtxt is strict; genfromtxt still reads a ragged or commented file.
        data = np.genfromtxt(path)
    data = np.asarray(data)
    names = getattr(data.dtype, "names", None)
    if names:
        return pd.DataFrame(data).head(_MAX_ROWS)
    if data.ndim == 0:
        data = np.atleast_1d(data)
    if data.ndim == 1:
        return pd.DataFrame({"value": data[:_MAX_ROWS]})
    if data.ndim == 2:
        frame = pd.DataFrame(data[:_MAX_ROWS])
        frame.columns = [str(c) for c in frame.columns]
        return frame
    raise ValueError("text table needs a 1-D or 2-D array")


def _csv_header_name(name: object) -> str:
    """numpy savetxt writes header='m,c' as '# m,c'. Plot needs 'm'."""
    text = str(name)
    if text.startswith("# "):
        return text[2:]
    if text.startswith("#"):
        return text[1:]
    return text


def _load_table(path: Path) -> pd.DataFrame:
    pd = _pandas()
    suffix = path.suffix.lower()
    if suffix in {".npy", ".npz"}:
        return frame_from_numpy(path)
    if suffix == ".txt" or (suffix == ".csv" and _whitespace_text(path)):
        return _frame_from_whitespace(path)
    if suffix == ".csv":
        frame = pd.read_csv(path, nrows=_MAX_ROWS)
        frame.columns = [_csv_header_name(c) for c in frame.columns]
        return frame
    if suffix in {".tsv", ".tab"}:
        return pd.read_csv(path, sep="\t", nrows=_MAX_ROWS)
    if suffix == ".json":
        return pd.read_json(path).head(_MAX_ROWS)
    try:
        return pd.read_excel(path, nrows=_MAX_ROWS)
    except ImportError as exc:
        raise ValueError(
            "Excel needs an extra reader that is not in the default install. "
            "Save the sheet as CSV and plot that."
        ) from exc


def _column(frame: pd.DataFrame, name: str) -> np.ndarray:
    pd = _pandas()
    if name not in frame.columns:
        cols = ", ".join(str(c) for c in frame.columns[:12])
        raise ValueError(f"No column {name!r}. Columns: {cols}.")
    series = pd.to_numeric(frame[name], errors="coerce")
    return series.to_numpy(dtype=float)
