"""Mode transitions, VAD/wake detector setup, and listening gates for VoiceController."""

from __future__ import annotations

import logging
import sys
from typing import Any

from PySide6.QtCore import QTimer

from arelis.ui.voice_control_config import CONVERSATION, DICTATE, OFF, WAKE
from arelis.voice.vad import (
    DetectorConfig,
    SileroUtteranceDetector,
    make_utterance_detector,
)

log = logging.getLogger(__name__)


def start_wake(ctrl: Any) -> None:
    """Begin always-listen for the wake phrase (app open / leave converse)."""
    if not ctrl._wake_enabled:
        ctrl.trace.record_always("wake_skip", reason="disabled", **ctrl.debug_state())
        return
    if ctrl._wake_suspended:
        ctrl.trace.record_always("wake_skip", reason="suspended", **ctrl.debug_state())
        return
    if ctrl._mode in {DICTATE, CONVERSATION}:
        return
    if ctrl._mode == WAKE and ctrl.recorder.is_recording():
        return
    ctrl._enter(WAKE)


def set_dictate(ctrl: Any, on: bool) -> None:
    if on:
        ctrl._enter(DICTATE)
    elif ctrl._mode == DICTATE:
        ctrl._leave(flush=True, resume_wake=True)


def set_conversation(ctrl: Any, on: bool) -> None:
    if on:
        ctrl._enter(CONVERSATION)
    elif ctrl._mode == CONVERSATION:
        ctrl._leave(flush=False, resume_wake=True)


def discard_wake_tail(ctrl: Any) -> None:
    """Bare doorbell: leftover PCM is the wake clip, not a first question."""
    if ctrl._mode != CONVERSATION:
        return
    ctrl._cancel_smart_turn()
    ctrl.recorder.take()
    reset = getattr(ctrl._detector, "reset_soft", None)
    if callable(reset):
        reset()
    else:
        ctrl._detector.reset()
    ctrl._live_feeding = False
    ctrl._clear_awaiting()
    ctrl._sync_listening(announce=False)
    ctrl.trace.record_always("wake_tail_discarded", **ctrl.debug_state())


def stop_all(ctrl: Any) -> None:
    """Hard stop: mic off, no wake resume (failure or teardown)."""
    ctrl._wake_suspended = True
    ctrl._cancel_smart_turn()
    pool = ctrl._smart_turn_pool_box[0]
    if pool is not None:
        pool.shutdown(wait=False)
        ctrl._smart_turn_pool_box[0] = None
    if ctrl._mode != OFF:
        ctrl._leave(flush=False, resume_wake=False, announce_off=True)


def resume_wake(ctrl: Any) -> None:
    """Clear a hard stop and return to Hey Arelis listen when idle."""
    ctrl._wake_suspended = False
    ctrl.start_wake()


def enter_mode(ctrl: Any, mode: str) -> None:
    if ctrl._mode == mode:
        return
    prev = ctrl._mode
    # Wake <-> conversation <-> dictate: keep the mic open. Tearing it down and
    # recalibrating right after "Hey Arelis" often raises the VAD floor so
    # the next utterance never crosses threshold (listening=1, no speech_start).
    if prev != OFF and ctrl.recorder.is_recording():
        ctrl._mode = mode
        ctrl._clear_awaiting()
        ctrl._clear_barge_clip()
        ctrl._cancel_smart_turn()
        if mode != WAKE:
            ctrl._wake_suspended = False
        ctrl._apply_detector_for_mode()
        # Wake -> conversation: the buffer is the command after "Hey Arelis".
        # take() here was throwing away "what's the weather" while Whisper
        # was still finishing the wake clip.
        if not (prev == WAKE and mode == CONVERSATION):
            ctrl.recorder.take()
        elif prev == WAKE and mode == CONVERSATION:
            # Remainder after Hey Arelis is still in the buffer. Keep it as
            # the first conversation utterance.
            force = getattr(ctrl._detector, "force_speaking", None)
            if callable(force):
                force()
            ctrl.trace.record_always(
                "wake_remainder",
                seconds=ctrl._seconds(
                    ctrl.recorder.peek() if hasattr(ctrl.recorder, "peek") else b""
                ),
                **ctrl.debug_state(),
            )
            ctrl._live_feeding = True
            ctrl.live_started.emit()
            peeked = ctrl.recorder.peek() if hasattr(ctrl.recorder, "peek") else b""
            if peeked:
                ctrl.live_pcm.emit(
                    peeked, ctrl.recorder.sample_rate, ctrl.recorder.channels
                )
        if mode == WAKE and ctrl._openwake is not None:
            ctrl._openwake.reset()
            ctrl._openwake.set_device_rate(ctrl.recorder.sample_rate)
        ctrl.trace.record("enter", hot_swap=1, **ctrl.debug_state())
        ctrl.mode_changed.emit(ctrl._mode)
        ctrl._announce_mode(mode)
        ctrl._sync_listening(announce=False)
        return
    if prev != OFF:
        ctrl._leave(flush=False, resume_wake=False)
    problem = ctrl.recorder.problem()
    if problem:
        ctrl.trace.record_always(
            "wake_enter_failed" if mode == WAKE else "enter_failed",
            reason="device",
            detail=problem[:80],
            **ctrl.debug_state(),
        )
        ctrl.failed.emit(problem)
        return
    ctrl._mode = mode
    ctrl._clear_awaiting()
    ctrl._clear_barge_clip()
    if mode != WAKE:
        ctrl._wake_suspended = False
    if not ctrl._open_mic():
        wanted = mode
        ctrl._mode = OFF
        ctrl._sync_listening()
        ctrl.mode_changed.emit(ctrl._mode)
        ctrl.trace.record_always(
            "wake_enter_failed" if wanted == WAKE else "enter_failed",
            reason="mic",
            **ctrl.debug_state(),
        )
        if wanted == WAKE and ctrl._wake_retries < 5:
            ctrl._wake_retries += 1
            ctrl.status.emit("Microphone dropped. Waiting on Hey Arelis.")
            QTimer.singleShot(350, ctrl.start_wake)
        return
    ctrl._wake_retries = 0
    ctrl.trace.record("enter", **ctrl.debug_state())
    ctrl.mode_changed.emit(ctrl._mode)
    ctrl._announce_mode(mode)
    ctrl._sync_listening(announce=False)


def announce_mode(ctrl: Any, mode: str) -> None:
    if mode == DICTATE:
        ctrl.status.emit("Dictating. Talk as long as you like, then toggle the mic off.")
    elif mode == CONVERSATION:
        ctrl.status.emit(
            "Conversation mode on. Start talking whenever you are ready."
        )
    else:
        ctrl.status.emit("Listening for Hey Arelis.")


def leave_mode(
    ctrl: Any, *, flush: bool, resume_wake: bool, announce_off: bool = False
) -> None:
    mode = ctrl._mode
    ctrl._mode = OFF
    ctrl._clear_awaiting()
    ctrl._clear_barge_clip()
    ctrl._cancel_smart_turn()
    pcm = ctrl.recorder.stop()
    ctrl._live_feeding = False
    ctrl._sync_listening()
    ctrl.trace.record("leave", from_mode=mode, **ctrl.debug_state())
    if flush and mode == DICTATE:
        ctrl._emit_utterance(pcm, DICTATE)
    ctrl.mode_changed.emit(OFF)
    if resume_wake and ctrl._wake_enabled and not ctrl._wake_suspended:
        # Defer so mode_changed handlers see OFF before wake re-enters.
        QTimer.singleShot(0, ctrl.start_wake)
    elif announce_off:
        ctrl.status.emit("Voice input off.")


def apply_detector_for_mode(ctrl: Any) -> None:
    defaults = (
        ctrl._wake_detector_defaults if ctrl._mode == WAKE else ctrl._detector_defaults
    )
    cfg = DetectorConfig(
        sample_rate=ctrl.recorder.sample_rate or ctrl.recorder.requested_rate,
        channels=max(1, ctrl.recorder.channels),
        **defaults,
    )
    # openWakeWord owns idle wake triggering; keep energy/Silero for
    # conversation and dictate (and for whisper-engine wake clips).
    backend = ctrl._vad_backend
    if ctrl._mode == WAKE and ctrl._wake_engine == "openwakeword" and ctrl._openwake:
        backend = "energy"
    current = ctrl._detector
    current_path = getattr(getattr(current, "config", None), "silero_model_path", "")
    detector: Any
    if (
        backend == "silero"
        and getattr(current, "backend", "") == "silero"
        and hasattr(current, "_engine")
        and (not ctrl._silero_model_path or ctrl._silero_model_path == current_path)
    ):
        cfg.silero_model_path = str(current_path or ctrl._silero_model_path)
        detector = SileroUtteranceDetector(cfg, engine=current._engine)
    else:
        vc_mod = sys.modules.get("arelis.ui.voice_control")
        make_detector = getattr(
            vc_mod, "make_utterance_detector", make_utterance_detector
        )
        detector = make_detector(
            backend,
            cfg,
            model_path=ctrl._silero_model_path or None,
            allow_download=ctrl._vad_allow_download,
        )
    if (
        backend == "silero"
        and getattr(detector, "backend", "") == "energy"
        and not ctrl._vad_fallback_announced
    ):
        ctrl._vad_fallback_announced = True
        ctrl.status.emit(
            "Silero VAD unavailable, using energy onset (see models/silero)."
        )
    ctrl._detector = detector
    ctrl.trace.record(
        "vad_ready",
        requested=backend,
        **ctrl.debug_state(),
    )


def ensure_openwake(ctrl: Any) -> None:
    """Load openWakeWord when configured; leave None to keep Whisper wake."""
    ctrl._openwake = None
    if ctrl._wake_engine != "openwakeword":
        return
    try:
        from arelis.voice.openwake import OpenWakeListener, openwake_available

        if not openwake_available(ctrl._wake_model_path or None):
            log.warning(
                "openWakeWord engine requested but model/deps missing; "
                "falling back to whisper wake"
            )
            ctrl._wake_engine = "whisper"
            return
        ctrl._openwake = OpenWakeListener(
            model_path=ctrl._wake_model_path or None,
            threshold=ctrl._wake_threshold,
            cooldown_ms=ctrl._wake_cooldown_ms,
            sample_rate=int((ctrl.recorder.sample_rate if ctrl.recorder else 0) or 16000),
        )
    except Exception as exc:
        log.warning("openWakeWord failed to load (%s); using whisper wake", exc)
        ctrl._wake_engine = "whisper"
        ctrl._openwake = None


def open_mic(ctrl: Any) -> bool:
    if not ctrl.recorder.start():
        return False
    # The recorder settles on the device's real format only after it opens,
    # so the detector is configured from what was actually granted.
    ctrl._apply_detector_for_mode()
    if ctrl._openwake is not None:
        ctrl._openwake.set_device_rate(ctrl.recorder.sample_rate)
    return True


def wants_listening(ctrl: Any) -> bool:
    if ctrl._mode == OFF:
        return False
    if ctrl._mode != CONVERSATION:
        # Wake and dictation are never held: neither one waits on a turn.
        return True
    if ctrl._speaking:
        return False
    # A card in conversation mode is her asking you -- keep the mic on.
    if ctrl._confirm_pending:
        return True
    return not (ctrl._turn_busy or ctrl._awaiting_turn)


def sync_listening(ctrl: Any, *, announce: bool = True) -> None:
    """Bring the microphone and the indicator in line with the state."""
    want = ctrl._wants_listening()
    if want == ctrl._listening:
        return
    ctrl._listening = want
    if want and not ctrl._resume_capture():
        # Device went away while we were deaf. Stay in conversation if that
        # toggle is latched -- dropping to whisper wake is what "Stopped"
        # felt like after a confirm skip. Wake/dictate can still fall back.
        ctrl._listening = False
        ctrl.listening_changed.emit(False)
        ctrl.trace.record_always("mic_resume_failed", **ctrl.debug_state())
        if ctrl._mode == CONVERSATION:
            ctrl._mic_retries += 1
            if ctrl._mic_retries <= 3:
                ctrl.status.emit(
                    "Microphone dropped. Conversation is still on, retrying."
                )
                QTimer.singleShot(400, ctrl._retry_conversation_mic)
            else:
                ctrl.status.emit(
                    "Microphone still unavailable. Toggle conversation to recover."
                )
            return
        ctrl._mode = OFF
        ctrl.mode_changed.emit(OFF)
        ctrl.start_wake()
        return
    ctrl._mic_retries = 0
    ctrl.trace.record("listening" if want else "held", **ctrl.debug_state())
    ctrl.listening_changed.emit(want)
    if want and announce and ctrl._mode == CONVERSATION:
        ctrl.trace.record_always("listen_resume", **ctrl.debug_state())


def retry_conversation_mic(ctrl: Any) -> None:
    if ctrl._mode != CONVERSATION:
        return
    ctrl._sync_listening()


def resume_capture(ctrl: Any) -> bool:
    """Make the open microphone usable again, or reopen it. False if it failed."""
    if not ctrl.recorder.is_recording():
        return ctrl._open_mic()
    if ctrl._detector.speaking:
        # Mid-utterance (including barge-in). Hold the buffer until
        # speech_ended so a discard flag can trash the whole mixed clip.
        return True
    # Everything captured while deaf is her own voice or room noise, and
    # sending it as the next question is the failure this whole path exists
    # to prevent.
    ctrl.recorder.take()
    ctrl._detector.reset_soft()
    return True


def clear_awaiting(ctrl: Any) -> None:
    ctrl._awaiting_turn = False
    ctrl._turn_watchdog.stop()


def on_turn_watchdog(ctrl: Any) -> None:
    if not ctrl._awaiting_turn:
        return
    log.warning("Voice: no turn reported for a handed-off utterance; resuming listen")
    ctrl._awaiting_turn = False
    ctrl.trace.record_always("turn_watchdog", **ctrl.debug_state())
    ctrl._sync_listening()
