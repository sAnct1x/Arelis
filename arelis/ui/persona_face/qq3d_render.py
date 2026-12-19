"""Off-GUI-thread QQuickRenderControl render loop and shared-frame ring for QQ3DAvatar."""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal

from arelis.ui.persona_face.qq3d_frame_log import _LIVE, _TIMED_FRAMES, gil_free_calls
from arelis.ui.persona_face.qq3d_model import pipeline_cache_key, pipeline_cache_path

_SETTLE_S = 0.05  # no frame asked for this long: read back the last one drawn
_SYNC_WAIT_S = 10.0  # frame() gives up on a render thread that has not synced by then
_POLL_S = 0.002  # how often her thread checks a shared frame's GPU fence


def _attr(name: str, default: Any) -> Any:
    mod = sys.modules.get("arelis.ui.persona_face.qq3d_avatar")
    return getattr(mod, name, default) if mod is not None else default


class _RenderThread(QThread):
    """Her frames: sync, render and read back on this thread, never on the GUI thread.

    The GUI thread asks for a frame only while this thread is idle, so it never waits on
    the GPU: it blocks just for ``QQuickRenderControl.sync`` (copying the scene state, as
    Qt's threaded render loop does) and then blits the last finished image, which is one
    frame behind (_loop). Waits use
    ``threading`` conditions, which drop the GIL.
    """

    frame_ready = Signal()  # emitted on the render thread; queued to the GUI thread

    def __init__(
        self,
        control: Any,
        window: Any,
        *,
        cache_path: Any = None,
        cache_key: str | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("qq3d-render")
        self._control = control
        self._window = window
        self._cache_path = cache_path
        self._cache_key = cache_key
        self._cv = threading.Condition()
        self._job: tuple[int, int] | None = None  # pixel size of the next frame
        self._synced = False
        self._stop = False
        self.busy = False
        self.image: Any = None
        self.image_seq = 0  # which frame() call drew self.image (counted from 1)
        self._started = 0  # frame() calls accepted
        self._drawn = 0  # the frame() call whose draw the texture holds
        self.error: str | None = None
        self._tex: Any = None
        self._rt: Any = None
        self._rp: Any = None
        self._calls: dict[str, Any] = _attr("gil_free_calls", gil_free_calls)(control)
        self._ctx: Any = None  # OpenGL only: the context, owned by this thread while it runs
        self._size: tuple[int, int] | None = None
        self._no_cache_logged = False
        self._cache_saved = False
        self._timed = 0  # frames whose step times were logged (the first _TIMED_FRAMES)
        self._cache_save_after_seq: int | None = None
        self._dispose_queued = False  # dispose waits for finished when a frame outlives stop
        self.incubator: Any = None  # her engine's incubation controller (_incubation)
        self.engine: Any = None
        self.root: Any = None
        # Shared frames (shared_frame.py): her ring of textures the surface opens directly.
        self._share_kind: str | None = None  # asked for by the GUI thread (share)
        self._producer: Any = None
        self._ring: list[Any] = []  # (QRhiTexture, render target, pass descriptor, native, release)
        self._ring_size: tuple[int, int] | None = None
        self._ring_gen = 0
        self._old_rings: list[Any] = []  # (generation, ring) kept until surface moves on
        self._pending: list[Any] = []  # (generation, index, fence, seq, native, size): GPU not done
        self._in_use: set[int] = set()  # slots the surface shows or just showed
        self._shown_gen = 0
        self.shared: Any = None  # the newest finished shared_frame.Frame
        self.share_failed: str | None = None

    # ---- GUI thread ----

    def initialize(self) -> str | None:
        """Create her QRhi here (an OpenGL fallback surface must come from the GUI thread),
        then hand its context to the render thread. Returns why it failed, or None."""
        if not self._control.initialize():
            return "Quick 3D render control did not initialise"
        from PySide6.QtGui import QOpenGLContext, QRhi

        rhi = self._control.rhi()
        ctx = QOpenGLContext.currentContext()
        gl = rhi is not None and rhi.backend() == QRhi.Implementation.OpenGLES2
        if gl and ctx is not None:  # an OpenGL context is current on one thread only
            ctx.doneCurrent()
            ctx.moveToThread(self)
            self._ctx = ctx
        return None

    def frame(self, size: tuple[int, int]) -> bool:
        """Sync one frame (GUI blocked only for the sync); False when a frame is in flight."""
        with self._cv:
            if self.busy or self._stop or self.error:
                return False
            self.busy = True
            self._synced = False
            self._started += 1
            self._job = size
            self._cv.notify_all()
            # Bounded: a render thread that ended, or sits in sync, must not hold the GUI
            # thread (and so Quit, or a test worker's exit) forever.
            deadline = time.monotonic() + _SYNC_WAIT_S
            while not self._synced and not self._stop and self.error is None:
                if not self.isRunning() or time.monotonic() > deadline:
                    why = "ended" if not self.isRunning() else f"no sync in {_SYNC_WAIT_S:.0f} s"
                    self.error = f"render thread: {why}"
                    logging.getLogger("arelis.avatar").warning("[avatar] qq3d %s", self.error)
                    return False
                self._cv.wait(0.5)
            return True

    def share(self, kind: str) -> None:
        """From the next frame on, draw into textures the surface opens (no readback)."""
        with self._cv:
            if self.share_failed is None:
                self._share_kind = kind
                self._cv.notify_all()

    def save_cache_after(self, seq: int) -> None:
        """Re-save the QRhi pipeline cache once frame ``seq`` (her first posed frame) renders."""
        with self._cv:
            self._cache_save_after_seq = int(seq)

    def _maybe_save_posed_cache(self) -> None:
        with self._cv:
            save_after = self._cache_save_after_seq
            if save_after is None or self._drawn < save_after:
                return
            self._cache_save_after_seq = None
        self._save_pipeline_cache()

    def unshare(self, reason: str) -> None:
        """Back to reading frames back (the surface could not open a shared texture)."""
        with self._cv:
            if self._share_kind is not None:
                logging.getLogger("arelis.avatar").warning(
                    "[avatar] qq3d frames: readback (sharing stopped: %s)", reason
                )
            self._share_kind, self.share_failed, self.shared = None, reason, None
            self._cv.notify_all()

    def shown(self, frame, before=None) -> None:
        """The surface now draws ``frame`` (and may still sample ``before``): keep both."""
        with self._cv:
            self._shown_gen = frame.generation
            self._in_use = {
                f.index
                for f in (frame, before)
                if f is not None and f.generation == frame.generation
            }
            self._cv.notify_all()

    def cancel(self) -> None:
        """Ask the loop to end after the frame in flight; never waits (live_threads calls it)."""
        with self._cv:
            self._stop = True
            self._cv.notify_all()

    def stop(self) -> bool:
        """Ask the loop to end; True once run() has returned (False if still in a frame)."""
        self.cancel()
        return self.wait(5000)

    def dispose(self, *_args) -> None:
        """Stop the thread, then free the scene, its window and the control, in that order.

        Never waits on the GUI thread. A cold first frame can sit in its pipeline compile for
        10 s or more, and waiting for it froze Quit and a theme switch. A thread still in a
        frame is parked (live_threads holds its wrapper, and launch's exit drain waits for it
        within its bound; _drain_at_exit then pins any it could not join so no destructor
        aborts the process), and this runs again from finished to free the rest.
        """
        import shiboken6

        live = _attr("_LIVE", _LIVE)
        if not shiboken6.isValid(self):  # Qt already freed it (a host that failed to start)
            live.discard(self)
            return
        self.cancel()
        if self.isRunning():
            if not self._dispose_queued:
                self._dispose_queued = True
                from arelis.ui.live_threads import park_running_thread

                park_running_thread(self)
                self.finished.connect(self.dispose, Qt.ConnectionType.QueuedConnection)
            return
        live.discard(self)
        engine, incubator = getattr(self, "engine", None), getattr(self, "incubator", None)
        timer = getattr(incubator, "timer", None)
        if timer is not None and shiboken6.isValid(timer):  # Qt can free it first at quit
            timer.stop()
        if incubator is not None:
            if engine is not None and shiboken6.isValid(engine):
                engine.setIncubationController(None)  # type: ignore[arg-type]
        control = getattr(self, "_control", None)
        if control is not None and shiboken6.isValid(control):
            control.invalidate()  # GUI thread, the thread is finished: nothing to race
        for name in ("root", "_window", "engine", "_control"):
            obj = getattr(self, name, None)
            setattr(self, name, None)
            # The scene can go with its window or engine first; only free what is still there.
            if obj is not None and shiboken6.isValid(obj):
                obj.deleteLater()

    # ---- render thread ----

    def _target(self, size: tuple[int, int]) -> None:
        from PySide6.QtCore import QSize
        from PySide6.QtGui import (
            QRhiColorAttachment,
            QRhiTexture,
            QRhiTextureRenderTargetDescription,
        )
        from PySide6.QtQuick import QQuickRenderTarget

        if size == self._size:
            return
        for res in (self._rt, self._rp, self._tex):
            if res is not None:
                res.destroy()
        rhi = self._control.rhi()
        flags = QRhiTexture.Flag.RenderTarget | QRhiTexture.Flag.UsedAsTransferSource
        tex = rhi.newTexture(QRhiTexture.Format.RGBA8, QSize(*size), 1, flags)
        assert tex is not None
        tex.create()
        self._tex = tex
        desc = QRhiTextureRenderTargetDescription(QRhiColorAttachment(tex))
        rt = rhi.newTextureRenderTarget(desc)
        assert rt is not None
        rp = rt.newCompatibleRenderPassDescriptor()
        assert rp is not None
        rt.setRenderPassDescriptor(rp)
        rt.create()
        self._rt, self._rp = rt, rp
        self._window.setRenderTarget(QQuickRenderTarget.fromRhiRenderTarget(rt))
        self._size = size

    def run(self) -> None:
        try:
            self._loop()
        except Exception as exc:  # pragma: no cover - a driver fault
            with self._cv:
                self.error = f"render thread: {exc}"
                self.busy = False
                self._cv.notify_all()
        finally:
            self._release()

    def _loop(self) -> None:
        """Render each asked-for frame; read back the one before it, never the one just drawn.

        Reading back the frame just drawn made every endFrame wait for the GPU to finish it,
        so with the model generating on the same GPU her frames, and the surface that shows
        them, ran at half rate or worse. The copy of the previous frame is queued ahead of
        this frame's draws, so endFrame waits only for that copy: the previous frame has had
        a whole frame interval to finish. When no frame is asked for within _SETTLE_S, the
        last drawn frame is read back on its own, so a still scene shows its final pose.
        """
        unread = False  # her texture holds a drawn frame that has not been read back
        while True:
            if self._share_kind is not None or self._ring:
                unread = False
                if not self._shared_step():
                    break
                continue
            with self._cv:
                if self._job is None and not self._stop and unread:
                    self._cv.wait(_SETTLE_S)
                while self._job is None and not self._stop and not unread:
                    if self._share_kind is not None:
                        break
                    self._cv.wait()
                if self._stop:
                    break
                if self._share_kind is not None:
                    continue
                size, self._job = self._job, None
                if size is None:
                    self.busy = True  # frame() must not wait out a readback-only frame
            if size is None:
                self._control.beginFrame()
                result = self._queue_readback()
                self._calls["endFrame"]()
                unread = False
                self._publish(result, self._drawn)
                continue
            t0 = time.perf_counter()
            if size != self._size:
                unread = False  # _target replaces the texture that held it
            self._target(size)
            self._control.beginFrame()
            result = self._queue_readback() if unread else None
            read_seq = self._drawn
            t1 = time.perf_counter()
            self._control.sync()
            t2 = time.perf_counter()
            with self._cv:
                self._synced = True  # the GUI thread may go on; the GPU work is ours
                self._drawn = self._started
                self._cv.notify_all()
            self._calls["render"]()
            t3 = time.perf_counter()
            self._calls["endFrame"]()
            unread = True
            if self._timed < _TIMED_FRAMES:
                self._timed += 1
                if self._timed == 1:
                    self._save_pipeline_cache()
                t4 = time.perf_counter()
                logging.getLogger("arelis.avatar").info(
                    "[avatar] qq3d frame %d begin=%.1fms sync=%.1fms render=%.1fms end=%.1fms",
                    self._timed, (t1 - t0) * 1e3, (t2 - t1) * 1e3, (t3 - t2) * 1e3,
                    (t4 - t3) * 1e3,
                )
            self._maybe_save_posed_cache()
            self._publish(result, read_seq)

    # ---- shared frames (render thread) ----

    def _shared_step(self) -> bool:
        """One pass with shared frames: hand over what the GPU finished, draw what was asked.
        False ends the loop. Never waits on the GPU: fences are polled every _POLL_S."""
        with self._cv:
            if self._job is None and not self._stop and self._share_kind is not None:
                self._cv.wait(_POLL_S if self._pending else None)
            if self._stop:
                return False
            kind = self._share_kind
            size = self._job if kind is not None else None
            if size is not None:
                self._job = None
        if kind is None:  # sharing stopped: free the ring, back to readback
            self._free_ring(all_rings=True)
            self._size = None  # _target sets her readback target again
            return True
        self._hand_over()
        if size is None:
            return True
        try:
            self._shared_draw(kind, size)
        except Exception as exc:  # no shared texture here: read back instead
            self.unshare(f"{type(exc).__name__}: {exc}")
            with self._cv:
                self._synced = True
                self.busy = False
                self._cv.notify_all()
            self.frame_ready.emit()
        return True

    def _free_slot(self) -> int | None:
        used = set(self._in_use) | {p[1] for p in self._pending if p[0] == self._ring_gen}
        return next((i for i in range(len(self._ring)) if i not in used), None)

    def _shared_draw(self, kind: str, size: tuple[int, int]) -> None:
        from arelis.ui.persona_face import shared_frame

        t0 = time.perf_counter()
        if self._producer is None:
            self._producer = shared_frame.Producer(kind, self._control.rhi(), self._window)
            logging.getLogger("arelis.avatar").info("[avatar] qq3d frames: shared %s", kind)
        if size != self._ring_size:
            self._build_ring(size)
        index = self._free_slot()
        if index is None:  # busy stays set until one frees, so this is a stale slot list
            index = (self._pending[-1][1] + 1) % len(self._ring) if self._pending else 0
        _tex, rt, _rp, native, _release = self._ring[index]
        from PySide6.QtQuick import QQuickRenderTarget

        self._window.setRenderTarget(QQuickRenderTarget.fromRhiRenderTarget(rt))
        self._control.beginFrame()
        t1 = time.perf_counter()
        self._control.sync()
        t2 = time.perf_counter()
        with self._cv:
            self._synced = True
            self._drawn = self._started
            self._cv.notify_all()
        self._calls["render"]()
        t3 = time.perf_counter()
        self._calls["endFrame"]()
        fence = self._producer.fence()
        self._pending.append((self._ring_gen, index, fence, self._drawn, native, size))
        if self._timed < _TIMED_FRAMES:
            self._timed += 1
            if self._timed == 1:
                self._save_pipeline_cache()
            t4 = time.perf_counter()
            logging.getLogger("arelis.avatar").info(
                "[avatar] qq3d frame %d begin=%.1fms sync=%.1fms render=%.1fms end=%.1fms shared",
                self._timed, (t1 - t0) * 1e3, (t2 - t1) * 1e3, (t3 - t2) * 1e3, (t4 - t3) * 1e3,
            )
        self._maybe_save_posed_cache()
        self._hand_over()

    def _hand_over(self) -> None:
        """Publish the newest frame the GPU has finished; free rings the surface left."""
        from arelis.ui.persona_face.shared_frame import Frame

        done = None
        while self._pending and self._producer.done(self._pending[0][2]):
            done = self._pending.pop(0)
        yup = self._control.rhi().isYUpInFramebuffer()
        with self._cv:
            if done is not None:
                gen, index, _fence, seq, native, size = done
                self.shared = Frame(gen, index, native, size, seq, yup)
                self.image_seq = seq
            if self.busy and self._job is None and self._synced:
                # The next frame() needs a free slot, so it waits here, never in frame().
                self.busy = bool(self._ring) and self._free_slot() is None
            ready = done is not None or not self.busy
        keep = []
        for gen, ring in self._old_rings:
            if gen < self._shown_gen and not any(p[0] == gen for p in self._pending):
                for entry in ring:
                    self._destroy_entry(entry)
            else:
                keep.append((gen, ring))
        self._old_rings = keep
        if ready:
            self.frame_ready.emit()

    def _build_ring(self, size: tuple[int, int]) -> None:
        from arelis.ui.persona_face import shared_frame

        if self._ring:
            self._old_rings.append((self._ring_gen, self._ring))
        self._ring, self._ring_size = [], size
        self._ring_gen += 1
        rhi = self._control.rhi()
        from PySide6.QtGui import QRhiColorAttachment, QRhiTextureRenderTargetDescription

        rp = None
        for _ in range(shared_frame.RING):
            tex, native, release = self._producer.texture(size)
            rt = rhi.newTextureRenderTarget(
                QRhiTextureRenderTargetDescription(QRhiColorAttachment(tex))
            )
            first = rp is None
            rp = rp or rt.newCompatibleRenderPassDescriptor()
            rt.setRenderPassDescriptor(rp)
            rt.create()
            self._ring.append((tex, rt, rp if first else None, native, release))  # rp freed once

    @staticmethod
    def _destroy_entry(entry) -> None:
        _tex, rt, rp, _native, release = entry
        rt.destroy()
        release()
        if rp is not None:
            rp.destroy()

    def _free_ring(self, all_rings: bool = False) -> None:
        for _gen, _idx, fence, *_rest in self._pending:
            if self._producer is not None:
                self._producer.drop(fence)
        self._pending = []
        rings = [self._ring] + ([r for _g, r in self._old_rings] if all_rings else [])
        for ring in rings:
            for entry in ring:
                self._destroy_entry(entry)
        self._ring, self._ring_size = [], None
        if all_rings:
            self._old_rings = []
        self._producer = None if all_rings else self._producer
        with self._cv:
            self._in_use = set()

    def _queue_readback(self):
        from PySide6.QtGui import QRhiReadbackDescription, QRhiReadbackResult

        result = QRhiReadbackResult()
        batch = self._control.rhi().nextResourceUpdateBatch()
        batch.readBackTexture(QRhiReadbackDescription(self._tex), result)
        self._control.commandBuffer().resourceUpdate(batch)
        return result

    def _publish(self, result, seq: int) -> None:
        """Hand the GUI thread a read-back frame (``seq``: the frame() call that drew it)."""
        from PySide6.QtGui import QImage

        img: QImage | None = None
        if result is not None:
            data = bytes(result.data)
            w, h = result.pixelSize.width(), result.pixelSize.height()
            fmt = QImage.Format.Format_RGBA8888_Premultiplied
            img = QImage(data, w, h, w * 4, fmt).copy()
            if self._control.rhi().isYUpInFramebuffer():
                img = img.flipped(Qt.Orientation.Vertical)
        with self._cv:
            if img is not None:
                self.image, self.image_seq = img, seq
            self.busy = False
        self.frame_ready.emit()

    def _save_pipeline_cache(self) -> None:
        try:
            data = bytes(self._control.rhi().pipelineCacheData())
            if not data:
                # Qt's Metal backend is built without MTLBinaryArchive, so it hands back no
                # data even though it reports PipelineCacheDataLoadSave; macOS caches the
                # compiled shaders itself. Nothing to save there.
                if not self._no_cache_logged:
                    self._no_cache_logged = True
                    logging.getLogger("arelis.avatar").info(
                        "[avatar] qq3d pipeline cache: backend %s gives no data, not saved",
                        self._control.rhi().backendName(),
                    )
                self._cache_saved = True
                return
            path = (
                self._cache_path
                if self._cache_path is not None
                else _attr("pipeline_cache_path", pipeline_cache_path)()
            )
            key = (
                self._cache_key
                if self._cache_key is not None
                else _attr("pipeline_cache_key", pipeline_cache_key)()
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            path.with_suffix(".key").write_text(key, encoding="utf-8")
            self._cache_saved = True
            logging.getLogger("arelis.avatar").info(
                "[avatar] qq3d pipeline cache saved (%d bytes)", len(data)
            )
        except (OSError, RuntimeError, AttributeError):
            logging.getLogger("arelis.avatar").debug("pipeline cache not saved", exc_info=True)

    def _release(self) -> None:
        if self._timed and not self._cache_saved and not self._stop:
            self._save_pipeline_cache()  # pipelines first built after frame 1
        for res in (self._rt, self._rp, self._tex):
            if res is not None:
                res.destroy()
        if self._ring or self._old_rings:
            self._free_ring(all_rings=True)
        # Not invalidate() here: it cleans up her scene graph nodes, which Qt only allows
        # with the GUI thread blocked, and the GUI thread is free (dispose never waits).
        # On macOS that raced the GUI thread deleting her widget and hung both. dispose
        # invalidates on the GUI thread once this thread has finished.
        if self._ctx is not None:  # back to the GUI thread, where the control is destroyed
            from PySide6.QtCore import QCoreApplication

            self._ctx.doneCurrent()
            app = QCoreApplication.instance()
            if app is not None:  # gone when this frame outlived the app at exit
                self._ctx.moveToThread(app.thread())
