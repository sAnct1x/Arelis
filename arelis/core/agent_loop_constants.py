"""Constants, regexes, policy strings, and internal loop exceptions."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from arelis.core.compaction import (
    MAX_SUMMARY_CHARS,
    SUMMARY_RESERVE_TOKENS,
)
from arelis.core.skills import full_tool_policy

# Conversation turns rarely scrape huge pages; reserving a full tool-output
# slab leaves almost no room for chat history, so after a few spoken turns the
# loop runs a full "summarizing earlier turns" model pass before every answer.
# That feels like the model going offline. Keep a smaller reserve when speaking.
_SPEAK_TOOL_OUTPUT_CHARS = 4000
# Prior user+assistant plus the current user line. Conversation mode used to
# keep only history[-1] when the system prefix ate the token budget, so turn
# N+1 never saw turn N.
_HISTORY_MIN_RECENT = 6

# Appended only on tool-bearing model rounds (dynamic trailer — not in the
# static cached prefix). Keeps decode short: call tools, don't narrate first.
_TOOL_ROUND_HINT = (
    "This round: emit any needed tool call immediately. "
    "Do not write prose, preamble, or a final answer before the tool call."
)

ConfirmFn = Callable[[str, str, dict[str, Any], str], Awaitable[str]]
# confirm(id, tool, args, summary) -> "allow" | "allow_turn" | "skip"

# Reasoning text is shown in the thinking dock, not the chat. Token-sized
# model-server `thinking` chunks are streamed into one wrapping paragraph. Discrete
# status/tool/round lines stay one per event. Preamble snippets still cap.
_MAX_THINKING_SNIPPET = 240

# Visible characters buffered before any of a round is painted into the chat.
# Enough to tell a JSON payload from prose, short enough that nobody sees the
# delay. See _LiveAnswer.
_STREAM_DECIDE_CHARS = 20

# Chat rounds used to omit num_predict, so one reply could run until the
# context window filled. Sent as max_tokens on those rounds only. The
# rolling summary has its own time budget and does not take this cap.
_CHAT_MAX_TOKENS = 8192

# Cap per-round reasoning tokens so a runaway <think> stream cannot stall
# a turn for minutes without visible output. Overridable via agent.max_think_chars;
# 0 disables.
_MAX_THINK_CHARS = 8_000

_CUT_SHORT_NOTE = "The answer was cut short."

# Plain names for tools whose arguments are long enough to look like a hang.
# Anything else stays generic so a raw tool id never lands in the chat.
_TOOL_ARG_LABELS: dict[str, str] = {
    "document": "the document",
    "workspace": "the file",
    "pdf": "the PDF",
    "notes": "the note",
    "send_email": "the email",
    "send_sms": "the text",
    "research_report": "the report",
    "plot": "the chart",
}

# Tools whose results are web sources and therefore have to be citable.
_WEB_TOOLS = {"web_fetch", "scrape", "research_report", "browser"}

# Outbound drafts must keep the full tool surface — never escalate away.
_OUTBOUND_LOCK = re.compile(
    r"(?i)\b(text|sms|send\s+(?:a\s+)?(?:text|sms|email|mail)|e-?mail)\b"
)

# How many times a turn will correct a model that writes tool calls as prose.
# Two is enough for a model having a bad round; past that it is not going to
# comply, and the round limit produces a plain answer instead of looping.
_MAX_TOOL_NUDGES = 2
_FILE_ANSWER_TOOLS = frozenset({"workspace", "analyze", "doc_extract"})
_DAILY_WANDER = frozenset({"weather", "send_sms", "send_email", "agenda"})
_LOCAL_STORE = frozenset({"memory", "tasks", "goals", "contacts", "recall"})
_SEE_TOOLS = frozenset(
    {"vision", "ocr", "camera", "clipboard", "image", "image_edit", "git_info"}
)
# Weather resolves its own place. A turn that also asks where they are
# gets user_location back from _offer_expected.
_WEATHER_WANDER = frozenset(
    {"web_search", "scrape", "web_fetch", "user_location"}
)
_SMS_WANDER = frozenset(
    {
        "web_search",
        "user_location",
        "browser",
        "scrape",
        "web_fetch",
        "image",
        "vision",
        "camera",
    }
)
_SEE_NO_SMS_REDIRECT = frozenset(
    {"vision", "ocr", "image", "image_edit", "camera"}
)
_BROWSER_WANDER = frozenset(
    {"web_search", "scrape", "web_fetch", "research_report"}
)
_HIDE_WANDER_FOR = _DAILY_WANDER | _LOCAL_STORE | _SEE_TOOLS | {"browser"}

_WRITE_AFTER_PAGE_NOTICE = (
    "You already have tool results. Write the answer in your own words now. "
    "Do not paste the page or the search list. Do not scrape a URL that just "
    "failed. If a page would not load, say so and work from what you have."
)

_WRITE_AFTER_THINK_NOTICE = (
    "Your reasoning is done. Write the answer in chat now, in your own words. "
    "Do not keep outlining. Do not call a tool unless the ask still needs one."
)

_WRITE_AFTER_ALGEBRA_NOTICE = (
    "You already have a tool result. Write the chat line now, in your own words. "
    "If they have not given a problem, ask what they want, do not paste a "
    "warmup. If they have, copy the latex: line into $$ $$ and walk the steps. "
    "Do not call another tool unless the ask still needs one."
)

_WRITE_AFTER_CALC_NOTICE = (
    "You already have the calculator result. Write the chat line now. "
    "It must include the numeric answer from the tool. "
    "'What's next?' or 'easy enough' without the number is not an answer. "
    "Do not call the calculator again."
)

_WRITE_AFTER_TOOL_NOTICE = (
    "You already have a tool result. Answer their question now in plain "
    "words. Do not paste the raw tool output, a formula line, a data "
    "header, or the word Done. Write one short sentence a person can read."
)

# Last line on a round that must not run anything. The tool list stays so
# the request still extends the one before it.
_TOOL_FREE_NUDGE = "Answer in plain words. Do not call anything."


def append_tool_free_nudge(messages: list[dict[str, Any]]) -> None:
    """Append the plain-answer line once, after everything already sent."""
    if (
        messages
        and messages[-1].get("role") == "system"
        and messages[-1].get("content") == _TOOL_FREE_NUDGE
    ):
        return
    messages.append({"role": "system", "content": _TOOL_FREE_NUDGE})


def write_after_algebra_notice(tool: str) -> str:
    """Write-up nudge after algebra. Calculator must state the number."""
    if (tool or "").strip() in {"calculator", "units"}:
        return _WRITE_AFTER_CALC_NOTICE
    return _WRITE_AFTER_ALGEBRA_NOTICE


_JS_SHELL_BROWSER_NOTICE = (
    "That page is a JavaScript shell, scrape cannot read it. Call "
    "browser(action=open, url={url}) so they can Allow her window. "
    "Read the tab after it loads. Do not invent what the page says."
)

# Room left for the summary pin when deciding what still fits as raw history.
# The real pin is capped separately; this only keeps allocate_history from
# filling the window so tightly that the pin itself would force another drop.
_SUMMARY_RESERVE_TOKENS = SUMMARY_RESERVE_TOKENS
_MAX_SUMMARY_CHARS = MAX_SUMMARY_CHARS

_SUMMARY_SYSTEM = """
You compress older turns of a conversation so a later model call can still use them.
Write only the filled-in form. No preamble.

In SUMMARY, keep exact numbers with their units, equations or LaTeX, code
identifiers, and decisions word for word. Do not round, paraphrase, or drop them.
A later step also copies those values from the original turns, so omitting
one does not delete it, but the paragraph should still name them.

FACTS are rare. Only list durable identity or preference truths that should
still matter months from now (job, school, name preferences, standing project
ownership, lasting constraints). Do NOT list: questions asked, tasks in
progress, what was discussed, tool calls, file contents, one-off requests,
or anything that is only about this chat. When unsure, write NONE. Most
excerpts should have FACTS: NONE.
""".strip()

_SUMMARY_USER = """Previous summary (may be empty):
{previous}

New excerpt to fold in:
{excerpt}

Reply in exactly this form:
SUMMARY: <one short paragraph, at most {max_chars} characters>
FACTS:
- <durable fact, or NONE if none, usual answer is NONE>"""

# Hard cap: even a chatty compress pass cannot flood the History review queue.
_MAX_PROPOSED_FACTS = 2

# Telegraph policy every turn. Cards in skills.py author the long form and
# classify turns; they are not pasted into the prompt. Byte-stable so the
# prefix cache lives. Slowly changing session lines (profile, theme, the
# spoken policy) pin after this. The tail still varies (preflight, clock).
TOOL_POLICY = full_tool_policy()
STATIC_TOOL_POLICY = TOOL_POLICY


def static_system_prefix(persona: str) -> list[dict[str, str]]:
    """Byte-stable system prefix for KV/prefix cache across turns.

    Persona + the compact tool policy. Slowly changing session context
    is pinned after this list, still ahead of history. Only this-turn
    lines (clock, preflight, lessons) trail history.
    """
    return [
        {"role": "system", "content": persona},
        {"role": "system", "content": STATIC_TOOL_POLICY},
    ]


def static_prefix_text(persona: str) -> str:
    """Concatenated static prefix for equality checks in tests."""
    return "\n".join(m["content"] for m in static_system_prefix(persona))


class _StoppedError(Exception):
    """Raised internally when the cooperative cancel flag is seen mid-stream."""


class _CloseError(Exception):
    """The ceiling asked the turn to finish from work already in hand."""


_CLOSE_NUDGE = (
    "Time is up. Stop searching and stop opening pages. Finish from the "
    "sources you already opened. If they asked for a file, call document "
    "once with the full body, and say plainly what you did not get to. "
    "If they did not ask for a file, answer in text. Do not call any other "
    "tool. Where sources disagree, keep the disagreement. Leave out any "
    "number you did not actually read."
)

_CLOSE_PARTIAL = (
    "I closed with what I already had. I did not finish every source."
)

# Wait note painted while a discarded plain-only round is asked again. It is
# a placeholder, not a draft, and never belongs in the finished reply.
_RETRY_NOTE = "Checking again..."

# A kept draft whose terms mostly reappear in the final round was restated by
# it. Below this share the final round is a wrap-up and the draft stays.
_RESTATED_SHARE = 0.6

_DRAFT_TERM = re.compile(r"\d+(?:\.\d+)?|[^\W\d_]{4,}")
