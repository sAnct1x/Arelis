"""Loudness envelope for a spoken WAV clip. No speakers involved."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np


def _envelope(path: Path):
    from arelis.ui.audio import wav_loudness_envelope

    return wav_loudness_envelope(path)


def _write_pcm(path: Path, samples: np.ndarray, rate: int = 24000) -> None:
    frames = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(frames.tobytes())


def test_a_loud_half_reads_high_and_a_silent_half_reads_near_zero(tmp_path: Path):
    """RMS across the clip follows the loud half and stays quiet in the silent half."""
    rate = 24000
    loud = 0.6 * np.sin(2 * np.pi * 220 * np.arange(rate) / rate)
    silent = np.zeros(rate)
    path = tmp_path / "half.wav"
    _write_pcm(path, np.concatenate([loud, silent]), rate)
    env = _envelope(path)
    assert env is not None
    assert env.ndim == 1
    mid = len(env) // 2
    assert float(np.median(env[:mid])) > 0.5
    assert float(np.median(env[mid:])) < 0.05


def test_speech_player_uses_precomputed_envelope_without_reading_disk(
    qt_app, tmp_path: Path, monkeypatch
) -> None:
    from arelis.ui import audio as audio_mod

    clip = tmp_path / "reply.wav"
    _write_pcm(clip, np.zeros(2400), 24000)

    def _boom(_path):
        raise AssertionError("wav_loudness_envelope should not run on GUI thread")

    monkeypatch.setattr(audio_mod, "wav_loudness_envelope", _boom)
    player = audio_mod.SpeechPlayer()
    if not player.available():
        return
    env = np.array([0.25, 0.75], dtype=np.float32)
    player.enqueue(clip, 1, envelope=env)
    assert player._level_env is env
    player.stop()


