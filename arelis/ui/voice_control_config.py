"""Configuration, output-device lookup, and state helpers for VoiceController."""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arelis.ui.audio import current_output_labels
from arelis.voice.barge_in import barge_in_armed, parse_barge_in_mode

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


@dataclass
class VoiceControllerConfig:
    """Normalized settings derived from the ``voice`` and ``agent`` config sections."""

    wake_enabled: bool
    barge_in_mode: str
    output_device_hint: str
    barge_in_as_turn: bool
    barge_join_ms: int
    smart_turn_on: bool
    smart_turn_path: str
    smart_turn_threshold: float
    smart_turn_download: bool
    expect_smart_turn: bool
    end_silence_ms: int
    speculate_preflight: bool
    vad_backend: str
    vad_threshold: float
    vad_end_threshold: float
    vad_onset_ms: int
    silero_model_path: str
    vad_allow_download: bool
    wake_threshold: float
    wake_model_path: str
    wake_cooldown_ms: int
    wake_engine: str
    detector_defaults: dict[str, Any]
    wake_detector_defaults: dict[str, Any]
    sample_rate: int
    input_device_hint: str


def parse_voice_controller_config(config: dict[str, Any]) -> VoiceControllerConfig:
    """Parse ``config`` into normalized VoiceController defaults."""
    voice = config.get("voice", {})
    conversation = voice.get("conversation", {})
    wake_cfg = voice.get("wake") or {}
    wake_enabled = bool(wake_cfg.get("enabled", True))
    # headset | always | off. Default headset: arm playback interrupts
    # only when the output is a headset. Legacy true/false map to
    # always/off so an existing config.local.yaml keeps its meaning.
    barge_in_mode = parse_barge_in_mode(conversation.get("barge_in", "headset"))
    output_device_hint = str(voice.get("output_device") or "")
    # Headset default: talking over her is the next turn, not soup-as-control.
    # Speakers set barge_in_as_turn false (or barge_in off) to keep the old clip.
    barge_in_as_turn = bool(conversation.get("barge_in_as_turn", True))
    barge_join_ms = max(0, int(conversation.get("barge_join_ms", _BARGE_JOIN_MS)))

    smart_cfg = conversation.get("smart_turn")
    if isinstance(smart_cfg, dict):
        smart_turn_on = bool(smart_cfg.get("enabled", True))
        smart_turn_path = str(smart_cfg.get("model_path") or "").strip()
        smart_turn_threshold = float(smart_cfg.get("threshold", 0.5))
        smart_turn_download = bool(smart_cfg.get("allow_download", True))
    elif smart_cfg is False:
        smart_turn_on = False
        smart_turn_path = ""
        smart_turn_threshold = 0.5
        smart_turn_download = False
    else:
        # Key omitted: use a local file if present, never download.
        # Production yaml sets conversation.smart_turn.allow_download.
        smart_turn_on = True
        smart_turn_path = ""
        smart_turn_threshold = 0.5
        smart_turn_download = False

    from arelis.paths import models_dir

    smart_model_path = (
        Path(smart_turn_path)
        if smart_turn_path
        else models_dir() / "smart_turn" / "smart-turn-v3.2-cpu.onnx"
    )
    expect_smart_turn = bool(
        smart_turn_on and (smart_turn_download or smart_model_path.is_file())
    )

    # Smart Turn asks after a short pause. Without it, keep the longer
    # adaptive windows so last words are not chopped. Yaml may list the
    # Smart Turn windows (280 ms); floor those when the ONNX is missing.
    default_silence = 600 if expect_smart_turn else 900
    default_short = 500 if expect_smart_turn else 550
    silence_ms = int(conversation.get("silence_ms", default_silence))
    short_silence_ms = int(conversation.get("short_silence_ms", default_short))
    # Trailing silence after real speech that ends a conversation turn.
    # Slow talkers pause mid-thought, so this is a ceiling that Smart Turn
    # cannot keep the turn open past, and the floor when Smart Turn is off.
    end_silence_ms = max(0, int(conversation.get("end_silence_ms", DEFAULT_END_SILENCE_MS)))
    if not expect_smart_turn:
        silence_ms = max(silence_ms, 900, end_silence_ms)
        short_silence_ms = max(short_silence_ms, 550, end_silence_ms)
    else:
        silence_ms = max(silence_ms, 550)
        short_silence_ms = max(short_silence_ms, 450)
        if end_silence_ms > 0:
            silence_ms = min(silence_ms, end_silence_ms)
            short_silence_ms = min(short_silence_ms, end_silence_ms)

    agent = config.get("agent") or {}
    speculate_preflight = bool(agent.get("voice_speculate_preflight", True))
    vad_cfg = voice.get("vad") or {}
    vad_backend = str(vad_cfg.get("backend") or "silero").strip().lower()
    vad_threshold = float(vad_cfg.get("threshold", 0.5))
    vad_end_threshold = float(vad_cfg.get("end_threshold", 0.0) or 0.0)
    vad_onset_ms = int(vad_cfg.get("onset_ms", 160))
    silero_model_path = str(vad_cfg.get("model_path") or "").strip()
    vad_allow_download = bool(vad_cfg.get("allow_download", True))

    # openWakeWord idle engine (M2). whisper = legacy energy+STT wake clips.
    # auto -> openwakeword when models/wake/hey_arelis.onnx exists.
    raw_engine = str(wake_cfg.get("engine") or "auto").strip().lower()
    wake_threshold = float(wake_cfg.get("threshold", 0.5))
    wake_model_path = str(wake_cfg.get("model_path") or "").strip()
    wake_cooldown_ms = int(wake_cfg.get("cooldown_ms", 1500))
    if raw_engine == "auto":
        from arelis.paths import models_dir

        wake_path = (
            Path(wake_model_path)
            if wake_model_path
            else models_dir() / "wake" / "hey_arelis.onnx"
        )
        if wake_path.is_file():
            from arelis.voice.openwake import openwake_available

            wake_engine = (
                "openwakeword" if openwake_available(wake_path) else "whisper"
            )
        else:
            wake_engine = "whisper"
    else:
        wake_engine = raw_engine

    detector_defaults: dict[str, Any] = {
        "silence_ms": silence_ms,
        # Adaptive end-point: short commands end sooner; long thoughts keep
        # silence_ms. Wake disables this by setting short == silence.
        "short_silence_ms": short_silence_ms,
        "short_utterance_ms": int(conversation.get("short_utterance_ms", 2800)),
        "speech_level": float(conversation.get("speech_level", 0.02)),
        "max_utterance_s": int(conversation.get("max_utterance_s", 60)),
        "speech_threshold": vad_threshold,
        "end_threshold": vad_end_threshold,
        "onset_ms": vad_onset_ms,
        "end_silence_ms": end_silence_ms,
        "silero_model_path": silero_model_path,
    }
    # Wake listen is pickier: ambient noise must not queue Whisper ahead of
    # real conversation turns (STT is single-threaded under a lock).
    # Cap wake clips short -- a stuck VAD used to dump multi-minute buffers
    # into Whisper, which hallucinated junk and never matched the wake.
    wake_silence = int(wake_cfg.get("silence_ms", 500))
    wake_detector_defaults: dict[str, Any] = {
        **detector_defaults,
        "silence_ms": wake_silence,
        "short_silence_ms": wake_silence,
        "end_silence_ms": 0,
        "speech_level": float(wake_cfg.get("speech_level", 0.03)),
        "max_utterance_s": int(wake_cfg.get("max_utterance_s", 8)),
    }

    return VoiceControllerConfig(
        wake_enabled=wake_enabled,
        barge_in_mode=barge_in_mode,
        output_device_hint=output_device_hint,
        barge_in_as_turn=barge_in_as_turn,
        barge_join_ms=barge_join_ms,
        smart_turn_on=smart_turn_on,
        smart_turn_path=smart_turn_path,
        smart_turn_threshold=smart_turn_threshold,
        smart_turn_download=smart_turn_download,
        expect_smart_turn=expect_smart_turn,
        end_silence_ms=end_silence_ms,
        speculate_preflight=speculate_preflight,
        vad_backend=vad_backend,
        vad_threshold=vad_threshold,
        vad_end_threshold=vad_end_threshold,
        vad_onset_ms=vad_onset_ms,
        silero_model_path=silero_model_path,
        vad_allow_download=vad_allow_download,
        wake_threshold=wake_threshold,
        wake_model_path=wake_model_path,
        wake_cooldown_ms=wake_cooldown_ms,
        wake_engine=wake_engine,
        detector_defaults=detector_defaults,
        wake_detector_defaults=wake_detector_defaults,
        sample_rate=int(voice.get("stt", {}).get("sample_rate", 16000)),
        input_device_hint=str(voice.get("input_device") or ""),
    )


def apply_smart_turn_loaded(ctrl: Any, analyzer: object) -> None:
    """Handle background Smart Turn model load completion on the Qt thread."""
    if ctrl._smart_turn is not None:
        return
    if analyzer is not None:
        ctrl._smart_turn = analyzer
        ctrl.trace.record("smart_turn_ready", **ctrl.debug_state())
        return
    if ctrl._expect_smart_turn:
        ctrl._expect_smart_turn = False
        silence_ms = max(
            int(ctrl._detector_defaults["silence_ms"]), 900, ctrl._end_silence_ms
        )
        short_ms = max(
            int(ctrl._detector_defaults["short_silence_ms"]),
            550,
            ctrl._end_silence_ms,
        )
        ctrl._detector_defaults["silence_ms"] = silence_ms
        ctrl._detector_defaults["short_silence_ms"] = short_ms
        if ctrl._mode != WAKE and hasattr(ctrl._detector, "config"):
            ctrl._detector.config.silence_ms = silence_ms
            ctrl._detector.config.short_silence_ms = short_ms


def resolve_output_labels(ctrl: Any) -> tuple[str, str]:
    """Return cached or current output device ``(description, id)`` labels."""
    if ctrl._output_labels_override is not None:
        return ctrl._output_labels_override
    cached = ctrl._output_labels_cache
    now = time.monotonic()
    if cached is not None and (now - cached[0]) < _OUTPUT_LABEL_CACHE_S:
        return cached[1]
    vc_mod = sys.modules.get("arelis.ui.voice_control")
    lookup = getattr(vc_mod, "current_output_labels", current_output_labels)
    try:
        labels = lookup(ctrl._output_device_hint)
    except Exception as exc:
        log.warning("output device lookup failed: %s", exc)
        return "", ""
    ctrl._output_labels_cache = (now, labels)
    return labels


def barge_in_is_armed(ctrl: Any) -> bool:
    """True when playback VAD may interrupt her right now."""
    if ctrl._barge_in_mode == "always":
        return True
    if ctrl._barge_in_mode == "off":
        return False
    description, device_id = ctrl._resolve_output_labels()
    return barge_in_armed(ctrl._barge_in_mode, description, device_id)


def build_debug_state(ctrl: Any) -> dict[str, Any]:
    """The whole state vector, for the trace and for tests."""
    return {
        "mode": ctrl._mode,
        "listening": ctrl._listening,
        "turn_busy": ctrl._turn_busy,
        "awaiting": ctrl._awaiting_turn,
        "speaking": ctrl._speaking,
        "confirm_pending": ctrl._confirm_pending,
        "discard_barge": ctrl._discard_barge_clip,
        "barge_in": ctrl._barge_in_mode,
        "barge_armed": ctrl._barge_in_is_armed(),
        "barge_as_turn": ctrl._barge_in_as_turn,
        "mic": ctrl.recorder.is_recording(),
        "vad": ctrl._detector.speaking,
        "vad_backend": getattr(ctrl._detector, "backend", "energy"),
        "wake_engine": ctrl._wake_engine,
        "smart_turn": ctrl._smart_turn is not None,
    }
