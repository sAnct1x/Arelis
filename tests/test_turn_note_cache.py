"""#278: a note Arelis adds mid-turn must not render as a new question.

The Qwen template drops the thinking of every tool round before the last
plain user row. A plain note re-rendered the earlier rounds, so llama-server
could not reuse its prompt cache and prefilled them again.
"""

from __future__ import annotations

import pytest

from arelis.core.agent_loop import _TOOL_ROUND_HINT, _pin_tool_round_hint
from arelis.core.memory import SessionMemory
from arelis.core.turn_prepare import prepare_turn
from arelis.llm.llamacpp import _wire_messages
from arelis.llm.router import ModelRouter
from tests.test_prompt_cache_r2 import _loop, _RecordingRouter


@pytest.mark.asyncio
async def test_a_mid_turn_note_keeps_the_earlier_rounds_thinking() -> None:
    ctx = await prepare_turn(_loop(), "what's the weather tomorrow", "fast")
    assert ctx is not None
    call = {"function": {"name": "weather", "arguments": {}}}
    ctx.messages += [
        {"role": "assistant", "content": "", "reasoning_content": "Check it.", "tool_calls": [call]},
        {"role": "tool", "content": "Mild.", "tool_name": "weather"},
        {"role": "user", "content": "Now write the answer in words."},
    ]
    wired = _wire_messages(ctx.messages)
    assert wired[-1]["content"] == "<tool_response>\nNow write the answer in words.\n</tool_response>"
    assert wired[-3]["reasoning_content"] == "Check it."


@pytest.mark.asyncio
async def test_pin_tool_round_hint_ignores_mid_turn_notes_and_later_rounds() -> None:
    ctx = await prepare_turn(_loop(), "what's the weather tomorrow", "fast")
    assert ctx is not None
    _pin_tool_round_hint(ctx.messages)
    first_count = sum(
        1
        for m in ctx.messages
        if m.get("role") == "system" and m.get("content") == _TOOL_ROUND_HINT
    )
    assert first_count == 1

    # Simulate round 1 tool call + mid-turn nudge user note, then round 2 tool round
    call = {"function": {"name": "weather", "arguments": {}}}
    ctx.messages += [
        {"role": "assistant", "content": "", "reasoning_content": "Check it.", "tool_calls": [call]},
        {"role": "tool", "content": "Mild.", "tool_name": "weather"},
        {"role": "user", "content": "Do the next step before you answer."},
    ]
    snapshot = list(ctx.messages)
    _pin_tool_round_hint(ctx.messages)
    assert ctx.messages == snapshot


@pytest.mark.asyncio
async def test_nudge_round_preserves_reasoning_content_and_replays_wrapped_note() -> None:
    memory = SessionMemory()
    router = _RecordingRouter(
        [
            # Round 1: model thinks, outputs empty content (triggers owed-tool nudge)
            [
                ("thinking", "Let me think about calling weather."),
                ("token", ""),
            ],
            # Round 2: model calls weather after nudge
            [
                (
                    "tool_calls",
                    [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "weather", "arguments": "{}"},
                        }
                    ],
                )
            ],
            # Round 3: final answer
            [("token", "It is mild and clear.")],
            # Turn 2 Round 1: follow-up turn
            [("token", "Bring a light jacket.")],
        ]
    )
    loop = _loop(memory=memory, router=router)
    await loop.run("use the weather tool to check tomorrow", "fast")
    assert len(router.sent) >= 2
    round2_msgs = router.sent[1][0]
    assistant_rows = [m for m in round2_msgs if m.get("role") == "assistant"]
    assert assistant_rows
    assert assistant_rows[0].get("reasoning_content") == "Let me think about calling weather."

    # Turn 2: replayed mid-turn nudge note in prompt_after must stay wrapped in <tool_response>
    await loop.run("what should I wear then?", "fast")
    turn2_msgs = _wire_messages(router.sent[-1][0])
    replayed_nudge_notes = [
        m
        for m in turn2_msgs
        if m.get("role") == "user"
        and "still need to call these tools" in str(m.get("content") or "")
    ]
    assert replayed_nudge_notes
    assert str(replayed_nudge_notes[0]["content"]).startswith("<tool_response>\n")


def test_schedule_rewarm_skips_when_research_shares_default_weights() -> None:
    class _DummyProvider:
        pass

    router = ModelRouter(
        _DummyProvider(),  # type: ignore[arg-type]
        models={"fast": "qwen3.6-35b", "research": "qwen3.6-35b"},
        default_role="fast",
        rewarm_after_switch=True,
    )
    scheduled: list[str] = []
    router._schedule_rewarm_default = lambda *, after="detour": scheduled.append(after)  # type: ignore[method-assign]
    router._schedule_rewarm("research")
    assert scheduled == []
