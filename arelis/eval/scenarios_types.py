"""Scenario dataclass and scripted-tool helper for eval board scenarios."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Scenario:
    id: str
    user: str
    # First tool call must be one of these (order of TOOL_START events).
    expect_tools: tuple[str, ...]
    # Tools that must NOT run this turn. The board had no way to say "and it
    # did not wander to scrape" until 2026-09-17, which is why a scenario could
    # hand over the right call and assert only that the right call happened.
    # An inverted scenario needs both halves: the redirect landed, and the
    # thing it redirected away from never ran.
    forbid_tools: tuple[str, ...] = ()
    # When True with multiple expect_tools, only the first call must be in the set
    # (OR). Default False keeps pipeline scenarios (search+scrape) requiring all.
    expect_tools_any: bool = False
    # Required arg keys on the first matching tool call.
    require_args: tuple[str, ...] = ()
    # Substring checks on args of the first matching expect tool (case-insensitive).
    expect_args: dict[str, str] = field(default_factory=dict)
    # Substrings that must NOT appear in the final answer if no successful tool.
    forbid_claim_if_no_tool: tuple[str, ...] = ()
    # When True, empty tool use is OK (exactness refuse paths).
    allow_no_tools: bool = False
    # Substrings that must appear in the final answer (case-insensitive).
    expect_answer_contains: tuple[str, ...] = ()
    # Substrings that must appear in any TOOL_RESULT output for the checked tool.
    expect_tool_result_contains: tuple[str, ...] = ()
    # Which tool's TOOL_RESULT to check (default: first of expect_tools, else scrape).
    expect_tool_result_tool: str = ""
    # When True/False, require/forbid truncation evidence on that TOOL_RESULT.
    expect_truncated: bool | None = None
    # Tools that must have gone through Allow (request_confirm) this scenario.
    expect_confirm_tools: tuple[str, ...] = ()
    # Merged into AgentLoop config["agent"] for this scenario.
    agent_config: dict[str, Any] = field(default_factory=dict)
    # Require a MODEL_SWITCH event with this reason (e.g. mid_turn_escalate).
    expect_model_switch_reason: str = ""
    # When set with expect_model_switch_reason, require payload role match.
    expect_escalate_to_role: str = ""
    # Stub tools that answer ok=False, so a scenario can test what the loop does
    # when the tool it routed to fails. Offline only; the live board uses real tools.
    failing_tools: tuple[str, ...] = ()
    # Tools removed from the offline registry, for "the tool does not exist this
    # turn" scenarios. Without this the route preinjects the stub and the
    # refusal path is never reached.
    absent_tools: tuple[str, ...] = ()
    # Skip the live model server matrix (scripted refuse / edge cases only).
    offline_only: bool = False
    # Research / FAMA-style failure class this guards.
    failure_class: str = ""
    # Scorecard bucket (tool_select, safety, research, …). Empty → derived.
    category: str = ""
    notes: str = ""
    # Optional scripted model rounds for offline CI (token / tool_calls).
    script: list[list[tuple[str, Any]]] = field(default_factory=list)


def _tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": name, "arguments": args},
    }
