"""Route 1 mobile companion 0.3.5 bridge tests: SSE, cancel, memory, search, status."""

from __future__ import annotations

import asyncio
import json
import socket

import httpx
import pytest

from arelis.core.bus import Event, EventBus, EventType
from arelis.sms_ingest import InboundIngestServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def _serve(token: str = "test-token"):
    loop = asyncio.get_running_loop()
    bus = EventBus()
    task = asyncio.create_task(bus.run())
    port = _free_port()
    server = InboundIngestServer(
        bus, loop, token=token, host="127.0.0.1", port=port
    )
    server.start()
    return bus, task, server, f"http://127.0.0.1:{port}"


async def _stop(bus, task, server) -> None:
    server.stop()
    bus.stop()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_mobile_cancel_and_status_events() -> None:
    bus, task, server, base = await _serve()
    seen_cancel: list[dict] = []

    async def on_cancel(ev: Event) -> None:
        seen_cancel.append(dict(ev.payload))

    bus.subscribe(EventType.TURN_CANCEL, on_cancel)
    waiter = server.mobile.begin_turn_wait()
    try:
        server.mobile.observe(Event(EventType.TOOL_START, {"name": "web_search"}))
        server.mobile.observe(Event(EventType.REPLY_NOTE, {"text": "trimmed long output"}))
        item1 = waiter.get(timeout=2)
        item2 = waiter.get(timeout=2)
        assert item1 == {"type": "status", "text": "using web_search…"}
        assert item2 == {"type": "status", "text": "trimmed long output"}

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{base}/mobile/cancel",
                headers={"X-Arelis-Token": "test-token"},
                json={},
            )
            assert resp.status_code == 200
            assert resp.json()["ok"] is True
        await asyncio.sleep(0.05)
        assert seen_cancel == [{"source": "mobile"}]
    finally:
        server.mobile.abandon_turn_wait()
        await _stop(bus, task, server)


@pytest.mark.asyncio
async def test_mobile_memory_and_chat_search() -> None:
    bus, task, server, base = await _serve()
    facts = [{"id": 1, "text": "Lives in Columbus", "source": "explicit", "created_at": "2026-12-01"}]
    sessions = [
        {"id": "s1", "title": "Quantum Optics notes", "started_at": "2026-12-01", "room_id": ""},
        {"id": "s2", "title": "Grocery list", "started_at": "2026-12-02", "room_id": ""},
    ]

    def mem_mutate(action: str, text: str, fact_id: int) -> dict:
        if action == "add":
            facts.append({"id": 2, "text": text, "source": "mobile", "created_at": "2026-12-13"})
            return {"ok": True, "id": 2}
        if action == "forget":
            facts[:] = [f for f in facts if f["id"] != fact_id]
            return {"ok": True}
        return {"ok": False}

    try:
        async with httpx.AsyncClient() as client:
            unauth = await client.get(f"{base}/mobile/memory")
            assert unauth.status_code == 401
            unbound = await client.get(
                f"{base}/mobile/memory", headers={"X-Arelis-Token": "test-token"}
            )
            assert unbound.status_code == 503

            server.mobile.bind(
                chats=lambda: sessions,
                search_chats=lambda q: [s for s in sessions if q.lower() in s["title"].lower()],
                memory_list=lambda: list(facts),
                memory_mutate=mem_mutate,
            )

            got = await client.get(
                f"{base}/mobile/memory", headers={"X-Arelis-Token": "test-token"}
            )
            assert got.status_code == 200
            assert len(got.json()["facts"]) == 1

            added = await client.post(
                f"{base}/mobile/memory",
                headers={"X-Arelis-Token": "test-token"},
                json={"action": "add", "text": "Prefers pytest -q"},
            )
            assert added.status_code == 200
            assert len(added.json()["facts"]) == 2

            forgot = await client.post(
                f"{base}/mobile/memory",
                headers={"X-Arelis-Token": "test-token"},
                json={"action": "forget", "id": 1},
            )
            assert forgot.status_code == 200
            assert [f["text"] for f in forgot.json()["facts"]] == ["Prefers pytest -q"]

            searched = await client.get(
                f"{base}/mobile/chats?q=Quantum",
                headers={"X-Arelis-Token": "test-token"},
            )
            assert searched.status_code == 200
            assert [c["id"] for c in searched.json()["chats"]] == ["s1"]
    finally:
        await _stop(bus, task, server)


@pytest.mark.asyncio
async def test_mobile_events_sse_snapshot_push_and_clean_stop() -> None:
    bus, task, server, base = await _serve()
    try:
        async with httpx.AsyncClient() as client:
            async with client.stream(
                "GET",
                f"{base}/mobile/events",
                headers={"X-Arelis-Token": "test-token"},
            ) as resp:
                assert resp.status_code == 200
                lines = resp.aiter_lines()
                ev_line = await anext(lines)
                data_line = await anext(lines)
                blank = await anext(lines)
                assert ev_line == "event: snapshot"
                assert json.loads(data_line.removeprefix("data: "))["mode"] == "at_the_house"
                assert blank == ""

                server.mobile.push_notice("job", "Build done", "APK staged")
                ev2 = await anext(lines)
                data2 = await anext(lines)
                assert ev2 == "event: notice"
                assert json.loads(data2.removeprefix("data: "))["title"] == "Build done"
    finally:
        await _stop(bus, task, server)


@pytest.mark.asyncio
async def test_tailscale_remote_ipv4_detection_and_status(monkeypatch) -> None:
    from arelis import sms_ingest

    monkeypatch.setattr(
        sms_ingest,
        "_hostname_ipv4_bounded",
        lambda: ["100.90.12.34", "192.168.1.25"],
    )
    monkeypatch.setattr(sms_ingest, "_route_ipv4", lambda: "192.168.1.25")
    ordered = sms_ingest.list_lan_ipv4()
    assert ordered == ["192.168.1.25", "100.90.12.34"]
    assert sms_ingest.detect_remote_ipv4() == "100.90.12.34"

    bus = EventBus()
    task = asyncio.create_task(bus.run())
    port = _free_port()
    server = InboundIngestServer(
        bus,
        asyncio.get_running_loop(),
        token="test-token",
        host="0.0.0.0",
        port=port,
    )
    try:
        assert server._detect_remote_url() == f"http://100.90.12.34:{port}"
        st = server.mobile.status()
        assert st["remote_url"] == f"http://100.90.12.34:{port}"
    finally:
        bus.stop()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
