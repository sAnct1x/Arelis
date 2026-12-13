"""Write a file the user can open — PDF, Word, Excel, CSV, markdown, text.

The model supplies title and body (markdown-ish) or table rows. This tool
renders bytes. It never evals user code. Allow stays (confirm_writes).
Unattended jobs do not get this tool.

Orbit (no room, or a room with no folder) lands under outputs/documents/.
A room with a real project folder lands under that project's documents/.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from arelis.core.document_refs import resolve_drop_file, resolve_reported_output_path
from arelis.mathtext import flatten_latex
from arelis.paths import display_path, ensure, outputs_dir, user_data_dir
from arelis.tools import file_read
from arelis.tools.base import ToolResult
from arelis.tools.document_ask import (
    _DOCUMENT_TITLE_CHARS,
    _FORMAT_WORDS,
    _TITLE_LEAD,
    _TITLE_NOISE,
    _pdf_text,
    _science_plots,
    _source_kind,
    document_format_from_ask,
    document_title_from_ask,
    draft_document_args,
)
from arelis.tools.document_render import (
    _FONT_DIR,
    _MAX_COLS,
    _MAX_ROWS,
    _MD_BOLD,
    _MD_BULLET,
    _MD_HEADING,
    _MONO,
    _PDF_FACE,
    _SANS,
    _TABLE_RULE,
    _blocks,
    _bundled_pair,
    _clean,
    _dejavu_paths,
    _face_run,
    _markdown_table,
    _paint_runs,
    _parse_rows,
    _pdf_font_files,
    _pdf_table,
    _plain,
    _table_chunk,
    _write_csv,
    _write_docx,
    _write_pdf,
)
from arelis.tools.file_convert import LatexUnavailableError, compile_latex, write_table
from arelis.workspace import (
    UNSAFE_WINDOWS_PATH_MSG,
    WorkspaceRoots,
    refuse_unsafe_windows_path,
    safe_resolve,
)

_FORMATS = frozenset({"pdf", "docx", "xlsx", "csv", "md", "txt"})
_SOURCE_SUFFIXES = frozenset({".md", ".txt", ".csv", ".markdown"})
_MAX_BODY = 120_000
# A file converted with from_path= was not typed by the model, so it may be
# longer than a body the model writes.
_MAX_SOURCE_BODY = 2_000_000
# Rows of a data table written into a pdf, docx or md. All rows go to csv/xlsx.
_DOC_TABLE_ROWS = 500
_CONVERT_SUFFIXES = _SOURCE_SUFFIXES | file_read.SUFFIXES | {".docx", ".pdf", ".pptx"}
_SAFE_STEM = re.compile(r"[^a-zA-Z0-9._-]+")

__all__ = [
    "_CONVERT_SUFFIXES",
    "_DOCUMENT_TITLE_CHARS",
    "_DOC_TABLE_ROWS",
    "_FONT_DIR",
    "_FORMATS",
    "_FORMAT_WORDS",
    "_MAX_BODY",
    "_MAX_COLS",
    "_MAX_ROWS",
    "_MAX_SOURCE_BODY",
    "_MD_BOLD",
    "_MD_BULLET",
    "_MD_HEADING",
    "_MONO",
    "_PDF_FACE",
    "_SAFE_STEM",
    "_SANS",
    "_SOURCE_SUFFIXES",
    "_TABLE_RULE",
    "_TITLE_LEAD",
    "_TITLE_NOISE",
    "DocumentTool",
    "_blocks",
    "_bundled_pair",
    "_clean",
    "_contained",
    "_dejavu_paths",
    "_face_run",
    "_is_xlsx_edit",
    "_markdown_table",
    "_paint_runs",
    "_parse_rows",
    "_pdf_font_files",
    "_pdf_table",
    "_pdf_text",
    "_plain",
    "_same_file",
    "_science_plots",
    "_sheet_summary",
    "_source_kind",
    "_stem",
    "_table_chunk",
    "_truthy",
    "_unique_dest",
    "_write_csv",
    "_write_docx",
    "_write_pdf",
    "_xlsx_edit_title",
    "document_format_from_ask",
    "document_title_from_ask",
    "draft_document_args",
]


def _truthy(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return None
    if text in {"1", "true", "yes", "on", "replace"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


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


def _stem(title: str, filename: str, fmt: str) -> str:
    raw = (filename or "").strip() or (title or "").strip() or "document"
    leaf = Path(raw.replace("\\", "/")).name
    stem = _SAFE_STEM.sub("-", Path(leaf).stem).strip(".-") or "document"
    if Path(leaf).suffix.lower().lstrip(".") == fmt:
        return stem
    return stem


def _contained(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except (ValueError, OSError):
        return False


def _is_xlsx_edit(args: dict[str, Any], fmt: str) -> bool:
    source = str(args.get("from_path") or "").strip().replace("\\", "/")
    return fmt == "xlsx" and Path(source).suffix.lower() in {".xlsx", ".xlsm", ".xls"}


def _xlsx_edit_title(args: dict[str, Any], fmt: str) -> str:
    """Filename seed. Editing a workbook names the copy after the original."""
    if not _is_xlsx_edit(args, fmt):
        return str(args.get("title") or "").strip()
    source = str(args.get("from_path") or "").strip().replace("\\", "/")
    return f"{Path(source).stem}-edited"


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _sheet_summary(sheet: dict[str, Any]) -> str:
    parts = [f" Sheet {sheet['sheet']}"]
    if sheet.get("changed") is not None:
        parts.append(f"{sheet['changed']} row(s) or cell(s) changed")
    parts.append(f"{sheet['formulas']} formula(s), Excel computes them on open")
    if sheet.get("charts"):
        parts.append(f"{sheet['charts']} chart(s) added")
    if sheet.get("backup"):
        parts.append(f"previous copy kept as {display_path(Path(sheet['backup']))}")
    text = "; ".join(parts) + "."
    if sheet.get("notes"):
        text += " Check: " + "; ".join(sheet["notes"][:6]) + "."
    return text


class DocumentTool:
    name = "document"
    description = (
        "Create a file the user can open: PDF, Word (docx), Excel (xlsx), CSV, "
        "markdown, or plain text. The file lands in the project's documents/ "
        "directory when one is open, otherwise under outputs/documents/. "
        "Use when they ask to create, make, write, generate, "
        "export, convert, or save a document or spreadsheet. xlsx cells keep "
        "numbers, =formulas stay live, body lines 'chart: line x=A y=B:C' and "
        "'format: C=0.00' add a chart and number formats, and from_path=<.xlsx> "
        "with format=xlsx edits a copy of that workbook. Pass format plus the "
        "full body (markdown and TeX math become unicode so the file opens "
        "clean). For tables pass rows as JSON arrays or CSV text. Set "
        "replace=true to overwrite the same name (fix / update / export that). "
        "from_path converts an existing md, txt, csv, docx, pdf, tex, xlsx, "
        "FITS, HDF5 or NetCDF file without retyping it (add #sheet, #HDU or "
        "#variable to pick one part). Do not dump the document into chat. "
        "Do not call doc_extract, that reads an existing PDF. Allow is required."
    )
    risk = "write"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "format": {
                "type": "string",
                "enum": ["pdf", "docx", "xlsx", "csv", "md", "txt"],
                "description": "File type to write",
            },
            "title": {
                "type": "string",
                "description": "Document title (also used in the filename)",
            },
            "body": {
                "type": "string",
                "description": (
                    "Full document text. Markdown headings, bullets, tables, "
                    "and TeX math ($$, \\( \\), \\frac) are fine — math is "
                    "written as unicode so the file opens clean."
                ),
            },
            "rows": {
                "type": "string",
                "description": "Spreadsheet data: JSON list of lists, or CSV text",
            },
            "filename": {
                "type": "string",
                "description": "Output file name only (no folders)",
            },
            "replace": {
                "type": "string",
                "description": (
                    "true to overwrite the same name; false to write a new file beside it"
                ),
            },
            "from_path": {
                "type": "string",
                "description": (
                    "Existing file to convert (md, txt, csv, docx, pdf, tex, "
                    "xlsx, FITS, HDF5, NetCDF; #sheet/#HDU/#variable picks a "
                    "part), or an .xlsx to edit into a copy"
                ),
            },
        },
        "required": ["format"],
    }

    def __init__(
        self,
        workspace: WorkspaceRoots | None = None,
        rooms: Any = None,
    ) -> None:
        self.workspace = workspace
        self.rooms = rooms

    def drop_dir(self) -> Path:
        return ensure(outputs_dir() / "documents")

    def room_docs_dir(self) -> Path | None:
        """Project/documents when a room with a live folder is open."""
        room = None if self.rooms is None else self.rooms.active
        if room is None or not room.root or self.workspace is None:
            return None
        entry = self.workspace.root_named(room.root)
        if entry is None:
            return None
        return ensure(entry.path / "documents")

    def out_dir(self) -> tuple[Path, str]:
        """(folder, short where-it-landed note)."""
        room_dir = self.room_docs_dir()
        if room_dir is not None:
            return room_dir, "the project's documents folder"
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
        return self.drop_dir(), "the shared drop tray (outputs/documents)"

    def preview_path(self, args: dict[str, Any] | None = None) -> Path:
        """Where this call will write, without writing it."""
        args = args or {}
        fmt = str(args.get("format") or "pdf").strip().lower().lstrip(".")
        aliases = {
            "word": "docx",
            "doc": "docx",
            "excel": "xlsx",
            "spreadsheet": "xlsx",
            "markdown": "md",
            "text": "txt",
        }
        fmt = aliases.get(fmt, fmt) or "pdf"
        if fmt not in _FORMATS:
            fmt = "pdf"
        folder, _where = self.out_dir()
        stem = _stem(
            _xlsx_edit_title(args, fmt),
            str(args.get("filename") or ""),
            fmt,
        )
        replace = _truthy(args.get("replace")) is True
        dest = folder / f"{stem}.{fmt}"
        if dest.exists() and not replace:
            dest = _unique_dest(folder, stem, f".{fmt}")
        return dest

    def _source_roots(self) -> list[Path]:
        """Folders from_path may read — drop tray plus the active out dir."""
        roots = [self.drop_dir()]
        folder, _where = self.out_dir()
        try:
            if folder.resolve() != roots[0].resolve():
                roots.append(folder)
        except OSError:
            roots.append(folder)
        return roots

    def _under_document_roots(self, raw: str) -> Path | None:
        """Absolute or data-root-relative path under the document drop / out dir."""
        try:
            candidate = safe_resolve(raw, base=user_data_dir())
        except PermissionError:
            raise
        except OSError:
            return None
        for root in self._source_roots():
            if _contained(candidate, root):
                return candidate
        return None

    def _source_file(self, raw: str) -> Path:
        """The file from_path names, ignoring a #part selector."""
        path, _selector = self._source_path(raw)
        return path

    def _source_path(self, raw: str) -> tuple[Path, str]:
        """The file from_path names, and a #part selector if it had one."""
        text = (raw or "").strip()
        if not text:
            raise ValueError("from_path is empty.")
        refuse_unsafe_windows_path(text)
        text, selector = file_read.split_selector(text, self._source_exists)
        return self._find_source(text), selector

    def _source_exists(self, text: str) -> bool:
        try:
            return self._find_source(text).is_file()
        except (ValueError, PermissionError, OSError):
            return False

    def _find_source(self, text: str) -> Path:
        path: Path | None = None
        if self.workspace is not None:
            try:
                path = self.workspace.resolve_read(text).path
            except (ValueError, PermissionError, OSError) as exc:
                if str(exc) == UNSAFE_WINDOWS_PATH_MSG:
                    raise
                path = None
        if path is None or not path.is_file():
            fallback = self._under_document_roots(text)
            if fallback is not None and fallback.is_file():
                path = fallback
        if path is None or not path.is_file():
            reported = resolve_reported_output_path(text)
            if reported:
                path = Path(reported)
        if path is None or not path.is_file():
            dropped = resolve_drop_file(text, suffixes=_CONVERT_SUFFIXES)
            if dropped:
                path = Path(dropped)
        if path is None or not path.is_file():
            allowed = ", ".join(display_path(root) for root in self._source_roots())
            if self.workspace is not None:
                allowed = f"{allowed}, or a workspace project"
            raise ValueError(
                f"Cannot read {text!r} as a source file. "
                f"from_path must be under an allowed root ({allowed})."
            )
        return path

    def _load_source(
        self, raw: str, fmt: str
    ) -> tuple[str, str, file_read.Table | None, Path | None, list[str], Path]:
        """(title, body, table, tex file, notes, source path) for converting ``raw``."""
        path, selector = self._source_path(raw)
        kind = _source_kind(path)
        if kind is None:
            raise ValueError(
                "from_path must be a document or data file: md, txt, docx, "
                "pptx, pdf, tex, csv, xlsx, FITS, HDF5 or NetCDF."
            )
        notes: list[str] = []
        title = ""
        if kind in {"csv", "xlsx", "fits", "hdf5", "netcdf"}:
            tab = file_read.table(path, kind, selector)
            if tab.note:
                notes.append(tab.note)
            if fmt in {"csv", "xlsx"}:
                return title, "", tab, None, notes, path
            if tab.total > _DOC_TABLE_ROWS:
                notes.append(
                    f"first {_DOC_TABLE_ROWS} of {tab.total} rows; "
                    "csv or xlsx holds them all"
                )
            return title, file_read.markdown_table(tab, _DOC_TABLE_ROWS), None, None, notes, path
        if kind == "tex":
            title, body = file_read.tex_to_markdown(path.read_text("utf-8", errors="replace"))
            if fmt == "pdf":
                return title, "", None, path, notes, path
            notes.append("LaTeX structure and math kept; layout is not typeset")
        elif kind == "docx":
            from arelis.tools.office_text import extract_docx_text

            body = extract_docx_text(path)
        elif kind == "pptx":
            from arelis.tools.office_text import extract_pptx_slides

            slides = extract_pptx_slides(path)
            body = "\n\n".join(
                f"## Slide {n}\n\n{text}" for n, text in enumerate(slides, start=1)
            )
        elif kind == "pdf":
            body = _pdf_text(path)
            notes.append("text only; the PDF's layout, images and fonts are not kept")
        else:
            body = path.read_text(encoding="utf-8", errors="replace")
        if not body.strip():
            raise ValueError(f"{path.name} has no text to convert.")
        lead = _MD_HEADING.match(body.lstrip().split("\n", 1)[0])
        if not title and lead and len(lead.group(1)) == 1:
            # The file's own top heading is its title, not a second one under it.
            title = lead.group(2).strip()
            if fmt not in {"md", "txt"}:
                body = body.lstrip().split("\n", 1)[1] if "\n" in body.lstrip() else ""
        return title, body, None, None, notes, path

    async def run(self, **kwargs: Any) -> ToolResult:
        fmt = str(kwargs.get("format") or "").strip().lower().lstrip(".")
        aliases = {
            "word": "docx",
            "doc": "docx",
            "excel": "xlsx",
            "spreadsheet": "xlsx",
            "markdown": "md",
            "text": "txt",
        }
        fmt = aliases.get(fmt, fmt)
        if fmt not in _FORMATS:
            return ToolResult(
                ok=False,
                output="format must be pdf, docx, xlsx, csv, md, or txt.",
            )
        title = str(kwargs.get("title") or "").strip()
        body = str(kwargs.get("body") or "")
        rows_raw = str(kwargs.get("rows") or "")
        from_path = str(kwargs.get("from_path") or "").strip()
        if _is_xlsx_edit(kwargs, fmt):
            return await self._edit_xlsx(kwargs, title, body, rows_raw)
        table: file_read.Table | None = None
        tex_source: Path | None = None
        notes: list[str] = []
        source_path: Path | None = None
        if from_path:
            try:
                found_title, body, table, tex_source, notes, source_path = self._load_source(
                    from_path, fmt
                )
            except Exception as exc:
                return ToolResult(ok=False, output=str(exc))
            if not title:
                title = found_title or Path(
                    from_path.replace("\\", "/").split("#", 1)[0]
                ).stem.replace("-", " ")
        limit = _MAX_SOURCE_BODY if from_path else _MAX_BODY
        if len(body) > limit:
            return ToolResult(
                ok=False,
                output=f"body is too long (max {limit} characters).",
            )
        directives: list[str] = []
        rest: list[str] = []
        if table is not None or tex_source is not None:
            rows: list[list[Any]] = []
        elif fmt == "xlsx":
            from arelis.tools.sheet_xlsx import split_body, typed_rows

            directives, rest = split_body(body)
            try:
                rows = typed_rows(rows_raw, "\n".join(rest))
            except Exception as exc:
                return ToolResult(ok=False, output=f"Could not read table data: {exc}")
            if not rows:
                return ToolResult(
                    ok=False,
                    output=(
                        "A spreadsheet needs rows (JSON list of lists or CSV) "
                        "or a markdown table in body."
                    ),
                )
        elif fmt == "csv":
            try:
                rows = _parse_rows(rows_raw, body=body)
            except Exception as exc:
                return ToolResult(ok=False, output=f"Could not read table data: {exc}")
            if not rows:
                return ToolResult(
                    ok=False,
                    output=(
                        "A spreadsheet needs rows (JSON list of lists or CSV) "
                        "or a markdown table in body."
                    ),
                )
        else:
            rows = []
            if not body.strip() and not title:
                return ToolResult(
                    ok=False,
                    output="A document needs title or body. Nothing to write.",
                )
            if not body.strip():
                body = title

        folder, where = self.out_dir()
        stem = _stem(title, str(kwargs.get("filename") or ""), fmt)
        replace = _truthy(kwargs.get("replace")) is True
        dest = folder / f"{stem}.{fmt}"
        replaced = dest.exists() and replace
        if dest.exists() and not replace:
            dest = _unique_dest(folder, stem, f".{fmt}")
        if not _contained(dest, folder):
            return ToolResult(
                ok=False,
                output="That filename cannot leave the documents folder.",
            )
        sheet: dict[str, Any] | None = None
        try:
            if table is not None:
                written, cut = write_table(dest, table, fmt)
                notes.append(
                    f"{written} of {table.total} rows (the {fmt} row limit)"
                    if cut
                    else f"{written} rows"
                )
                notes.extend(_science_plots(source_path, folder, notes))
            elif tex_source is not None:
                engine = compile_latex(tex_source, dest)
                notes.append(f"typeset with {engine}")
            elif fmt == "pdf":
                _write_pdf(dest, title, body)
            elif fmt == "docx":
                _write_docx(dest, title, body)
            elif fmt == "xlsx":
                from arelis.tools.sheet_xlsx import write_new

                sheet = write_new(dest, rows, title, directives)
            elif fmt == "csv":
                _write_csv(dest, rows)
            elif fmt == "md":
                clean_title = _clean(title)
                clean_body = flatten_latex(body).strip()
                heading = (
                    f"# {clean_title}\n\n"
                    if clean_title and not clean_body.lstrip().startswith("#")
                    else ""
                )
                dest.write_text(heading + clean_body + "\n", encoding="utf-8")
            else:
                dest.write_text(flatten_latex(body).strip() + "\n", encoding="utf-8")
        except LatexUnavailableError as exc:
            if not replaced:
                dest.unlink(missing_ok=True)
            return ToolResult(ok=False, output=str(exc), data={"fail_class": "fail:no_tex"})
        except Exception as exc:
            if not replaced:
                dest.unlink(missing_ok=True)
            return ToolResult(ok=False, output=f"Could not write {fmt}: {exc}")

        shown = display_path(dest)
        pages = ""
        if fmt == "pdf":
            try:
                from pypdf import PdfReader

                n = len(PdfReader(str(dest)).pages)
                pages = f" ({n} page{'s' if n != 1 else ''})"
            except Exception:
                pages = ""
        verb = "Replaced" if replaced else "Wrote"
        extra = _sheet_summary(sheet) if sheet is not None else ""
        converted = ""
        if from_path:
            detail = f" ({'; '.join(notes)})" if notes else ""
            converted = f" Converted from {from_path}{detail}."
        return ToolResult(
            ok=True,
            output=(
                f"{verb} {shown}{pages} in {where}.{extra}{converted} "
                "Open that file, do not paste the document into chat."
            ),
            data={
                "path": shown,
                "abs_path": str(dest.resolve()),
                "format": fmt,
                "title": title,
                "replaced": replaced,
                "where": where,
            },
        )

    async def _edit_xlsx(
        self, kwargs: dict[str, Any], title: str, body: str, rows_raw: str
    ) -> ToolResult:
        """Edit a copy of an existing workbook. The original is never written."""
        from arelis.tools.sheet_xlsx import (
            SheetRefusedError,
            edit_copy,
            split_body,
            typed_rows,
        )

        try:
            src = self._source_file(str(kwargs.get("from_path") or ""))
        except Exception as exc:
            return ToolResult(ok=False, output=str(exc))
        directives, rest = split_body(body)
        try:
            rows = typed_rows(rows_raw, "\n".join(rest))
        except Exception as exc:
            return ToolResult(ok=False, output=f"Could not read table data: {exc}")
        folder, where = self.out_dir()
        dest = self.preview_path(kwargs)
        replaced = dest.exists()
        if not _contained(dest, folder):
            return ToolResult(
                ok=False,
                output="That filename cannot leave the documents folder.",
            )
        try:
            sheet = edit_copy(src, dest, rows, title, directives)
        except SheetRefusedError as exc:
            return ToolResult(ok=False, output=str(exc))
        except Exception as exc:
            return ToolResult(ok=False, output=f"Could not edit {src.name}: {exc}")
        shown = display_path(dest)
        verb = "Replaced" if replaced else "Wrote"
        origin = (
            "the original, backed up first"
            if _same_file(dest, src)
            else f"an edited copy of {src.name} (the original is unchanged)"
        )
        return ToolResult(
            ok=True,
            output=(
                f"{verb} {shown} in {where}, {origin}.{_sheet_summary(sheet)} "
                "Open that file, do not paste the sheet into chat."
            ),
            data={
                "path": shown,
                "abs_path": str(dest.resolve()),
                "format": "xlsx",
                "title": title,
                "replaced": replaced,
                "where": where,
                "source": str(src),
                "backup": sheet.get("backup"),
                "sheets": sheet.get("sheets"),
            },
        )
