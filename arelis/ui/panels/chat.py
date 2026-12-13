from __future__ import annotations

import html
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, QUrl, QUrlQuery, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QMouseEvent, QTextCursor
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QVBoxLayout, QWidget

from arelis.attachments import parse_attachments_from_turn, split_attachments_turn
from arelis.core.document_refs import files_in_turn
from arelis.ui.chat_browser import CHART_SCHEME, ChatBrowser
from arelis.ui.chat_find import ChatFindBar
from arelis.ui.math_images import prewarm
from arelis.ui.panels.chat_html import (
    _ASSISTANT_CLOSE,
    _BUBBLE_MARK,
    _acts_html,
    _assistant_body_html,
    _assistant_bubble_html,
    _assistant_label,
    _assistant_open,
    _attachment_html,
    _caret_html,
    _esc,
    _ink,
    _item_inner,
    _item_kind,
    _marked_bubble,
    _notice_html,
    _row_cells,
    _run_after,
    _settled_block_count,
    _settled_break,
    _user_bubble_html,
    wash_message_cells,
)
from arelis.ui.panels.chat_stream import (
    _CARET_GLYPHS,
    _STREAM_BUDGET,
    _STREAM_PAINT_MAX_MS,
    _STREAM_PAINT_MS,
    _ChatStreamMixin,
)
from arelis.ui.panels.chat_thoughts import (
    _CHEVRON_CLOSED,
    _CHEVRON_OPEN,
    _THOUGHT_PAINT_MS,
    _ChatThoughtsMixin,
    _Thought,
    _thought_has_body,
    _thought_phrase,
)
from arelis.ui.theme import COLORS, SPACE
from arelis.ui.void_idle import OrbitIdle

__all__ = [
    "_ASSISTANT_CLOSE",
    "_BUBBLE_MARK",
    "_CARET_GLYPHS",
    "_CHEVRON_CLOSED",
    "_CHEVRON_OPEN",
    "_STREAM_BUDGET",
    "_STREAM_PAINT_MAX_MS",
    "_STREAM_PAINT_MS",
    "_THOUGHT_PAINT_MS",
    "ChatPanel",
    "ChatProgress",
    "_Thought",
    "_acts_html",
    "_assistant_body_html",
    "_assistant_bubble_html",
    "_assistant_label",
    "_assistant_open",
    "_attachment_html",
    "_caret_html",
    "_esc",
    "_ink",
    "_item_inner",
    "_item_kind",
    "_marked_bubble",
    "_notice_html",
    "_row_cells",
    "_run_after",
    "_settled_block_count",
    "_settled_break",
    "_thought_has_body",
    "_thought_phrase",
    "_user_bubble_html",
    "wash_message_cells",
]


class ChatProgress(QLabel):
    """Turn-status line above the composer. Looks like copy; click is a control."""

    clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ChatProgress")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setToolTip("show thinking")
        self.setAccessibleName("show thinking")
        self.setAccessibleDescription("show thinking")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class ChatPanel(_ChatThoughtsMixin, _ChatStreamMixin, QWidget):
    """Message surface. When embedded=True, lives inside ConversationStage glass.

    Assistant messages are written twice, and both times go through the same
    markdown renderer. The streaming pass repaints the open bubble as tokens
    arrive. The plate waits until the draft has a visible character; the caret
    is what shows before that. The final pass deletes that draft and re-inserts
    the authoritative answer. Both passes are anchored: the document position
    taken before the bubble is drawn is what lets the draft be removed exactly,
    whether it is being replaced with the finished answer or discarded because
    a later retract withdrew a draft that will not be the reply.
    """

    session_clicked = Signal(str)
    # An opening suggestion from the empty orbit, on its way to the composer.
    suggestion_clicked = Signal(str)
    new_requested = Signal()
    # The thinking line above the composer: open Thinking, or pulse it.
    progress_clicked = Signal()
    again_requested = Signal()
    export_requested = Signal()

    def __init__(self, parent=None, *, embedded: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("ChatPanelInner")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._view_parked = False
        self.empty = OrbitIdle()
        self.empty_title = self.empty.listen_word
        self.empty_hint = self.empty.listen_word
        self.empty.session_clicked.connect(self._on_idle_session)
        self.empty.suggestion_clicked.connect(self.suggestion_clicked.emit)
        self.empty.new_requested.connect(self.new_requested.emit)
        layout.addWidget(self.empty, stretch=1)

        self.view = ChatBrowser()
        self.view.setObjectName("ChatView")
        self.view.setReadOnly(True)
        # A visible I-beam in the transcript reads as leftover carets between
        # bubbles. Selection still works; the cursor does not need to blink.
        self.view.setCursorWidth(0)
        # Custom arelis-file: links (Open / Show in folder) must not go through
        # Windows "choose an app". http/https/mailto are opened in _on_anchor.
        self.view.setOpenExternalLinks(False)
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._on_anchor)
        self._washing = False
        self.view.document().contentsChange.connect(self._wash_bubbles)
        self.view.hide()
        layout.addWidget(self.view, stretch=1)
        layout.addWidget(ChatFindBar(self.view, self))

        # In-chat loading gate — shimmer, not a console window. Clickable so
        # the Thinking dock can stay closed until she asks for it.
        self.progress = ChatProgress()
        self.progress.hide()
        self.progress.clicked.connect(self.progress_clicked.emit)
        self._progress_fx = QGraphicsOpacityEffect(self.progress)
        self.progress.setGraphicsEffect(self._progress_fx)
        self._progress_fx.setOpacity(1.0)
        self._shimmer_dir = -1
        self._shimmer_timer = QTimer(self)
        self._shimmer_timer.setInterval(70)
        self._shimmer_timer.timeout.connect(self._tick_shimmer)
        layout.addWidget(self.progress)

        self._stream_open = False
        self._has_messages = False
        self._caret_on = False
        # Document position immediately before the streaming bubble began, and
        # the raw text streamed into it. Both are None/empty when no bubble is open.
        self._anchor: int | None = None
        self._stream_text: list[str] = []
        # Exact body of the last finalized assistant bubble. A second finish
        # with the same text (ASSISTANT_DONE after _close_stream raced) must not
        # append a duplicate copy below the user line.
        self._last_assistant_body: str | None = None
        self._last_user_text = ""
        self._last_user_attachments: list[dict[str, Any]] = []
        self._acts_pos: int | None = None
        self._acts_cursor: QTextCursor | None = None
        self._pending_notices: list[str] = []
        self._pending_files: list[tuple[str, str]] = []
        self._pending_charts: list[tuple[str, str]] = []
        # Absolute paths of charts this transcript is showing. The reply
        # renderer uses them so ![name](name) is not drawn a second time.
        self._shown_charts: list[str] = []
        self._file_tokens: dict[str, tuple[str, str]] = {}
        # The open bubble's settled part: (chars of the reply, offset into its cell)
        # already written and left alone; each paint rewrites only what follows.
        # kind "ul"/"ol"/"table" with items: the tail is one list or table, of which
        # that many items or rows are complete; paints then only append to it.
        self._settled: tuple[int, int, str, int] | None = None
        self._caret_timer = QTimer(self)
        self._caret_timer.setInterval(530)
        self._caret_timer.timeout.connect(self._blink_caret)
        # Single-shot. Armed only when idle, so a fast stream paints on the
        # interval instead of pushing the paint out until the tokens pause.
        self._stream_paint = QTimer(self)
        self._stream_paint.setSingleShot(True)
        self._stream_paint.setInterval(_STREAM_PAINT_MS)
        self._stream_paint.timeout.connect(self._repaint_stream)
        # Stick-to-bottom: rangeChanged is the moment the bar's maximum is
        # current. Pinning earlier leaves the last line under the viewport,
        # and a later timer then fights the user if they try to scroll.
        self._follow_bottom = True
        bar = self.view.verticalScrollBar()
        bar.rangeChanged.connect(self._on_scroll_range)
        bar.valueChanged.connect(self._on_scroll_value)
        self._text_scale = 1.0
        self._parked_gutter = 0
        self._thoughts: list[_Thought] = []
        self._expand_thinking_default: bool = False
        self._label_at: int | None = None
        self._turn_busy = False
        self._progress_from_turn = False
        self._thought_timer = QTimer(self)
        self._thought_timer.setInterval(1000)
        self._thought_timer.timeout.connect(self._tick_thought)
        self._thought_paint = QTimer(self)
        self._thought_paint.setSingleShot(True)
        self._thought_paint.setInterval(_THOUGHT_PAINT_MS)
        self._thought_paint.timeout.connect(self._flush_thought_paint)
        self._idle_note_timer = QTimer(self)
        self._idle_note_timer.setSingleShot(True)
        self._idle_note_timer.setInterval(6000)
        self._idle_note_timer.timeout.connect(self._clear_idle_note)
        prewarm()

    @property
    def has_messages(self) -> bool:
        return self._has_messages

    def _wash_bubbles(self, *args) -> None:
        """Coat the bubbles an edit touched. Walking every cell of the whole transcript on
        each streamed edit made a token's cost grow with the chat's history."""
        if self._washing:
            return
        self._washing = True
        try:
            if len(args) == 3:
                at, _removed, added = args
                wash_message_cells(self.view.document(), at, at + added)
            else:
                wash_message_cells(self.view.document())
        finally:
            self._washing = False

    def refresh_bubble_wash(self) -> None:
        """Repaint message scrims after a theme change."""
        self._wash_bubbles()
        for thought in self._thoughts:
            thought.painted = ""
            if thought.start is not None:
                self._repaint_thought(thought)
        body = max(10, min(24, round(14 * self._text_scale)))
        self.view.refresh_math(COLORS["text"], body)

    def _on_idle_session(self, session_id: str) -> None:
        self.session_clicked.emit(session_id)

    def set_parked_gutter(self, px: int) -> None:
        """Reserve the right edge so chat text misses the parked orbit.

        CSS padding-right on QTextBrowser does not inset HTML tables (the
        right-aligned ``you`` bubbles), so this is a real layout margin.
        The orbit sits in that strip; it is not painted over the transcript.
        """
        want = max(0, int(px))
        # Notify/readiness polls (~30s) re-place the orbit even when nothing
        # moved. Restyling QTextBrowser there shoves the transcript up a line.
        if want == self._parked_gutter:
            return
        follow = self._near_bottom()
        self._parked_gutter = want
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(0, 0, self._parked_gutter, 0)
            # Inset the view now rather than on the next event-loop pass. The
            # orbit is positioned in the same turn as this reservation, so a
            # deferred relayout leaves one frame where the orbit overlaps the
            # transcript instead of sitting in the strip reserved for it.
            lay.activate()
        self._apply_view_style()
        self._scroll(follow=follow)

    def set_text_scale(self, scale: float) -> None:
        """Scale chat body (Ctrl+Plus / Settings). Idle type stays small."""
        self._text_scale = max(0.75, min(1.75, float(scale)))
        self._apply_view_style()
        body = max(10, min(24, round(14 * self._text_scale)))
        font = self.view.font()
        font.setPointSize(body)
        self.view.setFont(font)
        self.view.refresh_math(COLORS["text"], body)

    def _apply_view_style(self) -> None:
        body = max(10, min(24, round(14 * self._text_scale)))
        # Inner pad only. The parked orbit uses layout contentsMargins, because
        # Qt rich-text tables ignore stylesheet padding-right.
        self.view.setStyleSheet(f"font-size: {body}px; padding-right: {SPACE['plate']}px;")

    def _fade_new_message(self, start: int) -> None:
        """Ease a just-inserted message in. Images in that range stay as they are."""
        from arelis.ui.motion import fade_new_transcript

        fade_new_transcript(self.view, start)

    def _cancel_message_fade(self) -> None:
        from arelis.ui.motion import cancel_transcript_fade

        cancel_transcript_fade(self.view, restore=False)

    def _show_transcript(self) -> None:
        """Hide the empty face and show the transcript. The parked path skips this."""
        self.empty.hide()
        self.view.show()

    def _ensure_view(self) -> None:
        if not self._has_messages:
            self._has_messages = True
            if self._view_parked:
                return
            self._show_transcript()

    def set_view_parked(self, parked: bool) -> None:
        """Filament with the chat tile closed: the transcript stays off the main window.

        The panel still holds her voice mark there, but the view (the transcript) belongs on
        the tile. Shown, a streamed reply painted over the tree and every token repainted and
        recomposed the window. Parked, the document still fills and the tile opens on it.
        Unparking re-runs the same show path _ensure_view uses, so a first message
        that arrived while parked becomes visible.
        """
        self._view_parked = bool(parked)
        if self._view_parked:
            self.view.hide()
            return
        if self._has_messages:
            self._show_transcript()

    def show_idle_note(self, text: str) -> None:
        if self._progress_from_turn and self.progress.isVisible():
            return
        self._progress_from_turn = False
        self.empty.set_phone_note(text)
        self._idle_note_timer.start(6000)

    def _clear_idle_note(self) -> None:
        if self._progress_from_turn:
            return
        self.empty.set_phone_note("")

    def _restore_idle_if_blank(self) -> None:
        if self._stream_open or self._thoughts:
            return
        if self.view.toPlainText().strip():
            return
        self._has_messages = False
        self._anchor = None
        self._settled = None
        self.view.clear()
        self.view.hide()
        self.empty.show()

    def _insert_html(self, pos: int, html_text: str) -> int:
        cursor = self.view.textCursor()
        cursor.setPosition(min(pos, self._end_position()))
        cursor.insertHtml(html_text)
        return cursor.position()

    def _bump_after(self, pos: int, delta: int, skip: _Thought | None = None) -> None:
        if not delta:
            return
        if self._anchor is not None and self._anchor >= pos:
            self._anchor += delta
        if self._acts_pos is not None and self._acts_pos >= pos:
            self._acts_pos += delta
        if self._label_at is not None and self._label_at >= pos:
            self._label_at += delta
        for item in self._thoughts:
            if item is skip:
                continue
            if item.start is not None and item.start >= pos:
                item.start += delta
            if item.end is not None and item.end >= pos:
                item.end += delta

    def _drop_dangling_label(self) -> None:
        if self._label_at is None:
            return
        live = self._live_thought()
        cut = live.start if live is not None and live.start is not None else self._end_position()
        start = self._label_at
        self._label_at = None
        if start >= cut:
            return
        cursor = self.view.textCursor()
        cursor.setPosition(min(start, self._end_position()))
        cursor.setPosition(min(cut, self._end_position()), QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self._bump_after(cut, start - cut)

    def add_user(
        self,
        text: str,
        *,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        """User text is shown exactly as typed, never as markdown.

        Echoing back a rendered version of someone's own message hides what they
        actually sent, which matters most for slash commands where the literal
        characters are the whole point. Optional attachments render as
        thumbnails under the bubble (read-only).
        """
        self._stop_caret()
        live = self._live_thought()
        if live is not None:
            self._seal_live_thought()
            live.live = False
        # If a stream is open, _close_stream finalizes it and keeps
        # _last_assistant_body so a following ASSISTANT_DONE with the same text
        # does not append a second bubble. Clear the guard only when there was
        # no open stream, so a later turn may legitimately repeat a short reply.
        follow = self._near_bottom()
        had_stream = self._stream_open
        self._close_stream()
        if not had_stream:
            self._last_assistant_body = None
        self._ensure_view()
        self._strip_last_acts()
        self._last_user_text = text
        self._last_user_attachments = list(attachments or [])
        origin = self._end_position()
        self.view.append(_user_bubble_html(text, attachments=attachments))
        self._fade_new_message(origin)
        self._scroll(follow=follow)

    def add_system(self, text: str) -> None:
        if self._stream_open:
            # Inbound SMS (and other notices) must not land inside an open
            # assistant bubble. Hold until the answer is finalized.
            self._pending_notices.append(text)
            return
        follow = self._near_bottom()
        self._stop_caret()
        self._close_stream()
        self._ensure_view()
        self.view.append(_notice_html(text))
        self._scroll(follow=follow)

    def add_file_card(self, name: str, path: str) -> None:
        """A clickable open / show-in-folder chip for a file she just wrote."""
        label = (name or Path(path).name).strip() or "file"
        abs_path = (path or "").strip()
        if not abs_path:
            return
        if self._stream_open:
            self._pending_files.append((label, abs_path))
            return
        follow = self._near_bottom()
        self._stop_caret()
        self._close_stream()
        self._ensure_view()
        self.view.append(self._file_card_html(label, abs_path))
        self._scroll(follow=follow)

    def _file_card_html(self, name: str, path: str) -> str:
        open_token = uuid4().hex
        reveal_token = uuid4().hex
        self._file_tokens[open_token] = ("open", path)
        self._file_tokens[reveal_token] = ("reveal", path)
        open_href = f"arelis-file://local/?t={open_token}"
        reveal_href = f"arelis-file://local/?t={reveal_token}"
        return (
            f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:2px 0 12px 0;">'
            "<tr>"
            f'<td id="{_BUBBLE_MARK}" valign="top" width="82%" '
            f'style="color:{_ink("text")};">'
            f'<div style="padding:{SPACE["gap"]}px {SPACE["inset"]}px;">'
            f'<div style="color:{_ink("text")};font-size:13px;margin-bottom:4px;">'
            f"{_esc(name)}</div>"
            "<div>"
            f'<a href="{open_href}" style="color:{_ink("accent")};text-decoration:none;">'
            f"open</a>"
            f'<span style="color:{_ink("text_dim")};"> · </span>'
            f'<a href="{reveal_href}" style="color:{_ink("accent")};text-decoration:none;">'
            f"show in folder</a>"
            "</div>"
            f'</div></td><td width="18%"></td></tr></table>'
        )

    def add_chart_image(self, name: str, path: str) -> None:
        """Show a chart PNG in the transcript.

        The file card is a separate chip. This is the picture. While a
        bubble is open the picture waits, same as a file card, so finishing
        or retracting that bubble cannot delete it.
        """
        abs_path = (path or "").strip()
        if not abs_path:
            return
        label = (name or Path(path).name or "chart").strip() or "chart"
        if abs_path not in self._shown_charts:
            self._shown_charts.append(abs_path)
        if self._stream_open:
            self._pending_charts.append((label, abs_path))
            # The reply may already contain the image mark. Paint it now
            # that this chart is one the renderer knows about.
            self._flush_stream_paint()
            return
        self._append_chart_image(label, abs_path)

    def _append_chart_image(self, name: str, path: str) -> None:
        token = self.view.register_chart(path)
        label = html.escape(name, quote=True)
        self._ensure_view()
        follow = self._near_bottom()
        self.view.append(
            f'<p style="margin:4px 0 4px 0;">'
            f'<img src="{CHART_SCHEME}://c/{token}" alt="{label}" /></p>'
        )
        self._scroll(follow=follow)

    def _on_anchor(self, url: QUrl) -> None:
        from arelis.local_open import open_local_file, reveal_local_file

        scheme = (url.scheme() or "").lower()
        if scheme in {"http", "https", "mailto"}:
            QDesktopServices.openUrl(url)
            return
        if scheme == "arelis-act":
            host = (url.host() or url.path() or "").strip("/").lower()
            if host == "copy":
                self._copy_last()
            elif host == "again":
                self.again_requested.emit()
            elif host == "export":
                self.export_requested.emit()
            elif host == "thought":
                self.toggle_thought((url.path() or "").strip("/"))
            return
        if scheme != "arelis-file":
            return
        token = QUrlQuery(url).queryItemValue("t")
        action, path = self._file_tokens.get(token, ("", ""))
        if not path:
            return
        try:
            if action == "reveal":
                reveal_local_file(path)
            else:
                open_local_file(path)
        except OSError:
            leaf = Path(path).name or "that file"
            self.add_system(f"I could not open {leaf}.")

    def _copy_last(self) -> None:
        body = self._last_assistant_body
        if not body:
            return
        clip = QGuiApplication.clipboard()
        if clip is not None:
            clip.setText(body)

    def _place_last_acts(self) -> None:
        self._strip_last_acts()
        if not self._last_assistant_body:
            return
        self._ensure_view()
        self._acts_pos = self._end_position()
        self.view.append(_acts_html())
        cursor = self.view.textCursor()
        cursor.setPosition(min(self._acts_pos, self._end_position()))
        self._acts_cursor = cursor

    def _strip_last_acts(self) -> None:
        acts_cursor = getattr(self, "_acts_cursor", None)
        pos = acts_cursor.position() if acts_cursor is not None else self._acts_pos
        if pos is None:
            return
        cursor = self.view.textCursor()
        end = self._end_position()
        if pos > end:
            self._acts_pos = None
            self._acts_cursor = None
            return
        cursor.setPosition(pos)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.view.setTextCursor(cursor)
        self._acts_pos = None
        self._acts_cursor = None

    def show_progress(self, text: str = "✦ making a picture…") -> None:
        """Shimmering status gate while a long tool (e.g. Comfy) runs."""
        from arelis.i18n import tr
        from arelis.ui.status_copy import THINKING_STATUS, WARMING_STATUS

        if text in {THINKING_STATUS, WARMING_STATUS}:
            return
        self._ensure_view()
        self._progress_from_turn = True
        self._idle_note_timer.stop()
        self.progress.setText(tr(text) if text else text)
        appearing = not self.progress.isVisible()
        self.progress.show()
        if appearing:
            self._progress_fx.setOpacity(1.0)
            self._shimmer_dir = -1
        if not self._shimmer_timer.isActive():
            self._shimmer_timer.start()

    def clear_progress(self) -> None:
        self._progress_from_turn = False
        self._idle_note_timer.stop()
        self._shimmer_timer.stop()
        self.progress.hide()
        self.progress.setText("")
        self._progress_fx.setOpacity(1.0)

    def _tick_shimmer(self) -> None:
        if not self.progress.isVisible():
            self._shimmer_timer.stop()
            return
        op = float(self._progress_fx.opacity()) + self._shimmer_dir * 0.04
        if op <= 0.62:
            op = 0.62
            self._shimmer_dir = 1
        elif op >= 1.0:
            op = 1.0
            self._shimmer_dir = -1
        self._progress_fx.setOpacity(op)

    def clear(self) -> None:
        """Empty the surface and reset every streaming bookkeeping field.

        Loading a past session has to wipe the draft state too: an open stream
        anchor from the previous conversation would delete the wrong bytes on
        the next finish, and a stale _last_assistant_body would swallow a
        legitimate repeated reply.
        """
        self._cancel_stream_paint()
        self._stop_caret()
        self._stream_paint.setInterval(_STREAM_PAINT_MS)
        self.clear_progress()
        self._cancel_message_fade()
        self._stream_open = False
        self._has_messages = False
        self._anchor = None
        self._settled = None
        self._stream_text = []
        self._last_assistant_body = None
        self._last_user_text = ""
        self._last_user_attachments = []
        self._acts_pos = None
        self._acts_cursor = None
        self._pending_notices = []
        self._pending_files = []
        self._pending_charts = []
        self._shown_charts = []
        self._file_tokens = {}
        self._thoughts = []
        self._label_at = None
        self._thought_paint.stop()
        self._thought_timer.stop()
        self.view.clear()
        self.view.hide()
        self.empty.show()

    def load_messages(self, messages: list[dict[str, str]]) -> None:
        """Paint an archived transcript. Notes stay off-screen; they are for the model.

        Built as one HTML document rather than N appends: long History reloads
        used to accumulate QTextEdit merge quirks so markdown drifted (L2).
        Document paths in the note still rebuild the open / show-in-folder chip.
        """
        self.clear()
        self.view.arm_math()
        chunks: list[str] = []
        last_assistant: str | None = None
        last_user = ""
        last_atts: list[dict[str, Any]] = []
        for message in messages:
            role = str(message.get("role") or "")
            content = str(message.get("content") or "")
            note = str(message.get("note") or "")
            if not content and role != "assistant":
                continue
            if role == "user":
                if not content:
                    continue
                stored = parse_attachments_from_turn(content)
                if stored:
                    _block, ask = split_attachments_turn(content)
                    chunks.append(_user_bubble_html(ask, attachments=stored))
                    last_user, last_atts = ask, stored
                else:
                    chunks.append(_user_bubble_html(content))
                    last_user, last_atts = content, []
            elif role == "assistant":
                if content:
                    chunks.append(_assistant_bubble_html(content))
                    last_assistant = content
                for name, path in files_in_turn(content, note):
                    chunks.append(self._file_card_html(name, path))
            elif role in {"notice", "system"}:
                if content:
                    chunks.append(_notice_html(content))
        if not chunks:
            return
        self._ensure_view()
        self.view.setHtml("".join(chunks))
        self._last_assistant_body = last_assistant
        self._last_user_text = last_user
        self._last_user_attachments = last_atts
        if last_assistant:
            self._place_last_acts()
        self._scroll(follow=True)

    def _flush_pending_notices(self) -> None:
        """Paint notices that arrived while an assistant bubble was open."""
        pending = self._pending_notices
        files = self._pending_files
        charts = self._pending_charts
        self._pending_notices = []
        self._pending_files = []
        self._pending_charts = []
        if not pending and not files and not charts:
            return
        self._ensure_view()
        for line in pending:
            text = (line or "").strip()
            if text:
                self.view.append(_notice_html(text))
        for name, path in files:
            self.view.append(self._file_card_html(name, path))
        for name, path in charts:
            self._append_chart_image(name, path)

    def _end_position(self) -> int:
        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        return cursor.position()

    def _near_bottom(self) -> bool:
        """True when the viewport is already following the latest content."""
        if not self.view.isVisible():
            return True
        bar = self.view.verticalScrollBar()
        if bar.maximum() <= 0:
            return True
        return (bar.maximum() - bar.value()) <= 48

    def _on_scroll_range(self, _lo: int, hi: int) -> None:
        """Pin after the bar's maximum is current, not before layout updates it."""
        if self._follow_bottom:
            self._pin_to(hi)

    def _on_scroll_value(self, value: int) -> None:
        """Leaving the bottom stops follow. A shrink that lands on the user does not resume it."""
        try:
            bar = self.view.verticalScrollBar()
        except RuntimeError:
            return
        if bar.maximum() <= 0:
            return
        if (bar.maximum() - value) > 48:
            self._follow_bottom = False

    def _scroll(self, *, follow: bool = True) -> None:
        """Follow the stream only when the caller says we were near the bottom.

        Callers must sample `_near_bottom` *before* mutating the document;
        otherwise a stick-to-bottom user loses the trail after max grows.
        A later rangeChanged pin uses that same follow flag so a late max
        update still lands on the last line, without a timer that fights
        a user who already scrolled away.
        """
        self._follow_bottom = follow
        if follow:
            self._pin_to_bottom()

    def _pin_to_bottom(self) -> None:
        """Put the viewport at the current bar maximum, if the view is alive."""
        try:
            bar = self.view.verticalScrollBar()
            self._pin_to(bar.maximum())
        except RuntimeError:
            pass

    def _pin_to(self, value: int) -> None:
        try:
            self.view.verticalScrollBar().setValue(value)
        except RuntimeError:
            pass
