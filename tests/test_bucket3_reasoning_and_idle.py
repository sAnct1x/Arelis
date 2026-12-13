"""Bucket 3 tests: optional reasoning_effort wiring and idle UI/indexer guards."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from arelis.core.agent_loop_stream import _resolve_reasoning_effort
from arelis.llm.llamacpp import LlamaCppProvider
from arelis.llm.router import ModelRouter
from arelis.ui.caption_fade import CaptionButton, watch_caption
from arelis.ui.window_chrome import WindowChrome
from arelis.ui.window_turn import WindowTurn


def _sse_done() -> bytes:
    events = [
        {"choices": [{"delta": {"content": "ok"}, "finish_reason": None}]},
        {
            "choices": [{"delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1},
        },
    ]
    lines = [f"data: {json.dumps(e)}" for e in events]
    lines.append("data: [DONE]")
    return ("\n".join(lines) + "\n").encode()


def test_resolve_reasoning_effort_variants() -> None:
    assert _resolve_reasoning_effort({}, "fast") is None
    assert _resolve_reasoning_effort({"agent": {}}, "fast") is None
    assert _resolve_reasoning_effort({"agent": {"reasoning_effort": "low"}}, "fast") == "low"
    assert (
        _resolve_reasoning_effort({"agent": {"reasoning_effort": " HIGH "}}, "research")
        == "high"
    )
    assert (
        _resolve_reasoning_effort(
            {"agent": {"reasoning_effort": {"fast": "low", "research": "high"}}},
            "fast",
        )
        == "low"
    )
    assert (
        _resolve_reasoning_effort(
            {"agent": {"reasoning_effort": {"fast": "low", "research": "high"}}},
            "research",
        )
        == "high"
    )
    assert _resolve_reasoning_effort({"agent": {"reasoning_effort": "bogus"}}, "fast") is None


async def test_llamacpp_stream_reasoning_effort_payload() -> None:
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                content=_sse_done(),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="http://llama.test",
    )
    provider = LlamaCppProvider(base_url="http://llama.test", client=client)

    async for _ in provider.stream_chat("qwen", [{"role": "user", "content": "hi"}]):
        pass
    assert "reasoning_effort" not in payloads[-1]

    async for _ in provider.stream_chat(
        "qwen", [{"role": "user", "content": "hi"}], reasoning_effort="low"
    ):
        pass
    assert payloads[-1]["reasoning_effort"] == "low"

    async for _ in provider.stream_chat(
        "qwen",
        [{"role": "user", "content": "hi"}],
        think=False,
        reasoning_effort="high",
    ):
        pass
    assert payloads[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in payloads[-1]

    await provider.close()


async def test_model_router_stream_forwards_and_stays_backwards_compatible() -> None:
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                content=_sse_done(),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="http://llama.test",
    )
    provider = LlamaCppProvider(base_url="http://llama.test", client=client)
    router = ModelRouter(
        provider,
        {"fast": "qwen", "research": "qwen"},
        warm_on_start=False,
        rewarm_after_switch=False,
    )
    chunks = [
        item
        async for item in router.stream(
            "research", [{"role": "user", "content": "hi"}], reasoning_effort="high"
        )
    ]
    assert any(kind == "token" and payload == "ok" for kind, payload in chunks)
    assert payloads[-1]["reasoning_effort"] == "high"
    await router.close()

    class _LegacyBackend:
        guard_host_vram = False

        async def list_models(self) -> list[str]:
            return ["legacy-model"]

        async def stream_chat(
            self,
            model: str,
            messages: list[dict[str, Any]],
            *,
            keep_alive: str | int | None = None,
            options: dict[str, Any] | None = None,
            tools: list[dict[str, Any]] | None = None,
            think: bool | None = None,
        ):
            del model, messages, keep_alive, options, tools, think
            yield ("token", "legacy-ok")

        async def chat_with_images(self, *args, **kwargs):
            raise NotImplementedError

        async def unload(self, model: str) -> None:
            del model

        async def close(self) -> None:
            return None

    legacy_router = ModelRouter(
        _LegacyBackend(),
        {"fast": "legacy-model", "research": "legacy-model"},
        warm_on_start=False,
        rewarm_after_switch=False,
    )
    legacy_chunks = [
        item
        async for item in legacy_router.stream(
            "fast", [{"role": "user", "content": "hi"}], reasoning_effort="low"
        )
    ]
    assert legacy_chunks == [("token", "legacy-ok")]
    await legacy_router.close()


def test_tick_atmosphere_skips_when_hidden_to_tray() -> None:
    render_calls: list[object] = []

    class _Dummy(WindowChrome):
        def __init__(self) -> None:
            self._atmosphere_phase = 1.25
            self._render_calls = render_calls

        def isMinimized(self) -> bool:
            return False

        def isVisible(self) -> bool:
            return False

    dummy = _Dummy()
    dummy._tick_atmosphere()
    assert dummy._atmosphere_phase == 1.25
    assert render_calls == []


def test_caption_hover_stops_and_resumes_on_minimize(qt_app) -> None:
    host = QWidget()
    host.hover = watch_caption(host, CaptionButton(host))
    host.show()
    qt_app.processEvents()
    assert host.hover.poll.isActive()

    host.setWindowState(host.windowState() | Qt.WindowState.WindowMinimized)
    qt_app.processEvents()
    assert not host.hover.poll.isActive()
    assert not host.hover.cursor_near()

    host.setWindowState(host.windowState() & ~Qt.WindowState.WindowMinimized)
    qt_app.processEvents()
    assert host.hover.poll.isActive()
    host.close()


def test_on_index_tick_skips_overlapping_batch(monkeypatch) -> None:
    scheduled: list[object] = []

    class _FakeFuture:
        def __init__(self, done: bool) -> None:
            self._done = done

        def done(self) -> bool:
            return self._done

    futures: list[_FakeFuture] = [_FakeFuture(False), _FakeFuture(True)]

    def fake_run_coroutine_threadsafe(coro, loop):
        coro.close()
        del loop
        fut = futures[len(scheduled)]
        scheduled.append(fut)
        return fut

    monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", fake_run_coroutine_threadsafe)

    class _DummyTurn(WindowTurn):
        def __init__(self) -> None:
            self._force_quit = False
            self._disposed = False
            self._turn_busy = False
            self.router = SimpleNamespace(reserve_vram_for_heavy=False)
            self.loop = SimpleNamespace(is_running=lambda: True)
            self.indexer = SimpleNamespace(run_batch=lambda: _noop_coro())

    async def _noop_coro() -> int:
        return 0

    turn = _DummyTurn()
    turn._on_index_tick()
    assert len(scheduled) == 1
    turn._on_index_tick()
    assert len(scheduled) == 1  # in-flight batch not done yet
    futures[0]._done = True
    turn._on_index_tick()
    assert len(scheduled) == 2
