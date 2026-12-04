"""One short system line: place, role, and readiness snippets.

Assembled each turn and injected by the agent loop. Each field fails soft so a
missing store, secrets file, or location resolver never blanks the rest.

The clock deliberately lives in ``now_line`` in the agent loop instead of here.
See the note in ``world_state_prompt_line``.
"""

from __future__ import annotations

import logging
from typing import Any

from arelis.location.privacy import prompt_detail

log = logging.getLogger(__name__)


def world_state_prompt_line(
    config: dict[str, Any] | None,
    *,
    role: str,
    model: str,
    workspace: Any = None,
    store: Any = None,
) -> str:
    """Assemble one short world-state system line, or empty on total failure."""
    config = config or {}
    parts: list[str] = []

    # No clock here. now_line() in the agent loop owns it, and is appended last
    # of the system messages on purpose: it is the only line that changes on its
    # own, so anything carrying a minute-resolution stamp ahead of it re-prefills
    # every block behind it on the next rollover. This line used to lead with the
    # same strftime and quietly undid that.

    try:
        place = _place_part(config)
        if place:
            parts.append(place)
    except Exception as exc:
        log.debug("world_state place skipped: %s", exc)

    try:
        role_text = " ".join(str(role or "").split()) or "default"
        model_text = " ".join(str(model or "").split()) or "unknown"
        parts.append(f"role {role_text} ({model_text})")
    except Exception as exc:
        log.debug("world_state role skipped: %s", exc)

    open_tasks: list[dict[str, Any]] | None = None
    active_goals: list[dict[str, Any]] | None = None
    if store is not None:
        list_tasks = getattr(store, "list_tasks", None)
        if callable(list_tasks):
            try:
                open_tasks = list(list_tasks(status="open", limit=500) or [])
            except Exception as exc:
                log.debug("world_state tasks skipped: %s", exc)
        list_goals = getattr(store, "list_goals", None)
        if callable(list_goals):
            try:
                active_goals = list(list_goals(status="active", limit=500) or [])
            except Exception as exc:
                log.debug("world_state goals skipped: %s", exc)

    tasks = _open_tasks_part(store, rows=open_tasks)
    if tasks:
        parts.append(tasks)

    goals = _active_goals_part(store, rows=active_goals)
    if goals:
        parts.append(goals)

    try:
        attention = _attention_count_part(
            store,
            config,
            open_tasks=open_tasks,
            active_goals=active_goals,
        )
        if attention:
            parts.append(attention)
    except Exception as exc:
        log.debug("world_state attention skipped: %s", exc)

    try:
        cal = _calendar_part()
        if cal:
            parts.append(cal)
    except Exception as exc:
        log.debug("world_state calendar skipped: %s", exc)

    try:
        mail = _mail_part()
        if mail:
            parts.append(mail)
    except Exception as exc:
        log.debug("world_state mail skipped: %s", exc)

    try:
        sms = _sms_part()
        if sms:
            parts.append(sms)
    except Exception as exc:
        log.debug("world_state sms skipped: %s", exc)

    try:
        image = _image_part(config)
        if image:
            parts.append(image)
    except Exception as exc:
        log.debug("world_state image skipped: %s", exc)

    try:
        confirms = _pending_confirms_part(config)
        if confirms:
            parts.append(confirms)
    except Exception as exc:
        log.debug("world_state pending confirms skipped: %s", exc)

    if not parts:
        return ""
    return "World state: " + "; ".join(parts) + "."


def _place_part(config: dict[str, Any]) -> str:
    loc = config.get("_location")
    if loc is None:
        return ""
    snap = loc
    snapshot = getattr(loc, "snapshot", None)
    if callable(snapshot):
        snap = snapshot()
    known = getattr(snap, "known", None)
    if callable(known) and not known():
        return ""
    place_fn = getattr(snap, "place", None)
    if not callable(place_fn):
        return ""
    detail = prompt_detail(config)
    if detail == "off":
        return ""
    if detail == "city":
        parts = (str(getattr(snap, n, "") or "") for n in ("city", "region", "country"))
        place = ", ".join(p for p in parts if p)
    else:
        place = str(place_fn() or "")
    place = " ".join(place.split())
    if not place:
        return ""
    return f"place {place}"


_UNSET: Any = object()


def _open_tasks_part(store: Any, *, rows: Any = _UNSET) -> str:
    if rows is _UNSET:
        if store is None:
            return ""
        list_tasks = getattr(store, "list_tasks", None)
        if not callable(list_tasks):
            return ""
        rows = list_tasks(status="open", limit=500)
    elif rows is None:
        return ""
    count = len(rows or [])
    return f"open tasks {count}"


def _active_goals_part(store: Any, *, rows: Any = _UNSET) -> str:
    if rows is _UNSET:
        if store is None:
            return ""
        list_goals = getattr(store, "list_goals", None)
        if not callable(list_goals):
            return ""
        rows = list_goals(status="active", limit=500)
    elif rows is None:
        return ""
    count = len(rows or [])
    return f"active goals {count}"


def _attention_count_part(
    store: Any,
    config: dict[str, Any],
    *,
    open_tasks: Any = _UNSET,
    active_goals: Any = _UNSET,
) -> str:
    """Count attention over the same rules the emailed briefing applies.

    Events and mail used to be passed in empty here, which quietly made
    ``inbox_rules`` a setting that only worked in an email nobody reads until
    7am. Both are now honoured, but only from what is already on this machine:
    the calendar cache the notify poller reads, and the headers the mail poller
    last fetched. Nothing on this path opens a socket, it runs on every turn,
    and an IMAP round trip between a question and its answer is not a price
    worth paying for one number.
    """
    if store is None:
        return ""
    briefing_cfg = ((config.get("tools") or {}).get("briefing") or {})
    attention_cfg = briefing_cfg.get("attention") or {}
    if not bool(attention_cfg.get("enabled", True)):
        return ""
    from datetime import datetime

    from arelis.briefing.attention import collect_attention, snapshot_file_rules
    from arelis.config import PROJECT_ROOT
    from arelis.notify.sources import cached_unread_mail, load_today_events

    if open_tasks is _UNSET:
        list_tasks = getattr(store, "list_tasks", None)
        tasks = list_tasks(status="open", limit=200) if callable(list_tasks) else []
    else:
        tasks = list(open_tasks or [])[:200]
    if active_goals is _UNSET:
        list_goals = getattr(store, "list_goals", None)
        goals = list_goals(status="active", limit=200) if callable(list_goals) else []
    else:
        goals = list(active_goals or [])[:200]
    now = datetime.now().astimezone()
    file_rules = list(attention_cfg.get("file_rules") or [])
    snaps = snapshot_file_rules(file_rules, project_root=PROJECT_ROOT, now=now)
    try:
        events = load_today_events(config)
    except Exception as exc:
        log.debug("world_state agenda unread: %s", exc)
        events = []
    items = collect_attention(
        now=now,
        tasks=tasks,
        goals=goals,
        events=events,
        mail=cached_unread_mail(),
        inbox_rules=list(attention_cfg.get("inbox_rules") or []),
        file_rules=file_rules,
        file_snapshots=snaps,
        overdue_grace_days=int(attention_cfg.get("overdue_grace_days") or 0),
        due_soon_days=int(attention_cfg.get("due_soon_days") or 2),
        soon_hours=int(attention_cfg.get("soon_hours") or 24),
        stale_task_days=int(attention_cfg.get("stale_task_days") or 7),
        limit=int(attention_cfg.get("limit") or 12),
    )
    if not items:
        return ""
    return f"attention {len(items)}"


def _calendar_part() -> str:
    from arelis.calendar.secrets import load_calendar_secrets

    secrets = load_calendar_secrets()
    google = secrets.google
    outlook = secrets.outlook
    if google is not None and google.authorized:
        return "calendar Google authorized"
    if outlook is not None and outlook.authorized:
        return "calendar Outlook authorized"
    return ""


def _mail_part() -> str:
    from arelis.mail import load_account

    account = load_account()
    if account is not None:
        return "mail configured"
    return ""


def _sms_part() -> str:
    from arelis.sms_android import load_sms_account

    account = load_sms_account()
    if account is not None:
        return "SMS companion configured"
    return ""


def _image_part(config: dict[str, Any]) -> str:
    """Only spoken when a picture cannot be made, so she offers instead of failing.

    Read from the readiness probe's last answer rather than probed here: this
    line is assembled on every turn, and ComfyUI's own health check is a socket
    the hot path has no business opening. Absent key means nobody has looked
    (CLI, jobs), which is not the same as unavailable, so it stays quiet.
    """
    state = config.get("_image_ready")
    if state is None or bool(state):
        return ""
    return "image generation needs ComfyUI running"


def _pending_confirms_part(config: dict[str, Any]) -> str:
    from arelis.presence.pending_confirms import (
        PendingConfirmStore,
        pending_confirms_path,
    )

    items = PendingConfirmStore(pending_confirms_path(config)).list()
    count = len(items or [])
    if count <= 0:
        return ""
    return f"pending confirms {count}"
