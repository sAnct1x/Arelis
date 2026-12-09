"""QWidget host embedding the Qt Quick 3D Earth Zone V2 scene inside WorldWindow."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import QVBoxLayout, QWidget

from arelis.paths import user_data_dir
from arelis.ui.reality_earth_bridge import RealityEarthController
from arelis.ui.reality_geom import register_reality_qml_types

log = logging.getLogger("arelis.reality_earth_host")

_EARTH_QML = (
    Path(__file__).resolve().parent.parent / "assets" / "reality" / "earth" / "RealityEarthView.qml"
)


class RealityEarthHost(QWidget):
    """Native Qt Quick 3D (D3D11/QRhi) Earth Zone host widget."""

    back_to_solar_requested = Signal()
    close_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        allow_network: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("RealityEarthHost")
        self.controller = RealityEarthController(self, allow_network=allow_network)
        self.controller.backToSolarRequested.connect(self.back_to_solar_requested.emit)
        self.controller.closeRequested.connect(self.close_requested.emit)

        self._view: QQuickWidget | None = None
        self._container: QWidget | None = None
        self._loaded = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._layout = layout

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        register_reality_qml_types()

        view = QQuickWidget(self)
        view.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
        view.setClearColor(QColor(3, 6, 12))
        cache_dir = user_data_dir() / "reality"
        cache_dir.mkdir(parents=True, exist_ok=True)
        qw = view.quickWindow()
        if qw is not None:
            try:
                qw.setPersistentSceneGraph(True)
                qw.setPersistentGraphics(True)
            except Exception:  # best-effort QtQuick3D view teardown
                pass

        view.rootContext().setContextProperty("earthCtrl", self.controller)
        view.setSource(QUrl.fromLocalFile(str(_EARTH_QML)))
        if view.status() == QQuickWidget.Status.Error:
            errs = "; ".join(e.toString() for e in view.errors())
            log.error("RealityEarthView.qml load errors: %s", errs)

        self._view = view
        self.controller.attach_view_grabber(view.grabFramebuffer)
        self._container = view
        self._layout.addWidget(view, 1)

    def start(self) -> None:
        self._ensure_loaded()
        self.controller.start()

    def stop(self) -> None:
        self.controller.stop()

    def qml_errors(self) -> list[str]:
        if self._view is None:
            return []
        return [e.toString() for e in self._view.errors()]

    def grab_frame(self) -> Any:
        if self._view is None:
            return None
        return self._view.grabFramebuffer()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.controller.shutdown()
        super().closeEvent(event)
