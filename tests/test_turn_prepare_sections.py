from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import arelis.core.prompt_sections as sections
import arelis.core.turn_prepare as subject


def test_operating_and_delivery_sections_keep_the_volatile_tail_last(monkeypatch) -> None:
    class Store:
        pass

    monkeypatch.setattr(sections, "_wants_project_context", lambda **_: True)
    monkeypatch.setattr(sections, "standing_profile_prompt_line", lambda **_: "PROFILE")
    monkeypatch.setattr(sections, "contacts_prompt_line", lambda: "CONTACTS")
    monkeypatch.setattr(sections, "MemoryStore", Store)
    monkeypatch.setattr(sections, "episodes_prompt_line", lambda *_a, **_k: "EPISODES")
    monkeypatch.setattr(sections, "world_state_prompt_line", lambda *_a, **_k: "WORLD")
    monkeypatch.setattr(sections, "embodiment_prompt_line", lambda _config=None: "EMBODIMENT")
    monkeypatch.setattr(sections, "now_line", lambda _config=None: "NOW")
    monkeypatch.setattr(sections, "theme_line", lambda: "THEME")

    import arelis.talk_language as talk_language

    monkeypatch.setattr(talk_language, "reply_instruction", lambda _lang: "LANGUAGE")
    room = SimpleNamespace(prompt_block=lambda: "ROOM")
    workspace = SimpleNamespace(prompt_line=lambda: "WORKSPACE")
    location = SimpleNamespace(prompt_line=lambda: "LOCATION")
    loop = SimpleNamespace(
        config={
            "_workspace": workspace,
            "_location": location,
            "_reply_language": "test",
        },
        _expected_tools=set(),
        _active_facts_line=lambda: "FACTS",
        memory=SimpleNamespace(sink=Store()),
        tools=None,
    )
    messages = [
        {"role": "system", "content": "PERSONA"},
        {"role": "system", "content": "POLICY"},
    ]

    prefix = list(messages)
    tail: list[dict[str, str]] = []
    sections.append_stable_operating_context(prefix, loop, active_room=room)
    sections.append_stable_delivery_context(prefix, loop, speak=True)
    sections.append_volatile_operating_context(
        tail,
        loop,
        role="fast",
        model="model",
        skill_ids=[],
    )
    sections.append_clock(tail, loop)

    prefix_contents = [message["content"] for message in prefix]
    tail_contents = [message["content"] for message in tail]
    assert prefix_contents[:2] == ["PERSONA", "POLICY"]
    assert prefix_contents[2:8] == [
        "ROOM",
        "LOCATION",
        "PROFILE",
        "CONTACTS",
        "EPISODES",
        "EMBODIMENT",
    ]
    assert "conversation mode" in prefix_contents[8]
    assert prefix_contents[9:] == ["LANGUAGE", "THEME"]
    assert tail_contents == ["WORKSPACE", "WORLD", "NOW"]


@pytest.mark.asyncio
async def test_prepare_turn_wires_sections_expected_tools_budget_and_history(monkeypatch) -> None:
    start = subject._TurnStart(
        model="model",
        speak=False,
        agent_cfg={},
        ratio=4.0,
        research_mode=False,
        available_all={"weather"},
        active_room=None,
        available={"weather"},
        visible={"weather"},
    )
    loop = SimpleNamespace(
        persona="PERSONA",
        config={"llamacpp": {"default_cap": 4096}},
        memory=SimpleNamespace(messages=[]),
        _expected_tools=set(),
        _timer=None,
        _active_plan=None,
        tool_output_chars=100,
    )
    captured: dict[str, object] = {}

    def remember_turn_block(block):
        captured["block"] = list(block)

    loop.memory.remember_turn_block = remember_turn_block

    async def messages_for_turn(messages, budget, ratio, role, *, user_text, turn_tail=None):
        captured["history_args"] = (budget, ratio, role, user_text)
        # The block is stored on the user message now, not passed in turn_tail.
        # This fake has no history, so the block still sits just before the ask.
        del turn_tail
        tail = list(captured.get("block") or [])
        return [*messages, *tail, {"role": "user", "content": user_text}]

    loop._messages_for_turn = messages_for_turn
    loop.tools = SimpleNamespace(
        chat_tools=lambda names=None, *, param_hints=False: [{"name": "weather"}],
    )

    async def begin(*_args, **_kwargs):
        return start

    monkeypatch.setattr(subject, "_begin_turn", begin)
    monkeypatch.setattr(
        subject,
        "_reconstruct_turn_drafts",
        lambda *_: subject._TurnDrafts(None, None, None, False),
    )
    monkeypatch.setattr(
        subject,
        "static_system_prefix",
        lambda _persona: [
            {"role": "system", "content": "PERSONA"},
            {"role": "system", "content": "POLICY"},
        ],
    )
    monkeypatch.setattr(
        subject,
        "append_stopped_turn_note",
        lambda messages, _ask: messages.append({"role": "system", "content": "STOPPED"}),
    )

    def preflight(messages, loop, *_args, **_kwargs):
        loop._expected_tools.add("weather")
        messages.append({"role": "system", "content": "PREFLIGHT"})
        return ["weather"]

    monkeypatch.setattr(subject, "append_preflight_guidance", preflight)
    monkeypatch.setattr(subject, "select_skill_ids_detailed", lambda *_a, **_k: ([], False))
    monkeypatch.setattr(subject, "looks_like_closing_chitchat", lambda _text: False)
    monkeypatch.setattr(
        subject,
        "append_turn_goal",
        lambda messages, *_a, **_k: (
            messages.append({"role": "system", "content": "GOAL"})
            or SimpleNamespace(kind="weather")
        ),
    )

    def apply_expected(loop, available, **_kwargs):
        assert loop._expected_tools == {"weather"}
        return available, available

    monkeypatch.setattr(subject, "apply_expected", apply_expected)
    monkeypatch.setattr(subject, "disconnected_integration_reply", lambda **_: None)
    monkeypatch.setattr(
        subject,
        "append_plan_and_lessons",
        lambda messages, *_a, **_k: messages.append(
            {"role": "system", "content": "PLAN_LESSONS"}
        ),
    )
    monkeypatch.setattr(
        subject,
        "append_stable_operating_context",
        lambda messages, *_a, **_k: messages.append(
            {"role": "system", "content": "STABLE_OPERATING"}
        ),
    )
    monkeypatch.setattr(
        subject,
        "append_stable_delivery_context",
        lambda messages, *_a, **_k: messages.append(
            {"role": "system", "content": "STABLE_DELIVERY"}
        ),
    )
    monkeypatch.setattr(
        subject,
        "append_spoken_delivery_policy",
        lambda messages, *_a, **_k: (
            messages.append({"role": "system", "content": "SPOKEN_DELIVERY"})
            if _k.get("speak")
            else None
        ),
    )
    monkeypatch.setattr(
        subject,
        "append_volatile_operating_context",
        lambda messages, *_a, **_k: messages.append(
            {"role": "system", "content": "VOLATILE_OPERATING"}
        ),
    )
    monkeypatch.setattr(
        subject,
        "append_clock",
        lambda messages, *_a, **_k: messages.append(
            {"role": "system", "content": "CLOCK"}
        ),
    )

    async def fake_retrieve(_loop, _text):
        return "RETRIEVED"

    monkeypatch.setattr(subject, "memories_prompt_for_turn", fake_retrieve)
    monkeypatch.setattr(subject, "detect_exactness_need", lambda _text, **_k: captured.update(data_cell=_k.get("data_cell")) or SimpleNamespace(
        needs_web_evidence=False,
        needs_weather=False,
    ))
    monkeypatch.setattr(subject, "apply_research_web_need", lambda need, **_: need)
    monkeypatch.setattr(subject, "wants_fresh_page_ask", lambda _text: False)
    monkeypatch.setattr(subject, "should_offer_tools", lambda **_: True)
    monkeypatch.setattr(subject, "turn_expects_tool_round", lambda **_: True)

    def budget(num_ctx, **kwargs):
        captured["budget_args"] = (num_ctx, kwargs)
        return 1234

    monkeypatch.setattr(subject, "context_budget", budget)
    ctx = await subject.prepare_turn(loop, "hello", "fast", stopped_ask="old")

    assert ctx is not None
    assert captured["data_cell"] is False
    assert [message["content"] for message in ctx.messages] == [
        "PERSONA",
        "POLICY",
        "STABLE_OPERATING",
        "STABLE_DELIVERY",
        "STOPPED",
        "PREFLIGHT",
        "GOAL",
        "PLAN_LESSONS",
        "VOLATILE_OPERATING",
        "RETRIEVED",
        "CLOCK",
        "hello",
    ]
    assert captured["history_args"] == (1234, 4.0, "fast", "hello")
    num_ctx, kwargs = captured["budget_args"]
    assert num_ctx == 4096
    assert kwargs["schema_chars"] == len(json.dumps([{"name": "weather"}]))


def test_now_line_names_the_half_of_the_day(monkeypatch) -> None:
    from datetime import datetime

    import arelis.core.agent_loop as agent_loop

    fixed = {"when": datetime(2026, 9, 26, 2, 31)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return fixed["when"]
            else:
                return fixed["when"].replace(tzinfo=tz)

    monkeypatch.setattr(agent_loop, "datetime", Clock)
    assert "2:31 AM" in agent_loop.now_line()
    fixed["when"] = datetime(2026, 9, 26, 14, 31)
    assert "2:31 PM" in agent_loop.now_line()


def test_prefix_warmup_with_store_matches_turn1_stable_prefix(
    tmp_path, monkeypatch
) -> None:
    """Warmup with the session store includes episodes so Turn 1 matches byte-for-byte."""
    from arelis.core.agent_loop import static_system_prefix
    from arelis.llm.startup import prefix_warmup_for
    from arelis.memory.store import MemoryStore

    monkeypatch.setattr("arelis.config.load_persona", lambda _cfg: "PERSONA")
    monkeypatch.setattr("arelis.core.agent_loop.theme_line", lambda: "THEME")
    monkeypatch.setattr(
        sections, "standing_profile_prompt_line", lambda **_: "PROFILE"
    )
    monkeypatch.setattr(sections, "contacts_prompt_line", lambda: "CONTACTS")

    store = MemoryStore(tmp_path / "memory.db")
    try:
        store.add_episode("Checked Mars opposition timings.")
        tools = SimpleNamespace(chat_tools=lambda names=None, *, param_hints=False: [])
        config = {"llamacpp": {"default_cap": 32768}}

        warm = prefix_warmup_for(config, tools, store=store)
        assert warm is not None

        turn1 = list(static_system_prefix("PERSONA"))
        loop_like = SimpleNamespace(config=config, memory=SimpleNamespace(sink=store))
        sections.append_stable_operating_context(turn1, loop_like, active_room=None)
        sections.append_stable_delivery_context(turn1, loop_like, speak=False)

        assert warm.messages == turn1
        assert any("Checked Mars opposition timings." in m["content"] for m in warm.messages)
    finally:
        store.close()
