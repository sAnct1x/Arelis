from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import uuid4

from arelis.core.bus import EventBus
from arelis.core.compaction import (
    COMPACTION_MARKER,
    MAX_SUMMARY_CHARS,
    SUMMARY_RESERVE_TOKENS,
    compaction_prompt_line,
)
from arelis.core.context import (
    TokenRatios,
    allocate_history,
    message_tokens,
    prompt_char_count,
    split_recent_history,
)
from arelis.core.dash_filter import DashFilter, clean_dashes_counted
from arelis.core.events import Event, EventType
from arelis.core.facts import facts_prompt_line
from arelis.core.json_tools import (
    ThinkingStripper,
    parse_fallback_payload,
    strip_thinking_text,
)
from arelis.core.look import (
    LookTurn,
    build_see_record,
    frame_sha256,
    inspect_ocr_text,
    look_answer_refuse,
    look_receipt,
    next_look_call,
    ocr_deferral,
)
from arelis.core.memory import (
    SessionMemory,
    tool_passthrough_note,
    tool_trace_note,
)
from arelis.core.receipts import (
    append_action_ledger,
    format_action_receipt,
)
from arelis.core.skills import (
    full_tool_policy,
)
from arelis.core.turn_context import TurnContext
from arelis.core.turn_telemetry import TurnTimer
from arelis.llm.errors import classify_turn_failure
from arelis.llm.router import ModelRole, ModelRouter
from arelis.location.privacy import StreamRedactor
from arelis.location.privacy import current as current_redactor
from arelis.location.privacy import redact as redact_location
from arelis.memory.store import MemoryStore
from arelis.tools.base import ToolRegistry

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

log = logging.getLogger(__name__)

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


def _tool_arg_progress_line(name: str, chars: int) -> str:
    count = str(chars)
    label = _TOOL_ARG_LABELS.get(name)
    if label:
        return f"Writing {label}, {count} characters so far"
    return f"Still writing, {count} characters so far"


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


def should_redirect_wander_to_sms(
    name: str,
    expected: set[str],
    *,
    tools_used: set[str] | None = None,
    sms_failed: bool = False,
) -> bool:
    """True when a wander tool should be rewritten to send_sms.

    Looking at or editing a picture is never a text. Even a leftover SMS
    expected-set must not steal vision / ocr / image / image_edit / camera.
    """
    used = tools_used or set()
    if name in _SEE_NO_SMS_REDIRECT:
        return False
    if "send_sms" not in expected or "send_sms" in used or sms_failed:
        return False
    return name in _SMS_WANDER


def _hide_daily_wander(visible: set[str], expected: set[str]) -> set[str]:
    """Drop tools that burn rounds on weather / SMS / email / agenda turns."""
    hide: set[str] = set()
    if "weather" in expected:
        hide |= _WEATHER_WANDER
    if expected & {"send_sms", "send_email", "agenda"}:
        hide.update(_SMS_WANDER)
        if "weather" not in expected:
            hide.add("weather")
    # Nickname + body is enough for send_sms. Offering contacts on that
    # turn is how every Qwen 3.5 size on this card burned a round looking
    # up "wife" instead of sending. A contacts *ask* still has contacts
    # in expected and keeps the tool.
    if "send_sms" in expected and "contacts" not in expected:
        hide.add("contacts")
    # A look/edit turn must still see those tools even if SMS leaked in.
    if expected & _SEE_NO_SMS_REDIRECT:
        hide -= set(_SEE_NO_SMS_REDIRECT)
        hide.add("send_sms")
    if "image_edit" in expected:
        hide.add("image")
    if "browser" in expected:
        hide.update(_BROWSER_WANDER)
    if expected & _LOCAL_STORE and "browser" not in expected:
        # user_location is here for the same reason it is in _WEATHER_WANDER
        # (see 6203c8b). call_redirects.redirect_local_store already rewrites
        # it on a tasks / goals / memory / contacts turn, which means it is
        # known wander there — offering it anyway just lets the model spend a
        # round the redirect then has to undo. Where the user is standing has
        # no bearing on what is in their own task list.
        hide.update(
            {
                "browser",
                "scrape",
                "web_fetch",
                "weather",
                "web_search",
                "user_location",
            }
        )
    # Calendar / memory / look / clipboard turns must not offer a leftover SMS.
    if "send_sms" not in expected and expected & (
        {"agenda", "weather"} | _LOCAL_STORE | _SEE_TOOLS
    ):
        hide.add("send_sms")
    if "send_email" not in expected and expected & (
        {"agenda", "weather"} | _LOCAL_STORE | _SEE_TOOLS
    ):
        hide.add("send_email")
    if not hide:
        return set(visible)
    return set(visible) - hide


def _offer_expected(
    visible: set[str], expected: set[str], available_all: set[str]
) -> set[str]:
    """Skill subset can drop a tool that preflight later marked expected."""
    return set(visible) | (expected & available_all)


def _is_openai_content_parts(content: Any) -> bool:
    """True for text/image_url parts. Those must stay a list for llama.cpp."""
    if not isinstance(content, list) or not content:
        return False
    for item in content:
        if not isinstance(item, dict):
            return False
        if item.get("type") not in {"text", "image_url"}:
            return False
    return True


def _normalize_tool_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make history safe to send back to the model server after a tool round.

    Injected calls used to store ``arguments`` as a JSON string while native
    calls used a dict. The model server then 400s with "can't find closing '}'" on the
    next step, including the no-tools JSON fallback, and the turn dies.
    Image turns are a list of content parts. Dumping that list to a JSON
    string is how attached pictures never reached llama.cpp.
    """
    out: list[dict[str, Any]] = []
    for msg in messages:
        item = dict(msg)
        content = item.get("content")
        if (
            content is not None
            and not isinstance(content, str)
            and not _is_openai_content_parts(content)
        ):
            item["content"] = json.dumps(content, default=str)
        calls = item.get("tool_calls")
        if isinstance(calls, list):
            fixed: list[dict[str, Any]] = []
            for call in calls:
                if not isinstance(call, dict):
                    continue
                slot = dict(call)
                fn = dict(slot.get("function") or {})
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        fn["arguments"] = json.loads(args) if args.strip() else {}
                    except json.JSONDecodeError:
                        fn["arguments"] = {}
                elif not isinstance(args, dict):
                    fn["arguments"] = {}
                slot["function"] = fn
                fixed.append(slot)
            item["tool_calls"] = fixed
        out.append(item)
    return out


def _is_tool_object_400(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "http 400" in text or "closing '}'" in text


def _tool_followup_fallback(
    out: str,
    tool: str = "",
    ask: str = "",
    data: dict[str, Any] | None = None,
) -> str:
    """Use the last successful tool output when the model cannot phrase it."""
    from arelis.core.failure_copy import chat_followup_from_tool

    return chat_followup_from_tool(tool, out, ask=ask, data=data)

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


def _tool_intent_label(tool_calls: list[dict[str, Any]]) -> str:
    """Short Thinking/STATUS line once a native tool call is parsed."""
    if not tool_calls:
        return ""
    first = tool_calls[0] or {}
    fn = first.get("function") if isinstance(first, dict) else None
    if isinstance(fn, dict):
        name = str(fn.get("name") or "").strip()
        raw_args = fn.get("arguments")
    else:
        name = str(first.get("name") or "").strip()
        raw_args = first.get("arguments") or first.get("args")
    args: dict[str, Any] = {}
    if isinstance(raw_args, dict):
        args = raw_args
    elif isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                args = parsed
        except (TypeError, ValueError, json.JSONDecodeError):
            args = {}
    if name == "browser":
        action = str(args.get("action") or "open").strip().lower() or "open"
        target = str(args.get("url") or args.get("target") or "").strip()
        if action == "open":
            return f"Opening {target or 'browser'}…"
        if target:
            return f"Browser {action}: {target}…"
        return f"Browser {action}…"
    if name:
        from arelis.ui.status_copy import tool_status_line

        return tool_status_line(name, args)
    return ""


def _native_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Model-server-style tool_call dict for injected draft executions.

    ``arguments`` must be an object. A JSON string here is what triggers
    the model server HTTP 400 "Value looks like object, but can't find closing '}'".
    """
    return {
        "type": "function",
        "id": f"inject-{name}-{uuid4().hex[:8]}",
        "function": {
            "name": name,
            "arguments": dict(args),
        },
    }


def now_line(config: dict[str, Any] | None = None) -> str:
    """The current local date and time, for the system prompt.

    The clock is the one fact about the present that needs no network and no
    tool call, and without it she answers "what day is it" with a web search or
    with the year she was trained in. It also lets her reason about "next
    Friday" well enough to hand the phrase to the schedule tool, which is what
    actually resolves it.
    """
    now = datetime.now().astimezone()
    # 12-hour with AM/PM. A 24-hour 02:31 was read back as 2:31 PM.
    stamp = now.strftime("%A, %d %B %Y, %I:%M %p").replace(" 0", " ")
    loc = (config or {}).get("location") or {}
    if not bool(loc.get("enabled", True)):
        return (
            f"Right now it is {stamp}. Use this for anything about today, "
            "tomorrow, or the current year. It is the clock on this machine, so it "
            "is reliable; do not search the web to find out the date."
        )
    zone = now.strftime("%Z") or "local time"
    return (
        f"Right now it is {stamp} ({zone}). Use this for anything about today, "
        "tomorrow, or the current year. It is the clock on this machine, so it "
        "is reliable; do not search the web to find out the date."
    )


def theme_line() -> str:
    """The theme on the screen, for the system prompt.

    Same reason as the clock. Without it she answers "what theme am I on"
    with "I don't know": guessing a room would be a lie, and nothing else
    on the turn names the one that is actually up. The words are the spoken
    name: the View menu label with any parenthetical dropped.
    """
    from arelis.ui.theme_tokens import theme_spoken_name

    name = theme_spoken_name()
    return (
        f"The screen theme right now is {name}. "
        "If they ask what theme or skin this is, say that name in plain words. "
        "It is the theme on this screen, so it is reliable. Do not guess a different one."
    )


def theme_reply_if_needed(user_text: str, draft: str) -> str | None:
    """Plain theme name when they asked and the draft does not already say it.

    A refusal, a different theme, or the menu's parenthetical is not the
    answer. She says the plain name.
    """
    from arelis.core.claims import answer_looks_like_refusal
    from arelis.core.intent_catalog import looks_like_theme_ask
    from arelis.ui.theme_tokens import theme_menu_label, theme_spoken_name

    if not looks_like_theme_ask(user_text):
        return None
    name = theme_spoken_name()
    menu = theme_menu_label()
    body = draft or ""
    echoed_aside = "(" in menu and menu.lower() in body.lower()
    if name.lower() in body.lower() and not echoed_aside and not answer_looks_like_refusal(body):
        return None
    return f"You're on {name}."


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


def _with_round_gap(previous: str, incoming: str) -> str:
    """Blank line between a kept draft and the next round's text."""
    if not previous.strip() or not incoming:
        return incoming
    if previous.endswith("\n\n") or incoming.startswith("\n\n"):
        return incoming
    if previous.endswith("\n") and incoming.startswith("\n"):
        return incoming
    body = incoming.lstrip("\n")
    if not body:
        return incoming
    return "\n\n" + body


# Wait note painted while a discarded plain-only round is asked again. It is
# a placeholder, not a draft, and never belongs in the finished reply.
_RETRY_NOTE = "Checking again..."

# A kept draft whose terms mostly reappear in the final round was restated by
# it. Below this share the final round is a wrap-up and the draft stays.
_RESTATED_SHARE = 0.6

_DRAFT_TERM = re.compile(r"\d+(?:\.\d+)?|[^\W\d_]{4,}")


def _draft_terms(text: str) -> set[str]:
    return set(_DRAFT_TERM.findall(text.lower()))


def _kept_draft(painted: str, final_streamed: str) -> str:
    """What is still on screen above the final round's own text (#259).

    ``painted`` already reflects every retract, so this is only what the
    user is looking at, never a withdrawn round's draft. Empty when the
    final round is not the tail of the bubble or nothing sits above it.
    """
    shown = painted.rstrip()
    tail = final_streamed.strip()
    if not tail or not shown.endswith(tail):
        return ""
    kept = shown[: len(shown) - len(tail)].strip()
    if kept.startswith(_RETRY_NOTE):
        kept = kept[len(_RETRY_NOTE) :].strip()
    return kept


def _restates(kept: str, final: str) -> bool:
    """True when ``final`` repeats the kept draft rather than wrapping it up.

    #389 appended every draft and a real wrap-up that re-derived the steps
    saved them twice. Then the draft is dropped and the final stands alone.
    """
    terms = _draft_terms(kept)
    if not terms:
        return True
    shared = len(terms & _draft_terms(final))
    return shared / len(terms) >= _RESTATED_SHARE


class _LiveAnswer:
    """Decides which part of a model stream is safe to paint into the chat now.

    Two kinds of text must not reach the bubble. Reasoning markup, which belongs
    in the thinking dock. And a JSON fallback payload, which is an instruction
    rather than an answer: streaming {"tool": "workspa... into the chat and
    deleting it a moment later is worse than showing nothing at all.

    Telling a payload from prose only needs the opening characters, so output is
    held until _STREAM_DECIDE_CHARS of them have arrived. That is under one
    word, so the pause is not perceptible.

    Prose that turns out to be a preamble to a tool call is not handled here.
    It cannot be: at the time the words arrive there is nothing to distinguish
    them from an answer. A native tool call leaves that prose on screen. A
    call parsed from the text is retracted by the dispatcher, from the
    parser's source flag. A later finish retracts a kept draft only when
    the final answer does not extend it.
    """

    def __init__(self) -> None:
        self._stripper = ThinkingStripper()
        self._dashes = DashFilter()
        self._hold = ""
        self._decided = False
        self._suppressed = False
        self.published = ""

    def feed(self, chunk: str) -> tuple[str, bool]:
        """Return (text to publish now, whether to retract what came before)."""
        visible = self._stripper.feed(chunk)
        retract = self._stripper.take_reset()
        if retract:
            self._reset()
        return self._absorb(visible), retract

    def flush(self) -> str:
        """Release held text once the stream is over."""
        released = self._absorb(self._stripper.flush(), final=True)
        tail = self._dashes.flush()
        if tail:
            self.published += tail
            released += tail
        return released

    def _reset(self) -> None:
        self._dashes = DashFilter()
        self._hold = ""
        self._decided = False
        self._suppressed = False
        self.published = ""

    def _absorb(self, visible: str, *, final: bool = False) -> str:
        if self._suppressed:
            return ""
        if not self._decided:
            self._hold += visible
            candidate = self._hold.lstrip()
            if not final and len(candidate) < _STREAM_DECIDE_CHARS:
                return ""
            self._decided = True
            self._hold = ""
            if candidate.startswith(("{", "```")):
                self._suppressed = True
                return ""
            visible = candidate
        if not visible:
            return ""
        visible = self._dashes.feed(visible)
        if not visible:
            return ""
        self.published += visible
        return visible


def _place_turn_tail(
    messages: list[dict[str, Any]],
    turn_tail: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Put this turn's system lines after history and before the latest user line.

    Later rounds append assistant and tool messages after that user line.
    The tail stays where it was placed, so the bytes in front of it do not move.
    """
    if not turn_tail:
        return messages
    last_user = None
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            last_user = index
            break
    if last_user is None:
        return [*messages, *turn_tail]
    return [*messages[:last_user], *turn_tail, *messages[last_user:]]


def _pin_tool_round_hint(messages: list[dict[str, Any]]) -> None:
    """Put the tool-round note just after the latest real user line, once.

    Appending it at the end of every round makes the next round diverge
    where the previous round ended. Leaving it in place lets the tool
    result extend the previous request.
    """
    last_user = None
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("turn_query"):
            last_user = index
            break
    if last_user is None:
        for index in range(len(messages) - 1, -1, -1):
            if messages[index].get("role") != "user":
                continue
            content = str(messages[index].get("content") or "").strip()
            if content.startswith("<tool_response>"):
                continue
            last_user = index
            break
    if last_user is None:
        return
    slot = last_user + 1
    if (
        slot < len(messages)
        and messages[slot].get("role") == "system"
        and messages[slot].get("content") == _TOOL_ROUND_HINT
    ):
        return
    if slot < len(messages):
        return
    messages.insert(slot, {"role": "system", "content": _TOOL_ROUND_HINT})


def _group_rows(groups: list[list[dict[str, Any]]]) -> int:
    return sum(len(group) for group in groups)


def _group_tokens(groups: list[list[dict[str, Any]]], ratio: float) -> int:
    return sum(
        message_tokens(row, chars_per_token=ratio) for group in groups for row in group
    )


def _drop_prompt_block(
    groups: list[list[dict[str, Any]]],
    *,
    max_rows: int,
    token_budget: int,
    chars_per_token: float,
    min_groups: int,
) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]]]:
    """When the row cap or the token budget trips, keep about half.

    The cut is on chat-message boundaries. Dropping two or three rows off
    the front every turn is what makes the prefix cache miss right after
    the persona and the tools. A block leaves room, so the next many turns
    extend the same prefix. Under both limits, nothing is dropped.
    """
    if not groups:
        return [], []
    over_rows = max_rows > 0 and _group_rows(groups) > max_rows
    over_tokens = token_budget > 0 and _group_tokens(groups, chars_per_token) > token_budget
    if not over_rows and not over_tokens:
        return list(groups), []
    row_limit = (max_rows // 2) if over_rows else None
    token_limit = (token_budget // 2) if over_tokens else None
    floor = max(1, min(int(min_groups), len(groups)))
    kept = list(groups)
    while len(kept) > floor:
        too_many = row_limit is not None and _group_rows(kept) > row_limit
        too_fat = (
            token_limit is not None and _group_tokens(kept, chars_per_token) > token_limit
        )
        if not too_many and not too_fat:
            break
        kept.pop(0)
    dropped = [row for group in groups[: len(groups) - len(kept)] for row in group]
    return kept, dropped


class AgentLoop:
    """One user turn: alternate model steps and tool calls until an answer.

    Invariants the rest of the app relies on:
    - Exactly one terminal event per turn (ASSISTANT_DONE or ERROR). The desktop
      UI clears its busy state on those, so an early return without one leaves
      the composer disabled. terminal_sent records that it happened, so the
      orchestrator does not add a second one on top.
    - Answer text is streamed as it arrives. A native tool call leaves that
      draft on screen until the final answer replaces it. A call parsed from
      the text is retracted. A plain re-ask retracts that draft only to
      swap in a short wait note, so the bubble is never empty.
      ASSISTANT_RETRACT is also for a failed stream, and a final answer
      that does not extend what was already painted. The next round's
      text starts a new paragraph when a draft is still up.
    - Confirmation is requested before a write or image call, never after.
    """

    def __init__(
        self,
        bus: EventBus,
        router: ModelRouter,
        tools: ToolRegistry,
        memory: SessionMemory,
        persona: str,
        config: dict[str, Any],
        *,
        request_confirm: ConfirmFn,
        is_cancelled: Callable[[], bool],
        is_paused: Callable[[], bool] | None = None,
    ) -> None:
        self.bus = bus
        self.router = router
        if hasattr(router, "think_sink"):
            router.think_sink = self._publish_think_stream
        self.tools = tools
        # The registry outlives this loop. A later turn builds a new loop
        # and must still see the groups load_tools recorded.
        shared = getattr(self.tools, "loaded_groups", None)
        self.loaded_groups: list[str] = shared if isinstance(shared, list) else []
        self.memory = memory
        self.persona = persona
        self.config = config
        self.request_confirm = request_confirm
        self.is_cancelled = is_cancelled
        self.is_paused = is_paused or (lambda: False)
        agent = config.get("agent") or {}
        self._default_max_rounds = int(agent.get("max_rounds", 8))
        self.max_rounds = self._default_max_rounds
        self.tool_output_chars = int(agent.get("tool_output_chars", 14000))
        self.confirm_writes = bool(agent.get("confirm_writes", True))
        self.confirm_image = bool(agent.get("confirm_image", True))
        self.confirm_send = bool(agent.get("confirm_send", True))
        self.confirm_browser = bool(agent.get("confirm_browser", True))
        self.confirm_desktop = bool(agent.get("confirm_desktop", True))
        self.confirm_vision = bool(agent.get("confirm_vision", True))
        self.confirm_run = bool(agent.get("confirm_run", True))
        self.ask_is_grant = bool(agent.get("ask_is_grant", True))
        run_tool = self.tools.get("run_script")
        if run_tool is not None:
            run_tool.is_cancelled = is_cancelled
        vision_tool = self.tools.get("vision")
        if vision_tool is not None:
            vision_tool.is_cancelled = is_cancelled
        image_tool = self.tools.get("image")
        if image_tool is not None:
            image_tool.is_cancelled = is_cancelled
        self.json_fallback = bool(agent.get("json_fallback", True))
        self.terminal_sent = False
        # First model token, thinking chunk, tool call, or argument progress
        # of this turn. Voice merge is allowed only while this is still false.
        self.model_started = False
        self._cut_short_noted = False
        self._tool_arg_line = ""
        # Set when a continuation cancels this call to rerun it combined.
        # The cancel must not paint "Stopped."
        self.restart_quietly = False
        # Tools that have actually run this turn. The orchestrator reads this
        # while building a confirm card, to warn when a send is being approved
        # in the same turn that read the inbox.
        self.tools_used: set[str] = set()
        # Set from agenda create results this turn. _finish uses them so a
        # reply cannot say the event was added after every create failed.
        self._agenda_create_ok = False
        self._agenda_create_failed = False
        self._agenda_create_where = ""
        self._image_ready_ok = False
        # What is currently painted in the chat bubble, so a hard cancel can
        # keep it instead of replacing a half-written answer with "Stopped."
        self._painted = ""
        self._somatic_emitted = False
        # The next publish of a later round inserts a blank line when this
        # is set. A tool round that keeps the draft sets it. A retract clears it.
        self._round_gap = False
        # One line per tool call, carried into memory so the next turn knows
        # which file was written or which page was read.
        self._trace: list[str] = []
        # Last Horizons distance summary this turn. _finish uses it so a
        # later reply cannot invent a closest or farthest.
        self._horizons_distance_text = ""
        self._horizons_distance_ask = ""
        # Learned chars-per-token per model. Starts at 4.0 and corrects from
        # prompt_eval_count so fit_messages does not stay a permanent guess.
        self._token_ratios = TokenRatios()
        self._timer: TurnTimer | None = None
        self._look: LookTurn | None = None
        self._turn_source = "chat"
        self._receipts: list[dict[str, Any]] = []
        self._expected_tools: set[str] = set()
        self._turn_role: ModelRole | None = None
        self._escalated = False
        self._turn_num_ctx: int | None = None
        self._last_round_thinking = False
        # Thinking from the round in progress. dispatch_calls copies it
        # onto the tool-call row so the next request can send it back.
        self._round_reasoning = ""
        self._fail_replan_used = False
        # After a tool error the next model step must retry or answer, not
        # spend a thinking budget that keeps the hung clock alive.
        self._think_off_next = False
        self._active_plan = None
        # Ceiling asked for a close. _in_close means that pass is running,
        # so the same flag does not abort the answer it just asked for.
        self._close_requested = False
        self._in_close = False
        # Set when a close lands on a step that already has complete calls.
        # The close pass reads it so that work is not replaced by the partial.
        self._close_kept_calls = False
        self._active_turn: TurnContext | None = None
        from arelis.browser.live import set_hit_sink

        set_hit_sink(self._on_watch_hit)

    async def run(
        self,
        text: str,
        role: ModelRole,
        *,
        source: str = "chat",
        route_reason: str = "default",
        stopped_ask: str = "",
        typed_text: str | None = None,
        staged_files: Any = None,
    ) -> None:
        try:
            await self._run(
                text,
                role,
                source=source,
                route_reason=route_reason,
                stopped_ask=stopped_ask,
                typed_text=typed_text,
                staged_files=staged_files,
            )
        except _StoppedError:
            if self.restart_quietly:
                self.restart_quietly = False
                self.terminal_sent = True
                return
            if self._timer is not None:
                blurb = self._timer.finish("stopped")
                await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
            await self._cancel_notice()
        except asyncio.CancelledError:
            # A continuation is restarting this call. Do not paint
            # "Stopped." and do not mark the fragment cancelled. That row
            # stays, and the next voice turn reads it with the new line.
            if self.restart_quietly:
                self.restart_quietly = False
                self.terminal_sent = True
                raise
            # Hard cancel from the stop button. Close the turn out properly on
            # the way past so the UI is not left with an orphaned draft, then
            # let the cancellation continue up to the orchestrator.
            if self._timer is not None:
                blurb = self._timer.finish("cancelled")
                await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
            await self._cancel_notice()
            raise
        finally:
            from arelis.look_scratch import keep_look_files, sweep_look_scratch

            sweep_look_scratch(keep=keep_look_files(text))

    async def _run(
        self,
        text: str,
        role: ModelRole,
        *,
        source: str = "chat",
        route_reason: str = "default",
        stopped_ask: str = "",
        typed_text: str | None = None,
        staged_files: Any = None,
    ) -> None:
        self._horizons_distance_text = ""
        self._horizons_distance_ask = ""
        self._last_sent_messages = None
        self._close_kept_calls = False
        ctx = await self._prepare_turn(
            text,
            role,
            source=source,
            route_reason=route_reason,
            stopped_ask=stopped_ask,
            typed_text=typed_text,
            staged_files=staged_files,
        )
        if ctx is None:
            return
        self._active_turn = ctx
        try:
            if await self._maybe_voice_lane(ctx):
                return
            for round_i in range(1, self.max_rounds + 1):
                if self._wants_close():
                    await self._close_from_gathered(ctx)
                    return
                try:
                    if await self._run_round(ctx, round_i):
                        return
                except _CloseError:
                    await self._close_from_gathered(ctx)
                    return
            if self._wants_close():
                await self._close_from_gathered(ctx)
                return
            await self._force_final_answer(ctx)
        finally:
            self._active_turn = None

    def request_close(self) -> None:
        """Finish from work already in hand. Stop still cancels outright."""
        if self._in_close or self.terminal_sent:
            return
        self._close_requested = True

    def _wants_close(self) -> bool:
        return bool(self._close_requested) and not self._in_close

    async def _close_from_gathered(self, ctx: TurnContext) -> None:
        """One pass, no more searches. Document only if they asked for a file."""
        from arelis.core.loop_helpers import chart_only_failure

        # A chart that never drew does not need another model pass. That
        # pass is what used to end as "I did not finish every source."
        reply = chart_only_failure(ctx.ledger, self)
        if reply:
            self._in_close = True
            self._close_requested = False
            await self._finish(reply, ctx.sources, streamed="")
            return
        self._in_close = True
        self._close_requested = False
        await self.bus.publish(
            Event(EventType.THINKING, {"text": "closing with what I have"})
        )
        nudge = _CLOSE_NUDGE
        from arelis.core.turn_scratch import read_back_still_owed

        if read_back_still_owed(ctx.text, getattr(self, "_trace", ())):
            nudge = (
                nudge
                + " They asked to read a file back. That one workspace read"
                " is still allowed. Call workspace with action read on that"
                " file, then quote what it says. Do not call anything else."
            )
        ctx.messages.append({"role": "user", "content": nudge})
        done = await self._run_round(ctx, self.max_rounds + 1)
        # Native tools rejected: one JSON-fallback pass, still inside the close.
        if not done and not self.terminal_sent and ctx.fallback_mode:
            done = await self._run_round(ctx, self.max_rounds + 1)
        if done:
            return
        if ctx.last_ok_tool_name == "document" and ctx.last_ok_tool_out:
            note = _tool_followup_fallback(
                ctx.last_ok_tool_out,
                ctx.last_ok_tool_name,
                ask=ctx.text,
                data=ctx.last_ok_tool_data,
            )
        else:
            note = _CLOSE_PARTIAL
        await self._finish(note, ctx.sources, streamed="")

    async def _prepare_turn(
        self,
        text: str,
        role: ModelRole,
        *,
        source: str = "chat",
        route_reason: str = "default",
        stopped_ask: str = "",
        typed_text: str | None = None,
        staged_files: Any = None,
    ) -> TurnContext | None:
        from arelis.core.turn_prepare import prepare_turn
        return await prepare_turn(
            self,
            text,
            role,
            source=source,
            route_reason=route_reason,
            stopped_ask=stopped_ask,
            typed_text=typed_text,
            staged_files=staged_files,
        )

    def _voice_lane_will_speak(self) -> bool:
        """Same gate _finish uses before it hands a reply to the speaker."""
        voice = self.config.get("voice") or {}
        tts = voice.get("tts") if isinstance(voice, dict) else None
        tts_on = True if not isinstance(tts, dict) else bool(tts.get("enabled", True))
        return (
            bool(voice.get("enabled"))
            and tts_on
            and getattr(self, "_turn_source", "chat") != "mobile"
        )

    async def _speak_voice_lane_filler(self) -> None:
        """Speak a short line before the tool loop. Not stored as the answer."""
        from arelis.core.voice_lane import filler_text

        line = filler_text(self.config)
        await self.bus.publish(
            Event(EventType.THINKING, {"text": f"voice_lane filler={line}"})
        )
        if not self._voice_lane_will_speak():
            return
        await self.bus.publish(Event(EventType.VOICE_SPEAK, {"text": line}))

    async def _maybe_voice_lane(self, ctx: TurnContext) -> bool:
        """Run the short spoken first pass. True when the turn is already finished.

        A direct answer ends the turn here. A tool signal speaks a filler and
        leaves the already-prepared full-tool context for the normal loop.
        Spoken turns that already expect a tool skip the probe, speak the
        same filler, and keep today's tool request so the schema prefix
        stays warm.
        """
        from arelis.core.voice_lane import (
            VOICE_LANE_MAX_TOKENS,
            build_first_pass_messages,
            first_pass_needs_tool,
            should_run_first_pass,
            should_speak_routed_filler,
        )

        if getattr(self, "_look", None) is not None:
            return False
        if should_speak_routed_filler(ctx, self.config) and not should_run_first_pass(
            ctx, self.config
        ):
            await self._speak_voice_lane_filler()
            if self._timer is not None:
                self._timer.mark("voice_lane", result="routed")
            return False
        if not should_run_first_pass(ctx, self.config):
            return False
        messages = await build_first_pass_messages(self, ctx)
        try:
            raw, tool_calls, _streamed = await self._stream_round(
                self._turn_role,
                messages,
                None,
                round_n=0,
                expect_tools=False,
                hold_paint=True,
                num_predict=VOICE_LANE_MAX_TOKENS,
            )
        except (_StoppedError, asyncio.CancelledError, _CloseError):
            raise
        except Exception as exc:
            await self._retract()
            failure = classify_turn_failure(
                exc,
                model=self.router.model_for(self._turn_role),
                role=str(self._turn_role or ""),
                config=self.config,
                backend=getattr(self.router, "provider", None),
            )
            await self._publish_error(failure.chat, detail=failure.detail)
            return True
        content = strip_thinking_text(raw)
        if tool_calls or first_pass_needs_tool(content):
            await self._retract()
            await self._speak_voice_lane_filler()
            if self._timer is not None:
                self._timer.mark("voice_lane", result="handoff")
            return False
        if self._timer is not None:
            self._timer.mark("voice_lane", result="answer")
        await self._finish(content, ctx.sources, streamed="")
        return True

    async def _run_round(self, ctx: TurnContext, round_i: int) -> bool:
        from arelis.core.turn_round import run_round
        return await run_round(self, ctx, round_i)

    async def _force_final_answer(self, ctx: TurnContext) -> None:
        """Last round after the loop has spent its budget.

        The tool list stays. The last line tells the model to answer in words.
        A tool call on this round is ignored.
        """
        # Already a wrap-up. Do not let a late ceiling abort this stream.
        self._in_close = True
        self._close_requested = False
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {"text": f"max rounds ({self.max_rounds}) reached, forcing answer"},
            )
        )
        force_msgs = [
            *ctx.messages,
            {
                "role": "user",
                "content": (
                    "Stop calling tools. Provide your best final answer now "
                    "from the information gathered. If the pages you opened "
                    "were listicles or thin, say the sources were weak, do "
                    "not rank or declare a winner from them. If you lack a "
                    "tool warrant for a precise or contingent claim, say you "
                    "do not know."
                ),
            },
        ]
        append_tool_free_nudge(force_msgs)
        try:
            raw_final, _ignored_calls, streamed = await self._stream_round(
                self._turn_role,
                force_msgs,
                ctx.chat_tools or None,
                round_n=self.max_rounds + 1,
                expect_tools=False,
            )
        except (_StoppedError, asyncio.CancelledError):
            raise
        except Exception as exc:
            await self._retract()
            failure = classify_turn_failure(
                exc,
                model=self.router.model_for(self._turn_role),
                role=str(self._turn_role or ""),
                config=self.config,
                backend=getattr(self.router, "provider", None),
            )
            await self._publish_error(failure.chat, detail=failure.detail)
            return

        final_content = strip_thinking_text(raw_final)
        # Force-final often arrives as {"final":"..."} after JSON-fallback
        # prompting; unwrap before shipping so the user never sees the envelope.
        if self.json_fallback:
            parsed_final = parse_fallback_payload(final_content, strict=False)
            if parsed_final and parsed_final["kind"] == "final":
                final_content = parsed_final["text"]
                streamed = ""
        refuse = _exactness_finish_refuse(
            final_content,
            exact_need=ctx.exact_need,
            ledger=ctx.ledger,
            numeric_gate=ctx.numeric_gate,
            evidence_gate=ctx.evidence_gate,
            send_path=ctx.is_send_path(self._expected_tools),
            declined_tools=ctx.declined_tools,
            declined_calls=ctx.declined_calls,
            requested_tools=_turn_requested_tools(self, ctx),
            messages=ctx.messages,
        )
        if refuse is None:
            refuse = self._look_refuse(final_content)
        if refuse is not None:
            await self._retract()
            if self._timer is not None:
                self._timer.mark("exactness", gate="refuse", reason="max_rounds")
            await self._finish(refuse, ctx.sources, streamed="")
            return

        await self._finish(
            final_content,
            ctx.sources,
            streamed=streamed,
            fallback_text=round_limit_notice(
                self.max_rounds,
                last_fail_tool=ctx.last_fail_tool_name,
                last_fail_error=ctx.last_fail_tool_out,
            ),
        )

    def _look_refuse(self, content: str) -> str | None:
        look = self._look
        if look is None:
            return None
        return look_answer_refuse(
            content, act=look.intent.act, record=look.record
        )

    def _note_look_tool(
        self,
        name: str,
        args: dict[str, Any],
        result: Any,
        data_dict: dict[str, Any] | None,
    ) -> None:
        look = self._look
        if look is None:
            return
        data_dict = data_dict or {}
        args = args or {}
        if name == "camera":
            look.camera_snaps += 1
            path = str(data_dict.get("path") or "").strip()
            if path:
                look.path = path.replace("\\", "/")
                look.sha = frame_sha256(look.path)
            return
        if name == "ocr":
            look.ocr_done = True
            empty = bool(data_dict.get("empty"))
            mean_conf = data_dict.get("mean_conf")
            conf = float(mean_conf) if isinstance(mean_conf, (int, float)) else None
            raw = str(result.output or "")
            if empty:
                body = ""
            elif "chars):\n" in raw:
                body = raw.split("chars):\n", 1)[1]
            else:
                body = raw
            inspect = inspect_ocr_text(body, mean_conf=conf)
            look.ocr_text = inspect.text
            look.deferral = ocr_deferral(inspect)
            path = str(data_dict.get("path") or args.get("path") or look.path)
            if path:
                look.path = path.replace("\\", "/")
                look.sha = look.sha or frame_sha256(look.path)
        elif name == "vision":
            look.vision_done = True
            look.vl_text = str(result.output or "").strip()
            path = str(data_dict.get("path") or args.get("path") or look.path)
            if path:
                look.path = path.replace("\\", "/")
                look.sha = look.sha or frame_sha256(look.path)
        nxt = next_look_call(
            look.intent,
            path=look.path,
            camera_done=look.camera_snaps > 0 or bool(look.path),
            ocr_done=look.ocr_done,
            vision_done=look.vision_done,
            deferral=look.deferral,
        )
        if nxt is None and (look.ocr_done or look.vision_done):
            look.record = build_see_record(look)

    def _emit_look_receipt_if_ready(self) -> None:
        look = self._look
        if look is None or look.receipt_done or look.record is None:
            return
        nxt = next_look_call(
            look.intent,
            path=look.path,
            camera_done=look.camera_snaps > 0 or bool(look.path),
            ocr_done=look.ocr_done,
            vision_done=look.vision_done,
            deferral=look.deferral,
        )
        if nxt is not None:
            return
        look.receipt_done = True
        row = look_receipt(
            look.record,
            allow_count=look.allow_count if look.grant_minted else 0,
        )
        self._receipts.append(row)
        receipt_line = format_action_receipt(row)
        self._trace.append(receipt_line)
        if self._timer is not None:
            self._timer.mark("receipt", action="look", ok=True)
        session_id = None
        sink = getattr(self.memory, "sink", None)
        if sink is not None:
            session_id = getattr(sink, "session_id", None)
        append_action_ledger(row, session_id=session_id)

    async def _maybe_escalate(
        self,
        text: str,
        *,
        round_i: int,
        agent_cfg: dict[str, Any],
    ) -> bool:
        """Once per turn: fast → research when expected tools never fire."""
        target = decide_mid_turn_escalate(
            role=self._turn_role,
            text=text,
            round_i=round_i,
            expected=self._expected_tools,
            tools_used=self.tools_used,
            already_escalated=self._escalated,
            escalate_after_rounds=int(agent_cfg.get("escalate_after_rounds", 2)),
            enabled=bool(agent_cfg.get("mid_turn_escalate", True)),
        )
        if target is None:
            return False
        prev_model = self.router.model_for(self._turn_role)
        self._escalated = True
        self._turn_role = target
        new_model = self.router.model_for(target)
        await self.router.ensure_role(target, force=True)
        self.router.mark_sticky(target)
        if self._timer is not None:
            self._timer.mark(
                "escalate",
                from_role="fast",
                to_role=target,
                round=round_i,
                expected=",".join(sorted(self._expected_tools)) or "-",
            )
        await self.bus.publish(
            Event(
                EventType.MODEL_SWITCH,
                {
                    "from": prev_model,
                    "to": new_model,
                    "role": target,
                    "reason": "mid_turn_escalate",
                },
            )
        )
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {"text": f"escalate  fast → {target}  (no expected tools yet)"},
            )
        )
        await self.bus.publish(
            Event(
                EventType.STATUS,
                {"message": f"Escalating to `{target}` model for this turn"},
            )
        )
        return True

    def _active_facts_line(self) -> str:
        """Approved facts from the archive, if this session has a sink."""
        sink = self.memory.sink
        if not isinstance(sink, MemoryStore):
            return ""
        try:
            texts = sink.active_fact_texts()
        except Exception:
            log.exception("Could not load active facts")
            return ""
        return facts_prompt_line(texts)

    async def _messages_for_turn(
        self,
        system_messages: list[dict[str, Any]],
        budget: int,
        ratio: float,
        role: ModelRole,
        *,
        user_text: str = "",
        turn_tail: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Pin system content, fold overflow into a summary, return the prompt.

        Summarization uses the turn's own role so a research or code turn does
        not bounce through the fast model and pay a VRAM swap before it starts.
        On the common fast path that is the warm model already.

        ``turn_tail`` is this turn's volatile system text (clock, preflight,
        goal, lessons, world state). It is inserted after history and before
        the latest user line so a later turn can keep the bytes in front of it.
        """
        agent_cfg = self.config.get("agent") or {}
        # Not named tail: split_recent_history assigns that name below.
        turn_lines = [dict(item) for item in (turn_tail or [])]

        def _with_tail(
            pinned_msgs: list[dict[str, Any]],
            kept_msgs: list[dict[str, Any]],
        ) -> list[dict[str, Any]]:
            return _place_turn_tail([*pinned_msgs, *kept_msgs], turn_lines)

        pinned = list(system_messages)
        if self.memory.summary:
            pinned.append(
                {
                    "role": "system",
                    "content": compaction_prompt_line(self.memory.summary),
                }
            )
        # Message-count backstop. The token budget is the real limit. A tool
        # turn is about a dozen prompt rows, so a small cap trips after a
        # handful of questions and then shaves the front every turn. When
        # the cap or the budget trips, drop a block down to about half.
        try:
            max_msgs = int(agent_cfg.get("history_max_messages", 600) or 0)
        except (TypeError, ValueError):
            max_msgs = 600
        try:
            min_recent = int(
                agent_cfg.get("history_min_recent", _HISTORY_MIN_RECENT)
                or _HISTORY_MIN_RECENT
            )
        except (TypeError, ValueError):
            min_recent = _HISTORY_MIN_RECENT
        min_recent = max(1, min_recent)
        notes = not bool(self.config.get("_speak_replies"))

        def _live_history() -> list[dict[str, Any]]:
            return self.memory.as_chat(
                include_notes=notes,
                include_latest_block=False,
            )

        pinned_cost = sum(message_tokens(m, chars_per_token=ratio) for m in pinned) + sum(
            message_tokens(m, chars_per_token=ratio) for m in turn_lines
        )
        kept_groups, capped_drop = _drop_prompt_block(
            self.memory.prompt_groups(include_notes=notes, include_latest_block=False),
            max_rows=max_msgs,
            token_budget=max(0, budget - pinned_cost),
            chars_per_token=ratio,
            min_groups=min_recent,
        )
        history = [row for group in kept_groups for row in group]
        older, tail = split_recent_history(history, min_recent)
        tail_cost = sum(message_tokens(m, chars_per_token=ratio) for m in tail)
        remaining = budget - pinned_cost - tail_cost
        if remaining <= 0 or not older:
            dropped = list(older)
            kept = list(tail)
        else:
            kept_older, dropped = allocate_history(
                older, remaining, chars_per_token=ratio
            )
            kept = [*kept_older, *tail]
        if capped_drop:
            dropped = [*capped_drop, *dropped]
        if self._timer is not None:
            self._timer.history_kept = len(kept)
            self._timer.history_dropped = len(dropped)
            if dropped:
                self._timer.mark(
                    "history_window",
                    kept=len(kept),
                    dropped=len(dropped),
                    max_messages=max_msgs,
                )
        if not dropped:
            return _with_tail(pinned, kept)

        # Re-allocate against a smaller budget, because a summary pin is about to
        # take room the first pass did not reserve. Same older/tail split: the
        # history has not changed, only what it has to fit inside. Speak, slash,
        # research and timeout folds inject that pin too, so they share this
        # reserve; otherwise a window packed on the first pass can overflow.
        remaining = budget - pinned_cost - tail_cost - _SUMMARY_RESERVE_TOKENS
        if remaining <= 0 or not older:
            dropped = list(older)
            kept = list(tail)
        else:
            kept, dropped = allocate_history(
                older,
                max(0, remaining),
                chars_per_token=ratio,
            )
            kept = [*kept, *tail]
        if capped_drop:
            dropped = [*capped_drop, *dropped]
        if not dropped:
            return _with_tail(pinned, kept)

        def _fitted_after_pin() -> list[dict[str, Any]]:
            # Once the pin is known, fit the remaining history to the real cost
            # so a tighter ratio cannot still overflow the reserved slack.
            pinned_now = self._pinned_with_summary(system_messages)
            pin_cost = sum(message_tokens(m, chars_per_token=ratio) for m in pinned_now) + sum(
                message_tokens(m, chars_per_token=ratio) for m in turn_lines
            )
            remaining_history = _live_history()
            older_now, tail_now = split_recent_history(remaining_history, min_recent)
            tail_now_cost = sum(message_tokens(m, chars_per_token=ratio) for m in tail_now)
            room = budget - pin_cost - tail_now_cost
            if room <= 0 or not older_now:
                kept_now = list(tail_now)
            else:
                kept_older, _more = allocate_history(older_now, max(0, room), chars_per_token=ratio)
                kept_now = [*kept_older, *tail_now]
            return _with_tail(pinned_now, kept_now)

        # Conversation mode: a second model pass to fold two old turns costs
        # ~1-2s and shows up in turns.log every spoken reply. The archive
        # already has those messages; drop them and keep answering.
        # Slash commands also skip the model summarize (H1 / L7).
        skip_summarize = bool(self.config.get("_speak_replies")) or (
            bool(agent_cfg.get("summarize_skip_slash", True))
            and (user_text or "").lstrip().startswith("/")
        ) or (role or "").strip().lower() == "research"
        if skip_summarize:
            n_drop = len(dropped)
            await self._fold_dropped_rows(dropped, include_notes=notes)
            if self.config.get("_speak_replies"):
                mode = "speak"
            elif (role or "").strip().lower() == "research":
                mode = "research"
            else:
                mode = "slash"
            if self._timer is not None:
                self._timer.mark("drop", dropped=n_drop, mode=mode)
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {"text": f"phase=drop dropped={n_drop} mode={mode}"},
                )
            )
            return _fitted_after_pin()

        await self.bus.publish(
            Event(
                EventType.STATUS,
                {"message": "Compressing earlier chat so the next reply fits…"},
            )
        )
        await self.bus.publish(
            Event(EventType.THINKING, {"text": "phase=summarize starting"})
        )
        summarize_t0 = time.perf_counter()
        max_ms = int(agent_cfg.get("summarize_max_ms", 8000) or 8000)
        summary, facts = await self._summarize_dropped(
            dropped, role, timeout_s=max(1.0, max_ms / 1000.0)
        )
        summarize_ms = int((time.perf_counter() - summarize_t0) * 1000)
        if self._timer is not None:
            self._timer.summarize_ms += summarize_ms
            self._timer.mark(
                "summarize",
                ms=summarize_ms,
                dropped=len(dropped),
                alert="over_budget" if summarize_ms > 15000 else "ok",
            )
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {"text": f"phase=summarize ms={summarize_ms}"},
            )
        )
        if not summary and dropped:
            # Budget/timeout: no model paragraph, but verbatim values still
            # fold into the pin so exact numbers are not discarded.
            n_drop = len(dropped)
            await self._fold_dropped_rows(dropped, include_notes=notes)
            if self._timer is not None:
                self._timer.mark("drop", dropped=n_drop, mode="summarize_timeout")
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {
                        "text": (
                            f"phase=drop dropped={n_drop} mode=summarize_timeout"
                        )
                    },
                )
            )
            return _fitted_after_pin()
        if summary:
            # Dropped prefix is now in the pin; keeping it in messages would
            # re-send it every turn and trigger another summarize immediately.
            # The archive sink has already stored those messages; only the
            # in-process working set shrinks.
            await self._fold_dropped_rows(
                dropped, include_notes=notes, narrative=summary
            )
        for fact in facts:
            self.memory.add_pending_fact(fact)

        return _fitted_after_pin()

    def _pinned_with_summary(
        self, system_messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        pinned = list(system_messages)
        line = compaction_prompt_line(self.memory.summary)
        if line:
            pinned.append({"role": "system", "content": line})
        return pinned

    async def _fold_dropped_rows(
        self,
        dropped: list[dict[str, Any]],
        *,
        include_notes: bool,
        narrative: str = "",
    ) -> None:
        """Shrink the working set and keep a verbatim pin plus a chat marker."""
        self.memory.drop_prompt_prefix(len(dropped), include_notes=include_notes)
        self.memory.fold_dropped(dropped, narrative=narrative)
        await self._publish_compaction()

    async def _publish_compaction(self) -> None:
        payload: dict[str, Any] = {"text": COMPACTION_MARKER}
        if self.memory.summary:
            payload["summary"] = self.memory.summary
        sink = getattr(self.memory, "sink", None)
        session_id = getattr(sink, "session_id", None) if sink is not None else None
        getter = getattr(sink, "get_messages", None) if sink is not None else None
        if session_id and callable(getter):
            payload["session_id"] = session_id
            payload["messages"] = [
                {
                    "role": str(row.get("role") or ""),
                    "content": str(row.get("content") or ""),
                    "note": str(row.get("note") or ""),
                }
                for row in getter(session_id)
            ]
        await self.bus.publish(Event(EventType.CHAT_COMPACTED, payload))

    async def _summarize_dropped(
        self,
        dropped: list[dict[str, Any]],
        role: ModelRole,
        *,
        timeout_s: float = 8.0,
    ) -> tuple[str, list[str]]:
        """Compress dropped turns with the turn's model. No tools, nothing painted."""
        excerpt = _format_transcript(dropped)
        previous = self.memory.summary or "(none)"
        messages = [
            {"role": "system", "content": _SUMMARY_SYSTEM},
            {
                "role": "user",
                "content": _SUMMARY_USER.format(
                    previous=previous,
                    excerpt=excerpt,
                    max_chars=_MAX_SUMMARY_CHARS,
                ),
            },
        ]
        parts: list[str] = []

        async def _consume() -> None:
            # Thinking stays off. Left on, the chat model spends summarize_max_ms
            # on thinking tokens and the drop lands with no summary. router.stream
            # has no think argument, so this calls the provider the way the
            # prefix seed does. The fold stays on this path: moving it to after
            # ASSISTANT_DONE would also have to rebuild the prefix and re-seed
            # the cache once the turn is idle.
            router = self.router
            model = getattr(router, "active_model", None) or router.model_for(role)
            stream = router.provider.stream_chat(
                model,
                messages,
                tools=None,
                keep_alive=getattr(router, "default_keep_alive", None),
                options=self._stream_options(),
                think=False,
            )
            try:
                async for kind, payload in stream:
                    if self.is_cancelled():
                        raise _StoppedError
                    if kind == "token":
                        parts.append(str(payload))
            finally:
                close = getattr(stream, "aclose", None)
                if callable(close):
                    try:
                        await close()
                    except Exception:
                        # The stream is already finished or cancelled. A close
                        # error is not a failed summary, and it must not hide one.
                        pass

        try:
            await asyncio.wait_for(_consume(), timeout=max(1.0, float(timeout_s)))
        except TimeoutError:
            log.info(
                "Rolling summary hit %ss budget; dropping without fold",
                timeout_s,
            )
            return "", []
        except _StoppedError:
            raise
        except Exception:
            # A failed summarize must not kill the turn: fall back to dropping
            # the overflow the way Phase 2 already did.
            log.exception("Rolling summary failed; continuing without it")
            return "", []
        return _parse_summary_response("".join(parts))

    def _stream_options(
        self,
        *,
        tools: bool = False,
        reply_cap: bool = False,
        num_predict: int | None = None,
    ) -> dict[str, Any] | None:
        """Turn-sticky num_ctx, and cooler temperature on tool rounds.

        Chat rounds pass ``reply_cap`` so llama-server gets max_tokens.
        Without it a chat turn runs until the context window is full. The
        rolling summary calls this helper without that flag: it already has
        a time budget, and the chat cap must not apply there. ``num_predict``
        overrides the chat cap when a short first pass needs a tighter limit.
        """
        opts: dict[str, Any] = {}
        if num_predict is not None:
            opts["num_predict"] = int(num_predict)
        elif reply_cap:
            opts["num_predict"] = _CHAT_MAX_TOKENS
        ctx = getattr(self, "_turn_num_ctx", None)
        if ctx is not None:
            opts["num_ctx"] = int(ctx)
        if tools:
            agent_cfg = self.config.get("agent") or {}
            try:
                temp = float(agent_cfg.get("tool_round_temperature", 0.1))
            except (TypeError, ValueError):
                temp = 0.1
            opts["temperature"] = temp
        return opts or None

    async def _publish_think_stream(self, chunk: str) -> None:
        """Paint one native-thinking slice into the dock. Same as a text turn."""
        text = str(chunk or "")
        if not text:
            return
        self._last_round_thinking = True
        stream = getattr(self, "_think_redactor", None)
        if stream is not None:
            text = stream.feed(text)
            if not text:
                return
        await self.bus.publish(
            Event(EventType.THINKING, {"text": text, "stream": True})
        )

    async def _flush_think_stream(self) -> None:
        """Release a held half-word once the round's thinking has ended."""
        stream = getattr(self, "_think_redactor", None)
        tail = stream.flush() if stream is not None else ""
        if tail:
            await self.bus.publish(
                Event(EventType.THINKING, {"text": tail, "stream": True})
            )
        if getattr(self, "_last_round_thinking", False):
            await self.bus.publish(
                Event(EventType.THINKING, {"text": "\n", "stream": True})
            )

    async def _stream_round(
        self,
        role: ModelRole,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        *,
        round_n: int = 0,
        expect_tools: bool | None = None,
        hold_paint: bool | None = None,
        num_predict: int | None = None,
    ) -> tuple[str, list[dict[str, Any]], str]:
        """Run one model step, painting candidate answer text as it arrives.

        Returns the raw content, the native tool calls, and the text that was
        actually published, which the caller needs in order to retract it or to
        avoid sending it twice.
        """
        live = _LiveAnswer()
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        think_chars = 0
        self._last_round_thinking = False
        # A later round must not reuse this one if the stream fails first.
        self._round_reasoning = ""
        self._think_redactor = StreamRedactor(current_redactor())
        model = self.router.model_for(role)
        # Hold paint on a real tool round so exactness nudges do not retract
        # a half-streamed answer (H5 / R13). Schemas can still ride a chitchat
        # turn for the prefix cache — that is not a tool round.
        agent_cfg = self.config.get("agent") or {}
        raw_think_cap = agent_cfg.get("max_think_chars", _MAX_THINK_CHARS)
        try:
            think_cap = int(raw_think_cap)
        except (TypeError, ValueError):
            think_cap = _MAX_THINK_CHARS
        tool_round = bool(tools) and (
            bool(expect_tools) if expect_tools is not None else True
        )
        if hold_paint is None:
            hold_paint = tool_round and bool(
                agent_cfg.get("stream_answer_after_tools", True)
            )
        if hold_paint and os.environ.get("ARELIS_TEST_STREAM_REPLY") == "1":
            # Test hook: paint a tool round's answer as it streams, so a harness can watch
            # paragraphs land one by one (held, the whole reply appears in one frame).
            hold_paint = False
        # A kept draft is already in the bubble. The next sentence would
        # run on without a break ("...the weather.Boston is clear").
        self._round_gap = bool(self._painted.strip()) and not hold_paint
        if tool_round:
            # Stable spot, just after the user line. A trailing copy would
            # move every round and throw away the previous request.
            _pin_tool_round_hint(messages)
        stream_messages = _normalize_tool_messages(list(messages))
        self._last_sent_messages = copy.deepcopy(stream_messages)
        prompt_chars = prompt_char_count(stream_messages, tools=tools)
        await self.bus.publish(
            Event(
                EventType.THINKING,
                {
                    "text": (
                        f"phase=model role={role} hold_paint={int(hold_paint)}"
                    )
                },
            )
        )
        # Eval/scripted fakes are not ModelRouter. Asking them for the
        # gate used to AttributeError, which the loop treated as a dead
        # model server. No tool calls, no ASSISTANT_DONE.
        if getattr(self.router, "warmup_pending", lambda: False)():
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {
                        "text": (
                            "waiting for the conversation model to finish "
                            "loading: first reply after that is quick"
                        )
                    },
                )
            )
            if self._timer is not None:
                self._timer.mark("warmup_wait")

        if self._wants_close():
            raise _CloseError
        think = False if getattr(self, "_think_off_next", False) else None
        self._think_off_next = False
        # Spoken conversation uses the per-request enable_thinking knob on
        # every model step, not only the first short no-tool ask. Official
        # voice runs still thought on weather and calculator (9-12 s to the
        # tool, then 2-5 s more on the write-up), so the first spoken
        # sentence did not exist until DONE. Typed tool rounds still think.
        if think is not False and bool(self.config.get("_speak_replies")):
            think = False
        stream_kwargs: dict[str, Any] = {
            "tools": tools,
            "options": self._stream_options(
                tools=bool(tools),
                reply_cap=True,
                num_predict=num_predict,
            ),
        }
        if think is not None:
            stream_kwargs["think"] = think
        async for kind, payload in self.router.stream(
            role,
            stream_messages,
            **stream_kwargs,
        ):
            # Before any await, so a continuation arriving on the next tick
            # sees that the model has already started answering.
            if kind == "cut_short" or (
                kind in {"token", "thinking", "tool_calls", "tool_progress"}
                and payload
            ):
                self.model_started = True
            if self.is_cancelled():
                raise _StoppedError
            if self.is_paused():
                await self._hold_if_paused()
            if kind == "thinking":
                # Raw, not the dock text. The next request has to hand the
                # model its own reasoning, and the dock redacts that.
                chunk_text = str(payload)
                thinking_parts.append(chunk_text)
                think_chars += len(chunk_text)
                await self._publish_think_stream(chunk_text)
                if (
                    think_cap > 0
                    and think_chars >= think_cap
                    and not content_parts
                    and not tool_calls
                ):
                    log.warning(
                        "Thinking cap reached (%d chars) on round %d; ending reasoning pass",
                        think_chars,
                        round_n,
                    )
                    if self._timer is not None:
                        self._timer.mark("think_cap", chars=think_chars, round=round_n)
                    self._think_off_next = True
                    break
            elif kind == "token":
                chunk = str(payload)
                content_parts.append(chunk)
                if hold_paint:
                    continue
                visible, retract = live.feed(chunk)
                if retract:
                    await self._retract()
                if visible:
                    await self._publish_round_text(visible)
            elif kind == "tool_progress":
                await self._publish_tool_arg_progress(payload)
            elif kind == "cut_short":
                await self._publish_cut_short()
            elif kind == "tool_calls":
                tool_calls = list(payload or [])
                if hold_paint and tool_calls:
                    await self._publish_tool_intent(tool_calls)
            elif kind == "metrics":
                if self._timer is not None and isinstance(payload, dict):
                    self._timer.note_engine_metrics(payload, round_n=round_n)
                count = payload.get("prompt_eval_count") if isinstance(payload, dict) else None
                if isinstance(count, int):
                    updated = self._token_ratios.observe(model, prompt_chars, count)
                    if updated is not None:
                        self.memory.chars_per_token = updated

        await self._flush_think_stream()
        self._round_reasoning = "".join(thinking_parts).strip()
        raw = "".join(content_parts).strip()
        if hold_paint:
            # Never paint here: raw may still be a JSON-fallback tool call that
            # the caller parses after return. Final answers are painted in
            # _finish (or a later round with tools=None).
            return raw, tool_calls, ""
        tail = live.flush()
        if tail:
            await self._publish_round_text(tail)
        return raw, tool_calls, live.published

    async def _explain_missing_send_sms(self, available_all: set[str]) -> None:
        """Say why a ready SMS cannot be sent, instead of answering in prose.

        There are only two reasons and they need different fixes, so guessing
        wastes an evening: either the tool was never registered because the
        Android Notify credentials are absent, or it is registered and this turn
        hid it because the utterance did not read as a send.
        """
        if "send_sms" in available_all:
            reason = (
                "send_sms is registered but hidden for this turn by the tool "
                "subset, the utterance did not read as an outbound send."
            )
        else:
            reason = (
                "send_sms is not registered: the Android Notify SMS account is "
                "missing (data/secrets.yaml → sms.base_url, sms.username, and "
                "the password or ARELIS_SMS_PASSWORD)."
            )
        await self.bus.publish(Event(EventType.THINKING, {"text": f"sms  {reason}"}))
        await self.bus.publish(Event(EventType.STATUS, {"message": reason}))

    async def _publish_tool_arg_progress(self, payload: Any) -> None:
        """Chat shimmer while tool arguments are still streaming.

        Not THINKING and not STATUS. STATUS would restart the longer
        first-token allowance, and THINKING paints the dock. The watchdog
        treats this event like a streamed token and restarts the 60s idle
        gap. The absolute cap is unchanged.
        """
        if not isinstance(payload, dict):
            return
        name = str(payload.get("name") or "").strip()
        try:
            chars = int(payload.get("chars") or 0)
        except (TypeError, ValueError):
            return
        if not name or chars <= 0:
            return
        line = _tool_arg_progress_line(name, chars)
        if line == getattr(self, "_tool_arg_line", ""):
            return
        self._tool_arg_line = line
        await self.bus.publish(
            Event(EventType.TOOL_ARG_PROGRESS, {"message": line})
        )

    async def _publish_cut_short(self) -> None:
        """Tell the person the reply hit the length cap. Once per turn."""
        if getattr(self, "_cut_short_noted", False):
            return
        self._cut_short_noted = True
        await self.bus.publish(
            Event(EventType.REPLY_NOTE, {"message": _CUT_SHORT_NOTE})
        )

    async def _publish_tool_intent(self, tool_calls: list[dict[str, Any]]) -> None:
        """Surface a short status as soon as a tool call is parsed (felt latency)."""
        label = redact_location(_tool_intent_label(tool_calls))
        if not label:
            return
        await self.bus.publish(Event(EventType.THINKING, {"text": label}))
        await self.bus.publish(Event(EventType.STATUS, {"message": label}))


    def _archive_open_assistant(
        self, content: str = "", *, seal: bool = False, clear: bool = False
    ) -> None:
        """Write, seal, or drop the in-progress assistant row on the archive sink."""
        sink = getattr(self.memory, "sink", None)
        if sink is None:
            return
        if clear:
            fn = getattr(sink, "clear_open_assistant", None)
            if callable(fn):
                fn()
            return
        if seal:
            fn = getattr(sink, "seal_open_assistant", None)
            if callable(fn):
                fn(content)
            return
        fn = getattr(sink, "on_open_assistant", None)
        if callable(fn):
            fn(content)

    async def _publish_round_text(self, text: str) -> None:
        """Publish answer text. A later round starts its own paragraph."""
        if not text:
            return
        if self._round_gap:
            if self._painted.strip():
                text = _with_round_gap(self._painted, text)
            self._round_gap = False
        await self._publish_delta(text)

    async def _publish_delta(self, text: str) -> None:
        from arelis.core.embodiment import SomaticCueParser
        from arelis.talk_language import keeps_cjk
        from arelis.voice.speech_text import scrub_cjk_runs

        if text and not keeps_cjk(self.config):
            text = scrub_cjk_runs(text, strip=False)
        if not text:
            return
        parser = getattr(self, "_somatic", None)
        if parser is None:
            parser = SomaticCueParser()
            self._somatic = parser
        text, cues = parser.feed(text)
        for cue in cues:
            self._somatic_emitted = True
            await self.bus.publish(Event(EventType.AVATAR_PRESENCE, cue.to_payload()))
        if not text:
            return
        self._painted += text
        if self._timer is not None and text:
            self._timer.note_first_delta()
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive):
            archive(self._painted)
        await self.bus.publish(Event(EventType.ASSISTANT_DELTA, {"text": text}))

    async def _retract(self) -> None:
        """Withdraw everything painted since the last terminal event."""
        from arelis.core.embodiment import SomaticCueParser

        self._round_gap = False
        self._somatic = SomaticCueParser()
        self._somatic_emitted = False
        if not self._painted:
            return
        self._painted = ""
        self._somatic_emitted = False
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive):
            archive(clear=True)
        await self.bus.publish(Event(EventType.ASSISTANT_RETRACT, {}))

    async def _confirm_wait_heartbeat(self, tool: str, started: float) -> None:
        """Periodic thinking while Allow is open (L10)."""
        try:
            while True:
                await asyncio.sleep(5.0)
                elapsed = int(time.perf_counter() - started)
                await self.bus.publish(
                    Event(
                        EventType.THINKING,
                        {
                            "text": (
                                f"phase=confirm waiting for Allow "
                                f"({elapsed}s) tool={tool}"
                            )
                        },
                    )
                )
        except asyncio.CancelledError:
            return

    def _tool_message(self, name: str, content: str) -> dict[str, Any]:
        """Tool result in the shape the model server expects.

        tool_name is included so a round with several calls stays unambiguous.
        Without it the model receives an ordered list of anonymous results and
        has to guess which one answers which call.
        """
        return {"role": "tool", "tool_name": name, "content": content}

    def _remember_sent_follow(self) -> None:
        """Store the tool round that the last request sent after the user line."""
        sent = getattr(self, "_last_sent_messages", None)
        if not sent:
            return
        ask = ""
        for message in reversed(self.memory.messages):
            if message.role == "user":
                ask = message.content
                break
        cut = None
        for index in range(len(sent) - 1, -1, -1):
            if sent[index].get("turn_query"):
                cut = index
                break
        if cut is None:
            for index in range(len(sent) - 1, -1, -1):
                item = sent[index]
                if item.get("role") == "user" and item.get("content") == ask:
                    cut = index
                    break
        if cut is None:
            return
        self.memory.remember_turn_follow(list(sent[cut + 1 :]))

    async def _finish(
        self,
        text: str,
        sources: list[tuple[str, str]],
        *,
        streamed: str = "",
        fallback_text: str = "",
        passthrough_tool: str = "",
    ) -> None:
        """Publish the single terminal event for this turn.

        Everything that must happen exactly once per turn lives here: citation
        append, memory write, whatever delta is still owed, ASSISTANT_DONE, and
        the optional voice hand-off.

        `passthrough_tool` names the tool when `text` is that tool's own output
        rather than a written answer. The bubble is unchanged; the memory note
        is what stops the next turn reading it as her prose.
        """
        final = strip_thinking_text(text).strip()
        from arelis.core.claims import (
            guard_false_calendar_add,
            guard_false_image_ready,
            guard_local_calendar_destination,
        )

        revised = guard_false_image_ready(
            final,
            produced=bool(getattr(self, "_image_ready_ok", False)),
        )
        if revised != final:
            final = revised
            streamed = ""
        revised = guard_false_calendar_add(
            final,
            created=bool(getattr(self, "_agenda_create_ok", False)),
            failed=bool(getattr(self, "_agenda_create_failed", False)),
        )
        if revised != final:
            final = revised
            streamed = ""
        placed = guard_local_calendar_destination(
            final,
            where=str(getattr(self, "_agenda_create_where", "") or ""),
        )
        if placed != final:
            final = placed
            streamed = ""
        if not final:
            # An empty model reply used to end the turn with an empty bubble:
            # no answer, no error, no explanation. Say something actionable.
            final = fallback_text or _EMPTY_REPLY_NOTICE
        # Last-chance unwrap: any path that still holds a {"final":"..."}
        # envelope must not paint it into chat.
        if self.json_fallback and final.startswith("{") and '"final"' in final:
            parsed_final = parse_fallback_payload(final, strict=False)
            if parsed_final and parsed_final["kind"] == "final":
                final = (parsed_final["text"] or "").strip() or final
                streamed = ""
        locked_src = getattr(self, "_horizons_distance_text", "") or ""
        if locked_src:
            from arelis.tools.catalog import chat_line_for_distance

            revised = chat_line_for_distance(
                locked_src,
                final,
                ask=getattr(self, "_horizons_distance_ask", "") or "",
            )
            if revised != final:
                final = revised
                streamed = ""
                if not passthrough_tool:
                    passthrough_tool = "catalog"
            self._horizons_distance_text = ""
            self._horizons_distance_ask = ""
        # Clean model prose before Sources so third-party titles stay intact.
        if not passthrough_tool:
            final, n_dash = clean_dashes_counted(final)
            if n_dash > 0 and self._timer is not None:
                self._timer.mark("dash_filter", replaced=n_dash)
        unverified: list[str] = []
        turn = getattr(self, "_active_turn", None)
        if turn is not None:
            from arelis.core.loop_helpers import (
                declined_memory_unverified,
                declined_run_unverified,
                memory_save_skipped_line,
                run_script_state_finish,
            )

            unverified = declined_memory_unverified(
                turn.declined_tools, turn.ledger
            )
            unverified.extend(
                declined_run_unverified(turn.declined_tools, turn.ledger)
            )
            # A skipped or failed script replaces the model reply. A
            # declined memory save still appends its own line.
            state = run_script_state_finish(
                unverified,
                turn.declined_tools,
                turn.declined_calls,
                turn.ledger,
            )
            if state is not None:
                final = state
                streamed = ""
            else:
                skipped = memory_save_skipped_line(unverified)
                if skipped and skipped not in final:
                    final = (
                        f"{final.rstrip()}\n{skipped}" if final.strip() else skipped
                    )
                    streamed = ""
        final = _append_sources(final, sources)

        # Preflight expected a tool but none of those succeeded this turn.
        if self._expected_tools and not (self.tools_used & self._expected_tools):
            if self._timer is not None:
                self._timer.mark(
                    "routing_gap",
                    expected=",".join(sorted(self._expected_tools)),
                    used=",".join(sorted(self.tools_used)) or "-",
                )
            await self.bus.publish(
                Event(
                    EventType.THINKING,
                    {
                        "text": (
                            "routing_gap  expected "
                            + ",".join(sorted(self._expected_tools))
                            + "  used "
                            + (",".join(sorted(self.tools_used)) or "-")
                        )
                    },
                )
            )

        note = tool_trace_note(self._trace)
        if passthrough_tool:
            passthrough = tool_passthrough_note(passthrough_tool)
            note = f"{note}\n{passthrough}" if note else passthrough
        self._remember_sent_follow()

        from arelis.core.embodiment import SomaticCueParser, strip_somatic_cues

        parser = getattr(self, "_somatic", None)
        if parser is not None:
            rem_text, rem_cues = parser.flush()
            for cue in rem_cues:
                self._somatic_emitted = True
                await self.bus.publish(Event(EventType.AVATAR_PRESENCE, cue.to_payload()))
            if rem_text:
                self._painted += rem_text
                await self.bus.publish(Event(EventType.ASSISTANT_DELTA, {"text": rem_text}))
            self._somatic = SomaticCueParser()
        final, final_cues = strip_somatic_cues(final)
        streamed, _ = strip_somatic_cues(streamed)
        if not getattr(self, "_somatic_emitted", False):
            for cue in final_cues:
                await self.bus.publish(Event(EventType.AVATAR_PRESENCE, cue.to_payload()))
        self._somatic_emitted = False

        # Catch up the bubble before writing the finished row. memory.add
        # updates the open assistant row and clears its id, so a remainder
        # or a retract-and-resend after that write would start a second row
        # that is never sealed.
        already = streamed.strip()
        if already and final.startswith(already):
            # A draft from an earlier round can still sit above this one
            # (#259: the worked steps, then a short wrap-up). DONE replaces
            # the bubble, so the reply has to carry it or the steps vanish.
            kept = _kept_draft(self._painted, already)
            remainder = final[len(already) :]
            if remainder.strip():
                await self._publish_delta(remainder)
            if kept and not _restates(kept, final):
                final = f"{kept}\n\n{final}"
        else:
            await self._retract()
            await self._publish_delta(final)

        self.memory.add("assistant", final, note=note)

        self.terminal_sent = True
        self._painted = ""
        self._somatic_emitted = False
        if self._timer is not None:
            blurb = self._timer.finish("ok")
            await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
        voice = self.config.get("voice", {})
        will_speak = (
            bool(voice.get("enabled"))
            and bool(voice.get("tts", {}).get("enabled", True))
            and getattr(self, "_turn_source", "chat") != "mobile"
        )
        # speak tells the UI that a spoken reply follows. Streaming TTS may
        # already have armed on the first clip; this covers the gap when the
        # first sentence was held until VOICE_SPEAK. Other producers of
        # ASSISTANT_DONE (slash commands, the cancel notice) omit it.
        done_payload: dict[str, Any] = {"text": final, "speak": will_speak}
        if unverified:
            done_payload["unverified"] = unverified
        await self.bus.publish(Event(EventType.ASSISTANT_DONE, done_payload))
        # The answer goes out as written. Reducing it to something speakable is
        # the voice service's job, not the loop's: the bus carries the real
        # text, and only the branch that ends in a speaker changes it.
        if will_speak:
            await self.bus.publish(Event(EventType.VOICE_SPEAK, {"text": final}))

    async def _hold_if_paused(self) -> None:
        """Freeze between steps while the Drive strip is on Pause."""
        while self.is_paused() and not self.is_cancelled():  # noqa: ASYNC110
            await asyncio.sleep(0.12)
        if self.is_cancelled():
            raise _StoppedError

    async def _await_your_turn(self, kind: str, *, tool_name: str = "browser") -> None:
        """Hold until the wall is gone (captcha/login) or they hit Go."""
        from arelis.browser.hold import is_paused, set_paused

        tool = self.tools.get("browser") if tool_name == "browser" else None
        session = getattr(tool, "session", None)
        auto = tool_name == "browser" and kind in {"captcha", "login"}
        while not self.is_cancelled():
            if not is_paused() and not self.is_paused():
                return
            if auto and session is not None:
                probe = getattr(session, "probe_wall", None)
                wall = None
                if callable(probe):
                    try:
                        wall = await probe()
                    except Exception:
                        wall = None
                if wall is None:
                    set_paused(False)
                    await self.bus.publish(
                        Event(
                            EventType.TURN_RESUME,
                            {"reason": "wall_cleared", "kind": kind},
                        )
                    )
                    return
            await asyncio.sleep(0.8)
        raise _StoppedError

    def _on_watch_hit(self, data: dict[str, Any]) -> None:
        """Background watch hit, STATUS so Drive / notify update after the turn."""
        line = str(data.get("output") or "Watch hit.")
        self.bus.publish_nowait(
            Event(
                EventType.STATUS,
                {
                    "message": line,
                    "watch_hit": True,
                    "url": str(data.get("url") or ""),
                    "title": str(data.get("title") or ""),
                    "output": line,
                },
            )
        )

    async def _cancel_notice(self) -> None:
        """End a stopped turn, keeping whatever was already written.

        Discarding a half-finished answer is the wrong default: the user pressed
        stop because they had seen enough, not because they wanted it erased.
        The partial text is deliberately not added to memory, since a truncated
        answer is a poor thing for the next turn to build on.
        """
        if self.terminal_sent:
            return
        browser = self.tools.get("browser")
        session = getattr(browser, "session", None)
        cancel = getattr(session, "cancel_watch", None)
        if callable(cancel):
            cancel()
        self.terminal_sent = True
        partial = self._painted.strip()
        self._painted = ""
        self._somatic_emitted = False
        from arelis.i18n import tr

        word = tr("Stopped.")
        text = f"{partial}\n\n_{word}_" if partial else word
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive):
            archive(text, seal=True)
        # publish_nowait, not publish: this also runs while a CancelledError is
        # propagating, and anything that suspends there can be interrupted
        # again, which would lose the terminal event and hang the composer.
        self.bus.publish_nowait(Event(EventType.THINKING, {"text": "cancelled"}))
        self.bus.publish_nowait(Event(EventType.ASSISTANT_DONE, {"text": text}))
        self.memory.mark_last_user_cancelled()

    async def _publish_error(self, message: str, *, detail: str = "") -> None:
        self.terminal_sent = True
        archive = getattr(self, "_archive_open_assistant", None)
        if callable(archive) and self._painted.strip():
            archive(self._painted, seal=True)
        self._painted = ""
        self._somatic_emitted = False
        if detail:
            await self.bus.publish(Event(EventType.THINKING, {"text": detail}))
        if self._timer is not None:
            blurb = self._timer.finish("error")
            await self.bus.publish(Event(EventType.THINKING, {"text": blurb}))
        payload: dict[str, Any] = {"message": message}
        if detail:
            payload["detail"] = detail
        await self.bus.publish(Event(EventType.ERROR, payload))


from arelis.core.loop_helpers import (  # noqa: E402, F401
    _EMPTY_REPLY_NOTICE,
    _EVIDENCE_KINDS,
    _MALFORMED_CALL_NOTICE,
    _NEWS_FRESH_MARKERS,
    _PROJECT_CONTEXT_SKILLS,
    _PROJECT_CONTEXT_TOOLS,
    _ROUND_LIMIT_NOTICE,
    _SKIP_NOTICE,
    _TODAY_NEWS,
    _TRANSIENT_FACT_MARKERS,
    _answer_has_quote_span,
    _append_fact,
    _append_sources,
    _exactness_finish_refuse,
    _format_transcript,
    _looks_like_durable_fact,
    _parse_summary_response,
    _tool_fail_fingerprint,
    _turn_requested_tools,
    _wants_project_context,
    decide_mid_turn_escalate,
    disconnected_integration_reply,
    round_limit_notice,
    should_offer_tools,
    turn_expects_tool_round,
    wants_fresh_page_ask,
)
