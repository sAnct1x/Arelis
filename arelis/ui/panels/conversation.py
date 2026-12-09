from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QShortcut,
    QTextCursor,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from arelis.attachments import stage_attachment_dicts, stage_image_bytes
from arelis.core.confirm_speech import classify_confirm_utterance
from arelis.ui.attach_bar import AttachBar, DropOverlay
from arelis.ui.foreground import focus_if_allowed
from arelis.ui.glass import GlassFrame, Hairline
from arelis.ui.icons import (
    conversation_icon,
    microphone_icon,
    paperclip_icon,
    signal_flare_icon,
    window_close_icon,
)
from arelis.ui.notify_overlay import NotifyOverlay
from arelis.ui.panels.chat import ChatPanel
from arelis.ui.panels.confirm import ConfirmCard
from arelis.ui.panels.drive import DriveStrip
from arelis.ui.stage import paint_corner_ticks
from arelis.ui.theme import METRICS, SPACE, active_theme, polish_combo_popup, space_box
from arelis.ui.void_idle import OrbitCanvas


def _talk_mark_px() -> tuple[int, int]:
    """Wake mark under the filament prompt is a bit larger than chrome."""
    if active_theme() == "filament":
        return 32, 42
    return int(METRICS["icon"]), int(METRICS["control"])


class _ComposerLineEdit(QPlainTextEdit):
    """Idle prompt grows and wraps; workbench row stays a single field.

    Enter sends. Shift+Enter inserts a newline while idle. Image paste is
    intercepted before the edit eats Ctrl+V.
    """

    returnPressed = Signal()  # noqa: N815 — Qt signal
    image_paste_requested = Signal()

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


_STAGE_MARGIN_TOP = SPACE["inset"]


class ConversationStage(GlassFrame):
    """Single glass panel: chat + composer (screenshot-4 composition)."""

    submitted = Signal(str, str, list)  # text, role, attachments
    stop_requested = Signal()
    # Esc arrived on a turn that has not shown anything yet. The window explains
    # rather than cancelling work the user cannot see.
    stop_declined = Signal()
    pause_requested = Signal()
    resume_requested = Signal()
    confirm_decided = Signal(str, str, bool)  # id, decision, allow_turn
    dictate_toggled = Signal(bool)
    conversation_toggled = Signal(bool)
    attach_errors = Signal(list)  # list[str] for STATUS / system lines
    idle_conditions_changed = Signal()
    session_clicked = Signal(str)
    new_requested = Signal()
    world_requested = Signal()

    def __init__(self, default_role: str = "fast", parent=None) -> None:
        super().__init__(
            parent,
            object_name="ChatStage",
            fill_alpha=0,
            radius=0.0,
            pulse_rim=False,
        )
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        # Gutter so corner ticks sit outside fast / send / chat labels.
        layout.setContentsMargins(*space_box("stage", "inset", "stage", "plate"))
        layout.setSpacing(SPACE["gap"])

        self.chat = ChatPanel(embedded=True)
        layout.addWidget(self.chat, stretch=1)
        self.chat.session_clicked.connect(self.session_clicked.emit)
        self.chat.suggestion_clicked.connect(self._on_suggestion)
        self.chat.new_requested.connect(self.new_requested.emit)

        self.confirm = ConfirmCard()
        layout.addWidget(self.confirm)
        self.confirm.decided.connect(self._on_confirm_decided)

        self.drive = DriveStrip()
        layout.addWidget(self.drive)
        self.drive.pause_requested.connect(self.pause_requested.emit)
        self.drive.resume_requested.connect(self.resume_requested.emit)
        self.drive.stop_requested.connect(self.stop_requested.emit)

        self._hairline = Hairline()
        layout.addWidget(self._hairline)

        self.attach_bar = AttachBar()
        layout.addWidget(self.attach_bar)

        composer = QWidget()
        composer.setObjectName("ComposerInner")
        composer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._composer = composer
        row = QHBoxLayout(composer)
        self._composer_row = row
        row.setContentsMargins(*space_box("hair", "micro", "hair", "hair"))
        row.setSpacing(SPACE["gap"])

        self.role = QComboBox()
        self.role.setObjectName("RoleSelect")
        self.role.addItems(["fast", "research"])
        if default_role in {"fast", "research"}:
            self.role.setCurrentText(default_role)
        self.role.setFixedHeight(METRICS["control"])
        # Fit active label snugly so "fast" leaves no wide gap before the caret.
        self.role.currentTextChanged.connect(self._sync_role_width)
        self._sync_role_width()
        # Non-editable on purpose: an editable+readOnly LineEdit with NoFocus
        # was used to center the label, but on Windows it ate popup clicks so
        # the role pill looked stuck on "fast".
        self.role.setEditable(False)
        self.role.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.role.setCursor(Qt.CursorShape.PointingHandCursor)
        self.role.setToolTip(
            "Reply role for this message (fast / research). "
            "File and git work stays on fast. Auto-routing may still "
            "switch to research for a deep-dive; house → model shows "
            "what is hot in VRAM."
        )
        polish_combo_popup(self.role, compact=True)

        self.input = _ComposerLineEdit()
        self.input.setObjectName("ComposerInput")
        # Same copy _sync_composer_buttons() settles on, so the two agree. The
        # idle prompt is the centered VoidIdlePlaceholder label, not this.
        self.input.setPlaceholderText("message Arelis…")
        self.input.setAccessibleName("Message")
        self.input.setAccessibleDescription("message box")
        self.input.setFixedHeight(METRICS["control"])
        self.input.image_paste_requested.connect(self._paste_clipboard_image)
        self.input.textChanged.connect(self._on_composer_text)

        # Two independent latching controls, not one overloaded button.
        # Dictation is one person filling the composer and never sends on its
        # own; conversation is hands-free and sends when you stop talking.
        # Either can be on, never both.
        _btn = METRICS["control"]
        _icon = METRICS["icon"]
        self.clear_btn = QToolButton()
        self.clear_btn.setObjectName("ComposerClear")
        self.clear_btn.setIcon(window_close_icon(_icon))
        self.clear_btn.setIconSize(QSize(_icon, _icon))
        self.clear_btn.setFixedSize(_btn, _btn)
        self.clear_btn.setToolTip("clear the box")
        self.clear_btn.setAccessibleName("Clear")
        self.clear_btn.setAccessibleDescription("clear the box")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setAutoRaise(True)
        self.clear_btn.clicked.connect(self.input.clear)
        self.clear_btn.hide()

        self.attach_btn = QToolButton()
        self.attach_btn.setObjectName("AttachButton")
        self.attach_btn.setIcon(paperclip_icon(_icon))
        self.attach_btn.setIconSize(QSize(_icon, _icon))
        self.attach_btn.setFixedSize(_btn, _btn)
        self.attach_btn.setToolTip("Attach files (or drag onto the chat)")
        self.attach_btn.setAccessibleName("Attach")
        self.attach_btn.setAccessibleDescription("Attach files (or drag onto the chat)")
        self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach_btn.setAutoRaise(True)
        self.attach_btn.clicked.connect(self._pick_files)

        self.mic_btn = QToolButton()
        self.mic_btn.setObjectName("MicButton")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setIcon(microphone_icon(_icon))
        self.mic_btn.setIconSize(QSize(_icon, _icon))
        self.mic_btn.setFixedSize(_btn, _btn)
        self.mic_btn.setToolTip("dictate into the message box (Ctrl+M)")
        self.mic_btn.setAccessibleName("Dictate")
        self.mic_btn.setAccessibleDescription("dictate into the message box (Ctrl+M)")
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.setAutoRaise(True)

        self.conversation_btn = QToolButton()
        self.conversation_btn.setObjectName("ConversationButton")
        self.conversation_btn.setCheckable(True)
        self.conversation_btn.setIcon(conversation_icon(_icon))
        self._apply_talk_mark_size()
        self.conversation_btn.setToolTip("talk with Arelis (Ctrl+Shift+M) · say goodbye to stop")
        self.conversation_btn.setAccessibleName("Talk")
        self.conversation_btn.setAccessibleDescription(
            "talk with Arelis (Ctrl+Shift+M) · say goodbye to stop"
        )
        self.conversation_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.conversation_btn.setAutoRaise(True)

        self.stop_btn = QToolButton()
        self.stop_btn.setObjectName("StopButton")
        self.stop_btn.setText("stop")
        self.stop_btn.setFixedHeight(_btn)
        self.stop_btn.setMinimumWidth(52)
        self.stop_btn.setToolTip("stop current turn: Esc also stops once she has started answering")
        self.stop_btn.setAccessibleName("Stop")
        self.stop_btn.setAccessibleDescription("stop current turn: also the hung-turn unlock")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setAutoRaise(True)
        self.stop_btn.hide()

        self.send_btn = QToolButton()
        self.send_btn.setObjectName("SendButton")
        self.send_btn.setIcon(signal_flare_icon(_icon))
        self.send_btn.setIconSize(QSize(_icon, _icon))
        self.send_btn.setFixedSize(_btn, _btn)
        self.send_btn.setToolTip("send")
        self.send_btn.setAccessibleName("Send")
        self.send_btn.setAccessibleDescription("send")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setAutoRaise(True)

        row.addWidget(self.role)
        row.addWidget(self.input, stretch=1)
        row.addWidget(self.clear_btn)
        row.addWidget(self.attach_btn)
        row.addWidget(self.mic_btn)
        row.addWidget(self.conversation_btn)
        row.addWidget(self.stop_btn)
        row.addWidget(self.send_btn)
        layout.addWidget(composer)

        self._parked_orbit = OrbitCanvas(self, size=72, dim=0.42)
        self._parked_orbit.hide()

        self._drop_overlay = DropOverlay(self)
        self._drop_overlay.hide()

        self.notify_overlay = NotifyOverlay(self)
        self.notify_overlay.hide()

        self.send_btn.clicked.connect(self._submit)
        self.input.returnPressed.connect(self._submit)
        # The stop control is the only thing that cancels unconditionally. Esc
        # runs a ladder that stops short of killing an invisible turn.
        self.stop_btn.clicked.connect(self._stop)
        self.mic_btn.toggled.connect(self._on_mic_toggled)
        self.conversation_btn.toggled.connect(self._on_conversation_toggled)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self._escape)
        attach = QShortcut(QKeySequence("Ctrl+Shift+A"), self)
        attach.setContext(Qt.ShortcutContext.ApplicationShortcut)
        attach.activated.connect(self._pick_files)

        self._busy = False
        self._speaking = False
        self._turn_visible = False
        self._driving = False
        self._idle_mode = False
        self._pulse_phase = 0.0
        self._last_pulse_state: tuple[int | None, int | None, int | None] | None = None
        self._wake_acking = False
        self._wake_waiting = False
        self._listen_pulse = QTimer(self)
        self._listen_pulse.setInterval(50)
        self._listen_pulse.timeout.connect(self._tick_listen_pulse)
        self.set_voice_available(False, "")
        self._filament_desk = False
        self.set_idle_mode(True)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if active_theme() == "filament":
            return
        painter = QPainter(self)
        paint_corner_ticks(painter, self.rect(), inset=8, length=12)

    def contextMenuEvent(self, event) -> None:  # type: ignore[override]
        win = self.window()
        popup = getattr(win, "_popup_filament_menu", None)
        if callable(popup) and active_theme() == "filament":
            popup(event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if hasattr(self, "_parked_orbit"):
            self._place_parked_orbit()
        if self._prompt_is_idle():
            self._fit_idle_prompt()
        elif hasattr(self, "input"):
            self._apply_workbench_input_width()
        if hasattr(self, "_drop_overlay"):
            self._drop_overlay.setGeometry(self.rect())
        if hasattr(self, "notify_overlay"):
            self.notify_overlay.reposition()

    def sync_notify_gutter(self, top: int = 0) -> None:
        """Open air above the room plate so the live pill does not sit on it."""
        layout = self.layout()
        if layout is None:
            return
        want = int(top) if int(top) > _STAGE_MARGIN_TOP else _STAGE_MARGIN_TOP
        margins = layout.contentsMargins()
        if margins.top() == want:
            return
        layout.setContentsMargins(margins.left(), want, margins.right(), margins.bottom())
        layout.activate()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            event.acceptProposedAction()
            self._drop_overlay.setGeometry(self.rect())
            self._drop_overlay.raise_()
            self._drop_overlay.show()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self._drop_overlay.hide()
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        self._drop_overlay.hide()
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            event.ignore()
            return
        paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]
        self._stage_paths(paths)
        event.acceptProposedAction()

    def _overseer_hides_chat(self) -> bool:
        win = self.window()
        return bool(win is not None and getattr(win, "_overseer_chat_suspend", None))

    def _pick_files(self) -> None:
        if self._overseer_hides_chat():
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach files for Arelis",
            str(Path.home()),
        )
        if paths:
            self._stage_paths([Path(p) for p in paths])

    def _paste_clipboard_image(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        image = clipboard.image()
        if image is None or image.isNull():
            return
        data = _qimage_png_bytes(image)
        result = stage_image_bytes(data, existing_count=self.attach_bar.count())
        if result.errors:
            self.attach_errors.emit(list(result.errors))
        if result.ok:
            self.attach_bar.add_many([a.as_dict() for a in result.ok])
            self._place_parked_orbit()

    def _stage_paths(self, paths: list[Path]) -> None:
        if not paths:
            return
        dicts, errors = stage_attachment_dicts(paths, existing_count=self.attach_bar.count())
        if errors:
            self.attach_errors.emit(list(errors))
        if dicts:
            self.attach_bar.add_many(dicts)
            self._place_parked_orbit()

    def set_drive(self, driving: bool, status: str = "", *, brand: str = "") -> None:
        """Show the glass Drive strip while she is driving her Chrome or the desk."""
        self._driving = bool(driving)
        if brand:
            self.drive.set_brand(brand)
        if status:
            self.drive.set_status(status)
        self._sync_drive_face()

    def set_drive_status(self, status: str) -> None:
        self.drive.set_status(status)

    def set_drive_paused(self, paused: bool) -> None:
        self.drive.set_paused(paused)
        if paused or self._driving:
            self._sync_drive_face()

    def set_drive_your_turn(self, message: str) -> None:
        self._driving = True
        self.drive.set_your_turn(message)
        self._sync_drive_face()

    def _sync_drive_face(self) -> None:
        """Keep Stop / Pause on both sodium and the filament field while she drives."""
        if self._driving:
            self.drive.set_driving(True)
        else:
            self.drive.hide()
        self._place_parked_orbit()

    def set_busy(self, busy: bool) -> None:
        """Swap the composer between send and stop for the duration of a turn.

        The input stays editable while busy so the next message can be typed
        ahead; only submission is blocked, in _submit and here.
        """
        self._busy = busy
        self._turn_visible = False
        if busy:
            self._wake_waiting = False
        if hasattr(self, "_parked_orbit"):
            self._parked_orbit.set_thinking(busy)
        self._sync_composer_buttons()
        self.idle_conditions_changed.emit()
        if not busy:
            self.restore_composer_caret()

    def set_turn_visible(self, visible: bool) -> None:
        """The running turn has put something on screen (tokens or a tool line).

        Esc reads this. A turn holding its answer back until the tools are done
        paints nothing at all, and an SMS turn is exactly that: the operator saw
        a blank thread, pressed Esc to clear it, and killed the send before the
        Allow card existed.
        """
        self._turn_visible = bool(visible)

    def turn_visible(self) -> bool:
        return self._turn_visible

    def set_idle_mode(self, idle: bool) -> None:
        """Orbit empty face vs workbench. Does not change tools or Allow."""
        want = bool(idle)
        if self.graphicsEffect() is not None:
            self.setGraphicsEffect(None)
        if want == self._idle_mode:
            return
        self._idle_mode = want
        self.set_fill_alpha(0)
        self.set_pulse_rim(False)
        # In Filament the open chat tile holds the transcript and composer, and
        # the void is the main window's face. An empty thread with the tile open
        # (History "new") keeps the tile as _filament_mount_chat seats it.
        win = self.window() if getattr(self, "_filament_desk", False) else None
        tile_open = bool(getattr(win, "_filament_chat_open", False))
        face = want and not tile_open
        if face and not self.chat.has_messages:
            self.chat.view.hide()
            self.chat.empty.show()
            if hasattr(self.chat.empty, "set_animating"):
                self.chat.empty.set_animating(True)
        else:
            if hasattr(self.chat.empty, "set_animating"):
                self.chat.empty.set_animating(False)
            self.chat.empty.hide()
            if not self.chat._view_parked:
                self.chat.view.setVisible(self.chat.has_messages or not tile_open)
        self._place_composer(face)
        self._sync_parked_orbit(want)
        self._sync_composer_buttons()
        if getattr(self, "_filament_desk", False):
            win = self.window()
            chat_open = (
                bool(getattr(win, "_filament_chat_open", False)) if win is not None else False
            )
            self.apply_filament_desk(True, chat_open=chat_open)
        self.update()

    def apply_filament_desk(self, on: bool, *, chat_open: bool = False) -> None:
        """Field is the face. Composer and transcript live on the chat tile."""
        was = getattr(self, "_filament_desk", False)
        self._filament_desk = bool(on)
        self.chat.set_view_parked(bool(on) and not chat_open)
        if not on:
            self._apply_talk_mark_size()
            if was:
                self.chat.show()
                idle = self._idle_mode
                self._idle_mode = not idle
                self.set_idle_mode(idle)
            return
        self._sync_drive_face()
        self._hairline.hide()
        if chat_open:
            self.attach_bar.setVisible(self.attach_bar.count() > 0)
            return
        self.attach_bar.hide()
        self.chat.show()
        empty = getattr(self.chat, "empty", None)
        if empty is not None:
            empty.show()
            if hasattr(empty, "apply_theme_face"):
                empty.apply_theme_face()
        view = getattr(self.chat, "view", None)
        if view is not None:
            view.hide()
        self._composer.hide()
        self.role.hide()
        self.send_btn.hide()
        self.attach_btn.hide()
        self.mic_btn.hide()
        self.conversation_btn.show()
        self._apply_talk_mark_size()
        host = getattr(empty, "voice_host", None) if empty is not None else None
        if host is not None and self.conversation_btn.parent() is not host:
            row = getattr(self, "_composer_row", None)
            if row is not None:
                row.removeWidget(self.conversation_btn)
            self.conversation_btn.setParent(host)
            host.layout().addWidget(self.conversation_btn)
        if self._idle_mode:
            self._place_composer(True)
        self.input.hide()
        self.mic_btn.hide()
        self.conversation_btn.show()
        if host is not None:
            host.show()
        if empty is not None:
            empty._layout_idle()

    def _on_composer_text(self) -> None:
        if self._prompt_is_idle():
            self._fit_idle_prompt()
        else:
            self._fit_workbench_prompt()
        self._sync_composer_buttons()

    def _settle_prompt_box(self, *, floor: int, cap_lines: int, inner: int) -> None:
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

    def _fit_idle_prompt(self) -> None:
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

    def _placeholder_width(self) -> int:
        """The composer input's floor: its placeholder plus the text margins."""
        from arelis.i18n import tr

        fm = self.input.fontMetrics()
        return fm.horizontalAdvance(tr("message Arelis…")) + 2 * SPACE["gap"] + 8

    def _composer_reserved_width(self) -> int:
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

    def preferred_composer_min_width(self) -> int:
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

    def _apply_workbench_input_width(self) -> None:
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

    def _fit_workbench_prompt(self) -> None:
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

    def restore_composer_caret(self) -> None:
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

    def _place_composer(self, idle: bool) -> None:
        """Idle: the real editor sits under the orbit. Workbench: bottom row."""
        host = getattr(self.chat.empty, "prompt_host", None)
        focused = self.input.hasFocus()
        cursor = self.input.cursorPosition()
        moved = False
        self.input._idle = bool(idle)  # type: ignore[attr-defined]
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

    def _sync_parked_orbit(self, idle: bool) -> None:
        """Keep a small dim orbit in the corner once a thread exists."""
        from arelis.ui.theme import active_theme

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

    def _bottom_chrome_top(self) -> int:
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

    def _place_parked_orbit(self) -> None:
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

    def set_voice_available(self, available: bool, reason: str = "") -> None:
        """Show the voice controls only when they can actually do something.

        With voice off in config the buttons are hidden outright rather than
        greyed: an affordance for a feature that is switched off is noise. When
        voice is on but the hardware or a dependency is missing they stay
        visible and disabled, because then the user asked for this and is owed
        an explanation in the tooltip.
        """
        self._voice_available = available
        # Kept, rather than recomputed by whoever needs it next. set_idle_mode rebuilds the
        # composer and has to decide this again; deriving it there from _voice_available
        # alone dropped the "on but unusable" case and hid the tooltip that is the entire
        # point of it. An unplugged microphone made the controls vanish silently.
        self._voice_shown = show = available or bool(reason)
        for button in (self.mic_btn, self.conversation_btn):
            button.setVisible(show)
            button.setEnabled(available)
        empty = getattr(self.chat, "empty", None)
        voice_host = getattr(empty, "voice_host", None) if empty is not None else None
        if voice_host is not None and self._idle_mode:
            voice_host.setVisible(show)
        if not available:
            for button in (self.mic_btn, self.conversation_btn):
                button.blockSignals(True)
                button.setChecked(False)
                button.blockSignals(False)
            self._sync_listen_pulse()
            if reason:
                self.mic_btn.setToolTip(reason)
                self.conversation_btn.setToolTip(reason)
        else:
            self.mic_btn.setToolTip("dictate into the message box (Ctrl+M)")
            self.conversation_btn.setToolTip(
                "talk with Arelis (Ctrl+Shift+M) · say goodbye to stop"
            )

    def set_speaking(self, speaking: bool) -> None:
        """Track playback so Esc can cut her off even between turns."""
        self._speaking = speaking
        self._sync_composer_buttons()

    def confirm_open(self) -> bool:
        return bool(getattr(self.confirm, "_confirm_id", "") or "")

    def _sync_composer_buttons(self) -> None:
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
            from arelis.ui.theme import active_theme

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

    def _prompt_is_idle(self) -> bool:
        """True only while the editor itself is parked in the centered idle face."""
        idle_mode = bool(getattr(self, "_idle_mode", False))
        if hasattr(self, "input"):
            return bool(getattr(self.input, "_idle", idle_mode))
        return idle_mode

    def _sync_role_width(self, *_args) -> None:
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

    def _apply_talk_mark_size(self) -> None:
        mark, box = _talk_mark_px()
        self.conversation_btn.setIconSize(QSize(mark, mark))
        self.conversation_btn.setFixedSize(box, box)

    def refresh_theme_icons(self) -> None:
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

    def toggle_dictate(self) -> None:
        self.mic_btn.setChecked(not self.mic_btn.isChecked())

    def toggle_conversation(self) -> None:
        self.conversation_btn.setChecked(not self.conversation_btn.isChecked())

    def set_dictating(self, active: bool) -> None:
        self._set_toggle(self.mic_btn, active, microphone_icon(24, live=active))
        self._sync_listen_pulse()

    def set_conversing(self, active: bool) -> None:
        if not active:
            self._wake_waiting = False
        mark, _box = _talk_mark_px()
        self._set_toggle(self.conversation_btn, active, conversation_icon(mark, live=active))
        self._sync_listen_pulse()
        self._sync_composer_buttons()

    def ack_wake(self, *, waiting: bool = False) -> None:
        """Receipt that the doorbell rang: icon flares, copy says listening.

        *waiting* is a bare "Hey Arelis", no first question yet. Stay on
        listening copy after the flare so the two-arcs don't look idle while
        she is actually latched and waiting for the next sentence.
        """
        self._wake_acking = True
        self._wake_waiting = bool(waiting)
        self._pulse_phase = 0.0
        if not self.conversation_btn.isChecked():
            self.set_conversing(True)
        self.conversation_btn.setToolTip("listening")
        self._apply_listening_copy(True)
        self._sync_listen_pulse()
        self._tick_listen_pulse()
        QTimer.singleShot(2800 if waiting else 1200, self._end_wake_ack)

    def _end_wake_ack(self) -> None:
        self._wake_acking = False
        # Bare wake: keep the idle line on "listening" until they speak or hang up.
        self._apply_listening_copy(self._wake_waiting)
        if self.conversation_btn.isChecked():
            self.conversation_btn.setToolTip(
                "listening"
                if self._wake_waiting
                else ("talk with Arelis (Ctrl+Shift+M) · say goodbye to stop")
            )
        self._sync_listen_pulse()

    def _apply_listening_copy(self, listening: bool) -> None:
        empty = getattr(self.chat, "empty", None)
        if listening:
            if empty is not None and hasattr(empty, "set_voice_mode"):
                empty.set_voice_mode("ack")
            self._sync_composer_buttons()
            return
        if empty is not None and hasattr(empty, "set_voice_mode"):
            if self.conversation_btn.isChecked():
                empty.set_voice_mode("conversation")
            elif self.mic_btn.isChecked():
                empty.set_voice_mode("dictate")
            else:
                empty.set_voice_mode("off")
        self._sync_composer_buttons()

    def _set_toggle(self, button: QToolButton, active: bool, icon) -> None:
        button.blockSignals(True)
        button.setChecked(active)
        button.blockSignals(False)
        button.setIcon(icon)

    def _on_mic_toggled(self, checked: bool) -> None:
        if checked and self.conversation_btn.isChecked():
            self.conversation_btn.setChecked(False)
        self.mic_btn.setIcon(microphone_icon(24, live=checked))
        self._sync_listen_pulse()
        self.dictate_toggled.emit(checked)
        self.idle_conditions_changed.emit()

    def _on_conversation_toggled(self, checked: bool) -> None:
        if not checked:
            self._wake_waiting = False
        if checked and self.mic_btn.isChecked():
            self.mic_btn.setChecked(False)
        mark, _box = _talk_mark_px()
        self.conversation_btn.setIcon(conversation_icon(mark, live=checked))
        self._sync_listen_pulse()
        self.conversation_toggled.emit(checked)
        self._sync_composer_buttons()
        self.idle_conditions_changed.emit()

    def _sync_listen_pulse(self) -> None:
        live = self.mic_btn.isChecked() or self.conversation_btn.isChecked()
        if live and not self._listen_pulse.isActive():
            self._pulse_phase = 0.0
            self._last_pulse_state = None
            self._listen_pulse.start()
        elif not live and self._listen_pulse.isActive():
            self._listen_pulse.stop()
            self._last_pulse_state = None
            self._hairline.rest()

    def _tick_listen_pulse(self) -> None:
        mic_on = self.mic_btn.isChecked()
        conv_on = self.conversation_btn.isChecked()
        if not (mic_on or conv_on):
            self._listen_pulse.stop()
            self._last_pulse_state = None
            return
        if not self.isVisible():
            return
        win = self.window()
        if win is not None and win.isMinimized():
            return
        self._pulse_phase += 0.22 if self._wake_acking else 0.14
        if self._wake_acking:
            amp = 1.35 + 0.45 * (0.5 + 0.5 * math.sin(self._pulse_phase * 1.6))
            glow = 110
        else:
            amp = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(self._pulse_phase))
            glow = int(26 + 40 * (amp - 0.55) / 0.45)
        mic_glow = int(34 * max(0.35, min(1.35, amp))) if mic_on else None
        conv_glow = int(34 * max(0.35, min(1.85, amp))) if conv_on else None
        prev = self._last_pulse_state or (None, None, None)
        if mic_glow is not None and mic_glow != prev[0]:
            self.mic_btn.setIcon(microphone_icon(24, live=True, pulse=amp))
        if conv_glow is not None and conv_glow != prev[1]:
            mark, _box = _talk_mark_px()
            self.conversation_btn.setIcon(conversation_icon(mark, live=True, pulse=amp))
        if glow != prev[2]:
            self._hairline.set_glow(glow)
        self._last_pulse_state = (mic_glow, conv_glow, glow)

    def insert_dictation(self, text: str) -> None:
        """Append transcribed speech to the composer without sending it.

        Dictation exists so a half-formed idea can be talked out and then
        edited. Sending it would defeat the point, so the text lands in the box
        and the cursor goes to the end of it.
        """
        text = text.strip()
        if not text:
            return
        if self._overseer_hides_chat():
            return
        existing = self.input.text().strip()
        self.input.setText(f"{existing} {text}".strip() if existing else text)
        self.input.setCursorPosition(len(self.input.text()))
        focus_if_allowed(self.input)

    def _on_suggestion(self, text: str) -> None:
        """Put an opening suggestion in the composer. Never send it.

        A first-run hint that fired a turn on one click would be the app taking
        an action nobody asked for, and the first thing it taught would be that
        clicking is dangerous. Filling the box teaches the opposite: this is
        yours to edit, and Enter is still your key.
        """
        text = (text or "").strip()
        if not text:
            return
        self.input.setText(text)
        self.input.setCursorPosition(len(text))
        focus_if_allowed(self.input)

    def ask_confirm(
        self,
        confirm_id: str,
        tool: str,
        summary: str,
        *,
        detail: str = "",
        note: str = "",
        batch_ok: bool = True,
        persist_ok: bool = False,
        persist_label: str = "",
        headline: str = "",
    ) -> None:
        from arelis.ui.theme import active_theme

        # Filament used to arm() and hide the card, so only "waiting for you..."
        # showed and Allow, Deny, and the download size never appeared. The card
        # must render in every theme. Open the chat tile so it is on screen.
        if active_theme() == "filament":
            win = self.window()
            opener = getattr(win, "_filament_set_chat_open", None)
            if callable(opener):
                opener(True)
        self.confirm.ask(
            confirm_id,
            tool,
            summary,
            detail=detail,
            note=note,
            batch_ok=batch_ok,
            persist_ok=persist_ok,
            persist_label=persist_label,
            headline=headline,
        )
        self._sync_composer_buttons()
        self.idle_conditions_changed.emit()
        self._place_parked_orbit()

    def dismiss_confirm(self) -> None:
        """Hide a pending confirm without answering it.

        Used when the turn ends by another route (stop, error, completion). The
        orchestrator has already resolved the waiting future by then, so leaving
        the card visible would offer a choice that no longer has an effect.
        """
        self.confirm.dismiss()
        self._sync_composer_buttons()
        self.idle_conditions_changed.emit()
        self._place_parked_orbit()
        self.restore_composer_caret()

    def _on_confirm_decided(self, confirm_id: str, decision: str, allow_turn: bool) -> None:
        self._sync_composer_buttons()
        self.confirm_decided.emit(confirm_id, decision, allow_turn)
        self.restore_composer_caret()
        self._place_parked_orbit()

    def _submit(self) -> None:
        # Enter on an open card: empty or yes-list = allow; no-list = deny;
        # stop cancels the turn, same as the stop control.
        if self.confirm_open():
            typed = self.input.text().strip()
            decision = classify_confirm_utterance(typed)
            if decision == "stop":
                self.input.clear()
                self.stop_requested.emit()
                return
            if decision == "skip":
                self.input.clear()
                self.confirm._skip()
                return
            if decision == "allow_turn":
                self.input.clear()
                if self.confirm.allow_turn.isVisible():
                    self.confirm.allow_turn.setChecked(True)
                self.confirm._allow()
                return
            if typed and decision is None:
                # They started a message — do not treat it as allow.
                return
            self.input.clear()
            self.confirm._allow()
            return
        if self._busy:
            return
        text = self.input.text().strip()
        attachments = self.attach_bar.attachments()
        if not text and not attachments:
            return
        role = self.role.currentText()
        self.input.clear()
        self.attach_bar.clear()
        self._place_parked_orbit()
        self.submitted.emit(text, role, attachments)

    def _stop(self) -> None:
        """The stop control. Cancels whatever is running, no ladder."""
        if self._busy or self._speaking:
            self.stop_requested.emit()

    def _escape(self) -> None:
        # Sodium: Esc leaves F11 before it touches a turn. Filament has no
        # fullscreen — F11 would have followed the HWND onto the left desk.
        win = self.window()
        if win is not None and win.isFullScreen():
            from arelis.ui.theme import active_theme

            win.showNormal()
            if active_theme() == "filament":
                place = getattr(win, "_filament_place_entity", None)
                if callable(place):
                    place()
                    return
            sync = getattr(win, "_sync_chrome_state", None)
            if callable(sync):
                sync()
            return
        # Esc is one ladder: fullscreen → deny the card → collapse pill → cut
        # speech / stop a visible turn → clear the composer → back to the orbit.
        # Deny is this step only — mid-turn allow still means Esc = deny.
        if self.confirm_open():
            self.confirm._skip()
            return
        overlay = getattr(self, "notify_overlay", None)
        if overlay is not None and overlay.expanded:
            overlay.collapse()
            return
        if self._busy and not self._turn_visible and not self._speaking:
            # Nothing on screen to stop. The orbit advertises "esc to clear",
            # and clearing is not cancelling: this is where a spoken SMS turn
            # died before its Allow card. The stop control still cancels.
            self.stop_declined.emit()
            return
        if self._busy or self._speaking:
            self.stop_requested.emit()
            return
        if self.input.text():
            self.input.clear()
            return
        idle_fn = getattr(win, "_return_to_idle", None)
        if callable(idle_fn):
            idle_fn()

    def focus_input(self) -> None:
        """Cursor goes to the composer after the window settles.

        Ctrl+F and Ctrl+Shift+F can land in that same moment. A text field
        that already has the cursor keeps it.
        """
        focus = QApplication.focusWidget()
        if focus is not None and focus is not self.input and focus.inherits("QLineEdit"):
            return
        focus_if_allowed(self.input)


def _qimage_png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data = bytes(buffer.data())
    buffer.close()
    return data
