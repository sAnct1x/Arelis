"""Wave 2 regression tests: Earth grounding, Overseer defensive swarm, and Memory UI."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFocusEvent

from arelis.ui.panels.memory import ActiveFactsPanel


def test_active_facts_panel_focus_selects_first_row(qt_app) -> None:
    panel = ActiveFactsPanel()
    panel.set_facts(
        [
            {"id": 1, "text": "First fact", "created_at": "2026-12-01"},
            {"id": 2, "text": "Second fact", "created_at": "2026-12-02"},
        ]
    )
    panel.show()
    qt_app.processEvents()
    panel.active_list.setCurrentRow(-1)
    panel.active_list.clearSelection()
    ev = QFocusEvent(QFocusEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason)
    panel.active_list.focusInEvent(ev)
    assert panel.active_list.currentRow() == 0
    assert len(panel.active_list.selectedItems()) == 1
    panel.close()


def test_sentinel_hive_boots_defensive_only_and_scales_harvesters_on_demand(
    tmp_path: Path,
) -> None:
    sentinel_dir = str(Path(__file__).resolve().parents[1] / "sentinel")
    if sentinel_dir not in sys.path:
        sys.path.insert(0, sentinel_dir)
    from sentinel.core.hive import SwarmHive
    from sentinel.paths import set_runtime_root

    set_runtime_root(tmp_path)
    try:
        hive = SwarmHive()
        snap = hive.world_snapshot()
        assert snap["metrics"]["by_caste"].get("harvester", 0) == 0
        assert snap["metrics"]["total_units"] == 10
        acquired = hive._acquire_unit("harvester")
        assert acquired.caste == "harvester"
        assert hive.world_snapshot()["metrics"]["by_caste"]["harvester"] == 1
    finally:
        set_runtime_root(None)
