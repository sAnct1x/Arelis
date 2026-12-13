"""FITS, classic NetCDF-3, NetCDF-4, and HDF5 readers for file_read."""

from __future__ import annotations

import mmap
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any

import numpy as np

from arelis.tools.file_read_common import (
    _MAX_PREVIEWS,
    _NC_MAX_ATTR_BYTES,
    _NC_MAX_ATTRS,
    _NC_MAX_DIMS,
    _NC_MAX_NAME,
    _NC_MAX_VAR_DIMS,
    _NC_MAX_VARS,
    _PREVIEW_ROWS,
    _STATS_SAMPLE,
    Described,
    ReadError,
    Table,
    _attr_lines,
    _fmt,
    _lead,
    _matrix_heads,
    _matrix_rows,
    _preview_png,
    _py,
    _safe_name,
    _stats,
)


def _fr_attr(name: str, default: Any) -> Any:
    mod = sys.modules.get("arelis.tools.file_read")
    return getattr(mod, name, default) if mod is not None else default


# --- FITS --------------------------------------------------------------------

# Structure cards the summary already says in words.
_FITS_PLUMBING = re.compile(
    r"^(SIMPLE|BITPIX|NAXIS\d*|EXTEND|XTENSION|PCOUNT|GCOUNT|TFIELDS|"
    r"T(TYPE|FORM|UNIT|DIM|NULL|SCAL|ZERO|DISP)\d+|COMMENT|HISTORY|CHECKSUM|DATASUM)$"
)


def _fits_open(path: Path) -> Any:
    from astropy.io import fits

    return fits.open(str(path), memmap=True)


def _describe_fits(path: Path, preview_dir: Path | None) -> Described:
    stats_sample = _fr_attr("_STATS_SAMPLE", _STATS_SAMPLE)
    preview_fn = _fr_attr("_preview_png", _preview_png)
    previews: list[str] = []
    out: list[str] = []
    with _fits_open(path) as hdul:
        out.append(f"FITS: {len(hdul)} HDU(s)")
        for idx, hdu in enumerate(hdul):
            name = hdu.name or ""
            header = hdu.header
            out.append(f"\nHDU {idx} {name} ({type(hdu).__name__})")
            keys = {k: header[k] for k in header if k and not _FITS_PLUMBING.match(k)}
            out.extend(_attr_lines(keys))
            columns = getattr(getattr(hdu, "columns", None), "names", None)
            if columns:
                data = hdu.data
                if data is None:
                    continue
                units = [getattr(c, "unit", None) or "" for c in hdu.columns]
                heads = [f"{n} ({u})" if u else n for n, u in zip(columns, units, strict=False)]
                out.append(f"  table: {len(data)} rows x {len(columns)} columns")
                out.append("  " + " | ".join(heads))
                for row in data[:_PREVIEW_ROWS]:
                    out.append("  " + " | ".join(_fmt(v) for v in row))
                if len(data) > _PREVIEW_ROWS:
                    out.append(f"  [first {_PREVIEW_ROWS} rows]")
                continue
            # Image HDUs: section + lead sample so a multi-GB file never loads whole.
            shape = tuple(hdu.shape) if getattr(hdu, "shape", None) else ()
            if not shape:
                continue
            lead = _lead(shape, stats_sample)
            if hasattr(hdu, "section"):
                sample = hdu.section[:] if lead is None else hdu.section[:lead]
            else:
                full = np.asarray(hdu.data)
                if full.size == 0:
                    continue
                sample = full if lead is None else full[:lead]
            sample = np.asarray(sample)
            out.append(f"  image: shape {shape}, {sample.dtype.name}")
            stats = _stats(sample)
            if stats and lead is not None:
                stats += f" (first {lead} of {shape[0]} rows)"
            if stats:
                out.append(f"  {stats}")
            if len(shape) >= 2 and preview_dir is not None and len(previews) < _MAX_PREVIEWS:
                dest = preview_dir / f"{_safe_name(path.stem)}_hdu{idx}.png"
                shot = preview_fn(sample, dest, f"{path.name} HDU {idx}", origin="lower")
                if shot:
                    previews.append(shot)
    return Described("\n".join(out).strip(), previews)


def _fits_table(path: Path, selector: str) -> Table:
    with _fits_open(path) as hdul:
        index = _fits_pick(hdul, selector)
        hdu = hdul[index]
        label = f"HDU {index} {hdu.name or ''}".strip()
        columns = getattr(getattr(hdu, "columns", None), "names", None)
        if columns:
            units = [getattr(c, "unit", None) or "" for c in hdu.columns]
            heads = [f"{n} ({u})" if u else n for n, u in zip(columns, units, strict=False)]
            total = len(hdu.data)
        else:
            arr = np.asarray(hdu.data)
            heads, total = _matrix_heads(arr)

    def rows(limit: int) -> Iterator[list[Any]]:
        with _fits_open(path) as hdul2:
            hdu2 = hdul2[index]
            if columns:
                for row in islice(iter(hdu2.data), limit):
                    yield [_py(v) for v in row]
            else:
                yield from _matrix_rows(np.asarray(hdu2.data), limit)

    return Table(label, heads, total, rows)


def _fits_pick(hdul: Any, selector: str) -> int:
    if selector:
        if selector.isdigit() and int(selector) < len(hdul):
            return int(selector)
        for idx, hdu in enumerate(hdul):
            if (hdu.name or "").lower() == selector.lower():
                return idx
        raise ReadError(f"No HDU {selector!r} in this FITS file ({len(hdul)} HDUs).")
    for idx, hdu in enumerate(hdul):
        if getattr(hdu, "columns", None) is not None and hdu.data is not None:
            return idx
    for idx, hdu in enumerate(hdul):
        if hdu.data is not None:
            return idx
    raise ReadError("This FITS file has no data, only headers.")


# --- NetCDF (classic and NetCDF-4) and HDF5 -----------------------------------


@dataclass
class _Var:
    name: str
    dims: list[str]
    shape: tuple[int, ...]
    dtype: str
    attrs: dict[str, Any]
    # load(n) reads the first n entries along the first axis; None reads all.
    load: Callable[[int | None], Any]


def _unpack(var: _Var, arr: Any) -> Any:
    """Apply _FillValue, missing_value, scale_factor and add_offset."""
    arr = np.asarray(arr)
    if arr.dtype.kind not in "iuf":
        return arr
    attrs = var.attrs
    keys = ("_FillValue", "missing_value", "scale_factor", "add_offset")
    if not any(k in attrs for k in keys):
        return arr
    out = arr.astype("float64")
    for key in ("_FillValue", "missing_value"):
        if key in attrs:
            for fill in np.atleast_1d(np.asarray(attrs[key])).ravel():
                out[arr == fill] = np.nan
    if "scale_factor" in attrs:
        out = out * float(np.asarray(attrs["scale_factor"]).ravel()[0])
    if "add_offset" in attrs:
        out = out + float(np.asarray(attrs["add_offset"]).ravel()[0])
    return out


_H5_PLUMBING = frozenset({"DIMENSION_LIST", "REFERENCE_LIST", "CLASS", "NAME"})
_NC_TYPES = {
    1: ">i1", 2: "S1", 3: ">i2", 4: ">i4", 5: ">f4", 6: ">f8",
    7: ">u1", 8: ">u2", 9: ">u4", 10: ">i8", 11: ">u8",
}


class _ClassicNetCDF:
    """NetCDF-3 classic, 64-bit offset, and CDF-5, read only."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._buf: mmap.mmap | None = None
        with path.open("rb") as handle:
            self._buf = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            if len(self._buf) < 4 or self._buf[:3] != b"CDF":
                raise ReadError("This is not a classic NetCDF file.")
            self.version = self._buf[3]
            self._pos = 4
            self._big = self.version == 5
            numrecs = self._non_neg()
            self.dims = self._dim_list()
            self.attrs = self._att_list()
            self.vars = self._var_list()
            record_vars = [v for v in self.vars if v["record"]]
            if len(record_vars) == 1:
                self.recsize = record_vars[0]["slab"]
            else:
                self.recsize = sum(v["vsize"] for v in record_vars)
            streaming = numrecs in (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF)
            if streaming and record_vars and self.recsize:
                start = min(v["begin"] for v in record_vars)
                numrecs = (len(self._buf) - start) // self.recsize
            self.numrecs = 0 if streaming and not record_vars else numrecs
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        buf = self._buf
        self._buf = None
        if buf is not None:
            buf.close()

    def _ensure(self, n: int) -> None:
        buf = self._buf
        assert buf is not None
        if n < 0 or self._pos + n > len(buf):
            raise ReadError("This NetCDF file is truncated or invalid.")

    def _int(self, size: int) -> int:
        self._ensure(size)
        buf = self._buf
        assert buf is not None
        raw = buf[self._pos : self._pos + size]
        self._pos += size
        return int.from_bytes(raw, "big")

    def _non_neg(self) -> int:
        return self._int(8 if self._big else 4)

    def _count(self, limit: int, what: str) -> int:
        count = self._non_neg()
        if count > limit:
            raise ReadError(f"This NetCDF file has too many {what}.")
        return count

    def _name(self) -> str:
        n = self._non_neg()
        if n > _NC_MAX_NAME:
            raise ReadError("This NetCDF file has a name that is too long.")
        pad = -n % 4
        self._ensure(n + pad)
        buf = self._buf
        assert buf is not None
        raw = buf[self._pos : self._pos + n]
        self._pos += n + pad
        return raw.decode("utf-8", errors="replace")

    def _dim_list(self) -> list[tuple[str, int]]:
        tag = self._int(4)
        count = self._count(_fr_attr("_NC_MAX_DIMS", _NC_MAX_DIMS), "dimensions")
        if tag == 0:
            return []
        return [(self._name(), self._non_neg()) for _ in range(count)]

    def _att_list(self) -> dict[str, Any]:
        tag = self._int(4)
        count = self._count(_NC_MAX_ATTRS, "attributes")
        out: dict[str, Any] = {}
        if tag == 0:
            return out
        for _ in range(count):
            name = self._name()
            nc_type = self._int(4)
            if nc_type not in _NC_TYPES:
                raise ReadError("This NetCDF file has an unknown attribute type.")
            n = self._non_neg()
            dtype = np.dtype(_NC_TYPES[nc_type])
            if n < 0 or n > _NC_MAX_ATTR_BYTES // max(dtype.itemsize, 1):
                raise ReadError("This NetCDF file has an attribute that is too large.")
            size = n * dtype.itemsize
            if size > _NC_MAX_ATTR_BYTES:
                raise ReadError("This NetCDF file has an attribute that is too large.")
            pad = -size % 4
            self._ensure(size + pad)
            buf = self._buf
            assert buf is not None
            raw = bytes(buf[self._pos : self._pos + size])
            self._pos += size + pad
            if nc_type == 2:
                out[name] = raw.decode("utf-8", errors="replace").rstrip("\x00")
            else:
                values = np.frombuffer(raw, dtype=dtype)
                out[name] = values[0] if values.size == 1 else values
        return out

    def _var_list(self) -> list[dict[str, Any]]:
        tag = self._int(4)
        count = self._count(_NC_MAX_VARS, "variables")
        out: list[dict[str, Any]] = []
        if tag == 0:
            return out
        for _ in range(count):
            name = self._name()
            ndims = self._count(_NC_MAX_VAR_DIMS, "dimensions on a variable")
            dimids = [self._non_neg() for _ in range(ndims)]
            for dimid in dimids:
                if dimid >= len(self.dims):
                    raise ReadError("This NetCDF file has an invalid dimension id.")
            attrs = self._att_list()
            nc_type = self._int(4)
            if nc_type not in _NC_TYPES:
                raise ReadError("This NetCDF file has an unknown variable type.")
            vsize = self._non_neg()
            begin = self._int(4 if self.version == 1 else 8)
            if begin < 0 or begin > len(self._buf or b""):
                raise ReadError("This NetCDF file has a variable offset past the end.")
            dims = [self.dims[i][0] for i in dimids]
            lengths = [self.dims[i][1] for i in dimids]
            record = bool(lengths) and lengths[0] == 0
            dtype = np.dtype(_NC_TYPES[nc_type])
            inner = lengths[1:] if record else lengths
            slab = int(np.prod(inner, dtype=np.int64)) * dtype.itemsize
            out.append(
                {
                    "name": name, "dims": dims, "lengths": lengths,
                    "attrs": attrs, "dtype": dtype, "vsize": vsize,
                    "begin": begin, "record": record, "slab": slab,
                    "char": nc_type == 2,
                }
            )
        return out

    def read(self, var: dict[str, Any], rows: int | None = None) -> Any:
        dtype = var["dtype"]
        if var["record"]:
            inner = tuple(var["lengths"][1:])
            shape = (self.numrecs, *inner)
            strides = [self.recsize]
            step = dtype.itemsize
            tail = []
            for length in reversed(inner):
                tail.append(step)
                step *= length
            strides += list(reversed(tail))
            view = np.ndarray(
                shape, dtype=dtype, buffer=self._buf, offset=var["begin"],
                strides=tuple(strides),
            )
        else:
            shape = tuple(var["lengths"])
            count = int(np.prod(shape, dtype=np.int64)) if shape else 1
            view = np.frombuffer(self._buf, dtype=dtype, count=count, offset=var["begin"])
            view = view.reshape(shape)
        arr = np.array(view if rows is None or view.ndim == 0 else view[:rows])
        if var["char"] and arr.ndim >= 1:
            return _join_chars(arr)
        return arr.astype(dtype.newbyteorder("="))


def _netcdf_vars(
    path: Path, holder: list[Any]
) -> tuple[list[_Var], dict[str, Any], dict[str, int]]:
    """Variables, global attributes and dimension sizes for either flavour.

    ``holder`` receives the open handle so the caller can close it.
    """
    with path.open("rb") as handle:
        head = handle.read(4)
    if head.startswith(b"CDF"):
        nc = _ClassicNetCDF(path)
        holder.append(nc)
        dims = {name: (n or nc.numrecs) for name, n in nc.dims}
        out = []
        for raw in nc.vars:
            lengths = list(raw["lengths"])
            if raw["record"]:
                lengths[0] = nc.numrecs
            shape = tuple(lengths[:-1] if raw["char"] and lengths else lengths)
            out.append(
                _Var(
                    raw["name"], raw["dims"][: len(shape)], shape,
                    "char" if raw["char"] else str(raw["dtype"].newbyteorder("=")),
                    raw["attrs"], lambda rows=None, raw=raw: nc.read(raw, rows),
                )
            )
        return out, nc.attrs, dims
    import h5py

    h5 = h5py.File(str(path), "r")
    holder.append(h5)
    found: list[_Var] = []
    dims: dict[str, int] = {}

    def visit(name: str, obj: Any) -> None:
        if not isinstance(obj, h5py.Dataset):
            return
        attrs = {
            k: v
            for k, v in obj.attrs.items()
            if not k.startswith("_Netcdf4") and k not in _H5_PLUMBING
        }
        name_attr = _fmt(obj.attrs.get("NAME", b""))
        is_dim_only = "netCDF dimension but not a netCDF variable" in name_attr
        if obj.attrs.get("CLASS") is not None and obj.ndim == 1:
            dims[name.split("/")[-1]] = int(obj.shape[0])
        if is_dim_only:
            return
        labels = []
        for i in range(obj.ndim):
            try:
                scales = list(obj.dims[i].values())
            except Exception:
                # Unattached or foreign dimension scales: the axis gets dimN.
                scales = []
            if scales:
                labels.append(scales[0].name.split("/")[-1])
            elif obj.attrs.get("CLASS") is not None and obj.ndim == 1:
                labels.append(name.split("/")[-1])
            else:
                labels.append(f"dim{i}")
        if obj.dtype.kind == "S" and obj.dtype.itemsize == 1 and obj.ndim >= 1:
            found.append(
                _Var(
                    name, labels[:-1], tuple(obj.shape[:-1]), "char", attrs,
                    lambda rows=None, obj=obj: _join_chars(_h5_read(obj, rows)),
                )
            )
            return
        found.append(
            _Var(
                name, labels, tuple(obj.shape), str(obj.dtype), attrs,
                lambda rows=None, obj=obj: _h5_read(obj, rows),
            )
        )

    h5.visititems(visit)
    return found, {k: v for k, v in h5.attrs.items() if not k.startswith("_")}, dims


def _h5_read(ds: Any, rows: int | None) -> Any:
    return ds[()] if rows is None or ds.ndim == 0 else ds[:rows]


def _join_chars(arr: Any) -> Any:
    """NetCDF char arrays: the last axis spells one string."""
    arr = np.asarray(arr)
    flat = arr.reshape(-1, arr.shape[-1]) if arr.ndim else arr.reshape(1, 1)
    words = [
        b"".join(row.tolist()).rstrip(b"\x00").decode("utf-8", errors="replace")
        for row in flat
    ]
    return np.array(words, dtype=object).reshape(arr.shape[:-1])


def _close_all(holder: list[Any]) -> None:
    for item in holder:
        try:
            item.close()
        except Exception:
            # Read-only handles; a failed close loses nothing and must not
            # hide the result or the real error being raised.
            pass


def _head(var: _Var) -> str:
    units = _fmt(var.attrs.get("units", ""))
    return f"{var.name} ({units})" if units else var.name


def _is_coord(var: _Var) -> bool:
    return len(var.dims) == 1 and var.dims[0] == var.name.split("/")[-1]


def _describe_netcdf(path: Path, preview_dir: Path | None) -> Described:
    stats_sample = _fr_attr("_STATS_SAMPLE", _STATS_SAMPLE)
    preview_fn = _fr_attr("_preview_png", _preview_png)
    holder: list[Any] = []
    previews: list[str] = []
    try:
        variables, gattrs, dims = _netcdf_vars(path, holder)
        out = ["NetCDF"]
        if dims:
            out.append("dimensions: " + ", ".join(f"{k}={v}" for k, v in dims.items()))
        if gattrs:
            out.append("global attributes:")
            out.extend(_attr_lines(gattrs))
        out.append("variables:")
        for var in variables:
            long_name = _fmt(var.attrs.get("long_name", ""))
            units = _fmt(var.attrs.get("units", ""))
            label = f"  {var.name}({', '.join(var.dims)}) {var.dtype} shape {var.shape}"
            if units:
                label += f" [{units}]"
            if long_name:
                label += f" {long_name}"
            out.append(label)
            if var.dtype == "char":
                continue
            lead = _lead(var.shape, stats_sample)
            data = _unpack(var, var.load(lead))
            stats = _stats(data)
            if stats and lead is not None:
                stats += f" (first {lead} of {var.shape[0]} along {var.dims[0]})"
            if stats:
                out.append(f"    {stats}")
            if lead is None and np.asarray(data).ndim == 1 and _is_coord(var) and data.size:
                first, last = _fmt(data[0]), _fmt(data[-1])
                out.append(f"    from {first} to {last}")
            if (
                np.asarray(data).ndim >= 2
                and preview_dir is not None
                and len(previews) < _MAX_PREVIEWS
            ):
                dest = preview_dir / f"{_safe_name(path.stem)}_{_safe_name(var.name)}.png"
                shot = preview_fn(data, dest, f"{var.name} {units}", origin="lower")
                if shot:
                    previews.append(shot)
        return Described("\n".join(out), previews)
    finally:
        _close_all(holder)


def _pick_var(variables: list[_Var], selector: str) -> _Var:
    usable = [v for v in variables if v.dtype != "char"]
    if selector:
        want = selector.strip("/").lower()
        for var in variables:
            if var.name.strip("/").lower() == want:
                return var
        names = ", ".join(v.name for v in variables)
        raise ReadError(f"No variable {selector!r}. Variables: {names}.")
    data_vars = [v for v in usable if not _is_coord(v)] or usable
    if not data_vars:
        raise ReadError("This file has no numeric variables to convert.")
    return max(data_vars, key=lambda v: int(np.prod(v.shape, dtype=np.int64)))


def _netcdf_table(path: Path, selector: str) -> Table:
    holder: list[Any] = []
    try:
        variables, _gattrs, _dims = _netcdf_vars(path, holder)
        target = _pick_var(variables, selector)
        by_name = {v.name.split("/")[-1]: v for v in variables}
        if len(target.shape) <= 1:
            dim = target.dims[0] if target.dims else ""
            same = [
                v for v in variables
                if v.dims == target.dims and len(v.shape) == 1 and not _is_coord(v)
            ]
            coord = by_name.get(dim)
            cols = ([coord] if coord is not None and coord is not target else []) + same
            heads = [_head(v) for v in cols]
            total = int(target.shape[0]) if target.shape else 1
            names = [v.name for v in cols]
            note = ""
        else:
            heads = [_head(by_name[d]) if d in by_name else d for d in target.dims]
            heads.append(_head(target))
            total = int(np.prod(target.shape, dtype=np.int64))
            names = [target.name]
            note = f"{target.name} in long form: one row per value"
        label = target.name
    finally:
        _close_all(holder)

    def rows(limit: int) -> Iterator[list[Any]]:
        inner: list[Any] = []
        try:
            vs, _g, _d = _netcdf_vars(path, inner)
            lookup = {v.name: v for v in vs}
            short = {v.name.split("/")[-1]: v for v in vs}
            if len(names) == 1 and len(lookup[names[0]].shape) >= 2:
                var = lookup[names[0]]
                data = _unpack(var, var.load(_lead(var.shape, limit)))
                axes = []
                for i, d in enumerate(var.dims):
                    c = short.get(d)
                    if c is not None and len(c.shape) == 1 and c.shape[0] >= data.shape[i]:
                        axes.append(np.asarray(_unpack(c, c.load(None))))
                    else:
                        axes.append(np.arange(data.shape[i]))
                for n, index in enumerate(np.ndindex(data.shape)):
                    if n >= limit:
                        return
                    yield [_py(axes[i][k]) for i, k in enumerate(index)] + [_py(data[index])]
                return
            columns = [_unpack(lookup[n], lookup[n].load(min(limit, total))) for n in names]
            count = min(len(np.atleast_1d(c)) for c in columns) if columns else 0
            for i in range(min(count, limit)):
                yield [_py(np.atleast_1d(c)[i]) for c in columns]
        finally:
            _close_all(inner)

    return Table(label, heads, total, rows, note)


def _describe_hdf5(path: Path, preview_dir: Path | None) -> Described:
    import h5py

    stats_sample = _fr_attr("_STATS_SAMPLE", _STATS_SAMPLE)
    preview_fn = _fr_attr("_preview_png", _preview_png)
    previews: list[str] = []
    out = ["HDF5"]
    with h5py.File(str(path), "r") as h5:
        if h5.attrs:
            out.append("root attributes:")
            out.extend(_attr_lines(dict(h5.attrs)))
        lines: list[str] = []

        def visit(name: str, obj: Any) -> None:
            depth = "  " * (name.count("/") + 1)
            if isinstance(obj, h5py.Group):
                lines.append(f"{depth}{name}/ (group)")
                lines.extend(_attr_lines(dict(obj.attrs), depth + "  "))
                return
            fields = obj.dtype.names
            kind = f"fields {', '.join(fields)}" if fields else str(obj.dtype)
            lines.append(f"{depth}{name} shape {obj.shape} {kind}")
            lines.extend(_attr_lines(dict(obj.attrs), depth + "  "))
            if obj.size and obj.size <= 10 and not fields:
                lines.append(f"{depth}  values: {_fmt(obj[()])}")
            elif obj.size and not fields and obj.dtype.kind in "iufb":
                lead = _lead(obj.shape, stats_sample)
                stats = _stats(_h5_read(obj, lead))
                if stats and lead is not None:
                    stats += f" (first {lead} of {obj.shape[0]} rows)"
                if stats:
                    lines.append(f"{depth}  {stats}")
            if (
                obj.ndim >= 2
                and obj.dtype.kind in "iuf"
                and preview_dir is not None
                and len(previews) < _MAX_PREVIEWS
            ):
                dest = preview_dir / f"{_safe_name(path.stem)}_{_safe_name(name)}.png"
                head = _h5_read(obj, _lead(obj.shape, stats_sample))
                shot = preview_fn(head, dest, name, origin="upper")
                if shot:
                    previews.append(shot)

        h5.visititems(visit)
        out.append("contents:")
        out.extend(lines)
    return Described("\n".join(out), previews)


def _hdf5_table(path: Path, selector: str) -> Table:
    import h5py

    with h5py.File(str(path), "r") as h5:
        if selector and selector.strip("/") and selector.strip("/") not in h5:
            raise ReadError(f"No dataset or group {selector!r} in this file.")
        start = h5[selector.strip("/")] if selector.strip("/") else h5
        if isinstance(start, h5py.Dataset):
            plan = ("dataset", [start.name])
        else:
            plan = _hdf5_plan(start)
        kind, names = plan
        first = h5[names[0]]
        if kind == "columns":
            heads = [_h5_head(h5[n]) for n in names]
            total = int(first.shape[0])
        elif first.dtype.names:
            heads = list(first.dtype.names)
            total = int(first.shape[0]) if first.shape else 1
            kind = "compound"
        else:
            heads, total = _matrix_heads(np.empty(first.shape, dtype="u1"))
        label = names[0] if len(names) == 1 else (start.name or "/")

    def rows(limit: int) -> Iterator[list[Any]]:
        with h5py.File(str(path), "r") as h5b:
            if kind == "columns":
                cols = [h5b[n][: min(limit, total)] for n in names]
                for i in range(min(limit, total)):
                    yield [_py(c[i]) for c in cols]
            elif kind == "compound":
                for record in h5b[names[0]][: min(limit, total)]:
                    yield [_py(v) for v in record]
            else:
                yield from _matrix_rows(h5b[names[0]][()], limit)

    return Table(label, heads, total, rows)


def _h5_head(ds: Any) -> str:
    units = _fmt(ds.attrs.get("units", ""))
    leaf = ds.name.split("/")[-1]
    return f"{leaf} ({units})" if units else leaf


def _hdf5_plan(group: Any) -> tuple[str, list[str]]:
    """1-D datasets of one length in one group become columns; else first dataset."""
    import h5py

    datasets: list[Any] = []
    group.visititems(lambda _n, o: datasets.append(o) if isinstance(o, h5py.Dataset) else None)
    if not datasets:
        raise ReadError("No datasets in this file or group.")
    groups: dict[tuple[str, int], list[str]] = {}
    for ds in datasets:
        if ds.ndim == 1 and not ds.dtype.names:
            parent = ds.name.rsplit("/", 1)[0]
            groups.setdefault((parent, int(ds.shape[0])), []).append(ds.name)
    compound = [ds for ds in datasets if ds.dtype.names]
    if compound:
        return "dataset", [compound[0].name]
    if groups:
        best = max(groups.values(), key=len)
        if len(best) > 1:
            return "columns", best
    return "dataset", [datasets[0].name]
