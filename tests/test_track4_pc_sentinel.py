"""Tests for Track 4.1 pc_home and sentinel hardening (desktop, watch, sentinel_command)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from arelis.core.skills import SKILL_CARDS, select_skill_ids
from arelis.desktop.session import DeskResult, DesktopSession
from arelis.tools.desktop_tool import DesktopTool
from arelis.tools.groups import match_groups
from arelis.tools.sentinel_tool import SentinelCommandTool


@pytest.mark.asyncio
async def test_desktop_aliases_and_open_windows_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DesktopSession()
    session.screenshot = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="shot ok")
    )
    session.open = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="opened")
    )
    session.focus = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="focused")
    )
    session.windows = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="windows")
    )
    session.monitors = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="monitors")
    )
    session.hotkey = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="hotkey")
    )
    session.scroll = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="scrolled")
    )
    session.wait = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="waited")
    )
    session.type_into = AsyncMock(  # type: ignore[method-assign]
        return_value=DeskResult(ok=True, output="typed")
    )

    tool = DesktopTool(session)

    r_look = await tool.run(action="look", monitor="left")
    assert r_look.ok
    session.screenshot.assert_awaited_with("left", find="")

    r_launch = await tool.run(action="launch", app="notepad")
    assert r_launch.ok
    session.open.assert_awaited_with("notepad", quick_snapshot=True)

    r_switch = await tool.run(action="switch", window="Firefox")
    assert r_switch.ok
    session.focus.assert_awaited_with("Firefox", quick_snapshot=True)

    assert (await tool.run(action="list_windows")).ok
    session.windows.assert_awaited_once()

    assert (await tool.run(action="displays")).ok
    session.monitors.assert_awaited_once()

    assert (await tool.run(action="shortcut", keys=["ctrl", "s"])).ok
    session.hotkey.assert_awaited_with("ctrl+s")

    assert (await tool.run(action="sleep", seconds="2.5s")).ok
    session.wait.assert_awaited_with(2.5)

    assert (await tool.run(action="scroll", amount=-4)).ok
    session.scroll.assert_awaited_with("up", amount=4)

    assert (await tool.run(action="scroll", direction="down", clicks="3 notches")).ok
    session.scroll.assert_awaited_with("down", amount=3)

    assert (await tool.run(action="type_text", value="hello", field="Editor")).ok
    session.type_into.assert_awaited_with(
        "hello", into="Editor", ref="", clear=False, quick_snapshot=True
    )

    # DesktopSession.focus lists open windows when target misses
    real_session = DesktopSession()
    monkeypatch.setattr("arelis.desktop.session.match_window", lambda _t: None)
    monkeypatch.setattr(
        "arelis.desktop.session.list_windows",
        lambda: [SimpleNamespace(title="Editor"), SimpleNamespace(title="Terminal")],
    )
    miss = await real_session.focus("MissingApp")
    assert not miss.ok
    assert "Open windows:" in miss.output
    assert "Editor" in miss.output


def test_sentinel_command_hardening(monkeypatch: pytest.MonkeyPatch) -> None:
    from arelis import sentinel_client

    sent: list[tuple[str, dict[str, object]]] = []

    def fake_command(op: str, **kw: object) -> dict[str, object]:
        sent.append((op, kw))
        if op == "snapshot":
            return {
                "ok": True,
                "snapshot": {
                    "units": [
                        {"unit_id": "HRV-01", "caste": "harvester"},
                    ]
                },
            }
        if op == "list_castes":
            return {
                "ok": True,
                "castes": [
                    {
                        "caste_id": "warden",
                        "single_purpose": "defend",
                        "allowed_capabilities": ["scan_sockets", "verify_egress"],
                    },
                    {
                        "caste_id": "harvester",
                        "single_purpose": "harvest",
                        "allowed_capabilities": ["query_arxiv", "fetch_url"],
                    },
                ],
                "counts": {"warden": 1, "harvester": 1},
            }
        if op == "spawn_units":
            return {"ok": True, "spawned": [{"unit_id": "WRD-02"}], "total_units": 2}
        if op == "retask_unit":
            return {"ok": True, "result": {"ok": True}}
        if op == "start_harvest_mission":
            return {"ok": True, "mission_ref": "REQ-0009", "status": "running"}
        raise AssertionError(op)

    monkeypatch.setattr(sentinel_client, "command", fake_command)
    cmd = SentinelCommandTool()

    # Plural caste normalized: "wardens" -> "warden"
    r_dep = asyncio.run(cmd.run(action="deploy", caste="wardens", count=1))
    assert r_dep.ok, r_dep.output
    assert ("spawn_units", {"caste": "warden", "count": 1}) in sent

    # retask infers caste from unit_id and parses JSON string payload
    r_retask = asyncio.run(
        cmd.run(
            action="retask",
            unit_id="HRV-01",
            capability="query_arxiv",
            target="jwst",
            payload='{"max_results": 3}',
        )
    )
    assert r_retask.ok, r_retask.output
    assert sent[-1][0] == "retask_unit"
    assert sent[-1][1]["payload"] == {"action": "arxiv", "query": "jwst", "max_results": 3}

    # Capability miss includes Supported: hint
    r_bad_cap = asyncio.run(cmd.run(action="retask", caste="warden", capability="bogus"))
    assert not r_bad_cap.ok
    assert "Supported:" in r_bad_cap.output
    assert "scan_sockets" in r_bad_cap.output

    # mission query= alias works
    r_mis = asyncio.run(cmd.run(action="mission", query="black holes", mode="arxiv"))
    assert r_mis.ok, r_mis.output
    assert sent[-1][0] == "start_harvest_mission"

    # Read action mistakenly sent to sentinel_command gives direct tool guidance
    r_stat = asyncio.run(cmd.run(action="status"))
    assert not r_stat.ok
    assert "sentinel_status" in r_stat.output


def test_watch_skill_and_pc_home_keywords() -> None:
    assert "house watch" in SKILL_CARDS["watch"].body.lower()
    assert "door" not in SKILL_CARDS["watch"].body.lower()
    ids = select_skill_ids(
        "are we safe and are any open ports showing on house watch?",
        available_tools={"watch"},
    )
    assert "watch" in ids
    assert "pc_home" in match_groups("check house watch for open ports and lockouts")
