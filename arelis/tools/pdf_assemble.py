"""Merge, split, and rotate PDFs under workspace roots.

pypdf PdfReader / PdfWriter, the same stack doc_extract and the document
index already use. Form fill is not here: appearances and XFA are not a
one-liner in pypdf, and a half-filled form that looks blank is worse than
saying no. Use `document` to write a new PDF instead.

Default dest is <active-root>/outputs/<stem>.pdf (unique, never the source).
An explicit dest goes through WorkspaceRoots.resolve(..., for_create=True).
Sources go through resolve_read. Parent registers this like document:

    from arelis.tools.pdf_assemble import PdfAssembleTool
    if attended and (tools_cfg.get("pdf") or {}).get("enabled", True):
        registry.register(PdfAssembleTool(workspace))

All three verbs create a file. risk=write so Allow stays without a policy
row. If this tool is ever flipped to risk=read:

    PDF_WRITE_ACTIONS = frozenset({"merge", "split", "rotate"})
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from arelis.core.document_refs import resolve_drop_file, resolve_reported_output_path
from arelis.paths import display_path, ensure
from arelis.tools.base import ToolResult
from arelis.workspace import WorkspaceRoots

# Parent policy.py: add this under "pdf" if risk is ever read + write-actions.
PDF_WRITE_ACTIONS = frozenset({"merge", "split", "rotate", "reorder", "delete_pages"})
WRITE_ACTIONS = PDF_WRITE_ACTIONS

_ACTIONS = PDF_WRITE_ACTIONS | frozenset({"info"})
_SAFE_STEM = re.compile(r"[^a-zA-Z0-9._-]+")
_PAGE_TOKEN = re.compile(r"^(\d+)(?:-(\d+))?$")
_PAGE_PREFIX = re.compile(r"^(?:pages?|p\.?)\s*", re.IGNORECASE)
_PAGE_TO = re.compile(r"\s+to\s+", re.IGNORECASE)
_DEG_SUFFIX = re.compile(r"(?:\s*(?:°|deg(?:rees?)?))+$", re.IGNORECASE)

MAX_SOURCE_PAGES = 50
MAX_FILE_BYTES = 8 * 1024 * 1024


def parse_pages(spec: Any, *, allow_reverse: bool = False) -> list[int]:
    """1-based inclusive ranges: ``1-3,5`` → [1, 2, 3, 5]. Order is kept."""
    if isinstance(spec, (list, tuple)):
        tokens = [str(item).strip() for item in spec if str(item).strip()]
        text = ",".join(tokens)
    elif isinstance(spec, int) and not isinstance(spec, bool):
        text = str(spec)
    else:
        text = (str(spec or "")).strip()
    text = _PAGE_PREFIX.sub("", text).strip()
    text = _PAGE_TO.sub("-", text)
    if not text:
        raise ValueError("pages is empty.")
    out: list[int] = []
    seen: set[int] = set()
    for raw in text.split(","):
        token = _PAGE_PREFIX.sub("", raw.strip()).strip()
        if not token:
            continue
        match = _PAGE_TOKEN.fullmatch(token)
        if match is None:
            raise ValueError(f"pages {spec!r} is not a page list (try 1-3,5).")
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start < 1 or end < 1:
            raise ValueError("pages are 1-based; 0 is not a page.")
        if end < start and not allow_reverse:
            raise ValueError(f"page range {token} is backwards.")
        step = 1 if end >= start else -1
        for number in range(start, end + step, step):
            if number in seen:
                continue
            seen.add(number)
            out.append(number)
    if not out:
        raise ValueError("pages is empty.")
    return out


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


def _stem(raw: str, fallback: str) -> str:
    leaf = Path((raw or "").replace("\\", "/")).name
    stem = _SAFE_STEM.sub("-", Path(leaf).stem).strip(".-")
    return stem or fallback


def _parse_path_list(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    text = str(raw).strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    return [part.strip() for part in text.split(",") if part.strip()]


def _degrees(raw: Any) -> int:
    if raw is None or raw == "":
        raise ValueError("rotate needs degrees: 90, 180, or 270.")
    cleaned = _DEG_SUFFIX.sub("", str(raw).strip()).strip() if isinstance(raw, str) else raw
    try:
        value = float(cleaned)
    except (TypeError, ValueError) as exc:
        raise ValueError("rotate degrees must be 90, 180, or 270.") from exc
    if value in {-90.0, -180.0, -270.0}:
        value = (360.0 + value) % 360.0
    if value not in {90.0, 180.0, 270.0}:
        raise ValueError("rotate degrees must be 90, 180, or 270, not 0 or 45.")
    return int(value)


class PdfAssembleTool:
    name = "pdf"
    description = (
        "Inspect or reshape PDFs under workspace roots. info reads page count, "
        "sizes, and metadata without writing. merge, split, rotate, reorder, "
        "and delete_pages write a NEW file (never overwrite a source). Default "
        "dest is the active project's outputs/ folder; pass dest= for another "
        "workspace path. merge takes paths in order. split/reorder/delete_pages "
        "need path plus pages (1-based, e.g. 1-3,5). rotate needs path plus "
        "degrees 90/180/270 and optional pages. Caps: 50 source pages copied, "
        "8 MB per file. Form fill is not supported, pypdf appearances are not "
        "reliable here; use document to make a new PDF. Write actions require "
        "Allow. Do not use doc_extract (that reads) or document (that creates from text)."
    )
    risk = "write"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["info", "merge", "split", "rotate", "reorder", "delete_pages"],
                "description": (
                    "info inspects page count/sizes/metadata; merge concatenates PDFs "
                    "in paths order; split writes the pages list; rotate rotates at "
                    "90/180/270 degrees; reorder writes pages in new order; "
                    "delete_pages omits listed pages"
                ),
            },
            "path": {
                "type": "string",
                "description": (
                    "Source PDF for split/rotate, or a single merge input "
                    "(name:relative/path when multi-root)"
                ),
            },
            "paths": {
                "type": "string",
                "description": (
                    "merge: comma-separated paths or a JSON array, in the "
                    "order they should appear"
                ),
            },
            "pages": {
                "type": "string",
                "description": (
                    "1-based page list for split (required) or rotate "
                    "(optional), e.g. 1-3,5"
                ),
            },
            "degrees": {
                "type": "integer",
                "description": "rotate only: 90, 180, or 270 clockwise",
                "enum": [90, 180, 270],
            },
            "dest": {
                "type": "string",
                "description": (
                    "Output PDF path under a workspace root. Omitted: a new "
                    "file under the active project's outputs/, never the source"
                ),
            },
        },
        "required": ["action"],
    }

    def __init__(self, roots: list[str] | WorkspaceRoots) -> None:
        if isinstance(roots, WorkspaceRoots):
            self.workspace = roots
        else:
            self.workspace = WorkspaceRoots.from_paths(list(roots))

    async def run(self, **kwargs: Any) -> ToolResult:
        return await asyncio.to_thread(self._run, kwargs)

    def _run(self, kwargs: dict[str, Any]) -> ToolResult:
        action = str(kwargs.get("action") or "").strip().lower()
        if action not in _ACTIONS:
            return ToolResult(
                ok=False,
                output=(
                    "Unknown action. Use info, merge, split, rotate, reorder, or delete_pages. "
                    "Form fill is not supported."
                ),
            )
        normalized = dict(kwargs)
        if not normalized.get("paths") and normalized.get("files") is not None:
            normalized["paths"] = normalized.get("files")
        if not normalized.get("path") and normalized.get("file") is not None:
            normalized["path"] = normalized.get("file")
        if not normalized.get("dest"):
            normalized["dest"] = normalized.get("output") or normalized.get("out")
        if normalized.get("degrees") is None and normalized.get("angle") is not None:
            normalized["degrees"] = normalized.get("angle")
        try:
            sources = self._sources(action, normalized)
            if action == "info":
                return self._info(sources[0])
            picked = self._page_picks(action, normalized, sources)
            dest = self._dest(
                str(normalized.get("dest") or "").strip(),
                action=action,
                sources=sources,
                pages=picked,
                degrees=normalized.get("degrees"),
            )
            n_pages, degrees = self._write(action, sources, picked, dest, normalized)
        except PermissionError as exc:
            return ToolResult(ok=False, output=str(exc))
        except ValueError as exc:
            return ToolResult(ok=False, output=str(exc))
        except OSError as exc:
            return ToolResult(ok=False, output=f"Could not assemble PDF: {exc}")
        except Exception as exc:
            return ToolResult(ok=False, output=f"Could not assemble PDF: {exc}")

        resolved = self.workspace.resolve(str(dest), for_write=False)
        shown = resolved.qualified(multi=len(self.workspace) > 1)
        extra = f", rotated {degrees}" if degrees else ""
        return ToolResult(
            ok=True,
            output=(
                f"Wrote {shown} ({n_pages} page{'s' if n_pages != 1 else ''}"
                f"{extra}). Open that file."
            ),
            data={
                "path": shown,
                "abs_path": str(dest.resolve()),
                "action": action,
                "pages": picked,
                "n_pages": n_pages,
                "degrees": degrees,
                "sources": [self._label(path) for path in sources],
            },
        )

    def _sources(self, action: str, kwargs: dict[str, Any]) -> list[Path]:
        raw_paths = _parse_path_list(kwargs.get("paths"))
        raw_path = str(kwargs.get("path") or "").strip()
        if action == "merge":
            items = raw_paths or _parse_path_list(raw_path)
            if not items:
                raise ValueError("merge needs paths (comma list or JSON array).")
        else:
            if not raw_path:
                raise ValueError(f"{action} needs path.")
            items = [raw_path]
        found: list[Path] = []
        for item in items:
            path = self._open_source(item)
            if not path.is_file():
                raise ValueError(f"No PDF at {item!r}.")
            if path.suffix.lower() != ".pdf":
                raise ValueError(f"{item!r} is not a PDF.")
            try:
                size = path.stat().st_size
            except OSError as exc:
                raise ValueError(f"Cannot read {item!r}: {exc}") from exc
            if size > MAX_FILE_BYTES:
                raise ValueError(
                    f"{item!r} is over {MAX_FILE_BYTES // (1024 * 1024)} MB."
                )
            found.append(path)
        return found

    def _label(self, path: Path) -> str:
        """Name a source the model can pass back.

        A file inside a workspace root keeps the workspace label. A file
        opened from the data-folder output or drop path keeps that short form.
        Anything else still raises, so a label cannot point outside both.
        """
        try:
            hit = self.workspace.resolve(str(path), for_write=False)
        except PermissionError:
            reported = resolve_reported_output_path(str(path))
            if reported and Path(reported).resolve() == path.resolve():
                return display_path(path)
            dropped = resolve_drop_file(str(path), suffixes={".pdf"})
            if dropped and Path(dropped).resolve() == path.resolve():
                return display_path(path)
            raise
        return hit.qualified(multi=len(self.workspace) > 1)

    def _open_source(self, item: str) -> Path:
        """Workspace read, then reported outputs or staged drop files.

        A relative outputs/documents path is joined onto the project and
        misses the drop tray. Parent segments and arbitrary outside paths
        still raise from the workspace check.
        """
        try:
            resolved = self.workspace.resolve_read(item)
        except PermissionError:
            reported = resolve_reported_output_path(item)
            if reported:
                return Path(reported)
            dropped = resolve_drop_file(item, suffixes={".pdf"})
            if dropped:
                return Path(dropped)
            raise
        path = resolved.path
        if path.is_file():
            return path
        reported = resolve_reported_output_path(item)
        if reported:
            return Path(reported)
        dropped = resolve_drop_file(item, suffixes={".pdf"})
        if dropped:
            return Path(dropped)
        return path

    def _info(self, path: Path) -> ToolResult:
        from pypdf import PdfReader

        label = self._label(path)
        size_bytes = path.stat().st_size
        size_str = (
            f"{size_bytes / (1024 * 1024):.2f} MB"
            if size_bytes >= 1024 * 1024
            else f"{max(1, size_bytes // 1024)} KB"
        )
        reader = PdfReader(str(path))
        encrypted = bool(getattr(reader, "is_encrypted", False))
        if encrypted:
            return ToolResult(
                ok=True,
                output=f"{label}: encrypted PDF ({size_str}).",
                data={
                    "path": label,
                    "abs_path": str(path.resolve()),
                    "action": "info",
                    "encrypted": True,
                    "size_bytes": size_bytes,
                },
            )
        n_pages = len(reader.pages)
        meta: dict[str, str] = {}
        raw_meta = getattr(reader, "metadata", None)
        if raw_meta:
            for key, field in (("/Title", "title"), ("/Author", "author"), ("/Creator", "creator")):
                val = raw_meta.get(key)
                if val is not None and str(val).strip():
                    meta[field] = str(val).strip()
        page_rows: list[str] = []
        for idx, page in enumerate(reader.pages[:20], start=1):
            box = page.mediabox
            w = round(float(box.width))
            h = round(float(box.height))
            rot = int(page.get("/Rotate", 0) or 0)
            rot_note = f" rot={rot}" if rot else ""
            page_rows.append(f"p{idx}: {w}x{h}pt{rot_note}")
        lines = [f"{label}: {n_pages} page(s), {size_str}."]
        if meta:
            lines.append(
                "Metadata: " + ", ".join(f"{k}={v}" for k, v in meta.items())
            )
        if page_rows:
            suffix = f" (+{n_pages - 20} more)" if n_pages > 20 else ""
            lines.append("Pages: " + "; ".join(page_rows) + suffix)
        return ToolResult(
            ok=True,
            output="\n".join(lines),
            data={
                "path": label,
                "abs_path": str(path.resolve()),
                "action": "info",
                "encrypted": False,
                "n_pages": n_pages,
                "size_bytes": size_bytes,
                "metadata": meta,
            },
        )

    def _page_picks(
        self,
        action: str,
        kwargs: dict[str, Any],
        sources: list[Path],
    ) -> list[int]:
        from pypdf import PdfReader

        raw_pages = kwargs.get("pages")
        raw = "" if raw_pages is None else str(raw_pages).strip()
        if action in {"split", "reorder", "delete_pages"} and not raw_pages:
            raise ValueError(f"{action} needs pages, e.g. 1-3,5.")
        wanted = (
            parse_pages(raw_pages, allow_reverse=(action == "reorder"))
            if raw_pages is not None and raw != ""
            else None
        )

        counts: list[int] = []
        total = 0
        for path in sources:
            reader = PdfReader(str(path))
            if getattr(reader, "is_encrypted", False):
                raise ValueError(f"{path.name} is encrypted.")
            n = len(reader.pages)
            if n < 1:
                raise ValueError(f"{path.name} has no pages.")
            counts.append(n)
            total += n

        if action == "merge":
            if total > MAX_SOURCE_PAGES:
                raise ValueError(
                    f"Refusing {total} source pages (cap {MAX_SOURCE_PAGES})."
                )
            return list(range(1, total + 1))

        n = counts[0]
        if wanted is None:
            if n > MAX_SOURCE_PAGES:
                raise ValueError(
                    f"Refusing {n} source pages (cap {MAX_SOURCE_PAGES})."
                )
            return list(range(1, n + 1))
        missing = [page for page in wanted if page > n]
        if missing:
            raise ValueError(
                f"{sources[0].name} has {n} page(s); {missing[0]} is past the end."
            )
        if action == "delete_pages":
            drop_set = set(wanted)
            kept = [page for page in range(1, n + 1) if page not in drop_set]
            if not kept:
                raise ValueError(f"Refusing to remove every page from {sources[0].name}.")
            if len(kept) > MAX_SOURCE_PAGES:
                raise ValueError(
                    f"Refusing {len(kept)} source pages (cap {MAX_SOURCE_PAGES})."
                )
            return kept
        if len(wanted) > MAX_SOURCE_PAGES:
            raise ValueError(
                f"Refusing {len(wanted)} source pages (cap {MAX_SOURCE_PAGES})."
            )
        return wanted

    def _dest(
        self,
        raw: str,
        *,
        action: str,
        sources: list[Path],
        pages: list[int],
        degrees: Any,
    ) -> Path:
        source_set = {path.resolve() for path in sources}
        stem = self._default_stem(action, sources, pages, degrees)
        if raw:
            leaf = Path(raw.replace("\\", "/"))
            dest_str = raw if leaf.suffix.lower() == ".pdf" else f"{raw}.pdf"
            dest = self.workspace.resolve(dest_str, for_create=True).path
            if dest.resolve() in source_set:
                raise ValueError(
                    "Refusing to overwrite a source PDF. Omit dest or pick another path."
                )
            if dest.exists():
                dest = _unique_dest(dest.parent, dest.stem, ".pdf")
        else:
            folder = self.workspace.resolve("outputs", for_create=True).path
            ensure(folder)
            dest = _unique_dest(folder, stem, ".pdf")
            if dest.resolve() in source_set:
                dest = _unique_dest(folder, f"{stem}-out", ".pdf")
        ensure(dest.parent)
        if dest.resolve() in source_set:
            raise ValueError(
                "Refusing to overwrite a source PDF. Omit dest or pick another path."
            )
        return dest

    def _default_stem(
        self,
        action: str,
        sources: list[Path],
        pages: list[int],
        degrees: Any,
    ) -> str:
        base = _stem(sources[0].name, action)
        if action == "merge":
            return f"{base}-merged" if len(sources) == 1 else "merged"
        if action == "split":
            label = ",".join(str(n) for n in pages[:8])
            return _stem(f"{base}-p{label}", f"{base}-split")
        if action == "reorder":
            return f"{base}-reordered"
        if action == "delete_pages":
            return f"{base}-trimmed"
        deg = ""
        try:
            deg = str(_degrees(degrees))
        except ValueError:
            deg = ""
        return f"{base}-rot{deg}" if deg else f"{base}-rot"

    def _write(
        self,
        action: str,
        sources: list[Path],
        pages: list[int],
        dest: Path,
        kwargs: dict[str, Any],
    ) -> tuple[int, int | None]:
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter()
        degrees: int | None = None
        if action == "merge":
            for path in sources:
                writer.append(str(path))
        elif action in {"split", "reorder", "delete_pages"}:
            reader = PdfReader(str(sources[0]))
            for number in pages:
                writer.add_page(reader.pages[number - 1])
        else:
            degrees = _degrees(kwargs.get("degrees"))
            reader = PdfReader(str(sources[0]))
            for number in pages:
                page = reader.pages[number - 1]
                page.rotate(degrees)
                writer.add_page(page)
        try:
            with dest.open("wb") as handle:
                writer.write(handle)
        except Exception:
            if dest.exists():
                dest.unlink(missing_ok=True)
            raise
        return len(writer.pages), degrees
