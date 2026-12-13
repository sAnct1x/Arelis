"""Text, CSV/TSV, and XLSX readers for file_read."""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import Any

from arelis.tools.file_read_common import (
    _MAX_FORMULAS,
    _SHEET_ROWS,
    ReadError,
    Table,
    _fmt,
)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


def typed(cell: str) -> Any:
    """'12' -> 12, '3.5' -> 3.5. '007' and '1e' stay text."""
    text = cell.strip()
    if not _NUMBER.match(text):
        return cell
    digits = text.lstrip("+-")
    if len(digits) > 1 and digits[0] == "0" and digits[1].isdigit():
        return cell
    try:
        return int(text)
    except ValueError:
        return float(text)


def _csv_dialect(path: Path) -> Any:
    sample = _read_text(path)[:64_000]
    if path.suffix.lower() in {".tsv", ".tab"}:
        return csv.excel_tab
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _csv_table(path: Path) -> Table:
    dialect = _csv_dialect(path)

    def _all() -> Iterator[list[str]]:
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.reader(handle, dialect):
                if any(cell.strip() for cell in row):
                    yield row

    first = next(_all(), [])
    total = max(0, sum(1 for _ in _all()) - 1)

    def rows(limit: int) -> Iterator[list[Any]]:
        body = islice(_all(), 1, None)
        for row in islice(body, limit):
            yield [typed(cell) for cell in row]

    return Table(path.stem, [c.strip() for c in first], total, rows)


def _xlsx_sheets(path: Path) -> list[str]:
    from openpyxl import load_workbook

    book = load_workbook(str(path), read_only=True)
    try:
        return list(book.sheetnames)
    finally:
        book.close()


def _xlsx_rows(path: Path, sheet: str) -> Iterator[list[Any]]:
    """Cached values; a formula with no cached value shows as its formula."""
    from openpyxl import load_workbook

    values = load_workbook(str(path), read_only=True, data_only=True)
    formulas = load_workbook(str(path), read_only=True)
    try:
        pairs = zip(
            values[sheet].iter_rows(values_only=True),
            formulas[sheet].iter_rows(values_only=True),
            strict=False,
        )
        for vrow, frow in pairs:
            out = []
            for v, f in zip(vrow, frow, strict=False):
                if v is None and isinstance(f, str) and f.startswith("="):
                    out.append(f)
                else:
                    out.append(v)
            while out and out[-1] is None:
                out.pop()
            yield out
    finally:
        values.close()
        formulas.close()


def _xlsx_pick(path: Path, selector: str) -> str:
    sheets = _xlsx_sheets(path)
    if not sheets:
        raise ReadError("The workbook has no sheets.")
    if not selector:
        return sheets[0]
    for name in sheets:
        if name.lower() == selector.lower():
            return name
    raise ReadError(f"No sheet named {selector!r}. Sheets: {', '.join(sheets)}.")


def _xlsx_table(path: Path, selector: str) -> Table:
    sheet = _xlsx_pick(path, selector)

    def _nonempty() -> Iterator[list[Any]]:
        for row in _xlsx_rows(path, sheet):
            if any(v is not None and str(v).strip() for v in row):
                yield row

    first = next(_nonempty(), [])
    total = max(0, sum(1 for _ in _nonempty()) - 1)
    others = [s for s in _xlsx_sheets(path) if s != sheet]
    note = ""
    if others and not selector:
        note = f"sheet {sheet!r} only; other sheets: {', '.join(others)}"

    def rows(limit: int) -> Iterator[list[Any]]:
        yield from islice(islice(_nonempty(), 1, None), limit)

    return Table(sheet, [_fmt(c) for c in first], total, rows, note)


def _describe_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    out: list[str] = []
    formulas_book = load_workbook(str(path), read_only=True)
    try:
        sheet_names = list(formulas_book.sheetnames)
        found: dict[str, list[str]] = {}
        for name in sheet_names:
            hits: list[str] = []
            for row in formulas_book[name].iter_rows():
                for cell in row:
                    value = getattr(cell, "value", None)
                    if isinstance(value, str) and value.startswith("="):
                        if len(hits) < _MAX_FORMULAS:
                            hits.append(f"{cell.coordinate}: {value}")
            found[name] = hits
    finally:
        formulas_book.close()
    out.append(f"workbook: {len(sheet_names)} sheet(s): {', '.join(sheet_names)}")
    for name in sheet_names:
        rows = list(islice(_xlsx_rows(path, name), _SHEET_ROWS + 1))
        more = len(rows) > _SHEET_ROWS
        out.append(f"\nsheet {name}:")
        uncached = 0
        for row in rows[:_SHEET_ROWS]:
            uncached += sum(1 for v in row if isinstance(v, str) and v.startswith("="))
            out.append(" | ".join(_fmt(v) for v in row))
        if more:
            out.append(f"[first {_SHEET_ROWS} rows; read the rest with analyze]")
        if uncached:
            out.append(
                f"[{uncached} formula(s) have no saved result because the file was "
                "never recalculated in Excel, so they show as the formula. Do not "
                "state their values.]"
            )
        elif found.get(name):
            out.append("formulas:")
            out.extend(f"  {line}" for line in found[name])
    return "\n".join(out).strip()


def _describe_csv(path: Path) -> str:
    table = _csv_table(path)
    lines = [f"table: {table.total} data rows, {len(table.columns)} columns"]
    lines.append(" | ".join(table.columns))
    for row in table.rows(_SHEET_ROWS):
        lines.append(" | ".join(_fmt(v) for v in row))
    if table.total > _SHEET_ROWS:
        lines.append(f"[first {_SHEET_ROWS} rows; analyze answers questions on all of them]")
    return "\n".join(lines)
