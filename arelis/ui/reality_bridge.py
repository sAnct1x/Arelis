"""Qt Quick 3D controller bridging SolarSystem (DE440s + REBOUND IAS15) to QML.

Uses floating-origin dynamic scaling centered on the focused body so the camera
stays at a constant 60 scene units from the focus body from 80 AU overview down
to 2.2x planet radius with zero float32 jitter.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QQuaternion, QVector3D

from arelis.physics.clocks import (
    RATE_DAY,
    RATE_HOUR,
    RATE_MINUTE,
    RATE_MONTH,
    RATE_REALTIME,
    RATE_WEEK,
    RATE_YEAR,
    iso_to_jd,
    tdb_jd_now,
)
from arelis.physics.constants import AU_M
from arelis.physics.engine import rebound_available
from arelis.physics.ephem import de440s_ready, ensure_de440s
from arelis.physics.maps import best_texture_path, download_all_maps_parallel
from arelis.physics.runtime import get_system, set_system
from arelis.physics.scene import BodyView, SolarSystem
from arelis.ui.reality_bridge_frame import (
    build_telemetry,
    display_radius_units,
    rebuild_frame_payload,
    update_grid_geometry,
    update_orbit_geometry,
)
from arelis.ui.reality_bridge_math import (
    _CAM_SCENE_DIST,
    _SPEED_C_M_S,
    TEXTURE_BODY_NAMES,
    _AssetBox,
    _basis_to_quat,
    _body_frame_to_sphere_quat,
    _compute_orbit_polyline,
    _ecl_to_q3d,
    _file_url,
    _hex_to_rgb_tuple,
    _milky_way_quat,
)
from arelis.ui.reality_bridge_model import BodyListModel

__all__ = [
    "_CAM_SCENE_DIST",
    "_SPEED_C_M_S",
    "BodyListModel",
    "RealitySolarController",
    "_AssetBox",
    "_basis_to_quat",
    "_body_frame_to_sphere_quat",
    "_compute_orbit_polyline",
    "_ecl_to_q3d",
    "_file_url",
    "_hex_to_rgb_tuple",
    "_milky_way_quat",
]

log = logging.getLogger(__name__)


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
        if self._ensure_system() is None:
            self._start_background_assets()
            return
        self._start_background_assets()
        self._last_tick_t = time.perf_counter()
        self._rebuild_frame_payload(force_orbits=True)
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _ensure_system(self) -> SolarSystem | None:
        sys_obj = get_system()
        if sys_obj is None:
            if not rebound_available():
                self._system = None
                return None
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
        new_urls = {n: _file_url(best_texture_path(n)) for n in TEXTURE_BODY_NAMES}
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
        if sys_obj is None:
            return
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
        return display_radius_units(
            self._scale_mode, body, dist_from_cam_units, scene_unit_m, merc_dist_units
        )

    def _rebuild_frame_payload(
        self,
        *,
        force_orbits: bool = False,
        textures_changed: bool = False,
    ) -> None:
        rebuild_frame_payload(
            self, force_orbits=force_orbits, textures_changed=textures_changed
        )

    def _build_telemetry(
        self,
        sys_obj: SolarSystem,
        body: BodyView,
        sun: BodyView | None,
    ) -> dict[str, Any]:
        return build_telemetry(sys_obj, body, sun)

    def _update_orbit_geometry(self) -> None:
        update_orbit_geometry(self)

    def _update_grid_geometry(self) -> None:
        update_grid_geometry(self)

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
            target_d = max(body.radius * 10.0, 0.08 * AU_M)
            yaw, pitch = 28.0, 18.0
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
        if self._system is None:
            return
        self._focus_name = "Sun"
        self._selected_name = "Sun"
        self._system.lock = "Sun"
        target_d = 26.0 * AU_M
        self._cam_dist_m = target_d
        self.cameraFlyRequested.emit(target_d, 34.0, 28.0)
        self._rebuild_frame_payload(force_orbits=True)

    @Slot()
    def togglePlay(self) -> None:
        sys_obj = self._ensure_system()
        if sys_obj is None:
            return
        sys_obj.paused = not sys_obj.paused
        self._rebuild_frame_payload()

    @Slot(float)
    def setRate(self, rate: float) -> None:
        sys_obj = self._ensure_system()
        if sys_obj is None:
            return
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
        if sys_obj is None:
            return
        cur = float(sys_obj.signed_rate)
        idx = min(range(len(ladder)), key=lambda i: abs(ladder[i] - cur))
        nxt = max(0, min(len(ladder) - 1, idx + (1 if direction >= 0 else -1)))
        sys_obj.set_signed_rate(ladder[nxt])
        sys_obj.paused = False
        self._rebuild_frame_payload()

    @Slot()
    def reverseDirection(self) -> None:
        sys_obj = self._ensure_system()
        if sys_obj is None:
            return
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
        if sys_obj is None:
            return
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
        if sys_obj is None:
            return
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
        if sys_obj is None:
            return
        if sys_obj.set_body_mass_scale(name, float(factor)):
            self._rebuild_frame_payload(force_orbits=True)

    @Slot(str, float, float, float)
    def applyDeltaV(self, name: str, prograde: float, radial: float, normal: float) -> None:
        sys_obj = self._ensure_system()
        if sys_obj is None:
            return
        if sys_obj.apply_orbital_dv(
            name, prograde=float(prograde), radial=float(radial), normal=float(normal)
        ):
            self._rebuild_frame_payload(force_orbits=True)

    @Slot(str)
    def spawnBody(self, preset: str) -> None:
        sys_obj = self._ensure_system()
        if sys_obj is None:
            return
        label = sys_obj.spawn_sandbox_body(preset, anchor=self._selected_name)
        self._selected_name = label
        if sys_obj.paused or abs(sys_obj.signed_rate) <= 1.0:
            sys_obj.set_signed_rate(RATE_WEEK)
            sys_obj.paused = False
        self._rebuild_frame_payload(force_orbits=True)

    @Slot(str)
    def runExperiment(self, preset_id: str) -> None:
        sys_obj = self._ensure_system()
        if sys_obj is None:
            return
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
        if sys_obj is None:
            return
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
