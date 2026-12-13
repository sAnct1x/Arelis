"""Collapsible thought-timer blocks inside ChatPanel."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from PySide6.QtGui import QTextCursor

from arelis.ui.panels.chat_html import _esc, _ink

_THOUGHT_PAINT_MS = 80
_CHEVRON_CLOSED = ">"
_CHEVRON_OPEN = "v"


def _thought_has_body(thought) -> bool:
    """True when the block holds reasoning, not just the timer."""
    if any(line.strip() for line in thought.lines):
        return True
    return bool(thought.stream.strip())


def _thought_phrase(seconds: float, done: bool) -> str:
    whole = int(seconds)
    if whole < 0:
        whole = 0
    if whole >= 60:
        body = f"{whole // 60}m {whole % 60}s"
    else:
        body = f"{whole}s"
    if done:
        return f"Thought for {body}"
    return f"Thinking for {body}"


@dataclass
class _Thought:
    id: str
    lines: list[str] = field(default_factory=list)
    stream: str = ""
    started: float = 0.0
    sealed_at: float | None = None
    open: bool = False
    start: int | None = None
    end: int | None = None
    live: bool = True
    painted: str = ""


class _ChatThoughtsMixin:
    """Turn reasoning blocks: placement, incremental painting, and collapse/expand."""

    def mark_turn(self: Any, busy: bool) -> None:
        self._turn_busy = bool(busy)
        if busy:
            self._ensure_thought()
            if not self._thought_timer.isActive():
                self._thought_timer.start()
            return
        self._thought_paint.stop()
        self._seal_live_thought()
        live = self._live_thought()
        if live is not None:
            live.live = False
        self._thought_timer.stop()

    def add_thought_line(self: Any, text: str, *, keep_internal: bool = False) -> None:
        line = (text or "").strip()
        if not line:
            return
        from arelis.ui.panels.thinking import internal_status

        if internal_status(line) and not keep_internal:
            return
        self._thought_paint.stop()
        thought = self._ensure_thought()
        if thought.lines and thought.lines[-1] == line:
            return
        thought.lines.append(line)
        self._repaint_thought(thought)

    def set_expand_thinking_default(self: Any, on: bool) -> None:
        self._expand_thinking_default = bool(on)

    def extend_thought(self: Any, chunk: str) -> None:
        if not chunk:
            return
        thought = self._ensure_thought()
        thought.stream += chunk
        if not thought.open:
            return
        if not self._thought_paint.isActive():
            self._thought_paint.start()

    def _flush_thought_paint(self: Any) -> None:
        self._thought_paint.stop()
        thought = self._live_thought()
        if thought is not None:
            self._repaint_thought(thought)

    def seal_thought(self: Any) -> None:
        self._seal_live_thought()

    def expand_thinking(self: Any) -> None:
        thought = self._live_thought()
        if thought is None and self._thoughts:
            thought = self._thoughts[-1]
        if thought is None:
            return
        if not thought.open:
            thought.open = True
            self._repaint_thought(thought)
        self._scroll_to_thought(thought)

    def _live_thought(self: Any) -> _Thought | None:
        for thought in reversed(self._thoughts):
            if thought.live:
                return thought
        return None

    def _ensure_thought(self: Any) -> _Thought:
        live = self._live_thought()
        if live is not None:
            return live
        thought = _Thought(
            id=uuid4().hex,
            started=time.monotonic(),
            open=self._expand_thinking_default,
        )
        self._thoughts.append(thought)
        self._place_thought(thought)
        if self._turn_busy:
            self._thought_timer.start()
        return thought

    def _seal_live_thought(self: Any) -> None:
        self._thought_paint.stop()
        thought = self._live_thought()
        if thought is None or thought.sealed_at is not None:
            return
        # The timer can sit on screen while a turn is open. Sealing that
        # empty block is what left "Thought for 0s" after a quiet reply.
        if not _thought_has_body(thought):
            self._discard_empty_thought(thought)
            return
        thought.sealed_at = time.monotonic()
        self._repaint_thought(thought)

    def _discard_empty_thought(self: Any, thought: _Thought) -> None:
        self._thought_paint.stop()
        self._detach_thought(thought)
        if thought in self._thoughts:
            self._thoughts.remove(thought)
        thought.live = False
        if self._live_thought() is None:
            self._thought_timer.stop()
        self._restore_idle_if_blank()

    def _tick_thought(self: Any) -> None:
        thought = self._live_thought()
        if thought is None or thought.sealed_at is not None or not self._turn_busy:
            self._thought_timer.stop()
            return
        self._thought_paint.stop()
        self._repaint_thought(thought)

    def _thought_html(self: Any, thought: _Thought) -> str:
        dim = _ink("text_dim")
        rule = _ink("hairline_mid", "text_dim")
        now = thought.sealed_at if thought.sealed_at is not None else time.monotonic()
        phrase = _thought_phrase(now - thought.started, thought.sealed_at is not None)
        chevron = _CHEVRON_OPEN if thought.open else _CHEVRON_CLOSED
        href = f"arelis-act://thought/{thought.id}"
        head = (
            f'<div style="margin:2px 18% 4px 2px;">'
            f'<a href="{href}" style="color:{dim};text-decoration:none;font-size:12px;">'
            f"{chevron} {_esc(phrase)}</a></div>"
        )
        if not thought.open:
            return head
        parts = [_esc(line) for line in thought.lines]
        if thought.stream:
            parts.append(_esc(thought.stream))
        body = "<br>".join(parts)
        return (
            head
            + '<table width="82%" cellspacing="0" cellpadding="0" style="margin:0 0 8px 10px;">'
            + "<tr>"
            + f'<td width="3" style="background-color:{rule};">&nbsp;</td>'
            + f'<td style="color:{dim};font-size:12px;padding:2px 8px;">{body}</td>'
            + "</tr></table>"
        )

    def _place_thought(self: Any, thought: _Thought) -> None:
        self._ensure_view()
        if self._stream_open and self._anchor is not None:
            pos = self._anchor
        else:
            pos = self._end_position()
        html = self._thought_html(thought)
        end = self._insert_html(pos, html)
        thought.start = pos
        thought.end = end
        thought.painted = html
        self._bump_after(pos, end - pos, skip=thought)

    def _repaint_thought(self: Any, thought: _Thought) -> None:
        html = self._thought_html(thought)
        if thought.start is not None and html == thought.painted:
            return
        if thought.start is None:
            self._place_thought(thought)
            return
        bar = self.view.verticalScrollBar()
        follow = self._near_bottom()
        parked = bar.value()
        self._follow_bottom = follow
        start = thought.start
        old_end = thought.end if thought.end is not None else start
        cursor = QTextCursor(self.view.document())
        cursor.beginEditBlock()
        cursor.setPosition(min(start, self._end_position()))
        cursor.setPosition(min(old_end, self._end_position()), QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.insertHtml(html)
        new_end = cursor.position()
        cursor.endEditBlock()
        thought.end = new_end
        thought.painted = html
        self._bump_after(old_end, new_end - old_end, skip=thought)
        if follow:
            self._pin_to_bottom()
        else:
            self._pin_to(parked)

    def _detach_thought(self: Any, thought: _Thought) -> None:
        if thought.start is None or thought.end is None:
            return
        start = thought.start
        end = thought.end
        cursor = self.view.textCursor()
        cursor.setPosition(min(start, self._end_position()))
        cursor.setPosition(min(end, self._end_position()), QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self._bump_after(end, start - end, skip=thought)
        thought.start = None
        thought.end = None
        thought.painted = ""

    def _scroll_to_thought(self: Any, thought: _Thought) -> None:
        if thought.start is None:
            return
        cursor = self.view.textCursor()
        cursor.setPosition(min(thought.start, self._end_position()))
        self.view.setTextCursor(cursor)
        self.view.ensureCursorVisible()

    def toggle_thought(self: Any, thought_id: str) -> None:
        for thought in self._thoughts:
            if thought.id == thought_id:
                thought.open = not thought.open
                self._expand_thinking_default = thought.open
                if thought is self._live_thought():
                    self._thought_paint.stop()
                self._repaint_thought(thought)
                return
