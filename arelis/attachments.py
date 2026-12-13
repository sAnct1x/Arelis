"""Stage chat attachments under data/drops/ for tool-readable paths."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from arelis.attachments_routing import (
    _ATTACH_KIND_LINE,
    _ATTACH_LINE,
    _DATA,
    _DOC,
    _IMAGE,
    _IMAGE_EDIT_ASK,
    _IMAGE_RESTYLE_ASK,
    _IMAGE_SAME_SEED,
    _IMAGE_SURGICAL_ASK,
    _IMAGE_TEXT_ASK,
    _IMAGE_VARIATIONS_ASK,
    _IMG_EXT,
    _OVERLAY_QUOTED,
    _OVERLAY_SAYS,
    _OVERLAY_TRAIL,
    _PDF,
    _PERSON_IDENTIFY,
    _SHORT_AFFIRM,
    _TEXT,
    _TYPED_IMAGE_TOKEN,
    _UNSAFE,
    NEW_SESSION_TITLE,
    Attachment,
    StageResult,
    attachment_kinds_from_turn,
    detect_kind,
    display_session_title,
    is_short_affirmation,
    overlay_text_from_ask,
    parse_attachments_from_turn,
    route_tool,
    session_title_from_turn,
    split_attachments_turn,
    wants_image_edit,
    wants_image_restyle,
    wants_image_surgical,
    wants_image_text,
    wants_image_variations,
    wants_person_identify,
    wants_same_seed,
)
from arelis.attachments_vision import (
    _CALL_LISTED_TOOLS,
    _DESCRIBE_OFFER,
    _PIXEL_CONTINUE,
    _PIXEL_HEADER,
    _PIXEL_NOTE,
    _PIXEL_RULE,
    _SEE_TOOLS,
    _image_attachment_rows,
    _pixel_attach_line,
    _replace_see_rule,
    _resolved_image_file,
    _rewrite_text_for_pixels,
    _row_attach_path,
    apply_images_to_last_user,
    continue_prior_attachment_ask,
    continue_prior_image_describe,
    format_attachments_block,
    last_user_has_pixels,
    user_content_with_images,
)
from arelis.paths import display_path, state_dir, user_data_dir
from arelis.workspace import (
    _WINDOWS_DRIVE,
    UNSAFE_WINDOWS_PATH_MSG,
    is_unsafe_windows_path,
    safe_resolve,
)

MAX_ATTACHMENTS = 10
MAX_BYTES = 25 * 1024 * 1024  # 25 MiB
DROPS_ROOT = state_dir() / "drops"

__all__ = [
    "DROPS_ROOT",
    "MAX_ATTACHMENTS",
    "MAX_BYTES",
    "NEW_SESSION_TITLE",
    "_ATTACH_KIND_LINE",
    "_ATTACH_LINE",
    "_CALL_LISTED_TOOLS",
    "_DATA",
    "_DESCRIBE_OFFER",
    "_DOC",
    "_IMAGE",
    "_IMAGE_EDIT_ASK",
    "_IMAGE_RESTYLE_ASK",
    "_IMAGE_SAME_SEED",
    "_IMAGE_SURGICAL_ASK",
    "_IMAGE_TEXT_ASK",
    "_IMAGE_VARIATIONS_ASK",
    "_IMG_EXT",
    "_OVERLAY_QUOTED",
    "_OVERLAY_SAYS",
    "_OVERLAY_TRAIL",
    "_PDF",
    "_PERSON_IDENTIFY",
    "_PIXEL_CONTINUE",
    "_PIXEL_HEADER",
    "_PIXEL_NOTE",
    "_PIXEL_RULE",
    "_SEE_TOOLS",
    "_SHORT_AFFIRM",
    "_TEXT",
    "_TYPED_IMAGE_TOKEN",
    "_UNSAFE",
    "AttachError",
    "Attachment",
    "StageResult",
    "_image_attachment_rows",
    "_pixel_attach_line",
    "_rel_posix",
    "_replace_see_rule",
    "_resolve_typed_image",
    "_resolved_image_file",
    "_rewrite_text_for_pixels",
    "_row_attach_path",
    "_safe_name",
    "_unique_dest",
    "apply_images_to_last_user",
    "attach_paths",
    "attachment_kinds_from_turn",
    "continue_prior_attachment_ask",
    "continue_prior_image_describe",
    "detect_kind",
    "display_session_title",
    "format_attachments_block",
    "image_path_tokens",
    "is_short_affirmation",
    "last_user_has_pixels",
    "matrix_turn_payload",
    "overlay_text_from_ask",
    "parse_attachments_from_turn",
    "resolve_staged_path",
    "route_tool",
    "session_title_from_turn",
    "split_attachments_turn",
    "stage_attachment_dicts",
    "stage_bytes",
    "stage_files",
    "stage_image_bytes",
    "stage_typed_images",
    "staged_for_turn",
    "take_composer_attachments",
    "user_content_with_images",
    "user_message_payload",
    "wants_image_edit",
    "wants_image_restyle",
    "wants_image_surgical",
    "wants_image_text",
    "wants_image_variations",
    "wants_person_identify",
    "wants_same_seed",
]


def _safe_name(name: str) -> str:
    base = Path(name).name.strip() or "file"
    cleaned = _UNSAFE.sub("_", base).strip(" ._")
    return cleaned or "file"


def _unique_dest(directory: Path, name: str) -> Path:
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem = Path(name).stem
    suffix = Path(name).suffix
    n = 2
    while True:
        alt = directory / f"{stem}-{n}{suffix}"
        if not alt.exists():
            return alt
        n += 1


def _rel_posix(path: Path) -> str:
    return display_path(path)


def resolve_staged_path(stored: str) -> Path | None:
    """Absolute file for a staged attachment path, or None if it is gone.

    ``Attachment.path`` is workspace-relative posix under ``user_data_dir()``.
    Tests and clipboard pastes may also pass an absolute path. The composer
    rail and the sent bubble share this so they cannot disagree.

    Unsafe Windows prefixes return None and are never resolved.
    """
    raw = (stored or "").strip()
    if not raw:
        return None
    if is_unsafe_windows_path(raw):
        return None
    path = Path(raw)
    candidates: list[Path] = []
    if path.is_absolute():
        candidates.append(path)
    else:
        candidates.append(user_data_dir() / path)
        candidates.append(Path.cwd() / path)
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            if resolved.is_file():
                return resolved
        except OSError:
            continue
    return None


def stage_files(
    paths: list[Path | str],
    *,
    drops_root: Path | None = None,
    max_attachments: int = MAX_ATTACHMENTS,
    max_bytes: int = MAX_BYTES,
    existing_count: int = 0,
) -> StageResult:
    """Copy files into data/drops/<YYYYMMDD>/; return ok + per-file errors."""
    root = drops_root or DROPS_ROOT
    day = datetime.now(UTC).strftime("%Y%m%d")
    dest_dir = root / day
    dest_dir.mkdir(parents=True, exist_ok=True)

    ok: list[Attachment] = []
    errors: list[str] = []
    room = max(0, max_attachments - max(0, existing_count))

    for raw in paths:
        if len(ok) >= room:
            errors.append(f"Attachment limit is {max_attachments} per message.")
            break
        if is_unsafe_windows_path(str(raw)):
            errors.append(UNSAFE_WINDOWS_PATH_MSG)
            continue
        try:
            src = safe_resolve(raw)
        except PermissionError:
            errors.append(UNSAFE_WINDOWS_PATH_MSG)
            continue
        except OSError as exc:
            errors.append(f"Could not resolve {raw}: {exc}")
            continue
        if not src.is_file():
            errors.append(f"Not a file: {src.name}")
            continue
        try:
            size = src.stat().st_size
        except OSError as exc:
            errors.append(f"Could not read {src.name}: {exc}")
            continue
        if size <= 0:
            errors.append(f"Empty file skipped: {src.name}")
            continue
        if size > max_bytes:
            mb = max_bytes / (1024 * 1024)
            errors.append(f"{src.name} is larger than {mb:.0f} MB.")
            continue
        dest = _unique_dest(dest_dir, _safe_name(src.name))
        try:
            shutil.copy2(src, dest)
        except OSError as exc:
            errors.append(f"Could not copy {src.name}: {exc}")
            continue
        ok.append(
            Attachment(
                id=uuid4().hex,
                name=dest.name,
                path=_rel_posix(dest),
                source_path=str(src),
                kind=detect_kind(dest),
                bytes=int(size),
            )
        )
    return StageResult(ok=ok, errors=errors)


def stage_bytes(
    data: bytes,
    name: str,
    *,
    drops_root: Path | None = None,
    max_bytes: int = MAX_BYTES,
    existing_count: int = 0,
    max_attachments: int = MAX_ATTACHMENTS,
) -> StageResult:
    """Write named bytes into drops. Phone uploads land here, same as a desktop drop."""
    if existing_count >= max_attachments:
        return StageResult(
            ok=[],
            errors=[f"Attachment limit is {max_attachments} per message."],
        )
    if not data:
        return StageResult(ok=[], errors=["File was empty."])
    if len(data) > max_bytes:
        mb = max_bytes / (1024 * 1024)
        return StageResult(ok=[], errors=[f"File is larger than {mb:.0f} MB."])
    root = drops_root or DROPS_ROOT
    day = datetime.now(UTC).strftime("%Y%m%d")
    dest_dir = root / day
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(dest_dir, _safe_name(name))
    try:
        dest.write_bytes(data)
    except OSError as exc:
        return StageResult(ok=[], errors=[f"Could not save {name}: {exc}"])
    att = Attachment(
        id=uuid4().hex,
        name=dest.name,
        path=_rel_posix(dest),
        source_path="",
        kind=detect_kind(dest),
        bytes=len(data),
    )
    return StageResult(ok=[att], errors=[])


def stage_image_bytes(
    data: bytes,
    *,
    suffix: str = ".png",
    drops_root: Path | None = None,
    max_bytes: int = MAX_BYTES,
    existing_count: int = 0,
    max_attachments: int = MAX_ATTACHMENTS,
) -> StageResult:
    """Write clipboard/image bytes into drops as paste-<timestamp>.<suffix>."""
    if existing_count >= max_attachments:
        return StageResult(
            ok=[],
            errors=[f"Attachment limit is {max_attachments} per message."],
        )
    if not data:
        return StageResult(ok=[], errors=["Clipboard image was empty."])
    if len(data) > max_bytes:
        mb = max_bytes / (1024 * 1024)
        return StageResult(ok=[], errors=[f"Image is larger than {mb:.0f} MB."])

    root = drops_root or DROPS_ROOT
    day = datetime.now(UTC).strftime("%Y%m%d")
    dest_dir = root / day
    dest_dir.mkdir(parents=True, exist_ok=True)
    ext = suffix if suffix.startswith(".") else f".{suffix}"
    if ext.lower() not in _IMAGE:
        ext = ".png"
    stamp = datetime.now(UTC).strftime("%H%M%S")
    dest = _unique_dest(dest_dir, f"paste-{stamp}{ext.lower()}")
    try:
        dest.write_bytes(data)
    except OSError as exc:
        return StageResult(ok=[], errors=[f"Could not save pasted image: {exc}"])
    att = Attachment(
        id=uuid4().hex,
        name=dest.name,
        path=_rel_posix(dest),
        source_path="",
        kind="image",
        bytes=len(data),
    )
    return StageResult(ok=[att], errors=[])


class AttachError(Exception):
    """The driver named files and none of them staged.

    Sending the prompt anyway would leave the picture as text, which is the
    bug this path exists to close.
    """


def user_message_payload(
    text: str,
    role: str | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """USER_MESSAGE body the attach button's send path publishes.

    ``role`` is omitted when None so a headless driver that does not pin a
    role stays ``{"text": ...}``. Attachments are the paperclip dicts
    (``Attachment.as_dict``), not a path pasted into the prompt.
    """
    payload: dict[str, Any] = {"text": text}
    if role is not None:
        payload["role"] = role
    if attachments:
        payload["attachments"] = list(attachments)
    return payload


def stage_attachment_dicts(
    paths: Sequence[Path | str],
    *,
    existing_count: int = 0,
    drops_root: Path | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Paperclip staging: ``stage_files``, then ``Attachment.as_dict``."""
    result = stage_files(
        list(paths),
        existing_count=existing_count,
        drops_root=drops_root,
    )
    return [item.as_dict() for item in result.ok], list(result.errors)


def image_path_tokens(text: str) -> list[str]:
    """Local image paths typed in the ask, in order, without duplicates."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _TYPED_IMAGE_TOKEN.finditer(text or ""):
        token = match.group(0).strip().rstrip(".,);]\"'")
        key = token.replace("\\", "/").lower()
        if not token or key in seen:
            continue
        seen.add(key)
        found.append(token)
    return found


def _resolve_typed_image(token: str, bases: Sequence[Path | str]) -> Path | None:
    """Existing image for one typed token, or None when it is not on disk.

    A Windows drive path is absolute even on Linux. Joining it onto the cwd
    would invent ``.../C:/Users/...`` and must not happen.
    """
    text = (token or "").strip().rstrip(".,);]\"'")
    if not text or is_unsafe_windows_path(text):
        return None
    if Path(text).suffix.lower() not in _IMAGE:
        return None
    if _WINDOWS_DRIVE.match(text):
        path = Path(text)
        try:
            if path.is_file():
                return path
        except OSError:
            return None
        return None
    raw_path = Path(text)
    candidates: list[Path] = []
    if raw_path.is_absolute():
        candidates.append(raw_path)
    else:
        candidates.append(Path.cwd() / raw_path)
        for base in bases:
            if str(base).strip():
                candidates.append(Path(base) / raw_path)
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            if resolved.is_file() and resolved.suffix.lower() in _IMAGE:
                return resolved
        except OSError:
            continue
    return None


def stage_typed_images(
    text: str,
    bases: Sequence[Path | str] = (),
    drops_root: Path | None = None,
    allow: Callable[[Path], bool] | None = None,
) -> list[dict[str, Any]]:
    """Copy image paths that exist on disk, the same way the paperclip does.

    A token that is not a readable image is left as text. ``allow`` rejects a
    path the workspace may not read, so the copy waits until that check passes.
    """
    paths: list[Path] = []
    seen: set[Path] = set()
    for token in image_path_tokens(text or ""):
        resolved = _resolve_typed_image(token, bases)
        if resolved is None or resolved in seen:
            continue
        if allow is not None and not allow(resolved):
            continue
        seen.add(resolved)
        paths.append(resolved)
    if not paths:
        return []
    rows, _errors = stage_attachment_dicts(paths, drops_root=drops_root)
    return [row for row in rows if str(row.get("kind") or "") == "image"]


def attach_paths(source: Any) -> tuple[str, ...]:
    """File paths on a turn or matrix item. A missing field means none."""
    raw = getattr(source, "attachments", ()) or ()
    if isinstance(raw, (str, Path)):
        raw = (raw,)
    found: list[str] = []
    for item in raw:
        text = str(item).strip()
        if text:
            found.append(text)
    return tuple(found)


def take_composer_attachments(
    conversation: Any,
    paths: Sequence[str | Path],
) -> list[dict[str, Any]]:
    """Stage files the way Attach does, then take them off the rail.

    Send clears the rail after reading it. The driver does the same so the
    next turn does not inherit the files.
    """
    if not paths:
        return []
    conversation._stage_paths([Path(p) for p in paths])
    staged = list(conversation.attach_bar.attachments())
    conversation.attach_bar.clear()
    place = getattr(conversation, "_place_parked_orbit", None)
    if callable(place):
        place()
    return staged


def staged_for_turn(
    conversation: Any,
    turn: Any,
) -> tuple[list[dict[str, Any]] | None, str]:
    """Attachments for one glass turn, or an error when staging yielded nothing.

    ``None`` with an empty error means the turn did not ask to attach.
    """
    paths = attach_paths(turn)
    if not paths:
        return None, ""
    staged = take_composer_attachments(conversation, paths)
    if not staged:
        return None, "attach failed"
    return staged, ""


def matrix_turn_payload(
    text: str,
    paths: Sequence[str | Path] = (),
) -> dict[str, Any]:
    """Headless USER_MESSAGE. Files go through ``stage_files``, same as Attach.

    No ``role`` key: the matrix lets the seat pick one, and pinning one here
    would change routing for a turn that only added a picture.
    """
    rows: list[dict[str, Any]] | None = None
    if paths:
        rows, errors = stage_attachment_dicts(paths)
        if not rows:
            detail = "; ".join(errors) or "nothing staged"
            raise AttachError(f"attach failed: {detail}")
    return user_message_payload(text, attachments=rows)
