"""Tests for Qwen4 <-> Arelis embodied presence (inline somatic cues, event dispatch, prompt)."""

from __future__ import annotations

from types import SimpleNamespace

from arelis.core.embodiment import (
    SomaticCue,
    SomaticCueParser,
    embodiment_prompt_line,
    strip_somatic_cues,
)
from arelis.core.events import Event, EventType


def test_strip_somatic_cues_extracts_mood_gaze_aura_without_leakage() -> None:
    raw = (
        "[presence: warm] Good evening. "
        "[presence: curious, gaze=tree, aura=0.9] Let's look at the orbit together."
    )
    clean, cues = strip_somatic_cues(raw)
    assert clean == "Good evening. Let's look at the orbit together."
    assert cues == [
        SomaticCue(mood="warm", gaze=None, aura=None),
        SomaticCue(mood="curious", gaze="tree", aura=0.9),
    ]


def test_streaming_parser_handles_single_char_chunks_and_aliases() -> None:
    raw = "[mood: smiling, look=orbit, energy=1.25] Hey [expr: teasing] there!"
    parser = SomaticCueParser()
    out_parts: list[str] = []
    cues: list[SomaticCue] = []
    for ch in raw:
        piece, found = parser.feed(ch)
        out_parts.append(piece)
        cues.extend(found)
    tail, tail_cues = parser.flush()
    out_parts.append(tail)
    cues.extend(tail_cues)

    assert "".join(out_parts) == "Hey there!"
    assert cues == [
        SomaticCue(mood="warm", gaze="tree", aura=1.25),
        SomaticCue(mood="playful", gaze=None, aura=None),
    ]


def test_streaming_parser_preserves_normal_brackets_with_zero_buffering() -> None:
    parser = SomaticCueParser()
    for sample in (
        "See [1] and [TODO] for details.",
        "Markdown [link](https://example.com) stays intact.",
        "Array [1, 2, 3] and unclosed [brace",
    ):
        p = SomaticCueParser()
        out, cues = p.feed(sample)
        rem, rem_cues = p.flush()
        assert out + rem == sample
        assert cues == [] and rem_cues == []

    # Verify non-matching bracket emits immediately without waiting for ']'
    immediate, cues = parser.feed("item [1")
    assert immediate == "item [1"
    assert cues == []


def test_aura_clamped_and_unknown_values_ignored() -> None:
    clean, cues = strip_somatic_cues("[presence: awe, aura=9.9] Wow [presence: unknown_only]!")
    assert clean == "Wow !"
    assert cues == [SomaticCue(mood="awe", gaze=None, aura=1.5)]


def test_embodiment_prompt_line_respects_config_opt_out() -> None:
    assert "Embodied presence:" in embodiment_prompt_line({})
    assert embodiment_prompt_line({"agent": {"embodiment_cues": False}}) == ""


def test_event_host_dispatches_avatar_presence_to_persona_panel() -> None:
    from arelis.ui.event_host import dispatch_event

    recorded: list[dict[str, object]] = []

    class _FakePanel:
        def set_presence(self, *, mood=None, gaze=None, aura=None) -> None:
            recorded.append({"mood": mood, "gaze": gaze, "aura": aura})

    win = SimpleNamespace(persona_panel=_FakePanel())
    dispatch_event(
        win,
        Event(EventType.AVATAR_PRESENCE, {"mood": "playful", "gaze": "tree", "aura": 0.85}),
    )
    assert recorded == [{"mood": "playful", "gaze": "tree", "aura": 0.85}]
