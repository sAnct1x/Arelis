"""Skill cards: long-form tool rules, authored one capability at a time.

A card is a section of the rules — the SMS rules, the mail rules, the scrape
rules, kept separate so each can be read and reviewed on its own. The model server does
not see these bodies. The prompt ships ``compact_tool_policy()`` (telegraph)
plus skinny schemas; cards stay here for humans and for ``select_skill_ids``.

Cards were originally *retrieved*: at num_ctx 8192-16384 the whole policy plus
the tool schemas came to more than the window, so only the handful of cards
whose keywords matched the user text were injected. Shipping every essay then
made every turn pay ~20k tokens of prefill. The compact policy is the third
answer: every tool still named, every turn, without the essays.

``select_skill_ids`` survives the change because it turned out to be doing a
second, unrelated job: classifying what a turn is about. tool_subset, plan_nudge
and lessons all ask it, and none of them are building a prompt. Read it as an
intent signal, not as prompt assembly.

``extra_ids`` is the one exception, and it is a trap: that list is a *room
lean* (keep analyze/cas in reach), not this-turn intent. tool_subset already
applies it on its own. Callers that classify the turn — plan_nudge, lessons,
project-context, chat fast-path — must not pass extra_ids, or an analysis
room will demand a CSV on a conceptual physics question.

Selection is weighted (phrases over tokens, generic landmines demoted, negative
hints veto a card). Unmatched turns fail open in tool_subset — see
``select_skill_ids_detailed``, which reports the difference between a card that
matched and the web floor, because collapsing the two is how a local file path
once reached web_fetch.
"""

from __future__ import annotations

import re

from arelis.core.skills_cards_comms import CARDS_COMMS
from arelis.core.skills_cards_extra import CARDS_EXTRA
from arelis.core.skills_cards_work import CARDS_WORK
from arelis.core.skills_types import (
    _GENERIC_HINTS,
    _MIN_SELECT_SCORE,
    _WEIGHT_GENERIC,
    _WEIGHT_PHRASE,
    _WEIGHT_TOKEN,
    SKILL_CORE,
    SkillCard,
    _inspect_path_guide,
)

SKILL_CARDS: dict[str, SkillCard] = {
    **CARDS_COMMS,
    **CARDS_WORK,
    **CARDS_EXTRA,
}


def sms_negative_hit(text: str) -> bool:
    """True when SMS negatives fire (OCR / text-file / literal-text asks)."""
    card = SKILL_CARDS.get("sms")
    if not card:
        return False
    lowered = (text or "").lower()
    return any((n or "").lower() in lowered for n in card.negative_hints if n)


def _hint_match(hint: str, lowered: str) -> tuple[bool, float, int]:
    """Return (matched, weight, hint_length) for one hint against lowered text."""
    h = (hint or "").lower()
    if not h:
        return False, 0.0, 0
    if h in _GENERIC_HINTS:
        if re.search(rf"\b{re.escape(h)}\b", lowered):
            return True, _WEIGHT_GENERIC, len(h)
        return False, 0.0, 0
    if re.search(r"[^a-z0-9]", h):
        if h in lowered:
            return True, _WEIGHT_PHRASE, len(h)
        return False, 0.0, 0
    if re.search(rf"\b{re.escape(h)}\b", lowered):
        return True, _WEIGHT_TOKEN, len(h)
    return False, 0.0, 0


def _score_card(card: SkillCard, lowered: str) -> tuple[float, int]:
    """Weighted score and longest matching hint length. Negatives zero the card."""
    if any((n or "").lower() in lowered for n in card.negative_hints if n):
        return 0.0, 0
    score = 0.0
    best_len = 0
    for hint in card.hints:
        matched, weight, length = _hint_match(hint, lowered)
        if matched:
            score += weight
            if length > best_len:
                best_len = length
    return score, best_len


def select_skill_ids(
    text: str,
    *,
    available_tools: set[str] | None = None,
    max_cards: int = 4,
    extra_ids: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    """Pick skill cards for this user turn (order = priority).

    ``extra_ids`` prepends a room lean for tool_subset. Do not pass that
    merged list to select_plan — lean is not this-turn intent.
    """
    return select_skill_ids_detailed(
        text,
        available_tools=available_tools,
        max_cards=max_cards,
        extra_ids=extra_ids,
    )[0]


def select_skill_ids_detailed(
    text: str,
    *,
    available_tools: set[str] | None = None,
    max_cards: int = 4,
    extra_ids: list[str] | tuple[str, ...] | None = None,
) -> tuple[list[str], bool]:
    """Skill cards for this turn, plus whether they came from the web fallback.

    The two callers want different things from an unmatched turn. The prompt
    wants the web card, so a small model searches instead of inventing. The tool
    subset must not read that as a menu: a turn that matched no card has said
    nothing about which tools to hide, and hiding them is how "read
    arelis/core/tool_subset.py" reached web_fetch instead of workspace.
    """
    lowered = (text or "").lower()
    scored: list[tuple[float, int, str]] = []
    for card_id, card in SKILL_CARDS.items():
        if available_tools is not None and card.requires_tool:
            if card.requires_tool not in available_tools:
                # Related-tool fallthroughs: keep the card when a sibling tool
                # still covers the ask (inbound SMS without send_sms, etc.).
                if card_id == "sms" and not (
                    available_tools & {"send_sms", "inbound_sms", "contacts"}
                ):
                    continue
                elif card_id == "email" and not (
                    available_tools & {"inbox", "send_email"}
                ):
                    continue
                elif card_id == "web" and not (
                    available_tools & {"web_search", "scrape", "web_fetch"}
                ):
                    continue
                elif card_id == "memory" and not (
                    available_tools & {"recall", "memory", "tasks"}
                ):
                    continue
                elif card_id == "analyze" and "analyze" not in available_tools:
                    continue
                elif card_id == "agenda" and "agenda" not in available_tools:
                    continue
                elif card_id == "schedule" and "schedule" not in available_tools:
                    continue
                elif card_id == "docs" and "doc_extract" not in available_tools:
                    continue
                elif card_id == "document" and "document" not in available_tools:
                    continue
                elif card_id == "research" and not (
                    available_tools
                    & {"research_report", "web_search", "scrape", "web_fetch"}
                ):
                    continue
                elif card_id == "deadline" and not (
                    available_tools & {"tasks", "agenda"}
                ):
                    continue
                elif card_id == "vision" and "vision" not in available_tools:
                    continue
                elif card_id == "goals" and "goals" not in available_tools:
                    continue
                elif card_id == "attention" and not (
                    available_tools & {"tasks", "goals", "agenda"}
                ):
                    continue
                elif card_id == "location" and "user_location" not in available_tools:
                    continue
                elif card_id == "science" and not (
                    available_tools & {"cas", "units", "plot", "catalog", "python"}
                ):
                    continue
                elif card_id == "sentinel" and not (
                    available_tools
                    & {
                        "sentinel_status",
                        "sentinel_list",
                        "sentinel_logs",
                        "sentinel_castes",
                        "sentinel_command",
                        "sentinel_emp",
                    }
                ):
                    continue
                elif card_id not in {
                    "sms",
                    "email",
                    "web",
                    "memory",
                    "analyze",
                    "agenda",
                    "schedule",
                    "docs",
                    "document",
                    "research",
                    "deadline",
                    "vision",
                    "goals",
                    "attention",
                    "location",
                    "science",
                    "sentinel",
                }:
                    continue
        score, best_len = _score_card(card, lowered)
        if score >= _MIN_SELECT_SCORE:
            scored.append((score, best_len, card_id))
    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    chosen = [card_id for _, _, card_id in scored[:max_cards]]
    extras: list[str] = []
    for sid in extra_ids or ():
        if sid in extras or sid in chosen:
            continue
        extra_card = SKILL_CARDS.get(sid)
        if extra_card is None:
            continue
        if available_tools is not None and extra_card.requires_tool:
            if extra_card.requires_tool not in available_tools:
                continue
        extras.append(sid)
    # Always keep web available-ish for vague "what is" currency questions when
    # search exists and nothing else matched — small models otherwise invent.
    # Clock / hello / thanks are not those: now_line already has the time, and
    # `\bwhat\b` on "what time is it" used to tag skills=web and fail-open.
    fallback_only = False
    from arelis.core.intent_catalog import is_tiny_prompt_ask, looks_like_source_inspect

    # Catalog is the matcher. Leftover hint substrings must not select inspect.
    if "inspect" in chosen and not looks_like_source_inspect(text):
        chosen = [c for c in chosen if c != "inspect"]

    if (
        not chosen
        and not extras
        and available_tools
        and "web_search" in available_tools
        and re.search(r"\b(what|who|when|where|how much|latest)\b", lowered)
        and not is_tiny_prompt_ask(text)
        and not looks_like_source_inspect(text)
    ):
        chosen = ["web"]
        fallback_only = True
    merged: list[str] = []
    seen: set[str] = set()
    for sid in extras + chosen:
        if sid in seen:
            continue
        seen.add(sid)
        merged.append(sid)
    cap = max(max_cards, len(extras))
    return merged[:cap], fallback_only


def assemble_tool_policy(
    text: str = "",
    *,
    available_tools: set[str] | None = None,
    force_all: bool = False,
    max_cards: int = 4,
) -> str:
    """Core rules plus selected (or all) skill cards."""
    if force_all:
        ids = list(SKILL_CARDS.keys())
    else:
        ids = select_skill_ids(
            text, available_tools=available_tools, max_cards=max_cards
        )
        # Thin turns still need a minimal web+calc safety net when those tools exist.
        if available_tools:
            for fallback in ("calculator",):
                if fallback in SKILL_CARDS and fallback not in ids:
                    tool = SKILL_CARDS[fallback].requires_tool
                    if tool and tool in available_tools and any(
                        h in (text or "").lower()
                        for h in SKILL_CARDS[fallback].hints
                    ):
                        ids.append(fallback)
    parts = [SKILL_CORE]
    for card_id in ids:
        card = SKILL_CARDS.get(card_id)
        if card:
            parts.append(card.body)
    return "\n\n".join(parts)


def full_tool_policy() -> str:
    """What the model server sees every turn. Cards stay here for hints, not the prompt."""
    from arelis.core.compact_prompt import compact_tool_policy

    return compact_tool_policy()


__all__ = [
    "CARDS_COMMS",
    "CARDS_EXTRA",
    "CARDS_WORK",
    "SKILL_CARDS",
    "SKILL_CORE",
    "_GENERIC_HINTS",
    "_MIN_SELECT_SCORE",
    "_WEIGHT_GENERIC",
    "_WEIGHT_PHRASE",
    "_WEIGHT_TOKEN",
    "SkillCard",
    "_hint_match",
    "_inspect_path_guide",
    "_score_card",
    "assemble_tool_policy",
    "full_tool_policy",
    "select_skill_ids",
    "select_skill_ids_detailed",
    "sms_negative_hit",
]
