from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Before any QApplication, including the one pytest-qt builds for qtbot.
# Linux CI has no display. Windows CI still runs these offscreen so a key
# test does not depend on a desktop session. pytest-qt reads the binding
# from this variable when it configures.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTEST_QT_API", "pyside6")
# The Qt Quick scene graph backend is chosen once per process, by whichever Quick window
# initialises first. Offscreen has no RHI windows, so a web avatar's QQuickWidget made
# first would lock the process to "software" and every later Quick 3D host would fail to
# initialise (order-dependent failures). Pick the RHI backend for the whole run.
os.environ.setdefault("QT_QUICK_BACKEND", "rhi")


def pytest_addoption(parser) -> None:
    parser.addoption(
        "--regenerate-prompt-golden",
        action="store_true",
        default=False,
        help=(
            "Rewrite tests/prompt_golden.json from the current prompt assembly. "
            "Only after reading the diff — a change near the front of the system "
            "prompt costs the prefix cache on every turn."
        ),
    )


# Point the whole suite at a throwaway data root, at import time, before anything else.
#
# This is not belt-and-braces. Until it existed, a test that forgot to sandbox itself wrote
# into the developer's live profile: real memory.db, real action_ledger.jsonl, real
# tool_cache. It was found by noticing that a test run had appended a fixture email and a
# pytest temp path to a ledger of real actions. Ten test modules set ARELIS_DATA_DIR
# themselves; the rest trusted the environment, and the environment was somebody's Arelis.
#
# Import time rather than an autouse fixture, and that ordering is the whole trick. Modules
# resolve some paths once -- jobs.store computes JOBS_PATH, memory.store computes its
# default -- and those run when the test modules are imported during collection, which is
# before any fixture. A fixture would be correct and useless. conftest is imported before
# test modules, so this is early enough to be believed.
#
# Unconditional, including over an ARELIS_DATA_DIR that is already set, because the value
# most likely to be sitting in the environment is the one pointing at the real profile.
# Tests that need a specific root still monkeypatch it, and the handful that assert what a
# checkout does without an override still delete it.
# Resolved, and that matters on Windows. An account whose name is longer than eight
# characters also gets an 8.3 short alias, and tempfile.gettempdir() reports the aliased
# spelling while resolve() expands it. Two strings, one directory -- so anything that
# canonicalises a path before comparing it disagrees with anything that does not, which
# failed two tests on every CI runner and on no machine whose username is short enough to
# have no alias at all. The runner accounts are the common case, not an exotic one.
_TESTS_DATA_ROOT = Path(tempfile.mkdtemp(prefix="arelis-tests-")).resolve()
os.environ["ARELIS_DATA_DIR"] = str(_TESTS_DATA_ROOT)


# Watchdogs that need no GIL. pytest-timeout (thread method) runs Python on a timer
# thread, so a test stuck in C code that holds the GIL (a Qt, Metal or WebEngine call)
# never times out: the macOS job sat at 91% for 20+ minutes with no output, twice.
# faulthandler's watchdog is a C thread: past its bound it dumps every thread's stack and
# ends the process, and xdist then reports the worker crashed while running that test.
_TEST_GUARD_S = float(os.environ.get("ARELIS_TEST_GUARD_S", "180"))  # above timeout = 90
_EXIT_GUARD_S = 120  # each drain at exit has its own bound (the longest is 20 s)


def _real_stderr(config) -> int:
    """The stderr fd pytest's own faulthandler writes crashes to. fd 2 is pytest's capture
    file while a test runs, and an _exit throws that away: the gw3 crash had no dump."""
    from _pytest.faulthandler import fault_handler_stderr_fd_key

    return config.stash.get(fault_handler_stderr_fd_key, 2)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """Bound one test (setup, call and teardown) even when pytest-timeout cannot fire."""
    import faulthandler

    faulthandler.dump_traceback_later(_TEST_GUARD_S, exit=True, file=_real_stderr(item.config))
    try:
        yield
    finally:
        faulthandler.cancel_dump_traceback_later()


def _arm_exit_guard() -> None:
    import faulthandler
    import sys

    faulthandler.dump_traceback_later(_EXIT_GUARD_S, exit=True, file=sys.__stderr__)


def pytest_unconfigure(config) -> None:
    """Bound interpreter exit (atexit drains, Qt and interpreter teardown), not the wait
    before it: an xdist worker that finished its share idles, rightly, until the controller
    closes it. Registered last, so it runs first among the atexit handlers."""
    import atexit

    atexit.register(_arm_exit_guard)


def pytest_sessionfinish(session, exitstatus):
    """Delete the throwaway root, and do not fail the run if Windows will not let go.

    ignore_errors because a test that left a SQLite connection open holds a lock Windows
    honours, and a suite that passed must not report failure over scratch files in TEMP.
    """
    from arelis.ui.live_threads import drain_parked_threads

    drain_parked_threads()
    shutil.rmtree(_TESTS_DATA_ROOT, ignore_errors=True)


# Isolate only the Earth-zone split (and the pre-split giant). Do not apply
# to the older siblings test_earth_fetchers / _goto / _polish — they never
# used this fixture.
_EARTH_ISOLATE_SKIP = frozenset(
    {
        "test_earth_fetchers.py",
        "test_earth_goto.py",
        "test_earth_polish.py",
    }
)


def _earth_isolate_applies(filename: str) -> bool:
    if filename == "test_earth.py":
        return True
    return filename.startswith("test_earth_") and filename not in _EARTH_ISOLATE_SKIP


@pytest.fixture(autouse=True)
def _isolate_earth(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Earth zone tests must not read the developer's contacts/secrets cameras."""
    path = getattr(request.node, "path", None)
    name = Path(str(path)).name if path is not None else ""
    if not _earth_isolate_applies(name):
        yield
        return
    from tests.earth_helpers import isolate_earth

    yield from isolate_earth(monkeypatch)


def _install_qwait_for() -> None:
    """Bind Qt's predicate wait. PySide6 leaves the C++ template out.

    QTest.qWaitFor pumps events until the predicate is true or the timeout
    passes. A fixed qWait cannot see a paint the adaptive timer delayed.
    """
    from PySide6.QtCore import QElapsedTimer
    from PySide6.QtTest import QTest

    if hasattr(QTest, "qWaitFor"):
        return

    def qWaitFor(predicate, timeout: int = 5000) -> bool:
        clock = QElapsedTimer()
        clock.start()
        while not predicate():
            if clock.elapsed() >= timeout:
                return bool(predicate())
            QTest.qWait(10)
        return True

    QTest.qWaitFor = qWaitFor


@pytest.fixture(scope="session")
def qt_app():
    """One offscreen QApplication for the widget tests.

    Offscreen because these run in CI and over SSH, where there is no display
    and Qt would otherwise abort the whole process rather than fail a test.
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from arelis.ui.window_resize import configure_native_windows

    configure_native_windows()
    app = QApplication.instance() or QApplication([])
    _install_qwait_for()
    return app


@pytest.fixture(autouse=True)
def _reset_house_watch():
    """Inbound lockout and egress mute must not leak across tests."""
    from arelis.guard import reset_watch

    reset_watch()
    yield
    reset_watch()


@pytest.fixture(autouse=True)
def _fake_lan_hostname_lookup(monkeypatch: pytest.MonkeyPatch):
    """Keep every test off the real hostname resolver.

    list_lan_ipv4 looks up this machine on a daemon thread named
    arelis-lan-lookup. getaddrinfo cannot be interrupted, so a stuck call
    stays for the rest of the process. This returns at once for that lookup.
    A test that needs a hang or a timeout patches getaddrinfo itself.
    """
    import socket

    real = socket.getaddrinfo

    def fake(host, port, *args, **kwargs):
        family = args[0] if args else kwargs.get("family", 0)
        if port is None and family == socket.AF_INET:
            return []
        return real(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake)


@pytest.fixture(autouse=True)
def _reset_theme(request: pytest.FixtureRequest):
    """Paper tests mutate the live palette. Sodium is the suite default."""
    if "no_ui" in request.keywords:
        yield
        return
    from arelis.ui.theme import apply_theme

    apply_theme("sodium")
    yield
    apply_theme("sodium")


@pytest.fixture
def arelis_window(qt_app):
    """Build ArelisWindows that are taken apart when the test ends.

    Sixteen existing tests build one by hand and hide() it in a finally block,
    which is where this whole class of crash came from. New tests should ask for
    this instead.
    """
    import asyncio

    from arelis.core.bus import EventBus

    made = []

    def _make(config: dict | None = None):
        from arelis.ui.app import ArelisWindow, BusBridge

        base = {
            "ui": {"default_width": 800, "default_height": 600},
            "router": {"default_role": "fast"},
            "voice": {"enabled": False},
        }
        base.update(config or {})
        # These windows test the legacy room; the runtime fallback is filament.
        base.setdefault("ui", {}).setdefault("theme", "sodium")
        window = ArelisWindow(base, BusBridge(), asyncio.new_event_loop(), EventBus())
        made.append(window)
        return window

    yield _make

    for window in made:
        try:
            window.dispose()
            window.loop.close()
        except Exception:
            pass


QQ3D_STAND_IN = Path(__file__).parent / "fixtures" / "qq3d_stand_in"


@pytest.fixture(autouse=True)
def _avatar_choice_env_is_per_test():
    """Each test starts with the avatar engine and surface variables it found.

    engine_choice() and surface_choice() write what they read from the saved user variables
    into os.environ, so later calls in the process see the same choice. monkeypatch.delenv
    on an unset name records nothing to undo, so a test that deleted the variable and then
    let engine_choice() run left ARELIS_AVATAR_ENGINE=qq3d behind for every later test on
    that xdist worker: web-host layout tests then built the Quick surface host and failed
    or crashed depending on which worker ran them.
    """
    names = ("ARELIS_AVATAR_ENGINE", "ARELIS_AVATAR_ENGINE_SOURCE", "ARELIS_SURFACE")
    before = {n: os.environ.get(n) for n in names}
    # Quick 3D is the shipped default; the suite's host and layout tests were written
    # against the old web figure, so they keep it unless a test picks an engine itself.
    os.environ["ARELIS_AVATAR_ENGINE"] = "web"
    os.environ.pop("ARELIS_AVATAR_ENGINE_SOURCE", None)
    yield
    for n, v in before.items():
        if v is None:
            os.environ.pop(n, None)
        else:
            os.environ[n] = v


@pytest.fixture(autouse=True)
def _qq3d_stand_in_model(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Her bundled model, for the suite, is a one-cube stand-in unless a test asks for hers.

    model_source() falls back to the model committed under arelis/assets/qq3d (78 MB of
    meshes and custom materials). So any test that built a Quick 3D host without pointing
    it somewhere rendered her real model on a background thread: a layout test in Night did,
    and on the macOS runner the Metal pipeline build for her materials logged a Qt warning
    from that render thread while pytest-qt was swapping its message handler in teardown,
    and the worker segfaulted in PySide's msgHandlerCallback. A test about the real model
    says so with @pytest.mark.real_qq3d_model.
    """
    if request.node.get_closest_marker("real_qq3d_model") is None:
        from arelis.ui.persona_face import qq3d_avatar

        monkeypatch.setattr(qq3d_avatar, "BUNDLED_DIR", QQ3D_STAND_IN)
    yield


@pytest.fixture(autouse=True)
def _dispose_arelis_windows():
    """Take each window apart after the test that built it.

    Sixteen tests build an ArelisWindow and only hide() it. Hiding releases
    nothing: the application-wide event filter stays installed, nine timers keep
    running, and the single-shots the constructor schedules at 0, 40, 80 and 250ms
    are still in flight. So the suite ran with a growing pile of live windows, and
    somewhere past halfway one of those late callbacks reached a widget whose C++
    half a later drain had deleted, and the process died with an access violation
    rather than a failure.

    That is why it looked like a flake that moved: which test was executing when
    the pile got big enough depended on file order, and adding a test file moved
    it. It reproduced with all five of the heavy widget files and with no pair of
    them, which is the signature of accumulation rather than interaction.

    Autouse and cheap: for the ~800 tests that never touch Qt this is one
    ``sys.modules`` lookup.

    Before the drain, any QThread still inside ``run()`` under those widgets
    is waited out or unparented. Deleting a running QThread aborts the
    process. The pre-upgrade backup worker is parented to its prompt, a
    timeout leaves that worker running on purpose, and the macOS run died
    in this drain with Abort trap 6.
    """
    yield

    import sys

    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return

    from arelis.ui.live_threads import quiesce_widget_threads

    quiesce_widget_threads(app)

    window_cls = getattr(sys.modules.get("arelis.ui.app"), "ArelisWindow", None)

    for widget in list(app.topLevelWidgets()):
        try:
            if window_cls is not None and isinstance(widget, window_cls):
                widget.dispose()
                continue
            # Chat panels, orbit faces and camera docks are built bare by other
            # tests, and they run timers too — the caret blink, the shimmer, the
            # orbit animation. A widget nobody owns is a widget nobody stops.
            for timer in widget.findChildren(QTimer):
                timer.stop()
            widget.hide()
            widget.deleteLater()
        except Exception:
            # A test that already tore its own window down is not worth failing
            # here, and the drain below still runs.
            pass

    # deleteLater only queues. Without draining it the objects survive until the
    # next event loop that happens to run, which is how a stale delete ended up
    # inside an unrelated test's processEvents().
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
