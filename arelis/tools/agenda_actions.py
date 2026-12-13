"""Action handlers for AgendaTool (read, sync, free/busy, create, update, delete)."""

from __future__ import annotations

import logging
import re
import sys
from datetime import date, datetime, timedelta
from typing import Any

from arelis.briefing.calendar import format_agenda_section, load_agenda, resolve_calendar_path
from arelis.core.reliance.conflicts import find_overlaps, overlap_line
from arelis.tools.agenda_parse import (
    _DEFAULT_WORK_END,
    _DEFAULT_WORK_START,
    _MAX_RANGE_DAYS,
    _busy_on_day,
    _cached_as_briefing,
    _calendar_destination,
    _format_clock,
    _free_slots,
    _parse_dt,
    _parse_duration_min,
    _parse_free_day,
    _parse_iso_date,
    _parse_work_clock,
    _same_event,
    _split_id,
    _window_event_rows,
)
from arelis.tools.base import ToolResult

log = logging.getLogger(__name__)


def _mod() -> Any:
    """Resolve arelis.tools.agenda dynamically so monkeypatches on it take effect."""
    return sys.modules["arelis.tools.agenda"]


async def sync_agenda(tool: Any, kwargs: dict[str, Any]) -> ToolResult:
    provider = str(kwargs.get("provider") or "all").strip().lower()
    if provider == "ics":
        from arelis.briefing.ics_sync import sync_ics_from_url
        from arelis.guard.watch import EgressMutedError
        from arelis.tools.catalog import SITE_PAUSED

        try:
            summary = await sync_ics_from_url(tool._config)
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
        path = summary.get("path") or resolve_calendar_path(tool._config)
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
    summary = await _mod().CalendarService(tool._config).sync(providers=providers)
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


def compute_window(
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


async def load_agenda_window(
    tool: Any,
    begin: date,
    finish: date,
    provider: str,
    now: datetime,
) -> dict[str, Any]:
    """Same cache / ICS source as today/list. Does not invent events."""
    mod = _mod()
    secrets = mod.load_calendar_secrets()
    store = mod.CalendarStore()
    try:
        # Soft sync when authorized so reads stay fresh without a separate call.
        if secrets.any_authorized() and provider != "ics":
            try:
                await mod.CalendarService(tool._config, store=store).sync(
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
    path = resolve_calendar_path(tool._config)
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


async def list_agenda(tool: Any, action: str, kwargs: dict[str, Any]) -> ToolResult:
    now = _mod()._local_now()
    try:
        begin, finish = tool._window(action, kwargs, now=now)
    except ValueError as exc:
        return ToolResult(ok=False, output=str(exc))

    provider = str(kwargs.get("provider") or "all").strip().lower()
    loaded = await tool._load_window(begin, finish, provider, now)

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


async def free_agenda(tool: Any, action: str, kwargs: dict[str, Any]) -> ToolResult:
    """Read-only find-time. One local day. Never writes."""
    now = _mod()._local_now()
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
    loaded = await tool._load_window(day, day, provider, now)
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


async def create_agenda(tool: Any, kwargs: dict[str, Any]) -> ToolResult:
    mod = _mod()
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
    store = mod.CalendarStore()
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
        svc = mod.CalendarService(tool._config, client_factory=tool._client)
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


async def update_agenda(tool: Any, kwargs: dict[str, Any]) -> ToolResult:
    mod = _mod()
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
        svc = mod.CalendarService(tool._config, client_factory=tool._client)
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


async def delete_resolved_agenda(tool: Any, kwargs: dict[str, Any]) -> ToolResult:
    """Delete by title/time. Never require the user to paste a Google id."""
    needle = str(
        kwargs.get("summary") or kwargs.get("query") or ""
    ).strip()
    keep_raw = kwargs.get("keep")
    try:
        keep = int(keep_raw) if keep_raw is not None and str(keep_raw) != "" else None
    except (TypeError, ValueError):
        keep = None
    matches = await tool._find_events(kwargs)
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
        result = await tool._delete_one(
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


async def find_agenda_events(tool: Any, kwargs: dict[str, Any]) -> list:
    mod = _mod()
    now = mod._local_now()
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
    secrets = mod.load_calendar_secrets()
    store = mod.CalendarStore()
    try:
        if secrets.any_authorized() and provider != "ics":
            try:
                await mod.CalendarService(tool._config, store=store).sync(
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


async def delete_one_agenda(
    tool: Any,
    event_id: str,
    *,
    provider_hint: Any = None,
    calendar_id: str | None = None,
) -> ToolResult:
    mod = _mod()
    provider, raw_id = _split_id(event_id, provider_hint)
    if provider not in {"google", "outlook", "local"}:
        return ToolResult(
            ok=False,
            output="Could not resolve provider; pass provider=google|outlook|local.",
        )
    try:
        svc = mod.CalendarService(tool._config, client_factory=tool._client)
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
