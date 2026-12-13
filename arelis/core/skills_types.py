"""Core types, constants, and path guide helper for skill cards."""

from __future__ import annotations

from dataclasses import dataclass


def _inspect_path_guide() -> str:
    """Catalog owns the path map. Skill cards quote it; they do not keep a copy."""
    from arelis.core.intent_catalog import inspect_path_guide

    return inspect_path_guide()


# Always shipped. Short on purpose — the knowing-doing gap is not fixed by
# longer prose.
SKILL_CORE = """
## Tools

You can call tools. Prefer tools over inventing file contents, URLs, or data.

Rules:
- Never ask "Would you like me to proceed / fetch / scrape / search / check?"
  when the user's ask is already clear. Call the tool. Sends and writes still
  open a confirm card — that card is the permission step, not a chat question.
  When the user answers "yes" / "please" / "by all means" to an offer you just
  made, do that offered tool call immediately; do not re-ask what they meant.
- Multi-part asks: keep calling tools until every part is done or a required
  argument is truly missing. Do not stop between steps to ask permission.
- Never ask whether you are allowed to read or write. The workspace is
  sandboxed and every write is confirmed before it runs.
- Ask a clarifying question only when a required argument is missing.
- Today's date and time are given separately. For anything current: use tools.
  Never invent results. Do not claim a side effect (send, write, remember)
  unless a tool result this turn shows it succeeded.
- If a tool fails, try a different approach or explain the failure.

When native tool calling is unavailable, emit exactly one JSON object:
{"tool":"<name>","args":{...}}
or finish with:
{"final":"<your full answer>"}
Do not wrap other prose around those objects when using fallback mode.
""".strip()


@dataclass(frozen=True)
class SkillCard:
    id: str
    # Phrases and tokens that pull this card into the turn.
    hints: tuple[str, ...]
    body: str
    # If set, only include when this tool is registered.
    requires_tool: str | None = None
    # Any match zeros this card (false-positive veto).
    negative_hints: tuple[str, ...] = ()


# Bare tokens that must not select a card on their own. Word-boundary, weight 0.4.
_GENERIC_HINTS = frozenset({"text", "read", "message", "later", "table", "document"})
_WEIGHT_GENERIC = 0.4
_WEIGHT_TOKEN = 1.0
_WEIGHT_PHRASE = 2.0
_MIN_SELECT_SCORE = 1.0
