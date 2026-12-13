"""Scene, QML/WebEngine view, pipeline cache, and entry sequence for SentinelWindow."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QRegion
from PySide6.QtWidgets import QPushButton, QStackedWidget, QWidget

from arelis import sentinel_control
from arelis.ui import overseer_runtime

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)


def overseer_pipeline_cache_path() -> Path:
    """The Overseer's compiled pipelines (D3D11 bytecode, GL program binaries) across starts.

    Its QQuickView has its own QRhi, separate from her window's, so it gets its own file.
    """
    from arelis.paths import user_data_dir

    return user_data_dir() / "sentinel" / "overseer" / "pipeline.cache"


def _resolve_cache_path() -> Path:
    host = sys.modules.get("arelis.ui.sentinel_host")
    fn = getattr(host, "overseer_pipeline_cache_path", None) if host is not None else None
    if callable(fn):
        return Path(fn())
    return overseer_pipeline_cache_path()


def _use_pipeline_cache(view: Any) -> None:
    """Seed the scene's QRhi from the cache file; a stale key (other Qt, backend) is ignored."""
    from arelis.ui.persona_face.qq3d_avatar import pipeline_cache_key

    path = _resolve_cache_path()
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
    cfg.setPipelineCacheSaveFile(str(path))  # Qt writes it only when the QRhi goes away
    view.setGraphicsConfiguration(cfg)


def _save_pipeline_cache(view: Any) -> None:
    """Write what the scene has compiled so far. A killed app never reaches Qt's own
    save at teardown. Call only while the view is hidden: its render thread is then
    idle, so this thread may read the QRhi. A Python slot on the render thread would
    deadlock on the GIL against any GUI-thread call that waits for that thread."""
    try:
        rhi = view.rhi()
        data = bytes(rhi.pipelineCacheData()) if rhi is not None else b""
        if not data:
            return
        from arelis.ui.persona_face.qq3d_avatar import pipeline_cache_key

        path = _resolve_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        path.with_suffix(".key").write_text(pipeline_cache_key(), encoding="utf-8")
    except (OSError, RuntimeError, AttributeError):
        log.debug("Sentinels window: pipeline cache not saved", exc_info=True)


def _reduced_motion() -> bool:
    try:
        from PySide6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        fn = getattr(hints, "animationsEnabled", None)
        if callable(fn):
            return not bool(fn())
    except Exception:
        # Style hints or the animations query are missing on this Qt build.
        # Treat motion as allowed rather than invent a reduced-motion state.
        return False
    return False


class _SentinelSceneMixin:
    """Scene/WebEngine creation, entry animation timeline, and overlay masking."""

    if TYPE_CHECKING:
        _scene: Any
        _view: Any
        _live: Any
        _stack: QStackedWidget
        _close_mote: QPushButton
        _entry_timer: QTimer
        _snap_timer: QTimer
        _mask_timer: QTimer
        _particle_paths: list[Any]
        _overlay_flags: dict[str, Any]

        def width(self) -> int: ...
        def height(self) -> int: ...
        def close(self) -> bool: ...
        def _poll_snapshot(self) -> None: ...
        def _place_hud(self, width: int) -> None: ...

    def _asset_dir(self) -> Path:
        return Path(__file__).resolve().parents[1] / "assets" / "sentinel" / "overseer"

    def _ensure_scene(self) -> Any:
        if self._scene is not None:
            return self._scene
        try:
            from PySide6.QtQuick import QQuickView
        except ImportError:
            log.warning("Sentinels window: Qt Quick unavailable")
            return None
        qml = self._asset_dir() / "OverseerView.qml"
        if not qml.is_file():
            log.warning("Sentinels window: OverseerView.qml missing at %s", qml)
            return None
        # A QQuickWindow, not a QQuickWidget: a QQuickWidget renders on the GUI
        # thread and its endFrame waits for the GPU, so every Overseer frame
        # (and its first shader builds) also stalled the main window.
        view = QQuickView()
        view.setObjectName("OverseerScene")
        view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        view.setColor(QColor("#0b0714"))
        host = sys.modules.get("arelis.ui.sentinel_host")
        use_cache = (
            getattr(host, "_use_pipeline_cache", _use_pipeline_cache)
            if host
            else _use_pipeline_cache
        )
        use_cache(view)
        view.sceneGraphError.connect(
            lambda _err, msg: log.warning("Sentinels window: scene graph error: %s", msg)
        )
        view.setSource(QUrl.fromLocalFile(str(qml)))
        root = view.rootObject()
        mote: Any = root.findChild(QObject, "SentinelCloseMote") if root is not None else None
        if mote is not None:
            mote.activated.connect(self.close)
        self._scene = view
        return view

    def start_entry_sequence(self) -> None:
        scene = self._ensure_scene()
        if scene is None:
            return
        root = scene.rootObject()
        host = sys.modules.get("arelis.ui.sentinel_host")
        reduced_fn = getattr(host, "_reduced_motion", _reduced_motion) if host else _reduced_motion
        reduced = reduced_fn()
        if root is not None:
            # Every open starts on Iris's wide frame, fitted to the free scene area.
            if hasattr(root, "showOverview"):
                root.showOverview()
            if hasattr(root, "setParticles"):
                root.setParticles([])
        self._entry_timer.start()
        if sentinel_control.overseer_url():
            self._poll_snapshot()
        if root is not None and hasattr(root, "startEntry"):
            root.startEntry(reduced)
        if not self._particle_paths:
            self._particle_paths = overseer_runtime.particle_paths(
                [], width=max(1, self.width()), height=max(1, self.height())
            )
        self.apply_hud_mask()
        if self._view is not None:
            self._mask_timer.start()
        if sentinel_control.overseer_url():
            self._snap_timer.start()

    def _ensure_view(self) -> Any:
        if self._live is not None:
            return self._live
        scene = self._ensure_scene()
        if scene is not None:
            parent_widget = self if isinstance(self, QWidget) else None
            self._live = QWidget.createWindowContainer(scene, parent_widget)
            self._live.setObjectName("OverseerSceneHost")
            self._stack.addWidget(self._live)
            # The scene's native window covers sibling widgets, even native ones, so
            # the scene draws its own close x and the widget one stays for the offline card.
            self._stack.currentChanged.connect(self._sync_close_mote)
            self._sync_close_mote()
            return self._live
        try:
            from PySide6.QtWebEngineWidgets import QWebEngineView
        except ImportError:
            log.warning("Sentinels window: QtWebEngine unavailable")
            return None
        parent_widget = self if isinstance(self, QWidget) else None
        self._view = QWebEngineView(parent_widget)
        self._live = self._view
        self._stack.addWidget(self._view)
        return self._live

    def _sync_close_mote(self, *_args: Any) -> None:
        on_scene = self._live is not None and self._stack.currentWidget() is self._live
        self._close_mote.setVisible(not on_scene)

    def apply_hud_mask(self) -> None:
        """Keep mouse events on HUD plates; let the 3D view receive the hole."""
        if self._view is None:
            return
        w, h = max(1, self.width()), max(1, self.height())
        flags = self._overlay_flags or {}
        region = QRegion()
        rects = overseer_runtime.hud_mask_rects(
            w,
            h,
            emp=bool(flags.get("emp")),
            badges=bool(flags.get("badges")),
            full=bool(flags.get("modal") or flags.get("help")),
            qml_hud=True,
        )
        for x, y, rw, rh in rects:
            region = region.united(QRegion(x, y, rw, rh))
        # Empty mask alone can still leave the web view as childAt() for
        # coordinate posts. When the native HUD owns chrome, do not steal hits.
        transparent = not rects
        self._view.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, transparent
        )
        self._view.setMask(region)

    def _read_overlay_flags(self) -> None:
        view = self._view
        if view is None:
            return
        page = view.page()
        js = (
            "(function(){function vis(id){var el=document.getElementById(id);"
            "return !!(el && !el.classList.contains('hidden'));}"
            "return {emp:vis('emp-banner'),modal:vis('dossier-modal'),"
            "help:vis('help-overlay'),badges:vis('caste-badges')};})()"
        )
        page.runJavaScript(js, self._on_overlay_flags)

    def _on_overlay_flags(self, flags: Any) -> None:
        self._overlay_flags = flags if isinstance(flags, dict) else {}
        self.apply_hud_mask()

    def _entry_tick(self) -> None:
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        if root is None:
            return
        ms = float(root.property("entryMs") or 0)
        reduced = bool(root.property("reducedMotion"))
        reversing = bool(root.property("reversing"))
        tl = overseer_runtime.entry_timeline(ms, reduced=reduced, reversing=reversing)
        for key in ("edge", "fill", "reveal", "moteFlight"):
            root.setProperty(key, float(tl[key]))
        root.setProperty("inputLive", bool(tl["inputLive"]))
        flight = float(tl["moteFlight"])
        start = (max(8, self.width() - 46), 48)
        # Relative start is the design mote mapped into the inset.
        inset_start = (1210, 1046)
        x = inset_start[0] + (start[0] - inset_start[0]) * flight
        y = inset_start[1] + (start[1] - inset_start[1]) * flight
        self._close_mote.move(int(x), int(y))
        r = max(8.0, float(tl["moteRadius"]))
        self._close_mote.setFixedSize(int(r * 4), int(r * 4))
        paths = self._particle_paths
        if paths:
            rows = []
            for path in paths:
                px, py, vis = overseer_runtime.particle_position(path, ms)
                if vis <= 0:
                    continue
                rows.append({
                    "x": (px - self.width() / 2) / 80.0,
                    "y": 0.4,
                    "z": (self.height() / 2 - py) / 80.0,
                    "visible": vis,
                })
            if hasattr(root, "setParticles"):
                root.setParticles(rows)
        if not bool(root.property("entryPlaying")):
            if hasattr(root, "setParticles"):
                root.setParticles([])
            self._particle_paths = []
            self._entry_timer.stop()

    def _save_pipeline_cache_if_hidden(self) -> None:
        if self._scene is not None and not self._scene.isVisible():
            host = sys.modules.get("arelis.ui.sentinel_host")
            save_cache = (
                getattr(host, "_save_pipeline_cache", _save_pipeline_cache)
                if host is not None
                else _save_pipeline_cache
            )
            save_cache(self._scene)
