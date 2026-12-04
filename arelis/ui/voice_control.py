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

Listening is derived, not latched. Conversation mode is deaf while any of four
things is true -- a turn is running, an utterance is waiting to become one, a
spoken reply is in flight, or a confirm card is waiting on the user -- and
listening again is simply the moment all four go false. An earlier version kept
a separate "resume when she is done" flag, which is the same fact stored twice,
and the two disagreed constantly: the flag was consumed when the turn ended,
roughly a second before Piper produced the first clip, so the microphone
reopened while she was still about to talk. Her own voice then came back through
the speakers as the next question. Deriving the answer from the inputs makes
that state unrepresentable.

The microphone is not closed while she talks, because barge-in needs to hear the
user interrupt. Talking over her cuts playback. On a headset that clip is the
next turn. Speakers with barge_in_as_turn false keep the old path: the mixed
clip is deliver "control" so stop / allow / deny still land and soup does not
start a question. Barge-in itself defaults to headset mode: playback VAD is
armed only when the current output looks like a headset or headphones. On
speakers, or any unknown output, her own voice is ignored and she keeps
talking; the Stop button and wake still work. always is today's behaviour
on any device. off disables playback interrupts entirely.

A clip that starts while she is speaking stays on that path: echo, or control,
or a barge-in turn. A clip that starts while a turn is awaiting or busy and
she is quiet is deliver "follow". The orchestrator folds it into the open
call when the model has not started answering, and otherwise runs it as the
next turn. Control words are decided after transcription, the same as any
other clip.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from arelis.ui.audio import MicRecorder, current_output_labels
from arelis.voice.barge_in import barge_in_armed, parse_barge_in_mode
from arelis.voice.pcm import duration_seconds, trim_trailing_silence
from arelis.voice.telemetry import VoiceTrace, trace_enabled
from arelis.voice.vad import (
    ENDED,
    STARTED,
    TIMEOUT,
    DetectorConfig,
    EnergyUtteranceDetector,
    SileroUtteranceDetector,
    make_utterance_detector,
)

log = logging.getLogger(__name__)

OFF = "off"
WAKE = "wake"
DICTATE = "dictate"
CONVERSATION = "conversation"

# Shorter than this and it was a click on the button, a cough, or a bump on the
# desk. Sending it costs a model turn and produces "you" or "thank you", which
# is what Whisper hallucinates from a fraction of a second of noise.
_MIN_UTTERANCE_S = 0.3
# "Hey Arelis" said quickly is ~0.4s after trailing-silence trim. 0.55
# was dropping real wakes with no log line. Floor matches conversation.
_MIN_WAKE_UTTERANCE_S = 0.35
# After barge-in, the first short pause must not end the clip. The official
# 2026-11-09 interrupt ("Stop. What's two plus two?") had 1.16 s of silence
# after "Stop.", Smart Turn was skipped on the barge clip, and 450 ms of
# silence split the ask. "Stop." was then consumed as a control word.
_BARGE_JOIN_MS = 1500
# Only hold for barge_join_ms when the pre-pause interrupt was brief ("Stop." /
# "Wait."); full-sentence barge-ins skip the 1.5 s wait and end normally.
_BARGE_JOIN_MAX_VOICED_MS = 1200
_OUTPUT_LABEL_CACHE_S = 2.0
# Hard ceiling on trailing silence after real speech. Smart Turn may hold a
# mid-thought pause only up to this, and when Smart Turn is off the silence
# windows floor here. 1400 ms is in the 1200-1500 ms band: after Silero's
# 450-550 ms pause there is still about 850-950 ms to resume, the worst-case
# wait drops by 1.1 s versus the old 2500 ms cap, and the setting stays
# distinct from barge_join_ms (1500).
DEFAULT_END_SILENCE_MS = 1400

# An utterance is handed to the window and the window is expected to report back
# whether it became a turn. Everything in that path is bounded -- a Whisper run,
# possibly queued behind one other -- but a lost callback used to leave
# conversation mode deaf for the rest of the session with no way out but
# toggling it off and on. Generous enough that a cold model load does not trip
# it, short enough that the user has not given up by the time it recovers.
_AWAITING_TURN_TIMEOUT_MS = 30000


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
        voice = config.get("voice", {})
        conversation = voice.get("conversation", {})
        wake_cfg = voice.get("wake") or {}
        self._wake_enabled = bool(wake_cfg.get("enabled", True))
        # headset | always | off. Default headset: arm playback interrupts
        # only when the output is a headset. Legacy true/false map to
        # always/off so an existing config.local.yaml keeps its meaning.
        self._barge_in_mode = parse_barge_in_mode(conversation.get("barge_in", "headset"))
        self._output_device_hint = str(voice.get("output_device") or "")
        # Tests inject a (description, id) pair so CI does not depend on
        # the machine's real output device.
        self._output_labels_override: tuple[str, str] | None = None
        # Headset default: talking over her is the next turn, not soup-as-control.
        # Speakers set barge_in_as_turn false (or barge_in off) to keep the old clip.
        self._barge_in_as_turn = bool(conversation.get("barge_in_as_turn", True))
        self._barge_join_ms = max(0, int(conversation.get("barge_join_ms", _BARGE_JOIN_MS)))
        smart_cfg = conversation.get("smart_turn")
        if isinstance(smart_cfg, dict):
            self._smart_turn_on = bool(smart_cfg.get("enabled", True))
            self._smart_turn_path = str(smart_cfg.get("model_path") or "").strip()
            self._smart_turn_threshold = float(smart_cfg.get("threshold", 0.5))
            self._smart_turn_download = bool(smart_cfg.get("allow_download", True))
        elif smart_cfg is False:
            self._smart_turn_on = False
            self._smart_turn_path = ""
            self._smart_turn_threshold = 0.5
            self._smart_turn_download = False
        else:
            # Key omitted: use a local file if present, never download.
            # Production yaml sets conversation.smart_turn.allow_download.
            self._smart_turn_on = True
            self._smart_turn_path = ""
            self._smart_turn_threshold = 0.5
            self._smart_turn_download = False
        self._smart_turn = None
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
        from arelis.voice.smart_turn import _DEFAULT_MODEL as _DEFAULT_SMART_TURN_MODEL

        smart_model_path = (
            Path(self._smart_turn_path)
            if self._smart_turn_path
            else _DEFAULT_SMART_TURN_MODEL
        )
        self._expect_smart_turn = bool(
            self._smart_turn_on
            and (self._smart_turn_download or smart_model_path.is_file())
        )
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
        # Smart Turn asks after a short pause. Without it, keep the longer
        # adaptive windows so last words are not chopped. Yaml may list the
        # Smart Turn windows (280 ms); floor those when the ONNX is missing.
        default_silence = 600 if self._expect_smart_turn else 900
        default_short = 500 if self._expect_smart_turn else 550
        silence_ms = int(conversation.get("silence_ms", default_silence))
        short_silence_ms = int(conversation.get("short_silence_ms", default_short))
        # Trailing silence after real speech that ends a conversation turn.
        # Slow talkers pause mid-thought, so this is a ceiling that Smart Turn
        # cannot keep the turn open past, and the floor when Smart Turn is off.
        # 1400 ms is in the 1200-1500 ms band: after Silero's 450-550 ms pause
        # there is still about 850-950 ms to resume, the worst-case wait drops
        # by 1.1 s versus 2500 ms, and the knob stays distinct from
        # barge_join_ms (1500).
        self._end_silence_ms = max(
            0, int(conversation.get("end_silence_ms", DEFAULT_END_SILENCE_MS))
        )
        if not self._expect_smart_turn:
            silence_ms = max(silence_ms, 900, self._end_silence_ms)
            short_silence_ms = max(short_silence_ms, 550, self._end_silence_ms)
        else:
            silence_ms = max(silence_ms, 550)
            short_silence_ms = max(short_silence_ms, 450)
            if self._end_silence_ms > 0:
                silence_ms = min(silence_ms, self._end_silence_ms)
                short_silence_ms = min(short_silence_ms, self._end_silence_ms)
        agent = config.get("agent") or {}
        self._speculate_preflight = bool(agent.get("voice_speculate_preflight", True))
        vad_cfg = voice.get("vad") or {}
        self._vad_backend = str(vad_cfg.get("backend") or "silero").strip().lower()
        self._vad_threshold = float(vad_cfg.get("threshold", 0.5))
        self._vad_end_threshold = float(vad_cfg.get("end_threshold", 0.0) or 0.0)
        self._vad_onset_ms = int(vad_cfg.get("onset_ms", 160))
        self._silero_model_path = str(vad_cfg.get("model_path") or "").strip()
        self._vad_allow_download = bool(vad_cfg.get("allow_download", True))
        # openWakeWord idle engine (M2). whisper = legacy energy+STT wake clips.
        # auto → openwakeword when models/wake/hey_arelis.onnx exists.
        raw_engine = str(wake_cfg.get("engine") or "auto").strip().lower()
        self._wake_threshold = float(wake_cfg.get("threshold", 0.5))
        self._wake_model_path = str(wake_cfg.get("model_path") or "").strip()
        self._wake_cooldown_ms = int(wake_cfg.get("cooldown_ms", 1500))
        self._openwake = None
        if raw_engine == "auto":
            from arelis.voice.openwake import openwake_available

            self._wake_engine = (
                "openwakeword"
                if openwake_available(self._wake_model_path or None)
                else "whisper"
            )
        else:
            self._wake_engine = raw_engine
        self._detector_defaults = {
            "silence_ms": silence_ms,
            # Adaptive end-point: short commands end sooner; long thoughts keep
            # silence_ms. Wake disables this by setting short == silence.
            "short_silence_ms": short_silence_ms,
            "short_utterance_ms": int(conversation.get("short_utterance_ms", 2800)),
            "speech_level": float(conversation.get("speech_level", 0.02)),
            "max_utterance_s": int(conversation.get("max_utterance_s", 60)),
            "speech_threshold": self._vad_threshold,
            "end_threshold": self._vad_end_threshold,
            "onset_ms": self._vad_onset_ms,
            "end_silence_ms": self._end_silence_ms,
            "silero_model_path": self._silero_model_path,
        }
        # Wake listen is pickier: ambient noise must not queue Whisper ahead of
        # real conversation turns (STT is single-threaded under a lock).
        # Cap wake clips short — a stuck VAD used to dump multi-minute buffers
        # into Whisper, which hallucinated junk and never matched the wake.
        wake_silence = int(wake_cfg.get("silence_ms", 900))
        self._wake_detector_defaults = {
            **self._detector_defaults,
            "silence_ms": wake_silence,
            "short_silence_ms": wake_silence,
            "end_silence_ms": 0,
            "speech_level": float(wake_cfg.get("speech_level", 0.03)),
            "max_utterance_s": int(wake_cfg.get("max_utterance_s", 8)),
        }
        self.trace = VoiceTrace(trace_enabled(config))
        self.recorder = MicRecorder(
            sample_rate=int(voice.get("stt", {}).get("sample_rate", 16000)),
            device_hint=str(voice.get("input_device") or ""),
            parent=self,
        )
        self.recorder.frames.connect(self._on_frames)
        self.recorder.failed.connect(self.failed)

        self._mode = OFF
        self._detector = EnergyUtteranceDetector()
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
        if self._smart_turn is not None:
            return
        if analyzer is not None:
            self._smart_turn = analyzer
            self.trace.record("smart_turn_ready", **self.debug_state())
            return
        if self._expect_smart_turn:
            self._expect_smart_turn = False
            silence_ms = max(
                int(self._detector_defaults["silence_ms"]), 900, self._end_silence_ms
            )
            short_ms = max(
                int(self._detector_defaults["short_silence_ms"]),
                550,
                self._end_silence_ms,
            )
            self._detector_defaults["silence_ms"] = silence_ms
            self._detector_defaults["short_silence_ms"] = short_ms
            if self._mode != WAKE and hasattr(self._detector, "config"):
                self._detector.config.silence_ms = silence_ms
                self._detector.config.short_silence_ms = short_ms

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
        if self._output_labels_override is not None:
            return self._output_labels_override
        cached = self._output_labels_cache
        now = time.monotonic()
        if cached is not None and (now - cached[0]) < _OUTPUT_LABEL_CACHE_S:
            return cached[1]
        try:
            labels = current_output_labels(self._output_device_hint)
        except Exception as exc:
            log.warning("output device lookup failed: %s", exc)
            return "", ""
        self._output_labels_cache = (now, labels)
        return labels

    def _barge_in_is_armed(self) -> bool:
        """True when playback VAD may interrupt her right now.

        always and off decide without enumerating devices, so a lookup
        failure cannot abort conversation entry or a speaker barge-in.
        Headset mode re-reads the current default output on every check
        so a plugged-in headset (or a default that moved to speakers) is
        picked up without a restart. A failed lookup is treated as
        unknown and stays unarmed.
        """
        if self._barge_in_mode == "always":
            return True
        if self._barge_in_mode == "off":
            return False
        description, device_id = self._resolve_output_labels()
        return barge_in_armed(self._barge_in_mode, description, device_id)

    def mode(self) -> str:
        return self._mode

    def listening(self) -> bool:
        return self._listening

    def debug_state(self) -> dict[str, Any]:
        """The whole state vector, for the trace and for tests."""
        return {
            "mode": self._mode,
            "listening": self._listening,
            "turn_busy": self._turn_busy,
            "awaiting": self._awaiting_turn,
            "speaking": self._speaking,
            "confirm_pending": self._confirm_pending,
            "discard_barge": self._discard_barge_clip,
            "barge_in": self._barge_in_mode,
            "barge_armed": self._barge_in_is_armed(),
            "barge_as_turn": self._barge_in_as_turn,
            "mic": self.recorder.is_recording(),
            "vad": self._detector.speaking,
            "vad_backend": getattr(self._detector, "backend", "energy"),
            "wake_engine": self._wake_engine,
            "smart_turn": self._smart_turn is not None,
        }

    # ------------------------------------------------------------ mode entry

    def start_wake(self) -> None:
        """Begin always-listen for the wake phrase (app open / leave converse)."""
        if not self._wake_enabled:
            self.trace.record_always("wake_skip", reason="disabled", **self.debug_state())
            return
        if self._wake_suspended:
            self.trace.record_always("wake_skip", reason="suspended", **self.debug_state())
            return
        if self._mode in {DICTATE, CONVERSATION}:
            return
        if self._mode == WAKE and self.recorder.is_recording():
            return
        self._enter(WAKE)

    def set_dictate(self, on: bool) -> None:
        if on:
            self._enter(DICTATE)
        elif self._mode == DICTATE:
            self._leave(flush=True, resume_wake=True)

    def set_conversation(self, on: bool) -> None:
        if on:
            self._enter(CONVERSATION)
        elif self._mode == CONVERSATION:
            self._leave(flush=False, resume_wake=True)

    def discard_wake_tail(self) -> None:
        """Bare doorbell: leftover PCM is the wake clip, not a first question."""
        if self._mode != CONVERSATION:
            return
        self._cancel_smart_turn()
        self.recorder.take()
        reset = getattr(self._detector, "reset_soft", None)
        if callable(reset):
            reset()
        else:
            self._detector.reset()
        self._live_feeding = False
        self._clear_awaiting()
        self._sync_listening(announce=False)
        self.trace.record_always("wake_tail_discarded", **self.debug_state())

    def stop_all(self) -> None:
        """Hard stop: mic off, no wake resume (failure or teardown)."""
        self._wake_suspended = True
        self._cancel_smart_turn()
        pool = self._smart_turn_pool_box[0]
        if pool is not None:
            pool.shutdown(wait=False)
            self._smart_turn_pool_box[0] = None
        if self._mode != OFF:
            self._leave(flush=False, resume_wake=False, announce_off=True)

    def resume_wake(self) -> None:
        """Clear a hard stop and return to Hey Arelis listen when idle."""
        self._wake_suspended = False
        self.start_wake()

    def _enter(self, mode: str) -> None:
        if self._mode == mode:
            return
        prev = self._mode
        # Wake ↔ conversation ↔ dictate: keep the mic open. Tearing it down and
        # recalibrating right after "Hey Arelis" often raises the VAD floor so
        # the next utterance never crosses threshold (listening=1, no speech_start).
        if prev != OFF and self.recorder.is_recording():
            self._mode = mode
            self._clear_awaiting()
            self._clear_barge_clip()
            self._cancel_smart_turn()
            if mode != WAKE:
                self._wake_suspended = False
            self._apply_detector_for_mode()
            # Wake → conversation: the buffer is the command after "Hey Arelis".
            # take() here was throwing away "what's the weather" while Whisper
            # was still finishing the wake clip.
            if not (prev == WAKE and mode == CONVERSATION):
                self.recorder.take()
            elif prev == WAKE and mode == CONVERSATION:
                # Remainder after Hey Arelis is still in the buffer. Keep it as
                # the first conversation utterance.
                force = getattr(self._detector, "force_speaking", None)
                if callable(force):
                    force()
                self.trace.record_always(
                    "wake_remainder",
                    seconds=self._seconds(
                        self.recorder.peek() if hasattr(self.recorder, "peek") else b""
                    ),
                    **self.debug_state(),
                )
                self._live_feeding = True
                self.live_started.emit()
                peeked = self.recorder.peek() if hasattr(self.recorder, "peek") else b""
                if peeked:
                    self.live_pcm.emit(
                        peeked, self.recorder.sample_rate, self.recorder.channels
                    )
            if mode == WAKE and self._openwake is not None:
                self._openwake.reset()
                self._openwake.set_device_rate(self.recorder.sample_rate)
            self.trace.record("enter", hot_swap=1, **self.debug_state())
            self.mode_changed.emit(self._mode)
            self._announce_mode(mode)
            self._sync_listening(announce=False)
            return
        if prev != OFF:
            self._leave(flush=False, resume_wake=False)
        problem = self.recorder.problem()
        if problem:
            self.trace.record_always(
                "wake_enter_failed" if mode == WAKE else "enter_failed",
                reason="device",
                detail=problem[:80],
                **self.debug_state(),
            )
            self.failed.emit(problem)
            return
        self._mode = mode
        self._clear_awaiting()
        self._clear_barge_clip()
        if mode != WAKE:
            self._wake_suspended = False
        if not self._open_mic():
            wanted = mode
            self._mode = OFF
            self._sync_listening()
            self.mode_changed.emit(self._mode)
            self.trace.record_always(
                "wake_enter_failed" if wanted == WAKE else "enter_failed",
                reason="mic",
                **self.debug_state(),
            )
            if wanted == WAKE and self._wake_retries < 5:
                self._wake_retries += 1
                self.status.emit("Microphone dropped. Waiting on Hey Arelis.")
                QTimer.singleShot(350, self.start_wake)
            return
        self._wake_retries = 0
        self.trace.record("enter", **self.debug_state())
        self.mode_changed.emit(self._mode)
        self._announce_mode(mode)
        self._sync_listening(announce=False)

    def _announce_mode(self, mode: str) -> None:
        if mode == DICTATE:
            self.status.emit("Dictating. Talk as long as you like, then toggle the mic off.")
        elif mode == CONVERSATION:
            self.status.emit(
                "Conversation mode on. Start talking whenever you are ready."
            )
        else:
            self.status.emit("Listening for Hey Arelis.")

    def _leave(self, *, flush: bool, resume_wake: bool, announce_off: bool = False) -> None:
        mode = self._mode
        self._mode = OFF
        self._clear_awaiting()
        self._clear_barge_clip()
        self._cancel_smart_turn()
        pcm = self.recorder.stop()
        self._live_feeding = False
        self._sync_listening()
        self.trace.record("leave", from_mode=mode, **self.debug_state())
        if flush and mode == DICTATE:
            self._emit_utterance(pcm, DICTATE)
        self.mode_changed.emit(OFF)
        if resume_wake and self._wake_enabled and not self._wake_suspended:
            # Defer so mode_changed handlers see OFF before wake re-enters.
            QTimer.singleShot(0, self.start_wake)
        elif announce_off:
            self.status.emit("Voice input off.")

    def _apply_detector_for_mode(self) -> None:
        defaults = (
            self._wake_detector_defaults if self._mode == WAKE else self._detector_defaults
        )
        cfg = DetectorConfig(
            sample_rate=self.recorder.sample_rate or self.recorder.requested_rate,
            channels=max(1, self.recorder.channels),
            **defaults,
        )
        # openWakeWord owns idle wake triggering; keep energy/Silero for
        # conversation and dictate (and for whisper-engine wake clips).
        backend = self._vad_backend
        if self._mode == WAKE and self._wake_engine == "openwakeword" and self._openwake:
            backend = "energy"
        current = self._detector
        current_path = getattr(getattr(current, "config", None), "silero_model_path", "")
        if (
            backend == "silero"
            and getattr(current, "backend", "") == "silero"
            and hasattr(current, "_engine")
            and (not self._silero_model_path or self._silero_model_path == current_path)
        ):
            cfg.silero_model_path = str(current_path or self._silero_model_path)
            detector = SileroUtteranceDetector(cfg, engine=current._engine)
        else:
            detector = make_utterance_detector(
                backend,
                cfg,
                model_path=self._silero_model_path or None,
                allow_download=self._vad_allow_download,
            )
        if (
            backend == "silero"
            and getattr(detector, "backend", "") == "energy"
            and not self._vad_fallback_announced
        ):
            self._vad_fallback_announced = True
            self.status.emit(
                "Silero VAD unavailable, using energy onset (see models/silero)."
            )
        self._detector = detector
        self.trace.record(
            "vad_ready",
            requested=backend,
            **self.debug_state(),
        )

    def _ensure_openwake(self) -> None:
        """Load openWakeWord when configured; leave None to keep Whisper wake."""
        self._openwake = None
        if self._wake_engine != "openwakeword":
            return
        try:
            from arelis.voice.openwake import OpenWakeListener, openwake_available

            if not openwake_available(self._wake_model_path or None):
                log.warning(
                    "openWakeWord engine requested but model/deps missing; "
                    "falling back to whisper wake"
                )
                self._wake_engine = "whisper"
                return
            self._openwake = OpenWakeListener(
                model_path=self._wake_model_path or None,
                threshold=self._wake_threshold,
                cooldown_ms=self._wake_cooldown_ms,
                sample_rate=int(
                    (self.recorder.sample_rate if self.recorder else 0)
                    or 16000
                ),
            )
        except Exception as exc:
            log.warning("openWakeWord failed to load (%s); using whisper wake", exc)
            self._wake_engine = "whisper"
            self._openwake = None

    def _open_mic(self) -> bool:
        if not self.recorder.start():
            return False
        # The recorder settles on the device's real format only after it opens,
        # so the detector is configured from what was actually granted.
        self._apply_detector_for_mode()
        if self._openwake is not None:
            self._openwake.set_device_rate(self.recorder.sample_rate)
        return True

    # --------------------------------------------------------- turn feedback

    def notify_turn_started(self) -> None:
        """A USER_MESSAGE was published, so a turn now exists."""
        self._turn_busy = True
        self._clear_awaiting()
        self.trace.record("turn_started", **self.debug_state())
        self._sync_listening()

    def notify_turn_finished(self) -> None:
        """The turn produced its terminal event.

        Not the same as her being finished. When the answer is spoken, the
        window latches speech before calling this, so listening does not resume
        here; it resumes when the spoken reply also completes.
        """
        self._turn_busy = False
        self._clear_awaiting()
        # He may still be mid-sentence. Keep the onset flag until that clip
        # ends, or the tail is thrown out as her echo.
        if not getattr(self._detector, "speaking", False):
            self._held_onset = False
        self.trace.record("turn_finished", **self.debug_state())
        self._sync_listening()

    def notify_utterance_dropped(self) -> None:
        """An utterance was handed off but never became a turn.

        Transcription can come back empty, the dependency can be missing, or
        the clip can fail to reach disk. Closed physics-room verbs
        (PHYSICS_VERB) are the same: they never start a turn. In every one
        of those cases no USER_MESSAGE is published, so notify_turn_started
        and notify_turn_finished never fire, and conversation mode would sit
        waiting for a turn that does not exist: deaf, dropping every later
        pause as "still working on the last one", until the user toggled it off
        and on again.
        """
        if self._mode != CONVERSATION:
            return
        self._clear_awaiting()
        self.trace.record_always("utterance_dropped", **self.debug_state())
        self._sync_listening()

    def notify_speaking(self, speaking: bool) -> None:
        """Whether a spoken reply is in flight.

        In flight, not audible. The window raises this when the answer lands and
        lowers it only once synthesis has finished and the player has drained,
        because clips are rendered a sentence at a time and an empty queue
        usually means the next sentence is still in Piper rather than that she
        has stopped talking.
        """
        if speaking == self._speaking:
            return
        self._speaking = speaking
        self.trace.record("speaking", **self.debug_state())
        self._sync_listening()

    def notify_confirm_pending(self, pending: bool) -> None:
        """A confirm card is open (tool write, send, or auto-reply draft).

        Holds conversation listening the same way a busy turn does when the
        card is not in conversation mode, so the mic does not treat a spoken
        "allow" as the next question. Conversation mode keeps the mic on so
        you can allow or deny out loud. Cleared as soon as the card is decided
        or dismissed.
        """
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
        if self._mode == OFF:
            return False
        if self._mode != CONVERSATION:
            # Wake and dictation are never held: neither one waits on a turn.
            return True
        if self._speaking:
            return False
        # A card in conversation mode is her asking you — keep the mic on.
        if self._confirm_pending:
            return True
        return not (self._turn_busy or self._awaiting_turn)

    def _sync_listening(self, *, announce: bool = True) -> None:
        """Bring the microphone and the indicator in line with the state."""
        want = self._wants_listening()
        if want == self._listening:
            return
        self._listening = want
        if want and not self._resume_capture():
            # Device went away while we were deaf. Stay in conversation if that
            # toggle is latched — dropping to whisper wake is what "Stopped"
            # felt like after a confirm skip. Wake/dictate can still fall back.
            self._listening = False
            self.listening_changed.emit(False)
            self.trace.record_always("mic_resume_failed", **self.debug_state())
            if self._mode == CONVERSATION:
                self._mic_retries += 1
                if self._mic_retries <= 3:
                    self.status.emit(
                        "Microphone dropped. Conversation is still on, retrying."
                    )
                    QTimer.singleShot(400, self._retry_conversation_mic)
                else:
                    self.status.emit(
                        "Microphone still unavailable. Toggle conversation to recover."
                    )
                return
            self._mode = OFF
            self.mode_changed.emit(OFF)
            self.start_wake()
            return
        self._mic_retries = 0
        self.trace.record("listening" if want else "held", **self.debug_state())
        self.listening_changed.emit(want)
        if want and announce and self._mode == CONVERSATION:
            self.trace.record_always("listen_resume", **self.debug_state())

    def _retry_conversation_mic(self) -> None:
        if self._mode != CONVERSATION:
            return
        self._sync_listening()

    def _resume_capture(self) -> bool:
        """Make the open microphone usable again, or reopen it. False if it failed."""
        if not self.recorder.is_recording():
            return self._open_mic()
        if self._detector.speaking:
            # Mid-utterance (including barge-in). Hold the buffer until
            # speech_ended so a discard flag can trash the whole mixed clip.
            return True
        # Everything captured while deaf is her own voice or room noise, and
        # sending it as the next question is the failure this whole path exists
        # to prevent.
        self.recorder.take()
        self._detector.reset_soft()
        return True

    def _clear_awaiting(self) -> None:
        self._awaiting_turn = False
        self._turn_watchdog.stop()

    def _on_turn_watchdog(self) -> None:
        if not self._awaiting_turn:
            return
        log.warning("Voice: no turn reported for a handed-off utterance; resuming listen")
        self._awaiting_turn = False
        self.trace.record_always("turn_watchdog", **self.debug_state())
        self._sync_listening()

    # ---------------------------------------------------------- audio blocks

    def _on_frames(self, block: bytes) -> None:
        if self._mode == OFF:
            return
        # Idle openWakeWord: score continuously; never queue Whisper on ambient.
        if (
            self._mode == WAKE
            and self._wake_engine == "openwakeword"
            and self._openwake is not None
        ):
            try:
                hit = self._openwake.feed(block, channels=self.recorder.channels)
            except Exception:
                log.exception("openWakeWord feed failed")
                hit = False
            if hit:
                self.trace.record_wake(
                    "wake_heard",
                    matched=True,
                    engine="openwakeword",
                    score=getattr(self._openwake, "last_score", None),
                    **self.debug_state(),
                )
                # Keep the buffer. Remainder after the phrase is the first turn.
                self.utterance.emit(
                    b"",
                    self.recorder.sample_rate,
                    self.recorder.channels,
                    "wake_oww",
                )
                return
            if not (self._turn_busy or self._confirm_pending):
                return
            # Mid-drive / armed card: hear stop / allow / pause without Hey Arelis.
        event = self._detector.feed(block)
        if (self._barge_join_held and self._barge_join_pending) or self._smart_turn_inflight:
            trailing_fn = getattr(self._detector, "trailing_silence_ms", None)
            trailing_ms = int(trailing_fn()) if callable(trailing_fn) else 1
            # speaking stays True after ENDED, so use a return to voice
            # (trailing silence reset) as the resume signal.
            if trailing_ms == 0:
                if self._barge_join_held and self._barge_join_pending:
                    self._barge_join_pending = False
                if self._smart_turn_inflight:
                    self._cancel_smart_turn()
        if event is None:
            if self._live_feeding:
                self.live_pcm.emit(
                    block, self.recorder.sample_rate, self.recorder.channels
                )
            return
        if event == STARTED:
            self._on_speech_started()
        elif event in (ENDED, TIMEOUT):
            self._on_speech_ended(timed_out=event == TIMEOUT)

    def _clear_barge_clip(self) -> None:
        self._discard_barge_clip = False
        self._barge_join_pending = False
        self._barge_join_held = False

    def _on_speech_started(self) -> None:
        # Drop pre-onset ambient silence so neither Whisper nor live Sherpa is
        # fed tens of seconds of between-turn room noise, while keeping enough
        # pre-roll that initial consonants are never clipped.
        self.recorder.keep_last_ms(350 if self._mode == WAKE else 450)
        prob = getattr(self._detector, "last_speech_prob", None)
        self.trace.record(
            "speech_start",
            prob=None if prob is None else round(float(prob), 3),
            **self.debug_state(),
        )
        barge_prob_ok = prob is None or float(prob) >= max(self._vad_threshold, 0.65)
        if (
            self._mode == CONVERSATION
            and self._speaking
            and self._barge_in_is_armed()
            and barge_prob_ok
        ):
            # Existing barge-in: she stops talking now. The window cuts
            # playback. Headset: this clip is the next turn. Speakers with
            # barge_in_as_turn false: control only (stop / allow / deny).
            self._discard_barge_clip = True
            self._barge_join_pending = True
            self._barge_join_held = False
            self.trace.record_always(
                "barge_in",
                as_turn=self._barge_in_as_turn,
                **self.debug_state(),
            )
            self.barge_in.emit()
        self._held_onset = False
        if (
            self._mode == CONVERSATION
            and not self._listening
            and not self._speaking
            and not self._discard_barge_clip
        ):
            # Turn is awaiting or busy, and she is not the one talking.
            self._held_onset = True
        if self._mode in {CONVERSATION, DICTATE}:
            if not self._live_feeding:
                self._live_feeding = True
                self.live_started.emit()
                peeked = self.recorder.peek() if hasattr(self.recorder, "peek") else b""
                if peeked:
                    self.live_pcm.emit(
                        peeked, self.recorder.sample_rate, self.recorder.channels
                    )
        if (
            self._speculate_preflight
            and self._mode == CONVERSATION
            and self._listening
            and not self._speculate_armed
        ):
            self._speculate_armed = True
            self._speculate_timer.start(1600)

    def _on_speculate_tick(self) -> None:
        """Peek the live buffer once; UI may STT it without ending the utterance."""
        if self._mode != CONVERSATION or not self._listening:
            return
        if not self._detector.speaking:
            return
        pcm = self.recorder.peek()
        if self._too_short(pcm, 0.8):
            return
        self.trace.record("speculate_peek", seconds=self._seconds(pcm), **self.debug_state())
        self.provisional.emit(pcm, self.recorder.sample_rate, self.recorder.channels)

    def _on_speech_ended(self, *, timed_out: bool) -> None:
        self._speculate_timer.stop()
        self._speculate_armed = False
        if self._should_hold_barge_join(timed_out=timed_out):
            return
        if self._should_hold_for_smart_turn(timed_out=timed_out):
            return
        self._finalize_speech_ended(timed_out=timed_out)

    def _finalize_speech_ended(self, *, timed_out: bool) -> None:
        self._cancel_smart_turn()
        held_onset = self._held_onset
        self._held_onset = False
        self._live_feeding = False
        pcm = self.recorder.take()
        self._detector.reset()
        # Trailing end-point silence is useful for VAD. Keep enough pad that
        # Whisper still sees the last consonant (keep_ms=80 ate "hobbies").
        pcm = trim_trailing_silence(
            pcm,
            sample_rate=self.recorder.sample_rate,
            channels=self.recorder.channels,
            keep_ms=400,
        )
        mode = self._mode
        prob = getattr(self._detector, "last_speech_prob", None)
        self.trace.record(
            "speech_end",
            timed_out=timed_out,
            seconds=self._seconds(pcm),
            prob=None if prob is None else round(float(prob), 3),
            silence_ms=self._detector.required_silence_ms(),
            **self.debug_state(),
        )
        if timed_out and mode != WAKE:
            self.status.emit("That was a long one. Sending what I have.")

        if (
            mode == WAKE
            and self._openwake is not None
            and (self._turn_busy or self._confirm_pending)
        ):
            self._emit_control(pcm)
            return
        if mode in (DICTATE, WAKE):
            # Keep listening. For dictation the pause was a breath, not the end;
            # for wake, clips are filtered after transcription.
            self._emit_utterance(pcm, mode)
            return
        if mode != CONVERSATION:
            return

        if self._discard_barge_clip:
            self._clear_barge_clip()
            if self._speaking:
                # Speech started while she was talking, but playback was never
                # cut. That is her own voice coming back through the speakers,
                # not someone talking over her. STT on it would hear her "yes"
                # or "stop" as a decision.
                self.trace.record_always("echo_discarded", **self.debug_state())
                return
            if self._barge_in_as_turn:
                self.trace.record_always(
                    "barge_turn", seconds=self._seconds(pcm), **self.debug_state()
                )
                self._emit_turn(pcm)
                return
            self.trace.record_always("barge_control", **self.debug_state())
            self._emit_control(pcm)
            return

        if not self._listening:
            if self._speaking and not held_onset:
                # Her own voice arriving back through the speakers, or a clip
                # that started while she was speaking. The user did not take
                # the floor. Barge-in, when it was that, already left above.
                self.trace.record_always("echo_discarded", **self.debug_state())
                return
            # Busy or awaiting, and this clip is his. The orchestrator
            # folds it in if the model has not started, and queues it if
            # she has already begun to answer.
            self.trace.record_always("mid_turn_follow", **self.debug_state())
            self._emit_held(pcm)
            return

        self._emit_turn(pcm)

    def _should_hold_barge_join(self, *, timed_out: bool) -> bool:
        """True when the first pause after a headset barge-in is still short.

        "Stop. What's two plus two?" has a sentence-length gap after Stop.
        Ending there dropped "Stop." as a control word and transcribed only
        the question. Hold until more speech arrives, or until barge_join_ms
        of silence (a lone Stop). Full-sentence interrupts skip this hold.
        """
        if timed_out or not self._discard_barge_clip or not self._barge_in_as_turn:
            return False
        if not self._barge_join_pending or self._barge_join_ms <= 0:
            return False
        voiced_fn = getattr(self._detector, "voiced_ms", None)
        if callable(voiced_fn) and int(voiced_fn()) > _BARGE_JOIN_MAX_VOICED_MS:
            self._barge_join_pending = False
            return False
        trailing_fn = getattr(self._detector, "trailing_silence_ms", None)
        trailing_ms = int(trailing_fn()) if callable(trailing_fn) else 0
        if trailing_ms >= self._barge_join_ms:
            return False
        resume = getattr(self._detector, "resume_after_pause", None)
        if callable(resume):
            resume()
        first_hold = not self._barge_join_held
        self._barge_join_held = True
        if first_hold:
            self.trace.record(
                "barge_join_hold",
                trailing_ms=trailing_ms,
                join_ms=self._barge_join_ms,
                **self.debug_state(),
            )
        return True

    def _should_hold_for_smart_turn(self, *, timed_out: bool) -> bool:
        """True when Smart Turn says this pause is mid-thought, keep listening."""
        if timed_out or self._mode != CONVERSATION:
            return False
        if self._smart_turn is None:
            return False
        if self._discard_barge_clip and self._barge_join_pending:
            return False
        if not self._listening:
            return False
        trailing_fn = getattr(self._detector, "trailing_silence_ms", None)
        trailing_ms = int(trailing_fn()) if callable(trailing_fn) else 0
        if self._end_silence_ms > 0 and trailing_ms >= max(0, self._end_silence_ms - 100):
            return False
        peeked = self.recorder.peek() if hasattr(self.recorder, "peek") else b""
        if self._too_short(peeked, _MIN_UTTERANCE_S):
            return False
        if not getattr(self._smart_turn, "run_off_ui", False):
            try:
                result = self._smart_turn.predict(
                    peeked,
                    sample_rate=self.recorder.sample_rate,
                    channels=self.recorder.channels,
                )
            except Exception:
                log.exception("Smart Turn failed")
                self.trace.record_always("smart_turn_error", **self.debug_state())
                return False
            complete = bool(result.get("complete"))
            self.trace.record_always(
                "smart_turn",
                complete=complete,
                p=result.get("probability"),
                seconds=self._seconds(peeked),
                **self.debug_state(),
            )
            if complete:
                return False
            resume = getattr(self._detector, "resume_after_pause", None)
            if callable(resume):
                resume()
            return True

        resume = getattr(self._detector, "resume_after_pause", None)
        if self._smart_turn_inflight:
            if callable(resume):
                resume()
            return True
        self._smart_turn_gen += 1
        gen = self._smart_turn_gen
        self._smart_turn_inflight = True
        if callable(resume):
            resume()
        model = self._smart_turn
        rate = self.recorder.sample_rate
        channels = self.recorder.channels
        secs = self._seconds(peeked)
        pool = self._smart_turn_pool_box[0]
        if pool is None:
            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="arelis-smart-turn")
            self._smart_turn_pool_box[0] = pool

        def _predict_bg() -> None:
            try:
                res = model.predict(peeked, sample_rate=rate, channels=channels)
                payload: tuple[Any, float, BaseException | None] = (res, secs, None)
            except BaseException as exc:
                payload = (None, secs, exc)
            try:
                self._smart_turn_done.emit(gen, payload)
            except RuntimeError:
                pass

        pool.submit(_predict_bg)
        return True

    def _on_smart_turn_done(self, gen: int, payload: object) -> None:
        if (
            gen != self._smart_turn_gen
            or not self._smart_turn_inflight
            or self._mode != CONVERSATION
            or not self._listening
        ):
            return
        self._smart_turn_inflight = False
        result, secs, exc = payload  # type: ignore[misc]
        if exc is not None:
            log.warning("Smart Turn failed: %s", exc)
            self.trace.record_always("smart_turn_error", **self.debug_state())
            self._finalize_speech_ended(timed_out=False)
            return
        complete = bool(result.get("complete"))
        self.trace.record_always(
            "smart_turn",
            complete=complete,
            p=result.get("probability"),
            seconds=secs,
            **self.debug_state(),
        )
        if complete:
            self._finalize_speech_ended(timed_out=False)

    def _emit_turn(self, pcm: bytes) -> None:
        if self._too_short(pcm, _MIN_UTTERANCE_S):
            return
        self._awaiting_turn = True
        self._turn_watchdog.start(_AWAITING_TURN_TIMEOUT_MS)
        self._sync_listening()
        self.utterance.emit(pcm, self.recorder.sample_rate, self.recorder.channels, "turn")

    def _emit_utterance(self, pcm: bytes, mode: str) -> None:
        minimum = _MIN_WAKE_UTTERANCE_S if mode == WAKE else _MIN_UTTERANCE_S
        if self._too_short(pcm, minimum):
            if mode == WAKE:
                self.trace.record_always(
                    "wake_drop",
                    reason="too_short",
                    seconds=round(self._seconds(pcm), 3),
                    **self.debug_state(),
                )
            return
        deliver = "wake" if mode == WAKE else "dictate"
        self.utterance.emit(pcm, self.recorder.sample_rate, self.recorder.channels, deliver)

    def _emit_held(self, pcm: bytes) -> None:
        """Speech during an awaiting or busy turn, while she is quiet.

        Deliver ``follow``. Stop / allow / deny / pause / go are decided
        after transcription. Whether this joins the open call or waits
        for the next one is decided once the model state is known.
        """
        if self._too_short(pcm, _MIN_UTTERANCE_S):
            return
        self.utterance.emit(
            pcm, self.recorder.sample_rate, self.recorder.channels, "follow"
        )

    def _emit_control(self, pcm: bytes) -> None:
        """STT for a clip captured while she was speaking. Not a new ask.

        Barge-in already cut her, or playback never stopped and this is her
        own voice mixed with the room. Stop / allow / deny / pause / go still
        land. Anything else stays off the model, which is what keeps her TTS
        from becoming his next question.
        """
        if self._too_short(pcm, _MIN_UTTERANCE_S):
            return
        self.utterance.emit(pcm, self.recorder.sample_rate, self.recorder.channels, "control")

    def _too_short(self, pcm: bytes, minimum: float) -> bool:
        return self._seconds(pcm) < minimum

    def _seconds(self, pcm: bytes) -> float:
        return duration_seconds(
            pcm, sample_rate=self.recorder.sample_rate, channels=self.recorder.channels
        )
