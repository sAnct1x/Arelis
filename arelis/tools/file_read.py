"""Read the file types doc_extract and document from_path= share.

PDF, Word and PowerPoint keep their own readers (doc_extract, office_text).
This module adds spreadsheets (xlsx, csv, tsv), markdown and plain text,
LaTeX source, and science data: FITS (astropy), HDF5 and NetCDF-4 (h5py),
and classic NetCDF-3 (a small reader here, so no second HDF5 stack).

Two things come out of a file:

* ``describe`` is what the model reads: a header summary plus a capped
  preview, and a quick-look PNG for 2-D data.
* ``table`` is the data itself for conversion to csv or xlsx. Rows stream
  from the file, so a large table is never held as Python lists.

A selector after ``#`` picks a part: a sheet name, a FITS HDU index or
EXTNAME, an HDF5 dataset or group path, or a NetCDF variable name.
"""

from __future__ import annotations

from pathlib import Path

from arelis.tools.file_read_common import (
    _HDF5_MAGIC,
    _MAX_ATTRS,
    _MAX_FORMULAS,
    _MAX_PREVIEWS,
    _NC_MAX_ATTR_BYTES,
    _NC_MAX_ATTRS,
    _NC_MAX_DIMS,
    _NC_MAX_NAME,
    _NC_MAX_VAR_DIMS,
    _NC_MAX_VARS,
    _PREVIEW_ROWS,
    _SHEET_ROWS,
    _STATS_SAMPLE,
    _SUFFIX_KIND,
    _TEX_HEAD,
    MAX_TABLE_ROWS,
    SUFFIXES,
    Described,
    ReadError,
    Table,
    _attr_lines,
    _digest,
    _fmt,
    _lead,
    _matrix_heads,
    _matrix_rows,
    _preview_png,
    _py,
    _safe_name,
    _stats,
    kind_of,
    markdown_table,
    split_selector,
    tex_to_markdown,
)
from arelis.tools.file_read_science import (
    _FITS_PLUMBING,
    _H5_PLUMBING,
    _NC_TYPES,
    _ClassicNetCDF,
    _close_all,
    _describe_fits,
    _describe_hdf5,
    _describe_netcdf,
    _fits_open,
    _fits_pick,
    _fits_table,
    _h5_head,
    _h5_read,
    _hdf5_plan,
    _hdf5_table,
    _head,
    _is_coord,
    _join_chars,
    _netcdf_table,
    _netcdf_vars,
    _pick_var,
    _unpack,
    _Var,
)
from arelis.tools.file_read_tabular import (
    _NUMBER,
    _csv_dialect,
    _csv_table,
    _describe_csv,
    _describe_xlsx,
    _read_text,
    _xlsx_pick,
    _xlsx_rows,
    _xlsx_sheets,
    _xlsx_table,
    typed,
)


def describe(path: Path, kind: str, preview_dir: Path | None) -> Described:
    """Text for the model. ``preview_dir`` None skips quick-look images."""
    try:
        if kind == "xlsx":
            return Described(_describe_xlsx(path))
        if kind == "csv":
            return Described(_describe_csv(path))
        if kind in {"md", "tex"}:
            return Described(_read_text(path).strip())
        dest = None
        if preview_dir is not None:
            dest = preview_dir / f"{_safe_name(path.stem)}_{_digest(path)}"
        if kind == "fits":
            return _describe_fits(path, dest)
        if kind == "netcdf":
            return _describe_netcdf(path, dest)
        if kind == "hdf5":
            return _describe_hdf5(path, dest)
    except ReadError:
        raise
    except ImportError as exc:
        raise ReadError(f"A reader for {kind} is not installed ({exc.name}).") from exc
    except Exception as exc:
        raise ReadError(f"Could not read {path.name} as {kind}: {exc}") from exc
    raise ReadError(f"No reader for {kind}.")


def table(path: Path, kind: str, selector: str = "") -> Table:
    """The data for csv or xlsx output."""
    try:
        if kind == "csv":
            return _csv_table(path)
        if kind == "xlsx":
            return _xlsx_table(path, selector)
        if kind == "fits":
            return _fits_table(path, selector)
        if kind == "netcdf":
            return _netcdf_table(path, selector)
        if kind == "hdf5":
            return _hdf5_table(path, selector)
    except ReadError:
        raise
    except ImportError as exc:
        raise ReadError(f"A reader for {kind} is not installed ({exc.name}).") from exc
    except Exception as exc:
        raise ReadError(f"Could not read a table from {path.name}: {exc}") from exc
    raise ReadError(f"{kind} is not a table format.")


__all__ = [
    "MAX_TABLE_ROWS",
    "SUFFIXES",
    "_FITS_PLUMBING",
    "_H5_PLUMBING",
    "_HDF5_MAGIC",
    "_MAX_ATTRS",
    "_MAX_FORMULAS",
    "_MAX_PREVIEWS",
    "_NC_MAX_ATTRS",
    "_NC_MAX_ATTR_BYTES",
    "_NC_MAX_DIMS",
    "_NC_MAX_NAME",
    "_NC_MAX_VARS",
    "_NC_MAX_VAR_DIMS",
    "_NC_TYPES",
    "_NUMBER",
    "_PREVIEW_ROWS",
    "_SHEET_ROWS",
    "_STATS_SAMPLE",
    "_SUFFIX_KIND",
    "_TEX_HEAD",
    "Described",
    "ReadError",
    "Table",
    "_ClassicNetCDF",
    "_Var",
    "_attr_lines",
    "_close_all",
    "_csv_dialect",
    "_csv_table",
    "_describe_csv",
    "_describe_fits",
    "_describe_hdf5",
    "_describe_netcdf",
    "_describe_xlsx",
    "_digest",
    "_fits_open",
    "_fits_pick",
    "_fits_table",
    "_fmt",
    "_h5_head",
    "_h5_read",
    "_hdf5_plan",
    "_hdf5_table",
    "_head",
    "_is_coord",
    "_join_chars",
    "_lead",
    "_matrix_heads",
    "_matrix_rows",
    "_netcdf_table",
    "_netcdf_vars",
    "_pick_var",
    "_preview_png",
    "_py",
    "_read_text",
    "_safe_name",
    "_stats",
    "_unpack",
    "_xlsx_pick",
    "_xlsx_rows",
    "_xlsx_sheets",
    "_xlsx_table",
    "describe",
    "kind_of",
    "markdown_table",
    "split_selector",
    "table",
    "tex_to_markdown",
    "typed",
]
