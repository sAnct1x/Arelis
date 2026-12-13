"""Scheduled send, briefing, and follow-up classifiers/rewriters for email_complete."""

from __future__ import annotations

import re
from typing import Any

from arelis.core.email_complete_types import (
    _EMAIL_SEND_FOLLOWUP,
    looks_like_compose_email,
    looks_like_mailbox_mutate,
    named_address_in_text,
)

# Recurring / "at 7am every day" is a Windows job, not a send this turn.
# Intensifiers are a closed list so "every time it rains" stays a weather ask.
_SCHEDULED_SEND = re.compile(
    r"(?i)\b("
    r"every\s+(?:single\s+|last\s+|other\s+)?(?:day|morning|evening|night|weekday)|"
    r"each\s+day|"
    r"once\s+a\s+day|"
    r"daily\s+at|"
    r"schedule\s+a\s+(?:job|briefing|task)|"
    r"recurring"
    r")\b"
)
_SCHEDULED_SEND_PAYLOAD = re.compile(
    r"(?i)\b(e-?mail|mail|text|sms|briefing|weather|summary|digest)\b"
)
_STANDARD_BRIEFING = re.compile(
    r"(?i)\b("
    r"morning\s+briefing|"
    r"morning\s+summary|"
    r"what'?s\s+going\s+on\s+today|"
    r"create_briefing"
    r")\b"
)
_CUSTOM_JOB_TONE = re.compile(
    r"(?i)\b(fun|friendly|witty|jok(?:e|y)|keep\s+it\s+brief)\b"
)
_SCHEDULE_MANAGE = re.compile(
    r"(?i)\b(?:"
    r"(?:show|list|see|delete|remove|cancel|stop|disable|"
    r"what(?:'s|s|\s+are)?|which)\b"
    r".{0,80}\b(?:briefings?|automations?|scheduled\s+jobs?|"
    r"(?:my|the)\s+jobs?)"
    r"|"
    r"(?:briefings?|automations?|scheduled\s+jobs?)\b.{0,40}\b"
    r"(?:do\s+i\s+have|have\s+i|are\s+there)"
    r")"
)


def looks_like_scheduled_send(text: str) -> bool:
    """True when they asked to mail/text later on a timer, not send now."""
    raw = text or ""
    if not _SCHEDULED_SEND.search(raw):
        return False
    if _SCHEDULED_SEND_PAYLOAD.search(raw):
        return True
    return bool(re.search(r"(?i)\bschedule\s+a\s+(?:job|briefing|task)\b", raw))


def looks_like_schedule_manage(text: str) -> bool:
    """True when they asked to list, inspect, or delete a saved job.

    Nouns in a job title ('Morning Weather Briefing') are not this-turn
    weather or mail. A create-timer ask is scheduled_send, not manage.
    """
    raw = text or ""
    if looks_like_scheduled_send(raw):
        return False
    return bool(_SCHEDULE_MANAGE.search(raw))


def _history_had_email_send(history: list[Any] | None) -> bool:
    if not history:
        return False
    for item in history[-8:]:
        if isinstance(item, dict):
            role = str(item.get("role") or "")
            content = str(item.get("content") or "")
        else:
            role = str(getattr(item, "role", "") or "")
            content = str(getattr(item, "content", "") or "")
        blob = f"{role} {content}".lower()
        if "send_email" in blob or looks_like_compose_email(content):
            return True
    return False


def looks_like_email_send_followup(
    text: str, history: list[Any] | None = None
) -> bool:
    """True when this turn is still a send, even after a summarize drop."""
    raw = text or ""
    if looks_like_mailbox_mutate(raw):
        return False
    if looks_like_compose_email(raw) or named_address_in_text(raw):
        return True
    if _EMAIL_SEND_FOLLOWUP.search(raw) and _history_had_email_send(history):
        return True
    return False


def looks_like_standard_briefing(text: str) -> bool:
    """True for the canned morning digest, not a custom standing prompt.

    create_briefing emails home weather plus mail and open loops. Named extra
    cities, a tone, or any other recurring task is schedule(action=create).
    """
    raw = text or ""
    if _STANDARD_BRIEFING.search(raw):
        return True
    if not looks_like_scheduled_send(raw):
        return False
    from arelis.tools.weather import extract_weather_places

    extra = [p for p in extract_weather_places(raw) if p]
    if extra:
        return False
    if _CUSTOM_JOB_TONE.search(raw):
        return False
    return bool(re.search(r"(?i)\bweather\b", raw))


_BARE_CONFIRM = re.compile(
    r"(?i)^\s*(confirm|yes|yeah|yep|ok|okay|do it|please do|go ahead)\.?\s*$"
)
_SCHEDULE_TIME = re.compile(
    r"(?i)\b(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?))\b"
)


def looks_like_bare_confirm(text: str) -> bool:
    """A one-word 'confirm' after Allow already created the job, not run_now."""
    return bool(_BARE_CONFIRM.match(text or ""))


def draft_schedule_briefing_args(text: str) -> dict[str, str]:
    """schedule(action=create_briefing) from 'every day at 7am, email me weather'."""
    raw = text or ""
    time_s = "7am"
    match = _SCHEDULE_TIME.search(raw)
    if match:
        time_s = re.sub(r"\s+", "", match.group(1))
    name = "Morning briefing"
    if re.search(r"(?i)\bweather\b", raw):
        name = "Daily Weather Summary"
    days = "daily"
    if re.search(r"(?i)\bweekday", raw):
        days = "weekdays"
    return {
        "action": "create_briefing",
        "time": time_s,
        "days": days,
        "name": name,
    }


def draft_schedule_job_args(text: str) -> dict[str, str]:
    """schedule(action=create) with the user's standing instruction as the prompt."""
    raw = " ".join((text or "").split()).strip()
    time_s = "7am"
    match = _SCHEDULE_TIME.search(raw)
    if match:
        time_s = re.sub(r"\s+", "", match.group(1))
    days = "daily"
    if re.search(r"(?i)\bweekday", raw):
        days = "weekdays"
    name = raw[:40].strip() or "Scheduled job"
    args: dict[str, str] = {
        "action": "create",
        "name": name,
        "prompt": raw,
        "time": time_s,
        "days": days,
    }
    to = named_address_in_text(raw)
    if to:
        args["recipient"] = to
    return args


def rewrite_schedule_calls(
    text: str,
    calls: list[tuple[str, dict[str, Any]]],
    *,
    schedule_used: bool,
    schedule_available: bool,
) -> list[tuple[str, dict[str, Any]]]:
    """Force create_briefing for a timer ask; never treat 'confirm' as run_now."""
    if looks_like_bare_confirm(text):
        return [
            (name, args)
            for name, args in calls
            if not (
                name == "schedule"
                and str((args or {}).get("action") or "").lower() == "run_now"
            )
        ]
    if not looks_like_scheduled_send(text) or not schedule_available:
        return calls
    drafted = (
        draft_schedule_briefing_args(text)
        if looks_like_standard_briefing(text)
        else draft_schedule_job_args(text)
    )
    out: list[tuple[str, dict[str, Any]]] = []
    saw_schedule = False
    for name, args in calls:
        if name in {"weather", "send_email", "send_sms"}:
            continue
        if name != "schedule":
            out.append((name, args))
            continue
        saw_schedule = True
        action = str((args or {}).get("action") or "").lower()
        if action == "run_now":
            continue
        if action in {"create", "create_briefing", ""}:
            merged = dict(drafted)
            given = str((args or {}).get("name") or "").strip()
            if given:
                merged["name"] = given
            given_prompt = str((args or {}).get("prompt") or "").strip()
            if given_prompt and str(merged.get("action") or "") == "create":
                merged["prompt"] = given_prompt
            given_to = str((args or {}).get("recipient") or "").strip()
            if given_to:
                merged["recipient"] = given_to
            out.append(("schedule", merged))
        else:
            out.append((name, args))
    if not saw_schedule and not schedule_used:
        out.append(("schedule", drafted))
    return out
