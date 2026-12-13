"""Stateless message, surface, prompt, and live-stream helpers for AgentLoop."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from typing import Any
from uuid import uuid4

from arelis.core.agent_loop_constants import (
    _BROWSER_WANDER,
    _DRAFT_TERM,
    _LOCAL_STORE,
    _RESTATED_SHARE,
    _RETRY_NOTE,
    _SEE_NO_SMS_REDIRECT,
    _SEE_TOOLS,
    _SMS_WANDER,
    _STREAM_DECIDE_CHARS,
    _TOOL_ARG_LABELS,
    _TOOL_ROUND_HINT,
    _WEATHER_WANDER,
)
from arelis.core.context import message_tokens
from arelis.core.dash_filter import DashFilter
from arelis.core.json_tools import ThinkingStripper


def _tool_arg_progress_line(name: str, chars: int) -> str:
    count = str(chars)
    label = _TOOL_ARG_LABELS.get(name)
    if label:
        return f"Writing {label}, {count} characters so far"
    return f"Still writing, {count} characters so far"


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
    mod = sys.modules.get("arelis.core.agent_loop")
    dt_cls = getattr(mod, "datetime", datetime) if mod is not None else datetime
    now = dt_cls.now().astimezone()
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
