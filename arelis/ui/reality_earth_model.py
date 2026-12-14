"""Qt Quick 3D coordinate helpers and persistent 60 FPS Earth entity list model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Qt, QUrl
from PySide6.QtGui import QVector3D

from arelis.earth.frames import subsolar_lla
from arelis.earth.v2_buildings import sphere_mesh_surface_vec
from arelis.earth.v2_feeds import EARTH_RADIUS_KM

GLOBE_RADIUS = 500.0  # QtQuick3D #Sphere (r=50) scaled by 10.0


def lla_to_q3d(lat_deg: float, lon_deg: float, alt_m: float = 0.0) -> tuple[float, float, float]:
    """Convert geodetic (lat, lon, alt_m) to QtQuick3D globe scene coordinates.

    Matches EarthSphereGeometry surface mesh so surface pins sit flush without floating.
      +Y = North Pole, +Z = Prime Meridian (lon=0), +X = +90°E.
    """
    surf = sphere_mesh_surface_vec(lat_deg, lon_deg, radius=GLOBE_RADIUS)
    nrm = surf / max(1e-6, float(np.linalg.norm(surf)))
    alt_km = max(0.0, alt_m / 1000.0)
    lift = GLOBE_RADIUS * (alt_km / EARTH_RADIUS_KM) if alt_km > 0.05 else 0.004
    pos = surf + nrm * lift
    return (float(pos[0]), float(pos[1]), float(pos[2]))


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
