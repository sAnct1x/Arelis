"""Tests for Phase 1 browser batching, open(snapshot=True), and wall-probe dedupe."""

from __future__ import annotations

import pytest

from arelis.browser.actions import ActionResult
from arelis.browser.session import BrowserSession
from arelis.browser.snapshot import SNAPSHOT_COLLECT_JS, SNAPSHOT_STAMP_JS
from arelis.tools.browser_tool import BrowserTool
from arelis.tools.policy import (
    action_is_destructive,
    always_pause,
    evaluate_confirm,
    set_confirm_mode,
)


@pytest.mark.asyncio
async def test_browser_tool_batch_and_open_snapshot() -> None:
    session = BrowserSession.fake()
    tool = BrowserTool(session)

    # Default open keeps snapshot=False
    r_open = await tool.run(action="open", url="https://example.com")
    assert r_open.ok
    assert r_open.data.get("snapshot") is False

    # Opt-in open(snapshot=True) includes snapshot immediately
    r_open_snap = await tool.run(action="open", url="https://example.com", snapshot=True)
    assert r_open_snap.ok
    assert r_open_snap.data.get("snapshot") is True
    assert "elements:" in r_open_snap.output

    # Multi-step batch executes sequentially in one tool call
    r_batch = await tool.run(
        action="batch",
        steps=[
            {"action": "navigate", "url": "https://example.com"},
            {"action": "read"},
        ],
    )
    assert r_batch.ok
    assert r_batch.data.get("steps_run") == 2
    assert "Opened https://example.com" in r_batch.output

    # Batch stops immediately on Pay wall
    r_pay = await tool.run(
        action="batch",
        steps=[
            {"action": "navigate", "url": "https://example.com"},
            {"action": "click", "text": "Pay now"},
            {"action": "read"},
        ],
    )
    assert not r_pay.ok
    assert r_pay.data.get("code") == "YOUR_TURN"
    assert r_pay.data.get("wall") == "pay"
    assert r_pay.data.get("steps_run") == 2


def test_browser_policy_gates_inspect_batch_steps() -> None:
    set_confirm_mode("card")
    pay_batch = {
        "action": "batch",
        "steps": [
            {"action": "navigate", "url": "https://shop.example.com"},
            {"action": "click", "text": "Buy now"},
        ],
    }
    assert action_is_destructive("browser", pay_batch)
    assert always_pause("browser", pay_batch)
    assert evaluate_confirm("browser", pay_batch, asked=True, risk="side_effect")

    upload_batch = {
        "action": "batch",
        "steps": [
            {"action": "snapshot"},
            {"action": "upload", "path": "notes.txt"},
        ],
    }
    assert always_pause("browser", upload_batch)
    assert evaluate_confirm("browser", upload_batch, asked=True, risk="side_effect")


@pytest.mark.asyncio
async def test_browser_click_probes_wall_once_when_snapshot_embeds_signals() -> None:
    class _SingleProbeDriver:
        def __init__(self) -> None:
            self.url = "https://example.com"
            self.title = "Example"
            self.probe_calls = 0
            self._refs = {
                "e1": type("El", (), {"ref": "e1", "text": "Search", "name": "Search"})()
            }

        async def click(self, ref: str) -> ActionResult:
            return ActionResult(
                ok=True,
                output=f"Clicked [{ref}] Search",
                data={"ref": ref, "label": "Search", "url": self.url},
            )

        async def snapshot(self, *, max_chars: int = 6000, focus: str = "") -> ActionResult:
            del max_chars, focus
            return ActionResult(
                ok=True,
                output="title: Example\nurl: https://example.com\nelements:\n[e1] button 'Search'",
                data={
                    "url": self.url,
                    "title": self.title,
                    "_wall_signals": {
                        "url": self.url,
                        "title": self.title,
                        "heading": "Example",
                        "recaptcha": False,
                        "hcaptcha": False,
                        "turnstile": False,
                        "password": False,
                        "otp": False,
                        "card": False,
                        "text": "Example page",
                    },
                },
            )

        async def probe_wall_signals(self) -> dict[str, object]:
            self.probe_calls += 1
            return {}

    driver = _SingleProbeDriver()
    session = BrowserSession(driver=driver)  # type: ignore[arg-type]
    res = await session.click("e1")
    assert res.ok
    assert driver.probe_calls == 0
    assert "_wall_signals" not in res.data


def test_snapshot_js_stashes_nodes_and_collects_wall_signals() -> None:
    assert "window.__arelisSnapNodes" in SNAPSHOT_COLLECT_JS
    assert "wall_signals:" in SNAPSHOT_COLLECT_JS
    assert "window.__arelisSnapNodes" in SNAPSHOT_STAMP_JS
