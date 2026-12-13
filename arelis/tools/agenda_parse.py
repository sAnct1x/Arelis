"""Date/time parsing, free/busy slot computation, and formatting helpers for agenda."""

from __future__ import annotations

import re
import sys
from datetime import date, datetime, timedelta
from typing import Any

from arelis.briefing.calendar import CalendarEvent
from arelis.calendar.models import CachedEvent, same_event_slot

_MAX_RANGE_DAYS = 31
_DEFAULT_DURATION_MIN = 30
_DEFAULT_WORK_START = (9, 0)
_DEFAULT_WORK_END = (17, 0)
_DAY_INDEX = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}
_WORK_CLOCK = re.compile(
    r"(?ix)^\s*(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>am|pm)?\s*$"
)

_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_WEEKDAYS = (
    "monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    "mon|tue|wed|thu|fri|sat|sun"
)
_NAMED_DT = re.compile(
    rf"(?ix)(?:(?:{_WEEKDAYS})\s+)?"
    r"(?P<month>january|february|march|april|may|june|july|august|"
    r"september|october|november|december|jan|feb|mar|apr|jun|jul|"
    r"aug|sep|sept|oct|nov|dec)\s+"
    r"(?P<day>\d{1,2}),?\s+(?P<year>\d{4})"
    r"(?:\s+at)?\s+(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?"
    r"(?:\s*(?P<ampm>am|pm))?"
)
_RELATIVE_DT = re.compile(
    r"(?ix)\b(?P<when>today|tomorrow)\b(?:\s+at)?\s+"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?:\s*(?P<ampm>am|pm))?"
)
_ISO_SPACE_DT = re.compile(
    r"(?ix)(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})[ T]"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?"
    r"(?:\s*(?P<ampm>am|pm))?"
)


def _now() -> datetime:
    mod = sys.modules.get("arelis.tools.agenda")
    fn = getattr(mod, "_local_now", None) if mod is not None else None
    if callable(fn):
        return fn()
    return datetime.now().astimezone()


def _calendar_destination(provider: str) -> str:
    """Plain name of the calendar the event actually landed on.

    A local row is the Arelis calendar. Google or Outlook is named only
    when the event is on that connected calendar. Mentioning Google on a
    local save makes the model tell the user it was added there.
    """
    which = (provider or "").strip().lower()
    if which == "google":
        return "your Google calendar"
    if which == "outlook":
        return "your Outlook calendar"
    return "your Arelis calendar"


def _parse_free_day(raw: Any, *, now: datetime) -> date:
    """Single local day: YYYY-MM-DD, weekday, today, tomorrow."""
    text = str(raw or "").strip()
    if not text:
        return now.date()
    folded = text.casefold()
    if folded in {"today", "tonight"}:
        return now.date()
    if folded == "tomorrow":
        return now.date() + timedelta(days=1)
    if folded == "yesterday":
        return now.date() - timedelta(days=1)
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            pass
    next_week = bool(re.search(r"\bnext\b", folded))
    for tok in re.findall(r"[a-z]+", folded):
        if tok in _DAY_INDEX:
            today = now.date()
            delta = (_DAY_INDEX[tok] - today.weekday()) % 7
            if next_week and delta == 0:
                delta = 7
            return today + timedelta(days=delta)
    raise ValueError(
        f"Invalid date {text!r}; use YYYY-MM-DD, a weekday, today, or tomorrow."
    )


def _parse_duration_min(raw: Any) -> int:
    if raw is None or str(raw).strip() == "":
        return _DEFAULT_DURATION_MIN
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return max(1, int(raw))
    text = str(raw).strip().lower()
    match = re.search(r"(\d+)", text)
    if not match:
        raise ValueError("duration_min must be a number of minutes.")
    mins = int(match.group(1))
    if re.search(r"hour", text):
        mins *= 60
    return max(1, mins)


def _parse_work_clock(raw: Any, *, default: tuple[int, int]) -> tuple[int, int]:
    text = str(raw or "").strip()
    if not text:
        return default
    match = _WORK_CLOCK.fullmatch(text)
    if not match:
        raise ValueError(f"Invalid work clock {text!r}; use HH:MM or 9am.")
    hour = _hour_24(int(match.group("hour")), match.group("ampm") or "")
    minute = int(match.group("minute") or 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"Invalid work clock {text!r}; use HH:MM or 9am.")
    return hour, minute


def _window_event_rows(loaded: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if loaded.get("use_cache"):
        for ev in loaded.get("cached") or []:
            rows.append(
                {
                    "summary": ev.summary or "(no title)",
                    "starts_at": ev.starts_at,
                    "ends_at": ev.ends_at,
                    "all_day": bool(ev.all_day),
                }
            )
        return rows
    for ev in loaded.get("ics") or []:
        rows.append(
            {
                "summary": ev.summary or "(no title)",
                "starts_at": ev.starts_at,
                "ends_at": None,
                "all_day": bool(ev.all_day),
            }
        )
    return rows


def _aware_local(dt: datetime, tz: Any) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _local_date(dt: datetime, tz: Any) -> date:
    return _aware_local(dt, tz).date()


def _spans_local_day(
    starts_at: datetime,
    ends_at: datetime | None,
    all_day: bool,
    day: date,
    tz: Any,
) -> bool:
    start = _local_date(starts_at, tz)
    if all_day:
        if ends_at is not None:
            end_excl = _local_date(ends_at, tz)
            if end_excl <= start:
                end_excl = start + timedelta(days=1)
            return start <= day < end_excl
        return start == day
    end = _local_date(ends_at, tz) if ends_at is not None else start
    return start <= day <= end


def _busy_on_day(
    rows: list[dict[str, Any]],
    day: date,
    tz: Any,
) -> list[dict[str, Any]]:
    """Busy blocks that land on `day`. All-day and overnight count."""
    day_start = datetime(day.year, day.month, day.day, tzinfo=tz)
    day_end = day_start + timedelta(days=1)
    busy: list[dict[str, Any]] = []
    for row in rows:
        starts_at = row["starts_at"]
        ends_at = row["ends_at"]
        all_day = bool(row["all_day"])
        if not isinstance(starts_at, datetime):
            continue
        if not _spans_local_day(starts_at, ends_at, all_day, day, tz):
            continue
        start = _aware_local(starts_at, tz)
        if all_day:
            end = day_end
            if ends_at is not None:
                end = min(day_end, _aware_local(ends_at, tz))
            if end <= day_start:
                end = day_end
            busy.append(
                {
                    "summary": row["summary"],
                    "start": day_start,
                    "end": max(end, day_start + timedelta(days=1)),
                    "all_day": True,
                }
            )
            continue
        end = (
            _aware_local(ends_at, tz)
            if isinstance(ends_at, datetime)
            else start + timedelta(hours=1)
        )
        if end <= start:
            end = start + timedelta(hours=1)
        clip_start = max(start, day_start)
        clip_end = min(end, day_end)
        if clip_start < clip_end:
            busy.append(
                {
                    "summary": row["summary"],
                    "start": clip_start,
                    "end": clip_end,
                    "all_day": False,
                }
            )
    busy.sort(key=lambda b: (not b["all_day"], b["start"], b["summary"].lower()))
    return busy


def _merge_intervals(
    intervals: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    out = [ordered[0]]
    for start, end in ordered[1:]:
        last_s, last_e = out[-1]
        if start <= last_e:
            out[-1] = (last_s, max(last_e, end))
        else:
            out.append((start, end))
    return out


def _free_slots(
    work_start: datetime,
    work_end: datetime,
    busy: list[dict[str, Any]],
    duration_min: int,
) -> list[dict[str, Any]]:
    """Gaps inside the work window that fit duration. Empty means empty."""
    clipped: list[tuple[datetime, datetime]] = []
    for block in busy:
        start = max(block["start"], work_start)
        end = min(block["end"], work_end)
        if block["all_day"]:
            start, end = work_start, work_end
        if start < end:
            clipped.append((start, end))
    need = timedelta(minutes=duration_min)
    slots: list[dict[str, Any]] = []
    cursor = work_start
    for start, end in _merge_intervals(clipped):
        if end <= cursor:
            continue
        if start > cursor and (start - cursor) >= need:
            slots.append({"start": cursor, "end": start})
        cursor = max(cursor, end)
        if cursor >= work_end:
            break
    if cursor < work_end and (work_end - cursor) >= need:
        slots.append({"start": cursor, "end": work_end})
    return slots


def _format_clock(dt: datetime, tz: Any) -> str:
    return _aware_local(dt, tz).strftime("%I:%M %p").lstrip("0")


def _cached_as_briefing(ev: CachedEvent) -> CalendarEvent:
    return CalendarEvent(
        starts_at=ev.starts_at,
        summary=ev.summary,
        all_day=ev.all_day,
        location=ev.location or "",
        description=ev.description or "",
        event_id=ev.id,
    )


def _split_id(event_id: str, provider_hint: Any) -> tuple[str, str]:
    hint = str(provider_hint or "").strip().lower()
    if ":" in event_id:
        prov, raw = event_id.split(":", 1)
        return prov.lower(), raw
    return hint, event_id


def _parse_iso_date(raw: Any, *, field: str) -> date:
    text = str(raw or "").strip()
    if not text:
        raise ValueError(f"action=range requires {field}=YYYY-MM-DD.")
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise ValueError(f"Invalid {field} {text!r}; use YYYY-MM-DD.") from exc


def _hour_24(hour: int, ampm: str) -> int:
    stamp = (ampm or "").strip().lower()
    if stamp == "am":
        return 0 if hour == 12 else hour
    if stamp == "pm":
        return hour if hour == 12 else hour + 12
    return hour


def _from_parts(
    year: int,
    month: int,
    day: int,
    hour: int,
    minute: int,
    second: int = 0,
    ampm: str = "",
) -> datetime:
    return datetime(
        year,
        month,
        day,
        _hour_24(hour, ampm),
        minute,
        second,
        tzinfo=_now().tzinfo,
    )


def _parse_natural_dt(text: str) -> datetime | None:
    """Best-effort wall-clock parse when the model skips ISO."""
    raw = (text or "").strip()
    named = _NAMED_DT.search(raw)
    if named:
        month = _MONTHS[named.group("month").lower()]
        return _from_parts(
            int(named.group("year")),
            month,
            int(named.group("day")),
            int(named.group("hour")),
            int(named.group("minute") or 0),
            ampm=named.group("ampm") or "",
        )
    spaced = _ISO_SPACE_DT.fullmatch(raw)
    if spaced:
        return _from_parts(
            int(spaced.group("year")),
            int(spaced.group("month")),
            int(spaced.group("day")),
            int(spaced.group("hour")),
            int(spaced.group("minute")),
            int(spaced.group("second") or 0),
            ampm=spaced.group("ampm") or "",
        )
    relative = _RELATIVE_DT.search(raw)
    if relative:
        now = _now()
        day = now.date()
        if relative.group("when").lower() == "tomorrow":
            day = day + timedelta(days=1)
        return _from_parts(
            day.year,
            day.month,
            day.day,
            int(relative.group("hour")),
            int(relative.group("minute") or 0),
            ampm=relative.group("ampm") or "",
        )
    return None


def _parse_dt(raw: Any, *, field: str) -> datetime:
    """Parse ISO date/datetime; naive clock times are local, never UTC.

    Models often emit `2026-08-09T23:00:00` meaning 11pm on the user's wall
    clock. Treating that as UTC (old Google path) shifted Eastern events to
    19:00 and helped produce the S11 duplicates at the wrong hour.
    Natural phrases ("Monday September 7, 2026 at 10:15 AM", "tomorrow 3pm")
    used to fail create and then refuse with a calendar-reading warrant.
    """
    text = str(raw or "").strip()
    if not text:
        raise ValueError(f"{field} is required (ISO date or datetime).")
    try:
        if len(text) == 10:
            d = date.fromisoformat(text)
            return datetime(d.year, d.month, d.day, tzinfo=_now().tzinfo)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_now().tzinfo)
        return dt
    except ValueError:
        parsed = _parse_natural_dt(text)
        if parsed is not None:
            return parsed
        raise ValueError(f"Invalid {field} {text!r}; use ISO date/datetime.") from None


def _same_event(a_summary: str, a_start: datetime, b: Any, *, skew_s: float = 60.0) -> bool:
    """True when cache row matches title + start within skew (idempotency)."""
    return same_event_slot(a_summary, a_start, b, skew_s=skew_s)
