"""Tests for Kokoro lazy single-voice loading, phoneme cache, and short-phrase audio cache."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from arelis.voice import kokoro_tts as kt


def test_load_voice_pack_loads_only_requested_voice(tmp_path: Path) -> None:
    pack = tmp_path / "voices.npz"
    np.savez(
        pack,
        af_heart=np.ones((4, 1, 256), dtype=np.float32),
        bf_emma=np.full((4, 1, 256), 2.0, dtype=np.float32),
        zf_xiaobei=np.full((4, 1, 256), 3.0, dtype=np.float32),
    )

    loaded = kt._load_voice_pack(pack, "af_heart")
    assert list(loaded.keys()) == ["af_heart"]
    assert loaded["af_heart"].shape == (4, 1, 256)

    with pytest.raises(kt.KokoroUnavailableError, match="missing_voice"):
        kt._load_voice_pack(pack, "missing_voice")


def test_phonemize_cache_deduplicates_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    kt.clear_kokoro_caches()
    calls: list[str] = []

    class _FakeBackend:
        def phonemize(self, items: list[str], strip: bool = True) -> list[str]:
            del strip
            calls.append(items[0])
            return ["həloʊ"]

    monkeypatch.setattr(kt, "_configure_espeak", lambda: None)
    monkeypatch.setitem(kt._ESPEAK_BACKENDS, "en-us", _FakeBackend())

    p1 = kt._phonemize("hello world", "en-us")
    p2 = kt._phonemize("hello world", "en-us")
    assert p1 == p2 == "həloʊ"
    assert len(calls) == 1

    kt.clear_kokoro_caches()
    p3 = kt._phonemize("hello world", "en-us")
    assert p3 == "həloʊ"
    assert len(calls) == 2


def test_short_phrase_cache_hits_isolates_variants_and_skips_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kt.clear_kokoro_caches()
    pack = tmp_path / "voices.npz"
    np.savez(
        pack,
        af_heart=np.ones((16, 1, 256), dtype=np.float32),
        bf_emma=np.full((16, 1, 256), 2.0, dtype=np.float32),
    )
    model = tmp_path / "kokoro.onnx"
    model.write_bytes(b"fake-onnx")

    runs: list[float] = []

    class _FakeSession:
        def run(self, _outs, feeds):
            spd = float(np.asarray(feeds["speed"]).reshape(-1)[0])
            runs.append(spd)
            t = np.linspace(0.0, 0.25, 6000, dtype=np.float32)
            return [np.sin(2.0 * np.pi * (440.0 * spd) * t) * 0.5]

    synth = kt.KokoroSynthesizer(model_path=model, voices_path=pack, allow_download=False)
    synth._session = _FakeSession()
    synth._input_names = {"input_ids", "style", "speed"}
    synth._voices = kt._load_voice_pack(pack, "af_heart")

    monkeypatch.setattr(kt, "_configure_espeak", lambda: None)
    monkeypatch.setattr(kt, "_phonemize", lambda text, lang: "həloʊ")

    wav1 = tmp_path / "a.wav"
    wav2 = tmp_path / "b.wav"
    synth.synthesize("On it.", wav1)
    synth.synthesize("On it.", wav2)
    assert len(runs) == 1  # second call hit _SHORT_AUDIO_CACHE
    assert wav1.read_bytes() == wav2.read_bytes()

    # Changing speed or voice must miss cleanly.
    synth.speed = 1.25
    wav3 = tmp_path / "c.wav"
    synth.synthesize("On it.", wav3)
    assert len(runs) == 2
    assert wav3.read_bytes() != wav1.read_bytes()

    synth.voice = "bf_emma"
    wav4 = tmp_path / "d.wav"
    synth.synthesize("On it.", wav4)
    assert len(runs) == 3

    # Phrases > 64 chars must bypass short-phrase cache.
    long_text = "This is a deliberately long scientific sentence exceeding sixty four characters."
    assert len(long_text) > 64
    synth.synthesize(long_text, tmp_path / "long1.wav")
    synth.synthesize(long_text, tmp_path / "long2.wav")
    assert len(runs) == 5


def test_real_kokoro_cached_phrase_matches_cold_bytes(tmp_path: Path) -> None:
    if not (kt.kokoro_files_present() and kt.g2p_available() and kt.importlib_ok("onnxruntime")):
        return
    kt.clear_kokoro_caches()
    synth = kt.KokoroSynthesizer(allow_download=False)
    cold = tmp_path / "cold.wav"
    cached = tmp_path / "cached.wav"
    synth.synthesize("Done.", cold)
    synth.synthesize("Done.", cached)
    assert cold.read_bytes() == cached.read_bytes()
    assert len(synth._voices) == 1  # only default voice read at boot
