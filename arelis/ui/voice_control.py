"""Voice modes as a state machine on the Qt thread.

Three modes share one microphone:

- Wake (idle): always listening for "Hey Arelis". Clips are transcribed but not
  sent until the wake phrase matches; the window then enters conversation.
- Dictation: manual. Mic stays open through pauses; text accumulates in the
  composer; nothing is sent.
- Conversation: hands-free. Stop talking and she sends, answers, speaks, and
  listens again. Talking over her cuts her off.

This object never touches the bus or the widgets. It emits utterances and asks
questions; the window does the plumbing.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from arelis.ui import voice_control_modes as _modes
from arelis.ui import voice_control_speech as _speech
from arelis.ui.audio import MicRecorder, current_output_labels
from arelis.ui.voice_control_config import (
    _AWAITING_TURN_TIMEOUT_MS,
    _BARGE_JOIN_MAX_VOICED_MS,
    _BARGE_JOIN_MS,
    _MIN_UTTERANCE_S,
    _MIN_WAKE_UTTERANCE_S,
    _OUTPUT_LABEL_CACHE_S,
    CONVERSATION,
    DEFAULT_END_SILENCE_MS,
    DICTATE,
    OFF,
    WAKE,
    apply_smart_turn_loaded,
    barge_in_is_armed,
    build_debug_state,
    parse_voice_controller_config,
    resolve_output_labels,
)
from arelis.voice.telemetry import VoiceTrace, trace_enabled
from arelis.voice.vad import EnergyUtteranceDetector, make_utterance_detector

__all__ = [
    "CONVERSATION",
    "DEFAULT_END_SILENCE_MS",
    "DICTATE",
    "OFF",
    "WAKE",
    "_AWAITING_TURN_TIMEOUT_MS",
    "_BARGE_JOIN_MAX_VOICED_MS",
    "_BARGE_JOIN_MS",
    "_MIN_UTTERANCE_S",
    "_MIN_WAKE_UTTERANCE_S",
    "_OUTPUT_LABEL_CACHE_S",
    "MicRecorder",
    "VoiceController",
    "current_output_labels",
    "make_utterance_detector",
]

log = logging.getLogger(__name__)


class VoiceController(QObject):
    """Owns the microphone and decides what each recorded utterance is for."""

    # pcm, sample_rate, channels, deliver
    # ("turn", "dictate", "wake", "control", or "follow")
    utterance = Signal(bytes, int, int, str)
    # Mid-utterance snapshot for provisional STT (conversation only).
    provisional = Signal(bytes, int, int)
    status = Signal(str)
    failed = Signal(str)
    mode_changed = Signal(str)
    # True while the user is being listened to, for the level indicator.
    listening_changed = Signal(bool)
    barge_in = Signal()
    live_started = Signal()
    live_pcm = Signal(bytes, int, int)
    _smart_turn_loaded = Signal(object)
    _smart_turn_done = Signal(int, object)

    def __init__(self, config: dict[str, Any], parent: QObject | None = None) -> None:
        super().__init__(parent)
        cfg = parse_voice_controller_config(config)
        self._wake_enabled = cfg.wake_enabled
        self._barge_in_mode = cfg.barge_in_mode
        self._output_device_hint = cfg.output_device_hint
        # Tests inject a (description, id) pair so CI does not depend on
        # the machine's real output device.
        self._output_labels_override: tuple[str, str] | None = None
        self._barge_in_as_turn = cfg.barge_in_as_turn
        self._barge_join_ms = cfg.barge_join_ms
        self._smart_turn_on = cfg.smart_turn_on
        self._smart_turn_path = cfg.smart_turn_path
        self._smart_turn_threshold = cfg.smart_turn_threshold
        self._smart_turn_download = cfg.smart_turn_download
        self._smart_turn: Any = None
        self._smart_turn_gen = 0
        self._smart_turn_inflight = False
        self._smart_turn_pool_box: list[ThreadPoolExecutor | None] = [None]
        self._smart_turn_loaded.connect(
            self._on_smart_turn_loaded, Qt.ConnectionType.QueuedConnection
        )
        self._smart_turn_done.connect(
            self._on_smart_turn_done, Qt.ConnectionType.QueuedConnection
        )
        pool_box = self._smart_turn_pool_box
        self.destroyed.connect(
            lambda *_a, box=pool_box: box[0].shutdown(wait=False) if box[0] is not None else None
        )
        self._expect_smart_turn = cfg.expect_smart_turn
        if self._smart_turn_on:
            def _load_smart_turn_bg() -> None:
                from arelis.voice.smart_turn import load_smart_turn

                analyzer = load_smart_turn(
                    self._smart_turn_path or None,
                    allow_download=self._smart_turn_download,
                    threshold=self._smart_turn_threshold,
                )
                try:
                    self._smart_turn_loaded.emit(analyzer)
                except RuntimeError:
                    pass

            threading.Thread(
                target=_load_smart_turn_bg,
                name="arelis-smart-turn-load",
                daemon=True,
            ).start()

        self._end_silence_ms = cfg.end_silence_ms
        self._speculate_preflight = cfg.speculate_preflight
        self._vad_backend = cfg.vad_backend
        self._vad_threshold = cfg.vad_threshold
        self._vad_end_threshold = cfg.vad_end_threshold
        self._vad_onset_ms = cfg.vad_onset_ms
        self._silero_model_path = cfg.silero_model_path
        self._vad_allow_download = cfg.vad_allow_download
        self._wake_threshold = cfg.wake_threshold
        self._wake_model_path = cfg.wake_model_path
        self._wake_cooldown_ms = cfg.wake_cooldown_ms
        self._wake_engine = cfg.wake_engine
        self._openwake: Any = None
        self._detector_defaults = cfg.detector_defaults
        self._wake_detector_defaults = cfg.wake_detector_defaults

        self.trace = VoiceTrace(trace_enabled(config))
        self.recorder = MicRecorder(
            sample_rate=cfg.sample_rate,
            device_hint=cfg.input_device_hint,
            parent=self,
        )
        self.recorder.frames.connect(self._on_frames)
        self.recorder.failed.connect(self.failed)

        self._mode = OFF
        self._detector: Any = EnergyUtteranceDetector()
        self._ensure_openwake()
        self._vad_fallback_announced = False
        # The inputs that decide whether conversation mode is listening.
        # All are reported by the window; none is inferred here.
        self._turn_busy = False
        self._speaking = False
        self._awaiting_turn = False
        # This clip began while a turn was awaiting or busy and she was quiet.
        self._held_onset = False
        self._confirm_pending = False
        # One-shot: the clip that cut her off is TTS+mic soup. Trash it.
        self._discard_barge_clip = False
        self._barge_join_pending = False
        self._barge_join_held = False
        # Derived from the gates above. Cached only so the transition can be
        # detected and the signal emitted once per change.
        self._listening = False
        # Hard stop (failure / teardown): do not auto-resume wake listen.
        self._wake_suspended = False
        self._mic_retries = 0
        self._wake_retries = 0

        self._turn_watchdog = QTimer(self)
        self._turn_watchdog.setSingleShot(True)
        self._turn_watchdog.timeout.connect(self._on_turn_watchdog)
        # One mid-utterance peek for provisional weather/SMS intent (Phase E).
        self._speculate_timer = QTimer(self)
        self._speculate_timer.setSingleShot(True)
        self._speculate_timer.timeout.connect(self._on_speculate_tick)
        self._speculate_armed = False
        self._live_feeding = False
        self._output_labels_cache: tuple[float, tuple[str, str]] | None = None

    def _on_smart_turn_loaded(self, analyzer: object) -> None:
        apply_smart_turn_loaded(self, analyzer)

    def _cancel_smart_turn(self) -> None:
        self._smart_turn_gen += 1
        self._smart_turn_inflight = False

    # ------------------------------------------------------------- readiness

    def problem(self) -> str | None:
        return self.recorder.problem()

    def available(self) -> bool:
        return self.recorder.problem() is None

    def device_name(self) -> str:
        return self.recorder.device_name()

    def set_input_device(self, hint: str) -> None:
        """Change mic device without tearing down voice modes."""
        self.recorder.set_device_hint(hint or "")

    def set_output_device(self, hint: str) -> None:
        """Follow the same output hint SpeechPlayer uses for playback."""
        self._output_device_hint = hint or ""
        self._output_labels_cache = None

    def _resolve_output_labels(self) -> tuple[str, str]:
        return resolve_output_labels(self)

    def _barge_in_is_armed(self) -> bool:
        return barge_in_is_armed(self)

    def mode(self) -> str:
        return self._mode

    def listening(self) -> bool:
        return self._listening

    def debug_state(self) -> dict[str, Any]:
        return build_debug_state(self)

    # ------------------------------------------------------------ mode entry

    def start_wake(self) -> None:
        _modes.start_wake(self)

    def set_dictate(self, on: bool) -> None:
        _modes.set_dictate(self, on)

    def set_conversation(self, on: bool) -> None:
        _modes.set_conversation(self, on)

    def discard_wake_tail(self) -> None:
        _modes.discard_wake_tail(self)

    def stop_all(self) -> None:
        _modes.stop_all(self)

    def resume_wake(self) -> None:
        _modes.resume_wake(self)

    def _enter(self, mode: str) -> None:
        _modes.enter_mode(self, mode)

    def _announce_mode(self, mode: str) -> None:
        _modes.announce_mode(self, mode)

    def _leave(self, *, flush: bool, resume_wake: bool, announce_off: bool = False) -> None:
        _modes.leave_mode(
            self, flush=flush, resume_wake=resume_wake, announce_off=announce_off
        )

    def _apply_detector_for_mode(self) -> None:
        _modes.apply_detector_for_mode(self)

    def _ensure_openwake(self) -> None:
        _modes.ensure_openwake(self)

    def _open_mic(self) -> bool:
        return _modes.open_mic(self)

    # --------------------------------------------------------- turn feedback

    def notify_turn_started(self) -> None:
        """A USER_MESSAGE was published, so a turn now exists."""
        self._turn_busy = True
        self._clear_awaiting()
        self.trace.record("turn_started", **self.debug_state())
        self._sync_listening()

    def notify_turn_finished(self) -> None:
        """The turn produced its terminal event."""
        self._turn_busy = False
        self._clear_awaiting()
        # He may still be mid-sentence. Keep the onset flag until that clip
        # ends, or the tail is thrown out as her echo.
        if not getattr(self._detector, "speaking", False):
            self._held_onset = False
        self.trace.record("turn_finished", **self.debug_state())
        self._sync_listening()

    def notify_utterance_dropped(self) -> None:
        """An utterance was handed off but never became a turn."""
        if self._mode != CONVERSATION:
            return
        self._clear_awaiting()
        self.trace.record_always("utterance_dropped", **self.debug_state())
        self._sync_listening()

    def notify_speaking(self, speaking: bool) -> None:
        """Whether a spoken reply is in flight."""
        if speaking == self._speaking:
            return
        self._speaking = speaking
        self.trace.record("speaking", **self.debug_state())
        self._sync_listening()

    def notify_confirm_pending(self, pending: bool) -> None:
        """A confirm card is open (tool write, send, or auto-reply draft)."""
        pending = bool(pending)
        if pending == self._confirm_pending:
            return
        self._confirm_pending = pending
        self.trace.record("confirm_pending", **self.debug_state())
        self._sync_listening(announce=not pending)
        if pending and self._mode == CONVERSATION:
            self.status.emit("Waiting for your confirmation.")

    # ------------------------------------------------------------- listening

    def _wants_listening(self) -> bool:
        return _modes.wants_listening(self)

    def _sync_listening(self, *, announce: bool = True) -> None:
        _modes.sync_listening(self, announce=announce)

    def _retry_conversation_mic(self) -> None:
        _modes.retry_conversation_mic(self)

    def _resume_capture(self) -> bool:
        return _modes.resume_capture(self)

    def _clear_awaiting(self) -> None:
        _modes.clear_awaiting(self)

    def _on_turn_watchdog(self) -> None:
        _modes.on_turn_watchdog(self)

    # ---------------------------------------------------------- audio blocks

    def _on_frames(self, block: bytes) -> None:
        _speech.on_frames(self, block)

    def _clear_barge_clip(self) -> None:
        _speech.clear_barge_clip(self)

    def _on_speech_started(self) -> None:
        _speech.on_speech_started(self)

    def _on_speculate_tick(self) -> None:
        _speech.on_speculate_tick(self)

    def _on_speech_ended(self, *, timed_out: bool) -> None:
        _speech.on_speech_ended(self, timed_out=timed_out)

    def _finalize_speech_ended(self, *, timed_out: bool) -> None:
        _speech.finalize_speech_ended(self, timed_out=timed_out)

    def _should_hold_barge_join(self, *, timed_out: bool) -> bool:
        return _speech.should_hold_barge_join(self, timed_out=timed_out)

    def _should_hold_for_smart_turn(self, *, timed_out: bool) -> bool:
        return _speech.should_hold_for_smart_turn(self, timed_out=timed_out)

    def _on_smart_turn_done(self, gen: int, payload: object) -> None:
        _speech.on_smart_turn_done(self, gen, payload)

    def _emit_turn(self, pcm: bytes) -> None:
        _speech.emit_turn(self, pcm)

    def _emit_utterance(self, pcm: bytes, mode: str) -> None:
        _speech.emit_utterance(self, pcm, mode)

    def _emit_held(self, pcm: bytes) -> None:
        _speech.emit_held(self, pcm)

    def _emit_control(self, pcm: bytes) -> None:
        _speech.emit_control(self, pcm)

    def _too_short(self, pcm: bytes, minimum: float) -> bool:
        return _speech.too_short(self, pcm, minimum)

    def _seconds(self, pcm: bytes) -> float:
        return _speech.pcm_seconds(self, pcm)
