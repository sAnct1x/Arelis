"""Turn routing, tool surface, and escalation helpers for AgentLoop."""

from __future__ import annotations

import re
import sys
from typing import Any

from arelis.core.tool_subset import is_deep_dive_ask
from arelis.llm.router import ModelRole

_EVIDENCE_KINDS = frozenset(
    {
        "web",
        "weather",
        "recall",
        "inbox",
        "inbound_sms",
        "doc",
        "agenda",
        "git",
        "tasks",
        "analyze",
    }
)

_PROJECT_CONTEXT_SKILLS = frozenset({"workspace", "analyze", "docs", "document", "science"})
_PROJECT_CONTEXT_TOOLS = frozenset(
    {"workspace", "analyze", "git_info", "doc_extract", "plot", "document"}
)


def _wants_project_context(
    *,
    role: str,
    skill_ids: list[str] | tuple[str, ...] | set[str],
    expected_tools: set[str],
) -> bool:
    """True when the active-project system line is relevant this turn.

    Always injecting it on conversation follow-ups is how a missing last
    turn gets replaced by a guess about the interferometer root.
    """
    if (role or "").strip().lower() == "research":
        return True
    if _PROJECT_CONTEXT_SKILLS & set(skill_ids):
        return True
    return bool(expected_tools & _PROJECT_CONTEXT_TOOLS)


_CALENDAR_OR_CLOUD_HINT = re.compile(
    r"(?i)\b(?:calendar|agenda|event|meeting|appointment|google|outlook)\b"
)
_REMINDER_HINT = re.compile(r"(?i)\bremind(?:er|ers)?\b")


def is_local_reminder_ask(text: str) -> bool:
    """True when the utterance asks about local reminders without naming calendar/cloud."""
    raw = text or ""
    return bool(_REMINDER_HINT.search(raw)) and not bool(_CALENDAR_OR_CLOUD_HINT.search(raw))


def disconnected_integration_reply(
    *,
    expected: set[str],
    available: set[str],
    want_sms: bool = False,
    want_mail: bool = False,
    want_calendar: bool = False,
    text: str = "",
) -> str | None:
    """Chat line when they asked for mail/SMS/calendar that is not connected.

    Returns None when those tools are registered, or when the turn also needs
    some other registered tool. Mixed work stays with the model.
    """
    integration = {"send_sms", "inbound_sms", "send_email", "inbox", "agenda"}
    if set(expected) - integration:
        return None
    if want_sms or expected & {"send_sms", "inbound_sms"}:
        needed = set()
        if want_sms or "send_sms" in expected:
            needed.add("send_sms")
        if "inbound_sms" in expected:
            needed.add("inbound_sms")
        if needed and not (needed & available):
            return "I can't text until the phone is paired. Open Settings → Notify and scan the QR."
    if want_mail or expected & {"send_email", "inbox"}:
        needed = set()
        if want_mail or "send_email" in expected:
            needed.add("send_email")
        if "inbox" in expected:
            needed.add("inbox")
        if needed and not (needed & available):
            return "I can't send or read mail until an account is in Settings → Mail."
    if want_calendar or "agenda" in expected:
        if "agenda" not in available:
            if "remind" in available and is_local_reminder_ask(text):
                return None
            return "I can't use the calendar until Google is connected. That's in Settings."
    return None


def turn_expects_tool_round(
    *,
    skill_ids: list[str] | tuple[str, ...] | set[str],
    preflight_kinds: list[str] | tuple[str, ...] | set[str],
    research_mode: bool,
    expected_tools: set[str],
    exact_need: Any,
    wants_fresh_page: bool,
    active_plan: Any | None,
) -> bool:
    """Whether this turn should hold paint and hint 'call a tool first'.

    Separate from sending schemas. The unmatched web floor must be passed as
    empty ``skill_ids`` (see ``plan_ids`` in the loop) so "who is this" is
    not treated as a scrape.
    """
    kinds = getattr(exact_need, "kinds", ()) or ()
    return bool(
        skill_ids
        or preflight_kinds
        or research_mode
        or expected_tools
        or kinds
        or wants_fresh_page
        or active_plan is not None
    )


def should_offer_tools(
    *,
    chat_fast_path: bool,
    skill_ids: list[str] | tuple[str, ...] | set[str],
    preflight_kinds: list[str] | tuple[str, ...] | set[str],
    research_mode: bool,
    expected_tools: set[str],
    exact_need: Any,
    wants_fresh_page: bool,
    active_plan: Any | None,
) -> bool:
    """Whether this turn should send the model server tool schemas.

    When ``chat_fast_path`` is on, pure social chat skips schemas. That used
    to help TTFT. After the full-prefix seed it does the opposite: the
    greeting overwrites the cache, and the next tool-bearing turn prefills
    ~18k tokens again. Shipped default is off. Any skill, preflight, plan,
    research mode, expected tool, or exactness warrant still re-arms tools
    when the flag is on.
    """
    if not chat_fast_path:
        return True
    return turn_expects_tool_round(
        skill_ids=skill_ids,
        preflight_kinds=preflight_kinds,
        research_mode=research_mode,
        expected_tools=expected_tools,
        exact_need=exact_need,
        wants_fresh_page=wants_fresh_page,
        active_plan=active_plan,
    )


_NEWS_FRESH_MARKERS = (
    "news",
    "latest",
    "headline",
    "article",
    "wsj",
    "what happened",
    "current events",
    "breaking",
)
_TODAY_NEWS = re.compile(
    r"(?i)\b(?:"
    r"(?:news|headlines?|happened|breaking|article).{0,24}today"
    r"|today.{0,24}(?:news|headlines?|happened|breaking)"
    r"|today'?s\s+(?:news|headlines?)"
    r")\b"
)


def wants_fresh_page_ask(text: str) -> bool:
    """True for a current-events ask, not every sentence that says 'today'."""
    raw = text or ""
    low = raw.lower()
    if any(marker in low for marker in _NEWS_FRESH_MARKERS):
        return True
    return bool(_TODAY_NEWS.search(raw))


def decide_mid_turn_escalate(
    *,
    role: str,
    text: str,
    round_i: int,
    expected: set[str],
    tools_used: set[str],
    already_escalated: bool,
    escalate_after_rounds: int = 2,
    enabled: bool = True,
) -> ModelRole | None:
    """Pure escalate decision (Wave 2). Returns target role or None."""
    if already_escalated or not enabled:
        return None
    if role != "fast":
        return None
    mod = sys.modules.get("arelis.core.agent_loop")
    outbound_lock = getattr(mod, "_OUTBOUND_LOCK", None) if mod is not None else None
    if outbound_lock is None:
        from arelis.core.agent_loop import _OUTBOUND_LOCK

        outbound_lock = _OUTBOUND_LOCK

    if outbound_lock.search(text or ""):
        return None
    after = max(1, int(escalate_after_rounds))
    if round_i <= after:
        return None
    # IMPORTANT: never call is_research_mode("research", …) here — that forces
    # True because the role arg is hardcoded, so every turn after round 2 used
    # to escalate to 14B and pin ~10GB VRAM (agenda/calendar sessions).
    multi = bool(expected) or is_deep_dive_ask(text)
    if not multi:
        return None
    if (
        expected
        & {
            "analyze",
            "weather",
            "send_sms",
            "send_email",
            "agenda",
            "image",
            "vision",
        }
        and "research_report" not in expected
    ):
        return None
    if expected and (tools_used & expected):
        return None
    if not expected and tools_used:
        return None
    # Research-shaped asks win over bare "write" in FILE_ESCALATE (e.g. "write
    # a report" must escalate to research, not stay on a file-shaped miss).
    if "research_report" in expected or is_deep_dive_ask(text):
        return "research"
    if expected & {"web_search", "scrape", "web_fetch", "research_report"}:
        return "research"
    return None
