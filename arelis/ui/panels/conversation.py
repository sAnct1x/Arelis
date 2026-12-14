from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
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
from arelis.ui.panels.conversation_composer import (
    _STAGE_MARGIN_TOP,
    _ComposerLineEdit,
    _ConversationComposerMixin,
    _qimage_png_bytes,
    _talk_mark_px,
)
from arelis.ui.panels.conversation_voice import _ConversationVoiceMixin
from arelis.ui.panels.drive import DriveStrip
from arelis.ui.stage import paint_corner_ticks
from arelis.ui.theme import METRICS, SPACE, active_theme, polish_combo_popup, space_box
from arelis.ui.void_idle import OrbitCanvas

__all__ = [
    "_STAGE_MARGIN_TOP",
    "ConversationStage",
    "_ComposerLineEdit",
    "_qimage_png_bytes",
    "_talk_mark_px",
]


class ConversationStage(_ConversationComposerMixin, _ConversationVoiceMixin, GlassFrame):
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
        self.input.files_paste_requested.connect(self._stage_pasted_paths)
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

    def _stage_pasted_paths(self, paths: list[str]) -> None:
        self._stage_paths([Path(p) for p in paths if str(p).strip()])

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

    def confirm_open(self) -> bool:
        return bool(getattr(self.confirm, "_confirm_id", "") or "")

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
