"""Tests for anti-aliased resampling, PCM decoding, and streaming Silero VAD."""

from __future__ import annotations

import numpy as np

from arelis.voice.silero_vad import (
    FRAME_SAMPLES,
    TARGET_SR,
    SileroOnnxVad,
    int16_pcm_to_float32,
    resample_to_16k,
    silero_available,
)


def _tone(freq_hz: float, sr: int, seconds: float = 0.5) -> np.ndarray:
    t = np.arange(int(sr * seconds), dtype=np.float64) / float(sr)
    return np.sin(2.0 * np.pi * freq_hz * t).astype(np.float32)


def test_resample_48k_rejects_14khz_alias_and_preserves_speech() -> None:
    sr = 48000
    speech = _tone(1000.0, sr)
    alias_hi = _tone(14000.0, sr)

    out_speech = resample_to_16k(speech, sr)
    out_alias = resample_to_16k(alias_hi, sr)

    assert out_speech.dtype == np.float32
    assert out_speech.size == speech[::3].size
    rms_speech = float(np.sqrt(np.mean(out_speech[100:-100] ** 2)))
    rms_alias = float(np.sqrt(np.mean(out_alias[100:-100] ** 2)))
    assert rms_speech > 0.69  # 1/sqrt(2) ~= 0.707, < 0.2 dB loss
    assert rms_alias < 1e-3  # > 57 dB rejection (vs 0.707 with naive [::3])


def test_resample_dc_invariance_and_fractional_44100_antialias() -> None:
    dc = np.ones(4800, dtype=np.float32) * 0.42
    out_dc = resample_to_16k(dc, 48000)
    assert np.allclose(out_dc, 0.42, atol=1e-5)

    hi_44k = _tone(14000.0, 44100)
    out_44k = resample_to_16k(hi_44k, 44100)
    rms_44k = float(np.sqrt(np.mean(out_44k[100:-100] ** 2)))
    assert rms_44k < 0.02

    assert resample_to_16k(np.zeros(0, dtype=np.float32), 48000).size == 0
    assert resample_to_16k(dc, 0).size == 0
    same = resample_to_16k(dc, TARGET_SR)
    assert same is not None and np.allclose(same, dc)


def test_int16_pcm_to_float32_mono_stereo_and_odd_tail() -> None:
    # Trailing odd byte is ignored cleanly without slicing copy.
    raw = np.array([16384, -16384, 32767], dtype="<i2").tobytes() + b"\x7f"
    mono = int16_pcm_to_float32(raw, channels=1)
    assert mono.dtype == np.float32
    assert mono.shape == (3,)
    assert np.allclose(mono, [0.5, -0.5, 32767.0 / 32768.0], atol=1e-5)

    stereo_raw = np.array([16384, 0, -16384, 16384], dtype="<i2").tobytes()
    stereo = int16_pcm_to_float32(stereo_raw, channels=2)
    assert stereo.dtype == np.float32
    assert np.allclose(stereo, [0.25, 0.0], atol=1e-5)
    assert int16_pcm_to_float32(b"\x01", channels=1).size == 0


def test_silero_vad_ignores_filtered_14khz_hf_whine_when_model_present() -> None:
    if not silero_available():
        return
    vad = SileroOnnxVad()
    hf_48k = _tone(14000.0, 48000, seconds=0.8) * 0.5
    filtered_16k = resample_to_16k(hf_48k, 48000)

    # Feed unaligned chunk sizes to verify buffering + reset determinism.
    probs_a = vad.push(filtered_16k[: FRAME_SAMPLES + 123])
    probs_a.extend(vad.push(filtered_16k[FRAME_SAMPLES + 123 :]))
    assert len(probs_a) == filtered_16k.size // FRAME_SAMPLES
    assert max(probs_a) < 0.05

    vad.reset()
    probs_b = vad.push(filtered_16k)
    assert np.allclose(probs_a, probs_b, atol=1e-6)
