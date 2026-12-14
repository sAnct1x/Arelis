"""Wave 2 regression tests: Earth grounding, Overseer defensive swarm, and Memory UI."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QFocusEvent

from arelis.earth.v2_buildings import GLOBE_RADIUS, build_extruded_mesh, sphere_mesh_surface_vec
from arelis.ui.panels.memory import ActiveFactsPanel
from arelis.ui.reality_earth_model import lla_to_q3d


def test_sphere_mesh_surface_vec_and_neutral_buildings() -> None:
    # NYC midpoint falls inside a 256x128 mesh quad whose chord sits inward of R=500.0
    lat, lon = 40.7128, -74.0060
    surf = sphere_mesh_surface_vec(lat, lon, radius=GLOBE_RADIUS)
    chord_r = float(np.linalg.norm(surf))
    assert 499.95 < chord_r < GLOBE_RADIUS

    poly = [
        (40.7125, -74.0062),
        (40.7125, -74.0058),
        (40.7130, -74.0058),
        (40.7130, -74.0062),
    ]
    verts = build_extruded_mesh([(poly, 45.0)])
    assert verts.shape[0] > 0 and verts.shape[1] == 9
    # Neutral slate colors (R/G/B close to each other, not saturated blue)
    r, g, b = float(verts[0, 6]), float(verts[0, 7]), float(verts[0, 8])
    assert b - r <= 0.12
    assert r >= 0.40 and g >= 0.40


def test_lla_to_q3d_surface_pin_stays_flush_with_mesh() -> None:
    lat, lon = 40.7128, -74.0060
    surf = sphere_mesh_surface_vec(lat, lon, radius=GLOBE_RADIUS)
    px, py, pz = lla_to_q3d(lat, lon, 0.0)
    dist = math.dist((px, py, pz), (float(surf[0]), float(surf[1]), float(surf[2])))
    # Flush surface pin lift (0.004 scene units ~ 50m, instead of the old 15.9 km float)
    assert abs(dist - 0.004) < 0.001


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
