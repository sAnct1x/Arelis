"""run_script code=: Python runs free in a sandbox and asks before it changes
the user's files (policy A5). docs/code-sandbox.md says what is enforced."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from arelis.core.cell_work import begin_cell_work, cell_work_dir
from arelis.core.events import EventType
from arelis.core.evidence import EvidenceLedger
from arelis.core.turn_context import TurnContext
from arelis.core.turn_execute import execute_call
from arelis.tools.base import ToolRegistry
from arelis.tools.run_script import RunScriptTool
from tests.test_python_cell_work_write import _Run


def _tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, turn: str) -> tuple[RunScriptTool, ToolRegistry]:
    monkeypatch.setenv("ARELIS_DATA_DIR", str(tmp_path / "data"))
    begin_cell_work(turn)
    project = tmp_path / "proj"
    project.mkdir()
    tool = RunScriptTool([str(project)])
    registry = ToolRegistry()
    registry.register(tool)
    return tool, registry


@pytest.mark.asyncio
async def test_sandbox_code_runs_without_a_card_in_the_work_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, registry = _tool(tmp_path, monkeypatch, "sbx-run")
    args = {"code": "open('fit.txt', 'w').write('2.0')\nprint(3 * 7)\n"}
    assert registry.needs_confirm("run_script", args) is False
    result = await tool.run(**args)
    assert result.ok, result.output
    assert "21" in result.output
    assert (cell_work_dir() / "fit.txt").read_text() == "2.0"


@pytest.mark.asyncio
async def test_outside_write_is_refused_then_asks_then_writes_only_that_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, registry = _tool(tmp_path, monkeypatch, "sbx-ask")
    his = tmp_path / "his" / "notes.txt"
    other = tmp_path / "his" / "other.txt"
    his.parent.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.txt"
    # file: prefix must not skip the write check (relative escape).
    rel = os.path.relpath(victim, cell_work_dir() / "file:a")
    file_escape = await tool.run(
        code=(
            "import os\n"
            "os.makedirs('file:a', exist_ok=True)\n"
            f"open(os.path.join('file:a', {rel!r}), 'w').write('pwn')\n"
            "print('escaped')\n"
        )
    )
    assert not file_escape.ok
    assert not victim.exists()
    assert "escaped" not in file_escape.output
    # sqlite file: URI with mode=rwc to an outside path is refused.
    db = outside / "db.sqlite"
    sqlite_escape = await tool.run(
        code=(
            "import sqlite3\n"
            f"sqlite3.connect('file:{db.resolve().as_posix()}?mode=rwc', uri=True)\n"
            "print('opened')\n"
        )
    )
    assert not sqlite_escape.ok
    assert not db.exists()
    assert "opened" not in sqlite_escape.output

    # Same code for the refuse and the approved run: writes the granted path,
    # then tries a second outside path that was never on the card.
    args = {
        "code": (
            f"open({str(his)!r}, 'w').write('new')\n"
            f"open({str(other)!r}, 'w').write('no')\n"
            "print('done')\n"
        )
    }

    first = await tool.run(**args)
    assert not first.ok
    assert not his.exists()
    assert not other.exists()
    assert str(his.resolve()) in first.output

    assert registry.needs_confirm("run_script", args) is True
    assert str(his.resolve()) in registry.describe_call("run_script", args)
    approved = await tool.run(**args)
    assert not approved.ok, approved.output
    assert his.read_text() == "new"
    assert not other.exists()
    assert str(other.resolve()) in approved.output
    # The first grant was consumed; the unlisted path now needs its own card.
    assert registry.needs_confirm("run_script", args) is True
    assert str(other.resolve()) in registry.describe_call("run_script", args)


@pytest.mark.asyncio
async def test_sandbox_has_no_network_and_starts_no_programs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, _registry = _tool(tmp_path, monkeypatch, "sbx-net")
    net = await tool.run(
        code=(
            "import socket\n"
            "socket.create_connection(('203.0.113.7', 80), timeout=1)\n"
            "print('connected')\n"
        )
    )
    assert not net.ok
    assert "no network" in net.output
    assert "connected" not in net.output
    # Listening on every interface is not local.
    bind_all = await tool.run(
        code=(
            "import socket\n"
            "s = socket.socket()\n"
            "s.bind(('', 18765))\n"
            "s.listen(1)\n"
            "print('listening')\n"
        )
    )
    assert not bind_all.ok
    assert "no network" in bind_all.output
    assert "listening" not in bind_all.output
    proc = await tool.run(
        code="import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'print(5)'])\n"
    )
    assert not proc.ok
    assert "cannot start other programs" in proc.output
    # multiprocessing spawn uses fork_exec (no audit event) on POSIX.
    outside = tmp_path / "from_worker.txt"
    pool = await tool.run(
        code=(
            "import multiprocessing as mp\n"
            "from concurrent.futures import ProcessPoolExecutor\n"
            f"path = {str(outside)!r}\n"
            "def write(p):\n"
            "    open(p, 'w').write('from_worker')\n"
            "    return p\n"
            "if __name__ == '__main__' or True:\n"
            "    try:\n"
            "        mp.set_start_method('spawn', force=True)\n"
            "    except RuntimeError:\n"
            "        pass\n"
            "    with ProcessPoolExecutor(max_workers=1) as ex:\n"
            "        ex.submit(write, path).result(timeout=10)\n"
            "    print('pooled')\n"
        )
    )
    assert not pool.ok
    assert "cannot start other programs" in pool.output
    assert not outside.exists()
    assert "pooled" not in pool.output


@pytest.mark.asyncio
async def test_sandbox_network_is_refused_then_asks_then_allows_that_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, registry = _tool(tmp_path, monkeypatch, "sbx-net-ask")
    # urllib talks to the closed proxy, so the card has no useful host.
    proxied_args = {
        "code": (
            "import urllib.request\n"
            "urllib.request.urlopen('http://example.invalid', timeout=1)\n"
            "print('fetched')\n"
        )
    }
    proxied = await tool.run(**proxied_args)
    assert not proxied.ok
    assert "no network" in proxied.output
    assert "fetched" not in proxied.output
    assert registry.needs_confirm("run_script", proxied_args) is True
    proxied_card = registry.describe_call("run_script", proxied_args)
    assert "network access" in proxied_card
    assert "Let this code use the network" in proxied_card
    # Decline: the tool is not run again. Nothing was sent.

    args = {
        "code": (
            "import socket\n"
            "try:\n"
            "    socket.create_connection(('203.0.113.7', 80), timeout=0.05)\n"
            "    print('connected')\n"
            "except OSError as exc:\n"
            "    print('attempted', type(exc).__name__)\n"
        )
    }
    first = await tool.run(**args)
    assert not first.ok
    assert "no network" in first.output
    assert "connected" not in first.output
    assert "attempted" not in first.output

    # A later run without a card still has no network (the grant is not implicit).
    second = await tool.run(**args)
    assert not second.ok
    assert "no network" in second.output
    assert "attempted" not in second.output

    assert registry.needs_confirm("run_script", args) is True
    card = registry.describe_call("run_script", args)
    assert "Hosts: 203.0.113.7" in card
    assert "Let this code use the network" in card

    allowed = await tool.run(**args)
    assert "no network" not in allowed.output
    assert "attempted" in allowed.output or "connected" in allowed.output

    # The grant is for that one allowed run. The next run is refused again.
    later = await tool.run(**args)
    assert not later.ok
    assert "no network" in later.output
    assert "attempted" not in later.output


@pytest.mark.asyncio
async def test_sandbox_chart_shows_in_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, _registry = _tool(tmp_path, monkeypatch, "sbx-chart")
    code = (
        "import matplotlib\nmatplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "plt.plot([0, 1, 2], [0, 1, 4])\nplt.savefig('curve.png')\nprint('ok')\n"
    )
    result = await tool.run(code=code)
    assert result.ok, result.output
    ctx = TurnContext(text="fit and plot it", role="fast")
    scratch = SimpleNamespace(
        text=ctx.text,
        agent_cfg={"tool_summary_inject": False},
        available_all=set(),
        available=set(),
        visible=set(),
        tool_names=set(),
        sources=[],
        ledger=EvidenceLedger(),
        fail_counts={},
        web_search_ok=set(),
        page_ok=set(),
        sms_sent=set(),
        agenda_created=set(),
        exact_need=ctx.exact_need,
        offer_tools=False,
        chat_tools=[],
        messages=[],
        sms_draft=None,
        email_draft=None,
    )
    loop = _Run()
    await execute_call(
        loop,
        ctx,
        scratch,
        "run_script",
        {"code": code},
        summary="run_script",
        call_fp="sbx-chart",
        round_i=1,
        call_i=0,
        fanout_results={0: (1, result)},
    )
    ready = [e for e in loop.bus.events if getattr(e, "type", None) == EventType.FILE_READY]
    assert len(ready) == 1
    assert Path(str(ready[0].payload["abs_path"])).name == "curve.png"


@pytest.mark.asyncio
async def test_sandbox_network_auto_prompts_card_on_allow_and_decline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blocked sandbox network triggers request_confirm immediately instead of giving up."""
    _, registry = _tool(tmp_path, monkeypatch, "sbx-net-flow")
    args = {
        "code": (
            "import socket\n"
            "try:\n"
            "    socket.create_connection(('203.0.113.7', 80), timeout=0.05)\n"
            "    print('connected')\n"
            "except OSError as exc:\n"
            "    print('attempted', type(exc).__name__)\n"
        )
    }

    def _scratch(text: str):
        return SimpleNamespace(
            text=text,
            agent_cfg={"tool_summary_inject": False},
            available_all={"run_script"},
            available={"run_script"},
            visible={"run_script"},
            tool_names={"run_script"},
            sources=[],
            ledger=EvidenceLedger(),
            fail_counts={},
            web_search_ok=set(),
            page_ok=set(),
            sms_sent=set(),
            agenda_created=set(),
            exact_need=TurnContext(text=text, role="fast").exact_need,
            offer_tools=True,
            chat_tools=[],
            messages=[],
            sms_draft=None,
            email_draft=None,
        )

    # 1. Decline: prompts once with host details, clears card pin, records decline.
    prompts: list[str] = []

    class _Loop(_Run):
        def __init__(self, decision: str) -> None:
            super().__init__()
            self.tools = registry
            self.max_rounds = 4
            self.confirm_writes = True
            self.confirm_run = False
            self._expected_tools = {"run_script"}
            self._look = None
            self._timer = None
            self._decision = decision

        def _tool_message(self, name: str, content: str) -> dict[str, str]:
            return {"role": "tool", "name": name, "content": content}

        async def request_confirm(self, _cid: str, _name: str, _args: dict, summary: str) -> str:
            prompts.append(summary)
            return self._decision

    ctx_dec = TurnContext(text="fetch 203.0.113.7", role="fast")
    scr_dec = _scratch(ctx_dec.text)
    loop_dec = _Loop("decline")
    await execute_call(
        loop_dec,
        ctx_dec,
        scr_dec,
        "run_script",
        args,
        summary="run_script",
        call_fp="sbx-dec",
        round_i=1,
        call_i=0,
        fanout_results=None,
    )
    assert len(prompts) == 1
    assert "203.0.113.7" in prompts[0]
    assert "run_script" in ctx_dec.declined_tools
    assert ctx_dec.decline_needs_finish is True
    assert scr_dec.messages and "Declined by user." in scr_dec.messages[-1]["content"]

    # 2. Allow: prompts once and immediately re-runs with network allowed.
    prompts.clear()
    ctx_ok = TurnContext(text="fetch 203.0.113.7", role="fast")
    scr_ok = _scratch(ctx_ok.text)
    loop_ok = _Loop("allow")
    await execute_call(
        loop_ok,
        ctx_ok,
        scr_ok,
        "run_script",
        args,
        summary="run_script",
        call_fp="sbx-ok",
        round_i=1,
        call_i=0,
        fanout_results=None,
    )
    assert len(prompts) == 1
    assert "attempted" in scr_ok.messages[-1]["content"] or "connected" in scr_ok.messages[-1]["content"]
    assert "no network" not in scr_ok.messages[-1]["content"]
