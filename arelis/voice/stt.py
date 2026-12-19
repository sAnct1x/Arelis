from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_MISSING_DEP = (
    "Speech recognition is not available. "
    'Install the voice extra: pip install -e ".[voice]"'
)

_WORD = re.compile(r"[a-z0-9]+", re.I)

# Whisper filler openers on short/noisy clips (YouTube-trained habits).
_HALLUCINATION_PREFIX = re.compile(
    r"(?is)^\s*(?:"
    r"(?:are you ready\??\s*)|"
    r"(?:thank you for watching\.?\s*)|"
    r"(?:thanks for watching\.?\s*)|"
    r"(?:please subscribe\.?\s*)|"
    r"(?:see you next time\.?\s*)|"
    r"(?:i'?ll see you in the next (?:video|one)\.?\s*)"
    r")+"
)

# Full-clip junk Whisper invents from burps, coughs, and barge-in of TTS.
_HALLUCINATION_CLIP = re.compile(
    r"(?is)^\s*(?:"
    r"(?:i(?:'m| am)?\s*[,.]?\s*)+a soldier[.!,]?\s*|"
    r"(?:i(?:'m| am) going to kill you[.!,]?\s*)+|"
    r"(?:thank you for watching[.!,]?\s*)+|"
    r"(?:thanks for watching[.!,]?\s*)+|"
    r"(?:please subscribe(?:\s+to\s+my\s+channel)?[.!,]?\s*)+|"
    r"(?:you[.!,]?\s*)+"
    r")\s*$"
)

# Mixed barge-in: peel the invented threat, keep "ok stop".
_HALLUCINATION_SPAN = re.compile(
    r"(?is)(?:^|\s+)(?:i(?:'m| am) going to kill you[.!,]?\s*)+"
)

# Barge-in of TTS often becomes a fake "I'm going to…" story, then the real cut.
_STOP_TAIL = re.compile(
    r"(?is)^(?P<lead>.+?)(?P<stop>(?:all\s+right|alright|ok(?:ay)?),?\s+stop)\s*$"
)

_STUTTER = re.compile(
    r"(?i)\b((?:i(?:'m)?|uh|um|ah|oh|like))(?:(?:\s*[,.]?\s+|\s+)\1)+\b"
)

# Isolated spoken fillers. Not "like" — that is also a real word.
_FILLER_TOKEN = re.compile(
    r"(?i)(?:^|(?<=\s))(?:uh+|um+|ah+|er+|eh+|hmm+)[,.]?(?=\s|$)"
)
_MULTI_SPACE = re.compile(r"\s{2,}")

# Tokens that belong to the wake phrase itself — not "jargon echo".
_WAKE_PROMPT_WORDS = frozenset(
    {
        "hey",
        "hi",
        "ok",
        "okay",
        "arelis",
        "airelyse",
        "airelease",
        "aurelis",
        "aurelyse",
        "arelyse",
        "arelys",
        "areliss",
        "arellis",
        "aerolyse",
        "orelis",
        "air",
        "elise",
        "elis",
        "a",
        "relis",
    }
)


def collapse_repeated_phrase(text: str) -> str:
    """Collapse 'Hello world. Hello world.' / doubled STT repeats into one."""
    raw = (text or "").strip()
    if not raw:
        return ""
    halves = re.match(
        r"(?is)^\s*(?P<a>.+?)\s*[.?!]?\s+(?P=a)\s*[.?!]?\s*$",
        raw,
    )
    if halves:
        return halves.group("a").strip()
    parts = re.split(r"(?<=[.?!])\s+", raw)
    if len(parts) >= 2:
        out: list[str] = []
        prev_norm = ""
        for part in parts:
            norm = re.sub(r"[^a-z0-9]+", "", part.lower())
            if norm and norm == prev_norm:
                continue
            out.append(part.strip())
            prev_norm = norm
        return " ".join(out).strip()
    return raw


def scrub_transcript(text: str) -> str:
    """Strip common Whisper junk and collapse accidental repeats."""
    raw = (text or "").strip()
    if not raw:
        return ""
    raw = _STUTTER.sub(r"\1", raw)
    raw = _FILLER_TOKEN.sub(" ", raw)
    raw = _MULTI_SPACE.sub(" ", raw).strip()
    raw = _HALLUCINATION_PREFIX.sub("", raw).strip()
    raw = _HALLUCINATION_SPAN.sub(" ", raw)
    raw = collapse_repeated_phrase(raw)
    raw = raw.strip(" ,.-")
    if _HALLUCINATION_CLIP.match(raw):
        return ""
    stop = _STOP_TAIL.match(raw)
    if stop is not None:
        lead = (stop.group("lead") or "").strip()
        if len(lead) >= 24 and re.match(r"(?i)^i(?:'m| am) going to\b", lead):
            return (stop.group("stop") or "stop").strip()
    from arelis.voice.wake import normalize_arelis_mentions

    return normalize_arelis_mentions(repair_stt_math_words(repair_stt_mail_words(raw)))


_IN_BOX = re.compile(r"(?i)\bin\s+box\b")
_EMILES = re.compile(r"(?i)\bemiles\b")
_EMILE = re.compile(r"(?i)\bemile\b")
_EMIL = re.compile(r"(?i)\bemil\b")
_ARELIS_RELIC = re.compile(
    r"(?i)\b(?:(?P<prefix>hey|hi|hello|ok|okay|thanks|thank\s+you|show(?:ing)?(?:\s+\w+)?|with|to|ask(?:ing)?|tell(?:ing)?|call(?:ed)?)\s+)"
    r"(?:a\s+relic|her\s+relic|a\s+relis|arilis|aurelis|arrelas|arellis)\b"
)
_BARE_ARELIS_MISS = re.compile(r"(?i)\b(?:arilis|aurelis|arrelas|arellis|airelyse|arelyse)\b")
_COMPOUND_SPLITS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bto\s+morrow\b"), "tomorrow"),
    (re.compile(r"(?i)\bto\s+night\b"), "tonight"),
    (re.compile(r"(?i)\bsome\s+one\b"), "someone"),
    (re.compile(r"(?i)\bany\s+one\b"), "anyone"),
    (re.compile(r"(?i)\bevery\s+one\b"), "everyone"),
    (re.compile(r"(?i)\bsign\s+wave(s?)\b"), r"sine wave\1"),
    (re.compile(r"(?i)\bhullo\b"), "Hello"),
)


_NUMBER_ATOM = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
    r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
    r"eighty|ninety|hundred|thousand|\d+(?:\.\d+)?)"
)
# Whisper-base greedy often hears "plus" as "Please" between numbers
# ("What's 2 Please 2?"). Same class of repair as email / inbox.
_PLEASE_PLUS = re.compile(
    rf"(?i)\b({_NUMBER_ATOM})\s+please\s+({_NUMBER_ATOM})\b"
)


def repair_stt_math_words(text: str) -> str:
    """Repair 'please' between numbers, a common plus/Please swap."""
    raw = text or ""
    if not raw:
        return ""
    return _PLEASE_PLUS.sub(r"\1 plus \2", raw)


def repair_stt_mail_words(text: str) -> str:
    """Repair common STT homophones, name mishears, and archaic splits.

    "email" often comes back as the French name Émile / Emil, "inbox" as two
    words, and "Arelis" after conversational verbs as "a relic". Repair here so
    skill, preflight, and the model all see the words the operator said.
    """
    raw = text or ""
    if not raw:
        return ""
    raw = _IN_BOX.sub("inbox", raw)
    raw = _EMILES.sub("emails", raw)
    raw = _EMILE.sub("email", raw)
    raw = _EMIL.sub("email", raw)
    raw = _ARELIS_RELIC.sub(
        lambda m: f"{m.group('prefix')} Arelis" if m.group("prefix") else "Arelis",
        raw,
    )
    raw = _BARE_ARELIS_MISS.sub("Arelis", raw)
    for pattern, repl in _COMPOUND_SPLITS:
        raw = pattern.sub(repl, raw)
    return raw


_STT_STOP = frozenset(
    {
        "about",
        "after",
        "again",
        "also",
        "and",
        "are",
        "because",
        "been",
        "before",
        "being",
        "but",
        "did",
        "does",
        "doing",
        "for",
        "from",
        "have",
        "into",
        "just",
        "like",
        "more",
        "not",
        "really",
        "said",
        "say",
        "some",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "very",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "with",
        "would",
        "your",
    }
)
_STT_PROTECTED_COMMON = frozenset(
    {
        "able",
        "back",
        "best",
        "both",
        "call",
        "came",
        "chat",
        "code",
        "come",
        "cool",
        "coal",
        "data",
        "days",
        "done",
        "down",
        "each",
        "even",
        "fact",
        "fast",
        "feel",
        "file",
        "find",
        "fine",
        "first",
        "full",
        "game",
        "give",
        "good",
        "great",
        "hand",
        "hard",
        "head",
        "hear",
        "heard",
        "help",
        "here",
        "high",
        "hold",
        "home",
        "idea",
        "info",
        "keep",
        "kind",
        "know",
        "last",
        "late",
        "left",
        "less",
        "life",
        "line",
        "list",
        "live",
        "long",
        "look",
        "lost",
        "made",
        "main",
        "make",
        "many",
        "mean",
        "middle",
        "might",
        "mind",
        "mode",
        "model",
        "most",
        "move",
        "much",
        "must",
        "name",
        "near",
        "need",
        "next",
        "nice",
        "none",
        "note",
        "once",
        "only",
        "open",
        "over",
        "page",
        "part",
        "past",
        "path",
        "plan",
        "play",
        "port",
        "post",
        "pretty",
        "pull",
        "push",
        "read",
        "real",
        "rest",
        "right",
        "room",
        "root",
        "rule",
        "same",
        "save",
        "seem",
        "seen",
        "send",
        "sent",
        "show",
        "side",
        "sign",
        "simple",
        "site",
        "size",
        "slow",
        "soon",
        "sort",
        "stay",
        "step",
        "stop",
        "sure",
        "take",
        "talk",
        "task",
        "team",
        "tell",
        "term",
        "test",
        "text",
        "time",
        "told",
        "took",
        "tool",
        "tree",
        "true",
        "turn",
        "type",
        "unit",
        "used",
        "user",
        "view",
        "wait",
        "walk",
        "wall",
        "want",
        "week",
        "well",
        "went",
        "will",
        "wind",
        "wire",
        "word",
        "work",
        "year",
    }
)
_STT_TOKEN = re.compile(r"[A-Za-z][A-Za-z']+")


def _consonant_key(word: str) -> str:
    """Rough spoken skeleton so Titan≈tighten and Europa≈rope."""
    raw = re.sub(r"[^a-z]", "", (word or "").lower())
    if len(raw) < 4:
        return ""
    raw = raw.replace("gh", "").replace("ph", "f").replace("ck", "k")
    key = re.sub(r"[aeiouy]+", "", raw)
    return key if len(key) >= 2 else ""


def recent_stt_vocab(messages: list[Any], *, limit: int = 8) -> list[str]:
    """Content words from the last few turns, newest first."""
    found: list[str] = []
    seen: set[str] = set()
    remaining = limit
    for item in reversed(list(messages or [])):
        role = getattr(item, "role", "") or ""
        if role not in {"assistant", "user"}:
            continue
        content = str(getattr(item, "content", "") or "")
        for token in _STT_TOKEN.findall(content):
            low = token.lower()
            if low in _STT_STOP or len(low) < 4 or low in seen:
                continue
            seen.add(low)
            found.append(token)
        remaining -= 1
        if remaining <= 0 or len(found) >= 48:
            break
    return found


def _stt_context_hit(heard: str, candidate: str) -> bool:
    a = heard.lower()
    b = candidate.lower()
    if a == b:
        return False
    if a in _STT_STOP or b in _STT_STOP or a in _STT_PROTECTED_COMMON:
        return False
    # Only repair toward proper nouns / capitalized entities from recent context,
    # never toward ordinary lowercase words that happen to share consonants.
    if not any(ch.isupper() for ch in candidate):
        return False
    if abs(len(a) - len(b)) > 4:
        return False
    key_a = _consonant_key(a)
    key_b = _consonant_key(b)
    if key_a and key_a == key_b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 4 and len(longer) >= 6 and shorter in longer:
        return True
    return False


def repair_stt_from_recent(text: str, messages: list[Any] | None) -> str:
    """Swap near-miss transcript words for proper nouns just said in this chat.

    Sherpa hears "tighten" / "your rope" after she said Titan and Europa.
    The model can often guess, but intent gates and the next turn cannot.
    Ambiguous hits stay as heard.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    vocab = recent_stt_vocab(messages or [])
    if not vocab:
        return raw
    vocab_lower = {w.lower(): w for w in vocab}
    if "europa" in vocab_lower:
        raw = re.sub(r"(?i)\byour\s+rope\b", vocab_lower["europa"], raw)
    parts = re.split(r"(\b[A-Za-z][A-Za-z']+\b)", raw)
    out: list[str] = []
    for part in parts:
        token = _STT_TOKEN.fullmatch(part)
        if token is None:
            out.append(part)
            continue
        heard = part
        low = heard.lower()
        if low in _STT_STOP or low in _STT_PROTECTED_COMMON or len(low) < 4:
            out.append(heard)
            continue
        hits = [word for word in vocab if _stt_context_hit(low, word)]
        names = {word.lower() for word in hits}
        if len(names) != 1:
            out.append(heard)
            continue
        out.append(hits[0])
    return "".join(out)


def looks_like_prompt_echo(text: str, prompt: str) -> bool:
    """True when Whisper mostly regurgitated initial_prompt instead of speech.

    Short/noisy clips often come back as the bias prompt ("Arelis,
    ComfyUI, Whisper") rather than what the user said.

    Never treats a compound wake phrase as echo, the prompt is *supposed* to
    bias toward "Hey Arelis", and scrubbing that broke wake entirely.
    """
    from arelis.voice.wake import match_wake

    heard = (text or "").strip()
    seed = (prompt or "").strip()
    if not heard or not seed:
        return False

    rem = match_wake(heard)
    # "Hey Arelis" with no command is a successful wake transcript, not echo.
    if rem is not None and not rem.strip():
        return False

    prompt_words = {w.lower() for w in _WORD.findall(seed)}
    jargon = prompt_words - _WAKE_PROMPT_WORDS
    # Wake-only prompts ("Hey Arelis.") have no jargon to echo-detect with.
    if len(jargon) < 2:
        return False

    # If there was a wake + remainder, judge the remainder (the command).
    check = rem.strip() if (rem is not None and rem.strip()) else heard
    text_words = [w.lower() for w in _WORD.findall(check)]
    if not text_words:
        return False
    if len(text_words) > 16:
        return False
    hits = sum(1 for w in text_words if w in jargon)
    compact_heard = " ".join(text_words)
    compact_jargon = " ".join(sorted(jargon))
    if compact_heard and len(text_words) >= 2:
        # Dense jargon dump (comfyui whisper).
        if hits >= 2 and (hits / len(text_words)) >= 0.5:
            return True
    if compact_jargon and compact_jargon in compact_heard:
        return True
    return False


def soften_stt_case(text: str) -> str:
    """Sherpa Zipformer often returns ALL CAPS. Parsers and chat should not shout."""
    raw = (text or "").strip()
    letters = [c for c in raw if c.isalpha()]
    if len(letters) < 6:
        return raw
    if (sum(1 for c in letters if c.isupper()) / len(letters)) < 0.8:
        return raw
    lower = raw.lower()
    parts = re.split(r"([.?!]\s+)", lower)
    out: list[str] = []
    cap_next = True
    for part in parts:
        if cap_next and part and part[0].isalpha():
            out.append(part[0].upper() + part[1:])
            cap_next = False
        else:
            out.append(part)
        if re.search(r"[.?!]\s*$", part):
            cap_next = True
    return "".join(out)


class SpeechToText:
    """Local STT adapter. Whisper by default; Parakeet and Sherpa as options."""

    def __init__(self, config: dict[str, Any]) -> None:
        self._app_config = config
        self.config = config.get("voice", {}).get("stt", {})
        self._model = None
        self._sherpa = None
        self._sherpa_failed = False
        self._sherpa_lang = ""
        self._parakeet = None
        self._parakeet_failed = False
        self._fallback_notice: str | None = None
        self._progress = None
        self._cancelled = None
        self._lock = asyncio.Lock()

    def set_progress(self, progress) -> None:
        """Optional (status, done, total) hook for a first-use download."""
        self._progress = progress
        if self._parakeet is not None:
            self._parakeet.progress = progress

    def set_cancelled(self, cancelled) -> None:
        """Optional cancel hook for a first-use download."""
        self._cancelled = cancelled
        if self._parakeet is not None:
            self._parakeet.cancelled = cancelled

    def take_fallback_notice(self) -> str | None:
        notice = self._fallback_notice
        self._fallback_notice = None
        return notice

    def requested_engine(self) -> str:
        raw = str(self.config.get("engine") or "whisper").strip().lower()
        if raw in {"parakeet", "parakeet-tdt", "parakeet_tdt"}:
            return "parakeet"
        return "whisper"

    def _ear_language(self) -> str:
        """Conversation ear. Wake stays on the English phrase matcher."""
        from arelis.talk_language import session_code

        return "zh" if session_code(self._app_config) == "zh" else "en"

    def requested_backend(self) -> str:
        raw = str(self.config.get("backend") or "faster-whisper").strip().lower()
        if raw == "sherpa":
            return "sherpa"
        if raw in {"faster-whisper", "faster_whisper", "whisper", "auto"}:
            return "faster-whisper"
        return "faster-whisper"

    def resolved_backend(self, *, purpose: str = "turn") -> str | None:
        """Which ear will actually run. None if neither backend can.

        Wake stays on faster-whisper: it is one short clip judged against a
        phrase, and Zipformer's habit of inventing an opener costs a wake. Every
        other purpose uses the configured backend.

        The choice is made from configuration and purpose only. An earlier
        version returned faster-whisper whenever its weights happened to be in
        memory, which meant the first idle wake clip loaded Whisper and every
        conversation turn for the rest of the session quietly went there too
        Sherpa was configured, downloaded, and never used again.
        """
        whisper_loaded = self._model is not None
        whisper_pkg = self._whisper_installed()
        if purpose == "wake":
            # Prefer Whisper once it is actually in RAM. Until then Sherpa
            # hears the doorbell — waiting on a HuggingFace check left the
            # mic closed for minutes after Sherpa was already up.
            # Parakeet is opt-in for turns only; wake stays off that download.
            if self.requested_engine() == "parakeet":
                if whisper_loaded or whisper_pkg:
                    return "faster-whisper"
                return None
            if whisper_loaded:
                return "faster-whisper"
            if not self._sherpa_failed and self._sherpa_usable():
                return "sherpa"
            if whisper_pkg:
                return "faster-whisper"
            return None
        if (
            self.requested_engine() == "parakeet"
            and not self._parakeet_failed
            and self._parakeet_usable()
        ):
            return "parakeet"
        want = self.requested_backend()
        if want == "sherpa" and not self._sherpa_failed and self._sherpa_usable():
            return "sherpa"
        if whisper_loaded or whisper_pkg:
            return "faster-whisper"
        return None

    def available(self) -> bool:
        return self.resolved_backend() is not None

    def _backend_in_memory(self, backend: str | None) -> bool:
        if backend == "parakeet":
            return self._parakeet is not None and self._parakeet.loaded()
        if backend == "sherpa":
            return self._sherpa is not None and self._sherpa.loaded()
        if backend == "faster-whisper":
            return self._model is not None
        return backend is None

    def loaded(self) -> bool:
        """True when every ear this session will use is in memory.

        Wake is faster-whisper; turns are Sherpa. An earlier version only
        asked the turn backend, so the first "Hey Arelis" downloaded Whisper
        with no status, loaded() was already true, and nothing said so.
        """
        turn = self.resolved_backend()
        if not self._backend_in_memory(turn):
            return False
        wake = self.resolved_backend(purpose="wake")
        if wake != turn and not self._backend_in_memory(wake):
            return False
        return True

    async def transcribe(
        self,
        audio_path: str | Path,
        *,
        proceed: Callable[[], bool] | None = None,
        purpose: str = "turn",
    ) -> str:
        """Transcribe a file without blocking the event loop.

        Both halves of this used to run inline in the async function: loading
        the model, which downloads weights on first use and takes tens of
        seconds, and the transcription itself, which is seconds of pure CPU.
        The loop carries event delivery, the stop button, and the confirm card,
        so either one froze the whole app. They run in a worker thread now.

        The lock serialises calls because neither backend is re-entrant, and
        because two overlapping presses would otherwise each construct their
        own copy of the weights.

        proceed is checked after the lock is acquired so a superseded wake clip
        can leave without burning seconds of STT while conversation waits.
        """
        if not self.available():
            raise RuntimeError(_MISSING_DEP)
        async with self._lock:
            if proceed is not None and not proceed():
                return ""
            return await asyncio.to_thread(
                self._transcribe_blocking, str(audio_path), purpose
            )

    def ensure_sherpa(self) -> None:
        """Load Zipformer only. Enough for the doorbell while Whisper warms."""
        if self.requested_engine() == "parakeet" and self.requested_backend() != "sherpa":
            return
        if self._sherpa_failed or not self._sherpa_usable():
            return
        self._sherpa_engine().ensure_loaded()

    async def preload(self) -> None:
        """Build the models ahead of time, off the loop. Safe to call twice."""
        if not self.available():
            return
        async with self._lock:
            await asyncio.to_thread(self._ensure_active)

    def _transcribe_blocking(self, audio_path: str, purpose: str = "turn") -> str:
        if self.resolved_backend(purpose=purpose) == "parakeet":
            try:
                text = self._parakeet_engine().transcribe(audio_path)
            except Exception as exc:
                from arelis.voice.parakeet_stt import ParakeetUnavailableError

                if isinstance(exc, ParakeetUnavailableError) and self._whisper_installed():
                    log.warning("Parakeet STT unavailable (%s); using faster-whisper", exc)
                    # A user Stop is for this clip only; the next use can retry.
                    if "stopped" not in str(exc).lower():
                        self._parakeet_failed = True
                    self._fallback_notice = str(exc)
                else:
                    raise
            else:
                return soften_stt_case(scrub_transcript(text))
        if self.resolved_backend(purpose=purpose) == "sherpa":
            try:
                text = self._sherpa_engine().transcribe(audio_path)
            except Exception as exc:
                from arelis.voice.sherpa_stt import SherpaUnavailableError

                if isinstance(exc, SherpaUnavailableError) and self._whisper_installed():
                    log.warning("Sherpa STT unavailable (%s); using faster-whisper", exc)
                    self._sherpa_failed = True
                else:
                    raise
            else:
                return soften_stt_case(scrub_transcript(text))
        return soften_stt_case(self._transcribe_whisper(audio_path, purpose))

    def _transcribe_whisper(self, audio_path: str, purpose: str = "turn") -> str:
        model = self._ensure_model()
        # Wake is the English phrase "Hey Arelis". Conversation follows the
        # session language, including a Mandarin Whisper fallback.
        if purpose == "wake":
            language = self.config.get("language") or "en"
            prompt = None
        elif self._ear_language() == "zh":
            language = "zh"
            prompt = "简体中文。"
        else:
            language = self.config.get("language") or None
            prompt = str(self.config.get("initial_prompt") or "").strip() or None
        audio_input: Any = audio_path
        if str(audio_path).lower().endswith(".wav"):
            try:
                from arelis.voice.sherpa_stt import _read_wav_mono

                samples, _sr = _read_wav_mono(Path(audio_path))
                if samples.size > 0:
                    audio_input = samples
            except Exception as exc:
                log.warning(
                    "In-memory WAV decode failed; transcribing from file path instead: %s",
                    exc,
                )
                audio_input = audio_path
        beam_size = max(1, int(self.config.get("beam_size", 5)))
        transcribe_kwargs: dict[str, Any] = {
            "language": language,
            "beam_size": beam_size,
            "vad_filter": bool(self.config.get("vad_filter", False)),
            "without_timestamps": True,
            # Biases decoding toward the wake name. Keep the prompt short —
            # long jargon lists are often echoed as the whole transcript.
            "initial_prompt": prompt,
            # Without this, Whisper can latch onto the prompt / prior text and
            # invent loops on short or noisy clips.
            "condition_on_previous_text": False,
        }
        # faster-whisper only applies hotwords when the beam is wider than 1.
        hotwords = str(self.config.get("hotwords") or "").strip()
        if hotwords and beam_size > 1:
            transcribe_kwargs["hotwords"] = hotwords
        segments, _info = model.transcribe(audio_input, **transcribe_kwargs)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        text = scrub_transcript(text)
        if prompt and looks_like_prompt_echo(text, prompt):
            return ""
        return text

    def _ensure_active(self) -> None:
        """Warm every backend this session will use.

        Wake resolves to faster-whisper while turns run on Sherpa, so warming
        only the configured backend left Whisper to load inside the first wake
        clip, tens of seconds on a cold profile, with no status, because
        loaded() reports the turn backend and it was already warm. The user
        says "Hey Arelis", nothing happens, and there is nothing to see.
        """
        backends = {
            self.resolved_backend(),
            self.resolved_backend(purpose="wake"),
        }
        # Wake may be on Sherpa until Whisper is in RAM. Still warm Whisper
        # in the background so later clips can switch.
        if self._whisper_installed():
            backends.add("faster-whisper")
        if self.requested_engine() == "parakeet" and self.requested_backend() != "sherpa":
            backends.discard("sherpa")
        if "parakeet" in backends:
            try:
                self._parakeet_engine().ensure_loaded()
            except Exception as exc:
                from arelis.voice.parakeet_stt import ParakeetUnavailableError

                if isinstance(exc, ParakeetUnavailableError) and self._whisper_installed():
                    log.warning("Parakeet STT preload failed (%s); using faster-whisper", exc)
                    if "stopped" not in str(exc).lower():
                        self._parakeet_failed = True
                    self._fallback_notice = str(exc)
                    backends.add("faster-whisper")
                else:
                    raise
        if "sherpa" in backends:
            try:
                self._sherpa_engine().ensure_loaded()
            except Exception as exc:
                from arelis.voice.sherpa_stt import SherpaUnavailableError

                if isinstance(exc, SherpaUnavailableError) and self._whisper_installed():
                    log.warning("Sherpa STT preload failed (%s); using faster-whisper", exc)
                    self._sherpa_failed = True
                    backends.add("faster-whisper")
                else:
                    raise
        if "faster-whisper" in backends:
            self._ensure_model()

    def _ensure_model(self):
        """Construct the Whisper model. Only ever called inside a worker thread."""
        if self._model is not None:
            return self._model
        from faster_whisper import WhisperModel

        size = self.config.get("model_size", "base")
        device = self.config.get("device", "cpu")
        # int8 on CPU is roughly three times faster than float32 for a
        # negligible accuracy cost at these model sizes, and this runs on a
        # machine whose GPU is reserved for the language models.
        compute_type = self.config.get("compute_type") or (
            "int8" if device == "cpu" else "default"
        )
        cpu_threads = int(
            self.config.get("cpu_threads") or max(4, (os.cpu_count() or 4) // 2)
        )
        kwargs: dict[str, Any] = {"device": device, "compute_type": compute_type}
        if device == "cpu":
            kwargs["cpu_threads"] = cpu_threads
        try:
            self._model = WhisperModel(size, local_files_only=True, **kwargs)
        except Exception as exc:
            log.warning("Whisper cache miss; downloading %s: %s", size, exc)
            self._model = WhisperModel(size, **kwargs)
        return self._model

    def _sherpa_engine(self):
        from arelis.voice.sherpa_stt import SherpaSpeechToText

        lang = self._ear_language()
        if self._sherpa is not None and self._sherpa_lang != lang:
            self._sherpa = None
            self._sherpa_failed = False
        if self._sherpa is None:
            cfg = dict(self.config)
            cfg["pack_language"] = lang
            self._sherpa = SherpaSpeechToText(cfg)
            self._sherpa_lang = lang
        return self._sherpa

    def _sherpa_usable(self) -> bool:
        from arelis.voice.sherpa_stt import sherpa_usable

        cfg = dict(self.config)
        cfg["pack_language"] = self._ear_language()
        return sherpa_usable(cfg)

    def _parakeet_engine(self):
        from arelis.voice.parakeet_stt import ParakeetSpeechToText

        if self._parakeet is None:
            self._parakeet = ParakeetSpeechToText(
                dict(self.config),
                progress=self._progress,
                cancelled=self._cancelled,
            )
        else:
            self._parakeet.progress = self._progress
            self._parakeet.cancelled = self._cancelled
        return self._parakeet

    def _parakeet_usable(self) -> bool:
        from arelis.voice.parakeet_stt import parakeet_usable

        return parakeet_usable(self.config)

    def _whisper_installed(self) -> bool:
        try:
            import faster_whisper  # noqa: F401

            return True
        except ImportError:
            return False
