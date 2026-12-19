"""Speech acts for conversation mode: allow, deny, stop, hangup, draft edits.

Whole utterance only for decisions and hangup. Room chat and "I don't know"
must not allow a send. Stop is the turn, not deny-this-step. Hangup ends
the hands-free call. Pause / go hold her Chrome drive. After a stop,
ordinary talk goes to the model with a one-line note, no resume phrase list.
"""

from __future__ import annotations

import re
from typing import Any

# Whole utterance only.
_ALLOW_TURN = re.compile(
    r"(?i)^\s*(?:"
    r"rest of this ask|"
    r"allow(?:\s+the)?\s+rest|"
    r"do the rest|"
    r"just do (?:it )?all|"
    r"allow (?:the )?rest of (?:this|the) ask"
    r")\s*[.!]?\s*$"
)
_ALLOW = re.compile(
    r"(?i)^\s*(?:"
    r"yes|yeah|yep|yup|ok|okay|sure|"
    r"allow|approve|"
    r"go ahead|do it|please do|"
    r"keep going|continue|"
    r"好的?|可以|行|嗯|同意|没问题|继续"
    r")\s*[.!?。！？]?\s*$"
)
_STOP = re.compile(
    r"(?i)^\s*(?:"
    r"stop|cancel|"
    r"cut it out|that's enough|thats enough|"
    r"stop (?:it|that|please|talking)|"
    r"be quiet|shut up|hush|"
    r"停|停下|停止|别说了|安静"
    r")\s*[.!?。！？]?\s*$"
)
# Hang up conversation. Whole utterance only. Not "stop" (that cancels a
# turn) and not "stop talking" (that hushes her and stays in the call).
_HANGUP = re.compile(
    r"(?i)^\s*(?:"
    r"good\s*bye|bye|"
    r"good\s*night|"
    r"that'?s\s+(?:all|it)|that\s+is\s+(?:all|it)|"
    r"we(?:'re|\s+are)\s+done|"
    r"stop\s+listening|"
    r"go(?:\s+back)?\s+to\s+sleep|"
    r"(?:i(?:'?m|\s+am)\s+)?done\s+talking|"
    r"talk\s+later|"
    r"see\s+y(?:a|ou)(?:\s+later)?|"
    r"再见|拜拜|晚安|先这样|就这样|不说了"
    r")(?:\s*,?\s*arelis)?\s*[.!?。！？]?\s*$"
)
_DRIVE_PAUSE = re.compile(
    r"(?i)^\s*(?:"
    r"pause|"
    r"hold on|hold up|hang on|"
    r"wait(?: a (?:sec(?:ond)?|minute))?|"
    r"等一下|等会|暂停|慢着"
    r")\s*[.!?。！？]?\s*$"
)
_DRIVE_RESUME = re.compile(
    r"(?i)^\s*(?:"
    r"go|resume|unpause|unfreeze|"
    r"keep going|continue|go ahead|"
    r"(?:all\s+)?done|all\s+set|ready|"
    r"(?:logged|signed)\s+in|"
    r"i(?:'?m|\s+am)\s+(?:done|in|logged\s+in|signed\s+in|ready)|"
    r"you(?:'?re|\s+are)\s+good|good\s+to\s+go|"
    r"take\s+over|back\s+to\s+you|"
    r"继续|接着说|接着|往下|好了|登录好了|搞定了"
    r")\s*[.!?。！？]?\s*$"
)
_DENY = re.compile(
    r"(?i)^\s*(?:"
    r"no|nope|nah|"
    r"deny|"
    r"don't|dont|do not|"
    r"never|not now|"
    r"不|不要|不用|别|算了|取消"
    r")\s*[.!?。！？]?\s*$"
)

# Spoken corrections on an open send card. Leading "no" is "change this", not deny.
_BODY_EDIT = re.compile(
    r"(?i)^\s*(?:(?:no|nope|nah|actually|wait)[,.]?\s+)?"
    r"(?:"
    r"(?:just\s+|please\s+)?tell(?:ing)?\s+(?:her|him|them)\s+(?:that\s+|to\s+)?"
    r"|(?:just\s+|please\s+)?say(?:ing)?\s+(?:that\s+)?"
    r"|have\s+it\s+say\s+"
    r"|change\s+(?:it|the\s+(?:body|text|message))?\s*to\s+"
    r"|make\s+it\s+"
    r"|body\s*[:=]\s+"
    r")"
    r"(?P<body>.+)$"
)
_TO_EDIT = re.compile(
    r"(?i)^\s*(?:(?:no|actually|wait)[,.]?\s+)?"
    r"(?:(?:send|text|email)\s+(?:it\s+)?)?to\s+"
    r"(?P<to>.+?)(?:\s+instead)?\s*$"
)
_SUBJECT_EDIT = re.compile(
    r"(?i)^\s*(?:(?:no|actually|wait)[,.]?\s+)?"
    r"subject\s*[:=]\s*(?P<subject>.+)$"
)
_PRONOUN_TO = frozenset({"her", "him", "them"})

# They missed the last spoken answer. Whole utterance, or a complaint that
# ends on the same ask. "what did I say about X" is recall, not this.
_REPEAT_CORE = (
    r"(?:"
    r"what\s+did\s+you\s+(?:just\s+)?say|"
    r"what'd\s+you\s+say|"
    r"(?:can|could|would)\s+you\s+(?:please\s+)?(?:say\s+that\s+again|repeat(?:\s+that)?(?:\s+yourself)?)|"
    r"(?:please\s+)?(?:say\s+(?:that|it)\s+again|repeat\s+that|"
    r"repeat\s+(?:what\s+you\s+said|yourself))|"
    r"i\s+(?:didn'?t|did\s+not)\s+hear\s+(?:what\s+you\s+said|you|that)|"
    r"i\s+missed\s+(?:that|what\s+you\s+said)|"
    r"come\s+again"
    r")"
)
_REPEAT_PREFIX = (
    r"(?:"
    r"(?:(?:i(?:'?m|\s+am)\s+)?sorry[,.]?\s+)?"
    r"(?:i\s+(?:was\s+not|wasn'?t)\s+paying\s+attention[,.]?\s+)?"
    r"(?:i\s+(?:didn'?t|did\s+not)\s+(?:hear|catch)\s+"
    r"(?:that|you|what\s+you\s+said)[,.]?\s+)?"
    r")?"
)
_REPEAT_WHOLE = re.compile(
    rf"(?i)^\s*{_REPEAT_PREFIX}{_REPEAT_CORE}\s*[.?!]?\s*$"
)
_REPEAT_TAIL = re.compile(rf"(?i){_REPEAT_CORE}\s*[.?!]?\s*$")
# A new question after the miss — leave it for the model.
_REPEAT_NEW_ASK = re.compile(
    r"(?i)\b(?:"
    r"what\s+are\s+you\s+doing|"
    r"what(?:'s|\s+is)\s+on|"
    r"can\s+you\s+(?!please\s+(?:say|repeat))|"
    r"could\s+you\s+(?!please\s+(?:say|repeat))|"
    r"tell\s+me\s+about|"
    r"what\s+did\s+i\s+say\s+about"
    r")\b"
)


def classify_repeat(text: str) -> bool:
    """True when they asked her to say the last answer again.

    Conversation STT turns this into a model turn that asks what they
    wanted repeated. That is the failure. Hangup stays hangup; recall
    stays "what did I say about X".
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if re.match(
        r"^\s*(?:再说一遍|再说一次|你刚才说什么|你刚说什么|没听清|没听清楚|没听见)"
        r"\s*[。！？?]?\s*$",
        raw,
    ):
        return True
    if _REPEAT_WHOLE.match(raw):
        return True
    if not _REPEAT_TAIL.search(raw):
        return False
    return not _REPEAT_NEW_ASK.search(raw)


def classify_voice_act(text: str) -> str | None:
    """Return a speech act, or None when this is ordinary talk.

    Values: ``allow``, ``allow_turn``, ``skip`` (deny), ``stop``.
    Empty string is not a decision (Enter on an empty composer stays allow).
    After a stop, ordinary talk goes to the model with a one-line note
    no resume phrase list.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    if _ALLOW_TURN.match(raw):
        return "allow_turn"
    if _STOP.match(raw):
        return "stop"
    if _ALLOW.match(raw):
        return "allow"
    if _DENY.match(raw):
        return "skip"
    return None


def classify_drive_act(text: str) -> str | None:
    """``pause`` / ``resume`` for her Chrome drive, or None.

    Whole utterance only. Physics ``pause`` is classified first in the
    orchestrator when Reality is open. ``go ahead`` is also allow, the
    caller uses resume only while the drive is held.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    if _DRIVE_PAUSE.match(raw):
        return "pause"
    if _DRIVE_RESUME.match(raw):
        return "resume"
    return None


def classify_confirm_utterance(text: str) -> str | None:
    """Card-facing wrapper: ``allow``, ``allow_turn``, ``skip``, or ``stop``.

    Internal deny wire is still skip.
    """
    act = classify_voice_act(text)
    if act in {"allow", "allow_turn", "skip", "stop"}:
        return act
    return None


def classify_hangup(text: str) -> bool:
    """True when the whole utterance ends the hands-free call.

    Confirm cards keep the floor: "goodbye" on a send card is not a hangup.
    """
    return bool(_HANGUP.match((text or "").strip()))


def stopped_ask_note(last: str) -> str:
    """One line for the model after a stop. No instructions beyond the fact."""
    last = (last or "").strip()
    if not last:
        return ""
    return (
        "You were stopped. Last ask:\n"
        f"{last}\n"
        "Continue that only if they want it. "
        "If they were not talking to you, stay quiet."
    )


def apply_confirm_edit(tool: str, args: dict[str, Any], text: str) -> bool:
    """Mutate ``args`` from a spoken correction. True when something changed.

    First tools: send_sms and send_email. Other cards stay as-is (ignored).
    """
    raw = (text or "").strip()
    if not raw or not args:
        return False
    name = (tool or "").strip().lower()
    if name == "send_sms":
        return _edit_sms(args, raw)
    if name == "send_email":
        return _edit_email(args, raw)
    return False


def _clean_piece(value: str) -> str:
    return (value or "").strip().strip("\"'").rstrip(".,!").strip()


def _edit_sms(args: dict[str, Any], raw: str) -> bool:
    from arelis.core.sms_complete import parse_sms_utterance

    changed = False
    draft = parse_sms_utterance(raw)
    if draft is not None:
        body = _clean_piece(draft.body or "")
        if body:
            args["body"] = body
            changed = True
        to = _clean_piece(draft.to or "")
        if to and to.lower() not in _PRONOUN_TO:
            args["to"] = to
            changed = True
        if changed:
            return True
    body_m = _BODY_EDIT.match(raw)
    if body_m:
        body = _clean_piece(body_m.group("body") or "")
        if body:
            args["body"] = body
            changed = True
    to_m = _TO_EDIT.match(raw)
    if to_m:
        to = _clean_piece(to_m.group("to") or "")
        to = re.sub(r"(?i)\s+instead$", "", to).strip()
        if to and to.lower() not in _PRONOUN_TO:
            args["to"] = to
            changed = True
    return changed


def _edit_email(args: dict[str, Any], raw: str) -> bool:
    from arelis.core.email_complete import parse_email_utterance, parse_subject_body_followup

    changed = False
    follow = parse_subject_body_followup(raw)
    if follow is not None:
        subject, body = follow
        if subject:
            args["subject"] = subject
            changed = True
        if body:
            args["body"] = body
            changed = True
        if changed:
            return True
    draft = parse_email_utterance(raw)
    if draft is not None:
        if draft.to:
            args["to"] = draft.to
            changed = True
        if draft.subject:
            args["subject"] = draft.subject
            changed = True
        if draft.body:
            args["body"] = draft.body
            changed = True
        if changed:
            return True
    subj_m = _SUBJECT_EDIT.match(raw)
    if subj_m:
        subject = _clean_piece(subj_m.group("subject") or "")
        if subject:
            args["subject"] = subject
            changed = True
    body_m = _BODY_EDIT.match(raw)
    if body_m:
        body = _clean_piece(body_m.group("body") or "")
        if body:
            args["body"] = body
            changed = True
    to_m = _TO_EDIT.match(raw)
    if to_m:
        to = _clean_piece(to_m.group("to") or "")
        to = re.sub(r"(?i)\s+instead$", "", to).strip()
        if to:
            args["to"] = to
            changed = True
    return changed
