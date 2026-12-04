"""Tests for Track 2 core tool expansions and hardening (notes, remind, units, python, clipboard)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from arelis.desk import DeskStore
from arelis.reminders import MAX_DELAY_DAYS, ReminderStore, parse_local_datetime
from arelis.tools.clipboard import ClipboardTool
from arelis.tools.notes import NotesTool
from arelis.tools.policy import DELETE_ACTIONS, action_is_write
from arelis.tools.python_exec import PythonTool, _strip_code_fences
from arelis.tools.remind import RemindTool
from arelis.tools.units import UnitsTool
from arelis.workspace import RootEntry, WorkspaceRoots


def _notes_setup(
    tmp_path: Path, *, read_only: bool = False
) -> tuple[NotesTool, Path, DeskStore]:
    project = tmp_path / "project"
    project.mkdir()
    workspace = WorkspaceRoots(
        [RootEntry(name="project", path=project.resolve(), read_only=read_only)]
    )
    store = DeskStore(path=tmp_path / "desk.json")
    return NotesTool(workspace, store=store), project, store


@pytest.mark.asyncio
async def test_notes_append_update_delete_and_policy(tmp_path: Path) -> None:
    tool, project, store = _notes_setup(tmp_path)

    # Action inference for add (text present, no id/path)
    added = await tool.run(title="Packing List", text="Tent and stove")
    assert added.ok, added.output
    note_id = added.data["id"]
    note_path = Path(added.data["abs_path"])
    assert note_path.is_file()

    # Append preserves heading & Kept footer
    appended = await tool.run(
        action="append", id=note_id, text="Sleeping bag"
    )
    assert appended.ok, appended.output
    body_after_append = note_path.read_text(encoding="utf-8")
    assert body_after_append.startswith("# Packing List\n")
    assert "Tent and stove" in body_after_append
    assert "Sleeping bag" in body_after_append
    assert body_after_append.strip().endswith(".")
    assert "Kept " in body_after_append
    assert body_after_append.index("Sleeping bag") < body_after_append.index("Kept ")

    # Title-based fallback resolution on read (and update)
    by_title = await tool.run(id="packing list")
    assert by_title.ok, by_title.output
    assert "Sleeping bag" in by_title.output

    # Update replaces body + optional title and preserves Kept footer
    updated = await tool.run(
        action="update",
        id="packing list",
        title="Camp Gear",
        text="Hammock and tarp",
    )
    assert updated.ok, updated.output
    body_after_update = note_path.read_text(encoding="utf-8")
    assert body_after_update.startswith("# Camp Gear\n")
    assert "Hammock and tarp" in body_after_update
    assert "Sleeping bag" not in body_after_update
    assert "Kept " in body_after_update

    # Miss hint lists available note stems
    missed = await tool.run(action="read", id="does-not-exist")
    assert not missed.ok
    assert "Available notes:" in missed.output
    assert note_id in missed.output

    # Escape attempts refused for append/update/delete too
    secret = project / "secret.md"
    secret.write_text("top secret", encoding="utf-8")
    for act in ("append", "update", "delete"):
        esc = await tool.run(action=act, path="../secret.md", text="x")
        assert not esc.ok
        assert secret.read_text(encoding="utf-8") == "top secret"

    # Delete unlinks file and drops from DeskStore
    assert any(item.abs_path == str(note_path) for item in store.list_for())
    deleted = await tool.run(action="delete", id=note_id)
    assert deleted.ok, deleted.output
    assert not note_path.exists()
    assert not any(item.abs_path == str(note_path) for item in store.list_for())

    # Policy gates add/append/update/delete as writes and delete in DELETE_ACTIONS
    for act in ("add", "append", "update", "delete"):
        assert action_is_write("notes", {"action": act}) is True
    assert action_is_write("notes", {"action": "list"}) is False
    assert "delete" in DELETE_ACTIONS["notes"]


@pytest.mark.asyncio
async def test_notes_refuse_edit_on_read_only_root(tmp_path: Path) -> None:
    tool, project, _store = _notes_setup(tmp_path)
    added = await tool.run(action="add", title="Locked", text="Original text")
    assert added.ok
    ro_workspace = WorkspaceRoots(
        [RootEntry(name="project", path=project.resolve(), read_only=True)]
    )
    ro_tool = NotesTool(ro_workspace)
    for act in ("append", "update", "delete"):
        res = await ro_tool.run(action=act, id=added.data["id"], text="hacked")
        assert not res.ok
        assert "read-only" in res.output.lower()


@pytest.mark.asyncio
async def test_remind_snooze_update_natural_clock_and_policy(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "reminders.json")
    tool = RemindTool(store)

    # Natural clock time parsing
    fixed_now = datetime(2026, 12, 4, 14, 0, 0).astimezone()
    assert parse_local_datetime("15:30", now=fixed_now) == datetime(
        2026, 12, 4, 15, 30, 0
    ).astimezone()
    assert parse_local_datetime("9:15am", now=fixed_now) == datetime(
        2026, 12, 5, 9, 15, 0
    ).astimezone()
    assert parse_local_datetime("tomorrow 9am", now=fixed_now) == datetime(
        2026, 12, 5, 9, 0, 0
    ).astimezone()
    # Explicit past date must still remain in the past (not roll forward)
    assert parse_local_datetime("2020-01-01 09:00", now=fixed_now).year == 2020

    # Create with "tomorrow 9am"
    created = await tool.run(action="at", when="tomorrow 9am", message="Standup")
    assert created.ok, created.output
    rid = created.data["id"]

    # Snooze shifts due forward and enforces 7-day cap
    before_due = store.get(rid).due_at()
    snoozed = await tool.run(action="snooze", id=rid, minutes=30)
    assert snoozed.ok, snoozed.output
    after_due = store.get(rid).due_at()
    assert int((after_due - before_due).total_seconds()) == 1800

    too_far = await tool.run(
        action="snooze", id=rid, hours=MAX_DELAY_DAYS * 24 + 1
    )
    assert not too_far.ok
    assert "7 days" in too_far.output.lower()

    # Update changes message and time in place
    new_time = (datetime.now().astimezone() + timedelta(hours=3)).strftime(
        "%Y-%m-%d %H:%M"
    )
    updated = await tool.run(
        action="update", id=rid, message="Updated Standup", when=new_time
    )
    assert updated.ok, updated.output
    item = store.get(rid)
    assert item is not None
    assert item.message == "Updated Standup"

    # Not-found error includes pending IDs
    missing = await tool.run(action="cancel", id="999")
    assert not missing.ok
    assert f"#{rid}" in missing.output

    # Policy gates snooze and update as writes
    for act in ("in", "at", "snooze", "update", "cancel"):
        assert action_is_write("remind", {"action": act}) is True
    assert action_is_write("remind", {"action": "list"}) is False


@pytest.mark.asyncio
async def test_units_everyday_conversions_and_constants() -> None:
    tool = UnitsTool()

    cases = [
        ({"quantity": "1000 sqft", "to": "square_meter"}, 92.9, 1.0),
        ({"quantity": "1000 sq ft", "to": "m^2"}, 92.9, 1.0),
        ({"quantity": "30 mpg", "to": "km/L"}, 12.75, 0.2),
        ({"quantity": "100 kph", "to": "mph"}, 62.13, 0.2),
        ({"quantity": "8 fl oz", "to": "ml"}, 236.58, 0.5),
        ({"quantity": "100 Mbps", "to": "MB/s"}, 12.5, 0.1),
        ({"value": 100, "from_unit": "kph", "to_unit": "mph"}, 62.13, 0.2),
    ]
    for args, expected, tol in cases:
        res = await tool.run(**args)
        assert res.ok, f"{args} failed: {res.output}"
        assert res.data["value"] == pytest.approx(expected, abs=tol)

    # Constant inference when action is omitted
    me = await tool.run(name="electron mass")
    assert me.ok, me.output
    assert me.data["ids"] == ["m_e"]
    assert "CODATA 2022" in me.output

    for cname in ("m_p", "eps_0", "mu_0", "alpha", "g_n", "M_earth", "R_earth"):
        c_res = await tool.run(action="constant", name=cname)
        assert c_res.ok, f"{cname} failed: {c_res.output}"

    miss = await tool.run(action="constant", name="nonexistent_constant")
    assert not miss.ok
    assert "Available constants:" in miss.output
    assert "m_e" in miss.output


@pytest.mark.asyncio
async def test_python_code_fence_and_expression_alias() -> None:
    assert _strip_code_fences("```python\nprint(6 * 7)\n```") == "print(6 * 7)"
    assert _strip_code_fences("```\n1 + 1\n```") == "1 + 1"

    tool = PythonTool()
    res1 = await tool.run(code="```python\nprint(6 * 7)\n```")
    assert res1.ok, res1.output
    assert "42" in res1.output

    res2 = await tool.run(expression="print(3 ** 4)")
    assert res2.ok, res2.output
    assert "81" in res2.output


@pytest.mark.asyncio
async def test_clipboard_content_alias_and_inferred_write() -> None:
    box: list[str] = ["initial"]

    tool = ClipboardTool(
        reader=lambda: box[0],
        writer=lambda s: box.__setitem__(0, s),
    )

    # Omitted action + no text -> read
    r1 = await tool.run()
    assert r1.ok and "initial" in r1.output

    # Omitted action + text -> inferred write
    w1 = await tool.run(text="copied text")
    assert w1.ok, w1.output
    assert box[0] == "copied text"

    # Explicit write with content alias
    w2 = await tool.run(action="write", content="via alias")
    assert w2.ok, w2.output
    assert box[0] == "via alias"

    # Empty write still refused without wiping
    empty = await tool.run(action="write", text="")
    assert not empty.ok
    assert box[0] == "via alias"
