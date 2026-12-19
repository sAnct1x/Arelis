"""Tests for PEP 562 lazy package exports and startup import isolation."""

from __future__ import annotations

import subprocess
import sys

import pytest

import arelis.browser as browser_pkg
import arelis.llm as llm_pkg
import arelis.memory as memory_pkg


@pytest.mark.parametrize(
    ("pkg", "names"),
    [
        (llm_pkg, llm_pkg.__all__),
        (memory_pkg, memory_pkg.__all__),
        (browser_pkg, browser_pkg.__all__),
    ],
)
def test_lazy_package_exports_resolve_all_and_reject_missing(
    pkg: object, names: list[str]
) -> None:
    for sym in names:
        val = getattr(pkg, sym)
        assert val is not None
    with pytest.raises(AttributeError):
        _ = pkg.NoSuchExportedSymbolXYZ  # type: ignore[attr-defined]


def test_core_modules_do_not_eagerly_import_heavy_subsystems() -> None:
    code = """
import sys
import arelis.core.agent_loop
import arelis.core.turn_goal
forbidden = [
    "arelis.memory.indexer",
    "arelis.memory.store",
    "arelis.llm.llama_launch",
    "arelis.browser.session",
    "arelis.browser.walls",
]
loaded = [m for m in forbidden if m in sys.modules]
assert not loaded, f"Unexpectedly imported at startup: {loaded}"
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
