"""Tests for Phase 3 (voice wall handoffs & resume) and Phase 4 (voice reflex fast-path)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from arelis.browser.hold import is_paused, set_paused
from arelis.browser.walls import _short_wall_target, your_turn_spoken
from arelis.core.confirm_speech import classify_drive_act
from arelis.core.events import Event, EventType
from arelis.core.memory import SessionMemory
from arelis.core.orchestrator import Orchestrator
from arelis.core.turn_context import TurnContext
from arelis.core.turn_execute import execute_call
from arelis.core.voice_reflex import match_voice_reflex
from arelis.desktop.session import DeskResult
from arelis.tools.base import ToolRegistry, ToolResult
from arelis.tools.desktop_tool import DesktopTool

_PERSONA_PATH = str(Path(__file__).resolve().parents[1] / "persona" / "arelis.md")


class _InlineBus:
    def __init__(self) -> None:
        self.events: list[Event] = []
        self._subs: dict[EventType | None, list[object]] = {}

    def subscribe(self, event_type: EventType | None, handler: object) -> None:
        self._subs.setdefault(event_type, []).append(handler)

    async def publish(self, event: Event) -> None:
        self.events.append(event)
        for handler in list(self._subs.get(None, [])) + list(self._subs.get(event.type, [])):
            res = handler(event)  # type: ignore[operator]
            if hasattr(res, "__await__"):
                await res

    def publish_nowait(self, event: Event) -> None:
        self.events.append(event)


def test_short_wall_target_and_your_turn_spoken() -> None:
    assert _short_wall_target("https://www.github.com/login") == "github.com"
    assert _short_wall_target("Sign in - Google Chrome") == "Sign in"
    assert len(_short_wall_target("A" * 60)) <= 32

    login_url = your_turn_spoken("login", target="https://www.amazon.com/ap/signin")
    assert "amazon.com" in login_url
    assert "done" in login_url.lower()
    assert ":" not in login_url

    assert "password" in your_turn_spoken("password").lower()
    assert "captcha" in your_turn_spoken("captcha").lower()
    assert "pay" in your_turn_spoken("pay").lower()
    assert "delet" in your_turn_spoken("delete").lower()
    assert "permission" in your_turn_spoken("uac").lower()
    assert "mouse" in your_turn_spoken("hands").lower()
    assert "control" in your_turn_spoken("stuck").lower()
    assert "continue" in your_turn_spoken("unknown").lower()


@pytest.mark.asyncio
async def test_execute_call_speaks_pausing_walls_only_when_voice_will_speak() -> None:
    events: list[tuple[EventType, dict[str, object]]] = []

    class _Bus:
        async def publish(self, ev: Event) -> None:
            events.append((ev.type, dict(ev.payload or {})))

    class _FakeBrowser:
        name = "browser"
        description = "b"
        parameters_schema: dict[str, object] = {"type": "object", "properties": {}}
        risk = "side_effect"

        async def run(self, **_kw: object) -> ToolResult:
            return ToolResult(
                ok=True,
                output="Your turn: sign in.",
                data={
                    "code": "YOUR_TURN",
                    "wall": "login",
                    "url": "https://accounts.google.com/v3/signin",
                },
            )

    async def _run(speak: bool) -> list[tuple[EventType, dict[str, object]]]:
        events.clear()
        reg = ToolRegistry()
        reg.register(_FakeBrowser())  # type: ignore[arg-type]
        loop = SimpleNamespace(
            bus=_Bus(),
            tools=reg,
            memory=SimpleNamespace(messages=[], sink=None),
            max_rounds=6,
            tool_output_chars=4000,
            tools_used=set(),
            _drive_session=True,
            _painted="",
            _look=None,
            _timer=None,
            _trace=[],
            _receipts=[],
            _expected_tools={"browser"},
            _think_off_next=False,
            _fail_replan_used=False,
            _voice_lane_will_speak=lambda: speak,
            _await_your_turn=AsyncMock(),
            _finish=AsyncMock(),
            _tool_message=lambda n, c: {"role": "tool", "tool_name": n, "content": c},
        )
        ctx = TurnContext(text="open gmail", role="fast")
        ctx.tool_names = {"browser"}
        r = SimpleNamespace(
            text=ctx.text,
            agent_cfg={},
            available_all={"browser"},
            available={"browser"},
            visible={"browser"},
            tool_names=ctx.tool_names,
            sources=ctx.sources,
            ledger=ctx.ledger,
            fail_counts=ctx.fail_counts,
            web_search_ok=ctx.web_search_ok,
            page_ok=ctx.page_ok,
            sms_sent=ctx.sms_sent,
            agenda_created=ctx.agenda_created,
            chat_tools=[],
            messages=ctx.messages,
            sms_draft=None,
            email_draft=None,
        )
        await execute_call(
            loop,
            ctx,
            r,  # type: ignore[arg-type]
            "browser",
            {"action": "open", "url": "gmail"},
            summary="browser(action=open)",
            call_fp="browser|open",
            round_i=1,
            call_i=0,
            fanout_results=None,
        )
        return list(events)

    spoken_evs = await _run(True)
    speak_msgs = [p for t, p in spoken_evs if t == EventType.VOICE_SPEAK]
    assert len(speak_msgs) == 1
    assert "accounts.google.com" in str(speak_msgs[0]["text"])

    silent_evs = await _run(False)
    assert [p for t, p in silent_evs if t == EventType.VOICE_SPEAK] == []


@pytest.mark.asyncio
async def test_await_your_turn_speaks_continuing_on_wall_cleared() -> None:
    from arelis.core.agent_loop_finish import _AgentLoopFinishMixin

    class _DummyLoop(_AgentLoopFinishMixin):
        def __init__(self) -> None:
            self.bus = _InlineBus()
            self.config = {"_speak_replies": True, "voice": {"enabled": True}}
            self._turn_source = "voice"
            self.tools = SimpleNamespace(
                get=lambda n: SimpleNamespace(
                    session=SimpleNamespace(probe_wall=AsyncMock(return_value=None))
                )
                if n == "browser"
                else None
            )

        def is_cancelled(self) -> bool:
            return False

        def is_paused(self) -> bool:
            return is_paused()

        def _voice_lane_will_speak(self) -> bool:
            return True

    loop = _DummyLoop()
    set_paused(True)
    try:
        await loop._await_your_turn("login", tool_name="browser")
    finally:
        set_paused(False)

    seen = [(ev.type, dict(ev.payload or {})) for ev in loop.bus.events]
    assert any(t == EventType.TURN_RESUME and p.get("reason") == "wall_cleared" for t, p in seen)
    assert any(
        t == EventType.VOICE_SPEAK and p.get("text") == "Got it, continuing."
        for t, p in seen
    )


@pytest.mark.asyncio
async def test_natural_resume_phrases_resume_instead_of_hangup() -> None:
    for phrase in ("done", "I'm in", "all set", "logged in", "take over", "good to go", "I'm done"):
        assert classify_drive_act(phrase) == "resume", phrase

    bus = _InlineBus()
    router = SimpleNamespace(default_role="fast", model_for=lambda _r: "qwen", apply_sticky=None)
    orch = Orchestrator(
        bus,  # type: ignore[arg-type]
        router,  # type: ignore[arg-type]
        ToolRegistry(),
        {"_speak_replies": True, "_persona_path": _PERSONA_PATH},
    )

    set_paused(True)
    try:
        await orch.on_voice_transcript(Event(EventType.VOICE_TRANSCRIPT, {"text": "I'm done"}))
    finally:
        set_paused(False)

    seen = [ev.type for ev in bus.events]
    assert EventType.TURN_RESUME in seen
    assert EventType.CONVERSATION_END not in seen


def test_event_host_speaks_confirm_on_non_filament_when_conversing_and_toasts_desktop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arelis.ui import event_host, theme
    from tests.test_wall_toast import FakeTimer, _window

    monkeypatch.setattr(event_host, "QTimer", FakeTimer, raising=False)
    monkeypatch.setattr(event_host, "_arelis_window_is_active", lambda: False, raising=False)
    monkeypatch.setattr(theme, "active_theme", lambda: "night")

    spoken: list[str] = []
    monkeypatch.setattr(event_host, "_publish_speak", lambda _w, txt: spoken.append(txt))

    win = _window(delay_s=0.05)
    win.config["_speak_replies"] = True
    win.conversation.ask_confirm = lambda *_a, **_k: None
    win.conversation.set_turn_visible = lambda *_a, **_k: None

    event_host.dispatch_event(
        win,
        Event(
            EventType.TOOL_CONFIRM,
            {
                "id": "c1",
                "tool": "send_sms",
                "args": {"to": "mom", "body": "hi"},
                "headline": "Text Mom",
            },
        ),
    )
    assert len(spoken) == 1
    assert "Text Mom" in spoken[0]

    # Desktop YOUR_TURN also arms the wall toast timer
    event_host.dispatch_event(
        win,
        Event(
            EventType.TOOL_RESULT,
            {
                "tool": "desktop",
                "ok": False,
                "output": "Your turn: stuck.",
                "data": {"code": "YOUR_TURN", "wall": "stuck"},
            },
        ),
    )
    timer = getattr(win, "_wall_toast_timer", None)
    assert timer is not None and timer.active


def test_match_voice_reflex_coverage_and_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    r1 = match_voice_reflex("Hey Arelis, please pause my music.")
    assert r1 is not None and r1.args == {"action": "press", "key": "playpause"}

    r2 = match_voice_reflex("skip this track")
    assert r2 is not None and r2.args == {"action": "press", "key": "nexttrack"}

    r3 = match_voice_reflex("turn up the volume")
    assert r3 is not None and r3.args == {"action": "press", "key": "volumeup"} and r3.repeat == 3

    r4 = match_voice_reflex("snap Notepad left")
    assert r4 is not None and r4.args == {"action": "snap_left", "target": "Notepad"}

    r5 = match_voice_reflex("switch to Discord")
    assert r5 is not None and r5.args == {"action": "focus", "target": "Discord"}

    r6 = match_voice_reflex("open calculator")
    assert r6 is not None and r6.args == {"action": "open", "target": "calculator"}

    monkeypatch.setattr("arelis.core.voice_reflex.is_known_installed_app", lambda n: n == "Obsidian")
    r7 = match_voice_reflex("open Obsidian")
    assert r7 is not None and r7.args == {"action": "open", "target": "Obsidian"}

    for reject in (
        "open Spotify and play jazz",
        "open youtube",
        "open history",
        "open cmd",
        "open powershell",
        "maximize the window and take a screenshot",
        "what is the weather today",
    ):
        assert match_voice_reflex(reject) is None, reject


@pytest.mark.asyncio
async def test_orchestrator_runs_voice_reflex_without_llm_and_respects_gates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = _InlineBus()
    stream_calls = 0

    class _Router:
        default_role = "fast"

        def model_for(self, _r: object) -> str:
            return "qwen"

        async def stream(self, *_a: object, **_k: object):  # type: ignore[no-untyped-def]
            nonlocal stream_calls
            stream_calls += 1
            if False:
                yield {}

    fake_session = SimpleNamespace(
        press=AsyncMock(return_value=DeskResult(ok=True, output="Pressed playpause.")),
        aliases={},
    )
    reg = ToolRegistry()
    reg.register(DesktopTool(fake_session))  # type: ignore[arg-type]

    cfg = {
        "_speak_replies": True,
        "_persona_path": _PERSONA_PATH,
        "agent": {
            "voice_reflex": True,
            "confirm_desktop": True,
            "ask_is_grant": True,
        },
    }
    orch = Orchestrator(bus, _Router(), reg, cfg, memory=SessionMemory())  # type: ignore[arg-type]

    # 1. Voice source runs reflex directly without hitting the LLM router
    await orch.on_user_message(
        Event(EventType.USER_MESSAGE, {"text": "pause my music", "source": "voice"})
    )
    assert stream_calls == 0
    fake_session.press.assert_awaited_once_with("playpause")
    spoken = [
        str(ev.payload.get("text") or "")
        for ev in bus.events
        if ev.type == EventType.VOICE_SPEAK
    ]
    assert spoken == ["Paused."]

    # 2. ask_is_grant=False falls back to normal _run_turn path
    cfg["agent"]["ask_is_grant"] = False  # type: ignore[index]
    run_turn_mock = AsyncMock()
    monkeypatch.setattr(orch, "_run_turn", run_turn_mock)
    await orch.on_user_message(
        Event(EventType.USER_MESSAGE, {"text": "pause my music", "source": "voice"})
    )
    assert run_turn_mock.await_count == 1

    # 3. source="chat" never triggers voice reflex
    cfg["agent"]["ask_is_grant"] = True  # type: ignore[index]
    await orch.on_user_message(
        Event(EventType.USER_MESSAGE, {"text": "pause my music", "source": "chat"})
    )
    assert run_turn_mock.await_count == 2
