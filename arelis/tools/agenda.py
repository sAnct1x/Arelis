"""Agenda tool, local cache + Google/Outlook APIs (ICS fallback).

Read actions are free. create/update/delete require Allow and never batch.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from arelis.briefing.calendar import (
    CalendarEvent,
    format_agenda_section,
    load_agenda,
    resolve_calendar_path,
)
from arelis.calendar.models import CachedEvent, same_event_slot
from arelis.calendar.secrets import load_calendar_secrets
from arelis.calendar.service import CalendarService
from arelis.calendar.store import CalendarStore
from arelis.core.reliance.conflicts import find_overlaps, overlap_line
from arelis.tools.base import ToolResult

log = logging.getLogger(__name__)

_MAX_RANGE_DAYS = 31
AGENDA_WRITE_ACTIONS = frozenset({"create", "update", "delete"})
_READ_ACTIONS = frozenset(
    {"today", "tomorrow", "range", "list", "sync", "free", "busy"}
)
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


def _local_now() -> datetime:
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


class AgendaTool:
    name = "agenda"
    description = (
        "Calendar: open or close the Arelis calendar tile; list today's/"
        "tomorrow's events or a date range; find free/busy slots on one "
        "local day (when am I free Thursday); sync from Google/Outlook; "
        "create/update/delete events (writes need Allow). Local create "
        "works without Google; connecting later pushes pending events "
        "without another ask. Never invent "
        "meetings or open slots, list or free first and cite the tool "
        "(time, title, place, one-line notes). Never ask the user for a "
        "Google event id; delete "
        "by title/time. provider=google|outlook|local|all|ics. action=open shows "
        "the local tile; action=close hides it, do not use the browser "
        "calendar alias unless they asked for the website."
    )
    # Registered as read; write actions gated in ToolRegistry.needs_confirm.
    risk = "read"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "today",
                    "tomorrow",
                    "range",
                    "list",
                    "free",
                    "busy",
                    "sync",
                    "open",
                    "close",
                    "create",
                    "update",
                    "delete",
                ],
                "description": (
                    "open/close show or hide the Arelis calendar tile; "
                    "today/tomorrow/range/list read; free/busy find open "
                    "slots or busy blocks on one local day; sync refreshes "
                    "Google/Outlook cache (or provider=ics writes local ICS "
                    "from secrets URL); create/update/delete change cloud "
                    "calendars (Allow required)."
                ),
            },
            "start": {
                "type": "string",
                "description": "YYYY-MM-DD for range, or ISO datetime for create/update.",
            },
            "end": {
                "type": "string",
                "description": "YYYY-MM-DD for range, or ISO datetime for create/update.",
            },
            "date": {
                "type": "string",
                "description": (
                    "Day for free/busy: YYYY-MM-DD, weekday (Thursday), "
                    "today, or tomorrow. Single local day only."
                ),
            },
            "day": {
                "type": "string",
                "description": "Alias for date (Thursday / YYYY-MM-DD / today).",
            },
            "duration_min": {
                "type": "integer",
                "description": (
                    "Minimum free-slot length in minutes (default 30). "
                    "Used by action=free."
                ),
            },
            "work_start": {
                "type": "string",
                "description": "Local work-window start (default 09:00).",
            },
            "work_end": {
                "type": "string",
                "description": "Local work-window end (default 17:00).",
            },
            "provider": {
                "type": "string",
                "enum": ["all", "google", "outlook", "local", "ics"],
                "description": (
                    "Which source (default all for reads; google/outlook when "
                    "connected, else local for create)."
                ),
            },
            "summary": {
                "type": "string",
                "description": (
                    "Event title for create/update, or the title to match on "
                    "delete when event_id is unknown."
                ),
            },
            "event_id": {
                "type": "string",
                "description": (
                    "Cached or provider event id for update/delete. Optional "
                    "for delete, prefer summary (and start) and the tool "
                    "resolves the id. Never ask the user to paste a Google id."
                ),
            },
            "keep": {
                "type": "integer",
                "description": (
                    "On delete-by-title: how many matching duplicates to keep "
                    "(1 = delete extras). Default 1 when several share title+time."
                ),
            },
            "all_day": {
                "type": "boolean",
                "description": "All-day event (create/update).",
            },
            "location": {"type": "string", "description": "Optional location."},
            "description": {"type": "string", "description": "Optional notes."},
            "calendar_id": {
                "type": "string",
                "description": "Optional calendar id override.",
            },
        },
        "required": ["action"],
    }

    def __init__(self, config: dict[str, Any]) -> None:
        self._config = config

    async def run(self, **kwargs: Any) -> ToolResult:
        raw_action = str(kwargs.get("action") or "").strip().lower()
        has_start = bool(str(kwargs.get("start") or "").strip())
        action = {
            "week": "range" if has_start else "list",
            "upcoming": "range" if has_start else "list",
            "availability": "free",
            "available": "free",
            "slots": "free",
        }.get(raw_action, raw_action)
        if (
            action in _READ_ACTIONS
            or action in AGENDA_WRITE_ACTIONS
            or action in {"open", "close"}
        ):
            pass
        else:
            return ToolResult(
                ok=False,
                output=(
                    "Unknown action. Use open, close, today, tomorrow, range, "
                    "list, free, busy, sync, create, update, or delete."
                ),
            )
        if action == "open":
            return await self._open()
        if action == "close":
            return await self._close()
        if action == "sync":
            return await self._sync(kwargs)
        if action in {"today", "tomorrow", "range", "list"}:
            return await self._list(action, kwargs)
        if action in {"free", "busy"}:
            return await self._free(action, kwargs)
        if action == "create":
            return await self._create(kwargs)
        if action == "update":
            return await self._update(kwargs)
        if action == "delete":
            return await self._delete(kwargs)
        return ToolResult(ok=False, output=f"Unknown action: {action}")

    async def _open(self) -> ToolResult:
        return ToolResult(
            ok=True,
            output="Opened the Arelis calendar.",
            data={"open": True},
        )

    async def _close(self) -> ToolResult:
        return ToolResult(
            ok=True,
            output="Closed the Arelis calendar.",
            data={"close": True},
        )

    async def _sync(self, kwargs: dict[str, Any]) -> ToolResult:
        provider = str(kwargs.get("provider") or "all").strip().lower()
        if provider == "ics":
            from arelis.briefing.ics_sync import sync_ics_from_url
            from arelis.guard.watch import EgressMutedError
            from arelis.tools.catalog import SITE_PAUSED

            try:
                summary = await sync_ics_from_url(self._config)
            except EgressMutedError:
                return ToolResult(
                    ok=False,
                    output=SITE_PAUSED,
                    data={"fail_class": "fail:http", "action": "sync"},
                )
            if summary.get("missing_secret"):
                return ToolResult(
                    ok=True,
                    output=str(summary.get("error") or "ICS URL not configured."),
                    data=summary,
                )
            if not summary.get("ok"):
                error = str(summary.get("error") or "unknown")
                if error == SITE_PAUSED:
                    return ToolResult(
                        ok=False,
                        output=SITE_PAUSED,
                        data={"fail_class": "fail:http", "action": "sync"},
                    )
                return ToolResult(
                    ok=False,
                    output=f"ICS sync failed: {error}",
                    data=summary,
                )
            path = summary.get("path") or resolve_calendar_path(self._config)
            return ToolResult(
                ok=True,
                output=(
                    f"ICS sync: wrote {summary.get('bytes', 0)} bytes to {path}.\n"
                    "Use agenda(action=today) to list events from the local file."
                ),
                data=summary,
            )
        providers: tuple[str, ...]
        if provider in {"google", "outlook"}:
            providers = (provider,)
        else:
            providers = ("google", "outlook")
        summary = await CalendarService(self._config).sync(providers=providers)
        lines = ["Calendar sync:"]
        for name, info in (summary.get("providers") or {}).items():
            if info.get("ok"):
                lines.append(f"- {name}: {info.get('count', 0)} events cached")
            else:
                lines.append(f"- {name}: FAIL, {info.get('error')}")
        for err in summary.get("errors") or []:
            if not any(err.startswith(f"{p}:") for p in (summary.get("providers") or {})):
                lines.append(f"- {err}")
        return ToolResult(
            ok=bool(summary.get("ok")),
            output="\n".join(lines),
            data=summary,
        )

    async def _list(self, action: str, kwargs: dict[str, Any]) -> ToolResult:
        now = _local_now()
        try:
            begin, finish = self._window(action, kwargs, now=now)
        except ValueError as exc:
            return ToolResult(ok=False, output=str(exc))

        provider = str(kwargs.get("provider") or "all").strip().lower()
        loaded = await self._load_window(begin, finish, provider, now)

        if loaded["use_cache"]:
            cached = loaded["cached"]
            events = [_cached_as_briefing(ev) for ev in cached]
            body = format_agenda_section(events, now=now)
            output = (
                f"{body}\n\nSource: {loaded['source']}\n"
                "Summarize these events for the user (time, title, place, "
                "one-line notes). Do not invent events. Do not quote "
                "Google/Outlook event ids."
            )
            return ToolResult(
                ok=True,
                output=output,
                data={
                    "action": action,
                    "start": begin.isoformat(),
                    "end": finish.isoformat(),
                    "count": len(cached),
                    "source": "cache",
                    "events": [ev.as_dict() for ev in cached],
                },
            )

        if loaded["missing"]:
            path = loaded["path"]
            if action == "today":
                sentence = (
                    "Nothing on your calendar today. "
                    "Connect a calendar in the calendar tile to see events."
                )
            elif action == "tomorrow":
                sentence = (
                    "Nothing on your calendar tomorrow. "
                    "Connect a calendar in the calendar tile to see events."
                )
            else:
                sentence = (
                    "Nothing on your calendar for that stretch. "
                    "Connect a calendar in the calendar tile to see events."
                )
            return ToolResult(
                ok=True,
                output=sentence,
                data={
                    "action": action,
                    "events": [],
                    "count": 0,
                    "source": str(path),
                    "missing": True,
                },
            )
        ics_events = loaded["ics"]
        path = loaded["path"]
        body = format_agenda_section(ics_events, now=now)
        return ToolResult(
            ok=True,
            output=(
                f"{body}\n\nSource: {path} (ICS fallback)\n"
                "Summarize these events for the user (time, title, place, "
                "one-line notes). Do not invent events. Do not quote event ids."
            ),
            data={
                "action": action,
                "start": begin.isoformat(),
                "end": finish.isoformat(),
                "count": len(ics_events),
                "source": str(path),
                "events": [
                    {
                        "summary": ev.summary,
                        "starts_at": ev.starts_at.isoformat(),
                        "all_day": ev.all_day,
                        "location": ev.location,
                        "description": ev.description,
                        "provider": "ics",
                    }
                    for ev in ics_events
                ],
            },
        )

    async def _load_window(
        self,
        begin: date,
        finish: date,
        provider: str,
        now: datetime,
    ) -> dict[str, Any]:
        """Same cache / ICS source as today/list. Does not invent events."""
        secrets = load_calendar_secrets()
        store = CalendarStore()
        try:
            # Soft sync when authorized so reads stay fresh without a separate call.
            if secrets.any_authorized() and provider != "ics":
                try:
                    await CalendarService(self._config, store=store).sync(
                        providers=(
                            (provider,)
                            if provider in {"google", "outlook"}
                            else ("google", "outlook")
                        ),
                    )
                except Exception as exc:
                    log.warning("Background agenda sync failed: %s", exc)

            cached = store.list_range(
                begin,
                finish,
                provider=None if provider in {"all", "ics"} else provider,
            )
        finally:
            store.close()

        if cached and provider != "ics":
            sources = sorted({ev.provider for ev in cached})
            return {
                "use_cache": True,
                "cached": cached,
                "ics": [],
                "path": "",
                "source": f"cache ({', '.join(sources)})",
                "missing": False,
            }
        path = resolve_calendar_path(self._config)
        if not path.is_file():
            return {
                "use_cache": False,
                "cached": [],
                "ics": [],
                "path": str(path),
                "source": str(path),
                "missing": True,
            }
        ics_events = load_agenda(path, now=now, start_day=begin, end_day=finish)
        return {
            "use_cache": False,
            "cached": [],
            "ics": ics_events,
            "path": str(path),
            "source": f"{path} (ICS fallback)",
            "missing": False,
        }

    async def _free(self, action: str, kwargs: dict[str, Any]) -> ToolResult:
        """Read-only find-time. One local day. Never writes."""
        now = _local_now()
        raw_day = (
            kwargs.get("date")
            or kwargs.get("day")
            or kwargs.get("start")
            or ""
        )
        try:
            day = _parse_free_day(raw_day, now=now)
            duration_min = _parse_duration_min(kwargs.get("duration_min"))
            work_h0, work_m0 = _parse_work_clock(
                kwargs.get("work_start"), default=_DEFAULT_WORK_START
            )
            work_h1, work_m1 = _parse_work_clock(
                kwargs.get("work_end"), default=_DEFAULT_WORK_END
            )
        except ValueError as exc:
            return ToolResult(ok=False, output=str(exc))
        if (work_h1, work_m1) <= (work_h0, work_m0):
            return ToolResult(
                ok=False,
                output="work_end must be after work_start on the same local day.",
            )

        provider = str(kwargs.get("provider") or "all").strip().lower()
        loaded = await self._load_window(day, day, provider, now)
        rows = _window_event_rows(loaded)
        tz = now.tzinfo
        work_start = datetime(day.year, day.month, day.day, work_h0, work_m0, tzinfo=tz)
        work_end = datetime(day.year, day.month, day.day, work_h1, work_m1, tzinfo=tz)
        busy = _busy_on_day(rows, day, tz)
        free = _free_slots(work_start, work_end, busy, duration_min)
        day_label = f"{day.strftime('%A')} {day.isoformat()}"
        work_label = f"{work_h0:02d}:{work_m0:02d}–{work_h1:02d}:{work_m1:02d}"
        lines = [f"Busy on {day_label} ({work_label} local):"]
        if busy:
            for block in busy:
                if block["all_day"]:
                    when = "all day"
                else:
                    when = (
                        f"{_format_clock(block['start'], tz)}–"
                        f"{_format_clock(block['end'], tz)}"
                    )
                lines.append(f"- {when}, {block['summary']}")
        else:
            lines.append("- (none)")
        lines.append("")
        if action == "free":
            if free:
                lines.append(f"Free slots ({duration_min} min):")
                for slot in free:
                    lines.append(
                        f"- {_format_clock(slot['start'], tz)}–"
                        f"{_format_clock(slot['end'], tz)}"
                    )
            else:
                lines.append(f"no open slot of {duration_min} min on {day_label}")
            lines.append("")
        lines.append(f"Source: {loaded['source']}")
        lines.append(
            "Cite these times. Do not invent a free slot that is not listed."
        )
        return ToolResult(
            ok=True,
            output="\n".join(lines),
            data={
                "action": action,
                "date": day.isoformat(),
                "day": day_label,
                "duration_min": duration_min,
                "work_start": f"{work_h0:02d}:{work_m0:02d}",
                "work_end": f"{work_h1:02d}:{work_m1:02d}",
                "busy": [
                    {
                        "summary": b["summary"],
                        "start": b["start"].isoformat(),
                        "end": b["end"].isoformat(),
                        "all_day": b["all_day"],
                    }
                    for b in busy
                ],
                "free": (
                    [
                        {
                            "start": s["start"].isoformat(),
                            "end": s["end"].isoformat(),
                        }
                        for s in free
                    ]
                    if action == "free"
                    else []
                ),
                "count_busy": len(busy),
                "count_free": len(free) if action == "free" else 0,
                "source": loaded["source"],
                "missing": bool(loaded["missing"]),
            },
        )

    async def _create(self, kwargs: dict[str, Any]) -> ToolResult:
        provider = str(kwargs.get("provider") or "").strip().lower()
        if provider and provider not in {"google", "outlook", "local"}:
            return ToolResult(
                ok=False,
                output="create requires provider=google, outlook, or local.",
            )
        summary = str(kwargs.get("summary") or "").strip()
        if not summary:
            return ToolResult(ok=False, output="create requires summary.")
        try:
            starts_at = _parse_dt(kwargs.get("start"), field="start")
        except ValueError as exc:
            return ToolResult(ok=False, output=str(exc))
        ends_at = None
        if kwargs.get("end"):
            try:
                ends_at = _parse_dt(kwargs.get("end"), field="end")
            except ValueError as exc:
                return ToolResult(ok=False, output=str(exc))
        all_day = bool(kwargs.get("all_day"))
        location = str(kwargs.get("location") or "").strip()
        description = str(kwargs.get("description") or "").strip()
        calendar_id = str(kwargs.get("calendar_id") or "").strip() or None

        # Idempotency: refuse a second POST for the same title+start (S11).
        # A different event on the same hour still creates; the result names it.
        overlap_note = ""
        overlap_rows: list[dict[str, str]] = []
        store = CalendarStore()
        try:
            day = starts_at.date()
            end_day = (ends_at or starts_at).date()
            cached = store.list_range(
                day, end_day, provider=provider or None
            )
            for hit in cached:
                if _same_event(summary, starts_at, hit):
                    where = _calendar_destination(
                        str(getattr(hit, "provider", "") or "")
                    )
                    return ToolResult(
                        ok=True,
                        output=(
                            f"Already on {where}: {hit.summary} at "
                            f"{hit.starts_at.isoformat()}, not creating a duplicate."
                        ),
                        data={
                            "event": hit.as_dict(),
                            "action": "create",
                            "duplicate": True,
                        },
                    )
            overlaps = find_overlaps(
                start=starts_at,
                end=ends_at,
                events=[hit.as_dict() for hit in cached],
                ignore_summary=summary,
            )
            overlap_note = overlap_line(overlaps)
            overlap_rows = [
                {
                    "summary": hit.summary,
                    "starts_at": hit.starts_at,
                    "ends_at": hit.ends_at,
                }
                for hit in overlaps
            ]
        finally:
            store.close()

        try:
            svc = CalendarService(self._config, client_factory=self._client)
            ev = await svc.create(
                summary=summary,
                starts_at=starts_at,
                ends_at=ends_at,
                all_day=all_day,
                location=location,
                description=description,
                provider=provider,
                calendar_id=calendar_id,
            )
        except Exception as exc:
            return ToolResult(ok=False, output=f"create failed: {exc}")
        landed = str(getattr(ev, "provider", "") or "")
        where = _calendar_destination(landed)
        clash = f" {overlap_note}" if overlap_note else ""
        # A named Google or Outlook create that could not sign in still
        # saves here. Say that. Never describe the local row as Google.
        if provider in {"google", "outlook"} and landed == "local":
            cloud = "Google" if provider == "google" else "Outlook"
            lead = f"{cloud} is not connected, so this is on {where}"
        else:
            lead = f"Added to {where}"
        return ToolResult(
            ok=True,
            output=(
                f"{lead}: {ev.summary} at {ev.starts_at.isoformat()}."
                f"{clash}"
            ),
            data={
                "event": ev.as_dict(),
                "action": "create",
                "overlaps": overlap_rows,
            },
        )

    async def _update(self, kwargs: dict[str, Any]) -> ToolResult:
        event_id = str(kwargs.get("event_id") or "").strip()
        if not event_id:
            return ToolResult(ok=False, output="update requires event_id.")
        provider, _raw_id = _split_id(event_id, kwargs.get("provider"))
        if provider not in {"google", "outlook", "local"}:
            return ToolResult(
                ok=False,
                output="Could not resolve provider; pass provider=google|outlook|local.",
            )
        starts_at = None
        ends_at = None
        if kwargs.get("start"):
            try:
                starts_at = _parse_dt(kwargs.get("start"), field="start")
            except ValueError as exc:
                return ToolResult(ok=False, output=str(exc))
        if kwargs.get("end"):
            try:
                ends_at = _parse_dt(kwargs.get("end"), field="end")
            except ValueError as exc:
                return ToolResult(ok=False, output=str(exc))
        try:
            svc = CalendarService(self._config, client_factory=self._client)
            ev = await svc.update(
                event_id,
                summary=str(kwargs["summary"]).strip()
                if kwargs.get("summary") is not None
                else None,
                starts_at=starts_at,
                ends_at=ends_at,
                all_day=bool(kwargs["all_day"]) if "all_day" in kwargs else None,
                location=str(kwargs.get("location")).strip()
                if kwargs.get("location") is not None
                else None,
                description=str(kwargs.get("description")).strip()
                if kwargs.get("description") is not None
                else None,
                provider=provider,
                calendar_id=str(kwargs.get("calendar_id") or "").strip() or None,
            )
        except Exception as exc:
            return ToolResult(ok=False, output=f"update failed: {exc}")
        where = _calendar_destination(
            str(getattr(ev, "provider", "") or provider)
        )
        return ToolResult(
            ok=True,
            output=f"Updated {ev.summary} on {where} (id={ev.id}).",
            data={"event": ev.as_dict(), "action": "update"},
        )

    async def _delete(self, kwargs: dict[str, Any]) -> ToolResult:
        event_id = str(kwargs.get("event_id") or "").strip()
        if not event_id:
            return await self._delete_resolved(kwargs)
        return await self._delete_one(
            event_id,
            provider_hint=kwargs.get("provider"),
            calendar_id=str(kwargs.get("calendar_id") or "").strip() or None,
        )

    async def _delete_resolved(self, kwargs: dict[str, Any]) -> ToolResult:
        """Delete by title/time. Never require the user to paste a Google id."""
        needle = str(
            kwargs.get("summary") or kwargs.get("query") or ""
        ).strip()
        keep_raw = kwargs.get("keep")
        try:
            keep = int(keep_raw) if keep_raw is not None and str(keep_raw) != "" else None
        except (TypeError, ValueError):
            keep = None
        matches = await self._find_events(kwargs)
        if needle:
            key = needle.casefold()
            matches = [
                ev
                for ev in matches
                if key in (ev.summary or "").casefold()
                or key in (ev.description or "").casefold()
            ]
        start_raw = str(kwargs.get("start") or "").strip()
        if start_raw:
            try:
                when = _parse_dt(start_raw, field="start")
                has_clock = bool(
                    re.search(r"T\d{2}:|\bat\s+\d", start_raw, re.I)
                ) or bool(when.hour or when.minute)
                if has_clock:
                    matches = [
                        ev
                        for ev in matches
                        if ev.starts_at.date() == when.date()
                        and ev.starts_at.hour == when.hour
                    ]
            except ValueError:
                pass
        if not matches:
            return ToolResult(
                ok=False,
                output=(
                    "[fail:agenda] No matching calendar events to delete. "
                    "Call agenda(action=list) and delete by title/time"
                    "do not ask the user for a Google event id."
                ),
                data={"action": "delete", "count": 0},
            )
        groups: dict[tuple[str, str], list] = {}
        for ev in matches:
            stamp = ev.starts_at.replace(second=0, microsecond=0).isoformat()
            groups.setdefault(((ev.summary or "").casefold(), stamp), []).append(ev)
        # Several copies of the same title+time → keep one unless keep=0.
        dup_groups = [rows for rows in groups.values() if len(rows) > 1]
        unique_slots = len(groups)
        if unique_slots > 1 and keep is None:
            lines = [
                "Several different events match. Say which time/title to "
                "delete (or 'the duplicates'). Do not ask for a Google id."
            ]
            for ev in matches:
                when = ev.starts_at.strftime("%a %I:%M %p").lstrip("0")
                lines.append(f"- {when}, {ev.summary} ({ev.provider})")
            return ToolResult(
                ok=False,
                output="\n".join(lines),
                data={
                    "action": "delete",
                    "ambiguous": True,
                    "events": [ev.as_dict() for ev in matches],
                },
            )
        to_delete: list = []
        if dup_groups and keep is None:
            keep = 1
        if keep is not None:
            for rows in groups.values():
                rows_sorted = sorted(rows, key=lambda e: e.id)
                to_delete.extend(rows_sorted[keep:])
        else:
            to_delete = list(matches)
        if not to_delete:
            return ToolResult(
                ok=True,
                output="Nothing extra to delete, already a single copy.",
                data={"action": "delete", "count": 0, "kept": len(matches)},
            )
        deleted: list[str] = []
        errors: list[str] = []
        for ev in to_delete:
            result = await self._delete_one(
                ev.id,
                provider_hint=ev.provider,
                calendar_id=ev.calendar_id or None,
            )
            if result.ok:
                deleted.append(ev.id)
            else:
                errors.append(result.output)
        if not deleted:
            return ToolResult(
                ok=False,
                output="; ".join(errors) or "delete failed",
                data={"action": "delete", "count": 0},
            )
        titles = ", ".join(sorted({ev.summary for ev in to_delete if ev.summary}))
        extra = f" Errors: {'; '.join(errors)}" if errors else ""
        return ToolResult(
            ok=True,
            output=(
                f"Deleted {len(deleted)} event(s) on calendar ({titles})."
                f"{extra}"
            ),
            data={
                "action": "delete",
                "count": len(deleted),
                "event_ids": deleted,
            },
        )

    async def _find_events(self, kwargs: dict[str, Any]) -> list:
        now = _local_now()
        provider = str(kwargs.get("provider") or "all").strip().lower()
        start_raw = str(kwargs.get("start") or "").strip()
        if start_raw:
            try:
                when = _parse_dt(start_raw, field="start")
                begin, finish = when.date(), when.date()
            except ValueError:
                begin, finish = now.date(), now.date() + timedelta(days=14)
        else:
            begin, finish = now.date(), now.date() + timedelta(days=14)
        secrets = load_calendar_secrets()
        store = CalendarStore()
        try:
            if secrets.any_authorized() and provider != "ics":
                try:
                    await CalendarService(self._config, store=store).sync(
                        providers=(
                            (provider,)
                            if provider in {"google", "outlook"}
                            else ("google", "outlook")
                        ),
                    )
                except Exception as exc:
                    log.warning("Background agenda sync failed: %s", exc)
            return store.list_range(
                begin,
                finish,
                provider=None if provider in {"all", "ics"} else provider,
            )
        finally:
            store.close()

    async def _delete_one(
        self,
        event_id: str,
        *,
        provider_hint: Any = None,
        calendar_id: str | None = None,
    ) -> ToolResult:
        provider, raw_id = _split_id(event_id, provider_hint)
        if provider not in {"google", "outlook", "local"}:
            return ToolResult(
                ok=False,
                output="Could not resolve provider; pass provider=google|outlook|local.",
            )
        try:
            svc = CalendarService(self._config, client_factory=self._client)
            await svc.delete(
                event_id, provider=provider, calendar_id=calendar_id
            )
        except Exception as exc:
            return ToolResult(ok=False, output=f"delete failed: {exc}")
        return ToolResult(
            ok=True,
            output=f"Deleted on {provider}: {raw_id}",
            data={"action": "delete", "event_id": event_id, "provider": provider},
        )

    def _client(self, provider: str):
        return CalendarService(self._config).client(provider)

    def _window(
        self,
        action: str,
        kwargs: dict[str, Any],
        *,
        now: datetime,
    ) -> tuple[date, date]:
        today = now.date()
        if action == "today" and not kwargs.get("start"):
            return today, today
        if action == "list" and not kwargs.get("start") and not kwargs.get("end"):
            return today, today + timedelta(days=7)
        if action == "tomorrow":
            day = today + timedelta(days=1)
            return day, day
        if action in {"range", "list"}:
            if action == "range" and not kwargs.get("start"):
                raise ValueError("action=range requires start=YYYY-MM-DD.")
            start = _parse_iso_date(
                kwargs.get("start") or today.isoformat(), field="start"
            )
            end = _parse_iso_date(
                kwargs.get("end") or kwargs.get("start") or today.isoformat(),
                field="end",
            )
            if end < start:
                start, end = end, start
            span = (end - start).days + 1
            if span > _MAX_RANGE_DAYS:
                raise ValueError(
                    f"Range too long ({span} days). Cap is {_MAX_RANGE_DAYS} days."
                )
            return start, end
        return today, today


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
        tzinfo=_local_now().tzinfo,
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
        now = _local_now()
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
            return datetime(d.year, d.month, d.day, tzinfo=_local_now().tzinfo)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_local_now().tzinfo)
        return dt
    except ValueError:
        parsed = _parse_natural_dt(text)
        if parsed is not None:
            return parsed
        raise ValueError(f"Invalid {field} {text!r}; use ISO date/datetime.") from None


def _same_event(a_summary: str, a_start: datetime, b: Any, *, skew_s: float = 60.0) -> bool:
    """True when cache row matches title + start within skew (idempotency)."""
    return same_event_slot(a_summary, a_start, b, skew_s=skew_s)
