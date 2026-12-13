"""Audio frame handling, barge-in, Smart Turn, and utterance emission."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

from arelis.ui.voice_control_config import (
    _AWAITING_TURN_TIMEOUT_MS,
    _BARGE_JOIN_MAX_VOICED_MS,
    _MIN_UTTERANCE_S,
    _MIN_WAKE_UTTERANCE_S,
    CONVERSATION,
    DICTATE,
    OFF,
    WAKE,
)
from arelis.voice.pcm import duration_seconds, trim_trailing_silence
from arelis.voice.vad import ENDED, STARTED, TIMEOUT

log = logging.getLogger(__name__)


def on_frames(ctrl: Any, block: bytes) -> None:
    if ctrl._mode == OFF:
        return
    # Idle openWakeWord: score continuously; never queue Whisper on ambient.
    if (
        ctrl._mode == WAKE
        and ctrl._wake_engine == "openwakeword"
        and ctrl._openwake is not None
    ):
        try:
            hit = ctrl._openwake.feed(block, channels=ctrl.recorder.channels)
        except Exception:
            log.exception("openWakeWord feed failed")
            hit = False
        if hit:
            ctrl.trace.record_wake(
                "wake_heard",
                matched=True,
                engine="openwakeword",
                score=getattr(ctrl._openwake, "last_score", None),
                **ctrl.debug_state(),
            )
            # Keep the buffer. Remainder after the phrase is the first turn.
            ctrl.utterance.emit(
                b"",
                ctrl.recorder.sample_rate,
                ctrl.recorder.channels,
                "wake_oww",
            )
            return
        if not (ctrl._turn_busy or ctrl._confirm_pending):
            return
        # Mid-drive / armed card: hear stop / allow / pause without Hey Arelis.
    event = ctrl._detector.feed(block)
    if (ctrl._barge_join_held and ctrl._barge_join_pending) or ctrl._smart_turn_inflight:
        trailing_fn = getattr(ctrl._detector, "trailing_silence_ms", None)
        trailing_ms = int(trailing_fn()) if callable(trailing_fn) else 1
        # speaking stays True after ENDED, so use a return to voice
        # (trailing silence reset) as the resume signal.
        if trailing_ms == 0:
            if ctrl._barge_join_held and ctrl._barge_join_pending:
                ctrl._barge_join_pending = False
            if ctrl._smart_turn_inflight:
                ctrl._cancel_smart_turn()
    if event is None:
        if ctrl._live_feeding:
            ctrl.live_pcm.emit(
                block, ctrl.recorder.sample_rate, ctrl.recorder.channels
            )
        return
    if event == STARTED:
        ctrl._on_speech_started()
    elif event in (ENDED, TIMEOUT):
        ctrl._on_speech_ended(timed_out=event == TIMEOUT)


def clear_barge_clip(ctrl: Any) -> None:
    ctrl._discard_barge_clip = False
    ctrl._barge_join_pending = False
    ctrl._barge_join_held = False


def on_speech_started(ctrl: Any) -> None:
    # Drop pre-onset ambient silence so neither Whisper nor live Sherpa is
    # fed tens of seconds of between-turn room noise, while keeping enough
    # pre-roll that initial consonants are never clipped.
    ctrl.recorder.keep_last_ms(350 if ctrl._mode == WAKE else 450)
    prob = getattr(ctrl._detector, "last_speech_prob", None)
    ctrl.trace.record(
        "speech_start",
        prob=None if prob is None else round(float(prob), 3),
        **ctrl.debug_state(),
    )
    barge_prob_ok = prob is None or float(prob) >= max(ctrl._vad_threshold, 0.65)
    if (
        ctrl._mode == CONVERSATION
        and ctrl._speaking
        and ctrl._barge_in_is_armed()
        and barge_prob_ok
    ):
        # Existing barge-in: she stops talking now. The window cuts
        # playback. Headset: this clip is the next turn. Speakers with
        # barge_in_as_turn false: control only (stop / allow / deny).
        ctrl._discard_barge_clip = True
        ctrl._barge_join_pending = True
        ctrl._barge_join_held = False
        ctrl.trace.record_always(
            "barge_in",
            as_turn=ctrl._barge_in_as_turn,
            **ctrl.debug_state(),
        )
        ctrl.barge_in.emit()
    ctrl._held_onset = False
    if (
        ctrl._mode == CONVERSATION
        and not ctrl._listening
        and not ctrl._speaking
        and not ctrl._discard_barge_clip
    ):
        # Turn is awaiting or busy, and she is not the one talking.
        ctrl._held_onset = True
    if ctrl._mode in {CONVERSATION, DICTATE}:
        if not ctrl._live_feeding:
            ctrl._live_feeding = True
            ctrl.live_started.emit()
            peeked = ctrl.recorder.peek() if hasattr(ctrl.recorder, "peek") else b""
            if peeked:
                ctrl.live_pcm.emit(
                    peeked, ctrl.recorder.sample_rate, ctrl.recorder.channels
                )
    if (
        ctrl._speculate_preflight
        and ctrl._mode == CONVERSATION
        and ctrl._listening
        and not ctrl._speculate_armed
    ):
        ctrl._speculate_armed = True
        ctrl._speculate_timer.start(1600)


def on_speculate_tick(ctrl: Any) -> None:
    """Peek the live buffer once; UI may STT it without ending the utterance."""
    if ctrl._mode != CONVERSATION or not ctrl._listening:
        return
    if not ctrl._detector.speaking:
        return
    pcm = ctrl.recorder.peek()
    if ctrl._too_short(pcm, 0.8):
        return
    ctrl.trace.record("speculate_peek", seconds=ctrl._seconds(pcm), **ctrl.debug_state())
    ctrl.provisional.emit(pcm, ctrl.recorder.sample_rate, ctrl.recorder.channels)


def on_speech_ended(ctrl: Any, *, timed_out: bool) -> None:
    ctrl._speculate_timer.stop()
    ctrl._speculate_armed = False
    if ctrl._should_hold_barge_join(timed_out=timed_out):
        return
    if ctrl._should_hold_for_smart_turn(timed_out=timed_out):
        return
    ctrl._finalize_speech_ended(timed_out=timed_out)


def finalize_speech_ended(ctrl: Any, *, timed_out: bool) -> None:
    ctrl._cancel_smart_turn()
    held_onset = ctrl._held_onset
    ctrl._held_onset = False
    ctrl._live_feeding = False
    pcm = ctrl.recorder.take()
    ctrl._detector.reset()
    # Trailing end-point silence is useful for VAD. Keep enough pad that
    # Whisper still sees the last consonant (keep_ms=80 ate "hobbies").
    pcm = trim_trailing_silence(
        pcm,
        sample_rate=ctrl.recorder.sample_rate,
        channels=ctrl.recorder.channels,
        keep_ms=400,
    )
    mode = ctrl._mode
    prob = getattr(ctrl._detector, "last_speech_prob", None)
    ctrl.trace.record(
        "speech_end",
        timed_out=timed_out,
        seconds=ctrl._seconds(pcm),
        prob=None if prob is None else round(float(prob), 3),
        silence_ms=ctrl._detector.required_silence_ms(),
        **ctrl.debug_state(),
    )
    if timed_out and mode != WAKE:
        ctrl.status.emit("That was a long one. Sending what I have.")

    if (
        mode == WAKE
        and ctrl._openwake is not None
        and (ctrl._turn_busy or ctrl._confirm_pending)
    ):
        ctrl._emit_control(pcm)
        return
    if mode in (DICTATE, WAKE):
        # Keep listening. For dictation the pause was a breath, not the end;
        # for wake, clips are filtered after transcription.
        ctrl._emit_utterance(pcm, mode)
        return
    if mode != CONVERSATION:
        return

    if ctrl._discard_barge_clip:
        ctrl._clear_barge_clip()
        if ctrl._speaking:
            # Speech started while she was talking, but playback was never
            # cut. That is her own voice coming back through the speakers,
            # not someone talking over her. STT on it would hear her "yes"
            # or "stop" as a decision.
            ctrl.trace.record_always("echo_discarded", **ctrl.debug_state())
            return
        if ctrl._barge_in_as_turn:
            ctrl.trace.record_always(
                "barge_turn", seconds=ctrl._seconds(pcm), **ctrl.debug_state()
            )
            ctrl._emit_turn(pcm)
            return
        ctrl.trace.record_always("barge_control", **ctrl.debug_state())
        ctrl._emit_control(pcm)
        return

    if not ctrl._listening:
        if ctrl._speaking and not held_onset:
            # Her own voice arriving back through the speakers, or a clip
            # that started while she was speaking. The user did not take
            # the floor. Barge-in, when it was that, already left above.
            ctrl.trace.record_always("echo_discarded", **ctrl.debug_state())
            return
        # Busy or awaiting, and this clip is his. The orchestrator
        # folds it in if the model has not started, and queues it if
        # she has already begun to answer.
        ctrl.trace.record_always("mid_turn_follow", **ctrl.debug_state())
        ctrl._emit_held(pcm)
        return

    ctrl._emit_turn(pcm)


def should_hold_barge_join(ctrl: Any, *, timed_out: bool) -> bool:
    """True when the first pause after a headset barge-in is still short."""
    if timed_out or not ctrl._discard_barge_clip or not ctrl._barge_in_as_turn:
        return False
    if not ctrl._barge_join_pending or ctrl._barge_join_ms <= 0:
        return False
    voiced_fn = getattr(ctrl._detector, "voiced_ms", None)
    if callable(voiced_fn) and int(voiced_fn()) > _BARGE_JOIN_MAX_VOICED_MS:
        ctrl._barge_join_pending = False
        return False
    trailing_fn = getattr(ctrl._detector, "trailing_silence_ms", None)
    trailing_ms = int(trailing_fn()) if callable(trailing_fn) else 0
    if trailing_ms >= ctrl._barge_join_ms:
        return False
    resume = getattr(ctrl._detector, "resume_after_pause", None)
    if callable(resume):
        resume()
    first_hold = not ctrl._barge_join_held
    ctrl._barge_join_held = True
    if first_hold:
        ctrl.trace.record(
            "barge_join_hold",
            trailing_ms=trailing_ms,
            join_ms=ctrl._barge_join_ms,
            **ctrl.debug_state(),
        )
    return True


def should_hold_for_smart_turn(ctrl: Any, *, timed_out: bool) -> bool:
    """True when Smart Turn says this pause is mid-thought, keep listening."""
    if timed_out or ctrl._mode != CONVERSATION:
        return False
    if ctrl._smart_turn is None:
        return False
    if ctrl._discard_barge_clip and ctrl._barge_join_pending:
        return False
    if not ctrl._listening:
        return False
    trailing_fn = getattr(ctrl._detector, "trailing_silence_ms", None)
    trailing_ms = int(trailing_fn()) if callable(trailing_fn) else 0
    if ctrl._end_silence_ms > 0 and trailing_ms >= max(0, ctrl._end_silence_ms - 100):
        return False
    peeked = ctrl.recorder.peek() if hasattr(ctrl.recorder, "peek") else b""
    if ctrl._too_short(peeked, _MIN_UTTERANCE_S):
        return False
    if not getattr(ctrl._smart_turn, "run_off_ui", False):
        try:
            result = ctrl._smart_turn.predict(
                peeked,
                sample_rate=ctrl.recorder.sample_rate,
                channels=ctrl.recorder.channels,
            )
        except Exception:
            log.exception("Smart Turn failed")
            ctrl.trace.record_always("smart_turn_error", **ctrl.debug_state())
            return False
        complete = bool(result.get("complete"))
        ctrl.trace.record_always(
            "smart_turn",
            complete=complete,
            p=result.get("probability"),
            seconds=ctrl._seconds(peeked),
            **ctrl.debug_state(),
        )
        if complete:
            return False
        resume = getattr(ctrl._detector, "resume_after_pause", None)
        if callable(resume):
            resume()
        return True

    resume = getattr(ctrl._detector, "resume_after_pause", None)
    if ctrl._smart_turn_inflight:
        if callable(resume):
            resume()
        return True
    ctrl._smart_turn_gen += 1
    gen = ctrl._smart_turn_gen
    ctrl._smart_turn_inflight = True
    if callable(resume):
        resume()
    model = ctrl._smart_turn
    rate = ctrl.recorder.sample_rate
    channels = ctrl.recorder.channels
    secs = ctrl._seconds(peeked)
    pool = ctrl._smart_turn_pool_box[0]
    if pool is None:
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="arelis-smart-turn")
        ctrl._smart_turn_pool_box[0] = pool

    def _predict_bg() -> None:
        try:
            res = model.predict(peeked, sample_rate=rate, channels=channels)
            payload: tuple[Any, float, BaseException | None] = (res, secs, None)
        except BaseException as exc:
            payload = (None, secs, exc)
        try:
            ctrl._smart_turn_done.emit(gen, payload)
        except RuntimeError:
            pass

    pool.submit(_predict_bg)
    return True


def on_smart_turn_done(ctrl: Any, gen: int, payload: object) -> None:
    if (
        gen != ctrl._smart_turn_gen
        or not ctrl._smart_turn_inflight
        or ctrl._mode != CONVERSATION
        or not ctrl._listening
    ):
        return
    ctrl._smart_turn_inflight = False
    result, secs, exc = cast(tuple[Any, float, BaseException | None], payload)
    if exc is not None:
        log.warning("Smart Turn failed: %s", exc)
        ctrl.trace.record_always("smart_turn_error", **ctrl.debug_state())
        ctrl._finalize_speech_ended(timed_out=False)
        return
    complete = bool(result.get("complete"))
    ctrl.trace.record_always(
        "smart_turn",
        complete=complete,
        p=result.get("probability"),
        seconds=secs,
        **ctrl.debug_state(),
    )
    if complete:
        ctrl._finalize_speech_ended(timed_out=False)


def emit_turn(ctrl: Any, pcm: bytes) -> None:
    if ctrl._too_short(pcm, _MIN_UTTERANCE_S):
        return
    ctrl._awaiting_turn = True
    ctrl._turn_watchdog.start(_AWAITING_TURN_TIMEOUT_MS)
    ctrl._sync_listening()
    ctrl.utterance.emit(pcm, ctrl.recorder.sample_rate, ctrl.recorder.channels, "turn")


def emit_utterance(ctrl: Any, pcm: bytes, mode: str) -> None:
    minimum = _MIN_WAKE_UTTERANCE_S if mode == WAKE else _MIN_UTTERANCE_S
    if ctrl._too_short(pcm, minimum):
        if mode == WAKE:
            ctrl.trace.record_always(
                "wake_drop",
                reason="too_short",
                seconds=round(ctrl._seconds(pcm), 3),
                **ctrl.debug_state(),
            )
        return
    deliver = "wake" if mode == WAKE else "dictate"
    ctrl.utterance.emit(pcm, ctrl.recorder.sample_rate, ctrl.recorder.channels, deliver)


def emit_held(ctrl: Any, pcm: bytes) -> None:
    """Speech during an awaiting or busy turn, while she is quiet."""
    if ctrl._too_short(pcm, _MIN_UTTERANCE_S):
        return
    ctrl.utterance.emit(
        pcm, ctrl.recorder.sample_rate, ctrl.recorder.channels, "follow"
    )


def emit_control(ctrl: Any, pcm: bytes) -> None:
    """STT for a clip captured while she was speaking. Not a new ask."""
    if ctrl._too_short(pcm, _MIN_UTTERANCE_S):
        return
    ctrl.utterance.emit(
        pcm, ctrl.recorder.sample_rate, ctrl.recorder.channels, "control"
    )


def too_short(ctrl: Any, pcm: bytes, minimum: float) -> bool:
    return ctrl._seconds(pcm) < minimum


def pcm_seconds(ctrl: Any, pcm: bytes) -> float:
    return duration_seconds(
        pcm, sample_rate=ctrl.recorder.sample_rate, channels=ctrl.recorder.channels
    )
