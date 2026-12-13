"""Fixed failure-mode scenarios from real Arelis sessions + research labels."""

from __future__ import annotations

from arelis.eval.scenarios_chains import CHAIN_SCENARIOS
from arelis.eval.scenarios_core import CORE_SCENARIOS
from arelis.eval.scenarios_types import Scenario, _tool_call
from arelis.eval.scenarios_vision import VISION_SCENARIOS

SCENARIOS: list[Scenario] = [
    *CORE_SCENARIOS,
    *CHAIN_SCENARIOS,
    *VISION_SCENARIOS,
]

__all__ = [
    "CHAIN_SCENARIOS",
    "CORE_SCENARIOS",
    "SCENARIOS",
    "VISION_SCENARIOS",
    "Scenario",
    "_tool_call",
]
