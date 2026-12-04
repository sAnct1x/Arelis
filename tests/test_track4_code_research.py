"""Track 4.5 regression tests: git_info, run_script, run_task, research_report, browser."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from arelis.browser.session import BrowserSession
from arelis.tools.base import ToolResult
from arelis.tools.browser_tool import BrowserTool
from arelis.tools.code_sandbox import call_key
from arelis.tools.git_info import GitInfoTool
from arelis.tools.policy import (
    GIT_WRITE_ACTIONS,
    always_pause,
    confirm_toggle,
    evaluate_capability,
)
from arelis.tools.research_report import ResearchReportTool
from arelis.tools.run_script import RunScriptTool
from arelis.tools.run_task import RunTaskTool


def _make_git_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    for args in (
        ("init", "-q"),
        ("config", "user.email", "test@example.com"),
        ("config", "user.name", "Test"),
        ("config", "commit.gpgsign", "false"),
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    (root / "README.md").write_text("first line\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "-m", "initial commit"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(root), "checkout", "-q", "-b", "feature"],
        check=True,
        capture_output=True,
    )
    (root / "README.md").write_text("second line\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(root), "stash", "push", "-m", "wip change"],
        check=True,
        capture_output=True,
    )
    (root / "README.md").write_text("working change\n", encoding="utf-8")
    return root


@pytest.mark.asyncio
async def test_git_info_read_aliases_and_param_fallbacks(tmp_path: Path) -> None:
    root = _make_git_repo(tmp_path)
    tool = GitInfoTool([str(root)])

    branches = await tool.run(action="branches")
    assert branches.ok, branches.output
    assert "feature" in branches.output

    history = await tool.run(action="history", limit=1)
    assert history.ok, history.output
    assert "initial commit" in history.output

    commits = await tool.run(action="commits", count=1)
    assert commits.ok, commits.output
    assert "initial commit" in commits.output

    changes = await tool.run(action="changes")
    assert changes.ok, changes.output
    assert "working change" in changes.output

    stashes = await tool.run(action="stashes")
    assert stashes.ok, stashes.output
    assert "wip change" in stashes.output

    blame = await tool.run(action="blame", file="README.md")
    assert blame.ok, blame.output
    assert "working change" in blame.output

    show = await tool.run(action="show", sha="HEAD")
    assert show.ok, show.output
    assert "initial commit" in show.output

    # Security boundaries stay intact: stash mutations refused and stage/commit stay gated.
    refused = await tool.run(action="stash_pop")
    assert not refused.ok
    assert GIT_WRITE_ACTIONS == frozenset({"stage", "commit"})
    assert confirm_toggle("git_info", {"action": "commit"}) == "writes"
    assert confirm_toggle("git_info", {"action": "stage"}) == "writes"
    assert confirm_toggle("git_info", {"action": "status"}) == "none"
    assert evaluate_capability("git_info", {"action": "commit", "msg": "x"}) == "WRITE_LOCAL"
    assert evaluate_capability("git_info", {"action": "status"}) == "READ"


@pytest.mark.asyncio
async def test_run_script_fenced_code_and_param_aliases(tmp_path: Path, monkeypatch) -> None:
    work_root = tmp_path / "data"
    monkeypatch.setenv("ARELIS_DATA_DIR", str(work_root))
    tool = RunScriptTool([str(tmp_path)])

    fenced = await tool.run(code="```python\nprint(21 * 2)\n```")
    assert fenced.ok, fenced.output
    assert "42" in fenced.output

    via_source = await tool.run(source="print('from_source')")
    assert via_source.ok, via_source.output
    assert "from_source" in via_source.output

    both = await tool.run(source="print(1)", file="a.py")
    assert not both.ok
    assert "not both" in both.output.lower()

    # call_key remains identical for direct code= runs before/after confirm card.
    args = {"code": "```python\nprint(1)\n```"}
    assert call_key(args) == call_key(dict(args))

    # file= alias reaches path validation cleanly without bypassing extension checks.
    bad_ext = await tool.run(file="note.txt")
    assert not bad_ext.ok
    assert ".py" in bad_ext.output


@pytest.mark.asyncio
async def test_run_task_read_aliases_and_task_name_alias(tmp_path: Path) -> None:
    (tmp_path / "arelis-tasks.json").write_text(
        '{"hello": ["python", "-c", "print(123)"]}',
        encoding="utf-8",
    )
    tool = RunTaskTool([str(tmp_path)])

    listed_ls = await tool.run(action="ls")
    assert listed_ls.ok, listed_ls.output
    assert "hello" in listed_ls.output

    listed_show = await tool.run(action="show")
    assert listed_show.ok, listed_show.output
    assert "hello" in listed_show.output

    preview = tool.confirm_detail({"action": "run", "task": "hello"})
    assert "hello" in preview

    # Policy gates stay intact: list never pauses, run always pauses.
    assert not always_pause("run_task", {"action": "list"})
    assert always_pause("run_task", {"action": "run", "name": "hello"})


@pytest.mark.asyncio
async def test_research_report_aliases(tmp_path: Path) -> None:
    seen: list[dict[str, object]] = []

    async def fake_search(**kwargs):
        seen.append(kwargs)
        return ToolResult(
            ok=True,
            output="Result: https://example.com/a\nResult: https://example.com/b",
            data={
                "results": [
                    {"url": "https://example.com/a", "title": "Source A"},
                    {"url": "https://example.com/b", "title": "Source B"},
                ]
            },
        )

    async def fake_scrape(**kwargs):
        url = kwargs.get("url", "")
        return ToolResult(ok=True, output=f"Detailed findings from {url}.", data={"url": url})

    tool = ResearchReportTool(
        fake_search,
        fake_scrape,
        output_dir=tmp_path / "research",
    )
    res = await tool.run(
        topic="piezo stage repeatability",
        limit=1,
        recency="7d",
    )
    assert res.ok, res.output
    assert seen and seen[0]["query"] == "piezo stage repeatability"
    assert seen[0]["recency"] == "week"
    assert (tmp_path / "research").is_dir()
    assert len(list((tmp_path / "research").glob("*.md"))) == 1


@pytest.mark.asyncio
async def test_browser_safe_aliases_and_scroll_amount() -> None:
    session = BrowserSession.fake()
    tool = BrowserTool(session)

    opened = await tool.run(action="goto", url="https://example.com")
    assert opened.ok, opened.output

    tabs = await tool.run(action="list_tabs")
    assert tabs.ok, tabs.output

    snap = await tool.run(action="inspect")
    assert snap.ok, snap.output

    scrolled = await tool.run(action="scroll", direction="down", amount="400px")
    assert scrolled.ok, scrolled.output

    scrolled_bad = await tool.run(action="scroll", direction="down", amount="invalid")
    assert scrolled_bad.ok, scrolled_bad.output

    reloaded = await tool.run(action="refresh")
    assert reloaded.ok, reloaded.output

    # Policy/guard invariants stay untouched.
    sign_in = await tool.run(action="goto_sign_in")
    assert not sign_in.ok
    assert "goto_sign_in" in sign_in.output

    type_alias = await tool.run(action="type_text", text="hello")
    assert not type_alias.ok
