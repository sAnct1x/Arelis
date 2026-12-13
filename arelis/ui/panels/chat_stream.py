"""Streaming assistant bubble painting and settled-tail extension for ChatPanel."""

from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtGui import QTextCursor

from arelis.ui.markdown import render_markdown
from arelis.ui.math_images import math_html
from arelis.ui.panels.chat_html import (
    _assistant_body_html,
    _assistant_bubble_html,
    _assistant_label,
    _caret_html,
    _ink,
    _item_inner,
    _item_kind,
    _row_cells,
    _run_after,
    _settled_block_count,
    _settled_break,
)
from arelis.ui.panels.chat_thoughts import _thought_has_body

_CARET_GLYPHS = {"▍", "|", "▌"}
# Floor for the stream timer. A burst paints at most about 20 times a second.
# A slow full paint raises the interval so one paint stays under a quarter of the thread.
_STREAM_PAINT_MS = 50
_STREAM_BUDGET = 0.25
_STREAM_PAINT_MAX_MS = 2000


class _ChatStreamMixin:
    """Streaming token accumulation, settled-tail incremental repaint, and caret blink."""

    _stream_text: list[str]
    _last_assistant_body: str | None
    _settled: tuple[int, int, str, int] | None

    def begin_assistant(self: Any) -> None:
        follow = self._near_bottom()
        self._close_stream()
        self._thought_paint.stop()
        self._strip_last_acts()
        self._ensure_view()
        live = self._live_thought()
        if live is not None and live.start is not None:
            self._detach_thought(live)
        self._label_at = self._end_position()
        self.view.append(_assistant_label())
        if live is not None and _thought_has_body(live):
            self._place_thought(live)
        self._anchor = self._end_position()
        self._settled = None
        self._stream_text = []
        self._last_assistant_body = None
        self._stream_open = True
        self._caret_on = False
        self._stream_paint.setInterval(_STREAM_PAINT_MS)
        self._repaint_stream(follow=follow)

    def append_delta(self: Any, text: str) -> None:
        if not self._stream_open:
            self.begin_assistant()
        self._seal_live_thought()
        self._stream_text.append(text)
        self._schedule_stream_paint()

    def _schedule_stream_paint(self: Any) -> None:
        """Arm the short timer unless one is already waiting.

        ``start`` on a running single-shot timer resets the countdown.
        Tokens faster than the interval would then never paint, and the
        caret would sit still until the stream paused. Leaving the
        running timer alone caps the rate at one paint per interval.
        """
        if not self._stream_paint.isActive():
            self._stream_paint.start()

    def _cancel_stream_paint(self: Any) -> None:
        self._stream_paint.stop()

    def _note_paint_cost(self: Any, seconds: float) -> None:
        """Lengthen the interval when a full paint would hog the GUI thread.

        The floor stays ``_STREAM_PAINT_MS``. A long reply waits long enough
        that the paint is under about a quarter of the thread. The next
        cheaper paint puts the floor back.
        """
        need = math.ceil(seconds * 1000 / _STREAM_BUDGET) if seconds > 0 else 0
        interval = need if need > _STREAM_PAINT_MS else _STREAM_PAINT_MS
        if interval > _STREAM_PAINT_MAX_MS:
            interval = _STREAM_PAINT_MAX_MS
        if self._stream_paint.interval() != interval:
            self._stream_paint.setInterval(interval)

    def _flush_stream_paint(self: Any) -> None:
        """Paint the open bubble now.

        Finish writes the authoritative answer itself. A chart that arrives
        while the bubble is open cannot wait for the timer, or the image
        mark stays up after the picture is already known.
        """
        self._cancel_stream_paint()
        self._repaint_stream()

    def _repaint_stream(self: Any, *, follow: bool | None = None) -> None:
        """Repaint the open bubble from the reply so far.

        One full render, the same pass the finished answer uses. The caret
        rides in that HTML. Scroll follow is sampled here, before the
        replacement, unless the caller already sampled it. Nothing visible
        yet means the caret alone: the plate is the cell, and writing it
        empty is the flash before the words.
        """
        if not self._stream_open:
            return
        started = time.perf_counter()
        if follow is None:
            follow = self._near_bottom()
        # Latch before the replace. rangeChanged during the rewrite would
        # otherwise pin a user who already scrolled up.
        self._follow_bottom = follow
        parked = None
        if not follow:
            parked = self.view.verticalScrollBar().value()
        self.view.arm_math()
        body = "".join(self._stream_text)
        if self._repaint_tail(body):
            if parked is not None:
                self._pin_to(parked)
            self._scroll(follow=follow)
            self._note_paint_cost(time.perf_counter() - started)
            return
        if body.strip():
            html = _assistant_body_html(
                body,
                self._shown_charts,
                caret=self._caret_on,
                streaming=True,
            )
        else:
            html = _caret_html() if self._caret_on else ""
        self._replace_from_anchor(html)
        self._settle(body)
        if parked is not None:
            self._pin_to(parked)
        self._scroll(follow=follow)
        self._note_paint_cost(time.perf_counter() - started)

    def finish_assistant(self: Any, text: str | None = None) -> None:
        """Replace the streamed draft with the rendered answer.

        text is the authoritative final answer from ASSISTANT_DONE. It is
        preferred over the accumulated deltas because the agent loop may have
        appended to it after streaming ended, which is how the Sources list
        gets added.
        """
        self._thought_paint.stop()
        self._cancel_stream_paint()
        self._stop_caret()
        body = text or "".join(self._stream_text)
        if not self._stream_open and not body:
            self._flush_pending_notices()
            return
        # _close_stream may have already finalized the same draft when a spoken
        # user line arrived between the last delta and ASSISTANT_DONE. Appending
        # again is what produced arelis → you → arelis with identical answers.
        if not self._stream_open and self._last_assistant_body == body:
            self._flush_pending_notices()
            return
        follow = self._near_bottom()
        # A streamed reply is already on screen: fading it in again painted the whole
        # bubble at strength 0 for a frame at finalize (#520h). Only a reply that arrives
        # whole is new to the eye.
        streamed = self._stream_open
        self.view.arm_math()
        if not self._stream_open:
            self._ensure_view()
            self._label_at = self._end_position()
            self._anchor = self._end_position()
        origin = self._anchor if self._anchor is not None else self._end_position()
        shown = self._shown_charts
        if not self._stream_open:
            self._replace_from_anchor(_assistant_bubble_html(body, shown_files=shown))
        else:
            self._replace_from_anchor(_assistant_body_html(body, shown))
        self._label_at = None
        self._stream_open = False
        self._stream_text = []
        self._anchor = None
        self._settled = None
        self._last_assistant_body = body
        self._flush_pending_notices()
        self._place_last_acts()
        if not streamed:
            self._fade_new_message(origin)
        self._scroll(follow=follow)

    def discard_stream(self: Any) -> None:
        """Remove the streaming bubble without leaving a trace of it.

        Used when a round that looked like an answer turns out to be a preamble
        to a tool call. The text is not lost: the agent loop puts it in the
        thinking dock, which is where reasoning belongs.
        """
        self._cancel_stream_paint()
        self._stop_caret()
        if not self._stream_open:
            return
        self._replace_from_anchor("")
        self._drop_dangling_label()
        self._stream_open = False
        self._stream_text = []
        self._anchor = None
        self._settled = None
        self._flush_pending_notices()
        self._scroll(follow=True)

    def _replace_from_anchor(self: Any, html: str) -> None:
        """Delete everything written since the anchor, then optionally re-insert.

        The anchor was taken before QTextEdit.append inserted its paragraph
        break, so the selection covers that break too and the document is left
        exactly as it was before the bubble started.
        """
        if self._anchor is None:
            if html:
                self.view.append(html)
            return
        cursor = self.view.textCursor()
        cursor.setPosition(self._anchor)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.view.setTextCursor(cursor)
        if html:
            self.view.append(html)

    def _stream_cell(self: Any):
        """The open bubble's answer cell, or None when the document no longer ends in it."""
        if self._anchor is None:
            return None
        cursor = QTextCursor(self.view.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock)
        table = cursor.currentTable()
        if table is None or table.firstPosition() < self._anchor:
            return None
        return table.cellAt(0, 0)

    def _repaint_tail(self: Any, body: str) -> bool:
        """Rewrite only the reply after its last settled block, inside the open cell.

        A full paint re-lays out the whole message and re-washes its cell, so it
        grows with the reply and holds the GUI thread (and the quick surface's
        frame) for tens of ms on every paint. Blocks before the last safe break
        do not change while the reply streams: as each prose break advances, we
        rewrite only from the prior settled block forward and count only the new
        settled blocks, leaving earlier blocks untouched. Finish still renders
        the whole answer.
        """
        if self._settled is None or not body.strip():
            return False
        done, index, kind, items = self._settled
        new_done = _settled_break(body)
        if len(body) < done or new_done < done:
            return False
        if new_done == done and kind:
            return self._extend_run(body, done, index, kind, items)
        if new_done > done and kind:
            return False
        tail_slice = body[done:]
        if any(_item_kind(line.lstrip()) or "|" in line for line in tail_slice.split("\n")):
            # insertHtml folds the block before a list into it, and cannot extend a table:
            # full paints until the break before the run settles it.
            return False
        if new_done > done and _run_after(body, new_done) is not None:
            return False
        cell = self._stream_cell()
        block = self._cell_block(index)
        if cell is None or block is None:
            return False
        cursor = QTextCursor(self.view.document())
        cursor.beginEditBlock()
        cursor.setPosition(block.position())
        cursor.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        html = render_markdown(
            tail_slice, math=math_html, shown_files=self._shown_charts, streaming=True
        )
        if self._caret_on:
            html += _caret_html()
        if html:
            # The cell's ink rides on its td; a bare fragment would come in black.
            cursor.insertHtml(f'<div style="color:{_ink("text")};">{html}</div>')
        cursor.endEditBlock()
        if new_done > done:
            delta_blocks = _settled_block_count(body[done:new_done], self._shown_charts)
            new_index = index + delta_blocks
            if delta_blocks <= 0 or self._cell_block(new_index) is None:
                self._settled = None
            else:
                self._settled = (new_done, new_index, "", 0)
        return True

    def _cell_block(self: Any, index: int):
        """The index-th block of the open cell, or None when the cell has fewer."""
        cell = self._stream_cell()
        if cell is None:
            return None
        block = cell.firstCursorPosition().block()
        for _ in range(index):
            block = block.next()
            if not block.isValid() or block.position() > cell.lastPosition():
                return None
        return block

    def _settle(self: Any, body: str) -> None:
        """After a full paint, note where the settled blocks end in the open cell."""
        self._settled = None
        if not body.strip() or self._stream_cell() is None:
            return
        done = _settled_break(body)
        index = _settled_block_count(body[:done], self._shown_charts) if done else 0
        if done and index <= 0:
            return
        run = _run_after(body, done)
        if run is not None and run[1]:
            self._settled = (done, index, run[0], len(run[1]))
            return
        self._settled = (done, index, "", 0)

    def _extend_run(
        self: Any, body: str, done: int, index: int, kind: str, items: int
    ) -> bool:
        """The tail is one list or table: keep its complete items, append the rest.

        New items copy the block and character format of the last complete one,
        so they draw as the full render would. Anything else (the run ends, a
        nested item) returns False for a full paint, which settles again.
        """
        run = _run_after(body, done)
        if run is None or run[0] != kind or len(run[1]) < items:
            return False
        complete, partial = run[1], run[2]
        block = self._cell_block(index)
        cell = self._stream_cell()
        if block is None or cell is None:
            return False
        ink = _ink("text")
        cursor = QTextCursor(self.view.document())
        if kind == "table":
            outer = QTextCursor(block).currentTable()
            if outer is None or outer.cellAt(0, 0) == cell:
                block = block.next()
                outer = QTextCursor(block).currentTable() if block.isValid() else None
            if outer is None or outer.cellAt(0, 0) == cell or outer.rows() < items + 1:
                return False
            rows = complete[items:] + ([partial] if partial.strip() else [])
            cells = [_row_cells(run[3], r) for r in rows]
            if any(len(c) != outer.columns() for c in cells):
                return False
            cursor.beginEditBlock()
            if outer.rows() > items + 1:
                outer.removeRows(items + 1, outer.rows() - items - 1)
            after = outer.lastPosition() + 1
            if after < cell.lastPosition():
                cursor.setPosition(after)
                cursor.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
            model = [outer.cellAt(items, c).firstCursorPosition() for c in range(outer.columns())]
            fmts = [(m.blockFormat(), m.charFormat()) for m in model]
            if cells:
                outer.appendRows(len(cells))
            for r, row in enumerate(cells):
                for c, inner in enumerate(row):
                    at = outer.cellAt(items + 1 + r, c).firstCursorPosition()
                    at.setBlockFormat(fmts[c][0])
                    at.setCharFormat(fmts[c][1])
                    at.insertHtml(f'<span style="color:{ink};">{inner}</span>')
            end = outer.cellAt(outer.rows() - 1, outer.columns() - 1).lastCursorPosition()
        else:
            lst = block.textList()
            if lst is None or lst.count() < items:
                return False
            lines = complete[items:] + ([partial] if partial.strip() else [])
            inners = [_item_inner(line) for line in lines]
            last = lst.item(items - 1)
            # The list's margin rides on its first item's top and its last item's bottom.
            bottom = lst.item(lst.count() - 1).blockFormat().bottomMargin()
            cursor.beginEditBlock()
            cursor.setPosition(last.position() + last.length() - 1)
            cursor.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            fmt, cfmt = last.blockFormat(), QTextCursor(last).charFormat()
            here = QTextCursor(last)
            edge = last.blockFormat()
            edge.setBottomMargin(0 if inners else bottom)
            here.setBlockFormat(edge)
            fmt.setTopMargin(0)
            for n, inner in enumerate(inners):
                fmt.setBottomMargin(bottom if n == len(inners) - 1 else 0)
                cursor.insertBlock(fmt, cfmt)
                cursor.insertHtml(f'<span style="color:{ink};">{inner}</span>')
            end = cursor
        if self._caret_on:
            end.insertHtml(_caret_html())
        cursor.endEditBlock()
        self._settled = (done, index, kind, len(complete))
        return True

    def _stop_caret(self: Any) -> None:
        self._caret_timer.stop()
        self._strip_caret()
        self._caret_on = False

    def _blink_caret(self: Any) -> None:
        if not self._stream_open:
            return
        self._caret_on = not self._caret_on
        # A delta paint already pending will pick up the caret. Painting
        # again here would be a second full render in the same breath.
        if self._stream_paint.isActive():
            return
        self._repaint_stream()

    def _strip_caret(self: Any) -> None:
        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, 1)
        if cursor.selectedText() in _CARET_GLYPHS:
            cursor.removeSelectedText()

    def _close_stream(self: Any) -> None:
        """Finish an open bubble because something else needs to be written.

        Reached when a new message arrives while a turn is still streaming, so
        the draft is rendered rather than discarded: it is the best answer there
        is at that point.
        """
        if self._stream_open:
            self.finish_assistant()
