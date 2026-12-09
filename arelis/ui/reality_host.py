"""Native Qt Quick 3D host widget for Reality v2 Solar System.

Mounts a dedicated ``QQuickView`` inside ``QWidget.createWindowContainer`` with
persistent QRhi pipeline caching (exact same GPU pattern as Sentinels Overseer)
so the 3D scene runs smoothly on its own render thread with zero CPU readback.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QVBoxLayout, QWidget

from arelis.ui.reality_bridge import RealitySolarController
from arelis.ui.reality_geom import register_reality_qml_types

log = logging.getLogger(__name__)


def reality_pipeline_cache_path() -> Path:
    from arelis.paths import user_data_dir

    return user_data_dir() / "reality" / "solar_pipeline.cache"


def _use_pipeline_cache(view) -> None:
    try:
        from arelis.ui.persona_face.qq3d_avatar import pipeline_cache_key

        path = reality_pipeline_cache_path()
        cfg = view.graphicsConfiguration()
        cfg.setAutomaticPipelineCache(False)
        try:
            fresh = path.is_file() and path.with_suffix(".key").read_text(
                encoding="utf-8"
            ) == pipeline_cache_key()
        except OSError:
            fresh = False
        if fresh:
            cfg.setPipelineCacheLoadFile(str(path))
        cfg.setPipelineCacheSaveFile(str(path))
        view.setGraphicsConfiguration(cfg)
    except Exception:  # pipeline cache is optional; shader compilation falls back cleanly
        log.debug("Reality solar pipeline cache unavailable", exc_info=True)


def _save_pipeline_cache(view) -> None:
    try:
        rhi = view.rhi()
        data = bytes(rhi.pipelineCacheData()) if rhi is not None else b""
        if not data:
            return
        from arelis.ui.persona_face.qq3d_avatar import pipeline_cache_key

        path = reality_pipeline_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        path.with_suffix(".key").write_text(pipeline_cache_key(), encoding="utf-8")
    except (OSError, RuntimeError, AttributeError):
        log.debug("Reality solar pipeline cache not saved", exc_info=True)


def qml_root_path() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "assets"
        / "reality"
        / "solar"
        / "RealitySolarView.qml"
    )


class RealitySolarHost(QWidget):
    """Frameless GPU-native Solar System widget for ``WorldWindow``."""

    enter_earth_requested = Signal()
    hands_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RealitySolarHost")
        self.menu_up = False
        self._view = None
        self._container: QWidget | None = None
        self._loading = False
        self.controller = RealitySolarController(self)
        self.controller.enterEarthRequested.connect(self.enter_earth_requested.emit)
        self.controller.openHandsRequested.connect(self.hands_requested.emit)
        self.controller.closeRequested.connect(self.close_requested.emit)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

    def ensure_view(self) -> bool:
        if self._view is not None or self._loading or self._layout.count() > 0:
            return True
        qml = qml_root_path()
        if not qml.is_file():
            log.warning("RealitySolarHost: QML missing at %s", qml)
            return False
        self._loading = True
        try:
            from PySide6.QtQuickWidgets import QQuickWidget

            register_reality_qml_types()
            view = QQuickWidget(self)
            self._view = view
            self._container = view
            view.setObjectName("RealitySolarScene")
            view.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
            view.setClearColor(QColor("#04030a"))
            if view.quickWindow() is not None:
                _use_pipeline_cache(view.quickWindow())
            view.sceneGraphError.connect(
                lambda _err, msg: log.warning("RealitySolarHost sceneGraphError: %s", msg)
            )
            view.rootContext().setContextProperty("solarCtrl", self.controller)
            view.setSource(QUrl.fromLocalFile(str(qml)))
            if view.status() == QQuickWidget.Status.Error:
                errs = "; ".join(e.toString() for e in view.errors())
                log.warning("RealitySolarHost QML errors: %s", errs)
                self._view = None
                self._container = None
                view.deleteLater()
                return False

            root = view.rootObject()
            if root is not None:
                orbit_geom = root.findChild(QObject, "orbitCurvesGeom")
                grid_geom = root.findChild(QObject, "eclipticGridGeom")
                self.controller.attach_geometries(orbit_geom, grid_geom)

            self._layout.addWidget(view)
            return True
        except Exception:
            self._view = None
            self._container = None
            log.exception("RealitySolarHost failed to initialize QtQuick3D view")
            return False
        finally:
            self._loading = False

    def quick_view(self):
        return self._view

    def _ensure_ic(self) -> None:
        self.ensure_view()
        self.controller.start()

    def camera_state(self) -> dict[str, Any]:
        return {
            "focus": self.controller.focusName,
            "selected": self.controller.selectedName,
            "dist_m": self.controller.camDistM,
            "scale_mode": self.controller.scaleMode,
        }

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self.ensure_view()
        self.controller.start()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self.controller.stop()
        if self._view is not None and self._view.quickWindow() is not None:
            _save_pipeline_cache(self._view.quickWindow())
        super().hideEvent(event)
