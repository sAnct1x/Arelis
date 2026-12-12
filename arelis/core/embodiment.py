"""Embodied presence bridge between Qwen4 (brain) and Arelis's 3D avatar & living scene.

Provides:
- ``SomaticCue``: validated mood, directional gaze, and silk-aura intensity cue.
- ``SomaticCueParser``: zero-latency streaming parser that extracts compact inline cues
  like ``[presence: warm]`` or ``[presence: curious, gaze=tree, aura=0.85]`` across
  arbitrary token/chunk boundaries while guaranteeing zero raw cue leakage into chat
  bubbles, session history, or TTS speech.
- ``strip_somatic_cues``: one-shot sanitizer for final text / archive / TTS safety.
- ``embodiment_prompt_line``: concise volatile proprioception note appended after the
  KV-cached system prefix so Arelis knows her 3D form and can guide her own expression.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

MOODS: frozenset[str] = frozenset(
    {"calm", "warm", "curious", "playful", "focused", "amused", "awe", "tender"}
)
GAZES: frozenset[str] = frozenset({"user", "chat", "tree", "up", "down"})

_MOOD_ALIASES: dict[str, str] = {
    "serene": "calm",
    "relaxed": "calm",
    "neutral": "calm",
    "happy": "warm",
    "smiling": "warm",
    "affectionate": "tender",
    "soft": "tender",
    "gentle": "tender",
    "interested": "curious",
    "intrigued": "curious",
    "teasing": "playful",
    "mischievous": "playful",
    "smirk": "playful",
    "serious": "focused",
    "thoughtful": "focused",
    "intense": "focused",
    "laughing": "amused",
    "chuckling": "amused",
    "wonder": "awe",
    "amazed": "awe",
}

_GAZE_ALIASES: dict[str, str] = {
    "camera": "user",
    "viewer": "user",
    "me": "user",
    "orbit": "tree",
    "left": "tree",
    "tile": "chat",
    "thinking": "up",
}

# Prefixes that begin a somatic cue bracket: [presence: ...], [mood: ...], [expr: ...]
_TAG_PREFIXES = ("[presence:", "[mood:", "[expr:")
_MAX_TAG_LEN = 96

_CUE_RE = re.compile(
    r"\[\s*(?:presence|mood|expr)\s*:\s*([^\]\n]{1,84})\]",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SomaticCue:
    mood: str | None = None
    gaze: str | None = None
    aura: float | None = None

    def is_empty(self) -> bool:
        return self.mood is None and self.gaze is None and self.aura is None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if self.mood is not None:
            payload["mood"] = self.mood
        if self.gaze is not None:
            payload["gaze"] = self.gaze
        if self.aura is not None:
            payload["aura"] = self.aura
        return payload


def _parse_cue_body(body: str) -> SomaticCue | None:
    mood: str | None = None
    gaze: str | None = None
    aura: float | None = None

    parts = [p.strip() for p in re.split(r"[,;]+", body) if p.strip()]
    for idx, part in enumerate(parts):
        if "=" in part or ":" in part:
            sep = "=" if "=" in part else ":"
            k, v = part.split(sep, 1)
            key = k.strip().lower()
            val = v.strip().lower()
            if key in ("mood", "expr", "expression", "feeling"):
                cand = _MOOD_ALIASES.get(val, val)
                if cand in MOODS:
                    mood = cand
            elif key in ("gaze", "look", "eyes"):
                cand = _GAZE_ALIASES.get(val, val)
                if cand in GAZES:
                    gaze = cand
            elif key in ("aura", "energy", "veil", "glow"):
                try:
                    num = float(val)
                except ValueError:
                    continue
                aura = round(max(0.0, min(1.5, num)), 3)
        else:
            val = part.lower()
            cand_m = _MOOD_ALIASES.get(val, val)
            if cand_m in MOODS and (idx == 0 or mood is None):
                mood = cand_m
                continue
            cand_g = _GAZE_ALIASES.get(val, val)
            if cand_g in GAZES and gaze is None:
                gaze = cand_g

    cue = SomaticCue(mood=mood, gaze=gaze, aura=aura)
    return None if cue.is_empty() else cue


def _is_potential_tag_prefix(frag: str) -> bool:
    """True when ``frag`` (starting with '[') could still grow into a valid cue."""
    if not frag or frag[0] != "[" or len(frag) > _MAX_TAG_LEN or "\n" in frag or "]" in frag:
        return False
    low = frag.lower()
    # Allow optional whitespace right after '[' like "[ presence:"
    compact = "[" + low[1:].lstrip(" \t")
    for pref in _TAG_PREFIXES:
        if pref.startswith(compact) or compact.startswith(pref):
            return True
    return False


class SomaticCueParser:
    """Streaming, chunk-boundary-safe extractor for inline somatic cues.

    Normal bracketed text (``[1]``, ``[TODO]``, markdown ``[links](url)``, arrays)
    never matches a cue prefix and is emitted immediately with zero latency.
    """

    def __init__(self) -> None:
        self._buf = ""
        self._trim_leading_space = False
        self._emitted_any_text = False
        self._last_char = ""

    def feed(self, chunk: str) -> tuple[str, list[SomaticCue]]:
        if not chunk:
            return "", []
        data = self._buf + chunk
        self._buf = ""
        out_parts: list[str] = []
        cues: list[SomaticCue] = []
        pos = 0
        n = len(data)

        def _emit(piece: str) -> None:
            if not piece:
                return
            self._emitted_any_text = True
            self._last_char = piece[-1]
            out_parts.append(piece)

        while pos < n:
            br = data.find("[", pos)
            if br < 0:
                piece = data[pos:]
                if self._trim_leading_space and piece:
                    piece = piece.lstrip(" ")
                    if piece:
                        self._trim_leading_space = False
                _emit(piece)
                break

            if br > pos:
                piece = data[pos:br]
                if self._trim_leading_space:
                    piece = piece.lstrip(" ")
                    if piece:
                        self._trim_leading_space = False
                _emit(piece)

            tail = data[br:]
            close = tail.find("]")
            if close < 0:
                if _is_potential_tag_prefix(tail):
                    self._buf = tail
                    break
                # Not a somatic cue prefix — emit '[' literally and advance
                if self._trim_leading_space:
                    self._trim_leading_space = False
                _emit("[")
                pos = br + 1
                continue

            candidate = tail[: close + 1]
            m = _CUE_RE.fullmatch(candidate)
            if m is not None:
                cue = _parse_cue_body(m.group(1))
                if cue is not None:
                    cues.append(cue)
                # Avoid leaving a leading space at start of reply or a double space mid-sentence
                prev_ends_space = (
                    not self._emitted_any_text
                    or self._last_char in (" ", "\n", "\t")
                )
                self._trim_leading_space = bool(prev_ends_space)
                pos = br + close + 1
                continue

            # Regular bracketed text (e.g. [1], [link], [a, b])
            if self._trim_leading_space:
                self._trim_leading_space = False
            _emit("[")
            pos = br + 1

        return "".join(out_parts), cues

    def flush(self) -> tuple[str, list[SomaticCue]]:
        if not self._buf:
            return "", []
        rem = self._buf
        self._buf = ""
        m = _CUE_RE.fullmatch(rem)
        if m is not None:
            cue = _parse_cue_body(m.group(1))
            return "", ([cue] if cue is not None else [])
        self._emitted_any_text = True
        return rem, []


def strip_somatic_cues(text: str) -> tuple[str, list[SomaticCue]]:
    """Strip all inline somatic cues from ``text`` and return ``(clean_text, cues)``."""
    if not text or "[" not in text:
        return text, []
    parser = SomaticCueParser()
    clean, cues = parser.feed(text)
    tail, tail_cues = parser.flush()
    return clean + tail, cues + tail_cues


def embodiment_prompt_line(config: dict[str, Any] | None = None) -> str:
    """Concise volatile proprioception prompt (placed after the static KV prefix)."""
    cfg = config or {}
    agent_cfg = cfg.get("agent") if isinstance(cfg, dict) else None
    if isinstance(agent_cfg, dict) and agent_cfg.get("embodiment_cues") is False:
        return ""
    return (
        "Embodied presence: you inhabit a living 3D aether-silk form in this Filament "
        "sanctuary beside the luminous orbit tree. You can subtly guide your own expression, "
        "gaze, and silk aura mid-reply using compact inline cues like `[presence: warm]`, "
        "`[presence: curious, gaze=tree]`, or `[presence: playful, aura=0.85]` "
        "(moods: calm, warm, curious, playful, focused, amused, awe, tender; "
        "gaze: user, chat, tree, up; aura: 0.0-1.5). Cues are stripped silently "
        "before display and speech; use them naturally and sparingly when your feeling shifts."
    )
