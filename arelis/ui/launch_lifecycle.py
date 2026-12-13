"""Shutdown, event-loop draining, and background flush helpers for launch."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from arelis.core.bus import EventBus
    from arelis.memory import MemoryIndexer, MemoryStore
    from arelis.presence.inbound_runtime import InboundRuntime

log = logging.getLogger(__name__)

# InboundIngestServer.stop joins the listener thread for this long.
_INBOUND_JOIN_S = 5.0


def _launch_mod() -> Any:
    return sys.modules.get("arelis.ui.launch")


def _flush_pending_writes(
    *,
    store: MemoryStore | None,
    indexer: MemoryIndexer | None,
    backup_thread: threading.Thread | None,
    timeout_s: float,
) -> None:
    """One quit side-work pass, one deadline. Writes first, then owned Chrome.

    Leftover time after that parks Comfy. That used to run inside
    closeEvent and freeze the glass.
    """
    try:
        budget = max(0.0, float(timeout_s))
    except (TypeError, ValueError):
        budget = 3.0
    deadline = time.monotonic() + budget
    if backup_thread is not None:
        backup_thread.join(timeout=max(0.0, deadline - time.monotonic()))
    mod = _launch_mod()
    if mod is not None:
        flush_fn = mod._dep("flush_background_writes")
    else:
        from arelis.memory import flush_background_writes as flush_fn
    flush_fn(
        store=store,
        indexer=indexer,
        timeout_s=max(0.0, deadline - time.monotonic()),
    )
    from arelis.browser.launch import stop_owned_browser

    stop_owned_browser(timeout_s=max(0.0, deadline - time.monotonic()))
    from arelis.sentinel_control import stop as stop_sentinel

    stop_sentinel(timeout_s=max(0.2, min(1.5, deadline - time.monotonic())))
    from arelis.tools.gpu_lease import release_on_quit

    # Always try, even if the leftover budget is gone: do not leave chat dead.
    try:
        release_on_quit()
    except Exception:
        log.warning("Image GPU lease release on quit failed", exc_info=True)
    leftover = max(0.0, deadline - time.monotonic())
    if leftover <= 0:
        return
    from arelis.tools.comfy_lifecycle import park_comfy

    worker = threading.Thread(
        target=park_comfy,
        name="arelis-park-comfy",
        daemon=True,
    )
    worker.start()
    worker.join(timeout=leftover)


def _start_sentinel_child() -> threading.Thread:
    """Launch hook: start the Sentinel child off the caller thread."""
    from arelis.sentinel_control import start

    thread = threading.Thread(
        target=start,
        name="arelis-sentinel-start",
        daemon=True,
    )
    thread.start()
    return thread


async def _await_owned_inbound_stop(runtime: InboundRuntime | None) -> None:
    """Wait until owned inbound is down, including the ingest thread.

    closeEvent must not wait on this. Tray Quit hides first. Shutdown
    awaits this before it cancels other tasks, so that join is not
    abandoned and the listener thread is not left behind.
    """
    if runtime is None or not runtime.owned:
        return
    await runtime.stop()


async def _drain_event_loop(
    loop: asyncio.AbstractEventLoop, *, budget_s: float
) -> None:
    """Stop what is still running before the loop is taken out from under it."""
    current = asyncio.current_task()
    pending = [t for t in asyncio.all_tasks(loop) if t is not current and not t.done()]
    for task in pending:
        task.cancel()
    if pending:
        _done, still = await asyncio.wait(pending, timeout=budget_s)
        if still:
            log.info(
                "loop drain: %d task(s) did not stop within %.2fs", len(still), budget_s
            )
    # asyncio.wait rather than wait_for throughout, and that is the whole reason
    # the ceilings above are real. wait_for cancels what it is waiting on and then
    # waits for *that* to finish, so a task which swallows CancelledError — a bare
    # `except Exception` around an await is enough — turns the bound into a hang.
    # asyncio.wait just stops waiting.
    executor_stopped = asyncio.ensure_future(loop.shutdown_default_executor())
    _done, still = await asyncio.wait([executor_stopped], timeout=budget_s)
    if still:
        log.warning(
            "loop drain: background writes still running after %.2fs, exiting anyway",
            budget_s,
        )
    try:
        await loop.shutdown_asyncgens()
    except Exception:
        log.debug("loop drain: asyncgen shutdown failed", exc_info=True)


def run_app_shutdown(
    *,
    window: Any,
    bus: EventBus,
    router: Any,
    tools: Any,
    store: MemoryStore | None,
    indexer: MemoryIndexer | None,
    backup_thread: threading.Thread,
    loop: asyncio.AbstractEventLoop,
    thread: threading.Thread,
    release_ui_lock: Any,
) -> None:
    """Coordinate bounded quit teardown across inbound, memory writes, and asyncio."""
    # Tray Quit is meant to feel instant, so every wait below is a ceiling
    # rather than a duration, and the force-quit ceilings are the tighter of
    # the two — the same distinction closeEvent already draws.
    force = bool(window._force_quit)
    drain_budget_s = 0.75 if force else 3.0
    write_timeout_s = 3.0 if force else 5.0

    mod = _launch_mod()
    await_inbound = (
        getattr(mod, "_await_owned_inbound_stop", _await_owned_inbound_stop)
        if mod is not None
        else _await_owned_inbound_stop
    )
    flush_writes = (
        getattr(mod, "_flush_pending_writes", _flush_pending_writes)
        if mod is not None
        else _flush_pending_writes
    )
    drain_loop = (
        getattr(mod, "_drain_event_loop", _drain_event_loop)
        if mod is not None
        else _drain_event_loop
    )

    async def shutdown() -> None:
        # Inbound first, and wait it out. The ingest listener is a
        # daemon thread; abandoning the join leaves it mid-request.
        try:
            await await_inbound(window.inbound_runtime)
        except Exception:
            log.warning("inbound stop failed during quit", exc_info=True)
        if window.inbound_runtime is not None and window.inbound_runtime.owned:
            window.sms_ingest = None
            window.sms_watcher = None
            window.sms_auto_reply = None
        # Cancel so run_batch cannot start another disk write after
        # we join. Then one flush, off this loop thread, one deadline.
        current = asyncio.current_task()
        pending = [
            t for t in asyncio.all_tasks(loop) if t is not current and not t.done()
        ]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending, timeout=drain_budget_s)
        await asyncio.to_thread(
            flush_writes,
            store=store,
            indexer=indexer,
            backup_thread=backup_thread,
            timeout_s=write_timeout_s,
        )
        stop_watch = getattr(window, "_orphan_ingest_stop", None)
        if stop_watch is not None:
            stop_watch.set()
        if window.ipc_client is not None:
            await window.ipc_client.stop()
            window.ipc_client = None
        if window.ipc_server is not None:
            try:
                await asyncio.wait_for(window.ipc_server.stop(), timeout=1.0)
            except Exception:
                pass
            window.ipc_server = None
        # IPC and ingest are down. Drop the single-instance lock before
        # model unload / browser close so a shortcut click during Quit
        # can take over instead of stacking a second glass or waiting on
        # a lock the dying copy still holds.
        release_ui_lock()
        bus.stop()
        # Do not await model unload forever — just drop the HTTP client.
        try:
            await asyncio.wait_for(router.close(), timeout=2.0)
        except Exception:
            pass
        try:
            browser = tools.get("browser")
            session = getattr(browser, "session", None) if browser else None
            if session is not None:
                await asyncio.wait_for(session.close(), timeout=2.0)
        except Exception:
            pass
        await drain_loop(loop, budget_s=drain_budget_s)

    fut = asyncio.run_coroutine_threadsafe(shutdown(), loop)
    try:
        fut.result(timeout=write_timeout_s + _INBOUND_JOIN_S + 2.0)
    except Exception:
        log.warning("shutdown did not finish in time", exc_info=True)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=2)
