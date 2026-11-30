"""Issue 259: worked steps that stayed on screen belong in the reply.

After a tool has answered, a round paints as it streams. When that round
writes the steps and then makes another native call, the steps stay in the
bubble (#372) and the wrap-up round paints below them. ``_finish`` used to
publish only the last round's text, so ASSISTANT_DONE replaced the bubble
with the wrap-up and the steps survived only in the thinking dock.

The fix keeps only what is still on screen (``_painted``), never every
round's draft (#389 did that and saved the steps twice). A wrap-up that
restates the kept steps replaces them instead of being appended.
"""

from __future__ import annotations

from typing import Any

import pytest

from arelis.core.agent_loop import AgentLoop
from arelis.core.bus import EventBus
from arelis.core.events import EventType
from arelis.core.memory import SessionMemory
from arelis.tools.base import ToolRegistry, ToolResult
from tests.hardening_helpers import _collect, _config, _deny, _ScriptedRouter

ASK = "what is the redshift of something moving away at 0.1c? show the steps"
STEPS = (
    "Relativistic Doppler: 1 + z = sqrt((1 + beta) / (1 - beta)) with beta = 0.1. "
    "The ratio is 1.1 / 0.9 = 1.2222, and its square root is 1.1055."
)
WRAP = "So the redshift is z = 0.1055."
RESTATED = (
    "Using 1 + z = sqrt((1 + beta) / (1 - beta)) with beta = 0.1, the ratio "
    "1.1 / 0.9 = 1.2222 has square root 1.1055, so the redshift is z = 0.1055."
)


class _Calc:
    name = "calculator"
    description = "evaluate an arithmetic expression"
    risk = "read"
    parameters_schema = {
        "type": "object",
        "properties": {"expression": {"type": "string"}},
    }

    async def run(self, **kwargs: Any) -> ToolResult:
        expr = str(kwargs.get("expression") or "")
        return ToolResult(ok=True, output=f"{expr} = 1.1055")


def _call(expr: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": "calculator", "arguments": {"expression": expr}},
    }


async def _run(final_round: list[tuple[str, Any]]) -> tuple[list[Any], AgentLoop]:
    router = _ScriptedRouter(
        [
            # Held round: the first call, nothing painted.
            [("tool_calls", [_call("1.1/0.9")])],
            # A tool has answered, so this round paints. The steps stay up
            # while the native second call runs.
            [("token", STEPS), ("tool_calls", [_call("sqrt(1.2222)")])],
            final_round,
        ]
    )
    tools = ToolRegistry()
    tools.register(_Calc())
    cfg = _config()
    cfg["agent"]["chat_fast_path"] = False
    bus = EventBus()
    loop = AgentLoop(
        bus,
        router,  # type: ignore[arg-type]
        tools,
        SessionMemory(),
        "persona",
        cfg,
        request_confirm=_deny,
        is_cancelled=lambda: False,
    )
    events = await _collect(bus, loop.run(ASK, "fast", source="eval"))
    return events, loop


def _done(events: list[Any]) -> str:
    dones = [
        str(e.payload.get("text") or "")
        for e in events
        if e.type == EventType.ASSISTANT_DONE
    ]
    assert len(dones) == 1, dones
    return dones[0]


def _saved(loop: AgentLoop) -> str:
    return [m for m in loop.memory.messages if m.role == "assistant"][-1].content


@pytest.mark.asyncio
async def test_kept_steps_stay_in_the_reply_and_history() -> None:
    events, loop = await _run([("token", WRAP)])
    painted = "".join(
        str(e.payload.get("text") or "")
        for e in events
        if e.type == EventType.ASSISTANT_DELTA
    )
    # Precondition: the steps really were on screen when the turn ended.
    assert STEPS in painted and WRAP in painted
    assert not [e for e in events if e.type == EventType.ASSISTANT_RETRACT]

    done = _done(events)
    assert STEPS in done, done
    assert WRAP in done, done
    assert done.index(STEPS) < done.index(WRAP)
    assert done.count("1.2222") == 1, done
    saved = _saved(loop)
    assert STEPS in saved and WRAP in saved, saved


@pytest.mark.asyncio
async def test_wrap_up_that_restates_the_steps_is_not_doubled() -> None:
    events, loop = await _run([("token", RESTATED)])
    done = _done(events)
    # The #389 failure: steps kept, then restated again below them.
    assert done.count("1.2222") == 1, done
    assert done.count("square root") == 1, done
    assert "z = 0.1055" in done
    assert _saved(loop).count("1.2222") == 1


def test_kept_draft_is_only_what_sits_above_the_final_round() -> None:
    from arelis.core.agent_loop import _kept_draft

    assert _kept_draft(f"{STEPS}\n\n{WRAP}", WRAP) == STEPS
    # The retry wait note is a placeholder, not a draft.
    assert _kept_draft(f"Checking again...\n\n{WRAP}", WRAP) == ""
    # Final round is not the tail of the bubble: nothing is joined.
    assert _kept_draft(STEPS, WRAP) == ""
    assert _kept_draft(WRAP, WRAP) == ""


def test_only_side_effect_free_native_calls_keep_the_draft_on_reask() -> None:
    from arelis.core.turn_round import _keeps_draft_on_reask

    calc = [("calculator", {"expression": "1+1"})]
    assert _keeps_draft_on_reask(calc, False) is True
    assert _keeps_draft_on_reask([("units", {}), ("cas", {})], False) is True
    # Text-parsed markup may be in the painted text.
    assert _keeps_draft_on_reask(calc, True) is False
    # A tool that acts could leave a false "done" claim on screen.
    assert _keeps_draft_on_reask([("data_cell", {})], False) is False
    assert _keeps_draft_on_reask([*calc, ("send_sms", {})], False) is False
    assert _keeps_draft_on_reask([], False) is False
