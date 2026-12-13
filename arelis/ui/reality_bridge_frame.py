"""Frame payload, telemetry, orbit curve, and ecliptic grid builders for RealitySolarController."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
from PySide6.QtGui import QVector3D

from arelis.physics.attitude import body_frame_ecliptic, saturn_ring_axes, spin_jd
from arelis.physics.clocks import TT_MINUS_UTC_S, jd_iso, signed_rate_label
from arelis.physics.constants import AU_M, BODY_VISUALS, DAY_S, G_SI
from arelis.physics.scene import BodyView, SolarSystem
from arelis.ui.reality_bridge_math import (
    _CAM_SCENE_DIST,
    _SPEED_C_M_S,
    _basis_to_quat,
    _body_frame_to_sphere_quat,
    _compute_orbit_polyline,
    _ecl_to_q3d,
    _hex_to_rgb_tuple,
)
from arelis.ui.reality_geom import build_orbit_line_buffer

if TYPE_CHECKING:
    from arelis.ui.reality_bridge import RealitySolarController


def display_radius_units(
    scale_mode: str,
    body: BodyView,
    dist_from_cam_units: float,
    scene_unit_m: float,
    merc_dist_units: float,
) -> float:
    r_true = body.radius / scene_unit_m
    if scale_mode == "true":
        return max(r_true, 0.08)
    # Smart scale: readable globes at overview, smoothly converging to exact 1:1 up close!
    if body.kind == "star":
        r_floor = min(dist_from_cam_units * 0.042, max(1.2, merc_dist_units * 0.42))
        return max(r_true, r_floor)
    if body.kind == "planet":
        # Weight slightly by log(radius) so gas giants look grander than rocky planets
        size_w = 0.011 + 0.0042 * max(0.0, math.log10(max(body.radius / 2.4e6, 1.0)))
        r_floor = dist_from_cam_units * size_w
        return max(r_true, r_floor)
    if body.kind == "moon":
        return max(r_true, dist_from_cam_units * 0.0065)
    if body.kind in {"dwarf", "asteroid", "comet", "probe"}:
        return max(r_true, dist_from_cam_units * 0.0075)
    return max(r_true, 0.25)


def build_telemetry(
    sys_obj: SolarSystem,
    body: BodyView,
    sun: BodyView | None,
) -> dict[str, Any]:
    hud = sys_obj.hud_for_body(body)
    r_rel, v_rel, _mu, about, _orig = sys_obj.about(body)
    r_m = math.sqrt(r_rel[0] ** 2 + r_rel[1] ** 2 + r_rel[2] ** 2)
    v_ms = math.sqrt(v_rel[0] ** 2 + v_rel[1] ** 2 + v_rel[2] ** 2)
    if sun is not None and body.name != "Sun":
        d_sun_m = math.dist((body.x, body.y, body.z), (sun.x, sun.y, sun.z))
        light_s = d_sun_m / _SPEED_C_M_S
        if light_s >= 3600:
            light_str = f"{light_s / 3600.0:.2f} hr"
        elif light_s >= 60:
            light_str = f"{light_s / 60.0:.1f} min"
        else:
            light_str = f"{light_s:.1f} s"
    else:
        light_str = "0 s"

    surf_g = (
        (G_SI * body.mass / (body.radius**2)) if body.radius > 1.0 and body.mass > 0 else 0.0
    )
    a_au = hud.get("a_au")
    period_d = hud.get("period_day")
    if isinstance(period_d, (int, float)) and not isinstance(period_d, bool):
        if period_d >= 730:
            per_str = f"{period_d / 365.25:.2f} yr"
        else:
            per_str = f"{period_d:.2f} d"
    else:
        per_str = "unbound" if body.name != "Sun" else "—"

    dist_label = (
        f"{r_m / 1000.0:,.0f} km"
        if about != "Sun"
        else (f"{r_m / AU_M:.4f} AU" if body.name != "Sun" else "Barycenter")
    )
    ecc_val = hud.get("e")
    inc_val = hud.get("i_deg")
    return {
        "name": body.name,
        "kind": body.kind.capitalize(),
        "about": about,
        "dist": dist_label,
        "speed": f"{v_ms / 1000.0:.2f} km/s",
        "period": per_str,
        "ecc": f"{float(ecc_val):.4f}" if isinstance(ecc_val, (int, float)) else "—",
        "inc": f"{float(inc_val):.2f}°" if isinstance(inc_val, (int, float)) else "—",
        "radius": f"{body.radius / 1000.0:,.1f} km",
        "mass": f"{body.mass:.3e} kg" if body.mass > 0 else "test particle",
        "gravity": f"{surf_g:.2f} m/s²" if surf_g > 0 else "—",
        "lightTime": light_str,
        "aAu": f"{float(a_au):.4f} AU" if isinstance(a_au, (int, float)) else "—",
        "energyErr": f"{sys_obj.energy_residual():.2e}",
        "massScale": float(sys_obj.mass_scales.get(body.name, 1.0)),
        "isEarth": body.name == "Earth",
        "isMassive": body.mass > 0.0,
    }


def rebuild_frame_payload(
    ctrl: RealitySolarController,
    *,
    force_orbits: bool = False,
    textures_changed: bool = False,
) -> None:
    sys_obj = ctrl._system
    if sys_obj is None:
        return
    views = sys_obj.views()
    by_name = {v.name: v for v in views}
    focus = by_name.get(ctrl._focus_name) or by_name.get("Sun") or (views[0] if views else None)
    if focus is None:
        return
    fx, fy, fz = focus.x, focus.y, focus.z
    sun = by_name.get("Sun")
    merc = by_name.get("Mercury")
    scene_unit_m = ctrl._scene_unit_m()
    inv = 1.0 / scene_unit_m

    merc_dist_units = 20.0
    if sun is not None and merc is not None:
        merc_dist_units = math.dist((sun.x, sun.y, sun.z), (merc.x, merc.y, merc.z)) * inv

    if sun is not None:
        ctrl._sun_scene_pos = QVector3D(
            (sun.x - fx) * inv, (sun.z - fz) * inv, -(sun.y - fy) * inv
        )
    else:
        ctrl._sun_scene_pos = QVector3D(0.0, 0.0, 0.0)

    # Camera world position in scene units for distance-aware visual floor
    yaw_r = math.radians(ctrl._cam_yaw_deg)
    pitch_r = math.radians(ctrl._cam_pitch_deg)
    cam_x = _CAM_SCENE_DIST * math.cos(pitch_r) * math.sin(yaw_r)
    cam_y = _CAM_SCENE_DIST * math.sin(pitch_r)
    cam_z = _CAM_SCENE_DIST * math.cos(pitch_r) * math.cos(yaw_r)

    jd_now = spin_jd(sys_obj.epoch_jd, sys_obj.t)
    bodies_out: list[dict[str, Any]] = []
    roster_out: list[dict[str, Any]] = []

    for v in views:
        if v.tracer:
            continue
        sx = (v.x - fx) * inv
        sy = (v.z - fz) * inv
        sz = -(v.y - fy) * inv
        d_cam = math.sqrt((sx - cam_x) ** 2 + (sy - cam_y) ** 2 + (sz - cam_z) ** 2)

        # Determine moon visibility (show Moon always, other moons when
        # toggle is on and parent is focused or close)
        visible = True
        if v.kind == "moon":
            if not ctrl._show_moons:
                visible = False
            elif v.name != "Moon":
                parent_v = by_name.get(v.parent or "")
                if parent_v is not None:
                    p_dist_m = math.dist((v.x, v.y, v.z), (parent_v.x, parent_v.y, parent_v.z))
                    visible = (
                        ctrl._focus_name in {v.parent, v.name}
                        or ctrl._selected_name in {v.parent, v.name}
                        or (p_dist_m * inv > 1.2)
                    )
                else:
                    visible = False

        r_units = display_radius_units(ctrl._scale_mode, v, d_cam, scene_unit_m, merc_dist_units)
        if v.name == "Saturn":
            ctrl._saturn_scene_pos = QVector3D(sx, sy, sz)
            ctrl._saturn_display_r = r_units
            rx_ax, ry_ax, rz_pole = saturn_ring_axes()
            rn = _ecl_to_q3d(rz_pole)
            ctrl._saturn_ring_normal = QVector3D(rn[0], rn[1], rn[2]).normalized()
            ctrl._saturn_ring_quat = _basis_to_quat(_ecl_to_q3d(rx_ax), rn, _ecl_to_q3d(ry_ax))
        elif v.name == "Earth":
            ctrl._earth_scene_pos = QVector3D(sx, sy, sz)
            ctrl._earth_display_r = r_units
        elif v.name == "Moon":
            ctrl._moon_scene_pos = QVector3D(sx, sy, sz)
            ctrl._moon_display_r = r_units

        vis_meta = BODY_VISUALS.get(v.name, {})
        col_hex = str(vis_meta.get("color") or ("#ffcc66" if v.kind == "star" else "#cbd5e1"))
        atmo_hex = str(vis_meta.get("atmo") or col_hex)
        atmo_str = float(vis_meta.get("atmo_str") or 0.0)
        tilt_deg = float(vis_meta.get("tilt") or 0.0)

        # Exact 3D IAU / GMST body quaternion in QtQuick3D Y-up
        earth_v = by_name.get("Earth")
        moon_v = by_name.get("Moon")
        frame = body_frame_ecliptic(
            v.name,
            jd_now,
            moon=(moon_v.x, moon_v.y, moon_v.z) if moon_v else None,
            earth=(earth_v.x, earth_v.y, earth_v.z) if earth_v else None,
        )
        rw, rx_q, ry_q, rz_q = _body_frame_to_sphere_quat(frame)
        spin_deg = (jd_now * 360.0) % 360.0

        tex_url = ctrl._tex_urls.get(v.name) or ctrl._tex_urls.get(
            "Sun" if v.kind == "star" else "Ceres", ""
        )

        bodies_out.append(
            {
                "name": v.name,
                "bodyName": v.name,
                "kind": v.kind,
                "parent": v.parent or "",
                "x": sx,
                "y": sy,
                "z": sz,
                "px": sx,
                "py": sy,
                "pz": sz,
                "radiusUnits": r_units,
                "sphereScale": r_units / 50.0,
                "color": col_hex,
                "bodyColor": col_hex,
                "atmoColor": atmo_hex,
                "atmoStrength": atmo_str,
                "tiltDeg": tilt_deg,
                "spinDeg": spin_deg,
                "rotW": rw,
                "rotX": rx_q,
                "rotY": ry_q,
                "rotZ": rz_q,
                "texUrl": tex_url,
                "visible": visible,
                "shown": visible,
                "isSun": v.name == "Sun" or v.kind == "star",
                "isEarth": v.name == "Earth",
                "isSaturn": v.name == "Saturn",
                "isMoon": v.name == "Moon",
                "selected": v.name == ctrl._selected_name,
                "focused": v.name == ctrl._focus_name,
            }
        )

        # Roster entry (exclude minor moons unless their parent is selected/focused)
        in_roster = (
            v.kind in {"star", "planet", "dwarf", "asteroid", "comet", "probe"}
            or v.name == "Moon"
            or (v.parent and v.parent in {ctrl._selected_name, ctrl._focus_name})
        )
        if in_roster:
            dist_str = ""
            if sun is not None and v.name != "Sun":
                if v.kind == "moon" and v.parent and v.parent in by_name:
                    pv = by_name[v.parent]
                    dk = math.dist((v.x, v.y, v.z), (pv.x, pv.y, pv.z)) / 1000.0
                    dist_str = f"{dk:,.0f} km"
                else:
                    dau = math.dist((v.x, v.y, v.z), (sun.x, sun.y, sun.z)) / AU_M
                    dist_str = f"{dau:.2f} AU"
            roster_out.append(
                {
                    "name": v.name,
                    "kind": v.kind,
                    "parent": v.parent or "",
                    "color": col_hex,
                    "dist": dist_str,
                    "selected": v.name == ctrl._selected_name,
                    "focused": v.name == ctrl._focus_name,
                    "hasRing": v.name == "Saturn",
                }
            )

    ctrl._bodies_payload = bodies_out
    ctrl._body_model.sync_rows(bodies_out, textures_changed=textures_changed)
    ctrl._roster_payload = roster_out

    # Telemetry for selected body
    sel = by_name.get(ctrl._selected_name) or focus
    ctrl._selected_info = build_telemetry(sys_obj, sel, sun)

    # Clock & mode labels
    utc_jd_val = sys_obj.current_jd() - TT_MINUS_UTC_S / DAY_S
    if ctrl._use_local_time:
        unix_s = (utc_jd_val - 2_440_587.5) * DAY_S
        try:
            dt_loc = datetime.fromtimestamp(unix_s, tz=UTC).astimezone()
            ctrl._clock_text = dt_loc.strftime("%Y-%m-%d %H:%M:%S %Z")
        except (OSError, OverflowError, ValueError):
            ctrl._clock_text = jd_iso(utc_jd_val)
    else:
        ctrl._clock_text = jd_iso(utc_jd_val)

    ctrl._is_sandbox = sys_obj.mode == "sandbox" or sys_obj.counterfactual
    ctrl._is_live = bool(sys_obj.wall_lock and not sys_obj.paused and not ctrl._is_sandbox)
    ctrl._is_paused = bool(sys_obj.paused)
    ctrl._signed_rate = float(sys_obj.signed_rate)
    ctrl._active_experiment = str(sys_obj.active_experiment or "")
    ctrl._rate_text = signed_rate_label(
        sys_obj.signed_rate,
        wall_lock=sys_obj.wall_lock,
        paused=sys_obj.paused,
    )
    if ctrl._is_sandbox:
        ctrl._mode_text = "SANDBOX · IAS15"
    else:
        src = "DE440s" if "DE440s" in (sys_obj.epoch_tdb or "") else "J2000"
        ctrl._mode_text = f"REAL SKY · {src}"

    if force_orbits:
        update_orbit_geometry(ctrl)
        update_grid_geometry(ctrl)

    ctrl.stateChanged.emit()


def update_orbit_geometry(ctrl: RealitySolarController) -> None:
    if ctrl._orbit_geom is None or ctrl._system is None:
        return
    if not ctrl._show_orbits:
        ctrl._orbit_geom.set_segments(np.zeros((0, 7), dtype=np.float32))
        return
    sys_obj = ctrl._system
    views = sys_obj.views()
    by_name = {v.name: v for v in views}
    focus = by_name.get(ctrl._focus_name) or by_name.get("Sun")
    if focus is None:
        return
    focus_pos = (focus.x, focus.y, focus.z)
    scene_unit_m = ctrl._scene_unit_m()
    inv = 1.0 / scene_unit_m
    orbits: list[dict[str, Any]] = []

    for v in views:
        if v.tracer or v.name == "Sun":
            continue
        if v.kind == "moon":
            if not ctrl._show_moons:
                continue
            if v.name != "Moon" and v.parent not in {ctrl._focus_name, ctrl._selected_name}:
                continue
        vis = BODY_VISUALS.get(v.name, {})
        r_c, g_c, b_c = _hex_to_rgb_tuple(str(vis.get("accent") or "#8b7cf6"))
        alpha = 0.72 if v.name in {ctrl._selected_name, ctrl._focus_name} else 0.34
        if (
            sys_obj.mode == "sandbox"
            and v.name in sys_obj.trails
            and len(sys_obj.trails[v.name]) >= 2
        ):
            pts = [
                (
                    (px - focus_pos[0]) * inv,
                    (pz - focus_pos[2]) * inv,
                    -(py - focus_pos[1]) * inv,
                )
                for px, py, pz in sys_obj.trails[v.name]
            ]
            orbits.append({"points": pts, "color": (r_c, g_c, b_c, min(0.9, alpha + 0.2))})
        else:
            r_rel, v_rel, mu, _about, orig = sys_obj.about(v)
            pts = _compute_orbit_polyline(r_rel, v_rel, mu, orig, focus_pos, scene_unit_m)
            if pts is not None:
                orbits.append({"points": pts, "color": (r_c, g_c, b_c, alpha)})

    ctrl._orbit_geom.set_segments(build_orbit_line_buffer(orbits))


def update_grid_geometry(ctrl: RealitySolarController) -> None:
    if ctrl._grid_geom is None or ctrl._system is None or not ctrl._show_grid:
        return
    scene_unit_m = ctrl._scene_unit_m()
    scale_au = AU_M / scene_unit_m
    ctrl._grid_geom.rebuild(
        scale_au=scale_au,
        origin_scene=(
            ctrl._sun_scene_pos.x(),
            ctrl._sun_scene_pos.y(),
            ctrl._sun_scene_pos.z(),
        ),
    )
