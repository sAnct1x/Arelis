"""Voice dictation, conversation toggle, wake ack, and hairline pulse."""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QToolButton

from arelis.ui.foreground import focus_if_allowed
from arelis.ui.icons import conversation_icon, microphone_icon
from arelis.ui.panels.conversation_composer import _talk_mark_px


class _ConversationVoiceMixin:
    """Dictate/talk latches, wake-word flare, and dictation insertion."""

    _last_pulse_state: tuple[int | None, int | None, int | None] | None

    def set_voice_available(self: Any, available: bool, reason: str = "") -> None:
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

    def set_speaking(self: Any, speaking: bool) -> None:
        """Track playback so Esc can cut her off even between turns."""
        self._speaking = speaking
        self._sync_composer_buttons()

    def toggle_dictate(self: Any) -> None:
        self.mic_btn.setChecked(not self.mic_btn.isChecked())

    def toggle_conversation(self: Any) -> None:
        self.conversation_btn.setChecked(not self.conversation_btn.isChecked())

    def set_dictating(self: Any, active: bool) -> None:
        self._set_toggle(self.mic_btn, active, microphone_icon(24, live=active))
        self._sync_listen_pulse()

    def set_conversing(self: Any, active: bool) -> None:
        if not active:
            self._wake_waiting = False
        mark, _box = _talk_mark_px()
        self._set_toggle(self.conversation_btn, active, conversation_icon(mark, live=active))
        self._sync_listen_pulse()
        self._sync_composer_buttons()

    def ack_wake(self: Any, *, waiting: bool = False) -> None:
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

    def _end_wake_ack(self: Any) -> None:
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

    def _apply_listening_copy(self: Any, listening: bool) -> None:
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

    def _set_toggle(self: Any, button: QToolButton, active: bool, icon) -> None:
        button.blockSignals(True)
        button.setChecked(active)
        button.blockSignals(False)
        button.setIcon(icon)

    def _on_mic_toggled(self: Any, checked: bool) -> None:
        if checked and self.conversation_btn.isChecked():
            self.conversation_btn.setChecked(False)
        self.mic_btn.setIcon(microphone_icon(24, live=checked))
        self._sync_listen_pulse()
        self.dictate_toggled.emit(checked)
        self.idle_conditions_changed.emit()

    def _on_conversation_toggled(self: Any, checked: bool) -> None:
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

    def _sync_listen_pulse(self: Any) -> None:
        live = self.mic_btn.isChecked() or self.conversation_btn.isChecked()
        if live and not self._listen_pulse.isActive():
            self._pulse_phase = 0.0
            self._last_pulse_state = None
            self._listen_pulse.start()
        elif not live and self._listen_pulse.isActive():
            self._listen_pulse.stop()
            self._last_pulse_state = None
            self._hairline.rest()

    def _tick_listen_pulse(self: Any) -> None:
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

    def insert_dictation(self: Any, text: str) -> None:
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
