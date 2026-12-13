"""Qt Quick 3D bridge and controller for Reality Earth Zone V2.

Native D3D11/QRhi 3D Earth globe:
- Instant startup (<0.3s) with local 2K day/night/cloud maps + streamed disk-cached XYZ tiles.
- Persistent QAbstractListModel (EarthEntityModel) for 60 FPS zero-recreate markers.
- Lean SQLite-cached real-time feeds (CelesTrak SGP4, USGS, NASA EONET, adsb.lol, Open-Meteo).
- Continuous SQLite telemetry DVR (record, scrub, rewind, replay) + ffmpeg MP4 viewport capture.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QVector3D, QVector4D

from arelis.earth.frames import subsolar_lla
from arelis.earth.v2_buildings import fetch_city_buildings_mesh
from arelis.earth.v2_feeds import (
    EARTH_PLACES,
    LAYER_SPECS,
    EarthEntity,
    EarthFeedManager,
    EarthHttpCache,
)
from arelis.earth.v2_intel import EarthWatchZoneStore
from arelis.earth.v2_radar import EarthRadarManager, RadarPatch
from arelis.earth.v2_recorder import EarthDvrRecorder, EarthVideoRecorder, find_ffmpeg
from arelis.earth.v2_tiles import TILE_STYLES, EarthTileManager, TilePatch
from arelis.physics.maps import best_texture_path
from arelis.ui.reality_earth_actions import (
    enter_dvr_session,
    local_place_matches,
    return_to_live,
    scrub_dvr,
    set_basemap,
    set_dvr_rate,
    toggle_dvr_record,
    toggle_mp4_record,
    update_camera_view,
)
from arelis.ui.reality_earth_frame import (
    format_entity_info,
    rebuild_layer_list,
    tick_earth_controller,
    update_tracks_geometry,
)
from arelis.ui.reality_earth_model import (
    GLOBE_RADIUS,
    EarthEntityModel,
    _file_url,
    _hex_to_rgba,
    _subsolar_vec3,
    lla_to_q3d,
)
from arelis.ui.reality_geom import EarthBuildingsGeometry, OrbitCurvesGeometry

__all__ = [
    "GLOBE_RADIUS",
    "EarthEntityModel",
    "RealityEarthController",
    "_file_url",
    "_hex_to_rgba",
    "_subsolar_vec3",
    "get_active_earth_v2",
    "lla_to_q3d",
]

_ACTIVE_EARTH_V2: RealityEarthController | None = None


def get_active_earth_v2() -> RealityEarthController | None:
    """Return the live RealityEarthController so Arelis AI tools can drive it."""
    global _ACTIVE_EARTH_V2
    if _ACTIVE_EARTH_V2 is None:
        return None
    try:
        import shiboken6

        if not shiboken6.isValid(_ACTIVE_EARTH_V2):
            _ACTIVE_EARTH_V2 = None
            return None
    except Exception:  # fail-soft on optional bridge/MP4 callback
        pass
    return _ACTIVE_EARTH_V2


class RealityEarthController(QObject):
    """Main QML-bound controller for the native Qt Quick 3D Earth Zone."""

    frameChanged = Signal()  # noqa: N815
    layersChanged = Signal()  # noqa: N815
    selectionChanged = Signal()  # noqa: N815
    basemapChanged = Signal()  # noqa: N815
    tilePatchChanged = Signal()  # noqa: N815
    dvrChanged = Signal()  # noqa: N815
    mp4Changed = Signal()  # noqa: N815
    searchChanged = Signal()  # noqa: N815
    flyToRequested = Signal(float, float, float)  # noqa: N815
    backToSolarRequested = Signal()  # noqa: N815
    closeRequested = Signal()  # noqa: N815
    watchZonesChanged = Signal()  # noqa: N815
    buildingsChanged = Signal()  # noqa: N815
    radarChanged = Signal()  # noqa: N815
    _patchReadyInternal = Signal(object)  # noqa: N815
    _radarReadyInternal = Signal(object)  # noqa: N815
    _buildingsReadyInternal = Signal(object, int, str)  # noqa: N815
    _searchReadyInternal = Signal(int, object, bool)  # noqa: N815

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        allow_network: bool = True,
        cache_path: Path | None = None,
        dvr_path: Path | None = None,
        tiles_dir: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self._entity_model = EarthEntityModel(self)
        self._tracks_geom: OrbitCurvesGeometry | None = None
        self._buildings_geom: EarthBuildingsGeometry | None = None

        self._cache = EarthHttpCache(cache_path)
        self._feeds = EarthFeedManager(self._cache, allow_network=allow_network)
        self._dvr = EarthDvrRecorder(dvr_path, sample_interval_s=2.0)
        self._watch = EarthWatchZoneStore(self._dvr.db_path)
        self._video = EarthVideoRecorder(fps=30)
        self._tiles = EarthTileManager(
            tiles_dir,
            allow_network=allow_network,
            on_patch_ready=self._on_tile_patch_thread,
        )
        self._radar = EarthRadarManager(
            self._cache,
            tiles_dir,
            allow_network=allow_network,
            on_patch_ready=self._on_radar_patch_thread,
        )
        self._patchReadyInternal.connect(self._apply_tile_patch)
        self._radarReadyInternal.connect(self._apply_radar_patch)
        self._buildingsReadyInternal.connect(self._apply_buildings_mesh)

        # Register as active process-wide V2 controller for Arelis AI tools
        global _ACTIVE_EARTH_V2
        _ACTIVE_EARTH_V2 = self

        # Base 2K textures (instant startup, already on disk!)
        self._day_url = _file_url(best_texture_path("Earth"))
        self._night_url = _file_url(best_texture_path("Earth_night"))
        self._cloud_url = _file_url(best_texture_path("Earth_clouds"))

        # Basemap & tile patch state
        self._basemap = "satellite"
        self._show_clouds = True
        self._show_grid = False
        self._show_buildings = True
        self._building_count = 0
        self._building_cell: tuple[int, int] | None = None
        self._building_inflight = False
        self._patch_url = ""
        self._patch_bounds = QVector4D(0.0, 1.0, 0.0, 1.0)
        self._patch_enabled = False
        self._bg_patch_url = ""
        self._bg_patch_bounds = QVector4D(0.0, 1.0, 0.0, 1.0)
        self._bg_patch_enabled = False
        self._tile_info = "2K Base Globe"

        # Live precipitation radar overlay
        self._show_radar = False
        self._radar_url = ""
        self._radar_bounds = QVector4D(0.0, 1.0, 0.0, 1.0)
        self._radar_enabled = False

        # Watch zones & live security alerts
        self._watch_zones: list[dict[str, Any]] = [z.to_dict() for z in self._watch.list_zones()]
        self._watch_alerts: list[dict[str, Any]] = []
        self._cam_refresh_nonce = 0
        self._last_cam_nonce = time.perf_counter()

        # Camera state reported by QML
        lat0, lon0 = subsolar_lla()
        self._cam_lat = lat0
        self._cam_lon = lon0
        self._cam_alt_km = 14000.0

        # Layer toggles
        self._layers: dict[str, bool] = {s["id"]: bool(s["default"]) for s in LAYER_SPECS}
        self._layer_list: list[dict[str, Any]] = []
        self._api_summary = "Cache 100% · 0 req"
        self._api_providers: list[dict[str, Any]] = []

        # Selection & tracking
        self._selected_id = ""
        self._selected_info: dict[str, Any] = {}
        self._following_id = ""
        self._latest_entities: dict[str, EarthEntity] = {}
        self._entity_count = 0

        # Time & DVR playback state
        self._mode = "live"  # "live" | "dvr"
        self._dvr_session_id = -1
        self._dvr_start_unix = 0.0
        self._dvr_end_unix = 0.0
        self._dvr_cursor_unix = time.time()
        self._dvr_rate = 1.0  # signed playback speed (-30..+30, 0=paused)
        self._dvr_sessions: list[dict[str, Any]] = self._dvr.list_sessions()
        self._sim_unix = time.time()
        self._sun_dir = _subsolar_vec3(self._sim_unix)
        self._cloud_drift = 0.0

        # MP4 capture state
        self._view_grabber: Any = None
        self._mp4_recording = False
        self._mp4_elapsed = "00:00"
        self._last_mp4_path = ""
        self._ffmpeg_available = find_ffmpeg() is not None

        # Search results (non-blocking async Nominatim with generation guard)
        self._search_results: list[dict[str, Any]] = list(EARTH_PLACES[:8])
        self._search_gen = 0
        self._searchReadyInternal.connect(self._on_search_ready)

        # FPS & timers
        self._fps = 0
        self._fps_frames = 0
        self._fps_t0 = time.perf_counter()
        self._last_tick = time.perf_counter()
        self._last_feed_check = 0.0
        self._last_status_sync = 0.0
        self._last_track_sync = 0.0
        self._last_entity_sync = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # 60 Hz smooth entity/DVR/FPS tick
        self._timer.timeout.connect(self._tick)

        self._rebuild_layer_list()

    def attach_view_grabber(self, fn: Any) -> None:
        self._view_grabber = fn

    def start(self) -> None:
        self._last_tick = time.perf_counter()
        self._feeds.request_refresh(
            self._layers,
            center_lat=self._cam_lat,
            center_lon=self._cam_lon,
            alt_km=self._cam_alt_km,
        )
        self._timer.start()
        self._tick()

    def stop(self) -> None:
        self._timer.stop()
        if self._mp4_recording:
            self.toggleMp4Record()

    def shutdown(self) -> None:
        global _ACTIVE_EARTH_V2
        if _ACTIVE_EARTH_V2 is self:
            _ACTIVE_EARTH_V2 = None
        self.stop()
        self._tiles.close()
        self._radar.close()
        self._feeds.close()
        self._watch.close()
        self._dvr.close()

    # --- QML Properties ---

    @Property(QObject, constant=True)
    def entityModel(self) -> QObject:
        return self._entity_model

    @Property(str, constant=True)
    def dayMapUrl(self) -> str:
        return self._day_url

    @Property(str, constant=True)
    def nightMapUrl(self) -> str:
        return self._night_url

    @Property(str, constant=True)
    def cloudMapUrl(self) -> str:
        return self._cloud_url

    @Property(str, notify=basemapChanged)
    def basemap(self) -> str:
        return self._basemap

    @Property(float, notify=basemapChanged)
    def styleMode(self) -> float:
        return {"satellite": 0.0, "dark": 1.0, "streets": 2.0}.get(self._basemap, 0.0)

    @Property(bool, notify=basemapChanged)
    def showClouds(self) -> bool:
        return self._show_clouds

    @Property(bool, notify=radarChanged)
    def showRadar(self) -> bool:
        return self._show_radar

    @Property(str, notify=radarChanged)
    def radarMapUrl(self) -> str:
        return self._radar_url

    @Property(QVector4D, notify=radarChanged)
    def radarBounds(self) -> QVector4D:
        return self._radar_bounds

    @Property(bool, notify=radarChanged)
    def radarEnabled(self) -> bool:
        return self._radar_enabled and self._show_radar

    @Property(bool, notify=basemapChanged)
    def showGrid(self) -> bool:
        return self._show_grid

    @Property(bool, notify=buildingsChanged)
    def showBuildings(self) -> bool:
        return self._show_buildings

    @Property(int, notify=buildingsChanged)
    def buildingCount(self) -> int:
        return self._building_count

    @Property("QVariantList", notify=watchZonesChanged)
    def watchZones(self) -> list[dict[str, Any]]:
        return self._watch_zones

    @Property("QVariantList", notify=watchZonesChanged)
    def watchAlerts(self) -> list[dict[str, Any]]:
        return self._watch_alerts

    @Property(int, notify=frameChanged)
    def camRefreshNonce(self) -> int:
        return self._cam_refresh_nonce

    @Property(str, notify=tilePatchChanged)
    def patchMapUrl(self) -> str:
        return self._patch_url

    @Property(QVector4D, notify=tilePatchChanged)
    def patchBounds(self) -> QVector4D:
        return self._patch_bounds

    @Property(bool, notify=tilePatchChanged)
    def patchEnabled(self) -> bool:
        return self._patch_enabled

    @Property(str, notify=tilePatchChanged)
    def bgPatchMapUrl(self) -> str:
        return self._bg_patch_url

    @Property(QVector4D, notify=tilePatchChanged)
    def bgPatchBounds(self) -> QVector4D:
        return self._bg_patch_bounds

    @Property(bool, notify=tilePatchChanged)
    def bgPatchEnabled(self) -> bool:
        return self._bg_patch_enabled

    @Property(str, notify=tilePatchChanged)
    def tileInfo(self) -> str:
        return self._tile_info

    @Property(QVector3D, notify=frameChanged)
    def sunDir(self) -> QVector3D:
        return self._sun_dir

    @Property(float, notify=frameChanged)
    def cloudDrift(self) -> float:
        return self._cloud_drift

    @Property(str, notify=frameChanged)
    def utcText(self) -> str:
        return datetime.fromtimestamp(self._sim_unix, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    @Property(int, notify=frameChanged)
    def fps(self) -> int:
        return self._fps

    @Property(int, notify=frameChanged)
    def entityCount(self) -> int:
        return self._entity_count

    @Property(float, notify=frameChanged)
    def camLat(self) -> float:
        return self._cam_lat

    @Property(float, notify=frameChanged)
    def camLon(self) -> float:
        return self._cam_lon

    @Property(float, notify=frameChanged)
    def camAltKm(self) -> float:
        return self._cam_alt_km

    @Property("QVariantList", notify=layersChanged)
    def layersModel(self) -> list[dict[str, Any]]:
        return self._layer_list

    @Property(str, notify=layersChanged)
    def apiSummary(self) -> str:
        return self._api_summary

    @Property("QVariantList", notify=layersChanged)
    def apiProviders(self) -> list[dict[str, Any]]:
        return self._api_providers

    @Property(str, notify=selectionChanged)
    def selectedId(self) -> str:
        return self._selected_id

    @Property("QVariantMap", notify=selectionChanged)
    def selectedInfo(self) -> dict[str, Any]:
        return self._selected_info

    @Property(str, notify=selectionChanged)
    def followingId(self) -> str:
        return self._following_id

    @Property(str, notify=dvrChanged)
    def mode(self) -> str:
        return self._mode

    @Property(bool, notify=dvrChanged)
    def dvrRecording(self) -> bool:
        return self._dvr.recording

    @Property(int, notify=dvrChanged)
    def dvrSessionId(self) -> int:
        return self._dvr_session_id

    @Property(float, notify=dvrChanged)
    def dvrProgress(self) -> float:
        if self._mode != "dvr" or self._dvr_end_unix <= self._dvr_start_unix:
            return 1.0
        return max(
            0.0,
            min(
                1.0,
                (self._dvr_cursor_unix - self._dvr_start_unix)
                / (self._dvr_end_unix - self._dvr_start_unix),
            ),
        )

    @Property(float, notify=dvrChanged)
    def dvrRate(self) -> float:
        return self._dvr_rate

    @Property(str, notify=dvrChanged)
    def dvrRateLabel(self) -> str:
        if self._mode == "live":
            return "LIVE"
        if abs(self._dvr_rate) < 1e-6:
            return "PAUSED"
        sign = "+" if self._dvr_rate > 0 else ""
        return f"{sign}{int(self._dvr_rate)}x"

    @Property("QVariantList", notify=dvrChanged)
    def dvrSessions(self) -> list[dict[str, Any]]:
        return self._dvr_sessions

    @Property(bool, notify=mp4Changed)
    def mp4Recording(self) -> bool:
        return self._mp4_recording

    @Property(str, notify=mp4Changed)
    def mp4Elapsed(self) -> str:
        return self._mp4_elapsed

    @Property(str, notify=mp4Changed)
    def lastMp4Path(self) -> str:
        return self._last_mp4_path

    @Property(bool, constant=True)
    def ffmpegAvailable(self) -> bool:
        return self._ffmpeg_available

    @Property("QVariantList", notify=searchChanged)
    def searchResults(self) -> list[dict[str, Any]]:
        return self._search_results

    # --- QML Slots ---

    @Slot(QObject)
    def attachTracksGeometry(self, geom: QObject) -> None:
        if isinstance(geom, OrbitCurvesGeometry):
            self._tracks_geom = geom
            self._update_tracks_geometry()

    @Slot(QObject)
    def attachBuildingsGeometry(self, geom: QObject) -> None:
        if isinstance(geom, EarthBuildingsGeometry):
            self._buildings_geom = geom

    @Slot()
    def toggleBuildings(self) -> None:
        self._show_buildings = not self._show_buildings
        if not self._show_buildings and self._buildings_geom is not None:
            import numpy as np

            self._buildings_geom.set_triangles(np.zeros((0, 9), dtype=np.float32))
            self._building_count = 0
            self._building_cell = None
        self.buildingsChanged.emit()

    @Slot(str, float, float, float)
    def addWatchZone(self, name: str, lat: float, lon: float, radius_km: float) -> None:
        self._watch.add_zone(name, lat, lon, radius_km)
        self._watch_zones = [z.to_dict() for z in self._watch.list_zones()]
        self.watchZonesChanged.emit()
        self._update_tracks_geometry()

    @Slot()
    def addWatchZoneHere(self) -> None:
        rad = max(15.0, min(500.0, self._cam_alt_km * 0.45))
        label = f"Watch {self._cam_lat:.2f}°, {self._cam_lon:.2f}°"
        self.addWatchZone(label, self._cam_lat, self._cam_lon, rad)

    @Slot(int)
    def removeWatchZone(self, zone_id: int) -> None:
        self._watch.remove_zone(int(zone_id))
        self._watch_zones = [z.to_dict() for z in self._watch.list_zones()]
        self.watchZonesChanged.emit()
        self._update_tracks_geometry()

    @Slot(float, float, float)
    def updateCameraView(self, lat: float, lon: float, alt_km: float) -> None:
        update_camera_view(self, lat, lon, alt_km)

    def _load_buildings_bg(self, lat: float, lon: float) -> None:
        try:
            verts, count, status = fetch_city_buildings_mesh(
                self._cache, lat, lon, allow_network=self._feeds.allow_network
            )
            self._buildingsReadyInternal.emit(verts, count, status)
        finally:
            self._building_inflight = False

    @Slot(object, int, str)
    def _apply_buildings_mesh(self, verts: Any, count: int, status: str) -> None:
        if self._buildings_geom is not None and self._show_buildings:
            self._buildings_geom.set_triangles(verts)
            self._building_count = int(count)
            self.buildingsChanged.emit()

    @Slot(str)
    def setBasemap(self, style: str) -> None:
        set_basemap(self, style)

    @Slot()
    def toggleClouds(self) -> None:
        self._show_clouds = not self._show_clouds
        self.basemapChanged.emit()

    @Slot()
    def toggleRadar(self) -> None:
        self._show_radar = not self._show_radar
        self.radarChanged.emit()
        if self._show_radar:
            self._radar.request_radar(self._cam_lat, self._cam_lon, self._cam_alt_km)

    @Slot()
    def toggleGrid(self) -> None:
        self._show_grid = not self._show_grid
        self.basemapChanged.emit()

    @Slot(str)
    def toggleLayer(self, layer_id: str) -> None:
        if layer_id not in self._layers:
            return
        self._layers[layer_id] = not self._layers[layer_id]
        self._rebuild_layer_list()
        if self._layers[layer_id] and self._mode == "live":
            self._feeds.request_refresh(
                self._layers,
                center_lat=self._cam_lat,
                center_lon=self._cam_lon,
                alt_km=self._cam_alt_km,
            )

    @Slot()
    def forceRefreshFeeds(self) -> None:
        self._feeds.request_refresh(
            self._layers,
            center_lat=self._cam_lat,
            center_lon=self._cam_lon,
            alt_km=self._cam_alt_km,
            force=True,
        )

    @Slot(str)
    def selectEntity(self, entity_id: str) -> None:
        self._selected_id = str(entity_id or "")
        if not self._selected_id:
            self._selected_info = {}
            self._following_id = ""
        else:
            ent = self._latest_entities.get(self._selected_id)
            if ent is not None:
                self._selected_info = self._format_entity_info(ent)
        self.selectionChanged.emit()
        self._update_tracks_geometry()

    @Slot()
    def toggleFollowSelected(self) -> None:
        if not self._selected_id:
            return
        self._following_id = "" if self._following_id == self._selected_id else self._selected_id
        self.selectionChanged.emit()

    def _local_place_matches(self, query: str) -> list[dict[str, Any]] | None:
        """Fast synchronous local gazetteer / lat-lon check (never touches network)."""
        return local_place_matches(query)

    def _run_async_search(self, gen: int, query: str, auto_fly: bool) -> None:
        try:
            hits = self._feeds.search_places(query)
        except Exception:  # fail-soft on async geocoder lookup
            hits = []
        self._searchReadyInternal.emit(gen, hits, auto_fly)

    def _on_search_ready(self, gen: int, hits: Any, auto_fly: bool) -> None:
        if gen != self._search_gen:
            return
        self._search_results = list(hits) if isinstance(hits, list) else []
        self.searchChanged.emit()
        if auto_fly and self._search_results:
            top = self._search_results[0]
            self.flyTo(
                float(top["lat"]),
                float(top["lon"]),
                float(top.get("alt_km") or 35.0),
            )

    @Slot(str)
    def searchPlaces(self, query: str) -> None:
        self._search_gen += 1
        gen = self._search_gen
        local = self._local_place_matches(query)
        if local is not None:
            self._search_results = local
            self.searchChanged.emit()
            return
        if len((query or "").strip()) < 3:
            return
        self._feeds._pool.submit(self._run_async_search, gen, query, False)

    @Slot(str)
    def submitSearch(self, query: str) -> None:
        q = (query or "").strip()
        if not q:
            return
        local = self._local_place_matches(q)
        if local:
            self._search_results = local
            self.searchChanged.emit()
            top = local[0]
            self.flyTo(float(top["lat"]), float(top["lon"]), float(top.get("alt_km") or 35.0))
            return
        self._search_gen += 1
        gen = self._search_gen
        self._feeds._pool.submit(self._run_async_search, gen, q, True)

    @Slot(float, float, float)
    def flyTo(self, lat: float, lon: float, alt_km: float) -> None:
        self._following_id = ""
        self.selectionChanged.emit()
        self.flyToRequested.emit(float(lat), float(lon), float(alt_km))

    @Slot()
    def flyToIss(self) -> None:
        for ent in self._latest_entities.values():
            if ent.layer == "iss":
                self.selectEntity(ent.id)
                self._following_id = ent.id
                self.selectionChanged.emit()
                self.flyToRequested.emit(ent.lat, ent.lon, 2200.0)
                return

    # --- DVR Telemetry Recording & Replay ---

    @Slot()
    def toggleDvrRecord(self) -> None:
        toggle_dvr_record(self)

    @Slot(int)
    def enterDvrSession(self, session_id: int) -> None:
        enter_dvr_session(self, session_id)

    @Slot(float)
    def scrubDvr(self, fraction: float) -> None:
        scrub_dvr(self, fraction)

    @Slot(float)
    def setDvrRate(self, rate: float) -> None:
        set_dvr_rate(self, rate)

    @Slot()
    def returnToLive(self) -> None:
        return_to_live(self)

    # --- MP4 Video Recording ---

    @Slot()
    def toggleMp4Record(self) -> None:
        toggle_mp4_record(self)

    @Slot()
    def backToSolar(self) -> None:
        self.backToSolarRequested.emit()

    @Slot()
    def closeWindow(self) -> None:
        self.closeRequested.emit()

    # --- Internal ---

    def _on_tile_patch_thread(self, patch: TilePatch) -> None:
        self._patchReadyInternal.emit(patch)

    def _on_radar_patch_thread(self, patch: RadarPatch) -> None:
        self._radarReadyInternal.emit(patch)

    @Slot(object)
    def _apply_radar_patch(self, patch: Any) -> None:
        if not isinstance(patch, RadarPatch):
            return
        self._radar_url = _file_url(patch.path)
        self._radar_bounds = QVector4D(patch.x_min, patch.x_max, patch.y_min, patch.y_max)
        self._radar_enabled = True
        self.radarChanged.emit()

    @Slot(object)
    def _apply_tile_patch(self, patch: Any) -> None:
        if not isinstance(patch, TilePatch):
            return
        if patch.style != self._basemap:
            return
        if patch.is_backdrop:
            self._bg_patch_url = _file_url(patch.path)
            self._bg_patch_bounds = QVector4D(patch.x_min, patch.x_max, patch.y_min, patch.y_max)
            self._bg_patch_enabled = True
            self.tilePatchChanged.emit()
            return
        self._patch_url = _file_url(patch.path)
        self._patch_bounds = QVector4D(patch.x_min, patch.x_max, patch.y_min, patch.y_max)
        self._patch_enabled = True
        credit = TILE_STYLES.get(patch.style, {}).get("credit", patch.style)
        self._tile_info = (
            f"{credit} · Z{patch.zoom} ({patch.cached_tiles} cached, {patch.fetched_tiles} new)"
        )
        self.tilePatchChanged.emit()

    def _rebuild_layer_list(self) -> None:
        rebuild_layer_list(self)

    @staticmethod
    def _format_entity_info(ent: EarthEntity) -> dict[str, Any]:
        return format_entity_info(ent)

    def _update_tracks_geometry(self) -> None:
        update_tracks_geometry(self)

    def _tick(self) -> None:
        tick_earth_controller(self)
