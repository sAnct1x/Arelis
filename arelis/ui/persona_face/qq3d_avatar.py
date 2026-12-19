"""Her figure in Qt Quick 3D, rendered off the GUI thread: the WebEngine host's replacement.

Same public API and signals as ``web_avatar.WebAvatar`` (set_state, set_level,
refit, refresh_theme_icons, is_ready, ready, failed), so PersonaPanel does not
change. The scene entry point is ``qq3d/Avatar.qml``; the model is the balsam output
(``Ellah_anim.qml`` with its meshes, maps and animations), read from the user's data
folder (avatar/qq3d), else ``ARELIS_AVATAR_QQ3D_DIR`` (copied into that folder on first
use), else the copy bundled in arelis/assets/qq3d.

Chosen with ``ARELIS_AVATAR_ENGINE=qq3d`` or ``--avatar-engine qq3d``, in the rooms in ROOMS.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from PySide6.QtCore import Q_ARG, QEvent, QMetaObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from arelis.paths import user_data_dir
from arelis.ui.persona_face.qq3d_frame_log import (
    _EXIT_WAIT_S,
    _FLUSH_MS,
    _INCUBATE_MS,
    _LIBS,
    _LIVE,
    _PINNED,
    _STALL_MS,
    _SYMBOLS,
    _TIMED_FRAMES,
    FRAMETIME_ENV,
    FrameLog,
    StallWatch,
    _drain_at_exit,
    _end_warming,
    _incubation,
    _quick_library,
    attach_frame_log,
    frame_log,
    gil_free_calls,
    raise_gui_priority,
)
from arelis.ui.persona_face.qq3d_model import (
    _ENGINE_SOURCE_ENV,
    _OFF,
    _PIPELINE_CACHE_FORMAT,
    _REF,
    BUNDLED_DIR,
    DIR_ENV,
    ENGINE_ENV,
    ENTRY,
    LOOK_FILE,
    MODEL_FILE,
    QML_DIR,
    ROOMS,
    _has_model,
    _saved_user_env,
    _shader_fingerprint,
    _use_pipeline_cache,
    app_model_dir,
    bundled_model_dir,
    check_clips,
    clips_path,
    engine,
    engine_choice,
    install_model,
    install_model_in_background,
    log_engine_choice,
    missing_files,
    model_dir,
    model_error,
    model_path,
    model_source,
    override_dir,
    pipeline_cache_key,
    pipeline_cache_path,
    surface_format,
    theme_props,
    unavailable_reason,
    wanted,
)
from arelis.ui.persona_face.qq3d_render import (
    _POLL_S,
    _SETTLE_S,
    _SYNC_WAIT_S,
    _RenderThread,
)
from arelis.ui.persona_face.web_avatar import STATE_MAP

__all__ = [
    "BUNDLED_DIR",
    "DIR_ENV",
    "ENGINE_ENV",
    "ENTRY",
    "FRAMETIME_ENV",
    "LOOK_FILE",
    "MODEL_FILE",
    "QML_DIR",
    "ROOMS",
    "_ENGINE_SOURCE_ENV",
    "_EXIT_WAIT_S",
    "_FLUSH_MS",
    "_INCUBATE_MS",
    "_KICK_EVENTS",
    "_LIBS",
    "_LIVE",
    "_MINIMIZED_RETRY_MS",
    "_MIN_FRAME_MS",
    "_OFF",
    "_PINNED",
    "_PIPELINE_CACHE_FORMAT",
    "_POLL_S",
    "_READY_TIMEOUT_MS",
    "_REF",
    "_SETTLE_S",
    "_STALL_MS",
    "_SYMBOLS",
    "_SYNC_WAIT_S",
    "_TIMED_FRAMES",
    "FrameLog",
    "QQ3DAvatar",
    "StallWatch",
    "_RenderThread",
    "_drain_at_exit",
    "_end_warming",
    "_has_model",
    "_incubation",
    "_quick_library",
    "_saved_user_env",
    "_shader_fingerprint",
    "_use_pipeline_cache",
    "app_model_dir",
    "attach_frame_log",
    "bundled_model_dir",
    "check_clips",
    "clips_path",
    "engine",
    "engine_choice",
    "frame_log",
    "gil_free_calls",
    "install_model",
    "install_model_in_background",
    "log_engine_choice",
    "missing_files",
    "model_dir",
    "model_error",
    "model_path",
    "model_source",
    "override_dir",
    "pipeline_cache_key",
    "pipeline_cache_path",
    "raise_gui_priority",
    "surface_format",
    "theme_props",
    "unavailable_reason",
    "user_data_dir",
    "wanted",
]

_READY_TIMEOUT_MS = 60_000
_MIN_FRAME_MS = 16  # about 60 fps: her loop re-armed at 0 ms had no cap
_MINIMIZED_RETRY_MS = 250
_KICK_EVENTS = (QEvent.Type.WindowStateChange, QEvent.Type.Show, QEvent.Type.Expose)


class QQ3DAvatar(QWidget):
    """Hosts the Quick 3D scene. Call set_state and set_level; listen for failed.

    She stays an ordinary child widget in the main window (no native window, no airspace):
    tiles and chat paint over her, and she moves, resizes and hides with the window. The
    scene renders on its own thread through QQuickRenderControl; this widget only paints
    the latest finished frame.
    """

    failed = Signal(str)
    ready = Signal()
    action_reached = Signal(str)
    # Whether she writes ARELIS_FRAMETIME_LOG herself. A host that logs the frames of the
    # window she is shown in (QuickSurface) turns this off: frames.csv has one writer.
    PAINTS_HER = True  # this widget draws her frame (paintEvent)
    OWN_FRAME_LOG = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        from PySide6.QtQuick import QQuickRenderControl, QQuickWindow
        from PySide6.QtQuick3D import QQuick3D

        from arelis.ui import void_idle
        from arelis.ui.persona_face.panel import alog

        self._ready = False
        self._dead = False
        self._greeted = False
        self._deadline_rearmed = False
        self._state = "idle"
        self._level = -1.0
        self._image: Any = None
        self._image_seq = 0
        self.root: Any = None
        # She never takes a click: stop is the stop button or a spoken "stop".
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._pending = False
        self._watched: QWidget | None = None
        self._kick = QTimer(self)
        self._kick.setTimerType(Qt.TimerType.PreciseTimer)
        self._kick.setSingleShot(True)
        self._kick.setInterval(0)
        self._kick.timeout.connect(self._next_frame)
        # Her window is never shown, so a platform without RHI windows (offscreen) would pick
        # the software adaptation, which has no QRhi to render Quick 3D into.
        software = QQuickWindow.sceneGraphBackend() in ("", "software")
        if software and not os.environ.get("QT_QUICK_BACKEND"):
            QQuickWindow.setSceneGraphBackend("rhi")
        self.control = QQuickRenderControl()  # owned by _render: freed after its thread stops
        self.view = QQuickWindow(self.control)
        self.view.setColor(QColor(Qt.GlobalColor.transparent))

        fmt = QQuick3D.idealSurfaceFormat()  # OpenGL: a core 3.x context, not the 2.1 default
        fmt.setAlphaBufferSize(8)
        self.view.setFormat(fmt)
        cache_path, cache_key = _use_pipeline_cache(self.view)
        self._render = _RenderThread(
            self.control, self.view, cache_path=cache_path, cache_key=cache_key
        )
        render = self._render
        _LIVE.add(render)
        self.destroyed.connect(lambda *_: render.dispose())
        self.destroyed.connect(lambda *_: _end_warming())

        # Only now: a raise above would leave the orbit slowed with no hook to clear it.
        void_idle.set_avatar_warming(True)  # cleared by her first frame or a failure

        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(lambda: render.dispose())
        self._render.frame_ready.connect(self._on_frame, Qt.ConnectionType.QueuedConnection)
        self.control.prepareThread(self._render)
        why = self._render.initialize()
        if why is not None:
            self._fail_later(why)
            return
        self._render.start(QThread.Priority.HighPriority)
        self._watch_window()
        self.control.renderRequested.connect(self._request)
        self.control.sceneChanged.connect(self._request)
        raise_gui_priority()
        self._frames = frame_log() if self.OWN_FRAME_LOG else None
        if self._frames is not None:
            self._start_frame_log(self._frames)
        model = model_path()
        alog("qq3d load", path=model, engine="qq3d")
        self._t_load = time.monotonic()
        if model.name != LOOK_FILE:
            logging.getLogger("arelis.avatar").warning(
                "[avatar] no look (%s) in %s: plain model", LOOK_FILE, model.parent
            )
        # The look (Ellah_aether.qml) imports Arelis.PersonaQ3D for its LayerGeometry; importing the
        # module registers that QML type.
        import arelis.ui.persona_q3d.geometry  # noqa: F401

        self.engine = self._render.engine = QQmlEngine()
        self._render.incubator = _incubation()  # freed with the engine (dispose)
        self.engine.setIncubationController(self._render.incubator)
        # Compiled on the QML loader thread: loading the scene and its Quick 3D imports
        # synchronously held the GUI thread for about 2 s of every load on Atria.
        component = QQmlComponent(self.engine)
        self._component = component
        self._model = model
        mode = QQmlComponent.CompilationMode.Asynchronous
        component.loadUrl(QUrl.fromLocalFile(str(ENTRY)), mode)
        # GUI time from "qq3d load" to here: tells a freeze inside her constructor from one
        # after it (window build, the surface's first render) on Atria.
        alog("qq3d load queued", gui_ms=int((time.monotonic() - self._t_load) * 1000))
        if component.isLoading():
            component.statusChanged.connect(self._scene_compiled)
        else:
            self._scene_compiled()

    def _scene_compiled(self, *_args) -> None:
        import shiboken6

        from arelis.ui.persona_face.panel import alog

        component = self._component
        if self._dead or not shiboken6.isValid(component) or component.isLoading():
            return
        if getattr(self, "root", None) is not None:
            return
        compiled = time.monotonic()
        root: Any = component.create() if component.isReady() else None
        alog(
            "qq3d scene",
            compile_ms=int((compiled - self._t_load) * 1000),
            create_ms=int((time.monotonic() - compiled) * 1000),
        )
        model = self._model
        if root is None:
            errs = "; ".join(e.toString() for e in component.errors()) or "no root"
            self._fail_later(f"scene error: {errs}")
            return
        root.setParentItem(self.view.contentItem())
        self.root = self._render.root = root
        self._fit()
        self._apply_theme()
        root.setProperty("avatarState", self._state)
        try:
            root.sceneStatusChanged.connect(self._on_status)
        except (AttributeError, TypeError):
            pass
        try:
            root.actionReached.connect(self._on_action_reached)
        except (AttributeError, TypeError):
            pass
        self._poll = QTimer(self)
        self._poll.setInterval(250)
        self._poll.timeout.connect(self._on_status)
        self._poll.start()
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(lambda: self._fail("scene did not report ready"))
        self._deadline.start(_READY_TIMEOUT_MS)
        root.setProperty("modelSource", QUrl.fromLocalFile(str(model)))
        self._on_status()
        self._request()

    # ---- frames ----

    def _fit(self) -> None:
        root = getattr(self, "root", None)
        w, h = max(1, self.width()), max(1, self.height())
        self.view.resize(w, h)  # SizeRootObjectToView
        if root is not None:
            root.setWidth(w)
            root.setHeight(h)

    def _pixel_size(self) -> tuple[int, int]:
        dpr = self.devicePixelRatioF()
        return max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))

    def _frame_delay_ms(self) -> int:
        """Wait so frames start at most every _MIN_FRAME_MS. Uncapped, every frame forced a
        repaint of whatever overlaps her (the Night/Sodium orbit) and starved GUI input."""
        since = (time.monotonic() - getattr(self, "_frame_t", 0.0)) * 1000.0
        return max(0, int(_MIN_FRAME_MS - since))

    def _request(self, *_args) -> None:
        self._pending = True
        delay = self._frame_delay_ms()
        if not self._kick.isActive() or self._kick.remainingTime() > delay:
            self._kick.start(delay)

    def _watch_window(self) -> None:
        """Re-kick on her window's state changes and shows (the child's own showEvent does
        not come when a minimized window is restored at the same size)."""
        top = self.window()
        if top is self._watched:
            return
        if self._watched is not None:
            self._watched.removeEventFilter(self)
        self._watched = top
        if top is not None and top is not self:
            top.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if obj is self._watched and event.type() in _KICK_EVENTS:
            self._request()
        return False

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ParentChange:
            self._watch_window()
        return super().event(event)

    def _next_frame(self) -> None:
        if not self._pending or self._dead or getattr(self, "root", None) is None:
            return
        if not self.isVisible():
            return  # still pending: showEvent (hers or the window's) asks again
        top = self.window()
        if top is not None and top.isMinimized():
            # isMinimized() can be stale (a window that starts minimized, or restored without
            # a resize, on Windows), so this only slows her down; it never parks her for good.
            self._kick.start(_MINIMIZED_RETRY_MS)
            return
        self._frame_t = time.monotonic()
        self.control.polishItems()
        if self._render.frame(self._pixel_size()):
            self._pending = False
        elif self._render.error:
            self._fail(self._render.error)
        # else a frame is in flight: _on_frame asks again when it lands

    def _on_frame(self) -> None:
        if self._image is None:
            from arelis.ui import void_idle

            void_idle.set_avatar_warming(False)
        self._image = self._render.image
        self._image_seq = self._render.image_seq
        if self.PAINTS_HER:
            self.update()
        if self._pending:
            self._kick.start(self._frame_delay_ms())

    def paintEvent(self, _event) -> None:
        img = self._image
        if img is None:
            return
        from PySide6.QtGui import QPainter

        img.setDevicePixelRatio(img.width() / max(1, self.width()))
        painter = QPainter(self)
        painter.drawImage(0, 0, img)
        painter.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()
        self._request()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if (
            not self._ready
            and not self._dead
            and not self._deadline_rearmed
            and getattr(self, "_deadline", None) is not None
        ):
            self._deadline_rearmed = True
            self._deadline.start(_READY_TIMEOUT_MS)
        self._watch_window()
        self._request()

    def _start_frame_log(self, log: FrameLog) -> None:
        attach_frame_log(self, self.view, log)

    def is_ready(self) -> bool:
        return self._ready and not self._dead

    def set_state(self, panel_state: str) -> None:
        name = STATE_MAP.get(panel_state, "idle")
        if name != self._state:
            self._state = name
            self._set("avatarState", name)
            self._set("speaking", name == "speaking")
        else:
            root = getattr(self, "root", None)
            if root is not None and not self._dead:
                QMetaObject.invokeMethod(root, "syncAvatarState")

    def set_level(self, level: float | None) -> None:
        v = 0.0 if level is None else max(0.0, min(1.0, float(level)))
        if abs(v - self._level) >= 0.01:
            self._level = v
            self._set("level", v)

    def set_presence(
        self,
        *,
        mood: str | None = None,
        gaze: str | None = None,
        aura: float | None = None,
    ) -> None:
        """Apply embodied presence cues from Qwen4 directly to her 3D face, gaze & silk aura."""
        if mood:
            self._set("mood", str(mood))
        if gaze:
            self._set("gazeTarget", str(gaze))
        if aura is not None:
            boost = max(-0.35, min(0.75, (float(aura) - 0.55) * 0.72))
            self._set("veilEnergyBoost", boost)

    def set_look_point(self, pitch: float, yaw: float, weight: float) -> None:
        """Continuously steer her eye/head gaze target toward normalized UI coordinates."""
        self._set("lookPitch", float(pitch))
        self._set("lookYaw", float(yaw))
        self._set("lookWeight", max(0.0, min(1.0, float(weight))))
        self._request()

    def _on_action_reached(self, tag: str) -> None:
        if not self._dead:
            self.action_reached.emit(str(tag or ""))

    def walk_and_touch(
        self,
        target_x: float,
        target_y: float,
        tag: str,
        gesture: str = "",
    ) -> bool:
        root = getattr(self, "root", None)
        if root is None or self._dead:
            return False
        ok = QMetaObject.invokeMethod(
            root,
            "walkAndTouch",
            Q_ARG("QVariant", float(target_x)),
            Q_ARG("QVariant", float(target_y)),
            Q_ARG("QVariant", str(tag)),
            Q_ARG("QVariant", str(gesture or "")),
        )
        if ok:
            self._request()
        return bool(ok)

    def reach_for_target(
        self,
        target_x: float,
        target_y: float,
        tag: str = "",
        gesture: str = "",
        style: str = "",
    ) -> bool:
        root = getattr(self, "root", None)
        if root is None or self._dead:
            return False
        self._set("nextReachStyle", str(style or ""))
        ok = QMetaObject.invokeMethod(
            root,
            "reachForTarget",
            Q_ARG("QVariant", float(target_x)),
            Q_ARG("QVariant", float(target_y)),
            Q_ARG("QVariant", str(tag)),
            Q_ARG("QVariant", str(gesture or "")),
        )
        if ok:
            self._request()
        return bool(ok)

    def set_home_x(self, world_x: float) -> bool:
        clamped = max(-0.45, min(0.25, float(world_x)))
        ok = self._set("homeWorldX", clamped)
        if ok:
            self._request()
        return ok

    def cancel_walk(self) -> None:
        root = getattr(self, "root", None)
        if root is not None and not self._dead:
            QMetaObject.invokeMethod(root, "cancelWalkAndTouch")
            self._request()

    def trigger_gesture(self, name: str) -> bool:
        root = getattr(self, "root", None)
        if root is None or self._dead or not name:
            return False
        ok = QMetaObject.invokeMethod(root, "triggerGesture", Q_ARG("QVariant", str(name)))
        if ok:
            self._request()
        return bool(ok)

    def set_dancing(self, on: bool, style: str = "") -> bool:
        root = getattr(self, "root", None)
        if root is None or self._dead:
            return False
        ok = QMetaObject.invokeMethod(
            root,
            "setDancing",
            Q_ARG("QVariant", bool(on)),
            Q_ARG("QVariant", str(style or "")),
        )
        if ok:
            self._request()
        return bool(ok)

    def is_dancing(self) -> bool:
        root = getattr(self, "root", None)
        if root is None or self._dead:
            return False
        return bool(root.property("dancing"))

    def refit(self) -> None:
        """The layout settled: Quick 3D follows the size; the scene redraws."""
        if not self._dead and getattr(self, "root", None) is not None:
            self.root.metaObject().invokeMethod(self.root, "refit")

    def refresh_theme_icons(self) -> None:
        """Theme-change hook (settings_host): retint her to the new room."""
        from arelis.ui.persona_face.panel import alog
        from arelis.ui.theme_tokens import active_theme

        props = self._apply_theme()
        tint = props["tint"]
        assert isinstance(tint, (int, float))
        alog("theme", name=active_theme(), tint=int(tint))

    def _apply_theme(self) -> dict[str, object]:
        props = theme_props()
        for key, value in props.items():
            self._set(key, value)
        return props

    def _set(self, key: str, value: object) -> None:
        root = getattr(self, "root", None)
        if root is not None and not self._dead:
            root.setProperty(key, value)

    def _on_status(self, *_args) -> None:
        if self._dead or self._ready:
            return
        status = self.root.property("sceneStatus")
        if status == "error":
            self._fail(f"scene error: {self.root.property('sceneError')}")
        elif status == "ready":
            from arelis.ui.persona_q3d import geometry

            clips = int(self.root.property("clipCount") or 0)
            if geometry.MISSING:
                self._fail(f"geometry missing: {geometry.MISSING[0]}")
                return
            if clips == 0:
                logging.getLogger("arelis.avatar").error(
                    "[avatar] qq3d model %s loaded with no clips (Timelines); clips folder %s",
                    model_path(), clips_path(),
                )
                self._fail("model has no clips")
                return
            self._ready = True
            self._poll.stop()
            self._deadline.stop()
            save_after = getattr(self._render, "save_cache_after", None)
            if callable(save_after):
                save_after(self._render._started + 1)
            from arelis.ui.persona_face.panel import alog

            alog("ready", engine="qq3d", clips=clips)
            self.ready.emit()
            if not self._greeted and not os.environ.get("PYTEST_CURRENT_TEST"):
                self._greeted = True
                greet = QTimer(self)
                greet.setSingleShot(True)
                greet.timeout.connect(lambda: self.trigger_gesture("mx_Waving"))
                greet.start(650)

    def _fail_later(self, reason: str) -> None:
        # A child timer dies with her, so the fail never fires on a freed avatar
        # (a context singleShot with a Python lambda could, under PySide).
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._fail(reason))
        timer.start(0)

    def _fail(self, reason: str) -> None:
        if self._dead:
            return
        self._dead = True
        from arelis.ui import void_idle

        void_idle.set_avatar_warming(False)
        for t in ("_poll", "_deadline"):
            timer = getattr(self, t, None)
            if timer is not None:
                timer.stop()
        from arelis.ui.persona_face.panel import LOG

        LOG.warning("[avatar] failed reason=%r", reason)
        self.failed.emit(reason)
