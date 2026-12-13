"""Frame sync, entity budgeting, track geometry, and formatting for RealityEarthController."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from arelis.earth.v2_feeds import LAYER_COLOR, LAYER_SPECS, EarthEntity
from arelis.earth.v2_intel import watch_zone_ring_points
from arelis.ui.reality_earth_model import _hex_to_rgba, _subsolar_vec3, lla_to_q3d
from arelis.ui.reality_geom import build_orbit_line_buffer

if TYPE_CHECKING:
    from arelis.ui.reality_earth_bridge import RealityEarthController


def rebuild_layer_list(ctrl: RealityEarthController) -> None:
    snap = ctrl._feeds.status_snapshot()
    counts = snap.get("layerCounts") or {}
    statuses = snap.get("layerStatus") or {}
    rows: list[dict[str, Any]] = []
    for spec in LAYER_SPECS:
        lid = spec["id"]
        rows.append(
            {
                "id": lid,
                "label": spec["label"],
                "color": spec["color"],
                "source": spec["source"],
                "enabled": bool(ctrl._layers.get(lid, False)),
                "count": int(counts.get(lid, 0)),
                "status": str(statuses.get(lid, "idle")),
            }
        )
    ctrl._layer_list = rows
    ctrl._api_summary = f"Cache {snap['hitPct']}% · {snap['requestsToday']} req"
    ctrl._api_providers = list(snap.get("providers") or [])
    ctrl.layersChanged.emit()


def format_entity_info(ent: EarthEntity) -> dict[str, Any]:
    img_url = str(ent.meta.get("image_url") or "")
    vid_url = str(ent.meta.get("video_url") or "")
    clean_meta = ", ".join(
        f"{k}: {v}"
        for k, v in ent.meta.items()
        if v not in ("", None) and k not in {"image_url", "video_url", "refresh_s"}
    )
    return {
        "id": ent.id,
        "name": ent.name,
        "layer": ent.layer,
        "color": LAYER_COLOR.get(ent.layer, "#5CE1E6"),
        "lat": f"{ent.lat:.4f}°",
        "lon": f"{ent.lon:.4f}°",
        "alt": f"{ent.alt_m / 1000.0:.1f} km" if ent.alt_m >= 1000.0 else f"{int(ent.alt_m)} m",
        "speed": f"{ent.speed_mps * 3.6:.0f} km/h" if ent.speed_mps > 0.5 else "Stationary",
        "heading": f"{ent.heading_deg:.0f}°" if ent.speed_mps > 0.5 else "—",
        "source": ent.source,
        "meta": clean_meta,
        "imageUrl": img_url,
        "videoUrl": vid_url,
    }


def update_tracks_geometry(ctrl: RealityEarthController) -> None:
    if ctrl._tracks_geom is None:
        return
    orbits: list[dict[str, Any]] = []
    # Always draw ISS orbital track if ISS layer is on
    iss_ent = next((e for e in ctrl._latest_entities.values() if e.layer == "iss"), None)
    if iss_ent is not None:
        pts = ctrl._feeds.satellite_orbit_points(iss_ent.id, ctrl._sim_unix, steps=96)
        if len(pts) >= 2:
            orbits.append(
                {
                    "points": [lla_to_q3d(la, lo, al) for la, lo, al in pts],
                    "color": _hex_to_rgba("#5CE1E6", 0.58),
                }
            )
    # If another satellite or DVR entity is selected, draw its orbit/trail
    if ctrl._selected_id and (iss_ent is None or ctrl._selected_id != iss_ent.id):
        if ctrl._selected_id.startswith("sat:"):
            pts = ctrl._feeds.satellite_orbit_points(ctrl._selected_id, ctrl._sim_unix, steps=96)
            if len(pts) >= 2:
                orbits.append(
                    {
                        "points": [lla_to_q3d(la, lo, al) for la, lo, al in pts],
                        "color": _hex_to_rgba("#89B4FA", 0.70),
                    }
                )
        elif ctrl._mode == "dvr" and ctrl._dvr_session_id > 0:
            pts = ctrl._dvr.entity_trail(
                ctrl._dvr_session_id, ctrl._selected_id, up_to_unix=ctrl._sim_unix
            )
            if len(pts) >= 2:
                orbits.append(
                    {
                        "points": [lla_to_q3d(la, lo, al) for la, lo, al in pts],
                        "color": _hex_to_rgba("#F9E2AF", 0.85),
                    }
                )
    # Draw glowing 3D TeleGeography submarine fiber-optic cables when Internet layer is on
    if ctrl._layers.get("internet"):
        for cable in ctrl._feeds.subsea_cable_polylines():
            if len(cable) >= 2:
                orbits.append(
                    {
                        "points": [lla_to_q3d(la, lo, al) for la, lo, al in cable],
                        "color": _hex_to_rgba("#CBA6F7", 0.48),
                    }
                )
    # Draw glowing tactical geodesic rings for all active Arelis Watch Zones
    for z in ctrl._watch.list_zones():
        ring = watch_zone_ring_points(z.lat, z.lon, z.radius_km, steps=64)
        orbits.append(
            {
                "points": [lla_to_q3d(la, lo, al) for la, lo, al in ring],
                "color": _hex_to_rgba("#FF9F43", 0.82),
            }
        )
    buf = build_orbit_line_buffer(orbits)
    ctrl._tracks_geom.set_segments(buf)


def _sync_viewport_entities(
    ctrl: RealityEarthController, entities: list[EarthEntity]
) -> None:
    clat, clon = ctrl._cam_lat, ctrl._cam_lon

    def _dist2(ent: EarthEntity) -> float:
        dlon = ((ent.lon - clon + 540.0) % 360.0) - 180.0
        return (ent.lat - clat) ** 2 + dlon**2

    by_layer: dict[str, list[EarthEntity]] = {}
    for e in entities:
        by_layer.setdefault(e.layer, []).append(e)
    caps = {
        "iss": 4,
        "satellites": 40,
        "flights": 70,
        "military": 40,
        "cameras": 45,
        "vessels": 45,
        "internet": 35,
        "quakes": 50,
        "events": 40,
        "weather": 20,
    }
    picked: list[EarthEntity] = []
    for lid, items in by_layer.items():
        if lid in {
            "flights",
            "military",
            "cameras",
            "vessels",
            "internet",
            "events",
            "weather",
        }:
            items.sort(key=_dist2)
        elif lid == "quakes":
            items.sort(key=lambda e: (-e.magnitude, _dist2(e)))
        picked.extend(items[: caps.get(lid, 40)])

    ctrl._latest_entities = {e.id: e for e in picked}
    ctrl._entity_count = len(picked)

    rows: list[dict[str, Any]] = []
    for e in picked:
        px, py, pz = lla_to_q3d(e.lat, e.lon, e.alt_m)
        is_sel = e.id == ctrl._selected_id
        scale = 1.0
        if e.layer == "iss":
            scale = 1.65
        elif e.layer == "quakes":
            scale = max(0.75, min(2.2, e.magnitude * 0.32))
        elif is_sel:
            scale = 1.5
        priority = (
            0
            if e.layer == "iss" or is_sel
            else (
                1
                if e.layer in {"quakes", "events", "weather", "flights", "military"}
                else 2
            )
        )
        rows.append(
            {
                "entityId": e.id,
                "layerId": e.layer,
                "title": e.name,
                "px": px,
                "py": py,
                "pz": pz,
                "lat": e.lat,
                "lon": e.lon,
                "altKm": e.alt_m / 1000.0,
                "speedKts": e.speed_mps * 1.94384,
                "heading": e.heading_deg,
                "magnitude": e.magnitude,
                "dotColor": LAYER_COLOR.get(e.layer, "#5CE1E6"),
                "markerScale": scale,
                "source": e.source,
                "isSelected": is_sel,
                "priority": priority,
            }
        )
    ctrl._entity_model.sync(rows)


def tick_earth_controller(ctrl: RealityEarthController) -> None:
    now_perf = time.perf_counter()
    dt = max(0.0, min(0.25, now_perf - ctrl._last_tick))
    ctrl._last_tick = now_perf

    # FPS counter
    ctrl._fps_frames += 1
    if now_perf - ctrl._fps_t0 >= 0.5:
        ctrl._fps = round(ctrl._fps_frames / (now_perf - ctrl._fps_t0))
        ctrl._fps_frames = 0
        ctrl._fps_t0 = now_perf

    # Advance simulation clock (live UTC or DVR playback cursor)
    if ctrl._mode == "live":
        ctrl._sim_unix = time.time()
        if now_perf - ctrl._last_feed_check > 4.0:
            ctrl._last_feed_check = now_perf
            ctrl._feeds.request_refresh(
                ctrl._layers,
                center_lat=ctrl._cam_lat,
                center_lon=ctrl._cam_lon,
                alt_km=ctrl._cam_alt_km,
            )
        entities = ctrl._feeds.current_entities(ctrl._layers, ctrl._sim_unix)
        if ctrl._dvr.recording and entities:
            if ctrl._dvr.record_frame(ctrl._sim_unix, entities):
                ctrl._dvr_sessions = ctrl._dvr.list_sessions()
                ctrl.dvrChanged.emit()
    else:
        if abs(ctrl._dvr_rate) > 1e-6 and ctrl._dvr_end_unix > ctrl._dvr_start_unix:
            ctrl._dvr_cursor_unix += dt * ctrl._dvr_rate
            if ctrl._dvr_cursor_unix >= ctrl._dvr_end_unix:
                ctrl._dvr_cursor_unix = ctrl._dvr_end_unix
                ctrl._dvr_rate = 0.0
            elif ctrl._dvr_cursor_unix <= ctrl._dvr_start_unix:
                ctrl._dvr_cursor_unix = ctrl._dvr_start_unix
                ctrl._dvr_rate = 0.0
            ctrl.dvrChanged.emit()
        ctrl._sim_unix = ctrl._dvr_cursor_unix
        all_dvr = ctrl._dvr.entities_at(ctrl._dvr_session_id, ctrl._sim_unix)
        entities = [e for e in all_dvr if ctrl._layers.get(e.layer, False)]

    ctrl._sun_dir = _subsolar_vec3(ctrl._sim_unix)
    ctrl._cloud_drift = (ctrl._cloud_drift + dt * 0.00025) % 1.0

    # Fair per-layer budget + viewport proximity priority so local flights always show up
    if now_perf - ctrl._last_entity_sync >= 0.12 or not ctrl._latest_entities:
        ctrl._last_entity_sync = now_perf
        _sync_viewport_entities(ctrl, entities)

    # Update selected entity telemetry & follow camera if active
    if ctrl._selected_id and ctrl._selected_id in ctrl._latest_entities:
        sel = ctrl._latest_entities[ctrl._selected_id]
        ctrl._selected_info = format_entity_info(sel)
        ctrl.selectionChanged.emit()
        if ctrl._following_id == ctrl._selected_id:
            ctrl.flyToRequested.emit(sel.lat, sel.lon, ctrl._cam_alt_km)

    # Refresh orbital/DVR tracks every 3s
    if now_perf - ctrl._last_track_sync > 3.0:
        ctrl._last_track_sync = now_perf
        update_tracks_geometry(ctrl)

    # Refresh layer counts / API cache badge & watch-zone alerts every 1.5s
    if now_perf - ctrl._last_status_sync > 1.5:
        ctrl._last_status_sync = now_perf
        rebuild_layer_list(ctrl)
        alerts = ctrl._watch.evaluate(list(ctrl._latest_entities.values()))
        if alerts != ctrl._watch_alerts:
            ctrl._watch_alerts = alerts
            ctrl.watchZonesChanged.emit()

    # Auto-refresh live camera snapshot every 5 seconds when inspecting a camera
    if now_perf - ctrl._last_cam_nonce > 5.0:
        ctrl._last_cam_nonce = now_perf
        ctrl._cam_refresh_nonce += 1

    # Pipe frame to ffmpeg if MP4 capture is active
    if ctrl._mp4_recording and ctrl._view_grabber is not None:
        img = ctrl._view_grabber()
        if img is not None and not img.isNull():
            ctrl._video.write_qimage(img)
        el = int(ctrl._video.elapsed_s)
        txt = f"{el // 60:02d}:{el % 60:02d}"
        if txt != ctrl._mp4_elapsed:
            ctrl._mp4_elapsed = txt
            ctrl.mp4Changed.emit()

    ctrl.frameChanged.emit()
