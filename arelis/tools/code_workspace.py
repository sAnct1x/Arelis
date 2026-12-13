from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from arelis.core.document_refs import resolve_reported_output_path
from arelis.paths import user_data_dir
from arelis.tools.base import ToolResult
from arelis.tools.code_workspace_patch import (
    _DEV_NULL,
    _GIT_META_PREFIXES,
    _HUNK_HEADER,
    _apply_hunks,
    _diff_header_path,
    _FileDiff,
    _Hunk,
    _is_binary_diff,
    _parse_unified_diff,
    _PatchError,
    _read_hunk,
    apply_workspace_patch,
    commit_patch_plan,
)
from arelis.tools.code_workspace_search import (
    _BINARY_SNIFF,
    _SEARCH_DEFAULT_RESULTS,
    _SEARCH_LINE_CHARS,
    _SEARCH_MAX_FILE_BYTES,
    _SEARCH_MAX_FILES,
    _SEARCH_MAX_RESULTS,
    _SKIP_DIRS,
    _is_probably_binary,
    _walk_files,
    cap_results,
    display_rel,
    find_workspace,
    grep_workspace,
    search_root,
)
from arelis.tools.confirm_preview import workspace_confirm
from arelis.tools.safety import redact_secrets
from arelis.workspace import FOLDER_CHOICE_HELP, ResolvedPath, WorkspaceRoots

# Directory listings are capped so a node_modules-sized folder cannot flood the
# model's context. The cap is reported in the output, otherwise the model treats
# a clipped listing as the complete contents of the directory.
_MAX_LIST_ENTRIES = 500
# Zip containers usually trip the NUL sniff. A short PDF often does not,
# and it is still not text. Suffix only, never the words in the ask.
_DOC_EXTRACT_SUFFIXES = frozenset({".docx", ".xlsx", ".pptx", ".pdf"})

__all__ = [
    "_BINARY_SNIFF",
    "_DEV_NULL",
    "_DOC_EXTRACT_SUFFIXES",
    "_GIT_META_PREFIXES",
    "_HUNK_HEADER",
    "_MAX_LIST_ENTRIES",
    "_SEARCH_DEFAULT_RESULTS",
    "_SEARCH_LINE_CHARS",
    "_SEARCH_MAX_FILES",
    "_SEARCH_MAX_FILE_BYTES",
    "_SEARCH_MAX_RESULTS",
    "_SKIP_DIRS",
    "CodeWorkspaceTool",
    "_FileDiff",
    "_Hunk",
    "_PatchError",
    "_apply_hunks",
    "_diff_header_path",
    "_is_binary_diff",
    "_is_probably_binary",
    "_output_hit",
    "_parse_unified_diff",
    "_read_hunk",
    "_walk_files",
]


def _output_hit(path: Path) -> ResolvedPath:
    """A reported output file, labeled the way the other file tools open it.

    Rooting the hit at the file's parent makes qualified() the bare filename.
    That name joins onto the workspace and misses the data folder. The data
    folder relative form (outputs/documents/Name.pdf) is the path pdf,
    workspace, and doc_extract already accept.
    """
    root = user_data_dir().resolve()
    try:
        path.resolve().relative_to(root)
    except (OSError, ValueError):
        root = path.parent
    return ResolvedPath(path=path, root_name="outputs", root=root)


class CodeWorkspaceTool:
    name = "workspace"
    description = (
        "Sandboxed file ops under allowed roots. "
        "Actions: list, read, grep, find, write, edit, patch, delete, move, "
        "rename, copy, keep. Use list/read/grep/find freely; write/edit/patch "
        "change files. "
        "To locate something you do not have the path for, use grep with "
        "query= (searches file contents, returns path:line) or find with "
        "query= (searches file names), do not walk the tree with repeated "
        "list calls. "
        "Use patch (or apply) with a unified diff in diff=/patch=/content= "
        "when the change arrived as ---/+++ hunks, do not flatten it into "
        "edit old/new. "
        "Use delete to remove a file they asked you to remove, and "
        "move/rename/copy with to= for the new path, do not read a file and "
        "write it back under another name. "
        "Use keep when the user says keep this / put this on the desk "
        "/ jot this down, that writes a short note into notes/ on the "
        "active project. Do not use memory remember for a page they want "
        "to reopen. With multiple projects, qualify paths as name:relative/path."
    )
    # Registered as read because list/read dominate. write/edit/patch are
    # gated by ToolRegistry.needs_confirm inspecting the action argument.
    risk = "read"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "list",
                    "read",
                    "grep",
                    "find",
                    "write",
                    "edit",
                    "patch",
                    "apply",
                    "delete",
                    "move",
                    "rename",
                    "copy",
                    "keep",
                ],
                "description": "Workspace action",
            },
            "path": {
                "type": "string",
                "description": (
                    "Path relative to a root, or name:relative/path. The "
                    "source for move/rename/copy"
                ),
            },
            "to": {
                "type": "string",
                "description": (
                    "Destination path for move/rename/copy. Must also be "
                    "inside an allowed root; an existing file is never "
                    "overwritten"
                ),
            },
            "text": {
                "type": "string",
                "description": "Note body for action=keep (or use content)",
            },
            "title": {
                "type": "string",
                "description": "Optional short title for action=keep",
            },
            "content": {
                "type": "string",
                "description": "Full file content for write, or a unified diff for patch",
            },
            "diff": {
                "type": "string",
                "description": "Unified diff for action=patch (or use patch/content)",
            },
            "patch": {
                "type": "string",
                "description": "Unified diff for action=patch (alias of diff)",
            },
            "old": {"type": "string", "description": "Exact text to replace for edit"},
            "new": {"type": "string", "description": "Replacement text for edit"},
            "max_chars": {"type": "integer", "description": "Read truncation limit"},
            "query": {
                "type": "string",
                "description": (
                    "What to search for. Text inside files for grep, part of "
                    "the filename for find. Literal unless regex=true"
                ),
            },
            "glob": {
                "type": "string",
                "description": ("Filename filter for grep/find, e.g. *.py or *.md"),
            },
            "regex": {
                "type": "boolean",
                "description": "Treat query as a regular expression (default false)",
            },
            "max_results": {
                "type": "integer",
                "description": "Cap on grep/find results (default 50, max 200)",
            },
        },
        "required": ["action"],
    }

    def __init__(self, roots: list[str] | WorkspaceRoots) -> None:
        if isinstance(roots, WorkspaceRoots):
            self.workspace = roots
        else:
            self.workspace = WorkspaceRoots.from_paths(list(roots))
        # Kept for tests/callers that still inspect .roots as paths.
        self.roots = [r.path for r in self.workspace.roots]

    def confirm_detail(self, args: dict[str, Any]) -> str:
        return workspace_confirm(self.workspace, args)

    def _resolve(self, path_str: str, *, for_create: bool = False, for_read: bool = False):
        # Writes never honor external grants; list/read may.
        if for_create:
            return self.workspace.resolve(path_str, for_create=True)
        if for_read:
            return self.workspace.resolve_read(path_str)
        return self.workspace.resolve(path_str, for_create=False)

    def _resolve_open(self, path_str: str) -> ResolvedPath:
        """Read and list only. Writes stay on ``_resolve``.

        When the workspace join misses, open the path document or
        research_report reported if that file stays inside outputs/documents
        or outputs/research. A parent segment and any other outside path
        still raise, same as a plain workspace read.
        """
        try:
            resolved = self._resolve(path_str, for_read=True)
        except PermissionError:
            reported = resolve_reported_output_path(path_str)
            if not reported:
                raise
            return _output_hit(Path(reported))
        if resolved.path.exists():
            return resolved
        reported = resolve_reported_output_path(path_str)
        if not reported:
            return resolved
        return _output_hit(Path(reported))

    async def run(self, **kwargs: Any) -> ToolResult:
        action = (kwargs.get("action") or "").lower()
        path_str = kwargs.get("path")
        if not action:
            return ToolResult(ok=False, output="Missing action")
        try:
            if action == "list":
                # Omitted path + multiple roots → project names (discovery).
                # Explicit "." lists the active project's root.
                if (path_str is None or str(path_str).strip() == "") and len(self.workspace) > 1:
                    return ToolResult(
                        ok=True,
                        output="\n".join(
                            f"[project] {name}"
                            + (" (active)" if name == self.workspace.active else "")
                            for name in self.workspace.names()
                        ),
                    )
                return await asyncio.to_thread(self._list, path_str or ".")

            if action in {"grep", "search"}:
                return await asyncio.to_thread(
                    self._grep,
                    str(path_str or "."),
                    str(kwargs.get("query") or kwargs.get("text") or ""),
                    glob=str(kwargs.get("glob") or ""),
                    regex=bool(kwargs.get("regex")),
                    max_results=kwargs.get("max_results"),
                )
            if action == "find":
                return await asyncio.to_thread(
                    self._find,
                    str(path_str or "."),
                    str(kwargs.get("query") or kwargs.get("name") or ""),
                    glob=str(kwargs.get("glob") or ""),
                    max_results=kwargs.get("max_results"),
                )

            if action == "keep":
                body = str(kwargs.get("text") or kwargs.get("content") or kwargs.get("fact") or "")
                title = str(kwargs.get("title") or "")
                return await asyncio.to_thread(self._keep, body, title)

            if action in {"patch", "apply"}:
                blob = kwargs.get("diff")
                if blob is None:
                    blob = kwargs.get("patch")
                if blob is None:
                    blob = kwargs.get("content")
                if blob is None:
                    return ToolResult(
                        ok=False,
                        output="patch requires a unified diff (diff, patch, or content)",
                    )
                return await asyncio.to_thread(self._patch, str(blob))

            if not path_str:
                return ToolResult(ok=False, output="Missing path")

            # Every branch below touches the disk. Filesystem calls block, and
            # this coroutine shares its event loop with event delivery and the
            # confirm gate, so a large file would otherwise freeze the UI and
            # make the stop button unresponsive.
            if action == "read":
                return await asyncio.to_thread(
                    self._read, str(path_str), int(kwargs.get("max_chars", 100000))
                )
            if action == "write":
                content = kwargs.get("content")
                if content is None:
                    return ToolResult(
                        ok=False,
                        output=(
                            "Missing content. Pass content= with the file body. "
                            "An empty file needs content with an empty string."
                        ),
                    )
                return await asyncio.to_thread(self._write, str(path_str), str(content))
            if action == "edit":
                old = kwargs.get("old")
                new = kwargs.get("new")
                if old is None or new is None:
                    return ToolResult(ok=False, output="edit requires old and new")
                return await asyncio.to_thread(self._edit, str(path_str), str(old), str(new))

            if action in {"delete", "remove"}:
                return await asyncio.to_thread(self._delete, str(path_str))
            if action in {"move", "rename", "copy"}:
                to = kwargs.get("to") or kwargs.get("dest") or kwargs.get("new_path")
                if not to:
                    return ToolResult(
                        ok=False,
                        output=f"{action} requires to (the new path).",
                    )
                return await asyncio.to_thread(
                    self._relocate, str(path_str), str(to), copy=action == "copy"
                )

            return ToolResult(ok=False, output=f"Unknown action: {action}")
        except PermissionError as exc:
            return ToolResult(
                ok=False,
                output=(
                    f"{exc} {FOLDER_CHOICE_HELP} Or allow a "
                    "read of the path they named. Do not list a parent folder "
                    "(C:\\Users, Documents, …)."
                ),
            )
        except Exception as exc:
            return ToolResult(ok=False, output=f"workspace failed: {exc}")

    def _cap(self, raw: Any) -> int:
        return cap_results(raw)

    def _search_root(self, path_str: str) -> tuple[Path, str]:
        return search_root(self, path_str)

    def _grep(
        self,
        path_str: str,
        query: str,
        *,
        glob: str = "",
        regex: bool = False,
        max_results: Any = None,
    ) -> ToolResult:
        return grep_workspace(
            self,
            path_str,
            query,
            glob=glob,
            regex=regex,
            max_results=max_results,
        )

    def _find(
        self,
        path_str: str,
        query: str,
        *,
        glob: str = "",
        max_results: Any = None,
    ) -> ToolResult:
        return find_workspace(
            self,
            path_str,
            query,
            glob=glob,
            max_results=max_results,
        )

    def _display_rel(self, file: Path) -> str:
        return display_rel(self, file)

    def _list(self, path_str: str) -> ToolResult:
        resolved = self._resolve_open(path_str)
        target = resolved.path
        if not target.exists():
            label = resolved.qualified(multi=len(self.workspace) > 1)
            return ToolResult(ok=False, output=f"Not found: {label}")
        if target.is_file():
            return ToolResult(
                ok=True,
                output=resolved.qualified(multi=len(self.workspace) > 1),
                data=self._path_data(resolved),
            )
        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        shown = entries[:_MAX_LIST_ENTRIES]
        lines = [("[dir] " if p.is_dir() else "[file] ") + p.name for p in shown]
        if len(entries) > len(shown):
            lines.append(f"[{len(entries) - len(shown)} more entries not shown]")
        return ToolResult(
            ok=True,
            output="\n".join(lines) or "(empty)",
            data=self._path_data(resolved),
        )

    def _read(self, path_str: str, max_chars: int) -> ToolResult:
        resolved = self._resolve_open(path_str)
        path = resolved.path
        if not path.is_file():
            return ToolResult(ok=False, output=f"Not a file: {path}")
        label = resolved.qualified(multi=len(self.workspace) > 1)
        if path.suffix.lower() in _DOC_EXTRACT_SUFFIXES:
            data = self._path_data(resolved)
            data["next_tool"] = "doc_extract"
            return ToolResult(
                ok=False,
                output=f"{label} is not text. Call doc_extract path={label}.",
                data=data,
            )
        if _is_probably_binary(path):
            return ToolResult(
                ok=False,
                output=f"{label} is not text.",
                data=self._path_data(resolved),
            )
        text = redact_secrets(path.read_text(encoding="utf-8", errors="replace"))
        out = text[:max_chars]
        if len(text) > max_chars:
            out += f"\n\n[truncated to {max_chars} chars]"
        return ToolResult(ok=True, output=out, data=self._path_data(resolved))

    def _write(self, path_str: str, content: str) -> ToolResult:
        resolved = self._resolve(path_str, for_create=True)
        path = resolved.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return ToolResult(
            ok=True,
            output=f"Wrote {resolved.qualified(multi=len(self.workspace) > 1)}",
            data=self._path_data(resolved),
        )

    def _edit(self, path_str: str, old: str, new: str) -> ToolResult:
        # Edit is a write — sandbox only (no external grants); honor read_only.
        resolved = self.workspace.resolve(path_str, for_write=True)
        path = resolved.path
        if not path.is_file():
            return ToolResult(ok=False, output=f"Not a file: {path}")
        text = path.read_text(encoding="utf-8")
        occurrences = text.count(old)
        if occurrences == 0:
            return ToolResult(ok=False, output="old string not found in file")
        # Replace once only. If the anchor is ambiguous the model gets told so
        # and can widen it, which is safer than silently editing the first of
        # several matches and reporting success.
        if occurrences > 1:
            return ToolResult(
                ok=False,
                output=(
                    f"old string appears {occurrences} times in {path}; "
                    "include more surrounding context so the edit is unambiguous"
                ),
            )
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
        return ToolResult(
            ok=True,
            output=f"Edited {resolved.qualified(multi=len(self.workspace) > 1)}",
            data=self._path_data(resolved),
        )

    def _patch(self, diff_text: str) -> ToolResult:
        return apply_workspace_patch(self.workspace, diff_text)

    def _commit_patch_plan(self, planned: list[tuple[Any, str | None]]) -> None:
        commit_patch_plan(planned)

    def _delete(self, path_str: str) -> ToolResult:
        """Remove one file, or one already-empty directory."""
        resolved = self.workspace.resolve(path_str, for_write=True)
        path = resolved.path
        label = resolved.qualified(multi=len(self.workspace) > 1)
        if not path.exists():
            return ToolResult(ok=False, output=f"Not found: {label}")
        if path.is_dir():
            if any(path.iterdir()):
                return ToolResult(
                    ok=False,
                    output=(
                        f"{label} is a directory and is not empty. Delete the "
                        "files inside it first, there is no recursive delete."
                    ),
                )
            path.rmdir()
            return ToolResult(
                ok=True,
                output=f"Deleted empty directory {label}",
                data=self._path_data(resolved),
            )
        path.unlink()
        return ToolResult(ok=True, output=f"Deleted {label}", data=self._path_data(resolved))

    def _relocate(self, path_str: str, to_str: str, *, copy: bool) -> ToolResult:
        """move / rename / copy. Both ends are contained; nothing is clobbered."""
        import shutil

        src = self.workspace.resolve(path_str, for_write=True)
        dst = self.workspace.resolve(to_str, for_create=True)
        multi = len(self.workspace) > 1
        src_label = src.qualified(multi=multi)
        dst_label = dst.qualified(multi=multi)
        verb = "copy" if copy else "move"

        if not src.path.exists():
            return ToolResult(ok=False, output=f"Not found: {src_label}")
        if dst.path.exists():
            return ToolResult(
                ok=False,
                output=(
                    f"{dst_label} already exists. Pick another name, or delete "
                    f"it first, {verb} will not overwrite it."
                ),
            )
        if copy and src.path.is_dir():
            return ToolResult(
                ok=False,
                output=f"{src_label} is a directory; copy handles files only.",
            )

        dst.path.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            shutil.copy2(src.path, dst.path)
            word = "Copied"
        else:
            shutil.move(str(src.path), str(dst.path))
            word = "Moved"
        return ToolResult(
            ok=True,
            output=f"{word} {src_label} → {dst_label}",
            data={**self._path_data(dst), "from": src_label},
        )

    def _keep(self, text: str, title: str) -> ToolResult:
        from arelis.desk import write_note

        item = write_note(self.workspace, text, title=title)
        resolved = self.workspace.resolve(item.abs_path)
        return ToolResult(
            ok=True,
            output=f"On the desk: {item.label}",
            data={
                **self._path_data(resolved),
                "kind": "note",
                "title": item.label,
            },
        )

    def _path_data(self, resolved) -> dict[str, str]:
        multi = len(self.workspace) > 1
        label = (
            str(resolved.path)
            if resolved.root_name == "external"
            else resolved.qualified(multi=multi)
        )
        return {
            "path": label,
            "abs_path": str(resolved.path),
            "root_name": resolved.root_name,
        }
