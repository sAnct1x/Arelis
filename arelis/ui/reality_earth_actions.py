"""Camera, basemap, search, DVR, and MP4 actions for RealityEarthController."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from arelis.earth.v2_feeds import EARTH_PLACES
from arelis.earth.v2_tiles import TILE_STYLES

if TYPE_CHECKING:
    from arelis.ui.reality_earth_bridge import RealityEarthController


def local_place_matches(query: str) -> list[dict[str, Any]] | None:
    """Fast synchronous local gazetteer / lat-lon check (never touches network)."""
    q = (query or "").strip().lower()
    if not q:
        return list(EARTH_PLACES[:8])
    hits = [
        p for p in EARTH_PLACES if q in p["name"].lower() or q in p["region"].lower()
    ]
    if hits:
        return hits[:8]
    if "," in q:
        parts = [p.strip() for p in q.split(",", 1)]
        try:
            lat, lon = float(parts[0]), float(parts[1])
            if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                return [
                    {
                        "name": f"{lat:.3f}, {lon:.3f}",
                        "region": "Coordinates",
                        "lat": lat,
                        "lon": lon,
                        "alt_km": 40.0,
                    }
                ]
        except ValueError:
            pass
    return None


def update_camera_view(
    ctrl: RealityEarthController, lat: float, lon: float, alt_km: float
) -> None:
    ctrl._cam_lat = float(lat)
    ctrl._cam_lon = float(lon)
    ctrl._cam_alt_km = float(alt_km)
    if ctrl._basemap == "satellite" and ctrl._cam_alt_km > 4500.0:
        if ctrl._patch_enabled or ctrl._bg_patch_enabled:
            ctrl._patch_enabled = False
            ctrl._bg_patch_enabled = False
            ctrl._tile_info = "2K Base Globe"
            ctrl.tilePatchChanged.emit()
    else:
        ctrl._tiles.request_patch(ctrl._basemap, ctrl._cam_lat, ctrl._cam_lon, ctrl._cam_alt_km)
    if ctrl._show_radar:
        ctrl._radar.request_radar(ctrl._cam_lat, ctrl._cam_lon, ctrl._cam_alt_km)
    # Stream worldwide OSM 3D extruded buildings when zoomed into a city (<18 km)
    if ctrl._show_buildings and ctrl._cam_alt_km <= 18.0:
        cell = (round(ctrl._cam_lat / 0.014), round(ctrl._cam_lon / 0.014))
        if cell != ctrl._building_cell and not ctrl._building_inflight:
            ctrl._building_inflight = True
            ctrl._building_cell = cell
            ctrl._feeds._pool.submit(ctrl._load_buildings_bg, ctrl._cam_lat, ctrl._cam_lon)
    elif ctrl._building_count > 0 and ctrl._cam_alt_km > 35.0:
        if ctrl._buildings_geom is not None:
            import numpy as np

            ctrl._buildings_geom.set_triangles(np.zeros((0, 9), dtype=np.float32))
        ctrl._building_count = 0
        ctrl._building_cell = None
        ctrl.buildingsChanged.emit()


def set_basemap(ctrl: RealityEarthController, style: str) -> None:
    if style not in TILE_STYLES or style == ctrl._basemap:
        return
    ctrl._basemap = style
    ctrl.basemapChanged.emit()
    if style == "satellite" and ctrl._cam_alt_km > 4500.0:
        ctrl._patch_enabled = False
        ctrl._bg_patch_enabled = False
        ctrl._tile_info = "2K Base Globe"
        ctrl.tilePatchChanged.emit()
    else:
        # Keep previous basemap tiles visible until the new basemap finishes stitching
        ctrl._tiles.request_patch(ctrl._basemap, ctrl._cam_lat, ctrl._cam_lon, ctrl._cam_alt_km)
    if ctrl._show_radar:
        ctrl._radar.request_radar(ctrl._cam_lat, ctrl._cam_lon, ctrl._cam_alt_km)


def toggle_dvr_record(ctrl: RealityEarthController) -> None:
    if ctrl._dvr.recording:
        ctrl._dvr.stop_session()
    else:
        ctrl._dvr.start_session(unix_s=time.time())
        if ctrl._latest_entities:
            ctrl._dvr.record_frame(
                time.time(), list(ctrl._latest_entities.values()), force=True
            )
    ctrl._dvr_sessions = ctrl._dvr.list_sessions()
    ctrl.dvrChanged.emit()


def enter_dvr_session(ctrl: RealityEarthController, session_id: int) -> None:
    bounds = ctrl._dvr.session_bounds(int(session_id))
    if bounds is None:
        return
    ctrl._mode = "dvr"
    ctrl._dvr_session_id = int(session_id)
    ctrl._dvr_start_unix, ctrl._dvr_end_unix = bounds
    ctrl._dvr_cursor_unix = ctrl._dvr_start_unix
    ctrl._dvr_rate = 1.0
    ctrl.dvrChanged.emit()
    ctrl._tick()


def scrub_dvr(ctrl: RealityEarthController, fraction: float) -> None:
    if ctrl._mode != "dvr":
        sessions = ctrl._dvr.list_sessions(limit=1)
        if not sessions:
            return
        sid = int(sessions[0]["id"])
        bounds = ctrl._dvr.session_bounds(sid)
        if bounds is None:
            return
        ctrl._mode = "dvr"
        ctrl._dvr_session_id = sid
        ctrl._dvr_start_unix, ctrl._dvr_end_unix = bounds
        ctrl._dvr_rate = 0.0
    if ctrl._dvr_end_unix <= ctrl._dvr_start_unix:
        ctrl._dvr_cursor_unix = ctrl._dvr_start_unix
    else:
        f = max(0.0, min(1.0, float(fraction)))
        ctrl._dvr_cursor_unix = ctrl._dvr_start_unix + f * (
            ctrl._dvr_end_unix - ctrl._dvr_start_unix
        )
    ctrl.dvrChanged.emit()
    ctrl._tick()


def set_dvr_rate(ctrl: RealityEarthController, rate: float) -> None:
    if ctrl._mode != "dvr":
        # If user clicks rewind in live mode and a recorded session exists,
        # enter the latest session at its end.
        if float(rate) < 0.0:
            sessions = ctrl._dvr.list_sessions(limit=1)
            if sessions:
                sid = int(sessions[0]["id"])
                bounds = ctrl._dvr.session_bounds(sid)
                if bounds is not None:
                    ctrl._mode = "dvr"
                    ctrl._dvr_session_id = sid
                    ctrl._dvr_start_unix, ctrl._dvr_end_unix = bounds
                    ctrl._dvr_cursor_unix = ctrl._dvr_end_unix
                    ctrl._dvr_rate = float(rate)
                    ctrl.dvrChanged.emit()
                    return
        return
    ctrl._dvr_rate = max(-60.0, min(60.0, float(rate)))
    ctrl.dvrChanged.emit()


def return_to_live(ctrl: RealityEarthController) -> None:
    ctrl._mode = "live"
    ctrl._dvr_rate = 1.0
    ctrl._sim_unix = time.time()
    ctrl.dvrChanged.emit()
    ctrl._tick()


def toggle_mp4_record(ctrl: RealityEarthController) -> None:
    if ctrl._mp4_recording:
        saved = ctrl._video.stop()
        ctrl._mp4_recording = False
        ctrl._mp4_elapsed = "00:00"
        if saved is not None and saved.exists():
            ctrl._last_mp4_path = str(saved)
        ctrl.mp4Changed.emit()
        return
    if not ctrl._ffmpeg_available or ctrl._view_grabber is None:
        return
    try:
        img = ctrl._view_grabber()
        if img is None or img.isNull():
            return
        out = ctrl._video.start(img.width(), img.height(), stem="earth")
        ctrl._mp4_recording = True
        ctrl._last_mp4_path = str(out)
        ctrl._mp4_elapsed = "00:00"
        ctrl.mp4Changed.emit()
    except Exception:  # fail-soft on optional bridge/MP4 callback
        ctrl._mp4_recording = False
        ctrl.mp4Changed.emit()
