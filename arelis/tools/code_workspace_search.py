"""Search, find, and binary-sniffing helpers for CodeWorkspaceTool."""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from arelis.profile import is_approvals_file
from arelis.tools.base import ToolResult

# Folders that make a recursive search useless if walked. `.git` alone holds a
# copy of every string that was ever committed, so grepping it returns the
# history of the answer instead of the answer.
_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        "env",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        "dist",
        "build",
        ".egg-info",
        ".next",
        ".idea",
        ".vscode",
    }
)

# Caps, in the order they bite. These are not tuning knobs: this runs on a
# worker thread whose event loop also delivers events and drives the confirm
# gate, so an unbounded walk is a frozen stop button.
_SEARCH_MAX_FILES = 4000
_SEARCH_MAX_FILE_BYTES = 2_000_000
_SEARCH_MAX_RESULTS = 200
_SEARCH_DEFAULT_RESULTS = 50
_SEARCH_LINE_CHARS = 200
# Enough to catch a NUL in any real binary header without reading the file.
_BINARY_SNIFF = 8192


def _is_probably_binary(path: Path) -> bool:
    """A NUL byte near the top. Cheap, and wrong only for exotic text encodings.

    Worth having rather than trusting the suffix: `.dat` and no extension at
    all are both common, and dumping a PNG's bytes into the transcript burns
    the context window on noise.
    """
    try:
        with path.open("rb") as handle:
            return b"\x00" in handle.read(_BINARY_SNIFF)
    except OSError:
        return True


def _walk_files(root: Path, *, glob: str = "") -> Iterator[Path]:
    """Every file under root, skipping the folders that only add noise.

    `os.walk` rather than `Path.rglob` specifically so `_SKIP_DIRS` can be
    pruned in place, `rglob` would descend into `node_modules` in full and
    then filter, which is the slow way to get the same list.
    """
    seen = 0
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.endswith(".egg-info")]
        here = Path(current)
        for name in sorted(files):
            if glob and not fnmatch.fnmatch(name, glob):
                continue
            path = here / name
            if is_approvals_file(path):
                continue
            seen += 1
            if seen > _SEARCH_MAX_FILES:
                return
            yield path


def cap_results(raw: Any) -> int:
    try:
        wanted = int(raw)
    except (TypeError, ValueError):
        wanted = _SEARCH_DEFAULT_RESULTS
    if wanted <= 0:
        wanted = _SEARCH_DEFAULT_RESULTS
    return min(wanted, _SEARCH_MAX_RESULTS)


def search_root(tool: Any, path_str: str) -> tuple[Path, str]:
    """(folder to walk, label). Raises PermissionError outside the roots.

    `resolve_read` is what keeps a search inside the sandbox, without it
    `path="../.."` walks the drive, which would make this the widest hole
    in the tool rather than its most useful action.
    """
    resolved = tool._resolve(path_str or ".", for_read=True)
    target = resolved.path
    if target.is_file():
        target = target.parent
    return target, resolved.qualified(multi=len(tool.workspace) > 1)


def display_rel(tool: Any, file: Path) -> str:
    """Path as the user would type it back, so a hit can go straight into read."""
    for entry in tool.workspace.roots:
        try:
            rel = file.resolve().relative_to(entry.path.resolve())
        except (ValueError, OSError):
            continue
        shown = rel.as_posix()
        return f"{entry.name}:{shown}" if len(tool.workspace) > 1 else shown
    return file.name


def grep_workspace(
    tool: Any,
    path_str: str,
    query: str,
    *,
    glob: str = "",
    regex: bool = False,
    max_results: Any = None,
) -> ToolResult:
    """Search file contents."""
    needle = (query or "").strip()
    if not needle:
        return ToolResult(
            ok=False,
            output="grep needs a query (the text to search for).",
        )
    if regex:
        try:
            pattern = re.compile(query, re.IGNORECASE)
        except re.error as exc:
            return ToolResult(
                ok=False,
                output=f"Bad regex: {exc}. Drop regex=true to search for it literally.",
            )
    else:
        # Literal by default. Most searches are for a name that contains
        # (, ., * or + — treating those as regex silently changes the
        # question, or raises on text the user typed verbatim.
        pattern = re.compile(re.escape(needle), re.IGNORECASE)

    root, label = search_root(tool, path_str)
    if not root.is_dir():
        return ToolResult(ok=False, output=f"Not found: {label}")
    cap = cap_results(max_results)
    hits: list[str] = []
    structured: list[dict[str, Any]] = []
    files_with_hits = 0
    truncated = False
    for file in _walk_files(root, glob=glob):
        if len(hits) >= cap:
            truncated = True
            break
        try:
            if file.stat().st_size > _SEARCH_MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        if _is_probably_binary(file):
            continue
        try:
            text = file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = display_rel(tool, file)
        found_here = False
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not pattern.search(line):
                continue
            found_here = True
            body = line.strip()[:_SEARCH_LINE_CHARS]
            hits.append(f"{rel}:{lineno}: {body}")
            structured.append({"path": rel, "line": lineno, "text": body})
            if len(hits) >= cap:
                truncated = True
                break
        if found_here:
            files_with_hits += 1
    if not hits:
        where = f" under {label}" if path_str not in {"", "."} else ""
        scope = f" matching {glob}" if glob else ""
        return ToolResult(
            ok=True,
            output=f"No match for {needle!r}{where}{scope}.",
            data={"action": "grep", "matches": 0},
        )
    lines = list(hits)
    if truncated:
        lines.append(
            f"[stopped at {cap} matches, narrow it with glob= or path=, or raise max_results]"
        )
    return ToolResult(
        ok=True,
        output="\n".join(lines),
        data={
            "action": "grep",
            "matches": len(hits),
            "files": files_with_hits,
            "truncated": truncated,
            "hits": structured,
        },
    )


def find_workspace(
    tool: Any,
    path_str: str,
    query: str,
    *,
    glob: str = "",
    max_results: Any = None,
) -> ToolResult:
    """Search file *names*."""
    needle = (query or "").strip().lower()
    if not needle and not glob:
        return ToolResult(
            ok=False,
            output="find needs a query (part of the name) or a glob.",
        )
    root, label = search_root(tool, path_str)
    if not root.is_dir():
        return ToolResult(ok=False, output=f"Not found: {label}")
    cap = cap_results(max_results)
    found: list[str] = []
    structured: list[dict[str, Any]] = []
    truncated = False
    for file in _walk_files(root, glob=glob):
        if needle and needle not in file.name.lower():
            continue
        if len(found) >= cap:
            truncated = True
            break
        rel = display_rel(tool, file)
        found.append(rel)
        structured.append({"path": rel, "line": 1, "text": file.name})
    if not found:
        asked = needle or glob
        return ToolResult(
            ok=True,
            output=f"No file matching {asked!r} under {label}.",
            data={"action": "find", "matches": 0},
        )
    lines = list(found)
    if truncated:
        lines.append(f"[stopped at {cap} names, narrow it with glob= or path=]")
    return ToolResult(
        ok=True,
        output="\n".join(lines),
        data={
            "action": "find",
            "matches": len(found),
            "truncated": truncated,
            "hits": structured,
        },
    )
