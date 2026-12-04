"""Parity checks across groups, skills, tool_subset, compact_prompt, and tail pre-loading."""

from __future__ import annotations

import json

from arelis.core.compact_prompt import _SHORT_DESC, COMPACT_TOOL_POLICY
from arelis.core.skills import SKILL_CARDS, select_skill_ids
from arelis.core.tool_subset import SKILL_TOOLS
from arelis.core.tool_surface import session_tool_schemas
from arelis.tools.groups import CORE, GROUPS, match_groups
from arelis.tools.load_tools import preload_group_schemas


def _all_grouped_tools() -> set[str]:
    tools = set(CORE)
    for names in GROUPS.values():
        tools.update(names)
    return tools


def test_every_grouped_tool_has_short_desc_policy_and_skill_mapping() -> None:
    grouped = _all_grouped_tools()
    missing_short = sorted(grouped - set(_SHORT_DESC))
    missing_policy = sorted(t for t in grouped if t not in COMPACT_TOOL_POLICY)
    covered_by_skills = set().union(*SKILL_TOOLS.values())
    missing_skills = sorted(grouped - covered_by_skills)

    assert missing_short == []
    assert missing_policy == []
    assert missing_skills == []


def test_skill_cards_and_skill_tools_are_in_parity() -> None:
    assert set(SKILL_CARDS) == set(SKILL_TOOLS) - {"inspect_write"}


def test_new_skill_cards_select_and_honor_negative_hints() -> None:
    all_tools = _all_grouped_tools()

    assert "notes" in select_skill_ids("add a note to my desk notes: buy tea", available_tools=all_tools)
    assert "notes" not in select_skill_ids("show me the release notes", available_tools=all_tools)

    assert "remind" in select_skill_ids("remind me in 15 minutes to check the oven", available_tools=all_tools)
    remind_neg = select_skill_ids("every morning remind me to stretch", available_tools=all_tools)
    assert "schedule" in remind_neg
    assert "remind" not in remind_neg

    assert "pdf" in select_skill_ids("merge these pdf files together", available_tools=all_tools)
    assert "pdf" not in select_skill_ids("read this pdf for me", available_tools=all_tools)

    assert "sql" in select_skill_ids("run a sql query on memory.db", available_tools=all_tools)
    assert "transcribe" in select_skill_ids("transcribe this voice memo wav file", available_tools=all_tools)
    assert "data_cell" in select_skill_ids("inspect the photometry light curve in this fits file", available_tools=all_tools)

    assert "diagram" in select_skill_ids("draw a mermaid flowchart diagram", available_tools=all_tools)
    assert "diagram" not in select_skill_ids("draw a photorealistic portrait diagram", available_tools=all_tools)

    assert "run_task" in select_skill_ids("list project tasks and run lint", available_tools=all_tools)
    assert "run_task" not in select_skill_ids("run diagnostics", available_tools=all_tools)
    assert "run_task" not in select_skill_ids("add a task to my todo list", available_tools=all_tools)

    assert "contacts" in select_skill_ids("look up the phone number for Alice in my contacts", available_tools=all_tools)
    assert "watch" in select_skill_ids(
        "are we safe and are any open ports or lockouts showing on house watch?",
        available_tools=all_tools,
    )


def test_sentinel_skill_selects_with_any_single_sentinel_tool() -> None:
    ids = select_skill_ids(
        "check sentinel logs for harvester activity",
        available_tools={"sentinel_logs"},
    )
    assert "sentinel" in ids


def test_match_groups_hits_each_group_and_avoids_substring_false_positives() -> None:
    expected = {
        "images": "draw a mermaid flowchart",
        "comms": "check my gmail inbox",
        "calendar": "what is on my calendar today",
        "astro": "run a derivative and check solar horizons",
        "files": "query the sqlite database and csv",
        "code": "check git diff on this branch",
        "research": "open chrome browser and write a research report",
        "pc_home": "take a screenshot of my desktop window",
        "sentinel": "check sentinel swarm status",
    }
    assert set(expected) == set(GROUPS)
    for group, prompt in expected.items():
        assert group in match_groups(prompt), (group, prompt)

    # Substring boundaries: neither "digital" nor "legitimate" contains standalone "git"
    assert "code" not in match_groups("digital photo frame")
    assert "code" not in match_groups("legitimate question about clouds")


def test_preload_group_schemas_deduplicates_skips_missing_and_resets() -> None:
    from tests.test_tool_loading import _names, _registry

    reg = _registry("tail")

    # Frozen schemas in tail mode stay strictly [CORE..., load_tools]
    tail_specs = session_tool_schemas(reg, {"tool_loading": "tail"})
    assert _names(tail_specs)[-1] == "load_tools"
    assert set(_names(tail_specs)[:-1]) <= set(CORE)

    # First preload populates loaded_groups and emits valid JSON schema lines
    loaded1, lines1 = preload_group_schemas(reg, ["files", "code"])
    assert loaded1 == ["files", "code"]
    assert reg.loaded_groups == ["files", "code"]
    parsed_names = {
        json.loads(line)["function"]["name"] for line in lines1.splitlines() if line.strip()
    }
    assert "workspace" in parsed_names
    assert "git_info" in parsed_names

    # Second call with same groups is a no-op
    loaded2, lines2 = preload_group_schemas(reg, ["files", "code"])
    assert loaded2 == []
    assert lines2 == ""

    # Fresh chat reset=True clears stale loaded_groups and loads requested groups
    loaded3, lines3 = preload_group_schemas(reg, ["comms"], reset=True)
    assert loaded3 == ["comms"]
    assert reg.loaded_groups == ["comms"]
    assert "send_sms" in lines3

    # Unknown group or group with no registered tools is ignored cleanly
    empty_reg = _registry("tail")
    empty_reg._tools = {}  # type: ignore[attr-defined]
    if hasattr(empty_reg, "get"):
        orig_get = empty_reg.get
        empty_reg.get = lambda name: None if name in GROUPS["sentinel"] else orig_get(name)
        loaded4, lines4 = preload_group_schemas(empty_reg, ["not_a_group", "sentinel"])
        assert loaded4 == []
        assert lines4 == ""
