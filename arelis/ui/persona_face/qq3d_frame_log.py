"""Frame timing logs, stall watcher, GIL-free render calls, and exit drain for QQ3DAvatar."""

from __future__ import annotations

import atexit
import logging
import os
import sys
import time
from typing import Any, TextIO

from PySide6.QtCore import Qt, QTimer

FRAMETIME_ENV = "ARELIS_FRAMETIME_LOG"
# Her first frames log their beginFrame/sync/render/endFrame times (start-up cost).
_TIMED_FRAMES = 5
_FLUSH_MS = 1000
_STALL_MS = 400.0
_INCUBATE_MS = 5  # one incubation slice; her model's big steps cannot be split anyway

# Running render threads, kept until dispose so GC never frees one mid-frame.
_LIVE: set[Any] = set()
# Threads still in a frame at exit: never freed, so never destroyed running.
_PINNED: list[Any] = []
_EXIT_WAIT_S = 20.0

# QQuickRenderControl's frame calls by their C++ symbols. PySide keeps the GIL through a wrapped
# call, so endFrame (which waits for the GPU) would stall every Python slot on the GUI thread for
# the whole frame; a ctypes call drops the GIL for its duration.
_SYMBOLS = {
    "render": ("_ZN19QQuickRenderControl6renderEv", "?render@QQuickRenderControl@@QEAAXXZ"),
    "endFrame": ("_ZN19QQuickRenderControl8endFrameEv", "?endFrame@QQuickRenderControl@@QEAAXXZ"),
}
# macOS: PySide6's wheels ship the framework binary only under Versions/A (a wheel holds
# no symlinks), so "QtQuick.framework/QtQuick" is not there and every render and endFrame
# held the GIL: the GUI thread, and pytest-timeout, froze for her whole Metal frame.
_LIBS = (
    "libQt6Quick.so.6", "Qt6Quick.dll",
    "QtQuick.framework/Versions/A/QtQuick", "QtQuick.framework/QtQuick",
)


def _attr(name: str, default: Any) -> Any:
    mod = sys.modules.get("arelis.ui.persona_face.qq3d_avatar")
    return getattr(mod, name, default) if mod is not None else default


def raise_gui_priority() -> None:
    """Keep the GUI thread (sync, blit, chat) ahead of a model on every core.

    llama-server runs one normal-priority thread per core while it generates; at the same
    priority the GUI thread waited its turn and frames went from 16 to 40+ ms. Above normal
    (Windows THREAD_PRIORITY_ABOVE_NORMAL) still yields to the system, and the orbit painter
    (filament_render) runs below normal so it never takes her slot.
    """
    from PySide6.QtCore import QThread

    QThread.currentThread().setPriority(QThread.Priority.HighPriority)


class StallWatch:
    """With the frame log on: a frame later than _STALL_MS logs what the GUI thread was running.

    A watcher thread reads the GUI thread's Python stack while the frame is late, so a gate
    log names the cause of a spike (a Python call, or Qt's own work under app.exec).
    """

    def __init__(self, log: FrameLog) -> None:
        import threading

        self._log = log
        self._gui = threading.get_ident()
        self._seen: float | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="frame-stall", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        import traceback

        while not self._stop.wait(0.1):
            last = self._log.last
            if last is None or last == self._seen:
                continue
            late = self._log.clock() - last
            if late < _STALL_MS:
                continue
            self._seen = last
            frame = sys._current_frames().get(self._gui)
            where = "".join(traceback.format_stack(frame, limit=8)) if frame else "?"
            logging.getLogger("arelis.avatar").warning(
                "[avatar] frame stall %.0f ms so far; GUI thread in:\n%s", late, where
            )

    def stop(self) -> None:
        self._stop.set()


class FrameLog:
    """``ARELIS_FRAMETIME_LOG``: one ``t_epoch_ms,frame_ms`` line per rendered frame.

    The gate script (gate_capture.file_frames) tails this file. The first frame
    has no previous one and writes no line. Buffered, flushed every second,
    closed with the host or at app exit.
    """

    def __init__(self, path: str, clock=None) -> None:
        self._clock = clock or (lambda: time.time() * 1000.0)
        self._file: TextIO | None = open(path, "w", encoding="utf-8", buffering=1 << 16)
        self._last: float | None = None
        self.clock = self._clock

    def frame(self, *_args) -> None:
        if self._file is None:
            return
        now = self._clock()
        if self._last is not None:
            self._file.write(f"{now:.2f},{now - self._last:.3f}\n")
        self._last = now

    @property
    def last(self) -> float | None:
        return self._last

    def flush(self) -> None:
        if self._file is not None:
            self._file.flush()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


def attach_frame_log(owner, view, log: FrameLog) -> None:
    """Log one line per frame ``view`` renders, flushed every second; closed with ``owner``."""
    from PySide6.QtCore import QCoreApplication

    # afterRendering is once per frame, on whichever thread renders the window.
    view.afterRendering.connect(log.frame, Qt.ConnectionType.DirectConnection)
    flush = QTimer(owner)
    flush.setInterval(_FLUSH_MS)
    flush.timeout.connect(log.flush)
    flush.start()
    watch = StallWatch(log)
    owner.destroyed.connect(watch.stop)
    owner.destroyed.connect(log.close)
    app = QCoreApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(log.close)


def _end_warming() -> None:
    from arelis.ui import void_idle

    void_idle.set_avatar_warming(False)


def frame_log() -> FrameLog | None:
    path = os.environ.get(FRAMETIME_ENV, "").strip()
    cls = _attr("FrameLog", FrameLog)
    return cls(path) if path else None


def _quick_library():
    import ctypes

    from PySide6.QtCore import QLibraryInfo

    dirs = [""] + [
        QLibraryInfo.path(p)
        for p in (
            QLibraryInfo.LibraryPath.LibrariesPath,
            QLibraryInfo.LibraryPath.BinariesPath,
        )
    ]
    import PySide6

    dirs.append(os.path.dirname(PySide6.__file__))
    for d in dirs:
        for name in _LIBS:
            try:
                return ctypes.CDLL(os.path.join(d, name) if d else name)
            except OSError:
                continue
    return None


def gil_free_calls(control) -> dict[str, Any]:
    """``{"render": f, "endFrame": f}`` calling the control without the GIL; a missing symbol
    falls back to the PySide call (correct, but holding the GIL), logged once."""
    import ctypes

    import shiboken6

    lib = _attr("_quick_library", _quick_library)()
    this = ctypes.c_void_p(shiboken6.getCppPointer(control)[0])
    out: dict[str, Any] = {}
    for name, symbols in _SYMBOLS.items():
        fn = None
        for sym in symbols:
            fn = getattr(lib, sym, None) if lib is not None else None
            if fn is not None:
                break
        if fn is None:
            logging.getLogger("arelis.avatar").warning(
                "[avatar] qq3d %s keeps the GIL (no %s in Qt Quick)", name, symbols
            )
            out[name] = getattr(control, name)
            continue
        fn.restype = None
        fn.argtypes = [ctypes.c_void_p]
        out[name] = lambda fn=fn: fn(this)
    return out


def _drain_at_exit(timeout_s: float = _EXIT_WAIT_S) -> list:
    """At interpreter exit: let her render threads finish the frame in flight, within a bound.

    The window is gone by then, so Quit already felt instant. A thread still inside a cold
    pipeline compile after the bound is pinned: its wrapper gets an extra reference, so
    neither module teardown nor the GC destroys a running QThread (Qt aborts on that). The
    OS ends it with the process. Returns the threads it pinned.
    """
    import ctypes

    import shiboken6

    live = _attr("_LIVE", _LIVE)
    pinned_store = _attr("_PINNED", _PINNED)
    deadline = time.monotonic() + max(0.0, timeout_s)
    pinned = []
    for thread in list(live):
        try:
            if not shiboken6.isValid(thread):
                continue
            thread.cancel()
            left = int(max(0.0, deadline - time.monotonic()) * 1000)
            if thread.isRunning() and not thread.wait(left):
                ctypes.pythonapi.Py_IncRef(ctypes.py_object(thread))
                pinned_store.append(thread)
                pinned.append(thread)
        except RuntimeError:
            continue
    return pinned


atexit.register(_drain_at_exit)


def _incubation():
    """Her engine's incubation controller: her asynchronous Loader3D builds in slices on
    the GUI thread, each with the app event filters lifted (app_filters.quiet). A plain
    QQmlEngine has none, so the build ran in one go with every filter seeing each of its
    86,000 ChildAdded events: 5 to 10 s of frozen GUI thread on the first load."""
    from PySide6.QtQml import QQmlIncubationController

    from arelis.ui import app_filters

    class Incubation(QQmlIncubationController):
        def __init__(self) -> None:
            super().__init__()
            self.timer = QTimer()  # its own: the engine can outlive her widget
            self.timer.setInterval(16)  # leave paint room for the 60 FPS splash timer
            self.timer.timeout.connect(self._slice)

        def incubatingObjectCountChanged(self, count: int) -> None:
            import shiboken6

            if not shiboken6.isValid(self.timer):  # freed by Qt at quit before the engine
                return
            if count > 0:
                self.timer.start()
            else:
                self.timer.stop()

        def _slice(self) -> None:
            with app_filters.quiet():
                self.incubateFor(_INCUBATE_MS)

    return Incubation()
