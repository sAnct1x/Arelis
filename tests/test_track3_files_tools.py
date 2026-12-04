"""Tests for Track 3 files-group overhauls (pdf, doc_extract, analyze, sql, transcribe)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pandas as pd
import pytest
from pypdf import PdfReader, PdfWriter

from arelis.tools.analyze import AnalyzeTool
from arelis.tools.doc_extract import DocExtractTool, build_simple_pdf_bytes
from arelis.tools.pdf_assemble import PdfAssembleTool
from arelis.tools.policy import action_is_write, confirm_toggle, evaluate_capability
from arelis.tools.sql_query import SqlTool
from arelis.tools.transcribe import TranscribeTool
from arelis.workspace import RootEntry, WorkspaceRoots


def _workspace(tmp_path: Path) -> tuple[WorkspaceRoots, Path]:
    project = tmp_path / "project"
    project.mkdir()
    return WorkspaceRoots([RootEntry(name="project", path=project.resolve())]), project


def _make_pdf(path: Path, texts: list[str]) -> Path:
    writer = PdfWriter()
    for text in texts:
        reader = PdfReader(BytesIO(build_simple_pdf_bytes(text)))
        writer.add_page(reader.pages[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        writer.write(handle)
    return path


def _pdf_texts(path: Path) -> list[str]:
    reader = PdfReader(str(path))
    return [(page.extract_text() or "").strip() for page in reader.pages]


@pytest.mark.asyncio
async def test_pdf_info_reorder_delete_pages_aliases_and_drop_tray(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, project = _workspace(tmp_path)
    tool = PdfAssembleTool(workspace)

    # Policy: info is READ / confirm_toggle == "none"; mutators stay WRITE_LOCAL_ARTIFACT
    assert action_is_write("pdf", {"action": "info"}) is False
    assert evaluate_capability("pdf", {"action": "info"}) == "READ"
    assert confirm_toggle("pdf", {"action": "info"}, risk="write") == "none"
    for act in ("merge", "split", "rotate", "reorder", "delete_pages"):
        assert action_is_write("pdf", {"action": act}) is True
        assert evaluate_capability("pdf", {"action": act}) == "WRITE_LOCAL_ARTIFACT"
        assert confirm_toggle("pdf", {"action": act}, risk="write") == "writes"

    src = _make_pdf(project / "deck.pdf", ["P1", "P2", "P3", "P4"])

    # info reads page count without creating an output file
    info = await tool.run(action="info", file="deck.pdf")
    assert info.ok, info.output
    assert info.data["n_pages"] == 4
    assert "4 page(s)" in info.output
    assert not (project / "outputs").exists()

    # reorder supports descending range & explicit order + list input
    reordered = await tool.run(action="reorder", path="deck.pdf", pages="4-2,1")
    assert reordered.ok, reordered.output
    assert _pdf_texts(Path(reordered.data["abs_path"])) == ["P4", "P3", "P2", "P1"]

    reordered_list = await tool.run(action="reorder", path="deck.pdf", pages=[3, 1])
    assert reordered_list.ok, reordered_list.output
    assert _pdf_texts(Path(reordered_list.data["abs_path"])) == ["P3", "P1"]

    # delete_pages omits listed pages and refuses dropping all pages
    trimmed = await tool.run(
        action="delete_pages",
        path="deck.pdf",
        pages="page 2 to 3",
        output="outputs/trimmed.pdf",
    )
    assert trimmed.ok, trimmed.output
    assert _pdf_texts(Path(trimmed.data["abs_path"])) == ["P1", "P4"]

    drop_all = await tool.run(action="delete_pages", path="deck.pdf", pages="1-4")
    assert not drop_all.ok
    assert "every page" in drop_all.output.lower()

    # Negative degrees normalizes cleanly (-90 -> 270)
    rot = await tool.run(action="rotate", path=str(src), angle="-90 deg", pages="1")
    assert rot.ok, rot.output
    assert rot.data["degrees"] == 270

    # Relative dropped PDF resolves safely via resolve_drop_file
    drop_dir = tmp_path / "drops"
    dropped = _make_pdf(drop_dir / "staged.pdf", ["DROPPED1", "DROPPED2"])
    monkeypatch.setattr(
        "arelis.tools.pdf_assemble.resolve_drop_file",
        lambda name, suffixes=None: str(dropped) if Path(name).name == "staged.pdf" else None,
    )
    drop_info = await tool.run(action="info", path="staged.pdf")
    assert drop_info.ok, drop_info.output
    assert drop_info.data["n_pages"] == 2

    # Escapes remain blocked
    secret = _make_pdf(tmp_path / "secret.pdf", ["SECRET99"])
    esc = await tool.run(action="info", path="../secret.pdf")
    assert not esc.ok
    esc_abs = await tool.run(action="info", path=str(secret))
    assert not esc_abs.ok


@pytest.mark.asyncio
async def test_doc_extract_relative_drop_and_pages_shorthand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, _project = _workspace(tmp_path)
    drop_dir = tmp_path / "drops"
    dropped = _make_pdf(drop_dir / "packet.pdf", ["FIRST PAGE", "SECOND PAGE", "THIRD PAGE"])
    monkeypatch.setattr(
        "arelis.tools.doc_extract.resolve_drop_file",
        lambda name, suffixes=None: str(dropped) if Path(name).name == "packet.pdf" else None,
    )

    tool = DocExtractTool(workspace)
    res = await tool.run(file="packet.pdf", pages="2-3")
    assert res.ok, res.output
    assert "SECOND PAGE" in res.output
    assert "THIRD PAGE" in res.output
    assert "FIRST PAGE" not in res.output


@pytest.mark.asyncio
async def test_analyze_columns_value_counts_corr_and_query_hardening(tmp_path: Path) -> None:
    workspace, project = _workspace(tmp_path)
    csv_path = project / "sales.csv"
    csv_path.write_text(
        "\n".join(
            [
                "region,status,units,revenue",
                "north,shipped,3,30.0",
                "north,shipped,5,50.0",
                "south,pending,2,20.0",
                "east,cancelled,4,40.0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    tool = AnalyzeTool(workspace)

    cols = await tool.run(path="sales.csv", action="columns")
    assert cols.ok, cols.output
    assert "region" in cols.output
    assert "revenue" in cols.output

    vc = await tool.run(
        path="sales.csv",
        action="value_counts",
        on="status",
        where="units >= 2",
    )
    assert vc.ok, vc.output
    assert "shipped" in vc.output
    assert "50.0" in vc.output

    corr = await tool.run(path="sales.csv", action="corr")
    assert corr.ok, corr.output
    assert "1.0" in corr.output

    # Omitted action infers query, supports aliases & agg=avg & quoted `in (...)`
    q = await tool.run(
        path="sales.csv",
        filter="status in ('shipped', 'pending')",
        agg="avg",
        column="revenue",
    )
    assert q.ok, q.output
    assert "3 of 4 rows matched" in q.output
    assert "mean over 3 rows" in q.output


@pytest.mark.asyncio
async def test_sql_fences_excel_drop_tray_and_table_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, project = _workspace(tmp_path)
    xlsx_path = project / "metrics.xlsx"
    pd.DataFrame({"team": ["alpha", "beta"], "score": [10, 25]}).to_excel(
        xlsx_path, index=False
    )

    tool = SqlTool(workspace, memory_path=tmp_path / "missing.db")
    res = await tool.run(
        sql="```sql\nSELECT team, score FROM data ORDER BY score DESC\n```",
        path="metrics.xlsx",
    )
    assert res.ok, res.output
    assert res.data["rows"][0] == ["beta", 25]

    miss = await tool.run(sql="SELECT * FROM wrong_table", path="metrics.xlsx")
    assert not miss.ok
    assert "Available tables:" in miss.output
    assert "data" in miss.output

    drop_csv = tmp_path / "drops" / "staged.csv"
    drop_csv.parent.mkdir(parents=True, exist_ok=True)
    drop_csv.write_text("item,qty\nbolt,12\n", encoding="utf-8")
    monkeypatch.setattr(
        "arelis.tools.sql_query.resolve_drop_file",
        lambda name, suffixes=None: str(drop_csv) if Path(name).name == "staged.csv" else None,
    )
    drop_res = await tool.run(sql="SELECT item, qty FROM data", path="staged.csv")
    assert drop_res.ok, drop_res.output
    assert drop_res.data["rows"] == [["bolt", 12]]


@pytest.mark.asyncio
async def test_transcribe_file_alias_and_drop_tray(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, _project = _workspace(tmp_path)
    drop_wav = tmp_path / "drops" / "memo.wav"
    drop_wav.parent.mkdir(parents=True, exist_ok=True)
    drop_wav.write_bytes(b"RIFF....")
    monkeypatch.setattr(
        "arelis.tools.transcribe.resolve_drop_file",
        lambda name, suffixes=None: str(drop_wav) if Path(name).name == "memo.wav" else None,
    )

    seen: list[Path] = []
    tool = TranscribeTool(
        workspace,
        transcribe_fn=lambda p: seen.append(Path(p)) or "meeting moved to noon",
    )
    res = await tool.run(file="memo.wav")
    assert res.ok, res.output
    assert "meeting moved to noon" in res.output
    assert seen == [drop_wav]
