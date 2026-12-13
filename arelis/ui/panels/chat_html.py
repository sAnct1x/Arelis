"""HTML rendering, bubble washing, and settled-block helpers for ChatPanel."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PySide6.QtGui import QBrush, QTextCursor, QTextDocument, QTextFormat, QTextTable

from arelis.attachments import resolve_staged_path
from arelis.ui.attach_bar import ATTACH_TILE
from arelis.ui.markdown import _TABLE_RULE, render_markdown
from arelis.ui.math_images import math_html
from arelis.ui.theme import COLORS, SPACE, color

_BUBBLE_MARK = "bubble"
_ASSISTANT_CLOSE = '</div></td><td width="18%"></td></tr></table>'
_ITEM = re.compile(r"^([-*+]|\d{1,9}[.)])\s+\S")


def _ink(name: str, fallback: str = "") -> str:
    return COLORS.get(name) or COLORS.get(fallback) or COLORS["text"]


def _assistant_label() -> str:
    dim = _ink("text_dim")
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="margin:14px 0 3px 0;">'
        "<tr>"
        f'<td style="color:{dim};font-size:11px;letter-spacing:0.08em;">'
        "arelis</td>"
        '<td width="18%"></td>'
        "</tr></table>"
    )


def _marked_bubble(fmt) -> bool:
    name = fmt.property(QTextFormat.Property.AnchorName)
    if isinstance(name, str):
        return name == _BUBBLE_MARK
    if isinstance(name, (list, tuple)):
        return _BUBBLE_MARK in name
    return False


def wash_message_cells(document, start: int = 0, end: int | None = None) -> None:
    """One translucent coat behind each message (only those touching start..end when given).

    A CSS background paints again on every line under the words. ``bgcolor``
    is a single rectangle and it drops alpha, which is the hard black plate.
    The cell brush keeps the wash's alpha, so something bright behind the
    transcript dims and the type stays readable.
    """
    wash = color("bubble_wash")
    want = wash.getRgb()

    hi = document.characterCount() if end is None else end

    def walk(frame) -> None:
        # childFrames, not the frame iterator: the iterator steps every block of the transcript.
        for child in frame.childFrames():
            if not isinstance(child, QTextTable):
                continue
            if child.lastPosition() < start or child.firstPosition() > hi:
                continue
            for row in range(child.rows()):
                for col in range(child.columns()):
                    cell = child.cellAt(row, col)
                    fmt = cell.format()
                    if not _marked_bubble(fmt):
                        continue
                    if fmt.background().color().getRgb() != want:
                        fmt.setBackground(QBrush(wash))
                        cell.setFormat(fmt)
            walk(child)

    walk(document.rootFrame())


def _assistant_open() -> str:
    """Open the assistant message.

    A table cell is one block, so the answer stays a column instead of a
    full-width bar. The cell is marked and left unfilled here; the wash is
    a brush applied once, because a CSS background paints per line and
    ``bgcolor`` cannot carry alpha.
    """
    pad = SPACE["gap"]
    inset = SPACE["inset"]
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="margin:0 0 8px 0;">'
        "<tr>"
        f'<td id="{_BUBBLE_MARK}" valign="top" width="82%" '
        f'style="color:{_ink("text")};">'
        f'<div style="padding:{pad}px {inset}px;">'
    )


def _acts_html() -> str:
    dim = _ink("text_dim")
    pad = SPACE["gap"]
    inset = SPACE["inset"]
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="margin:0 0 12px 0;">'
        "<tr>"
        f'<td valign="top" width="82%" style="color:{dim};font-size:11px;'
        f'letter-spacing:0.04em;">'
        f'<div style="padding:0 {inset}px 0 {pad}px;">'
        f'<a href="arelis-act://copy" style="color:{dim};text-decoration:none;">'
        f"copy</a>"
        f'<span style="color:{dim};"> · </span>'
        f'<a href="arelis-act://again" style="color:{dim};text-decoration:none;">'
        f"again</a>"
        f'<span style="color:{dim};"> · </span>'
        f'<a href="arelis-act://export" style="color:{dim};text-decoration:none;">'
        f"export conversation</a>"
        f'</div></td><td width="18%"></td></tr></table>'
    )


def _esc(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")
    )


def _attachment_html(item: dict[str, Any]) -> str:
    """Thumbnail when the staged image is still on disk; otherwise the filename."""
    name = str(item.get("name") or Path(str(item.get("path") or "")).name or "file")
    kind = str(item.get("kind") or "")
    found = resolve_staged_path(str(item.get("path") or ""))
    if found is None:
        found = resolve_staged_path(str(item.get("source_path") or ""))
    if kind == "image" and found is not None:
        uri = (
            found.resolve()
            .as_uri()
            .replace("&", "&amp;")
            .replace('"', "&quot;")
            .replace("<", "&lt;")
        )
        return (
            f'<img src="{uri}" height="{ATTACH_TILE}" '
            f'style="margin:2px 0 0 4px;vertical-align:middle;" />'
        )
    return (
        f'<span style="margin:2px 0 0 4px;font-size:11px;color:{_ink("text_dim")};">'
        f"{_esc(name)}</span>"
    )


def _notice_html(text: str) -> str:
    return (
        f'<p style="color:{_ink("status_amber", "amber")};'
        f'font-size:12px;margin:10px 8%;text-align:center;">'
        f"{_esc(text)}</p>"
    )


def _user_bubble_html(
    text: str,
    *,
    attachments: list[dict[str, Any]] | None = None,
) -> str:
    """Right-side user bubble.

    Qt rich text stretches block divs to the full row width, so a left-aligned
    label+body inside ``margin-left:18%`` reads as a wide empty bar. A 100%
    table with a right-aligned cell keeps the chip/text packed to the right
    under the ``you`` label (CSS ``inline-block`` is unreliable here).
    """
    body = _esc(text) if text.strip() else ""
    chips = ""
    if attachments:
        parts = [_attachment_html(item) for item in attachments]
        gap = "6px" if body else "0"
        chips = f'<div style="margin-top:{gap};" align="right">' + "".join(parts) + "</div>"
    if not body and not chips:
        body = "(attachment)"
    inner = body
    if body and chips:
        inner = f"{body}{chips}"
    elif chips:
        inner = chips
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="margin:12px 0 8px 0;">'
        "<tr>"
        "<td></td>"
        '<td align="right" valign="top" style="width:1%;">'
        # Nested table shrink-wraps; a lone block div still fills the row in Qt.
        '<table cellspacing="0" cellpadding="0" align="right">'
        '<tr><td align="right">'
        f'<div style="color:{_ink("text_dim")};font-size:11px;'
        f'letter-spacing:0.08em;margin:0 2px 3px 0;" '
        f'align="right">you</div>'
        f'<table cellspacing="0" cellpadding="{SPACE["gap"]}" align="right">'
        "<tr>"
        f'<td id="{_BUBBLE_MARK}" align="left" '
        f'style="color:{_ink("text_dim")};text-align:left;">'
        f"{inner}</td></tr></table>"
        "</td></tr></table>"
        "</td></tr></table>"
    )


def _settled_break(body: str) -> int:
    """Index just past the last blank line that no later text can change.

    Not inside a code fence or a $$ block, not between two items of one loose
    list, and not before an indent, fence, $$ or raw HTML.
    """
    best = 0
    fence = ""  # the opening run, e.g. "````"; a close needs the same char, at least as long
    dollars = False
    pos = 0
    lines = body.split("\n")
    for i, line in enumerate(lines[:-1]):
        pos += len(line) + 1
        bare = line.strip()
        run = len(bare) - len(bare.lstrip(bare[:1])) if bare[:1] in "`~" else 0
        if not fence and run >= 3:
            fence = bare[:run]
        elif fence and run >= len(fence) and bare[0] == fence[0] and not bare[run:].strip():
            fence = ""
        elif not fence and bare == "$$":
            dollars = not dollars
        if fence or dollars or bare or i == 0 or not lines[i - 1].strip():
            continue
        nxt = lines[i + 1]
        if i + 2 >= len(lines) or not nxt.strip():
            continue
        prev = lines[i - 1]
        if _item_kind(nxt.lstrip()) and (prev[:1] in (" ", "\t") or _item_kind(prev.lstrip())):
            continue  # an item after an item: the same loose list goes on
        if nxt[:1] in (" ", "\t") or nxt[:1] in "`~$<":
            continue
        best = pos
    return best


def _settled_block_count(chunk: str, shown_files: Iterable[str] | None = None) -> int:
    """Block count produced inside the assistant bubble for a settled markdown slice."""
    if not chunk.strip():
        return 0
    scratch = QTextDocument()
    scratch.setHtml(_assistant_body_html(chunk, shown_files))
    table = None
    block = scratch.begin()
    while table is None and block.isValid():
        table = QTextCursor(block).currentTable()
        block = block.next()
    if table is None:
        return 0
    cell = table.cellAt(0, 0)
    first = cell.firstCursorPosition().block().blockNumber()
    return cell.lastCursorPosition().block().blockNumber() - first + 1


def _run_after(body: str, done: int):
    """(kind, complete lines, partial line, header) when body[done:] is one flat run.

    A top-level list of one kind, or a table, with nothing before or after it.
    The partial last line is still streaming. None for anything else.
    """
    lines = body[done:].split("\n")
    complete, partial = lines[:-1], lines[-1]
    if not complete:
        return None
    if "|" in complete[0]:
        if len(complete) < 2 or not _TABLE_RULE.match(complete[1]):
            return None
        rows = complete[2:]
        if not all("|" in r and r.strip() for r in rows) or (partial and "|" not in partial):
            return None
        return "table", rows, partial, complete[0] + "\n" + complete[1]
    kind = _item_kind(complete[0])
    if not kind or any(_item_kind(line) != kind for line in complete):
        return None
    if partial and _item_kind(partial) != kind:
        return None
    return kind, complete, partial, ""


def _item_kind(line: str) -> str:
    match = _ITEM.match(line)
    if match is None:
        return ""
    return "ol" if match.group(1)[0].isdigit() else "ul"


def _item_inner(line: str) -> str:
    """One item's inline HTML, as the full render writes it inside its li."""
    # As a bullet: a lone numbered line can read as prose; the inline HTML is the same.
    text = "- " + _ITEM.sub(lambda m: m.group(0)[-1], line, count=1)
    found = re.search(r"<li>(.*)</li>", render_markdown(text, math=math_html, streaming=True), re.S)
    return found.group(1) if found else html.escape(line)


def _row_cells(header: str, row: str) -> list[str]:
    """One row's cell HTML, as the full render writes it inside each td."""
    rendered = render_markdown(header + "\n" + row, math=math_html, streaming=True)
    return re.findall(r"<td[^>]*>(.*?)</td>", rendered, re.S)


def _caret_html() -> str:
    return f'<span id="arelisCaret" style="color:{_ink("accent")};">▍</span>'


def _assistant_body_html(
    body: str,
    shown_files: Iterable[str] | None = None,
    *,
    caret: bool = False,
    streaming: bool = False,
) -> str:
    """The answer cell. Streaming and finish both come through here."""
    mark = _caret_html() if caret else ""
    return (
        _assistant_open()
        + render_markdown(
            body,
            math=math_html,
            shown_files=shown_files,
            streaming=streaming,
        )
        + mark
        + _ASSISTANT_CLOSE
    )


def _assistant_bubble_html(
    body: str,
    shown_files: Iterable[str] | None = None,
) -> str:
    return _assistant_label() + _assistant_body_html(body, shown_files)
