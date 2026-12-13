"""Regression tests for Arelis 0.3.5 manual-pass fixes."""

from __future__ import annotations

from pathlib import Path

import pytest

from arelis.core.agent_loop import AgentLoop
from arelis.core.bus import EventBus
from arelis.core.failure_copy import (
    _DATA_FOLLOWUP,
    answer_is_raw_tool_line,
    chat_followup_from_tool,
)
from arelis.core.memory import SessionMemory
from arelis.memory import MemoryStore
from arelis.tools.base import ToolRegistry
from arelis.tools.python_exec import PythonTool
from arelis.ui.panels.thinking import internal_status
from arelis.workspace import RootEntry, WorkspaceRoots
from tests.hardening_helpers import _config, _deny


class _EndlessThinkRouter:
    default_role = "fast"
    active_model = "mock"
    active_role = "fast"
    models = {"fast": "mock", "research": "mock", "code": "mock"}

    def model_for(self, role=None):
        del role
        return "mock"

    async def stream(self, role, messages, **kwargs):
        del role, messages, kwargs
        for _ in range(200):
            yield ("thinking", "x" * 100)
        yield ("token", "never reached")


@pytest.mark.asyncio
async def test_think_cap_breaks_runaway_thinking_stream() -> None:
    cfg = _config()
    cfg["agent"]["max_think_chars"] = 500
    loop = AgentLoop(
        EventBus(),
        _EndlessThinkRouter(),  # type: ignore[arg-type]
        ToolRegistry(),
        SessionMemory(),
        "persona",
        cfg,
        request_confirm=_deny,
        is_cancelled=lambda: False,
    )
    raw, calls, published = await loop._stream_round(
        "fast",
        [{"role": "user", "content": "hi"}],
        None,
        round_n=1,
    )
    assert raw == ""
    assert calls == []
    assert published == ""
    assert 500 <= len(loop._round_reasoning) < 2000
    assert loop._think_off_next is True


def test_recall_session_dump_rejected_by_raw_tool_guard() -> None:
    dump = (
        "Session 1f8930a43cff40f5be113e12172a15f1 - Make a new Excel workbook.\n"
        "(showing 1 of 1 messages; offset=0, limit=40)\n"
        "[7 December 2026] user: Make a new Excel workbook."
    )
    assert answer_is_raw_tool_line("recall", dump, dump) is True
    assert chat_followup_from_tool("recall", dump) == _DATA_FOLLOWUP


@pytest.mark.asyncio
async def test_python_tool_honors_live_external_read_readonly(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "notes.txt"
    outside_file.write_text("2.4 arcsec", encoding="utf-8")

    ws = WorkspaceRoots([RootEntry(name="proj", path=proj)])
    tool = PythonTool(ws)

    # Before grant: outside read must be refused.
    before = await tool.run(code=f"print(open(r'{outside_file}').read())")
    assert before.ok is False

    # After external_read grant: read succeeds, write still refused.
    assert ws.grant_external_read(outside_file) is not None
    after_read = await tool.run(code=f"print(open(r'{outside_file}').read())")
    assert after_read.ok is True
    assert "2.4 arcsec" in after_read.output

    after_write = await tool.run(
        code=f"open(r'{outside_file}', 'a').write('nope')"
    )
    assert after_write.ok is False
    assert outside_file.read_text(encoding="utf-8") == "2.4 arcsec"


def test_thinking_filters_receipts_and_plain_round_lines() -> None:
    assert internal_status("receipt action=memory.remember ok=True ids=id=5 kind=episode")
    assert internal_status("plain answer round; asking again")
    assert internal_status("empty after tool; answering from result")
    assert internal_status("empty after think; asking for a write-up")
    assert not internal_status("checking the weather")


def test_memory_finder_scope_merges_into_finder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "arelis.profile.load_standing_profile",
        lambda path=None: {"name": "Christopher", "prefer_called": "Chris"},
    )
    store = MemoryStore(tmp_path / "memory.db")
    try:
        id1 = store.add_fact(
            "Christopher's finder scope is a 9x50 right-angle finder.",
            source="explicit",
            status="active",
        )
        id2 = store.add_fact(
            "Christopher's finder is a 9x50 right angle finder.",
            source="explicit",
            status="active",
        )
        id3 = store.add_fact(
            "my sister's finder is an 8x50 straight-through finder.",
            source="explicit",
            status="active",
        )
        assert id1 is not None
        assert id2 == id1
        assert id3 is not None and id3 != id1
        assert len(store.list_facts(status="active")) == 2
    finally:
        store.close()


def test_settings_dialog_live_models_and_window_scroll(qt_app) -> None:
    from PySide6.QtWidgets import QScrollArea

    from arelis.config import load_config
    from arelis.ui.settings_dialog import SettingsDialog

    cfg = load_config()
    dlg = SettingsDialog(cfg, list_models=lambda: ["Qwen3.6-35B-A3B"])
    try:
        assert "not reachable" not in dlg._models_note.text().lower()
        assert hasattr(dlg, "window_scroll")
        assert isinstance(dlg.window_scroll, QScrollArea)
    finally:
        dlg.close()


def test_filament_attach_bar_and_role_width_and_chat_acts(arelis_window, qt_app) -> None:
    from arelis.ui.panels.chat import _acts_html
    from arelis.ui.settings_host import apply_window_theme

    window = arelis_window(
        {
            "ui": {"default_width": 1200, "default_height": 800, "theme": "filament"},
            "router": {"default_role": "fast"},
            "voice": {"enabled": True},
        }
    )
    window.conversation.set_voice_available(True)
    window.show()
    apply_window_theme(window, "filament", persist=False)
    qt_app.processEvents()
    window._filament_set_chat_open(True)
    window._filament_chat_tile.resize(1100, 500)
    window._filament_chat_tile.show()
    for _ in range(3):
        qt_app.processEvents()

    conv = window.conversation
    assert conv.role.currentText() == "fast"
    assert conv.role.height() == 34
    fast_w = conv.role.width()
    assert 60 <= fast_w <= 80
    assert conv.input.height() == 34
    assert "message Arelis" in conv.input.placeholderText()

    def _cy(w) -> float:
        g = w.geometry()
        return g.y() + g.height() / 2.0

    # Empty open composer: all visible controls share the exact same vertical centerline.
    empty_ctrls = [conv.role, conv.input, conv.attach_btn, conv.mic_btn, conv.conversation_btn, conv.send_btn]
    for w in empty_ctrls[1:]:
        assert abs(_cy(w) - _cy(conv.role)) <= 1.0
    caret_cy = conv.input.y() + conv.input.viewport().y() + conv.input.cursorRect().center().y()
    assert abs(caret_cy - _cy(conv.role)) <= 3.0

    # Multi-line draft grows input, shows clear_btn, and keeps every control centered together.
    conv.input.setPlainText("line 1\nline 2\nline 3\nline 4\nline 5")
    for _ in range(3):
        qt_app.processEvents()
    assert conv.input.height() > 80
    assert conv.clear_btn.isVisible() is True
    for w in (*empty_ctrls, conv.clear_btn):
        assert abs(_cy(w) - _cy(conv.role)) <= 1.0

    # Clearing resets to single-line height and hides clear_btn.
    conv.input.setPlainText("")
    for _ in range(3):
        qt_app.processEvents()
    assert conv.input.height() == 34
    assert conv.clear_btn.isVisible() is False

    # Role selector widens for "research" and shrinks back for "fast".
    conv.role.setCurrentText("research")
    qt_app.processEvents()
    assert conv.role.width() > fast_w
    conv.role.setCurrentText("fast")
    qt_app.processEvents()
    assert conv.role.width() == fast_w

    conv.attach_bar.add_many(
        [{"id": "att1", "name": "shot.png", "path": "shot.png", "kind": "image"}]
    )
    qt_app.processEvents()
    assert conv.attach_bar.parent() is window._filament_chat_tile.body
    assert conv.attach_bar.isVisible() is True

    # Chat acts render inside a table and strip cleanly without partial slicing.
    assert "<table" in _acts_html()
    window.chat.add_user("hi")
    window.chat.finish_assistant("Stopped.")
    qt_app.processEvents()
    plain = window.chat.view.toPlainText()
    assert "copy" in plain
    assert "export conversation" in plain
    window.chat._strip_last_acts()
    after = window.chat.view.toPlainText()
    assert "copy" not in after
    assert "export conversation" not in after



@pytest.mark.asyncio
async def test_sdcpp_progress_offthread_and_watchdog_refresh(
    tmp_path: Path, monkeypatch, qt_app
) -> None:
    import hashlib
    import io
    import threading
    import time
    import zipfile

    import httpx

    from arelis.core.events import Event, EventType
    from arelis.tools import image as image_mod
    from arelis.tools import sdcpp
    from arelis.tools.sdcpp import FileSpec
    from arelis.ui.turn_watchdog import arm_hung_turn, note_turn_progress
    from arelis.workspace import WorkspaceRoots

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("sd-cli.exe", b"mz")
    zip_bytes = buf.getvalue()
    sha = hashlib.sha256(zip_bytes).hexdigest()
    spec = FileSpec(
        key="bin",
        filename="sd.zip",
        url="https://example.invalid/sd.zip",
        sha256=sha,
        nbytes=len(zip_bytes),
        license="MIT",
        kind="zip",
    )
    monkeypatch.setenv("ARELIS_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setattr(sdcpp, "FILES", (spec,))

    class _Resp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self, _n: int):
            yield zip_bytes[:6]
            yield zip_bytes[6:]

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    class _Client:
        def __init__(self, *_a, **_kw) -> None:
            pass

        def stream(self, *_a, **_kw):
            return _Resp()

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(httpx, "Client", _Client)
    notes: list[str] = []
    paths = sdcpp.ensure_files(progress=notes.append)
    assert paths["binary"].is_file()
    assert any("Downloading picture files (1/1: sd.zip)" in n for n in notes)
    assert any("Verifying sd.zip" in n for n in notes)

    # _run_sdcpp must invoke ensure_files on a worker thread, not the loop thread.
    loop_tid = threading.get_ident()
    seen_tids: list[int] = []

    def _fake_ensure(config=None, *, cancelled=None, progress=None):
        seen_tids.append(threading.get_ident())
        if callable(progress):
            progress("Downloading picture files (1/1: test)…")
        raise sdcpp.ModelError("stop-here")

    monkeypatch.setattr(image_mod, "ensure_files", _fake_ensure)
    tool = image_mod.ImageTool(
        "",
        str(tmp_path / "out"),
        backend="sdcpp",
        workspace=WorkspaceRoots.from_paths([str(tmp_path)]),
        config={"tools": {"image": {"backend": "sdcpp"}}},
    )
    monkeypatch.setattr(tool, "_sdcpp_supported", lambda: True)
    res = await tool._run_sdcpp(
        {},
        prompt="test",
        negative="",
        seed=1,
        steps=4,
        cfg=1.0,
        style="",
        n=1,
        upscale=False,
        remove_bg=False,
    )
    assert not res.ok
    assert seen_tids and seen_tids[0] != loop_tid

    # Watchdog refreshes _hung_started on STATUS with image_progress=True.
    from PySide6.QtWidgets import QWidget

    win = QWidget()
    win._turn_busy = True
    win._hung_closing = False
    win._on_hung_turn = lambda: None
    win.config = {"ui": {"hung_turn_s": 60, "hung_first_token_s": 120, "hung_turn_cap_s": 600}}
    arm_hung_turn(win)
    win._hung_started = time.monotonic() - 500.0
    before = win._hung_started
    note_turn_progress(
        win,
        Event(EventType.STATUS, {"message": "Downloading…", "image_progress": True}),
    )
    assert win._hung_started > before + 400.0
    win.close()


def test_chat_no_blink_caret_thinking_scroll_expand_and_file_card(qt_app) -> None:
    from arelis.ui.panels.chat import ChatPanel

    panel = ChatPanel()
    panel.resize(480, 260)
    panel.show()
    panel.set_expand_thinking_default(True)

    panel.add_user("hello")
    panel.mark_turn(True)
    panel.add_thought_line("✦ using diagram…")
    panel.add_thought_line("✦ using diagram…")
    assert panel._live_thought() is not None
    assert panel._live_thought().open is True
    assert panel._live_thought().lines == ["✦ using diagram…"]

    # Fill thinking so scrollbar overflows, scroll up near top, and verify repaint preserves scroll.
    panel.extend_thought("\n".join(f"thought line {i}" for i in range(60)))
    panel._flush_thought_paint()
    qt_app.processEvents()
    bar = panel.view.verticalScrollBar()
    assert bar.maximum() > 20
    bar.setValue(0)
    qt_app.processEvents()
    assert bar.value() == 0

    panel.extend_thought("\nthought line 60")
    panel._flush_thought_paint()
    qt_app.processEvents()
    assert bar.value() == 0

    panel.begin_assistant()
    qt_app.processEvents()
    assert panel._caret_timer.isActive() is False
    assert "▍" not in panel.view.toPlainText()

    card = panel._file_card_html("moons_chart-2", "C:/tmp/moons_chart-2.png")
    assert "moons_chart-2</div><div><a" in card
    assert panel.toggle_thought(panel._thoughts[-1].id) is None
    assert panel._expand_thinking_default is False
    panel.close()


def test_image_ready_renders_inline_chart_and_file_card(tmp_path: Path, arelis_window, qt_app) -> None:
    from PySide6.QtGui import QImage

    from arelis.core.events import Event, EventType
    from arelis.ui.event_host import dispatch_event

    img_path = tmp_path / "diagram.png"
    img = QImage(16, 16, QImage.Format.Format_ARGB32)
    img.fill(0xFF336699)
    assert img.save(str(img_path))

    win = arelis_window()
    dispatch_event(win, Event(EventType.IMAGE_READY, {"path": str(img_path)}))
    qt_app.processEvents()
    html = win.chat.view.toHtml()
    assert "arelis-chart://" in html
    assert "show in folder" in win.chat.view.toPlainText()


@pytest.mark.asyncio
async def test_image_edit_single_width_preserves_aspect_ratio(tmp_path: Path, monkeypatch) -> None:
    from PIL import Image

    from arelis.tools.image_edit import ImageEditTool
    from arelis.workspace import WorkspaceRoots

    root = tmp_path / "proj"
    root.mkdir()
    src = root / "sample-plot.png"
    Image.new("RGB", (640, 360), (20, 40, 80)).save(src)
    data = tmp_path / "appdata"
    data.mkdir()
    monkeypatch.setenv("ARELIS_DATA_DIR", str(data))

    tool = ImageEditTool(
        WorkspaceRoots.from_config({"workspace": {"roots": [{"name": "proj", "path": str(root)}]}})
    )
    res = await tool.run(path="proj:sample-plot.png", width=256, format="jpg")
    assert res.ok, res.output
    out_path = Path(str(res.data["abs_path"]))
    assert out_path.suffix == ".jpg"
    with Image.open(out_path) as out_img:
        assert out_img.size == (256, 144)


@pytest.mark.asyncio
async def test_catalog_arxiv_retries_transient_503() -> None:
    import httpx

    from arelis.tools.catalog import CatalogTool

    calls = 0

    class _MockTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(503, request=request, text="Service Unavailable")
            atom = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<feed xmlns="http://www.w3.org/2005/Atom">'
                "<entry><id>http://arxiv.org/abs/2501.00001v1</id>"
                "<title>Fast Radio Bursts Study</title>"
                "<published>2025-01-01T00:00:00Z</published>"
                "<summary>We study FRBs.</summary>"
                "<author><name>A. Author</name></author></entry></feed>"
            )
            return httpx.Response(200, request=request, text=atom)

    async with httpx.AsyncClient(transport=_MockTransport()) as client:
        tool = CatalogTool(client=client)
        res = await tool.run(action="arxiv", query="fast radio bursts")
    assert res.ok, res.output
    assert calls == 2
    assert "Fast Radio Bursts Study" in res.output


@pytest.mark.asyncio
async def test_python_cell_charts_attr_mkdir_and_run_script_hint(tmp_path: Path, monkeypatch) -> None:
    from arelis.core.cell_work import begin_cell_work
    from arelis.tools.python_exec import PythonTool
    from arelis.workspace import WorkspaceRoots

    data = tmp_path / "appdata"
    data.mkdir()
    monkeypatch.setenv("ARELIS_DATA_DIR", str(data))
    begin_cell_work("py-fix")
    tool = PythonTool(WorkspaceRoots.from_paths([str(tmp_path)]))

    # Private _charts attribute on openpyxl worksheet is allowed, while other _attrs remain refused.
    r1 = await tool.run(
        code=(
            "import openpyxl\n"
            "wb = openpyxl.Workbook()\n"
            "ws = wb.active\n"
            "print(len(ws._charts))\n"
        )
    )
    assert r1.ok, r1.output
    assert "0" in r1.output

    # Relative nested path inside work root creates missing parent dir automatically.
    r2 = await tool.run(
        code=(
            "import openpyxl\n"
            "wb = openpyxl.Workbook()\n"
            "ws = wb.active\n"
            "ws['A1'] = 42\n"
            "wb.save('outputs/work/summary.xlsx')\n"
            "print('saved')\n"
        )
    )
    assert r2.ok, r2.output
    assert "saved" in r2.output

    # Blocked imports steer directly to run_script(code=...).
    r3 = await tool.run(code="import urllib.request")
    assert not r3.ok
    assert "run_script(code=...)" in r3.output


def test_stage_a_pass3_bugfixes() -> None:
    from types import SimpleNamespace

    from arelis.attachments import wants_image_edit
    from arelis.core.evidence import EvidenceLedger
    from arelis.core.image_refs import fill_image_edit_args
    from arelis.core.intent_catalog import RUN_SCRIPT
    from arelis.core.tool_subset import filter_tool_names
    from arelis.core.turn_context import TurnContext
    from arelis.core.turn_scratch import named_tools_owed
    from arelis.ui.panels.thinking import internal_status

    # 1. File paths in the user prompt do not trigger false desktop/notes named_tools_owed.
    ask = (
        r"Read C:\Users\origi\Desktop\Arelis 0.3.5 test files\observing-notes.md and "
        r"C:\Users\origi\Desktop\Arelis 0.3.5 test files\planets.csv. Then find a recent "
        r"arXiv paper on fast radio bursts, convert 3.2 parsecs to light-years, and "
        r"make a bar plot of moons versus planet from that CSV."
    )
    ctx = TurnContext(text=ask, role="fast")
    ctx.available_all = {"desktop", "notes", "workspace", "catalog", "units", "plot"}
    owed = named_tools_owed(SimpleNamespace(tools_used={"workspace", "catalog", "units", "plot"}), ctx)
    assert "desktop" not in owed
    assert "notes" not in owed

    # 2. EvidenceLedger grants analyze for workspace.read(.csv) and document for run_script(.xlsx).
    ledger = EvidenceLedger()
    ledger.record_tool(
        "workspace",
        args={"action": "read", "path": r"C:\Users\origi\Desktop\Arelis 0.3.5 test files\planets.csv"},
        ok=True,
        output="planet,moons\nEarth,1\n",
        data={"path": r"C:\Users\origi\Desktop\Arelis 0.3.5 test files\planets.csv"},
    )
    assert ledger.has_ok("analyze")
    ledger.record_tool(
        "run_script",
        args={"code": "wb.save('outputs/documents/planets.xlsx')"},
        ok=True,
        output="saved",
        data={"exit": 0, "stdout": "saved"},
    )
    assert ledger.has_ok("document")

    # 3. RUN_SCRIPT and filter_tool_names keep run_script on sandbox FITS/HDF5 & openpyxl & workbook edit asks.
    fits_ask = (
        "Write and run Python in the sandbox to create a tiny FITS table and an HDF5 file, "
        "read both back, and convert each to CSV."
    )
    openpyxl_ask = "Write and run Python using openpyxl to create a small 3-row formatted workbook."
    edit_xlsx_ask = "Edit that workbook to add a sheet called Notes."
    assert RUN_SCRIPT.matches(fits_ask)
    assert RUN_SCRIPT.matches(openpyxl_ask)
    assert "run_script" in filter_tool_names(
        {"run_script", "python", "workspace"},
        role="fast",
        text=fits_ask,
        enabled=False,
        skill_subset=False,
    )
    assert "run_script" in filter_tool_names(
        {"run_script", "python", "workspace"},
        role="fast",
        text=edit_xlsx_ask,
        enabled=False,
        skill_subset=False,
    )

    # 4. JPG format and pixels-wide resize fill image_edit args without growing tool schemas.
    jpg_ask = r"Convert C:\Users\origi\Desktop\Arelis 0.3.5 test files\sample-plot.png to JPG at 256 pixels wide."
    assert wants_image_edit(jpg_ask)
    filled = fill_image_edit_args({}, user_text=jpg_ask)
    assert filled.get("format") == "jpg"
    assert filled.get("width") == 256

    # 5. Internal bookkeeping status lines stay out of Thinking.
    for line in (
        "fail_replan plot",
        "tool_summary scrape ...",
        "named tools owed; asking to continue",
        "max rounds (8) reached, forcing answer",
        "reject Unknown tool `run_script`.",
    ):
        assert internal_status(line), line

    # 6. run_script covers python asks so the restricted cell is not falsely demanded.
    from arelis.core.no_call_finish import _still_owed
    from arelis.tools.code_sandbox import call_key

    py_ctx = TurnContext(
        text="Write and run Python in the sandbox to create FITS and HDF5 files.",
        role="fast",
    )
    py_ctx.available_all = {"python", "run_script"}
    assert "python" not in named_tools_owed(SimpleNamespace(tools_used={"run_script"}), py_ctx)
    assert "python" not in named_tools_owed(SimpleNamespace(tools_used=set()), py_ctx)

    plain_py = TurnContext(text="Run python on 2 + 2.", role="fast")
    plain_py.available_all = {"python"}
    assert "python" in named_tools_owed(SimpleNamespace(tools_used=set()), plain_py)

    assert _still_owed(["python"], kinds=(), missing=[], used={"run_script"}) == []
    assert _still_owed(["python"], kinds=(), missing=[], used=set()) == ["python"]

    # 7. Sandbox call_key ignores trailing/leading whitespace differences.
    assert call_key({"code": "print(1)\n"}) == call_key({"code": "  print(1)  "})


def test_desktop_input_win_cached() -> None:
    import sys

    if sys.platform != "win32":
        pytest.skip("Windows-only SendInput structs")
    from arelis.desktop.input import _key_event, _win

    _ctypes, _wintypes, cls1, _u1 = _win()
    _ctypes2, _wintypes2, cls2, _u2 = _win()
    assert cls1 is cls2
    ev1 = _key_event(0x41)
    ev2 = _key_event(0x41, up=True)
    arr = (cls1 * 2)(ev1, ev2)
    assert len(arr) == 2


def test_filament_window_resize_handles_and_titlebar_delegation(
    arelis_window, qt_app, monkeypatch
) -> None:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    from arelis.ui.settings_host import apply_window_theme
    from arelis.ui.window_resize import (
        HTBOTTOM,
        HTBOTTOMLEFT,
        HTBOTTOMRIGHT,
        HTLEFT,
        HTRIGHT,
        HTTOP,
        HTTOPLEFT,
        HTTOPRIGHT,
        hit_test_resize_at,
    )

    win = arelis_window(
        {
            "ui": {"default_width": 1200, "default_height": 800, "theme": "filament"},
            "voice": {"enabled": False},
        }
    )
    win.show()
    apply_window_theme(win, "filament", persist=False)
    win.resize(1200, 800)
    win.move(100, 100)
    qt_app.processEvents()

    assert win.size_grip.objectName() == "WindowSizeGrip"
    assert win.size_grip.isVisible()
    assert win.size_grip.x() == win.width() - win.size_grip.width()
    assert win.size_grip.y() == win.height() - win.size_grip.height()

    geo = win.frameGeometry()
    assert hit_test_resize_at(win, geo.left() + 2, geo.top() + 2) == HTTOPLEFT
    assert hit_test_resize_at(win, geo.center().x(), geo.top() + 2) == HTTOP
    assert hit_test_resize_at(win, geo.right() - 2, geo.top() + 2) == HTTOPRIGHT
    assert hit_test_resize_at(win, geo.left() + 2, geo.center().y()) == HTLEFT
    assert hit_test_resize_at(win, geo.right() - 2, geo.center().y()) == HTRIGHT
    assert hit_test_resize_at(win, geo.left() + 2, geo.bottom() - 2) == HTBOTTOMLEFT
    assert hit_test_resize_at(win, geo.center().x(), geo.bottom() - 2) == HTBOTTOM
    assert hit_test_resize_at(win, geo.right() - 2, geo.bottom() - 2) == HTBOTTOMRIGHT

    resized_calls: list[QPoint] = []
    monkeypatch.setattr(
        "arelis.ui.chrome.try_system_resize",
        lambda _w, gpos: resized_calls.append(gpos) or True,
    )
    ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(20.0, 2.0),
        QPointF(geo.left() + 20.0, geo.top() + 2.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win.title_bar.mousePressEvent(ev)
    assert len(resized_calls) == 1


def test_wake_silence_default_is_500ms() -> None:
    from arelis.ui.voice_control_config import parse_voice_controller_config

    cfg = parse_voice_controller_config({})
    assert cfg.wake_detector_defaults["silence_ms"] == 500
    assert cfg.wake_detector_defaults["short_silence_ms"] == 500


def test_consolidate_duplicate_facts_is_idempotent_and_preserves_distinct(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "arelis.profile.load_standing_profile",
        lambda path=None: {"name": "Christopher", "prefer_called": "Chris"},
    )
    store = MemoryStore(tmp_path / "memory.db")
    try:
        # Bypass add_fact's live dedupe by inserting raw rows like older archives.
        now = "2026-11-11T10:00:00Z"
        later = "2026-12-07T10:00:00Z"
        store._conn.execute(
            "INSERT INTO facts (text, source, status, created_at, updated_at) VALUES (?, 'explicit', 'active', ?, ?)",
            ("Christopher's finder scope is a 9x50 right-angle finder.", now, now),
        )
        store._conn.execute(
            "INSERT INTO facts (text, source, status, created_at, updated_at) VALUES (?, 'explicit', 'active', ?, ?)",
            ("Christopher's finder is a 9x50 right angle finder.", later, later),
        )
        store._conn.execute(
            "INSERT INTO facts (text, source, status, created_at, updated_at) VALUES (?, 'explicit', 'active', ?, ?)",
            ("my sister's finder is an 8x50 straight-through finder.", later, later),
        )
        store._conn.commit()
        assert len(store.list_facts(status="active")) == 3

        assert store.consolidate_duplicate_facts() == 1
        active = store.list_facts(status="active")
        assert len(active) == 2
        assert any("sister" in r["text"] for r in active)
        assert store.consolidate_duplicate_facts() == 0
    finally:
        store.close()

