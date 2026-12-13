"""Regression tests for live-matrix routing, exactness, and ledger fixes."""

from __future__ import annotations

from arelis.core.claims_detectors import detect_exactness_need
from arelis.core.evidence import EvidenceLedger
from arelis.core.loop_helpers_routing import (
    disconnected_integration_reply,
    is_local_reminder_ask,
)


def test_local_reminder_ask_is_not_hijacked_by_disconnected_calendar() -> None:
    prompt = "Remind me in 700 minutes to hydrate, then list my pending reminders, then cancel that reminder."
    assert is_local_reminder_ask(prompt)
    reply = disconnected_integration_reply(
        expected=set(),
        available={"remind", "tasks", "notes"},
        want_calendar=True,
        text=prompt,
    )
    assert reply is None
    # Explicit calendar asks still return the Google Calendar setup message.
    cal_prompt = "Cancel my calendar meeting tomorrow."
    assert not is_local_reminder_ask(cal_prompt)
    cal_reply = disconnected_integration_reply(
        expected=set(),
        available={"remind", "tasks"},
        want_calendar=True,
        text=cal_prompt,
    )
    assert cal_reply is not None and "Google is connected" in cal_reply


def test_plot_and_document_csv_asks_do_not_require_analyze_warrant() -> None:
    hist = detect_exactness_need("Plot a histogram of the revenue column in work/sales.csv.")
    assert "plot" in hist.kinds
    assert "analyze" not in hist.kinds

    bar = detect_exactness_need(
        "Draw a bar chart from work/sales.csv with the region column as categories and revenue as values."
    )
    assert "plot" in bar.kinds
    assert "analyze" not in bar.kinds

    csv_doc = detect_exactness_need(
        "Create a CSV document titled Matrix Doc Csv with header name,score and rows ann,90 and bo,85."
    )
    assert "document" in csv_doc.kinds
    assert "analyze" not in csv_doc.kinds

    xlsx_doc = detect_exactness_need(
        "Create an Excel spreadsheet titled Matrix Doc Xlsx with header item,qty and rows apple,3 and pear,7."
    )
    assert "document" in xlsx_doc.kinds
    assert "analyze" not in xlsx_doc.kinds

    # Explicit analysis + plot still keeps analyze warrant.
    chain = detect_exactness_need(
        "Using analyze, find total revenue per region in work/sales.csv, then plot a bar chart."
    )
    assert "plot" in chain.kinds
    assert "analyze" in chain.kinds


def test_browser_pdf_records_document_warrant() -> None:
    ledger = EvidenceLedger()
    ledger.record_tool(
        "browser",
        ok=True,
        output="Saved tab PDF tab.pdf\nSaved: outputs/documents/tab.pdf",
        data={"action": "pdf", "path": "outputs/documents/tab.pdf"},
        args={"action": "pdf"},
    )
    assert ledger.has_ok("document")
    assert ledger.missing_kinds(("document",)) == []
