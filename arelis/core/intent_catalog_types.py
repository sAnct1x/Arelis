"""Core dataclasses and clause-negation helpers for intent_catalog."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class IntentHint:
    kind: str
    expected_tools: tuple[str, ...]
    nudge: str


@dataclass(frozen=True)
class IntentSpec:
    kind: str
    patterns: tuple[re.Pattern[str], ...]
    expected_tools: tuple[str, ...]
    nudge: str
    full_surface: bool = False
    schema_tools: frozenset[str] = frozenset()
    exactness: tuple[re.Pattern[str], ...] = ()
    # When True, detect_intents emits this spec with no extra guards.
    auto_hint: bool = False
    # Add schema_tools onto the research-mode allowlist when the text matches.
    research_extra: bool = False
    # Substrings that force the full tool registry (outbound / personal).
    surface_phrases: tuple[str, ...] = ()
    # Don't/dont/don't (or curly) except "why don't you", do not, never
    # except "never mind", no need, didn't, shouldn't, why did/would you
    # in the same clause vetoes the match. The four-character lookbehinds
    # miss "don't ever run diagnostics".
    veto_negation: bool = False

    def matches(self, text: str) -> bool:
        raw = text or ""
        if not raw.strip() or not self.patterns:
            return False
        for pattern in self.patterns:
            hit = pattern.search(raw)
            if hit and (not self.veto_negation or _clause_not_negated(raw, hit.start())):
                return True
        return False

    def to_hint(self) -> IntentHint:
        return IntentHint(
            kind=self.kind,
            expected_tools=self.expected_tools,
            nudge=self.nudge,
        )


_CLAUSE_NEGATION = re.compile(
    r"(?i)\b(?:(?<!why\s)don['\u2019]?t|do\s+not|never(?!\s+mind)|no\s+need"
    r"|didn['\u2019]?t|shouldn['\u2019]?t|why\s+(?:did|would)\s+you)\b"
)


def _clause_not_negated(text: str, match_start: int) -> bool:
    """False when don't (or curly)/dont (except why don't you), do not, never
    (except never mind), no need, didn't, shouldn't, or why did/would you
    appears in the clause before the hit."""
    prefix = (text or "")[: max(0, match_start)]
    clause = re.split(r"[.!?;\n]", prefix)[-1]
    return not _CLAUSE_NEGATION.search(clause)


def first_unnegated(pattern: re.Pattern[str], text: str) -> re.Match[str] | None:
    """First hit of pattern with no negation or complaint earlier in its clause."""
    raw = text or ""
    for hit in pattern.finditer(raw):
        if _clause_not_negated(raw, hit.start()):
            return hit
    return None
