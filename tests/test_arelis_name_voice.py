"""Tests for permanent Arelis pronunciation, Sherpa BPE hotwords, and wake/STT repair."""

from __future__ import annotations

from pathlib import Path

import pytest

from arelis.voice import kokoro_tts as kt
from arelis.voice.sherpa_stt import _encode_hotword_tokens, _hotwords_file, _load_token_vocab
from arelis.voice.stt import scrub_transcript
from arelis.voice.wake import match_wake


def test_kokoro_phonemize_injects_arelis_ipa(monkeypatch) -> None:
    calls: list[str] = []

    def fake_espeak(text: str, lang: str) -> str:
        calls.append(text)
        return "mock"

    monkeypatch.setattr(kt, "_configure_espeak", lambda: None)
    monkeypatch.setattr(kt, "_phonemize_espeak", fake_espeak)
    kt._PHONEME_CACHE.clear()

    out = kt._phonemize("Hey Arelis, I am Arelis.", "en-us")
    assert "əɹˈɛlɪs" in out
    assert out.count("əɹˈɛlɪs") == 2
    assert "æɹɛl" not in out
    assert calls


def test_sherpa_hotword_tokens_encode_without_embedded_markers(tmp_path: Path) -> None:
    tokens_txt = tmp_path / "pack" / "tokens.txt"
    tokens_txt.parent.mkdir(parents=True)
    vocab_entries = [
        "<blk> 0",
        "<sos/eos> 1",
        "<unk> 2",
        "▁ 3",
        "▁are 4",
        "he 5",
        "y 6",
        "ar 7",
        "el 8",
        "is 9",
        "g 10",
        "ma 11",
        "il 12",
    ]
    tokens_txt.write_text("\n".join(vocab_entries) + "\n", encoding="utf-8")
    vocab = _load_token_vocab(tokens_txt)
    encoded = _encode_hotword_tokens("hey arelis", vocab)
    assert encoded is not None
    # Embedded-marker token '▁are' must never be emitted directly into sherpa EncodeBase hotwords.
    assert "▁are" not in encoded.split()
    assert all(tok in vocab for tok in encoded.split())

    hw_path = _hotwords_file(tmp_path, tokens_path=tokens_txt)
    assert hw_path is not None and hw_path.is_file()
    lines = hw_path.read_text(encoding="utf-8").splitlines()
    assert encoded in lines


def test_wake_matches_phonetic_and_real_world_mishears_but_rejects_english_words() -> None:
    assert match_wake("Hey Aurelius, what time is it?") == "what time is it?"
    assert match_wake("Hey Uhrelliss, open Chrome") == "open Chrome"
    assert match_wake("Hey Erelies, stop") == "stop"
    assert match_wake("Hey Orellis") == ""
    assert match_wake("Hey Arelis, open Calculator") == "open Calculator"

    # Must still reject bare name and ordinary English speech after "Hey"
    assert match_wake("Arelis") is None
    assert match_wake("Aurelius") is None
    assert match_wake("Hey release the hounds") is None
    assert match_wake("Hey really?") is None
    assert match_wake("Hey realize that now") is None


def test_scrub_transcript_normalizes_addressed_arelis_variants_safely() -> None:
    assert scrub_transcript("Hey Aurelius, what time is it?") == "Hey Arelis, what time is it?"
    assert scrub_transcript("Goodbye Uhrelliss") == "Goodbye Arelis"
    assert scrub_transcript("uhrelliss open chrome") == "Arelis open chrome"
    # Proper historical / non-greeting uses remain untouched
    assert scrub_transcript("Marcus Aurelius was an emperor") == "Marcus Aurelius was an emperor"


def test_natural_clock_times_in_spoken_and_kokoro_text() -> None:
    from arelis.voice.speech_text import prepare_spoken_text

    spoken = prepare_spoken_text("It's 6:00 PM Eastern and 12:00 AM UTC.")
    assert "six PM" in spoken
    assert "twelve AM" in spoken
    assert "o'clock" not in spoken.lower()
    assert "zero zero" not in spoken.lower()

    kokoro_pre = kt.prepare_kokoro_text("It's 6:00 PM, Arelis.")
    assert "six PM" in kokoro_pre


def test_natural_clock_times_kokoro_phonemize() -> None:
    pytest.importorskip("espeakng_loader")
    kokoro_pre = kt.prepare_kokoro_text("It's 6:00 PM, Arelis.")
    ipa = kt._phonemize(kokoro_pre, "en-us")
    assert "zˈiəɹoʊ" not in ipa
    assert "əɹˈɛlɪs" in ipa


def test_classify_hangup_accepts_trailing_arelis_address_only() -> None:
    from arelis.core.confirm_speech import classify_hangup

    assert classify_hangup("Goodbye Arelis.")
    assert classify_hangup("Bye, Arelis")
    assert classify_hangup("Good night Arelis!")
    assert classify_hangup("That's all, Arelis.")
    assert not classify_hangup("Goodbye Arelis and open Chrome")
    assert not classify_hangup("I said goodbye to Bob")
