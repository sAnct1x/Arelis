"""Agenda tool, local cache + Google/Outlook APIs (ICS fallback).

Read actions are free. create/update/delete require Allow and never batch.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from arelis.calendar.secrets import load_calendar_secrets
from arelis.calendar.service import CalendarService
from arelis.calendar.store import CalendarStore
from arelis.tools.agenda_actions import (
    compute_window,
    create_agenda,
    delete_one_agenda,
    delete_resolved_agenda,
    find_agenda_events,
    free_agenda,
    list_agenda,
    load_agenda_window,
    sync_agenda,
    update_agenda,
)
from arelis.tools.agenda_parse import (
    _DAY_INDEX,
    _DEFAULT_DURATION_MIN,
    _DEFAULT_WORK_END,
    _DEFAULT_WORK_START,
    _ISO_SPACE_DT,
    _MAX_RANGE_DAYS,
    _MONTHS,
    _NAMED_DT,
    _RELATIVE_DT,
    _WEEKDAYS,
    _WORK_CLOCK,
    _aware_local,
    _busy_on_day,
    _cached_as_briefing,
    _calendar_destination,
    _format_clock,
    _free_slots,
    _from_parts,
    _hour_24,
    _local_date,
    _merge_intervals,
    _parse_dt,
    _parse_duration_min,
    _parse_free_day,
    _parse_iso_date,
    _parse_natural_dt,
    _parse_work_clock,
    _same_event,
    _spans_local_day,
    _split_id,
    _window_event_rows,
)
from arelis.tools.base import ToolResult

log = logging.getLogger(__name__)

AGENDA_WRITE_ACTIONS = frozenset({"create", "update", "delete"})
_READ_ACTIONS = frozenset(
    {"today", "tomorrow", "range", "list", "sync", "free", "busy"}
)


def _local_now() -> datetime:
    return datetime.now().astimezone()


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
        return await sync_agenda(self, kwargs)

    async def _list(self, action: str, kwargs: dict[str, Any]) -> ToolResult:
        return await list_agenda(self, action, kwargs)

    async def _load_window(
        self,
        begin: date,
        finish: date,
        provider: str,
        now: datetime,
    ) -> dict[str, Any]:
        return await load_agenda_window(self, begin, finish, provider, now)

    async def _free(self, action: str, kwargs: dict[str, Any]) -> ToolResult:
        return await free_agenda(self, action, kwargs)

    async def _create(self, kwargs: dict[str, Any]) -> ToolResult:
        return await create_agenda(self, kwargs)

    async def _update(self, kwargs: dict[str, Any]) -> ToolResult:
        return await update_agenda(self, kwargs)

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
        return await delete_resolved_agenda(self, kwargs)

    async def _find_events(self, kwargs: dict[str, Any]) -> list:
        return await find_agenda_events(self, kwargs)

    async def _delete_one(
        self,
        event_id: str,
        *,
        provider_hint: Any = None,
        calendar_id: str | None = None,
    ) -> ToolResult:
        return await delete_one_agenda(
            self,
            event_id,
            provider_hint=provider_hint,
            calendar_id=calendar_id,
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
        return compute_window(action, kwargs, now=now)


__all__ = [
    "AGENDA_WRITE_ACTIONS",
    "_DAY_INDEX",
    "_DEFAULT_DURATION_MIN",
    "_DEFAULT_WORK_END",
    "_DEFAULT_WORK_START",
    "_ISO_SPACE_DT",
    "_MAX_RANGE_DAYS",
    "_MONTHS",
    "_NAMED_DT",
    "_READ_ACTIONS",
    "_RELATIVE_DT",
    "_WEEKDAYS",
    "_WORK_CLOCK",
    "AgendaTool",
    "CalendarService",
    "CalendarStore",
    "_aware_local",
    "_busy_on_day",
    "_cached_as_briefing",
    "_calendar_destination",
    "_format_clock",
    "_free_slots",
    "_from_parts",
    "_hour_24",
    "_local_date",
    "_local_now",
    "_merge_intervals",
    "_parse_dt",
    "_parse_duration_min",
    "_parse_free_day",
    "_parse_iso_date",
    "_parse_natural_dt",
    "_parse_work_clock",
    "_same_event",
    "_spans_local_day",
    "_split_id",
    "_window_event_rows",
    "load_calendar_secrets",
]
