"""Compaction summary parsing, fact durability, and citation helpers."""

from __future__ import annotations

import json
import sys
from typing import Any

from arelis.core.claims import answer_looks_like_refusal


def _format_transcript(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for message in messages:
        role = str(message.get("role") or "?")
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = str(content)
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _parse_summary_response(text: str) -> tuple[str, list[str]]:
    """Pull SUMMARY and FACTS out of the model reply.

    Tolerates missing labels and a bare paragraph: a failed parse must still
    yield something injectable rather than discarding the whole compression.
    Proposed facts are filtered hard: 7B compress passes otherwise dump the
    whole transcript into the History review queue.
    """
    cleaned = text.strip()
    if not cleaned:
        return "", []

    summary = ""
    facts: list[str] = []
    section: str | None = None
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("SUMMARY:"):
            section = "summary"
            summary = line.split(":", 1)[1].strip()
            continue
        if upper.startswith("FACTS:"):
            section = "facts"
            remainder = line.split(":", 1)[1].strip()
            if remainder:
                _append_fact(facts, remainder)
            continue
        if section == "summary":
            summary = f"{summary} {line}".strip() if summary else line
        elif section == "facts":
            _append_fact(facts, line.lstrip("- ").strip())
        elif section is None:
            # Model ignored the form and wrote a paragraph. Use it as the summary.
            summary = f"{summary} {line}".strip() if summary else line

    mod = sys.modules.get("arelis.core.agent_loop")
    max_facts = getattr(mod, "_MAX_PROPOSED_FACTS", None) if mod is not None else None
    max_chars = getattr(mod, "_MAX_SUMMARY_CHARS", None) if mod is not None else None
    if max_facts is None or max_chars is None:
        from arelis.core.agent_loop import _MAX_PROPOSED_FACTS, _MAX_SUMMARY_CHARS

        max_facts = _MAX_PROPOSED_FACTS if max_facts is None else max_facts
        max_chars = _MAX_SUMMARY_CHARS if max_chars is None else max_chars

    if len(summary) > max_chars:
        summary = summary[: max_chars - 1].rstrip() + "…"
    return summary, facts[:max_facts]


def _append_fact(facts: list[str], raw: str) -> None:
    text = raw.strip().lstrip("- ").strip()
    if not text or text.upper() == "NONE":
        return
    if not _looks_like_durable_fact(text):
        return
    if text not in facts:
        facts.append(text)


_TRANSIENT_FACT_MARKERS = (
    "asked",
    "discussed",
    "talked about",
    "mentioned that",
    "wants me to",
    "wants you to",
    "this turn",
    "this chat",
    "this conversation",
    "just said",
    "is working on",
    "is trying to",
    "looking at",
    "opened ",
    "wrote ",
    "read ",
    "searched ",
    "tool ",
    "confirm",
    # Draft / send / exactness refuse crumbs (U8).
    "email draft",
    "draft email",
    "draft reply",
    "subject:",
    "send_email",
    "send_sms",
    "text my ",
    "sms to",
    "don't know",
    "do not know",
    "no retrieved",
    "without a warrant",
    "exactness",
    "i don't have",
    "refuse",
)


def _tool_fail_fingerprint(name: str, args: dict[str, Any] | None) -> str:
    """Stable key for identical tool+args failures within a turn (K2)."""
    try:
        payload = json.dumps(args or {}, sort_keys=True, default=str)
    except TypeError:
        payload = repr(args)
    return f"{name}|{payload}"


def _looks_like_durable_fact(text: str) -> bool:
    """Reject transcript crumbs that 7B models label as FACTS."""
    cleaned = " ".join(text.split())
    if len(cleaned) < 8 or len(cleaned) > 200:
        return False
    lower = cleaned.lower()
    if lower in {"none", "n/a", "na", "nothing", "no facts"}:
        return False
    if cleaned.endswith("?"):
        return False
    if lower.startswith(("user:", "assistant:", "system:", "tool:")):
        return False
    if any(marker in lower for marker in _TRANSIENT_FACT_MARKERS):
        return False
    # Prefer statements about the person / standing projects, not chat meta.
    durable_hints = (
        "user ",
        "prefers",
        "prefer ",
        "works ",
        "is a ",
        "lives ",
        "studies",
        "climbs",
        "builds ",
        "owns ",
        "uses ",
        "always ",
        "never ",
        "allergic",
        "timezone",
        "located",
    )
    # Require a durable cue. Chatty compress models otherwise invent a fact
    # for every turn; History is a review queue, not a transcript dump.
    return any(hint in lower for hint in durable_hints)


def _append_sources(answer: str, sources: list[tuple[str, str]]) -> str:
    """Guarantee a Sources list whenever the web was actually used.

    The persona and tool policy both promise citations, but a prompt cannot
    enforce one. These entries come from tool results, so the list can only ever
    contain pages that really loaded at their post-redirect URL. If the model
    already wrote its own Sources section, leave it alone. Only http(s) URLs
    are kept so STATUS / notify copy can never appear as a citation (R6).
    """
    if not sources:
        return answer
    if "sources:" in answer.lower():
        return answer
    if answer_looks_like_refusal(answer):
        return answer
    clean: list[tuple[str, str]] = []
    for title, url in sources:
        u = (url or "").strip()
        t = (title or "").strip()
        if t.lower().startswith("inbound notify") or u.lower().startswith("inbound notify"):
            continue
        if not (u.startswith("http://") or u.startswith("https://")):
            continue
        clean.append((t, u))
    if not clean:
        return answer
    lines = ["", "**Sources:**"]
    for i, (title, url) in enumerate(clean, start=1):
        lines.append(f"{i}. {title} ({url})" if title else f"{i}. {url}")
    return answer + "\n" + "\n".join(lines)
