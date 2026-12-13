"""Persistent Qt list model for Reality v2 Solar System bodies."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Qt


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
