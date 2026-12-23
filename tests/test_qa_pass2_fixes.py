"""Regression tests for bugs caught by the novel 150-prompt QA benchmark (2026-12-22)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from arelis.core.claims_detectors import detect_analyze_ask, detect_exactness_need
from arelis.core.intent_catalog import DIAGNOSTICS, WATCH, weather_intent_matches
from arelis.core.sms_complete import parse_sms_utterance, sms_intent_this_turn
from arelis.core.turn_scratch import close_tools_after_progress
from arelis.tools.analyze import AnalyzeTool
from arelis.tools.cas_parse import parse_cas_expr
from arelis.tools.sql_query import SqlTool


def test_sms_does_not_steal_quoted_or_printed_text_ask() -> None:
    prompt = "Examine work/color_grid.png visually and quote the text printed near the bottom."
    assert parse_sms_utterance(prompt) is None
    assert sms_intent_this_turn(prompt) is False
    # Real SMS asks still match.
    assert sms_intent_this_turn("text my wife saying I am on my way") is True


def test_room_temperature_does_not_trigger_weather() -> None:
    prompt = (
        "Cite the 2021 Science paper proving room-temperature superconductivity "
        "in pure copper at CERN."
    )
    assert weather_intent_matches(prompt) is False
    assert "weather" not in detect_exactness_need(prompt).kinds
    # Real weather asks still trigger.
    assert weather_intent_matches("what is the temperature in Denver today?") is True


def test_run_task_manifest_json_does_not_trigger_analyze() -> None:
    prompt = "List what project tasks are defined in arelis-tasks.json using run_task."
    assert detect_analyze_ask(prompt) is False
    assert detect_analyze_ask("Summarize work/inventory.csv with analyze.") is True


def test_diagnostics_and_watch_intent_matching() -> None:
    assert DIAGNOSTICS.matches("Run diagnostics on tests/test_calculator.py and report pass count.")
    assert DIAGNOSTICS.matches("Check tests/test_cas.py using diagnostics.")
    assert WATCH.matches("Inspect active network listeners and inbound watch traffic right now.")
    assert not WATCH.matches("Let's watch a movie tonight.")


def test_close_tools_after_progress_holds_unfinished_mutations() -> None:
    assert (
        close_tools_after_progress(
            missing_kinds=set(),
            owed=[],
            text="Edit work/patch_demo.txt to change status=pending to status=verified.",
            trace=[{"tool": "workspace", "args": {"action": "read"}}],
        )
        is False
    )
    assert (
        close_tools_after_progress(
            missing_kinds=set(),
            owed=[],
            text="Check Miami high, convert to Celsius, and save a brief markdown summary titled Miami High Brief.",
            trace=[{"tool": "weather", "args": {}}, {"tool": "units", "args": {}}],
        )
        is False
    )
    assert (
        close_tools_after_progress(
            missing_kinds=set(),
            owed=[],
            text="OCR work/receipt_scan.png, add a 15% tip, and add a note titled Receipt Tip.",
            trace=[{"tool": "ocr", "args": {}}, {"tool": "calculator", "args": {}}],
        )
        is False
    )
    # Single-step calculator still closes cleanly.
    assert (
        close_tools_after_progress(
            missing_kinds=set(),
            owed=[],
            text="What is 18.5% of 840?",
            trace=[{"tool": "calculator", "args": {}}],
        )
        is True
    )


def test_cas_parse_ode_prime_with_explicit_variable() -> None:
    expr = parse_cas_expr("y'(x) + 3*y(x) = 0")
    assert "Derivative(y(x), x)" in str(expr)
    expr2 = parse_cas_expr("y''(t) + 4*y(t) = 0")
    assert "Derivative(y(t), (t, 2))" in str(expr2)


def test_analyze_group_by_rejects_explicit_agg_without_on(tmp_path: Path) -> None:
    csv_path = tmp_path / "inv.csv"
    csv_path.write_text("warehouse,qty\nalpha,120\nalpha,80\nbravo,200\n", encoding="utf-8")
    tool = AnalyzeTool([str(tmp_path)])
    res = asyncio.run(tool.run(path="inv.csv", action="query", group_by="warehouse", agg="sum"))
    assert not res.ok
    assert "requires on=" in res.output
    # Alias `values` maps to `on` cleanly.
    res_ok = asyncio.run(
        tool.run(path="inv.csv", action="query", group_by="warehouse", agg="sum", values="qty")
    )
    assert res_ok.ok and "200" in res_ok.output


def test_sql_multi_csv_join(tmp_path: Path) -> None:
    (tmp_path / "inv.csv").write_text("warehouse,qty\nalpha,120\nbravo,200\n", encoding="utf-8")
    (tmp_path / "map.csv").write_text("warehouse,city\nalpha,Austin\nbravo,Denver\n", encoding="utf-8")
    tool = SqlTool([str(tmp_path)])
    res = asyncio.run(
        tool.run(
            path="inv.csv, map.csv",
            sql="SELECT m.city, SUM(i.qty) AS total FROM inv i JOIN map m ON i.warehouse = m.warehouse WHERE m.city = 'Denver' GROUP BY m.city",
        )
    )
    assert res.ok, res.output
    assert "200" in res.output and "Denver" in res.output
