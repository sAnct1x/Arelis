"""Composer line-edit, geometry fitting, parked-orbit placement, and icon refresh."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent, QKeySequence, QMouseEvent, QTextCursor, QTextOption
from PySide6.QtWidgets import QApplication, QFrame, QPlainTextEdit, QSizePolicy

from arelis.ui.foreground import focus_if_allowed
from arelis.ui.icons import (
    conversation_icon,
    microphone_icon,
    paperclip_icon,
    signal_flare_icon,
    window_close_icon,
)
from arelis.ui.theme import METRICS, SPACE, active_theme

_STAGE_MARGIN_TOP = SPACE["inset"]


def _talk_mark_px() -> tuple[int, int]:
    """Wake mark under the filament prompt is a bit larger than chrome."""
    if active_theme() == "filament":
        return 32, 42
    return int(METRICS["icon"]), int(METRICS["control"])


def _qimage_png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data = bytes(buffer.data())
    buffer.close()
    return data


class _ComposerLineEdit(QPlainTextEdit):
    """Idle prompt grows and wraps; workbench row stays a single field.

    Enter sends. Shift+Enter inserts a newline while idle. Image paste is
    intercepted before the edit eats Ctrl+V.
    """

    returnPressed = Signal()  # noqa: N815 — Qt signal
    image_paste_requested = Signal()
    files_paste_requested = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._idle = False
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(2)
        self.setCursorWidth(1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(METRICS["control"])
        # File drops land on the chat stage. The field itself must not accept
        # a drop — Qt's default is Move, and a highlight that slips up or
        # down out of this short row starts a drag that deletes the draft.
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and self.textCursor().hasSelection():
            hit = self.cursorForPosition(event.position().toPoint())
            cursor = self.textCursor()
            cursor.setPosition(cursor.anchor())
            cursor.setPosition(hit.position(), QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(text)

    def cursorPosition(self) -> int:
        return self.textCursor().position()

    def setCursorPosition(self, pos: int) -> None:
        cursor = self.textCursor()
        cursor.setPosition(max(0, min(int(pos), len(self.toPlainText()))))
        self.setTextCursor(cursor)

    def setClearButtonEnabled(self, _on: bool) -> None:
        return

    def setAlignment(self, alignment) -> None:  # type: ignore[override]
        option = self.document().defaultTextOption()
        option.setAlignment(Qt.Alignment(alignment))
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDefaultTextOption(option)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.matches(QKeySequence.StandardKey.Paste):
            clipboard = QApplication.clipboard()
            mime = clipboard.mimeData() if clipboard is not None else None
            if mime is not None and mime.hasUrls():
                paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
                if paths:
                    self.files_paste_requested.emit(paths)
                    event.accept()
                    return
            if mime is not None and mime.hasImage():
                self.image_paste_requested.emit()
                event.accept()
                return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._idle and bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                super().keyPressEvent(event)
                return
            self.returnPressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class _ConversationComposerMixin:
    """Composer sizing, placement, parked orbit gutter, and button state sync."""

    def _on_composer_text(self: Any) -> None:
        if self._prompt_is_idle():
            self._fit_idle_prompt()
        else:
            self._fit_workbench_prompt()
        self._sync_composer_buttons()

    def _settle_prompt_box(self: Any, *, floor: int, cap_lines: int, inner: int) -> None:
        """Size the field to the wrapped draft.

        The document's own size stays one line until the viewport catches
        the new width, so the height has to come from the font metrics.
        Padding sits inside the widget: a short field plus the caret scroll
        hides the start of the prompt and leaves no bar to get it back.
        Long path tokens wrap mid-word (same as the editor), or the field
        grows to the cap and then scrolls so typed text is never clipped.
        """
        edit = self.input
        edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        fm = edit.fontMetrics()
        line_h = max(fm.lineSpacing(), fm.height(), 1)
        width = max(1, inner)
        flags = Qt.TextFlag.TextWordWrap
        wrap_any = getattr(Qt.TextFlag, "TextWrapAnywhere", None)
        if wrap_any is not None:
            flags |= wrap_any
        wrapped = fm.boundingRect(
            QRect(0, 0, width, 10_000),
            flags,
            edit.toPlainText() or " ",
        )
        doc = edit.document()
        doc.setTextWidth(width)
        doc_h = int(doc.size().height()) if doc.size().height() > 0 else 0
        view_h = edit.viewport().height()
        chrome = (edit.height() - view_h) if 0 < view_h < edit.height() else 16
        doc_margin = round(doc.documentMargin() * 2)
        cap = line_h * cap_lines + chrome + doc_margin
        # One extra line of slack: padding and the caret otherwise leave a
        # 1-4px leftover after layout, and bar.maximum() is still 0 inside
        # this call, so a later paint hides the start of the prompt.
        need = max(wrapped.height(), doc_h) + chrome + line_h
        height = max(floor, min(cap + line_h, need))
        edit.setFixedHeight(height)
        edit.updateGeometry()
        if hasattr(self, "_composer") and self._composer is not None:
            self._composer.updateGeometry()
        # Grow until the draft is fully visible, or we hit the cap. A single
        # bump of bar.maximum() still left a few pixels of caret scroll, which
        # hid the start of a long prompt with the bar off.
        for _ in range(8):
            bar = edit.verticalScrollBar()
            leftover = int(bar.maximum())
            if leftover <= 0 or height >= cap:
                break
            height = min(cap, height + leftover + max(2, line_h // 2))
            edit.setFixedHeight(height)
            edit.updateGeometry()
        fits = edit.verticalScrollBar().maximum() <= 0
        if not fits and height < cap:
            height = cap
            edit.setFixedHeight(height)
            edit.updateGeometry()
            fits = edit.verticalScrollBar().maximum() <= 0
        edit.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff if fits else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        if fits:
            edit.verticalScrollBar().setValue(0)
            edit.horizontalScrollBar().setValue(0)
        else:
            edit.ensureCursorVisible()
        if hasattr(self, "_composer") and self._composer is not None:
            self._composer.updateGeometry()

    def _fit_idle_prompt(self: Any) -> None:
        """Widen with the sentence, then wrap. Show the whole draft until it
        is past six lines.
        """
        if not self._prompt_is_idle():
            return
        empty = getattr(self.chat, "empty", None)
        host = getattr(empty, "prompt_host", None)
        if host is None or self.input.parent() is not host:
            return
        fm = self.input.fontMetrics()
        raw = self.input.text()
        typing = bool(raw.strip())
        idle_w = empty.width() if empty is not None else 0
        avail = idle_w - 80 if idle_w > 120 else 640
        max_w = max(160, min(720, avail))
        label = getattr(empty, "idle_placeholder", None)
        if label is not None:
            label.ensurePolished()
            ph_fm = label.fontMetrics()
            ph_w = ph_fm.horizontalAdvance(label.text()) + 24
        else:
            ph_w = fm.horizontalAdvance("what are we working on") + 24
        if typing:
            need = max(fm.horizontalAdvance(line) for line in (raw.split("\n") or [raw])) + 36
            width = max(ph_w, min(max_w, need))
        else:
            width = min(max_w, max(160, ph_w))
        self.input.setFixedWidth(width)
        host.setFixedWidth(width)
        self._settle_prompt_box(floor=36, cap_lines=6, inner=max(1, width - 16))
        if hasattr(empty, "fit_prompt"):
            empty.fit_prompt(width, self.input.height(), typing=typing)

    def _placeholder_width(self: Any) -> int:
        """The composer input's floor: its placeholder plus the text margins."""
        from arelis.i18n import tr

        fm = self.input.fontMetrics()
        return fm.horizontalAdvance(tr("message Arelis…")) + 2 * SPACE["gap"] + 8

    def _composer_reserved_width(self: Any) -> int:
        """Space the row keeps for margins, gaps, and every widget but the input."""
        row = getattr(self, "_composer_row", None)
        if row is None:
            return 0
        margins = row.contentsMargins()
        reserved = margins.left() + margins.right()
        chrome = 0
        for i in range(row.count()):
            item = row.itemAt(i)
            widget = item.widget() if item is not None else None
            if widget is None or widget is self.input or widget.isHidden():
                continue
            width = widget.minimumWidth() or widget.sizeHint().width()
            reserved += max(1, int(width))
            chrome += 1
        if chrome:
            reserved += int(row.spacing()) * chrome
        return reserved

    def preferred_composer_min_width(self: Any) -> int:
        """Width the chat column wants so the composer fits buttons + placeholder."""
        hint = self.minimumSizeHint().width()
        if self._prompt_is_idle() or not hasattr(self, "input"):
            return hint
        row = getattr(self, "_composer_row", None)
        if row is None:
            return hint
        margins = row.contentsMargins()
        reserved = margins.left() + margins.right()
        chrome = 0
        for i in range(row.count()):
            item = row.itemAt(i)
            widget = item.widget() if item is not None else None
            if widget is None or widget is self.input or widget.isHidden():
                continue
            width = max(int(widget.minimumWidth()), int(widget.minimumSizeHint().width()))
            reserved += max(1, width)
            chrome += 1
        if chrome:
            reserved += int(row.spacing()) * chrome
        lay = self.layout()
        outer_m = lay.contentsMargins() if lay is not None else None
        outer = (outer_m.left() + outer_m.right()) if outer_m is not None else 0
        need = outer + reserved + self._placeholder_width()
        return max(hint, need)

    def _apply_workbench_input_width(self: Any) -> None:
        """Give the input only the space left after the buttons, then wrap."""
        if self._prompt_is_idle() or not hasattr(self, "input"):
            return
        host = getattr(self, "_composer", None)
        if host is None or self.input.parent() is not host:
            return
        reserved = self._composer_reserved_width()
        avail = int(host.width()) - reserved
        floor = 48
        want = max(floor, avail) if avail > 0 else floor
        self.input.setMinimumWidth(min(self._placeholder_width(), want))

    def _fit_workbench_prompt(self: Any) -> None:
        """Wrap and grow until the draft is on screen, then scroll."""
        if self._prompt_is_idle():
            return
        if not self.input.text().strip():
            self.input.setFixedHeight(int(METRICS["control"]))
            self.input.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.input.verticalScrollBar().setValue(0)
            return
        self._settle_prompt_box(
            floor=int(METRICS["control"]),
            cap_lines=12,
            inner=max(1, self.input.viewport().width() - 8, self.input.width() - 16),
        )

    def restore_composer_caret(self: Any) -> None:
        """Put the caret back after Allow or a tool turn stole focus.

        The confirm card focuses Allow. When it hides, Qt often leaves no
        caret, the placeholder shows and typed-ahead text looks gone.
        """
        focus = QApplication.focusWidget()
        if focus is not None and focus is not self.input:
            from PySide6.QtWidgets import QLineEdit, QTextEdit

            if isinstance(focus, (QLineEdit, QPlainTextEdit, QTextEdit)):
                return
        if getattr(self, "_filament_desk", False):
            win = self.window()
            if win is not None and not getattr(win, "_filament_chat_open", False):
                return
        focus_if_allowed(self.input, Qt.FocusReason.OtherFocusReason)
        self.input.ensureCursorVisible()

    def _place_composer(self: Any, idle: bool) -> None:
        """Idle: the real editor sits under the orbit. Workbench: bottom row."""
        host = getattr(self.chat.empty, "prompt_host", None)
        focused = self.input.hasFocus()
        cursor = self.input.cursorPosition()
        moved = False
        self.input._idle = bool(idle)
        if (
            idle
            and getattr(self, "_filament_desk", False)
            and host is not None
            and not self.chat.has_messages
        ):
            if self.input.parent() is host:
                host_l = host.layout()
                if host_l is not None:
                    host_l.removeWidget(self.input)
                self.input.setParent(self._composer)
                self._composer_row.insertWidget(1, self.input, stretch=1)
            self.input.hide()
            host.hide()
            self.clear_btn.hide()
            self._composer.hide()
            self._hairline.hide()
            self._sync_drive_face()
            self.role.hide()
            self.attach_btn.hide()
            self.send_btn.hide()
            empty = getattr(self.chat, "empty", None)
            voice_host = getattr(empty, "voice_host", None) if empty is not None else None
            if voice_host is not None:
                for btn in (self.mic_btn, self.conversation_btn):
                    if btn.parent() is not voice_host:
                        self._composer_row.removeWidget(btn)
                        btn.setParent(voice_host)
                        voice_host.layout().addWidget(btn)
                voice_host.setVisible(True)
            self.mic_btn.hide()
            self.conversation_btn.show()
            if empty is not None and hasattr(empty, "apply_theme_face"):
                empty.apply_theme_face()
            return
        if idle and host is not None and not self.chat.has_messages:
            self.input.show()
            host.show()
            if self.input.parent() is not host:
                self._composer_row.removeWidget(self.input)
                self.input.setParent(host)
                host.layout().addWidget(self.input)
                moved = True
            self.input.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.input.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            self.input.setClearButtonEnabled(False)
            self.clear_btn.hide()
            self._composer.hide()
            self._hairline.hide()
            self._sync_drive_face()
            self.role.hide()
            self.attach_btn.hide()
            self.send_btn.hide()
            empty = getattr(self.chat, "empty", None)
            voice_host = getattr(empty, "voice_host", None) if empty is not None else None
            if voice_host is not None:
                for btn in (self.mic_btn, self.conversation_btn):
                    if btn.parent() is not voice_host:
                        self._composer_row.removeWidget(btn)
                        btn.setParent(voice_host)
                        voice_host.layout().addWidget(btn)
                voice_host.setVisible(bool(getattr(self, "_voice_shown", False)))
            self._fit_idle_prompt()
        else:
            parked = self.input.parent() is self._composer
            if not parked:
                host_l = host.layout() if host is not None else None
                if host_l is not None:
                    host_l.removeWidget(self.input)
                self.input.setParent(self._composer)
                self._composer_row.insertWidget(1, self.input, stretch=1)
                moved = True
            # Idle parks a narrow, centered prompt on this same row and hides
            # it. Opening the plate has to left-align and drop that fixed
            # width, or the first character sits where the transcript starts.
            self.input.setAlignment(Qt.AlignmentFlag.AlignLeft)
            self.input.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            # The band gives way to this, so the placeholder reads in full
            # when there is room. At a narrow chat width the field shrinks
            # so typed text wraps instead of covering the clear and attach
            # buttons.
            self.input.setMaximumWidth(16777215)
            self.input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self._apply_workbench_input_width()
            self.input.show()
            self.input.setClearButtonEnabled(True)
            self._composer.show()
            self._hairline.show()
            if self._driving:
                self.drive.set_driving(True)
            self.role.show()
            self.attach_btn.show()
            self.send_btn.show()
            visible = bool(getattr(self, "_voice_shown", False))
            for btn in (self.mic_btn, self.conversation_btn):
                if btn.parent() is not self._composer:
                    host_l = btn.parentWidget().layout() if btn.parentWidget() else None
                    if host_l is not None:
                        host_l.removeWidget(btn)
                    btn.setParent(self._composer)
                    self._composer_row.insertWidget(self._composer_row.indexOf(self.stop_btn), btn)
                btn.setVisible(visible)
            empty = getattr(self.chat, "empty", None)
            voice_host = getattr(empty, "voice_host", None) if empty is not None else None
            if voice_host is not None:
                voice_host.hide()
            self._fit_workbench_prompt()
            self._sync_role_width()
            self._sync_composer_buttons()
        if moved and focused:
            focus_if_allowed(self.input, Qt.FocusReason.OtherFocusReason)
            self.input.setCursorPosition(cursor)
            self.input.ensureCursorVisible()
        self._place_parked_orbit()

    def _sync_parked_orbit(self: Any, idle: bool) -> None:
        """Keep a small dim orbit in the corner once a thread exists."""
        win = self.window()
        from arelis.ui.persona_stage import in_stage

        she_is_up = in_stage(win)
        parked = not idle and active_theme() != "filament" and not she_is_up
        self._parked_orbit.setVisible(parked)
        self._parked_orbit.set_animating(parked)
        if parked:
            self._place_parked_orbit()
            self._parked_orbit.raise_()
            self.notify_overlay.raise_()
            self._drop_overlay.raise_()
        else:
            self.chat.set_parked_gutter(0)

    def _bottom_chrome_top(self: Any) -> int:
        """Top of the first visible bar under the transcript, in stage coords.

        Drive / Allow / attach / hairline / composer all live in this stack.
        The parked orbit sits above whichever of them is showing, not over it.
        """
        lay = self.layout()
        chat = getattr(self, "chat", None)
        room = getattr(self, "room", None)
        floor = self.height()
        if lay is None:
            return floor
        for i in range(lay.count()):
            item = lay.itemAt(i)
            widget = item.widget() if item is not None else None
            if widget is None or widget is chat or widget is room:
                continue
            if widget.isHidden() or widget.height() <= 0:
                continue
            top = widget.mapTo(self, QPoint(0, 0)).y()
            if top < floor:
                floor = top
        return floor

    def _place_parked_orbit(self: Any) -> None:
        if not hasattr(self, "_parked_orbit") or not hasattr(self, "chat"):
            return
        if self._parked_orbit.isHidden():
            self.chat.set_parked_gutter(0)
            return
        # Orbit lives in a reserved right strip, not over the transcript.
        # edge = gap to the window; air = gap between chat's right edge and
        # the orbit's left edge. Scrollbar stays inside the chat view.
        edge = 8
        air = 12
        orbit_w = self._parked_orbit.width()
        orbit_h = self._parked_orbit.height()
        lift = SPACE["gap"]
        floor = self._bottom_chrome_top()
        self._parked_orbit.move(
            max(edge, self.width() - orbit_w - edge),
            max(edge, floor - orbit_h - lift),
        )
        self.chat.set_parked_gutter(orbit_w + air + edge)

    def _sync_composer_buttons(self: Any) -> None:
        from arelis.i18n import tr

        blocked = self._busy or self.confirm_open()
        self.send_btn.setEnabled(not blocked)
        self.attach_btn.setEnabled(not blocked)
        self.stop_btn.setVisible(self._busy or self._speaking)
        typing = bool(self.input.text().strip())
        idle_prompt = self._prompt_is_idle()
        self.clear_btn.setVisible(typing and not idle_prompt)
        if not idle_prompt:
            self._apply_workbench_input_width()
        if self.confirm_open():
            if active_theme() == "filament":
                self.input.setPlaceholderText(tr("say yes · or type allow"))
            else:
                self.input.setPlaceholderText(tr("Enter = allow · Esc = deny…"))
        elif idle_prompt:
            # Idle prompt is the centered VoidIdlePlaceholder label; Qt's own
            # placeholder paints left-aligned and shoves the line off-axis.
            self.input.setPlaceholderText("")
        elif self._wake_acking:
            self.input.setPlaceholderText(tr("listening"))
        elif self._speaking:
            self.input.setPlaceholderText(tr("talking: esc to cut"))
        elif self.conversation_btn.isChecked():
            self.input.setPlaceholderText(tr("listening"))
        else:
            self.input.setPlaceholderText(tr("message Arelis…"))

    def _prompt_is_idle(self: Any) -> bool:
        """True only while the editor itself is parked in the centered idle face."""
        idle_mode = bool(getattr(self, "_idle_mode", False))
        if hasattr(self, "input"):
            return bool(getattr(self.input, "_idle", idle_mode))
        return idle_mode

    def _sync_role_width(self: Any, *_args) -> None:
        """Size the role selector to its active label plus dropdown arrow."""
        label = self.role.currentText() or "fast"
        self.role.ensurePolished()
        fm = self.role.fontMetrics()
        text_w = fm.horizontalAdvance(label)
        # Left padding (6) + label + right dropdown area (18) + breathing room
        # so "fast" never clips on Windows DPI.
        width = max(64, min(124, text_w + 38))
        self.role.setFixedWidth(width)
        if not self._prompt_is_idle() and hasattr(self, "input"):
            self._apply_workbench_input_width()

    def _apply_talk_mark_size(self: Any) -> None:
        mark, box = _talk_mark_px()
        self.conversation_btn.setIconSize(QSize(mark, mark))
        self.conversation_btn.setFixedSize(box, box)

    def refresh_theme_icons(self: Any) -> None:
        """Redraw composer glyphs from the live palette."""
        icon = METRICS["icon"]
        self.clear_btn.setIcon(window_close_icon(icon))
        self.attach_btn.setIcon(paperclip_icon(icon))
        self.send_btn.setIcon(signal_flare_icon(icon))
        self.mic_btn.setIcon(microphone_icon(icon, live=self.mic_btn.isChecked()))
        self._apply_talk_mark_size()
        self._sync_role_width()
        mark, _box = _talk_mark_px()
        self.conversation_btn.setIcon(
            conversation_icon(mark, live=self.conversation_btn.isChecked())
        )
        parked = getattr(self, "_parked_orbit", None)
        if parked is not None:
            self._sync_parked_orbit(self._idle_mode)
            parked.update()
