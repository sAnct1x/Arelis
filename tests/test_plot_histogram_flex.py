"""Tests for histogram column/inline flexibility in plot_series."""

from __future__ import annotations

from pathlib import Path

from arelis.tools.plot_series import build_histogram_series
from arelis.workspace import RootEntry, WorkspaceRoots


def test_build_histogram_series_accepts_x_count_and_inline_xs(tmp_path: Path) -> None:
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text("region,revenue\nnorth,100\nsouth,250\neast,150\n", encoding="utf-8")
    ws = WorkspaceRoots([RootEntry(name="work", path=tmp_path, read_only=False)])

    vals1, label1, _ = build_histogram_series(ws, {"path": "sales.csv", "x": "revenue"})
    assert list(vals1) == [100.0, 250.0, 150.0]
    assert label1 == "revenue"

    vals2, label2, _ = build_histogram_series(
        ws, {"path": "sales.csv", "x": "revenue", "y": "count"}
    )
    assert list(vals2) == [100.0, 250.0, 150.0]
    assert label2 == "revenue"

    vals3, label3, src3 = build_histogram_series(ws, {"xs": "10,20,30"})
    assert list(vals3) == [10.0, 20.0, 30.0]
    assert label3 == "count"
    assert src3 == "inline"
