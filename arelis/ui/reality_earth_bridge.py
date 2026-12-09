"""Qt Quick 3D bridge and controller for Reality Earth Zone V2.

Native D3D11/QRhi 3D Earth globe:
- Instant startup (<0.3s) with local 2K day/night/cloud maps + streamed disk-cached XYZ tiles.
- Persistent QAbstractListModel (EarthEntityModel) for 60 FPS zero-recreate markers.
- Lean SQLite-cached real-time feeds (CelesTrak SGP4, USGS, NASA EONET, adsb.lol, Open-Meteo).
- Continuous SQLite telemetry DVR (record, scrub, rewind, replay) + ffmpeg MP4 viewport capture.
"""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
from PySide6.QtGui import QVector3D, QVector4D

from arelis.earth.frames import subsolar_lla
from arelis.earth.v2_buildings import fetch_city_buildings_mesh
from arelis.earth.v2_feeds import (
    EARTH_PLACES,
    EARTH_RADIUS_KM,
    LAYER_COLOR,
    LAYER_SPECS,
    EarthEntity,
    EarthFeedManager,
    EarthHttpCache,
)
from arelis.earth.v2_intel import EarthWatchZoneStore, watch_zone_ring_points
from arelis.earth.v2_radar import EarthRadarManager, RadarPatch
from arelis.earth.v2_recorder import EarthDvrRecorder, EarthVideoRecorder, find_ffmpeg
from arelis.earth.v2_tiles import TILE_STYLES, EarthTileManager, TilePatch
from arelis.physics.maps import best_texture_path
from arelis.ui.reality_geom import (
    EarthBuildingsGeometry,
    OrbitCurvesGeometry,
    build_orbit_line_buffer,
)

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


GLOBE_RADIUS = 500.0  # QtQuick3D #Sphere (r=50) scaled by 10.0


def lla_to_q3d(lat_deg: float, lon_deg: float, alt_m: float = 0.0) -> tuple[float, float, float]:
    """Convert geodetic (lat, lon, alt_m) to QtQuick3D globe scene coordinates.

    Matches QtQuick3D #Sphere orientation:
      +Y = North Pole, +Z = Prime Meridian (lon=0), +X = +90°E.
    """
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    # Slightly exaggerate low-altitude markers so surface pins never Z-fight the sphere
    alt_km = max(0.0, alt_m / 1000.0)
    r = GLOBE_RADIUS * (1.0 + max(0.0025, alt_km / EARTH_RADIUS_KM))
    cl = math.cos(lat)
    return (
        r * cl * math.sin(lon),
        r * math.sin(lat),
        r * cl * math.cos(lon),
    )


def _subsolar_vec3(unix_s: float) -> QVector3D:
    lat, lon = subsolar_lla(unix=unix_s)
    x, y, z = lla_to_q3d(lat, lon, 0.0)
    v = QVector3D(x, y, z)
    v.normalize()
    return v


def _file_url(path: Path | None) -> str:
    if path is None or not path.exists():
        return ""
    return QUrl.fromLocalFile(str(path.resolve())).toString()


def _hex_to_rgba(hex_color: str, alpha: float = 0.72) -> tuple[float, float, float, float]:
    h = (hex_color or "#5CE1E6").lstrip("#")
    if len(h) != 6:
        return (0.36, 0.88, 0.90, alpha)
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
        alpha,
    )


# ---------------------------------------------------------------------------
# Persistent 60 FPS Entity Model
# ---------------------------------------------------------------------------


class EarthEntityModel(QAbstractListModel):
    """Persistent QAbstractListModel for 3D pins & 2D projected labels."""

    EntityIdRole = Qt.ItemDataRole.UserRole + 1
    LayerIdRole = Qt.ItemDataRole.UserRole + 2
    TitleRole = Qt.ItemDataRole.UserRole + 3
    PxRole = Qt.ItemDataRole.UserRole + 4
    PyRole = Qt.ItemDataRole.UserRole + 5
    PzRole = Qt.ItemDataRole.UserRole + 6
    LatRole = Qt.ItemDataRole.UserRole + 7
    LonRole = Qt.ItemDataRole.UserRole + 8
    AltKmRole = Qt.ItemDataRole.UserRole + 9
    SpeedKtsRole = Qt.ItemDataRole.UserRole + 10
    HeadingRole = Qt.ItemDataRole.UserRole + 11
    MagnitudeRole = Qt.ItemDataRole.UserRole + 12
    DotColorRole = Qt.ItemDataRole.UserRole + 13
    MarkerScaleRole = Qt.ItemDataRole.UserRole + 14
    SourceRole = Qt.ItemDataRole.UserRole + 15
    IsSelectedRole = Qt.ItemDataRole.UserRole + 16
    PriorityRole = Qt.ItemDataRole.UserRole + 17

    _ROLES = {
        EntityIdRole: b"entityId",
        LayerIdRole: b"layerId",
        TitleRole: b"title",
        PxRole: b"px",
        PyRole: b"py",
        PzRole: b"pz",
        LatRole: b"lat",
        LonRole: b"lon",
        AltKmRole: b"altKm",
        SpeedKtsRole: b"speedKts",
        HeadingRole: b"heading",
        MagnitudeRole: b"magnitude",
        DotColorRole: b"dotColor",
        MarkerScaleRole: b"markerScale",
        SourceRole: b"source",
        IsSelectedRole: b"isSelected",
        PriorityRole: b"priority",
    }

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []

    def roleNames(self) -> dict[int, bytes]:  # type: ignore[override]
        return self._ROLES

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # type: ignore[override]  # noqa: B008
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # type: ignore[override]
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        key = self._ROLES.get(role)
        if key is None:
            return None
        return row.get(key.decode("utf-8"))

    def sync(self, rows: list[dict[str, Any]]) -> None:
        if len(rows) != len(self._rows):
            self.beginResetModel()
            self._rows = rows
            self.endResetModel()
            return
        self._rows = rows
        if rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(rows) - 1, 0),
                [
                    self.EntityIdRole,
                    self.LayerIdRole,
                    self.TitleRole,
                    self.PxRole,
                    self.PyRole,
                    self.PzRole,
                    self.LatRole,
                    self.LonRole,
                    self.AltKmRole,
                    self.SpeedKtsRole,
                    self.HeadingRole,
                    self.MagnitudeRole,
                    self.DotColorRole,
                    self.MarkerScaleRole,
                    self.SourceRole,
                    self.IsSelectedRole,
                    self.PriorityRole,
                ],
            )


# ---------------------------------------------------------------------------
# Earth Zone V2 Controller
# ---------------------------------------------------------------------------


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
        self._cam_lat = float(lat)
        self._cam_lon = float(lon)
        self._cam_alt_km = float(alt_km)
        if self._basemap == "satellite" and self._cam_alt_km > 4500.0:
            if self._patch_enabled or self._bg_patch_enabled:
                self._patch_enabled = False
                self._bg_patch_enabled = False
                self._tile_info = "2K Base Globe"
                self.tilePatchChanged.emit()
        else:
            self._tiles.request_patch(self._basemap, self._cam_lat, self._cam_lon, self._cam_alt_km)
        if self._show_radar:
            self._radar.request_radar(self._cam_lat, self._cam_lon, self._cam_alt_km)
        # Stream worldwide OSM 3D extruded buildings when zoomed into a city (<18 km)
        if self._show_buildings and self._cam_alt_km <= 18.0:
            cell = (round(self._cam_lat / 0.014), round(self._cam_lon / 0.014))
            if cell != self._building_cell and not self._building_inflight:
                self._building_inflight = True
                self._building_cell = cell
                self._feeds._pool.submit(self._load_buildings_bg, self._cam_lat, self._cam_lon)
        elif self._building_count > 0 and self._cam_alt_km > 35.0:
            if self._buildings_geom is not None:
                import numpy as np

                self._buildings_geom.set_triangles(np.zeros((0, 9), dtype=np.float32))
            self._building_count = 0
            self._building_cell = None
            self.buildingsChanged.emit()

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
        if style not in TILE_STYLES or style == self._basemap:
            return
        self._basemap = style
        self.basemapChanged.emit()
        if style == "satellite" and self._cam_alt_km > 4500.0:
            self._patch_enabled = False
            self._bg_patch_enabled = False
            self._tile_info = "2K Base Globe"
            self.tilePatchChanged.emit()
        else:
            self._patch_enabled = False
            self._bg_patch_enabled = False
            self.tilePatchChanged.emit()
            self._tiles.request_patch(self._basemap, self._cam_lat, self._cam_lon, self._cam_alt_km)
        if self._show_radar:
            self._radar.request_radar(self._cam_lat, self._cam_lon, self._cam_alt_km)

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
        if self._dvr.recording:
            self._dvr.stop_session()
        else:
            self._dvr.start_session(unix_s=time.time())
            if self._latest_entities:
                self._dvr.record_frame(
                    time.time(), list(self._latest_entities.values()), force=True
                )
        self._dvr_sessions = self._dvr.list_sessions()
        self.dvrChanged.emit()

    @Slot(int)
    def enterDvrSession(self, session_id: int) -> None:
        bounds = self._dvr.session_bounds(int(session_id))
        if bounds is None:
            return
        self._mode = "dvr"
        self._dvr_session_id = int(session_id)
        self._dvr_start_unix, self._dvr_end_unix = bounds
        self._dvr_cursor_unix = self._dvr_start_unix
        self._dvr_rate = 1.0
        self.dvrChanged.emit()
        self._tick()

    @Slot(float)
    def scrubDvr(self, fraction: float) -> None:
        if self._mode != "dvr" or self._dvr_end_unix <= self._dvr_start_unix:
            return
        f = max(0.0, min(1.0, float(fraction)))
        self._dvr_cursor_unix = self._dvr_start_unix + f * (
            self._dvr_end_unix - self._dvr_start_unix
        )
        self.dvrChanged.emit()
        self._tick()

    @Slot(float)
    def setDvrRate(self, rate: float) -> None:
        if self._mode != "dvr":
            # If user clicks rewind in live mode and a recorded session exists,
            # enter the latest session at its end.
            if float(rate) < 0.0:
                sessions = self._dvr.list_sessions(limit=1)
                if sessions:
                    sid = int(sessions[0]["id"])
                    bounds = self._dvr.session_bounds(sid)
                    if bounds is not None:
                        self._mode = "dvr"
                        self._dvr_session_id = sid
                        self._dvr_start_unix, self._dvr_end_unix = bounds
                        self._dvr_cursor_unix = self._dvr_end_unix
                        self._dvr_rate = float(rate)
                        self.dvrChanged.emit()
                        return
            return
        self._dvr_rate = max(-60.0, min(60.0, float(rate)))
        self.dvrChanged.emit()

    @Slot()
    def returnToLive(self) -> None:
        self._mode = "live"
        self._dvr_rate = 1.0
        self._sim_unix = time.time()
        self.dvrChanged.emit()
        self._tick()

    # --- MP4 Video Recording ---

    @Slot()
    def toggleMp4Record(self) -> None:
        if self._mp4_recording:
            saved = self._video.stop()
            self._mp4_recording = False
            self._mp4_elapsed = "00:00"
            if saved is not None and saved.exists():
                self._last_mp4_path = str(saved)
            self.mp4Changed.emit()
            return
        if not self._ffmpeg_available or self._view_grabber is None:
            return
        try:
            img = self._view_grabber()
            if img is None or img.isNull():
                return
            out = self._video.start(img.width(), img.height(), stem="earth")
            self._mp4_recording = True
            self._last_mp4_path = str(out)
            self._mp4_elapsed = "00:00"
            self.mp4Changed.emit()
        except Exception:  # fail-soft on optional bridge/MP4 callback
            self._mp4_recording = False
            self.mp4Changed.emit()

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
        snap = self._feeds.status_snapshot()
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
                    "enabled": bool(self._layers.get(lid, False)),
                    "count": int(counts.get(lid, 0)),
                    "status": str(statuses.get(lid, "idle")),
                }
            )
        self._layer_list = rows
        self._api_summary = f"Cache {snap['hitPct']}% · {snap['requestsToday']} req"
        self._api_providers = list(snap.get("providers") or [])
        self.layersChanged.emit()

    @staticmethod
    def _format_entity_info(ent: EarthEntity) -> dict[str, Any]:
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

    def _update_tracks_geometry(self) -> None:
        if self._tracks_geom is None:
            return
        orbits: list[dict[str, Any]] = []
        # Always draw ISS orbital track if ISS layer is on
        iss_ent = next((e for e in self._latest_entities.values() if e.layer == "iss"), None)
        if iss_ent is not None:
            pts = self._feeds.satellite_orbit_points(iss_ent.id, self._sim_unix, steps=96)
            if len(pts) >= 2:
                orbits.append(
                    {
                        "points": [lla_to_q3d(la, lo, al) for la, lo, al in pts],
                        "color": _hex_to_rgba("#5CE1E6", 0.58),
                    }
                )
        # If another satellite or DVR entity is selected, draw its orbit/trail
        if self._selected_id and (iss_ent is None or self._selected_id != iss_ent.id):
            if self._selected_id.startswith("sat:"):
                pts = self._feeds.satellite_orbit_points(
                    self._selected_id, self._sim_unix, steps=96
                )
                if len(pts) >= 2:
                    orbits.append(
                        {
                            "points": [lla_to_q3d(la, lo, al) for la, lo, al in pts],
                            "color": _hex_to_rgba("#89B4FA", 0.70),
                        }
                    )
            elif self._mode == "dvr" and self._dvr_session_id > 0:
                pts = self._dvr.entity_trail(
                    self._dvr_session_id, self._selected_id, up_to_unix=self._sim_unix
                )
                if len(pts) >= 2:
                    orbits.append(
                        {
                            "points": [lla_to_q3d(la, lo, al) for la, lo, al in pts],
                            "color": _hex_to_rgba("#F9E2AF", 0.85),
                        }
                    )
        # Draw glowing 3D TeleGeography submarine fiber-optic cables when Internet layer is on
        if self._layers.get("internet"):
            for cable in self._feeds.subsea_cable_polylines():
                if len(cable) >= 2:
                    orbits.append(
                        {
                            "points": [lla_to_q3d(la, lo, al) for la, lo, al in cable],
                            "color": _hex_to_rgba("#CBA6F7", 0.48),
                        }
                    )
        # Draw glowing tactical geodesic rings for all active Arelis Watch Zones
        for z in self._watch.list_zones():
            ring = watch_zone_ring_points(z.lat, z.lon, z.radius_km, steps=64)
            orbits.append(
                {
                    "points": [lla_to_q3d(la, lo, al) for la, lo, al in ring],
                    "color": _hex_to_rgba("#FF9F43", 0.82),
                }
            )
        buf = build_orbit_line_buffer(orbits)
        self._tracks_geom.set_segments(buf)

    def _tick(self) -> None:
        now_perf = time.perf_counter()
        dt = max(0.0, min(0.25, now_perf - self._last_tick))
        self._last_tick = now_perf

        # FPS counter
        self._fps_frames += 1
        if now_perf - self._fps_t0 >= 0.5:
            self._fps = round(self._fps_frames / (now_perf - self._fps_t0))
            self._fps_frames = 0
            self._fps_t0 = now_perf

        # Advance simulation clock (live UTC or DVR playback cursor)
        if self._mode == "live":
            self._sim_unix = time.time()
            if now_perf - self._last_feed_check > 4.0:
                self._last_feed_check = now_perf
                self._feeds.request_refresh(
                    self._layers,
                    center_lat=self._cam_lat,
                    center_lon=self._cam_lon,
                    alt_km=self._cam_alt_km,
                )
            entities = self._feeds.current_entities(self._layers, self._sim_unix)
            if self._dvr.recording and entities:
                if self._dvr.record_frame(self._sim_unix, entities):
                    self._dvr_sessions = self._dvr.list_sessions()
                    self.dvrChanged.emit()
        else:
            if abs(self._dvr_rate) > 1e-6 and self._dvr_end_unix > self._dvr_start_unix:
                self._dvr_cursor_unix += dt * self._dvr_rate
                if self._dvr_cursor_unix >= self._dvr_end_unix:
                    self._dvr_cursor_unix = self._dvr_end_unix
                    self._dvr_rate = 0.0
                elif self._dvr_cursor_unix <= self._dvr_start_unix:
                    self._dvr_cursor_unix = self._dvr_start_unix
                    self._dvr_rate = 0.0
                self.dvrChanged.emit()
            self._sim_unix = self._dvr_cursor_unix
            all_dvr = self._dvr.entities_at(self._dvr_session_id, self._sim_unix)
            entities = [e for e in all_dvr if self._layers.get(e.layer, False)]

        self._sun_dir = _subsolar_vec3(self._sim_unix)
        self._cloud_drift = (self._cloud_drift + dt * 0.00025) % 1.0

        # Fair per-layer budget + viewport proximity priority so local flights always show up
        if now_perf - self._last_entity_sync >= 0.12 or not self._latest_entities:
            self._last_entity_sync = now_perf
            clat, clon = self._cam_lat, self._cam_lon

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

            self._latest_entities = {e.id: e for e in picked}
            self._entity_count = len(picked)

            rows: list[dict[str, Any]] = []
            for e in picked:
                px, py, pz = lla_to_q3d(e.lat, e.lon, e.alt_m)
                is_sel = e.id == self._selected_id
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
            self._entity_model.sync(rows)

        # Update selected entity telemetry & follow camera if active
        if self._selected_id and self._selected_id in self._latest_entities:
            sel = self._latest_entities[self._selected_id]
            self._selected_info = self._format_entity_info(sel)
            self.selectionChanged.emit()
            if self._following_id == self._selected_id:
                self.flyToRequested.emit(sel.lat, sel.lon, self._cam_alt_km)

        # Refresh orbital/DVR tracks every 3s
        if now_perf - self._last_track_sync > 3.0:
            self._last_track_sync = now_perf
            self._update_tracks_geometry()

        # Refresh layer counts / API cache badge & watch-zone alerts every 1.5s
        if now_perf - self._last_status_sync > 1.5:
            self._last_status_sync = now_perf
            self._rebuild_layer_list()
            alerts = self._watch.evaluate(list(self._latest_entities.values()))
            if alerts != self._watch_alerts:
                self._watch_alerts = alerts
                self.watchZonesChanged.emit()

        # Auto-refresh live camera snapshot every 5 seconds when inspecting a camera
        if now_perf - self._last_cam_nonce > 5.0:
            self._last_cam_nonce = now_perf
            self._cam_refresh_nonce += 1

        # Pipe frame to ffmpeg if MP4 capture is active
        if self._mp4_recording and self._view_grabber is not None:
            img = self._view_grabber()
            if img is not None and not img.isNull():
                self._video.write_qimage(img)
            el = int(self._video.elapsed_s)
            txt = f"{el // 60:02d}:{el % 60:02d}"
            if txt != self._mp4_elapsed:
                self._mp4_elapsed = txt
                self.mp4Changed.emit()

        self.frameChanged.emit()
