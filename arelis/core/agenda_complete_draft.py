"""Draft parsing, timestamp normalization, arg locking, and notices for agenda_complete."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from arelis.core.agenda_complete_patterns import (
    _ADD_TO_CALENDAR,
    _BARE_AT,
    _CLOCK,
    _CREATED_LINE,
    _DELETE_PRONOUN_TITLE,
    _DELETE_TITLED,
    _DELETE_WHEN,
    _DURATION,
    _MONTH,
    _MONTH_NUM,
    _PROCEED_ASK,
    _PROVIDER,
    _PUT_ON_CALENDAR,
    _REL_AT,
    _REMINDER_TITLE,
    _SEND_CONFIRM,
    _TITLE,
    _TITLE_WHEN,
    _WHEN,
    _WORD_WEEKS,
    AgendaDraft,
    _strip_when_from_title,
    event_id_from_text,
    looks_like_calendar_create,
    looks_like_calendar_delete,
    looks_like_duplicate_delete,
    normalize_calendar_speech,
)
from arelis.core.complete_protocol import (
    CREATE_ALLOW_CLOSER,
    history_with_current,
    unfinished_call_notice,
)
from arelis.core.history_revival import last_draft_before_confirm
from arelis.jobs.store import JobError, normalize_date, normalize_time


def last_agenda_create_summary(
    *,
    receipts: list[Any] | None = None,
    history: list[Any] | None = None,
) -> str:
    """Title of the most recent agenda.create in this session."""
    for rec in reversed(receipts or []):
        if not isinstance(rec, dict):
            continue
        action = str(rec.get("action") or "")
        tool = str(rec.get("tool") or "")
        if tool == "agenda" or action.startswith("agenda."):
            summary = str(rec.get("summary") or "").strip()
            if summary:
                return summary
    pairs: list[str] = []
    for item in history or []:
        if hasattr(item, "content"):
            pairs.append(str(item.content or ""))
        elif isinstance(item, dict):
            pairs.append(str(item.get("content") or ""))
        else:
            pairs.append(str(item or ""))
    for blob in reversed(pairs):
        m = _CREATED_LINE.search(blob)
        if m:
            return (m.group("title") or "").strip()
    return ""


def draft_agenda_delete_args(
    text: str,
    *,
    receipts: list[Any] | None = None,
    history: list[Any] | None = None,
) -> dict[str, Any]:
    """Delete by title/time. Only include event_id when the user pasted one."""
    raw = normalize_calendar_speech(text)
    out: dict[str, Any] = {"action": "delete", "provider": "google"}
    eid = event_id_from_text(raw)
    if eid:
        out["event_id"] = eid
        return out
    titled = _DELETE_TITLED.search(raw)
    title = (titled.group("title") or "").strip() if titled else ""
    if title.casefold() in _DELETE_PRONOUN_TITLE:
        title = ""
    if title and not looks_like_duplicate_delete(raw):
        out["summary"] = title
    else:
        summary = last_agenda_create_summary(receipts=receipts, history=history)
        if summary:
            out["summary"] = summary
    if looks_like_duplicate_delete(raw):
        out["keep"] = 1
    else:
        out["keep"] = 0
    dayed = _DELETE_WHEN.search(raw)
    if dayed:
        out["start"] = normalize_agenda_start(f"{dayed.group('day')} at {dayed.group('clock')}")
        return out
    clock = _CLOCK.search(raw)
    if clock:
        hour = int(clock.group("h"))
        minute = int(clock.group("m") or 0)
        ap = (clock.group("ap") or "").lower()
        if ap == "pm" and hour < 12:
            hour += 12
        if ap == "am" and hour == 12:
            hour = 0
        wall = datetime.now().astimezone()
        when = wall.replace(hour=hour, minute=minute, second=0, microsecond=0)
        out["start"] = when.isoformat()
    return out


def agenda_force_read_notice(action: str) -> str:
    act = action if action in {"today", "tomorrow", "list", "range"} else "list"
    return (
        f"Call agenda now with action={act}. Summarize the tool output "
        "(time, title, place, one-line notes). Never invent meetings. "
        "Never ask the user for a Google event id."
    )


def agenda_force_open_notice() -> str:
    return (
        "Call agenda now with action=open. That opens the Arelis calendar "
        "tile. Do not call browser with the calendar alias unless they asked "
        "for calendar.google.com or to open it in Chrome/the browser."
    )


def agenda_force_close_notice() -> str:
    return (
        "Call agenda now with action=close. That hides the Arelis calendar "
        "tile. Do not delete events. Do not call browser."
    )


def agenda_force_delete_notice() -> str:
    return (
        "Call agenda now with action=delete, keep=0, and the event title "
        "(and time if you know it). The tool resolves the id. keep=0 removes "
        "every matching copy. Only pass keep=1 when they asked to delete "
        "extra duplicates and keep one. Do not web_search. Do not ask the "
        "user to paste a Google event id."
    )


def lock_agenda_delete_args(
    args: dict[str, Any],
    text: str,
    *,
    receipts: list[Any] | None = None,
    history: list[Any] | None = None,
) -> dict[str, Any]:
    """Force keep=0 on a titled delete so the 7B cannot leave the event."""
    out = dict(args)
    drafted = draft_agenda_delete_args(
        text, receipts=receipts, history=history
    )
    if not str(out.get("summary") or "").strip() and drafted.get("summary"):
        out["summary"] = drafted["summary"]
    if looks_like_duplicate_delete(text):
        out["keep"] = 1
    elif looks_like_calendar_delete(text):
        out["keep"] = 0
    return out


def _parse_month_day(text: str, *, wall: datetime) -> datetime | None:
    """Parse 'August 13th' / 'Aug 13, 2026' optionally with trailing time already stripped."""
    m = re.match(
        r"(?i)^\s*(?P<mon>"
        + _MONTH
        + r")\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?"
        r"(?:\s*,?\s*(?P<year>\d{4}))?\s*$",
        text.strip(),
    )
    if not m:
        return None
    mon = _MONTH_NUM.get(m.group("mon").lower())
    if not mon:
        return None
    day = int(m.group("day"))
    year = int(m.group("year") or wall.year)
    # Model invents 2023 when the user said August 13th — clamp to current year
    # when the named year is clearly stale (more than ~1 year in the past).
    if year < wall.year - 1:
        year = wall.year
    try:
        return datetime(year, mon, day, tzinfo=wall.tzinfo)
    except ValueError:
        return None


def normalize_agenda_start(start: str, *, now: datetime | None = None) -> str:
    """Turn relative/local phrases into ISO datetime with local offset.

    Locked draft starts like `today at 11pm` must become real timestamps before
    agenda.create, otherwise the model invents a naive UTC ISO and the event
    lands at the wrong hour (S11).
    """
    text = (start or "").strip()
    if not text:
        return text
    wall = now or datetime.now().astimezone()
    today = wall.date()
    weeks_m = re.match(
        r"(?i)^\s*(?:in\s+)?(?P<n>a|one|two|three|four|\d+)\s+weeks?\s+"
        r"from\s+(?:today|now)(?:\s+at\s+(?P<time>.+))?\s*$",
        text,
    )
    if weeks_m:
        token = (weeks_m.group("n") or "").lower()
        n = _WORD_WEEKS.get(token)
        if n is None:
            try:
                n = int(token)
            except ValueError:
                n = 2
        day = (wall + timedelta(weeks=n)).date()
        time_raw = (weeks_m.group("time") or "").strip()
        if time_raw:
            try:
                hhmm = normalize_time(time_raw)
                hour, minute = (int(x) for x in hhmm.split(":"))
                return datetime(
                    day.year,
                    day.month,
                    day.day,
                    hour,
                    minute,
                    tzinfo=wall.tzinfo,
                ).isoformat()
            except JobError:
                return day.isoformat()
        return day.isoformat()

    # Already ISO date or datetime — attach local tz when naive; clamp stale years.
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        try:
            if len(text) == 10:
                dt = datetime(
                    int(text[0:4]),
                    int(text[5:7]),
                    int(text[8:10]),
                    tzinfo=wall.tzinfo,
                )
            else:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=wall.tzinfo)
            if dt.year < wall.year - 1:
                dt = dt.replace(year=wall.year)
            return dt.isoformat()
        except ValueError:
            return text

    # "August 13th at 7am" (full phrase) or month-day alone.
    md = re.match(
        r"(?i)^\s*(?:on\s+)?(?P<md>(?:"
        + _MONTH
        + r")\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?)"
        r"(?:\s+at\s+(?P<time>.+))?\s*$",
        text,
    )
    if md:
        base = _parse_month_day(md.group("md"), wall=wall)
        if base is not None:
            time_raw = (md.group("time") or "").strip()
            if time_raw:
                try:
                    hhmm = normalize_time(time_raw)
                    hour, minute = (int(x) for x in hhmm.split(":"))
                    base = base.replace(hour=hour, minute=minute)
                except JobError:
                    pass
            return base.isoformat()

    day_key = "today"
    time_raw = ""
    m = _REL_AT.match(text)
    if m:
        day_key = m.group("day")
        time_raw = m.group("time")
    else:
        m = _BARE_AT.match(text)
        if m:
            day_key = "today"
            time_raw = m.group("time")
        elif " at " in text.lower():
            # Fallback split for odd spacing.
            left, _, right = text.partition(" at ")
            day_key = left.strip() or "today"
            time_raw = right.strip()
        else:
            # A day with no clock is still a real date, and every branch above
            # needed a time, so `start` came back as the literal word. That is
            # what "add an event called Dentist tomorrow" produced: a draft
            # reporting `complete`, a confirm card, and then the tool refusing
            # it with `Invalid start 'tomorrow'; use ISO date/datetime`.
            # Midnight is the honest reading of a day named without an hour.
            try:
                return normalize_date(text, today=today) or text
            except JobError:
                return text

    try:
        day = normalize_date(day_key if day_key != "tonight" else "today", today=today)
        hhmm = normalize_time(time_raw)
    except JobError:
        return text
    hour, minute = (int(x) for x in hhmm.split(":"))
    combined = datetime(
        int(day[0:4]),
        int(day[5:7]),
        int(day[8:10]),
        hour,
        minute,
        tzinfo=wall.tzinfo,
    )
    return combined.isoformat()


def _title_from_put_or_add(raw: str) -> str:
    """Quoted or plain title from 'put X on my calendar' / 'add X to my calendar'."""
    skip = {"this", "that", "it", "an event", "a event", "the event"}
    for pat in (_PUT_ON_CALENDAR, _ADD_TO_CALENDAR):
        match = pat.search(raw)
        if not match:
            continue
        title = (match.group("quoted") or match.group("plain") or "").strip()
        title = title.strip("'\"").strip()
        if title and title.lower() not in skip:
            return title
    return ""


def _extract_title(raw: str) -> tuple[str, str]:
    """Return (summary, description) from titled/reminder phrasing."""
    title_m = _TITLE.search(raw)
    if title_m:
        summary = (title_m.group("title") or "").strip().rstrip(".,!;:")
        summary = _TITLE_WHEN.split(summary, maxsplit=1)[0].strip().rstrip(".,!;:")
        return _strip_when_from_title(summary), ""
    rem_m = _REMINDER_TITLE.search(raw)
    if rem_m:
        clause = (rem_m.group("title") or "").strip().rstrip(".,!;:")
        # "text my wife and tell her I love her" → short title + notes.
        tell = re.search(
            r"(?i)^(?P<head>.+?)\s+and\s+tell\s+(?:her|him|them)\s+(?P<body>.+)$",
            clause,
        )
        if tell:
            head = (tell.group("head") or "").strip()
            body = (tell.group("body") or "").strip().rstrip(".,!;:")
            # Drop leading "my " in titles for brevity ("text my wife" → "text wife").
            head_l = re.sub(r"(?i)\bmy\s+", "", head).strip()
            summary = head_l[:1].upper() + head_l[1:] if head_l else clause
            if len(summary) > 80:
                summary = summary[:77].rstrip() + "…"
            return summary, body
        # The notes keep the whole clause; only the title loses the when.
        # "Reminder: Call the bank" is the row in the calendar grid, and the
        # time is already the column it sits in.
        short = _strip_when_from_title(clause) or clause
        summary = short[:1].upper() + short[1:] if short else ""
        if not summary.lower().startswith("reminder"):
            summary = f"Reminder: {summary}"
        if len(summary) > 80:
            summary = summary[:77].rstrip() + "…"
        return summary, clause
    put_title = _title_from_put_or_add(raw)
    if put_title:
        return _strip_when_from_title(put_title) or put_title, ""
    to_m = re.search(r"(?i)(?:[ap]m)\s+to\s+(?P<title>.+)$", raw)
    if to_m:
        title = (to_m.group("title") or "").strip().rstrip(".,!;:")
        if title:
            return title[:1].upper() + title[1:], ""
    return "", ""


def _when_has_clock(match: re.Match[str]) -> bool:
    if match.group("iso"):
        return bool(re.search(r"[T ]\d{2}:", match.group("iso")))
    if match.group("md"):
        return bool(match.group("md_time"))
    if match.group("weeks"):
        return bool(match.group("weeks_time"))
    return bool(
        re.search(
            r"(?i)\bat\s+(?:\d|noon\b|midnight\b)",
            match.group("rel") or "",
        )
    )


def _pick_when(raw: str) -> re.Match[str] | None:
    """The when-clause carrying a clock, else the leftmost one.

    `_WHEN` was a plain search, and a weekday inside the *title* sits to the
    left of the clause that has the time: "add an event called Taco Tuesday
    tomorrow at 6pm" matched "Tuesday", which is both the wrong day and not a
    thing `normalize_agenda_start` can turn into a timestamp. Preferring a
    match that names a time is what tells a name from a when.
    """
    first: re.Match[str] | None = None
    for match in _WHEN.finditer(raw):
        if first is None:
            first = match
        if _when_has_clock(match):
            return match
    return first


def parse_agenda_utterance(text: str) -> AgendaDraft | None:
    raw = normalize_calendar_speech(text)
    # The guard owns the question, so that `looks_like_calendar_create` and
    # this cannot disagree. They did: the guard vetoes a turn that opens with
    # an SMS verb ("text my wife and add an event called…"), the parser went
    # straight to `_CREATE`, and `turn_prepare` calls the parser without the
    # guard in front of it — so the agenda force gate armed on a text turn.
    if not raw or not looks_like_calendar_create(raw):
        return None
    summary, description = _extract_title(raw)
    # Anniversary / titled by trailing "It is my X" when no called/titled/reminder.
    if not summary:
        ann = re.search(
            r"(?i)\bit(?:'s|\s+is)\s+my\s+(?P<title>[^.\n]{2,60})\s*[.!]?\s*$",
            raw,
        )
        if ann:
            title = (ann.group("title") or "").strip().rstrip(".,!;:")
            summary = title[:1].upper() + title[1:] if title else ""
    when_m = _pick_when(raw)
    if not when_m:
        return None
    if when_m.group("iso"):
        start = when_m.group("iso").strip()
    elif when_m.group("md"):
        md = when_m.group("md").strip()
        md_time = (when_m.group("md_time") or "").strip()
        start = f"{md} at {md_time}" if md_time else md
    elif when_m.group("weeks"):
        token = (when_m.group("weeks") or "").lower()
        n = _WORD_WEEKS.get(token)
        if n is None:
            try:
                n = int(token)
            except ValueError:
                n = 2
        wall = datetime.now().astimezone()
        day = (wall + timedelta(weeks=n)).date()
        time_raw = (when_m.group("weeks_time") or "").strip()
        if time_raw:
            try:
                hhmm = normalize_time(time_raw)
                hour, minute = (int(x) for x in hhmm.split(":"))
                start = datetime(
                    day.year,
                    day.month,
                    day.day,
                    hour,
                    minute,
                    tzinfo=wall.tzinfo,
                ).isoformat()
            except JobError:
                start = day.isoformat()
        else:
            start = day.isoformat()
    else:
        start = (when_m.group("rel") or "").strip()
    if not start:
        return None
    # Title optional for incomplete draft (preflight still expects agenda).
    if not summary:
        return AgendaDraft(
            summary="",
            start=normalize_agenda_start(start),
            provider="local",
            source="current",
        )
    start = normalize_agenda_start(start)
    end = ""
    if _DURATION.search(raw):
        try:
            end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
        except ValueError:
            end = ""
    prov_m = _PROVIDER.search(raw)
    provider = (prov_m.group("p") if prov_m else "local").lower()
    return AgendaDraft(
        summary=summary,
        start=start,
        end=end,
        provider=provider,
        description=description,
    )


def complete_agenda_draft(
    text: str,
    *,
    history: list[Any] | None = None,
) -> AgendaDraft | None:
    """Best-effort draft from this turn, or revive on affirmation."""
    current = parse_agenda_utterance(text)
    if current is not None:
        return current
    if not _SEND_CONFIRM.match(text or ""):
        return None
    # `[:-1]` is the whole of this walk working. Both callers — `turn_prepare`
    # and `preflight.detect_intents` — read `loop.memory.messages`, which
    # `turn_prepare` has already appended this turn to. So the first thing the
    # walk saw was the user's own "yes", which parses as nothing, and it broke
    # out on iteration one every single time. The revival this function
    # documents has never run in a live session.
    pairs = history_with_current(history, text)
    return last_draft_before_confirm(
        pairs[:-1],
        parse=parse_agenda_utterance,
        accept=lambda draft: draft.complete or bool(draft.start),
        asked=lambda content: bool(_PROCEED_ASK.search(content)),
    )


def fill_agenda_args(
    args: dict[str, Any],
    draft: AgendaDraft | None,
) -> dict[str, Any]:
    """Lock summary/start (and provider) when the draft is complete.

    When a create draft is complete, list/today/range calls are rewritten to
    create so the 7B cannot burn max_rounds on calendar reads.
    """
    if draft is None or not draft.complete:
        out = dict(args)
        # Still normalize a relative start the model passed through.
        if str(out.get("action") or "").strip().lower() == "create":
            start = str(out.get("start") or "").strip()
            if start:
                out["start"] = normalize_agenda_start(start)
            if not str(out.get("provider") or "").strip():
                out["provider"] = "local"
        return out
    out = dict(args)
    action = str(out.get("action") or "").strip().lower()
    # Rewrite list/today (and empty) into create when we already know the event.
    if action in {"", "create", "today", "list", "range", "get"}:
        out["action"] = "create"
    elif action != "create":
        return out
    out["summary"] = draft.summary
    out["start"] = normalize_agenda_start(draft.start)
    if draft.end and not str(out.get("end") or "").strip():
        out["end"] = draft.end
    if draft.description and not str(out.get("description") or "").strip():
        out["description"] = draft.description
    # The ask names the calendar. A model that always passes Google would
    # skip the local calendar on a machine that is not signed in.
    out["provider"] = draft.provider or "local"
    return out


def draft_agenda_create_args(draft: AgendaDraft) -> dict[str, Any]:
    """Concrete agenda.create kwargs from a complete draft (for inject)."""
    return fill_agenda_args({}, draft)


def agenda_preflight_nudge(draft: AgendaDraft | None) -> str:
    """System nudge with concrete agenda.create args (still requires Allow)."""
    if draft is not None and draft.complete:
        desc = ""
        if draft.description:
            desc = f' description="{draft.description[:200]}"'
        return (
            "Intent preflight: create a calendar event now. Call agenda "
            f'immediately with action=create provider="{draft.provider}" '
            f'summary="{draft.summary[:120]}" start="{draft.start}"{desc}. '
            "Do not send_sms for a calendar reminder about texting someone"
            "put that in the event title/description. Do not only give manual "
            "calendar steps. The confirm card is the Allow step."
        )
    if draft is not None and draft.start:
        return (
            "Intent preflight: create a calendar event now. Call agenda with "
            f'action=create provider="{draft.provider or "local"}" '
            f'start="{draft.start}" and a short '
            "summary from the user's reminder wording. Do not send_sms unless "
            "they asked to text someone right now. Do not web_search. "
            "The confirm card is the Allow step."
        )
    return (
        "Intent preflight: the user asked to create a calendar event. Call "
        "agenda with action=create. Use provider=local unless they named "
        "Google or Outlook. "
        "Do not send_sms for a reminder-about-texting. Do not web_search. "
        "Do not only instruct them to open their calendar app. "
        "The confirm card is the Allow step."
    )


def agenda_force_call_notice(draft: AgendaDraft) -> str:
    """User-role nudge when the model tried to finish without calling agenda."""
    desc = ""
    if draft.description:
        desc = f' description="{draft.description[:200]}"'
    return unfinished_call_notice(
        "creating the calendar event",
        (
            f'Call agenda now with action=create provider="{draft.provider}" '
            f'summary="{draft.summary[:120]}" start="{draft.start}"{desc}'
        ),
        after=CREATE_ALLOW_CLOSER,
    )
