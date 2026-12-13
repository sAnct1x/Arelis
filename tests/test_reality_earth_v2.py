"""Tests for Earth Zone V2: SQLite cache, API budget guard, DVR record/scrub/rewind, tiles, and bridge."""

from __future__ import annotations

from pathlib import Path

from arelis.earth.v2_feeds import (
    EarthEntity,
    EarthFeedManager,
    EarthHttpCache,
    coast_entity,
)
from arelis.earth.v2_recorder import EarthDvrRecorder
from arelis.earth.v2_tiles import (
    altitude_to_zoom,
    lat_to_merc_y,
    lon_to_merc_x,
)
from arelis.ui.reality_earth_bridge import GLOBE_RADIUS, RealityEarthController, lla_to_q3d


def test_sqlite_http_cache_respects_ttl_and_budget(tmp_path: Path) -> None:
    cache = EarthHttpCache(tmp_path / "cache.sqlite")
    try:
        # Seed cache entry manually and verify offline hit + budget stats
        with cache._lock:
            cache._conn.execute(
                """
                INSERT INTO http_cache (cache_key, provider, url, etag, last_modified, fetched_unix, ttl_s, body)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "usgs_quakes:test",
                    "usgs_quakes",
                    "https://example.invalid",
                    '"abc"',
                    "",
                    9e12,
                    300.0,
                    b'{"ok":true}',
                ),
            )
            cache._conn.commit()
        data, status = cache.get_json(
            "usgs_quakes",
            "https://example.invalid",
            cache_key="usgs_quakes:test",
            allow_network=False,
        )
        assert status == "cache"
        assert data == {"ok": True}
        summary = cache.budget_summary()
        assert summary["cacheHits"] == 1
        assert summary["requestsToday"] == 0
        assert summary["hitPct"] == 100
    finally:
        cache.close()


def test_dvr_record_interpolate_rewind_and_trail(tmp_path: Path) -> None:
    dvr = EarthDvrRecorder(tmp_path / "dvr.sqlite", sample_interval_s=0.5)
    try:
        sid = dvr.start_session("Test Pass", unix_s=1000.0)
        e_t0 = EarthEntity(
            id="sat:25544",
            layer="iss",
            name="ISS (ZARYA)",
            lat=0.0,
            lon=179.0,
            alt_m=420_000.0,
            source="CelesTrak SGP4",
            timestamp=1000.0,
        )
        e_t1 = EarthEntity(
            id="sat:25544",
            layer="iss",
            name="ISS (ZARYA)",
            lat=10.0,
            lon=-179.0,
            alt_m=422_000.0,
            source="CelesTrak SGP4",
            timestamp=1010.0,
        )
        assert dvr.record_frame(1000.0, [e_t0], force=True)
        assert dvr.record_frame(1010.0, [e_t1], force=True)
        dvr.stop_session()

        sessions = dvr.list_sessions()
        assert len(sessions) == 1
        assert sessions[0]["id"] == sid
        assert sessions[0]["frameCount"] == 2
        assert sessions[0]["durationSec"] == 10.0

        # Midpoint interpolation must cross the antimeridian cleanly (+179 -> -179 => +/-180, not 0!)
        mid = dvr.entities_at(sid, 1005.0)
        assert len(mid) == 1
        assert abs(mid[0].lat - 5.0) < 1e-3
        assert abs(abs(mid[0].lon) - 180.0) < 1e-2
        assert abs(mid[0].alt_m - 421_000.0) < 1.0

        trail = dvr.entity_trail(sid, "sat:25544")
        assert len(trail) == 2
    finally:
        dvr.close()


def test_flight_coasting_and_gazetteer_offline(tmp_path: Path) -> None:
    e = EarthEntity(
        id="flights:abc",
        layer="flights",
        name="UAL123",
        lat=40.0,
        lon=-74.0,
        alt_m=10_000.0,
        speed_mps=250.0,
        heading_deg=90.0,
        source="adsb.lol",
        timestamp=1000.0,
    )
    coasted = coast_entity(e, 1020.0)
    assert coasted.lon > e.lon
    assert abs(coasted.lat - e.lat) < 0.05

    mgr = EarthFeedManager(EarthHttpCache(tmp_path / "c.sqlite"), allow_network=False)
    try:
        hits = mgr.search_places("tokyo")
        assert hits and hits[0]["name"] == "Tokyo"
        coord_hits = mgr.search_places("35.5, 139.7")
        assert coord_hits and abs(coord_hits[0]["lat"] - 35.5) < 1e-6
    finally:
        mgr.close()


def test_lla_to_q3d_matches_sphere_orientation() -> None:
    # North pole -> +Y
    x, y, z = lla_to_q3d(90.0, 0.0, 0.0)
    assert y > GLOBE_RADIUS and abs(x) < 1e-3 and abs(z) < 1e-3
    # Prime meridian (0, 0) -> +Z
    x, y, z = lla_to_q3d(0.0, 0.0, 0.0)
    assert z > GLOBE_RADIUS and abs(x) < 1e-3 and abs(y) < 1e-3
    # +90E (0, 90) -> +X
    x, y, z = lla_to_q3d(0.0, 90.0, 0.0)
    assert x > GLOBE_RADIUS and abs(y) < 1e-3 and abs(z) < 1e-3


def test_mercator_and_zoom_math() -> None:
    assert abs(lon_to_merc_x(0.0) - 0.5) < 1e-6
    assert abs(lat_to_merc_y(0.0) - 0.5) < 1e-6
    assert altitude_to_zoom(14000.0, "satellite") == 0
    assert altitude_to_zoom(14000.0, "dark") == 3
    assert altitude_to_zoom(40.0, "satellite") == 10
    assert altitude_to_zoom(8.0, "streets") == 12


def test_controller_dvr_lifecycle_offline(tmp_path: Path, qapp) -> None:
    ctrl = RealityEarthController(
        allow_network=False,
        cache_path=tmp_path / "cache.sqlite",
        dvr_path=tmp_path / "dvr.sqlite",
        tiles_dir=tmp_path / "tiles",
    )
    try:
        assert ctrl.mode == "live"
        assert ctrl.basemap == "satellite"
        ctrl.setBasemap("dark")
        assert ctrl.basemap == "dark"
        assert ctrl.styleMode == 1.0

        # Seed two frames into DVR and enter replay + scrub
        sid = ctrl._dvr.start_session("Unit Test", unix_s=2000.0)
        ctrl._dvr.record_frame(
            2000.0,
            [
                EarthEntity(
                    id="usgs:1",
                    layer="quakes",
                    name="M5.2 Pacific",
                    lat=10.0,
                    lon=140.0,
                    magnitude=5.2,
                    source="USGS",
                    timestamp=2000.0,
                )
            ],
            force=True,
        )
        ctrl._dvr.record_frame(
            2010.0,
            [
                EarthEntity(
                    id="usgs:1",
                    layer="quakes",
                    name="M5.2 Pacific",
                    lat=10.0,
                    lon=140.0,
                    magnitude=5.2,
                    source="USGS",
                    timestamp=2010.0,
                )
            ],
            force=True,
        )
        ctrl._dvr.stop_session()
        ctrl.enterDvrSession(sid)
        assert ctrl.mode == "dvr"
        ctrl.scrubDvr(0.5)
        assert abs(ctrl.dvrProgress - 0.5) < 1e-3
        assert ctrl.entityCount == 1
        ctrl.setDvrRate(-5.0)
        assert ctrl.dvrRateLabel == "-5x"
        ctrl.returnToLive()
        assert ctrl.mode == "live"
        # Scrubbing from live mode auto-enters the latest recorded session.
        ctrl.scrubDvr(0.5)
        assert ctrl.mode == "dvr"
        assert abs(ctrl.dvrProgress - 0.5) < 1e-3
        ctrl.returnToLive()
        assert ctrl.mode == "live"
    finally:
        ctrl.shutdown()


def test_3d_buildings_extrusion_and_watch_zones(tmp_path: Path) -> None:
    from arelis.earth.v2_buildings import build_extruded_mesh
    from arelis.earth.v2_intel import EarthWatchZoneStore, watch_zone_ring_points

    footprint = [
        (40.7128, -74.0060),
        (40.7132, -74.0060),
        (40.7132, -74.0055),
        (40.7128, -74.0055),
    ]
    verts = build_extruded_mesh([(footprint, 180.0)])
    # 4 walls * 6 verts + 4 roof tris * 3 verts = 36 vertices x 9 floats
    assert verts.shape == (36, 9)
    assert verts.dtype.name == "float32"

    store = EarthWatchZoneStore(tmp_path / "watch.sqlite")
    try:
        z = store.add_zone("Manhattan", 40.7128, -74.0060, 25.0, layers=("flights", "quakes"))
        assert z.name == "Manhattan"
        alerts = store.evaluate(
            [
                EarthEntity(
                    id="flights:1",
                    layer="flights",
                    name="DAL100",
                    lat=40.72,
                    lon=-74.01,
                    source="adsb.lol",
                ),
                EarthEntity(
                    id="flights:2",
                    layer="flights",
                    name="FAR999",
                    lat=35.67,
                    lon=139.65,
                    source="adsb.lol",
                ),
            ]
        )
        assert len(alerts) == 1
        assert alerts[0]["count"] == 1
        assert "1 flights" in alerts[0]["summary"]
        ring = watch_zone_ring_points(40.7128, -74.0060, 25.0, steps=32)
        assert len(ring) == 33
        assert store.remove_zone(z.id)
        assert store.list_zones() == []
    finally:
        store.close()


def test_arelis_earth_tool_drives_live_v2_controller(tmp_path: Path, qapp) -> None:
    import asyncio

    from arelis.tools.earth_tool import EarthTool

    ctrl = RealityEarthController(
        allow_network=False,
        cache_path=tmp_path / "cache.sqlite",
        dvr_path=tmp_path / "dvr.sqlite",
        tiles_dir=tmp_path / "tiles",
    )
    tool = EarthTool()
    try:
        res_fly = asyncio.run(tool.run(action="goto", query="Tokyo"))
        assert res_fly.ok and res_fly.data["v2"] is True and res_fly.data["name"] == "Tokyo"

        res_layer = asyncio.run(tool.run(action="layer", layer="cameras", on=True))
        assert res_layer.ok and ctrl._layers["cameras"] is True

        res_bm = asyncio.run(tool.run(action="basemap", query="dark"))
        assert res_bm.ok and ctrl.basemap == "dark"

        res_wz = asyncio.run(tool.run(action="watch", query="New York", radius_km=30.0))
        assert res_wz.ok and len(ctrl.watchZones) == 1

        res_rec = asyncio.run(tool.run(action="record", kind="dvr", on=True))
        assert res_rec.ok and ctrl.dvrRecording is True
        res_stop = asyncio.run(tool.run(action="record", kind="dvr", on=False))
        assert res_stop.ok and ctrl.dvrRecording is False

        res_status = asyncio.run(tool.run(action="status"))
        assert res_status.ok and res_status.data["v2"] is True
    finally:
        ctrl.shutdown()


def test_vessel_coasting_and_camera_zoom_gating(tmp_path: Path) -> None:
    from arelis.earth.v2_cameras import fetch_global_viewport_cameras

    ship = EarthEntity(
        id="ais:123456789",
        layer="vessels",
        name="EVER GIVEN",
        lat=51.0,
        lon=1.5,
        speed_mps=8.0,
        heading_deg=45.0,
        source="AISStream",
        timestamp=1000.0,
    )
    moved = coast_entity(ship, 1060.0)
    assert moved.lat > ship.lat and moved.lon > ship.lon

    cache = EarthHttpCache(tmp_path / "cam.sqlite")
    try:
        cams, st = fetch_global_viewport_cameras(
            cache, 40.75, -73.98, alt_km=2000.0, allow_network=False
        )
        assert cams == [] and st == "zoom_in"
    finally:
        cache.close()
