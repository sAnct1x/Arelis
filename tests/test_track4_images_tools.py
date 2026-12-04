"""Tests for Track 4.3 images-group hardening (vision, diagram, ocr, image_edit)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from arelis.tools.diagram import DiagramTool, _normalize_kind, _strip_diagram_fences
from arelis.tools.image_edit import ImageEditTool
from arelis.tools.ocr import OcrTool
from arelis.tools.vision import VisionTool
from arelis.workspace import RootEntry, WorkspaceRoots


class _MockVisionRunner:
    def __init__(self, reply: str = "a blue square") -> None:
        self.reply = reply
        self.prompts: list[str] = []

    async def chat_sees_images(self) -> bool:
        return True

    async def run_vision(
        self, prompt: str, encoded: list[str], **_kw: Any
    ) -> str:
        self.prompts.append(prompt)
        return f"{self.reply} ({len(encoded)} img)"


@pytest.mark.asyncio
async def test_vision_aliases_and_json_paths(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    ws = WorkspaceRoots([RootEntry(name="project", path=project.resolve())])

    for name in ("a.png", "b.png"):
        Image.new("RGB", (32, 32), color=(0, 120, 220)).save(project / name)

    runner = _MockVisionRunner()
    tool = VisionTool(ws, runner)

    r1 = await tool.run(image="a.png", prompt="what color?")
    assert r1.ok, r1.output
    assert runner.prompts[-1] == "what color?"

    r2 = await tool.run(paths='["a.png", "b.png"]', question="compare")
    assert r2.ok, r2.output
    assert runner.prompts[-1].startswith("compare")
    assert len(runner.prompts) == 3


@pytest.mark.asyncio
async def test_diagram_fences_aliases_and_inference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (
        _strip_diagram_fences("```mermaid\ngraph LR\n  A-->B\n```")
        == "graph LR\n  A-->B"
    )
    assert _normalize_kind("vega-lite", "{}") == "vegalite"
    assert _normalize_kind("flowchart", "graph TD") == "mermaid"
    assert _normalize_kind("", "<svg width='10' height='10'></svg>") == "svg"
    assert _normalize_kind("", "flowchart TD\n  A-->B") == "mermaid"

    seen: list[tuple[str, str]] = []

    def fake_render(text: str, svg_path: Path, png_path: Path) -> str:
        seen.append((svg_path.name, text))
        svg_path.write_text("<svg></svg>", encoding="utf-8")
        Image.new("RGB", (16, 16), color=(255, 255, 255)).save(png_path)
        return ""

    monkeypatch.setitem(
        __import__("arelis.tools.diagram", fromlist=["_RENDER"])._RENDER,
        "mermaid",
        fake_render,
    )

    project = tmp_path / "project"
    project.mkdir()
    ws = WorkspaceRoots([RootEntry(name="project", path=project.resolve())])
    tool = DiagramTool(ws)
    diag_dir = tmp_path / "diagrams"
    diag_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tool, "drop_dir", lambda: diag_dir)

    res = await tool.run(
        code="```mermaid\nflowchart TD\n  A-->B\n```",
        output="flow_out",
    )
    assert res.ok, res.output
    assert seen and seen[-1][0] == "flow_out.svg"
    assert seen[-1][1] == "flowchart TD\n  A-->B"


@pytest.mark.asyncio
async def test_ocr_inferred_action_and_aliases(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    img = project / "scan.png"
    Image.new("RGB", (40, 20), color=(255, 255, 255)).save(img)
    ws = WorkspaceRoots([RootEntry(name="project", path=project.resolve())])

    screen_out = tmp_path / "screen.png"
    Image.new("RGB", (40, 20), color=(255, 255, 255)).save(screen_out)

    tool = OcrTool(
        ws,
        output_dir=tmp_path / "out",
        runner=lambda p, _lang: f"TEXT:{p.name}",
        capturer=lambda _dest: screen_out,
    )

    r_infer = await tool.run(file="scan.png")
    assert r_infer.ok, r_infer.output
    assert "TEXT:scan.png" in r_infer.output

    r_scr = await tool.run(action="screenshot")
    assert r_scr.ok, r_scr.output
    assert "TEXT:screen.png" in r_scr.output


@pytest.mark.asyncio
async def test_image_edit_aliases_and_rotate_units(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    src = project / "sample.png"
    Image.new("RGB", (64, 32), color=(10, 200, 10)).save(src)
    ws = WorkspaceRoots([RootEntry(name="project", path=project.resolve())])
    monkeypatch.setattr("arelis.tools.image_edit.outputs_dir", lambda: tmp_path / "outputs")

    tool = ImageEditTool(ws)
    res = await tool.run(image="sample.png", caption="HI", rotate="90 deg")
    assert res.ok, res.output
    out_img = Path(res.data["abs_path"])
    assert out_img.is_file()
    with Image.open(out_img) as edited:
        # 64x32 rotated 90 degrees -> 32x64
        assert edited.size == (32, 64)
