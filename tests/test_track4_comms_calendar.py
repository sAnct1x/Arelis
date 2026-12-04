"""Tests for Track 4.4 comms and calendar hardening."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from arelis.calendar.models import CachedEvent
from arelis.calendar.secrets import CalendarSecrets
from arelis.calendar.store import CalendarStore
from arelis.contacts import add_contact, load_contacts
from arelis.mail import MailAccount
from arelis.memory import MemoryStore
from arelis.tools.agenda import AgendaTool
from arelis.tools.base import ToolResult
from arelis.tools.contacts_tool import ContactsTool
from arelis.tools.email_send import SendEmailTool
from arelis.tools.goals import GoalsTool
from arelis.tools.inbox import InboxTool
from arelis.tools.policy import action_is_write, evaluate_confirm, set_confirm_mode
from arelis.tools.schedule_jobs import ScheduleTool
from arelis.tools.tasks import TasksTool
from arelis.workspace import RootEntry, WorkspaceRoots


@pytest.mark.asyncio
async def test_contacts_search_substring_and_miss_hints(tmp_path: Path) -> None:
    book_path = tmp_path / "contacts.yaml"
    add_contact(
        key="wife",
        name="Elena Vance",
        phone="+15551234567",
        email="elena@example.com",
        title="My Wife",
        path=book_path,
    )
    add_contact(
        key="elena_work",
        name="Elena Studio",
        phone="+15559876543",
        email="studio@example.com",
        path=book_path,
    )
    tool = ContactsTool(path=book_path)

    # action="search" + query= resolves single match by substring
    single = await tool.run(action="search", query="vance")
    assert single.ok, single.output
    assert single.data["id"] == "wife"

    # Substring matching multiple contacts returns matches list
    multi = await tool.run(action="find", query="elena")
    assert multi.ok, multi.output
    assert len(multi.data["matches"]) == 2

    # Miss includes available contact ids
    miss = await tool.run(action="get", who="nobody")
    assert not miss.ok
    assert "Available:" in miss.output
    assert "wife" in miss.output


@pytest.mark.asyncio
async def test_send_email_contact_lookup_and_aliases(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    doc = project / "notes.md"
    doc.write_text("hello", encoding="utf-8")
    ws = WorkspaceRoots([RootEntry(name="project", path=project.resolve())])

    account = MailAccount(address="me@example.com", password="secret")
    mailer = AsyncMock()
    mailer.send_async = AsyncMock(return_value="<msg-1>")

    book_path = tmp_path / "mail_contacts.yaml"
    add_contact(
        key="wife",
        name="Elena",
        phone="+15551234567",
        email="elena@example.com",
        path=book_path,
    )
    add_contact(
        key="noemail",
        name="Sam",
        phone="+15550001111",
        email="",
        path=book_path,
    )
    contacts = load_contacts(book_path)

    tool = SendEmailTool(account, mailer, workspace=ws, contacts_loader=lambda: contacts)

    sent = await tool.run(
        to="wife",
        subject="Notes",
        text="Attached is the file.",
        attachments=["notes.md"],
    )
    assert sent.ok, sent.output
    assert sent.data["to"] == "elena@example.com"
    assert mailer.send_async.await_args.kwargs["to"] == "elena@example.com"

    no_addr = await tool.run(to="noemail", subject="Hi", text="Ping")
    assert not no_addr.ok
    assert "no email address saved" in no_addr.output.lower()


@pytest.mark.asyncio
async def test_inbox_read_aliases_and_policy_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    tool = InboxTool(MailAccount(address="me@example.com", password="secret"))

    def fake_sync(action: str, kwargs: dict[str, Any]) -> ToolResult:
        seen.append((action, dict(kwargs)))
        return ToolResult(ok=True, output="ok")

    monkeypatch.setattr(tool, "_run_sync", fake_sync)

    assert (await tool.run(action="unread")).ok
    assert seen[-1][0] == "list"
    assert seen[-1][1].get("unread") is True

    assert (await tool.run(action="find", query="invoice")).ok
    assert seen[-1][0] == "search"

    assert (await tool.run(action="labels")).ok
    assert seen[-1][0] == "folders"

    assert (await tool.run(action="open", id="12")).ok
    assert seen[-1][0] == "read"

    # Mutating actions still gated by policy.py
    previous = set_confirm_mode("card")
    try:
        assert action_is_write("inbox", {"action": "trash"}) is True
        assert evaluate_confirm("inbox", {"action": "trash"}, risk="read") is True
    finally:
        set_confirm_mode(previous or "card")


@pytest.mark.asyncio
async def test_agenda_schedule_tasks_and_goals_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "cal.db"
    store = CalendarStore(db)
    now = datetime.now().astimezone()
    store.put(
        CachedEvent(
            id="local:demo",
            provider="local",
            calendar_id="local",
            summary="Sync Call",
            starts_at=now + timedelta(hours=2),
            ends_at=now + timedelta(hours=3),
            all_day=False,
            raw_id="demo",
        )
    )
    store.close()
    monkeypatch.setattr(
        "arelis.tools.agenda.load_calendar_secrets",
        lambda: CalendarSecrets(google=None, outlook=None),
    )
    monkeypatch.setattr("arelis.tools.agenda.CalendarStore", lambda: CalendarStore(db))

    agenda = AgendaTool(
        {"tools": {"briefing": {"calendar_path": str(tmp_path / "absent.ics")}}}
    )
    r_up = await agenda.run(action="upcoming")
    assert r_up.ok, r_up.output
    assert "Sync Call" in r_up.output

    r_free = await agenda.run(action="availability")
    assert r_free.ok, r_free.output

    monkeypatch.setattr("arelis.tools.schedule_jobs.load_jobs", lambda: [])
    sched = ScheduleTool()
    r_sched = await sched.run(action="show")
    assert r_sched.ok, r_sched.output
    r_bad_sched = await sched.run(action="bogus")
    assert not r_bad_sched.ok
    assert "update" in r_bad_sched.output

    mem = MemoryStore(tmp_path / "mem.db")
    try:
        tasks = TasksTool(mem)
        assert (await tasks.run(action="add", text="Buy solder")).ok
        r_tasks = await tasks.run(action="show")
        assert r_tasks.ok and "Buy solder" in r_tasks.output

        goals = GoalsTool(mem)
        assert (await goals.run(action="add", name="Finish audit")).ok
        r_goals = await goals.run(action="ls")
        assert r_goals.ok and "Finish audit" in r_goals.output
    finally:
        mem.close()
