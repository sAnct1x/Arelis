"""Qt Quick 3D controller bridging SolarSystem (DE440s + REBOUND IAS15) to QML.

Uses floating-origin dynamic scaling centered on the focused body so the camera
stays at a constant 60 scene units from the focus body from 80 AU overview down
to 2.2x planet radius with zero float32 jitter.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import (
    Property,
    QAbstractListModel,
    QModelIndex,
    QObject,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QMatrix3x3, QQuaternion, QVector3D

from arelis.physics.attitude import body_frame_ecliptic, saturn_ring_axes, spin_jd
from arelis.physics.clocks import (
    RATE_DAY,
    RATE_HOUR,
    RATE_MINUTE,
    RATE_MONTH,
    RATE_REALTIME,
    RATE_WEEK,
    RATE_YEAR,
    TT_MINUS_UTC_S,
    iso_to_jd,
    jd_iso,
    signed_rate_label,
    tdb_jd_now,
)
from arelis.physics.constants import AU_M, BODY_VISUALS, DAY_S, G_SI
from arelis.physics.elements import osculating
from arelis.physics.ephem import de440s_ready, ensure_de440s
from arelis.physics.maps import best_texture_path, download_all_maps_parallel
from arelis.physics.runtime import get_system, set_system
from arelis.physics.scene import BodyView, SolarSystem
from arelis.ui.reality_geom import build_orbit_line_buffer

log = logging.getLogger(__name__)

_CAM_SCENE_DIST = 60.0
_SPEED_C_M_S = 299_792_458.0


class _AssetBox:
    """Thread-safe progress box polled on GUI thread; workers never touch Qt."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.note = ""
        self.de440s_just_ready = False
        self.textures_updated = False
        self.busy = False

    def set_note(self, msg: str) -> None:
        with self._lock:
            self.note = msg

    def mark_de440s(self) -> None:
        with self._lock:
            self.de440s_just_ready = True

    def mark_textures(self) -> None:
        with self._lock:
            self.textures_updated = True

    def set_busy(self, val: bool) -> None:
        with self._lock:
            self.busy = val

    def poll(self) -> tuple[str, bool, bool, bool]:
        with self._lock:
            d = self.de440s_just_ready
            t = self.textures_updated
            self.de440s_just_ready = False
            self.textures_updated = False
            return self.note, d, t, self.busy


def _hex_to_rgb_tuple(hex_col: str) -> tuple[float, float, float]:
    c = QColor(hex_col or "#a78bfa")
    return (c.redF(), c.greenF(), c.blueF())


def _file_url(path: Path) -> str:
    return QUrl.fromLocalFile(str(path.resolve())).toString()


def _compute_orbit_polyline(
    r_rel: tuple[float, float, float],
    v_rel: tuple[float, float, float],
    mu: float,
    parent_pos: tuple[float, float, float],
    focus_pos: tuple[float, float, float],
    scene_unit_m: float,
    *,
    samples: int = 112,
) -> list[tuple[float, float, float]] | None:
    el = osculating(r_rel, v_rel, mu)
    if el is None or el.e >= 0.995 or el.a <= 0.0:
        return None
    a = el.a
    e = el.e
    # Build perifocal basis P (eccentricity vector), W (angular momentum), Q = W x P
    rx, ry, rz = r_rel
    vx, vy, vz = v_rel
    rmag = math.sqrt(rx * rx + ry * ry + rz * rz)
    if rmag < 1.0:
        return None
    hx = ry * vz - rz * vy
    hy = rz * vx - rx * vz
    hz = rx * vy - ry * vx
    hmag = math.sqrt(hx * hx + hy * hy + hz * hz)
    if hmag < 1e-9:
        return None
    wx, wy, wz = hx / hmag, hy / hmag, hz / hmag

    if e > 1e-6:
        # e_vec = (v x h)/mu - r/|r|
        vhx = vy * hz - vz * hy
        vhy = vz * hx - vx * hz
        vhz = vx * hy - vy * hx
        ex = vhx / mu - rx / rmag
        ey = vhy / mu - ry / rmag
        ez = vhz / mu - rz / rmag
        emag = math.sqrt(ex * ex + ey * ey + ez * ez) or 1.0
        px, py, pz = ex / emag, ey / emag, ez / emag
    else:
        px, py, pz = rx / rmag, ry / rmag, rz / rmag

    qx = wy * pz - wz * py
    qy = wz * px - wx * pz
    qz = wx * py - wy * px

    # Current true anomaly nu0 so alpha gradient ends right at the planet's live position
    nu0 = math.atan2(
        rx * qx + ry * qy + rz * qz,
        rx * px + ry * py + rz * pz,
    )
    p_latus = a * (1.0 - e * e)
    fx, fy, fz = focus_pos
    ox, oy, oz = parent_pos
    inv = 1.0 / max(scene_unit_m, 1.0)
    pts: list[tuple[float, float, float]] = []
    for i in range(samples + 1):
        # Walk backwards from nu0 - 2*pi up to nu0 so tail fades cleanly into head
        nu = nu0 - 2.0 * math.pi * (1.0 - i / samples)
        rad = p_latus / max(1.0 + e * math.cos(nu), 1e-6)
        c, s = math.cos(nu), math.sin(nu)
        x_w = ox + rad * (c * px + s * qx)
        y_w = oy + rad * (c * py + s * qy)
        z_w = oz + rad * (c * pz + s * qz)
        # ECLIPJ2000 (x, y, z) -> QtQuick3D Y-up (x, z, -y)
        pts.append(((x_w - fx) * inv, (z_w - fz) * inv, -(y_w - fy) * inv))
    return pts


def _ecl_to_q3d(v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Convert ECLIPJ2000 (x, y, z) to QtQuick3D Y-up (x, z, -y)."""
    return (v[0], v[2], -v[1])


def _basis_to_quat(
    x_col: tuple[float, float, float],
    y_col: tuple[float, float, float],
    z_col: tuple[float, float, float],
) -> QQuaternion:
    """Build a right-handed QQuaternion from 3 orthonormal column vectors in Q3D world space."""
    m = QMatrix3x3(
        [
            x_col[0],
            y_col[0],
            z_col[0],
            x_col[1],
            y_col[1],
            z_col[1],
            x_col[2],
            y_col[2],
            z_col[2],
        ]
    )
    return QQuaternion.fromRotationMatrix(m).normalized()


def _body_frame_to_sphere_quat(
    frame: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    | None,
) -> tuple[float, float, float, float]:
    """Map ECLIPJ2000 body frame (prime_meridian, +90E, north_pole) to QtQuick3D #Sphere.

    In QtQuick3D #Sphere, +Y is North Pole, u=0.5 (Greenwich prime meridian) lies at +Z,
    and u=0.75 (+90 deg East) lies at +X.
    Check handedness: (+90E) x (+North) = +PrimeMeridian -> det = +1.
    """
    if frame is None:
        return (1.0, 0.0, 0.0, 0.0)
    xb, yb, zb = frame
    # World directions in QtQuick3D Y-up:
    # local +X -> +90E (yb)
    # local +Y -> North Pole (zb)
    # local +Z -> Prime Meridian 0 deg (xb)
    q = _basis_to_quat(_ecl_to_q3d(yb), _ecl_to_q3d(zb), _ecl_to_q3d(xb))
    return (float(q.scalar()), float(q.x()), float(q.y()), float(q.z()))


def _milky_way_quat() -> QQuaternion:
    """Exact J2000 Galactic-to-ECLIPJ2000 orientation for the Milky Way sky sphere."""
    from arelis.physics.attitude import equatorial_to_ecliptic

    # Galactic North Pole (RA=192.85948 deg, Dec=+27.12825 deg)
    ra_p, dec_p = math.radians(192.85948), math.radians(27.12825)
    gn_eq = (math.cos(dec_p) * math.cos(ra_p), math.cos(dec_p) * math.sin(ra_p), math.sin(dec_p))
    # Galactic Center (RA=266.4051 deg, Dec=-28.936175 deg)
    ra_c, dec_c = math.radians(266.4051), math.radians(-28.936175)
    gc_eq = (math.cos(dec_c) * math.cos(ra_c), math.cos(dec_c) * math.sin(ra_c), math.sin(dec_c))

    gn = _ecl_to_q3d(equatorial_to_ecliptic(*gn_eq))
    gc = _ecl_to_q3d(equatorial_to_ecliptic(*gc_eq))
    # Orthonormalize: +Y = Galactic North, +Z = Galactic Center, +X = +Y x +Z
    ex = gn[1] * gc[2] - gn[2] * gc[1]
    ey = gn[2] * gc[0] - gn[0] * gc[2]
    ez = gn[0] * gc[1] - gn[1] * gc[0]
    el = math.sqrt(ex * ex + ey * ey + ez * ez) or 1.0
    ex, ey, ez = ex / el, ey / el, ez / el
    czx = ey * gn[2] - ez * gn[1]
    czy = ez * gn[0] - ex * gn[2]
    czz = ex * gn[1] - ey * gn[0]
    return _basis_to_quat((ex, ey, ez), gn, (czx, czy, czz))


class BodyListModel(QAbstractListModel):
    """Persistent Qt model so Repeater3D updates transforms in place at 60 FPS."""

    _ROLE_NAMES: tuple[str, ...] = (
        "bodyName",
        "kind",
        "parent",
        "px",
        "py",
        "pz",
        "radiusUnits",
        "sphereScale",
        "bodyColor",
        "atmoColor",
        "atmoStrength",
        "tiltDeg",
        "spinDeg",
        "rotW",
        "rotX",
        "rotY",
        "rotZ",
        "texUrl",
        "shown",
        "isSun",
        "isEarth",
        "isSaturn",
        "isMoon",
        "selected",
        "focused",
    )
    _DYNAMIC_KEYS: tuple[str, ...] = (
        "px",
        "py",
        "pz",
        "radiusUnits",
        "sphereScale",
        "spinDeg",
        "rotW",
        "rotX",
        "rotY",
        "rotZ",
        "shown",
        "selected",
        "focused",
    )

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self._names: list[str] = []
        base = int(Qt.ItemDataRole.UserRole) + 1
        self._role_map: dict[int, bytes] = {
            base + i: key.encode("utf-8") for i, key in enumerate(self._ROLE_NAMES)
        }
        self._key_to_role: dict[str, int] = {
            key: base + i for i, key in enumerate(self._ROLE_NAMES)
        }
        self._dyn_roles: list[int] = [self._key_to_role[k] for k in self._DYNAMIC_KEYS]
        self._tex_role: int = self._key_to_role["texUrl"]

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # type: ignore[override]  # noqa: B008
        if parent.isValid():
            return 0
        return len(self._rows)

    def roleNames(self) -> dict[int, bytes]:  # type: ignore[override]
        return self._role_map

    def data(self, index: QModelIndex, role: int = int(Qt.ItemDataRole.DisplayRole)) -> Any:  # type: ignore[override]
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self._rows):
            return None
        raw_key = self._role_map.get(role)
        if raw_key is None:
            return None
        return self._rows[row].get(raw_key.decode("utf-8"))

    def sync_rows(self, rows: list[dict[str, Any]], *, textures_changed: bool = False) -> None:
        names = [str(r.get("name") or "") for r in rows]
        if names != self._names:
            self.beginResetModel()
            self._rows = list(rows)
            self._names = names
            self.endResetModel()
            return
        self._rows = list(rows)
        if not self._rows:
            return
        roles = list(self._dyn_roles)
        if textures_changed:
            roles.append(self._tex_role)
        top = self.index(0, 0)
        bot = self.index(len(self._rows) - 1, 0)
        self.dataChanged.emit(top, bot, roles)


class RealitySolarController(QObject):
    """QML-facing live state & command controller for Reality v2 Solar System."""

    stateChanged = Signal()  # noqa: N815
    texturesChanged = Signal()  # noqa: N815
    cameraFlyRequested = Signal(float, float, float)  # targetDistM, yawDeg, pitchDeg  # noqa: N815
    enterEarthRequested = Signal()  # noqa: N815
    openHandsRequested = Signal()  # noqa: N815
    closeRequested = Signal()  # noqa: N815

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._system: SolarSystem | None = None
        self._focus_name: str = "Sun"
        self._selected_name: str = "Earth"
        self._cam_dist_m: float = 28.0 * AU_M
        self._cam_yaw_deg: float = 34.0
        self._cam_pitch_deg: float = 28.0
        self._scale_mode: str = "smart"  # "smart" | "true"
        self._show_orbits: bool = True
        self._show_labels: bool = True
        self._show_moons: bool = True
        self._show_grid: bool = False
        self._use_local_time: bool = False
        self._fps: int = 60
        self._last_tick_t: float = time.perf_counter()
        self._status_note: str = ""
        self._asset_box = _AssetBox()
        self._assets_started = False
        self._orbit_geom = None
        self._grid_geom = None
        self._orbit_frame_counter = 0

        self._bodies_payload: list[dict[str, Any]] = []
        self._body_model = BodyListModel(self)
        self._roster_payload: list[dict[str, Any]] = []
        self._selected_info: dict[str, Any] = {}
        self._sun_scene_pos = QVector3D(0.0, 0.0, 0.0)
        self._saturn_scene_pos = QVector3D(0.0, 0.0, 0.0)
        self._saturn_display_r = 1.0
        self._saturn_ring_normal = QVector3D(0.0, 1.0, 0.0)
        self._saturn_ring_quat = QQuaternion(1.0, 0.0, 0.0, 0.0)
        self._earth_scene_pos = QVector3D(0.0, 0.0, 0.0)
        self._earth_display_r = 1.0
        self._moon_scene_pos = QVector3D(0.0, 0.0, 0.0)
        self._moon_display_r = 0.25
        self._milky_way_quat = _milky_way_quat()
        self._clock_text: str = ""
        self._rate_text: str = "LIVE 1×"
        self._mode_text: str = "REAL SKY · DE440s"
        self._is_sandbox: bool = False
        self._is_live: bool = True
        self._is_paused: bool = False
        self._signed_rate: float = 1.0
        self._active_experiment: str = ""
        self._tex_urls: dict[str, str] = {}

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

        self._refresh_texture_urls()

    # --------------------------------------------------------- lifecycle

    def attach_geometries(self, orbit_geom, grid_geom) -> None:
        self._orbit_geom = orbit_geom
        self._grid_geom = grid_geom
        self._update_orbit_geometry()
        self._update_grid_geometry()

    def start(self) -> None:
        self._ensure_system()
        self._start_background_assets()
        self._last_tick_t = time.perf_counter()
        self._rebuild_frame_payload(force_orbits=True)
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _ensure_system(self) -> SolarSystem:
        sys_obj = get_system()
        if sys_obj is None:
            sys_obj = SolarSystem.live_now()
            set_system(sys_obj)
        self._system = sys_obj
        return sys_obj

    def _start_background_assets(self) -> None:
        import os

        if self._assets_started or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        self._assets_started = True
        box = self._asset_box

        def _worker() -> None:
            box.set_busy(True)
            try:
                if not de440s_ready():
                    p = ensure_de440s(on_progress=box.set_note)
                    if p is not None:
                        box.mark_de440s()
                saved, _errs = download_all_maps_parallel(on_progress=box.set_note)
                if saved:
                    box.mark_textures()
                box.set_note("")
            except RuntimeError:  # interpreter shutting down while daemon thread active
                pass
            finally:
                box.set_busy(False)

        threading.Thread(target=_worker, name="arelis-reality-assets", daemon=True).start()

    def _refresh_texture_urls(self) -> None:
        names = (
            "Sun",
            "Mercury",
            "Venus",
            "Earth",
            "Earth_night",
            "Earth_clouds",
            "Moon",
            "Mars",
            "Jupiter",
            "Saturn",
            "Saturn_ring",
            "Uranus",
            "Neptune",
            "Pluto",
            "Ceres",
            "Vesta",
            "MilkyWay",
        )
        new_urls = {n: _file_url(best_texture_path(n)) for n in names}
        if new_urls != self._tex_urls:
            self._tex_urls = new_urls
            self.texturesChanged.emit()

    # --------------------------------------------------------- tick & physics

    def _on_tick(self) -> None:
        now_t = time.perf_counter()
        dt = min(0.05, max(0.001, now_t - self._last_tick_t))
        self._last_tick_t = now_t

        note, de_ready, tex_ready, _busy = self._asset_box.poll()
        self._status_note = note
        if tex_ready:
            self._refresh_texture_urls()

        sys_obj = self._ensure_system()
        if de_ready and sys_obj.mode == "ephemeris":
            sys_obj._apply_ephemeris_states(
                tdb_jd_now() if sys_obj.wall_lock else sys_obj.current_jd()
            )

        try:
            sys_obj.tick(dt)
        except Exception as exc:
            log.warning("Reality solar tick error: %s", exc)

        self._orbit_frame_counter += 1
        rebuild_orbits = (self._orbit_frame_counter % 8 == 0) or (
            sys_obj.mode == "sandbox" and self._orbit_frame_counter % 2 == 0
        )
        self._rebuild_frame_payload(force_orbits=rebuild_orbits, textures_changed=tex_ready)

    def _scene_unit_m(self) -> float:
        return max(self._cam_dist_m / _CAM_SCENE_DIST, 1_000.0)

    def _display_radius_units(
        self,
        body: BodyView,
        dist_from_cam_units: float,
        scene_unit_m: float,
        merc_dist_units: float,
    ) -> float:
        r_true = body.radius / scene_unit_m
        if self._scale_mode == "true":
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

    def _rebuild_frame_payload(
        self,
        *,
        force_orbits: bool = False,
        textures_changed: bool = False,
    ) -> None:
        sys_obj = self._system
        if sys_obj is None:
            return
        views = sys_obj.views()
        by_name = {v.name: v for v in views}
        focus = by_name.get(self._focus_name) or by_name.get("Sun") or (views[0] if views else None)
        if focus is None:
            return
        fx, fy, fz = focus.x, focus.y, focus.z
        sun = by_name.get("Sun")
        merc = by_name.get("Mercury")
        scene_unit_m = self._scene_unit_m()
        inv = 1.0 / scene_unit_m

        merc_dist_units = 20.0
        if sun is not None and merc is not None:
            merc_dist_units = math.dist((sun.x, sun.y, sun.z), (merc.x, merc.y, merc.z)) * inv

        if sun is not None:
            self._sun_scene_pos = QVector3D(
                (sun.x - fx) * inv, (sun.z - fz) * inv, -(sun.y - fy) * inv
            )
        else:
            self._sun_scene_pos = QVector3D(0.0, 0.0, 0.0)

        # Camera world position in scene units for distance-aware visual floor
        yaw_r = math.radians(self._cam_yaw_deg)
        pitch_r = math.radians(self._cam_pitch_deg)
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
                if not self._show_moons:
                    visible = False
                elif v.name != "Moon":
                    parent_v = by_name.get(v.parent or "")
                    if parent_v is not None:
                        p_dist_m = math.dist((v.x, v.y, v.z), (parent_v.x, parent_v.y, parent_v.z))
                        visible = (
                            self._focus_name in {v.parent, v.name}
                            or self._selected_name in {v.parent, v.name}
                            or (p_dist_m * inv > 1.2)
                        )
                    else:
                        visible = False

            r_units = self._display_radius_units(v, d_cam, scene_unit_m, merc_dist_units)
            if v.name == "Saturn":
                self._saturn_scene_pos = QVector3D(sx, sy, sz)
                self._saturn_display_r = r_units
                rx_ax, ry_ax, rz_pole = saturn_ring_axes()
                rn = _ecl_to_q3d(rz_pole)
                self._saturn_ring_normal = QVector3D(rn[0], rn[1], rn[2]).normalized()
                self._saturn_ring_quat = _basis_to_quat(_ecl_to_q3d(rx_ax), rn, _ecl_to_q3d(ry_ax))
            elif v.name == "Earth":
                self._earth_scene_pos = QVector3D(sx, sy, sz)
                self._earth_display_r = r_units
            elif v.name == "Moon":
                self._moon_scene_pos = QVector3D(sx, sy, sz)
                self._moon_display_r = r_units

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

            tex_url = self._tex_urls.get(v.name) or self._tex_urls.get(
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
                    "selected": v.name == self._selected_name,
                    "focused": v.name == self._focus_name,
                }
            )

            # Roster entry (exclude minor moons unless their parent is selected/focused)
            in_roster = (
                v.kind in {"star", "planet", "dwarf", "asteroid", "comet", "probe"}
                or v.name == "Moon"
                or (v.parent and v.parent in {self._selected_name, self._focus_name})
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
                        "selected": v.name == self._selected_name,
                        "focused": v.name == self._focus_name,
                        "hasRing": v.name == "Saturn",
                    }
                )

        self._bodies_payload = bodies_out
        self._body_model.sync_rows(bodies_out, textures_changed=textures_changed)
        self._roster_payload = roster_out

        # Telemetry for selected body
        sel = by_name.get(self._selected_name) or focus
        self._selected_info = self._build_telemetry(sys_obj, sel, sun)

        # Clock & mode labels
        utc_jd_val = sys_obj.current_jd() - TT_MINUS_UTC_S / DAY_S
        if self._use_local_time:
            unix_s = (utc_jd_val - 2_440_587.5) * DAY_S
            try:
                dt_loc = datetime.fromtimestamp(unix_s, tz=UTC).astimezone()
                self._clock_text = dt_loc.strftime("%Y-%m-%d %H:%M:%S %Z")
            except (OSError, OverflowError, ValueError):
                self._clock_text = jd_iso(utc_jd_val)
        else:
            self._clock_text = jd_iso(utc_jd_val)

        self._is_sandbox = sys_obj.mode == "sandbox" or sys_obj.counterfactual
        self._is_live = bool(sys_obj.wall_lock and not sys_obj.paused and not self._is_sandbox)
        self._is_paused = bool(sys_obj.paused)
        self._signed_rate = float(sys_obj.signed_rate)
        self._active_experiment = str(sys_obj.active_experiment or "")
        self._rate_text = signed_rate_label(
            sys_obj.signed_rate,
            wall_lock=sys_obj.wall_lock,
            paused=sys_obj.paused,
        )
        if self._is_sandbox:
            self._mode_text = "SANDBOX · IAS15"
        else:
            src = "DE440s" if "DE440s" in (sys_obj.epoch_tdb or "") else "J2000"
            self._mode_text = f"REAL SKY · {src}"

        if force_orbits:
            self._update_orbit_geometry()
            self._update_grid_geometry()

        self.stateChanged.emit()

    def _build_telemetry(
        self,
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
            d_sun_m = 0.0
            light_str = "0 s"

        surf_g = (
            (G_SI * body.mass / (body.radius**2)) if body.radius > 1.0 and body.mass > 0 else 0.0
        )
        a_au = hud.get("a_au")
        period_d = hud.get("period_day")
        if period_d is not None:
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
        return {
            "name": body.name,
            "kind": body.kind.capitalize(),
            "about": about,
            "dist": dist_label,
            "speed": f"{v_ms / 1000.0:.2f} km/s",
            "period": per_str,
            "ecc": f"{float(hud['e']):.4f}" if hud.get("e") is not None else "—",
            "inc": f"{float(hud['i_deg']):.2f}°" if hud.get("i_deg") is not None else "—",
            "radius": f"{body.radius / 1000.0:,.1f} km",
            "mass": f"{body.mass:.3e} kg" if body.mass > 0 else "test particle",
            "gravity": f"{surf_g:.2f} m/s²" if surf_g > 0 else "—",
            "lightTime": light_str,
            "aAu": f"{float(a_au):.4f} AU" if a_au is not None else "—",
            "energyErr": f"{sys_obj.energy_residual():.2e}",
            "massScale": float(sys_obj.mass_scales.get(body.name, 1.0)),
            "isEarth": body.name == "Earth",
            "isMassive": body.mass > 0.0,
        }

    def _update_orbit_geometry(self) -> None:
        if self._orbit_geom is None or self._system is None:
            return
        if not self._show_orbits:
            self._orbit_geom.set_segments(np.zeros((0, 7), dtype=np.float32))
            return
        sys_obj = self._system
        views = sys_obj.views()
        by_name = {v.name: v for v in views}
        focus = by_name.get(self._focus_name) or by_name.get("Sun")
        if focus is None:
            return
        focus_pos = (focus.x, focus.y, focus.z)
        scene_unit_m = self._scene_unit_m()
        inv = 1.0 / scene_unit_m
        orbits: list[dict[str, Any]] = []

        for v in views:
            if v.tracer or v.name == "Sun":
                continue
            if v.kind == "moon":
                if not self._show_moons:
                    continue
                if v.name != "Moon" and v.parent not in {self._focus_name, self._selected_name}:
                    continue
            vis = BODY_VISUALS.get(v.name, {})
            r_c, g_c, b_c = _hex_to_rgb_tuple(str(vis.get("accent") or "#8b7cf6"))
            alpha = 0.72 if v.name in {self._selected_name, self._focus_name} else 0.34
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

        self._orbit_geom.set_segments(build_orbit_line_buffer(orbits))

    def _update_grid_geometry(self) -> None:
        if self._grid_geom is None or self._system is None or not self._show_grid:
            return
        scene_unit_m = self._scene_unit_m()
        scale_au = AU_M / scene_unit_m
        self._grid_geom.rebuild(
            scale_au=scale_au,
            origin_scene=(
                self._sun_scene_pos.x(),
                self._sun_scene_pos.y(),
                self._sun_scene_pos.z(),
            ),
        )

    # --------------------------------------------------------- QML properties

    @Property(QObject, constant=True)
    def bodyModel(self) -> QObject:
        return self._body_model

    @Property("QVariantList", notify=stateChanged)
    def bodies(self) -> list[dict[str, Any]]:
        return self._bodies_payload

    @Property("QVariantList", notify=stateChanged)
    def roster(self) -> list[dict[str, Any]]:
        return self._roster_payload

    @Property("QVariantMap", notify=stateChanged)
    def selectedInfo(self) -> dict[str, Any]:
        return self._selected_info

    @Property("QVariantMap", notify=texturesChanged)
    def texUrls(self) -> dict[str, str]:
        return self._tex_urls

    @Property(str, notify=stateChanged)
    def selectedName(self) -> str:
        return self._selected_name

    @Property(str, notify=stateChanged)
    def focusName(self) -> str:
        return self._focus_name

    @Property(str, notify=stateChanged)
    def clockText(self) -> str:
        return self._clock_text

    @Property(str, notify=stateChanged)
    def rateText(self) -> str:
        return self._rate_text

    @Property(str, notify=stateChanged)
    def modeText(self) -> str:
        return self._mode_text

    @Property(bool, notify=stateChanged)
    def isSandbox(self) -> bool:
        return self._is_sandbox

    @Property(bool, notify=stateChanged)
    def isLive(self) -> bool:
        return self._is_live

    @Property(bool, notify=stateChanged)
    def isPaused(self) -> bool:
        return self._is_paused

    @Property(float, notify=stateChanged)
    def signedRate(self) -> float:
        return self._signed_rate

    @Property(str, notify=stateChanged)
    def scaleMode(self) -> str:
        return self._scale_mode

    @Property(bool, notify=stateChanged)
    def showOrbits(self) -> bool:
        return self._show_orbits

    @Property(bool, notify=stateChanged)
    def showLabels(self) -> bool:
        return self._show_labels

    @Property(bool, notify=stateChanged)
    def showMoons(self) -> bool:
        return self._show_moons

    @Property(bool, notify=stateChanged)
    def showGrid(self) -> bool:
        return self._show_grid

    @Property(str, notify=stateChanged)
    def statusNote(self) -> str:
        return self._status_note

    @Property(int, notify=stateChanged)
    def fps(self) -> int:
        return self._fps

    @Property(str, notify=stateChanged)
    def activeExperiment(self) -> str:
        return self._active_experiment

    @Property(QVector3D, notify=stateChanged)
    def sunScenePos(self) -> QVector3D:
        return self._sun_scene_pos

    @Property(QVector3D, notify=stateChanged)
    def saturnScenePos(self) -> QVector3D:
        return self._saturn_scene_pos

    @Property(float, notify=stateChanged)
    def saturnDisplayRadius(self) -> float:
        return self._saturn_display_r

    @Property(QVector3D, notify=stateChanged)
    def saturnRingNormal(self) -> QVector3D:
        return self._saturn_ring_normal

    @Property(QQuaternion, notify=stateChanged)
    def saturnRingQuat(self) -> QQuaternion:
        return self._saturn_ring_quat

    @Property(QVector3D, notify=stateChanged)
    def earthScenePos(self) -> QVector3D:
        return self._earth_scene_pos

    @Property(float, notify=stateChanged)
    def earthDisplayRadius(self) -> float:
        return self._earth_display_r

    @Property(QVector3D, notify=stateChanged)
    def moonScenePos(self) -> QVector3D:
        return self._moon_scene_pos

    @Property(float, notify=stateChanged)
    def moonDisplayRadius(self) -> float:
        return self._moon_display_r

    @Property(QQuaternion, constant=True)
    def milkyWayQuat(self) -> QQuaternion:
        return self._milky_way_quat

    @Property(float, notify=stateChanged)
    def camDistM(self) -> float:
        return self._cam_dist_m

    # --------------------------------------------------------- QML slots

    @Slot(float, float, float)
    def syncCamera(self, dist_m: float, yaw_deg: float, pitch_deg: float) -> None:
        focus = self._system.nbody.find(self._focus_name) if self._system else None
        min_d = (focus.radius * 2.3) if focus is not None and focus.radius > 1000.0 else 50_000.0
        clamped = max(min_d, min(140.0 * AU_M, float(dist_m)))
        changed = abs(clamped - self._cam_dist_m) / max(self._cam_dist_m, 1.0) > 0.002
        self._cam_dist_m = clamped
        self._cam_yaw_deg = float(yaw_deg)
        self._cam_pitch_deg = float(pitch_deg)
        if changed:
            self._rebuild_frame_payload(force_orbits=True)

    @Slot(int)
    def reportFps(self, value: int) -> None:
        self._fps = max(0, int(value))

    @Slot(str)
    def selectBody(self, name: str) -> None:
        if not name or self._system is None:
            return
        if self._system.nbody.find(name) is None:
            return
        self._selected_name = name
        self._system.lock = name
        self._rebuild_frame_payload(force_orbits=True)

    @Slot(str)
    def flyToBody(self, name: str) -> None:
        if not name or self._system is None:
            return
        body = self._system.nbody.find(name)
        if body is None:
            return
        self._focus_name = name
        self._selected_name = name
        self._system.lock = name
        if name == "Sun":
            target_d = 26.0 * AU_M
            yaw, pitch = 34.0, 28.0
        elif body.kind == "star":
            target_d = max(body.radius * 8.0, 0.4 * AU_M)
            yaw, pitch = 34.0, 22.0
        elif name == "Saturn":
            target_d = body.radius * 6.2
            yaw, pitch = 28.0, 20.0
        elif body.kind == "planet":
            target_d = body.radius * 3.8
            yaw, pitch = 32.0, 16.0
        else:
            target_d = max(body.radius * 4.5, 400_000.0)
            yaw, pitch = 25.0, 18.0
        self._cam_dist_m = target_d
        self.cameraFlyRequested.emit(target_d, yaw, pitch)
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def frameOverview(self) -> None:
        self.flyToBody("Sun")

    @Slot()
    def togglePlay(self) -> None:
        sys_obj = self._ensure_system()
        sys_obj.paused = not sys_obj.paused
        self._rebuild_frame_payload()

    @Slot(float)
    def setRate(self, rate: float) -> None:
        sys_obj = self._ensure_system()
        sys_obj.set_signed_rate(float(rate))
        sys_obj.paused = False
        self._rebuild_frame_payload()

    @Slot(int)
    def nudgeRate(self, direction: int) -> None:
        """Step through intuitive signed rate ladder (-1y .. -1x .. +1x .. +1y)."""
        ladder = [
            -RATE_YEAR,
            -RATE_MONTH,
            -RATE_WEEK,
            -RATE_DAY,
            -RATE_HOUR,
            -RATE_MINUTE,
            -RATE_REALTIME,
            RATE_REALTIME,
            RATE_MINUTE,
            RATE_HOUR,
            RATE_DAY,
            RATE_WEEK,
            RATE_MONTH,
            RATE_YEAR,
        ]
        sys_obj = self._ensure_system()
        cur = float(sys_obj.signed_rate)
        idx = min(range(len(ladder)), key=lambda i: abs(ladder[i] - cur))
        nxt = max(0, min(len(ladder) - 1, idx + (1 if direction >= 0 else -1)))
        sys_obj.set_signed_rate(ladder[nxt])
        sys_obj.paused = False
        self._rebuild_frame_payload()

    @Slot()
    def reverseDirection(self) -> None:
        sys_obj = self._ensure_system()
        cur = float(sys_obj.signed_rate)
        if abs(cur) <= 1.0 + 1e-6:
            sys_obj.set_signed_rate(-RATE_DAY if cur > 0 else RATE_DAY)
        else:
            sys_obj.set_signed_rate(-cur)
        sys_obj.paused = False
        self._rebuild_frame_payload()

    @Slot()
    def snapNow(self) -> None:
        sys_obj = self._ensure_system()
        if sys_obj.mode == "sandbox":
            sys_obj.reset_to_live()
        else:
            sys_obj.wall_lock = True
            sys_obj.paused = False
            sys_obj.rate = 1.0
            sys_obj.signed_rate = 1.0
            sys_obj._apply_ephemeris_states(tdb_jd_now())
        self._rebuild_frame_payload(force_orbits=True)

    @Slot(str)
    def jumpToIsoDate(self, iso_text: str) -> None:
        sys_obj = self._ensure_system()
        try:
            jd = iso_to_jd(iso_text)
        except ValueError:
            return
        sys_obj.jump_to_jd(jd)
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def toggleClockZone(self) -> None:
        self._use_local_time = not self._use_local_time
        self._rebuild_frame_payload()

    @Slot()
    def toggleScaleMode(self) -> None:
        self._scale_mode = "true" if self._scale_mode == "smart" else "smart"
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def toggleOrbits(self) -> None:
        self._show_orbits = not self._show_orbits
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def toggleLabels(self) -> None:
        self._show_labels = not self._show_labels
        self.stateChanged.emit()

    @Slot()
    def toggleMoons(self) -> None:
        self._show_moons = not self._show_moons
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def toggleGrid(self) -> None:
        self._show_grid = not self._show_grid
        self._update_grid_geometry()
        self.stateChanged.emit()

    # --------------------------------------------------------- Simulation Studio slots

    @Slot(str, float)
    def setBodyMassScale(self, name: str, factor: float) -> None:
        sys_obj = self._ensure_system()
        if sys_obj.set_body_mass_scale(name, float(factor)):
            self._rebuild_frame_payload(force_orbits=True)

    @Slot(str, float, float, float)
    def applyDeltaV(self, name: str, prograde: float, radial: float, normal: float) -> None:
        sys_obj = self._ensure_system()
        if sys_obj.apply_orbital_dv(
            name, prograde=float(prograde), radial=float(radial), normal=float(normal)
        ):
            self._rebuild_frame_payload(force_orbits=True)

    @Slot(str)
    def spawnBody(self, preset: str) -> None:
        sys_obj = self._ensure_system()
        label = sys_obj.spawn_sandbox_body(preset, anchor=self._selected_name)
        self._selected_name = label
        if sys_obj.paused or abs(sys_obj.signed_rate) <= 1.0:
            sys_obj.set_signed_rate(RATE_WEEK)
            sys_obj.paused = False
        self._rebuild_frame_payload(force_orbits=True)

    @Slot(str)
    def runExperiment(self, preset_id: str) -> None:
        sys_obj = self._ensure_system()
        res = sys_obj.run_experiment(preset_id)
        focus = str(res.get("focus") or "Sun")
        self._selected_name = str(res.get("spawned") or focus)
        self._focus_name = focus
        if focus == "Sun":
            self._cam_dist_m = 26.0 * AU_M
            self.cameraFlyRequested.emit(26.0 * AU_M, 34.0, 28.0)
        else:
            self.flyToBody(focus)
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def resetToLive(self) -> None:
        sys_obj = self._ensure_system()
        sys_obj.reset_to_live()
        if self._focus_name not in {p.name for p in sys_obj.nbody.particles}:
            self._focus_name = "Sun"
        if self._selected_name not in {p.name for p in sys_obj.nbody.particles}:
            self._selected_name = "Earth"
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def requestEnterEarth(self) -> None:
        self.enterEarthRequested.emit()

    @Slot()
    def requestHands(self) -> None:
        self.openHandsRequested.emit()

    @Slot()
    def requestClose(self) -> None:
        self.closeRequested.emit()
