"""Audit hook, path/network/process guards, and thread tracking for python_cell_runner."""

from __future__ import annotations

import _thread
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

if TYPE_CHECKING:
    from arelis.tools import python_cell_runner_policy as _policy
elif __package__:
    from arelis.tools import python_cell_runner_policy as _policy
else:
    import python_cell_runner_policy as _policy

_OS_LAUNCH_NAMES = (
    "fork",
    "forkpty",
    "posix_spawn",
    "posix_spawnp",
    "execl",
    "execle",
    "execlp",
    "execlpe",
    "execv",
    "execve",
    "execvp",
    "execvpe",
    "spawnl",
    "spawnle",
    "spawnlp",
    "spawnlpe",
    "spawnv",
    "spawnve",
    "spawnvp",
    "spawnvpe",
    "startfile",
)


def _refuse_process(*_args: Any, **_kwargs: Any) -> NoReturn:
    raise _policy._CellBlocked("starting a process is not allowed in this cell.")


def _replace_functions(targets: dict[int, Any]) -> None:
    """Point every module alias at the replacement. vars(module) sees it."""
    if not targets:
        return
    for module in list(sys.modules.values()):
        mapping = getattr(module, "__dict__", None)
        if not isinstance(mapping, dict):
            continue
        for name, value in list(mapping.items()):
            repl = targets.get(id(value))
            if repl is None:
                continue
            try:
                mapping[name] = repl
            except Exception:
                # A frozen or extension module dict cannot be patched.
                # The os and _posixsubprocess entries are the ones the
                # cell reaches through sys.modules.
                pass


def _stub_process_launchers() -> None:
    """Refuse process launch. fork_exec never looks like Popen.

    The optional matplotlib import has already finished, so it is not the
    one spawn this cell allows. After this, every alias of these functions
    raises.
    """
    found: dict[int, Any] = {}

    def take(fn: Any) -> None:
        if callable(fn):
            found[id(fn)] = _refuse_process

    for name in _OS_LAUNCH_NAMES:
        take(getattr(os, name, None))
    import subprocess

    take(getattr(subprocess, "Popen", None))
    for mod_name in ("posix", "nt", "_posixsubprocess", "_winapi"):
        module = sys.modules.get(mod_name)
        if module is None:
            continue
        if mod_name == "_posixsubprocess":
            take(getattr(module, "fork_exec", None))
        elif mod_name == "_winapi":
            for attr in dir(module):
                if attr.startswith("CreateProcess"):
                    take(getattr(module, attr, None))
        else:
            for name in _OS_LAUNCH_NAMES:
                take(getattr(module, name, None))
    _replace_functions(found)


_WRITE_ROOTS: list[Path] = []
_READ_ROOTS: list[Path] = []
_IN_WRITE_HOOK = False
_NULL_DEVICES = frozenset({os.path.normcase(os.devnull), "nul"})
# Event name to (path argument positions, what the refusal calls the write).
_WRITE_EVENTS: dict[str, tuple[tuple[int, ...], str]] = {
    "os.remove": ((0,), "delete"),
    "os.rmdir": ((0,), "delete"),
    "shutil.rmtree": ((0,), "delete"),
    "os.rename": ((0, 1), "move"),
    "os.replace": ((0, 1), "move"),
    "os.link": ((0, 1), "write"),
    "os.symlink": ((1,), "write"),
    "os.mkdir": ((0,), "write"),
    "os.makedirs": ((0,), "write"),
    "os.chmod": ((0,), "write"),
    "os.chown": ((0,), "write"),
    "os.utime": ((0,), "write"),
    "os.truncate": ((0,), "write"),
}
_DIR_FD_ARG = {"os.remove": 1, "os.rmdir": 1, "os.mkdir": 2, "os.rename": 2, "os.replace": 2}

_WRITE_REFUSAL = (
    "This cell cannot change a file outside its work folder or a results "
    "folder. Call run_script with the same code so the file card can ask "
    "first. Nothing was changed there."
)
_READ_REFUSAL = (
    "This cell cannot read a file outside its work folder, a workspace "
    "folder, or a results folder. Call run_script with the same code so "
    "the file card can ask first, or use external_read for a file the "
    "user named."
)


def _is_write_open(mode: Any, flags: Any) -> bool:
    if isinstance(mode, bytes):
        mode = os.fsdecode(mode)
    text = "" if mode is None else str(mode)
    if any(ch in text for ch in "wax+"):
        return True
    try:
        flag = int(flags or 0)
    except (TypeError, ValueError):
        flag = 0
    bits = (
        os.O_WRONLY
        | os.O_RDWR
        | os.O_CREAT
        | getattr(os, "O_APPEND", 0)
        | getattr(os, "O_TRUNC", 0)
    )
    return bool(flag & bits)


def _as_text(raw: Any) -> str | None:
    if isinstance(raw, int) or raw is None:
        return None
    if isinstance(raw, bytes):
        raw = os.fsdecode(raw)
    text = os.fspath(raw) if isinstance(raw, os.PathLike) else str(raw)
    return text or None


def _fd_folder(fd: Any) -> str | None:
    if not isinstance(fd, int) or fd < 0:
        return None
    try:
        return os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        pass
    try:
        import fcntl

        raw = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)  # type: ignore[attr-defined]
        return os.fsdecode(raw.split(b"\0", 1)[0])
    except (AttributeError, OSError, ImportError):
        return None


def _inside_root(text: str, root: Path) -> bool:
    try:
        target = Path(os.path.realpath(os.path.join(os.getcwd(), text)))
        base = Path(os.path.realpath(str(root)))
        Path(os.path.normcase(str(target))).relative_to(
            Path(os.path.normcase(str(base)))
        )
    except (OSError, ValueError):
        return False
    return True


def _writable_path(text: str) -> bool:
    if os.path.normcase(text) in _NULL_DEVICES:
        return True
    for root in _WRITE_ROOTS:
        if _inside_root(text, root):
            return True
    return False


def _readable_path(text: str) -> bool:
    if os.path.normcase(text) in _NULL_DEVICES:
        return True
    for root in _READ_ROOTS:
        if _inside_root(text, root):
            return True
    return False


def _check_write(op: str, raw: Any, folder: str | None = None) -> None:
    text = _as_text(raw)
    if text is None:
        return
    if folder is not None and not os.path.isabs(text):
        text = os.path.join(folder, text)
    if _writable_path(text):
        if op == "write":
            try:
                target = Path(os.path.realpath(os.path.join(os.getcwd(), text)))
                if not target.parent.exists() and _writable_path(str(target.parent)):
                    os.makedirs(target.parent, exist_ok=True)
            except OSError:
                pass
        return
    raise _policy._CellBlocked(_WRITE_REFUSAL)


def _check_read(raw: Any) -> None:
    text = _as_text(raw)
    if text is None:
        return
    if _readable_path(text):
        return
    raise _policy._CellBlocked(_READ_REFUSAL)


_PROCESS_EVENTS = frozenset(
    {
        "subprocess.Popen",
        "os.system",
        "os.exec",
        "os.spawn",
        "os.posix_spawn",
        "os.startfile",
        "os.fork",
        "os.forkpty",
        "_winapi.CreateProcess",
    }
)
_NET_ADDRESS_EVENTS = frozenset({"socket.connect", "socket.sendto", "socket.bind"})
_NET_NAME_EVENTS = frozenset(
    {
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyname_ex",
        "socket.gethostbyaddr",
    }
)
# Loopback stays allowed; some libraries open a local socket. Bind treats
# "", 0.0.0.0 and :: as not local (listening on every interface).
_LOCAL_NAMES = frozenset({"", "localhost", "127.0.0.1", "::1", "0:0:0:0:0:0:0:1"})
_BIND_ALL = frozenset({"", "0.0.0.0", "::"})
_PROCESS_REFUSAL = "starting a process is not allowed in this cell."
_NETWORK_REFUSAL = "the network is not allowed in this cell."
_CTYPES_REFUSAL = "ctypes is not allowed in this cell."


# Threads started by the cell, not the runner thread that executes it.
_CELL_MAIN_THREAD = 0
_CELL_THREADS: set[int] = set()
_CELL_THREAD_LOCK = threading.Lock()
_CELL_THREAD_HOOKED = False


def _register_cell_thread(ident: int) -> None:
    with _CELL_THREAD_LOCK:
        _CELL_THREADS.add(ident)


def _on_cell_started_thread() -> bool:
    ident = threading.get_ident()
    with _CELL_THREAD_LOCK:
        return ident != _CELL_MAIN_THREAD and ident in _CELL_THREADS


def _parent_starts_cell_thread() -> bool:
    if _audit_cell_on_stack():
        return True
    ident = threading.get_ident()
    with _CELL_THREAD_LOCK:
        return ident in _CELL_THREADS or ident == _CELL_MAIN_THREAD


def _install_cell_thread_tracking() -> None:
    """Record threads the cell starts, including descendants.

    A Thread target has no <python> frame when the target is a library
    function such as import_module. The hook still has to treat that
    thread as the cell. threading keeps its own copy of the low level
    start function, under a name that differs by Python version, so
    Thread.start is tagged directly: the new thread registers itself
    before its run() starts.
    """
    global _CELL_MAIN_THREAD, _CELL_THREAD_HOOKED
    _CELL_MAIN_THREAD = threading.get_ident()
    with _CELL_THREAD_LOCK:
        _CELL_THREADS.clear()
        _CELL_THREADS.add(_CELL_MAIN_THREAD)
    if _CELL_THREAD_HOOKED:
        return
    _CELL_THREAD_HOOKED = True
    orig_new = _thread.start_new_thread
    orig_joinable = getattr(_thread, "start_joinable_thread", None)

    def _wrap_target(function: Any, from_cell: bool) -> Any:
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if from_cell:
                _register_cell_thread(threading.get_ident())
            return function(*args, **kwargs)

        return wrapped

    def start_new_thread(function: Any, args: Any, kwargs: Any = None) -> int:
        from_cell = _parent_starts_cell_thread()
        if kwargs is None:
            kwargs = {}
        return orig_new(_wrap_target(function, from_cell), args, kwargs)

    _thread.start_new_thread = start_new_thread  # type: ignore[method-assign]
    if orig_joinable is not None:

        def start_joinable_thread(
            function: Any, handle: Any = None, daemon: bool = True
        ) -> Any:
            from_cell = _parent_starts_cell_thread()
            return orig_joinable(_wrap_target(function, from_cell), handle, daemon)

        _thread.start_joinable_thread = start_joinable_thread  # type: ignore[method-assign]

    orig_start = threading.Thread.start

    def start(self: threading.Thread) -> None:
        if _parent_starts_cell_thread():
            run = self.run

            def run_as_cell() -> None:
                _register_cell_thread(threading.get_ident())
                run()

            self.run = run_as_cell  # type: ignore[method-assign]
        orig_start(self)

    threading.Thread.start = start  # type: ignore[method-assign]


# Private native modules that hand out a live socket, TLS, a native
# library loader, or process launch. They are dropped from sys.modules
# before the cell runs, so sys.modules[...] cannot return the copy a
# library loaded. A new load of any native module the cell asks for is
# refused below.
_PRIVATE_NATIVE_MODULES = frozenset(
    {
        "_socket",
        "_ssl",
        "_ctypes",
        "_posixsubprocess",
        "_winapi",
        "_overlapped",
        "_multiprocessing",
        "select",
    }
)


def _guard_native_loader(create: Any) -> Any:
    def guarded(spec: Any, *args: Any) -> Any:
        name = str(getattr(spec, "name", "") or "")
        root = name.split(".", 1)[0]
        if (
            root
            and root not in _policy._allowed_imports()
            and _audit_from_cell(loading_module=name)
        ):
            _policy._import_refusal(root)
        return create(spec, *args)

    return guarded


def _install_native_import_guard() -> None:
    """Refuse builtin and extension module loads the cell starts.

    import_module of a builtin such as _socket fires no import audit
    event, so the audit hook never sees it. Every builtin or extension
    load still goes through _imp, whichever route asked for it.
    Libraries loading their own native parts are allowed, as for
    the import event.
    """
    import _imp

    for attr in ("create_builtin", "create_dynamic"):
        create = getattr(_imp, attr, None)
        if create is not None:
            setattr(_imp, attr, _guard_native_loader(create))


def _drop_private_native_modules() -> None:
    for name in _PRIVATE_NATIVE_MODULES:
        sys.modules.pop(name, None)


def _norm_frame_name(filename: str) -> str:
    return filename.replace("\\", "/")


def _is_infra_frame(filename: str) -> bool:
    return (
        _policy.is_runner_file(filename)
        or filename.startswith("<frozen")
        or filename.startswith("<built-in")
        or "importlib" in filename
    )


def _is_loading_module_frame(filename: str, module_name: str) -> bool:
    """True when this frame is the module being imported, not its importer."""
    text = _norm_frame_name(filename)
    rel = module_name.replace(".", "/")
    if not rel or not text:
        return False
    for ext in (".py", ".pyc", ".pyo", ".so", ".pyd", ".dylib"):
        if text.endswith(ext):
            stem = text[: -len(ext)]
            break
    else:
        stem = text
    leaf = stem.rsplit("/", 1)[-1]
    if "." in leaf:
        directory, leaf = stem.rsplit("/", 1) if "/" in stem else ("", stem)
        leaf = leaf.split(".", 1)[0]
        stem = f"{directory}/{leaf}" if directory else leaf
    return (
        stem.endswith("/" + rel)
        or stem.endswith("/" + rel + "/__init__")
        or stem == rel
        or stem == rel + "/__init__"
    )


def _is_ctypes_frame(filename: str) -> bool:
    text = _norm_frame_name(filename)
    leaf = text.rsplit("/", 1)[-1]
    if (
        "/ctypes/" in text
        or text.endswith("/ctypes.py")
        or text.endswith("/ctypes.pyc")
    ):
        return True
    if leaf.startswith("ctypes.") or leaf.startswith("_ctypes"):
        return True
    return text.startswith("<frozen ctypes") or text.startswith("<frozen _ctypes")


# Stdlib names on the allowlist are not "libraries importing a
# dependency". functools or json can appear on an import_module stack
# without meaning the cell did not start the import.
_STDLIB_IMPORTS = frozenset(
    {
        "math",
        "cmath",
        "statistics",
        "fractions",
        "decimal",
        "itertools",
        "functools",
        "collections",
        "operator",
        "copy",
        "json",
        "re",
        "datetime",
        "csv",
    }
)


def _frame_is_allowed_library(filename: str) -> bool:
    if not filename or filename.startswith("<"):
        return False
    allowed = _policy._allowed_imports() - _STDLIB_IMPORTS
    for part in _norm_frame_name(filename).split("/"):
        stem = part
        if stem.endswith(".py"):
            stem = stem[:-3]
        elif "." in stem:
            stem = stem.split(".", 1)[0]
        if stem in allowed:
            return True
    return False


def _audit_from_cell(
    *, loading_module: str | None = None, skip_ctypes: bool = False
) -> bool:
    """True when the audited call was initiated by the user cell.

    Allowed libraries import os, sys, socket, subprocess, and ctypes for
    their own use. The hook must not refuse those. A call compiled as
    <python> is the cell. The module being loaded is not the importer:
    import_module('socket') would otherwise look like socket.py itself
    made the import. A thread the cell started is also the cell, even
    when the target is a library function and <python> is not on that
    thread's stack.
    """
    frame = sys._getframe()
    while frame is not None:
        name = frame.f_code.co_filename
        if (
            _is_infra_frame(name)
            or (
                loading_module is not None
                and _is_loading_module_frame(name, loading_module)
            )
            or (skip_ctypes and _is_ctypes_frame(name))
        ):
            frame = frame.f_back
            continue
        if name == "<python>":
            return True
        if _frame_is_allowed_library(name):
            return False
        frame = frame.f_back
    return _on_cell_started_thread()


def _audit_cell_on_stack() -> bool:
    """True when the user cell is anywhere on the stack.

    load_workbook opens the file from zipfile, so the first frame is a
    library. The cell is still on the stack. Import-time reads before
    the cell starts are not.
    """
    frame = sys._getframe()
    while frame is not None:
        if frame.f_code.co_filename == "<python>":
            return True
        frame = frame.f_back
    return False


def _local_host(host: Any) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    text = str(host).strip().lower()
    return text in _LOCAL_NAMES or text.startswith("127.")


def _check_address(address: Any, *, bind: bool = False) -> None:
    if isinstance(address, (str, bytes)):
        return  # AF_UNIX path: a local socket file, not the network.
    host = address[0] if isinstance(address, tuple) and address else None
    if bind:
        raw = host
        if isinstance(raw, bytes):
            raw = raw.decode("ascii", "replace")
        text = "" if raw is None else str(raw).strip().lower()
        if text in _BIND_ALL:
            raise _policy._CellBlocked(_NETWORK_REFUSAL)
    if _local_host(host):
        return
    raise _policy._CellBlocked(_NETWORK_REFUSAL)


def _write_audit(event: str, args: tuple[Any, ...]) -> None:
    global _IN_WRITE_HOOK
    if _IN_WRITE_HOOK:
        return
    _IN_WRITE_HOOK = True
    try:
        _write_audit_inner(event, args)
    finally:
        _IN_WRITE_HOOK = False


def _write_audit_inner(event: str, args: tuple[Any, ...]) -> None:
    if event == "open":
        mode = args[1] if len(args) > 1 else ""
        flags = args[2] if len(args) > 2 else 0
        if args and _is_write_open(mode, flags):
            _check_write("write", args[0])
            return
        if args and _audit_cell_on_stack():
            _check_read(args[0])
        return
    if event in _PROCESS_EVENTS:
        raise _policy._CellBlocked(_PROCESS_REFUSAL)
    if event == "sys.addaudithook":
        raise _policy._CellBlocked("changing the audit hook is not allowed in this cell.")
    if event.startswith("ctypes.") and _audit_from_cell(skip_ctypes=True):
        raise _policy._CellBlocked(_CTYPES_REFUSAL)
    if event == "import":
        name = str(args[0] or "") if args else ""
        root = name.split(".", 1)[0]
        if (
            root
            and _audit_from_cell(loading_module=name)
            and root not in _policy._allowed_imports()
        ):
            _policy._import_refusal(root)
        return
    if event in _NET_ADDRESS_EVENTS and len(args) >= 2:
        _check_address(args[1], bind=(event == "socket.bind"))
        return
    if event in _NET_NAME_EVENTS and args and not _local_host(args[0]):
        raise _policy._CellBlocked(_NETWORK_REFUSAL)
    spec = _WRITE_EVENTS.get(event)
    if spec is None:
        return
    positions, op = spec
    fd_at = _DIR_FD_ARG.get(event)
    folder = _fd_folder(args[fd_at]) if fd_at is not None and len(args) > fd_at else None
    for index in positions:
        if index < len(args):
            _check_write(op, args[index], folder)


def _system_read_roots() -> list[Path]:
    """Interpreter, stdlib, site-packages, temp, cache, and system data dirs."""
    found: list[Path] = []

    def add(raw: Any) -> None:
        text = str(raw or "").strip()
        if not text:
            return
        try:
            found.append(Path(os.path.abspath(text)))
        except OSError:
            return

    for raw in (
        sys.prefix,
        sys.exec_prefix,
        getattr(sys, "base_prefix", None),
        getattr(sys, "base_exec_prefix", None),
    ):
        add(raw)
    try:
        import sysconfig

        for key in ("stdlib", "platstdlib", "purelib", "platlib"):
            add(sysconfig.get_path(key))
    except Exception:
        # sysconfig is missing or broken; prefix and sys.path still cover us.
        pass
    for entry in sys.path:
        if entry:
            add(entry)
    add(tempfile.gettempdir())
    cache_root = _policy.get_cache_root()
    if cache_root is not None:
        add(cache_root)
    if sys.platform == "win32":
        for key in ("SystemRoot", "WINDIR"):
            base = os.environ.get(key)
            if not base:
                continue
            win_root = Path(base)
            for sub in (
                "System32",
                "SysWOW64",
                "Fonts",
                "WinSxS",
                "Globalization",
                "SystemResources",
            ):
                candidate = win_root / sub
                if candidate.exists():
                    add(candidate)
    else:
        for raw in (
            "/usr/lib",
            "/usr/lib64",
            "/lib",
            "/lib64",
            "/usr/local/lib",
            "/usr/share",
            "/System",
            "/Library/Frameworks",
            "/etc",
            "/dev",
        ):
            add(raw)
    return found


def _install_write_guard(payload: dict[str, Any]) -> None:
    """Refuse outside writes and reads, process launch, network, ctypes, and imports.

    The hook cannot be removed. A later addaudithook call is refused. Imports
    that allowed libraries make for their own use still run; the same import
    from the cell does not. A read of a user file is refused when the cell
    is on the stack, so load_workbook of an outside path cannot return it.
    Library files, the work folder, workspace roots, and results stay readable.
    """
    roots: list[Path] = []
    work = str(payload.get("work") or "").strip()
    if work:
        try:
            roots.append(Path(os.path.abspath(work)))
        except OSError:
            pass
    if not roots:
        try:
            roots.append(Path(os.getcwd()))
        except OSError:
            pass
    cache_root = _policy.get_cache_root()
    if cache_root is not None:
        roots.append(cache_root)
    read_roots: list[Path] = list(roots)
    for entry in payload.get("roots") or []:
        if not isinstance(entry, dict):
            continue
        raw = str(entry.get("path") or "").strip()
        if not raw:
            continue
        try:
            base = Path(os.path.abspath(raw))
        except OSError:
            continue
        read_roots.append(base)
        if entry.get("write"):
            roots.append(base / "results")
            read_roots.append(base / "results")
    read_roots.extend(_system_read_roots())
    _WRITE_ROOTS.clear()
    _WRITE_ROOTS.extend(roots)
    _READ_ROOTS.clear()
    _READ_ROOTS.extend(read_roots)
    _install_cell_thread_tracking()
    _install_native_import_guard()
    sys.addaudithook(_write_audit)
