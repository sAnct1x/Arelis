"""Attachment formatting, continuation prompts, and multimodal image payloads."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from arelis.attachments_routing import (
    Attachment,
    attachment_kinds_from_turn,
    detect_kind,
    is_short_affirmation,
    parse_attachments_from_turn,
    route_tool,
    split_attachments_turn,
    wants_image_edit,
    wants_image_restyle,
    wants_image_surgical,
    wants_image_text,
    wants_image_variations,
)
from arelis.history_view import history_pairs

_DESCRIBE_OFFER = re.compile(r"(?i)\b(describe|caption|tell\s+me\s+about|what\s+do\s+you\s+see)\b")

_SEE_TOOLS = frozenset({"vision", "ocr"})
_PIXEL_NOTE = "picture attached for you to see directly"
_PIXEL_RULE = (
    "Images: the picture is attached for you to see directly. "
    "Do not call vision or ocr."
)
_PIXEL_HEADER = (
    "Attachments for this turn (the picture is attached for you to see directly):"
)
_CALL_LISTED_TOOLS = (
    "Call the listed tool(s); do not invent file contents and do not "
    "reset into a generic greeting."
)
_PIXEL_CONTINUE = "The picture is attached for you to see directly."


def continue_prior_image_describe(
    user_text: str,
    history: list[Any] | None = None,
) -> str | None:
    """Expand 'yes' after Arelis offered to describe a just-generated image."""
    if not is_short_affirmation(user_text):
        return None
    pairs = history_pairs(history)
    prior_assistant = ""
    for role, content in reversed(pairs):
        if role == "assistant":
            prior_assistant = (content or "").strip()
            break
    if not prior_assistant or not _DESCRIBE_OFFER.search(prior_assistant):
        return None
    path = ""
    for _role, content in reversed(pairs):
        text = content or ""
        if "outputs" in text.lower() and any(
            ext in text.lower() for ext in (".png", ".jpg", ".jpeg", ".webp")
        ):
            match = re.search(
                r"((?:[A-Za-z]:)?[^\s\"']+outputs[^\s\"']+\.(?:png|jpe?g|webp|gif))",
                text,
                flags=re.I,
            )
            if match:
                path = match.group(1)
                break
            match = re.search(
                r"(outputs[/\\]images[/\\][^\s\"']+\.(?:png|jpe?g|webp|gif))",
                text,
                flags=re.I,
            )
            if match:
                path = match.group(1)
                break
    if not path:
        return None
    return (
        "The user affirmed your offer to describe the generated image.\n"
        f"Call vision with path={path} now. Do not ask what they meant."
    )


def continue_prior_attachment_ask(
    user_text: str,
    history: list[Any] | None = None,
) -> str | None:
    """Expand a short affirmation into a fresh attachment turn when history has one.

    Re-builds the Attachments block with current kind routing so a previously
    misclassified .log (other) becomes workspace-readable text.
    """
    if not is_short_affirmation(user_text):
        return None
    pairs = history_pairs(history)
    prior_user = ""
    prior_ask = ""
    prior_assistant = ""
    for role, content in reversed(pairs):
        if role == "assistant" and not prior_assistant:
            prior_assistant = (content or "").strip()
            continue
        if role == "user" and "Attachments for this turn" in (content or ""):
            prior_user = content or ""
            _, prior_ask = split_attachments_turn(prior_user)
            break
    if not prior_user:
        return None
    atts = parse_attachments_from_turn(prior_user)
    if not atts:
        return None
    # Prefer the original ask for tool routing (e.g. OCR vs vision); fall back
    # to the affirmation when the prior turn was attachments-only.
    route_text = prior_ask or user_text.strip()
    mod = sys.modules.get("arelis.attachments")
    fmt_fn = getattr(mod, "format_attachments_block", None) if mod is not None else None
    block = (
        fmt_fn(atts, user_text=route_text)
        if callable(fmt_fn)
        else format_attachments_block(atts, user_text=route_text)
    )
    if not block:
        return None
    offer = ""
    if prior_assistant:
        # Keep the offer short so it does not crowd the turn.
        offer = " ".join(prior_assistant.split())
        if len(offer) > 280:
            offer = offer[:279].rstrip() + "…"
    lines = [
        block,
        "",
        "Continue the prior request about these attachments. "
        "Call the listed tool(s); do not invent file contents and do not "
        "reset into a generic greeting.",
    ]
    if prior_ask:
        lines.append(f"Prior ask: {prior_ask}")
    if offer:
        lines.append(f"Assistant offered: {offer}")
    lines.append(f"User affirmed: {user_text.strip()}")
    return "\n".join(lines)


def format_attachments_block(
    attachments: Sequence[dict[str, Any] | Attachment],
    *,
    user_text: str = "",
) -> str:
    """Deterministic prefix for the model: paths + required tools by kind."""
    if not attachments:
        return ""
    lines = [
        "Attachments for this turn (call the listed tool; do not invent contents):",
    ]
    kinds: set[str] = set()
    for item in attachments:
        if isinstance(item, Attachment):
            data = item.as_dict()
        else:
            data = item
        path = str(data.get("path") or "").strip()
        kind = str(data.get("kind") or detect_kind(path)).strip() or "other"
        kinds.add(kind)
        source = str(data.get("source_path") or "").strip()
        tool = route_tool(kind, user_text)
        extra = f" source={source}" if source else ""
        lines.append(f"- {path} ({kind}){extra} → {tool}")
    rules: list[str] = []
    from arelis.core.email_complete import looks_like_compose_email

    emailing = looks_like_compose_email(user_text)
    if emailing:
        rules.append(
            "Email ask: call send_email with attach= the staged path (or "
            "source= absolute path). Do not call analyze unless they asked "
            "for row/column stats."
        )
    if "image" in kinds and not emailing:
        # "analyze" is named here for the same reason doc_extract is: the user
        # says "analyze this picture", and the tool wearing that name reads
        # spreadsheets. Without the line the ask lands on a pandas reader.
        if (
            wants_image_restyle(user_text)
            or wants_image_surgical(user_text)
            or wants_image_variations(user_text)
        ):
            rules.append(
                "Images: call image with path= the staged path above. "
                "Restyle: prompt the look (watercolor, anime, …), img2img. "
                "Four versions / variations: n=4. Cut-out: "
                "remove_background=true. Outpaint/uncrop/extend the canvas: "
                "outpaint=all. Change the left/right/top/bottom/center: "
                "mask_region=. Do not call image_edit; Pillow cannot paint "
                "or cut a background. Do not call vision. Do not web_search "
                "for stock photos."
            )
        elif wants_image_edit(user_text):
            # The three wrong tools are named because all three were tried on
            # this exact ask before image_edit existed.
            rules.append(
                "Images: call image_edit with the exact staged path above and the "
                "size, adjustments, or text overlay asked for (e.g. "
                "preset=youtube_thumbnail or width=1280 height=720, vibrance=1.3, "
                "crop=left/right/center, scale=2, or text=Arelis). It writes a "
                "new file and leaves the original alone. Do not call image, "
                "that generates a different picture from a text prompt and "
                "cannot modify this file. Do not call vision, which can only "
                "look at it. Do not call send_sms, 'add text' on a picture is "
                "an overlay, not a message. Do not call the calculator for "
                "the pixel dimensions."
            )
        elif wants_image_text(user_text):
            rules.append(
                "Images: call ocr(action=text, path=…). "
                "Do not call doc_extract (PDF-only) or analyze (tables only) "
                "on images, whatever verb the user used."
            )
        else:
            rules.append(
                "Images: call vision(path=…) using the exact staged path above "
                "(not a different filename the user typed). "
                "Do not call doc_extract (PDF-only) or analyze (tables only) "
                "on images, whatever verb the user used."
            )
    if "pdf" in kinds and not emailing:
        # "document" is named for the same reason analyze is: the tool
        # wearing that name writes a new PDF/md/docx, and "summarize this"
        # next to an attached PDF reads as a write-up. Without the line
        # the 35B called document on every PDF read (issue 409).
        rules.append(
            "PDFs: call doc_extract once. It reads handwritten pages itself. "
            "Do not call vision on every page. Do not ask them to paste. "
            "Do not call analyze on a PDF (tables only). "
            "Do not call document unless they asked to create or export a file."
        )
    if "doc" in kinds and not emailing:
        rules.append(
            "Documents and science data (docx, pptx, tex, FITS, HDF5, NetCDF): "
            "call doc_extract once. To convert one, call document with "
            "from_path= the staged path and the format asked for."
        )
    if "data" in kinds and not emailing:
        rules.append("Tables (csv/xlsx/json): call analyze.")
    if "text" in kinds and not emailing:
        rules.append("Text/markdown/logs (txt, md, log, yaml, …): call workspace action=read.")
    if rules:
        lines.append("Rules: " + " ".join(rules))
    return "\n".join(lines)


def _image_attachment_rows(attachments: Any, text: str) -> list[dict[str, Any]]:
    """Paperclip dicts for pictures on this turn. Text block is the fallback."""
    rows: list[dict[str, Any]] = []
    if isinstance(attachments, (list, tuple)):
        for item in attachments:
            data = item.as_dict() if isinstance(item, Attachment) else item
            if not isinstance(data, dict):
                continue
            path = str(data.get("path") or "").strip()
            kind = str(data.get("kind") or detect_kind(path)).strip()
            if kind == "image":
                rows.append(data)
    if rows:
        return rows
    return [row for row in parse_attachments_from_turn(text) if row.get("kind") == "image"]


def _resolved_image_file(row: dict[str, Any]) -> Path | None:
    from arelis import attachments as mod

    for key in ("path", "source_path"):
        found = mod.resolve_staged_path(str(row.get(key) or ""))
        if found is not None:
            return found
    return None


def _row_attach_path(row: dict[str, Any]) -> str:
    return str(row.get("path") or "").strip()


def _pixel_attach_line(row: dict[str, Any]) -> str:
    path = _row_attach_path(row)
    kind = str(row.get("kind") or "image").strip() or "image"
    source = str(row.get("source_path") or "").strip()
    extra = f" source={source}" if source else ""
    return f"- {path} ({kind}){extra} : {_PIXEL_NOTE}"


def _replace_see_rule(line: str) -> str:
    """Swap the vision/ocr Images rule for the direct-see note."""
    if not line.startswith("Rules:"):
        return line
    for prefix in ("Images: call vision", "Images: call ocr"):
        start = line.find(prefix)
        if start < 0:
            continue
        rest = line[start:]
        cut = len(rest)
        for marker in (" PDFs:", " Tables:", " Text/", " Email ask:"):
            idx = rest.find(marker)
            if 0 <= idx < cut:
                cut = idx
        return line[:start] + _PIXEL_RULE + rest[cut:]
    return line


def _rewrite_text_for_pixels(text: str, encoded_rows: list[dict[str, Any]]) -> str:
    """Drop vision/ocr hints for images that were encoded as pixels.

    Encode success is the only switch. Ask routing still decides whether
    the hint on that image was vision/ocr (image_edit and restyle stay).
    """
    if not text or not encoded_rows:
        return text
    _block, ask = split_attachments_turn(text)
    if route_tool("image", ask) not in _SEE_TOOLS:
        return text
    encoded_paths = {_row_attach_path(row) for row in encoded_rows}
    encoded_paths.discard("")
    if not encoded_paths:
        return text
    by_path = {_row_attach_path(row): row for row in encoded_rows if _row_attach_path(row)}
    image_paths = [
        str(row.get("path") or "").strip()
        for row in parse_attachments_from_turn(text)
        if row.get("kind") == "image"
    ]
    kinds = attachment_kinds_from_turn(text)
    new_lines: list[str] = []
    rewrote_any = False
    for line in text.splitlines():
        stripped = line.strip()
        matched = False
        for path, row in by_path.items():
            if stripped.startswith(f"- {path} ("):
                new_lines.append(_pixel_attach_line(row))
                rewrote_any = True
                matched = True
                break
        if not matched:
            new_lines.append(line)
    if not rewrote_any:
        return text
    all_see_encoded = bool(image_paths) and all(
        path in encoded_paths for path in image_paths if path
    )
    if all_see_encoded:
        new_lines = [_replace_see_rule(line) for line in new_lines]
        if not (kinds - {"image"}):
            new_lines = [
                _PIXEL_HEADER
                if line.startswith("Attachments for this turn (call the listed tool")
                else line
                for line in new_lines
            ]
        new_lines = [
            line.replace(_CALL_LISTED_TOOLS, _PIXEL_CONTINUE) for line in new_lines
        ]
    return "\n".join(new_lines)


def user_content_with_images(
    text: str,
    attachments: Any = None,
) -> str | list[dict[str, Any]]:
    """User line for llama.cpp. Readable attached pictures become image parts.

    A turn with no image files on disk stays a string, same as before.
    Images that encoded as pixels drop their vision/ocr tool hint.
    """
    rows = _image_attachment_rows(attachments, text)
    if not rows:
        return text
    from arelis.llm.llamacpp import _image_part
    from arelis.tools.image_io import CHAT_MAX_EDGE, encode_for_vision

    parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
    encoded_rows: list[dict[str, Any]] = []
    for row in rows:
        path = _resolved_image_file(row)
        if path is None:
            continue
        try:
            payload, _meta = encode_for_vision(path, max_edge=CHAT_MAX_EDGE)
        except OSError:
            continue
        if payload:
            parts.append(_image_part(payload))
            encoded_rows.append(row)
    if len(parts) == 1:
        return text
    parts[0]["text"] = _rewrite_text_for_pixels(text, encoded_rows)
    return parts


def apply_images_to_last_user(
    messages: list[dict[str, Any]],
    text: str,
    attachments: Any = None,
) -> None:
    """Put this turn's pictures on the matching user line as image_url parts."""
    content = user_content_with_images(text, attachments)
    if isinstance(content, str):
        return
    for index in range(len(messages) - 1, -1, -1):
        row = messages[index]
        if row.get("role") != "user":
            continue
        if row.get("content") != text:
            continue
        messages[index] = {**row, "content": content}
        return


def last_user_has_pixels(messages: list[dict[str, Any]] | None) -> bool:
    """True when the latest user line already carries encoded image parts.

    Encode success is the warrant. A text-only attachments block is not.
    """
    if not messages:
        return False
    for row in reversed(messages):
        if not isinstance(row, dict) or row.get("role") != "user":
            continue
        content = row.get("content")
        if not isinstance(content, list):
            return False
        return any(
            isinstance(part, dict) and part.get("type") == "image_url" for part in content
        )
    return False
