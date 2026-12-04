"""Tests for Track 4.2 astro & science hardening (cas, catalog, plot, data_cell, solar, earth)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest

from arelis.science.keys import ScienceKeys
from arelis.tools.cas import CasTool
from arelis.tools.catalog import CatalogTool, _normalize_catalog_date
from arelis.tools.data_cell import DataCellTool, _strip_code_fences
from arelis.tools.earth_tool import EarthTool
from arelis.tools.plot import PlotTool, normalize_plot_args
from arelis.tools.solar_tool import SolarTool
from arelis.workspace import RootEntry, WorkspaceRoots


@pytest.mark.asyncio
async def test_cas_aliases_and_unicode_cleanup() -> None:
    tool = CasTool()

    r_diff = await tool.run(
        action="differentiate",
        function="$\u03c0 \u00d7 x^2$",
        var="x",
    )
    assert r_diff.ok, r_diff.output
    assert "2*pi*x" in r_diff.output

    r_int = await tool.run(
        action="integral",
        expression="x",
        lower="0",
        upper="2",
    )
    assert r_int.ok, r_int.output
    assert "2" in r_int.output

    r_solve = await tool.run(action="roots", equation="x**2 - 9 = 0", var="x")
    assert r_solve.ok, r_solve.output
    assert "-3" in r_solve.output and "3" in r_solve.output

    r_series = await tool.run(action="taylor", formula="exp(x)", var="x", point="0", n=3)
    assert r_series.ok, r_series.output
    assert "x**2/2 + x + 1" in r_series.output


@pytest.mark.asyncio
async def test_catalog_aliases_inference_and_date_normalization() -> None:
    assert _normalize_catalog_date("today") == date.today().isoformat()
    assert _normalize_catalog_date("2026-12-04T18:00:00Z") == "2026-12-04"

    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), dict(request.url.params)))
        if "export.arxiv.org" in str(request.url):
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<feed xmlns="http://www.w3.org/2005/Atom">'
                "<entry>"
                "<id>http://arxiv.org/abs/2501.00001v1</id>"
                "<title>Test Exoplanet Paper</title>"
                "<published>2025-01-01T00:00:00Z</published>"
                "<summary>Short abstract.</summary>"
                "<author><name>A. Astronomer</name></author>"
                "</entry>"
                "</feed>"
            )
            return httpx.Response(200, text=xml)
        if "api.nasa.gov/planetary/apod" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "title": "Crab Nebula",
                    "date": "2026-12-04",
                    "explanation": "Supernova remnant.",
                    "url": "https://example.com/crab.jpg",
                },
            )
        return httpx.Response(404, text="unexpected")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        tool = CatalogTool(
            client=client,
            keys=ScienceKeys(nasa_api_key="test-key-not-demo"),
        )
        # Omitted action with query infers arxiv; alias "papers" also resolves to arxiv
        r1 = await tool.run(query="exoplanets")
        assert r1.ok, r1.output
        assert "Test Exoplanet Paper" in r1.output

        r2 = await tool.run(action="nasa_apod", date="2026-12-04T18:30:00Z")
        assert r2.ok, r2.output
        assert "Crab Nebula" in r2.output
        assert seen[-1][1]["date"] == "2026-12-04"

        # Action alias "sky" -> horizons local altitude lookup
        r3 = await tool.run(
            action="sky",
            target="Mars",
            table="local",
            date="today",
        )
        # local_sky_result may report ok=True or location-missing ok=False, never unknown action
        assert "Unknown action" not in r3.output


@pytest.mark.asyncio
async def test_plot_aliases_and_render(tmp_path: Path) -> None:
    normalized = normalize_plot_args(
        {
            "action": "curve",
            "formula": "sin(x)",
            "x_label": "phase",
            "y_label": "amp",
            "look": "publication",
            "output": "wave.png",
        }
    )
    assert normalized["action"] == "line"
    assert normalized["expr"] == "sin(x)"
    assert normalized["xlabel"] == "phase"
    assert normalized["ylabel"] == "amp"
    assert normalized["look"] == "paper"
    assert normalized["out"] == "wave.png"

    assert normalize_plot_args({"action": "hist"})["action"] == "histogram"
    assert normalize_plot_args({"action": "bars"})["action"] == "bar"
    assert normalize_plot_args({"action": "points"})["action"] == "scatter"

    project = tmp_path / "project"
    project.mkdir()
    ws = WorkspaceRoots([RootEntry(name="project", path=project.resolve())])
    plot = PlotTool(ws)
    res = await plot.run(
        action="curve",
        formula="sin(x)",
        xmin=0,
        xmax=6.28,
        x_label="t",
        output="aliased_wave.png",
    )
    assert res.ok, res.output
    assert Path(res.data["abs_path"]).is_file()


@pytest.mark.asyncio
async def test_data_cell_fences_and_solar_earth_aliases(tmp_path: Path) -> None:
    assert _strip_code_fences("```python\nprint(1 + 2)\n```") == "print(1 + 2)"
    project = tmp_path / "project"
    project.mkdir()
    ws = WorkspaceRoots([RootEntry(name="project", path=project.resolve())])
    dc = DataCellTool(ws)
    dc_res = await dc.run(source="```python\nprint(21 * 2)\n```")
    assert dc_res.ok, dc_res.output
    assert "42" in dc_res.output

    solar = SolarTool()
    b_res = await solar.run(action="body", target="Mars")
    assert b_res.ok, b_res.output
    assert "Mars" in b_res.output
    s_res = await solar.run(action="info")
    assert s_res.ok or "solar" in s_res.output.lower()

    earth = EarthTool()
    e_res = await earth.run(action="info")
    assert e_res.ok or "earth" in e_res.output.lower()
