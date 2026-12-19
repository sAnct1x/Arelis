"""Retention helpers for look-on-ask camera stills."""

from __future__ import annotations

from pathlib import Path

STILL_KEEP = 16


def prune_stills(
    directory: Path,
    *,
    prefix: str = "camera_",
    suffix: str = ".jpg",
    keep: int = STILL_KEEP,
) -> list[Path]:
    """Keep the newest stills; delete the rest. Never touches other files."""
    if not directory.is_dir():
        return []
    files = sorted(
        [
            p
            for p in directory.iterdir()
            if p.is_file() and p.name.startswith(prefix) and p.name.endswith(suffix)
        ],
        key=lambda p: p.name,
        reverse=True,
    )
    removed: list[Path] = []
    for path in files[keep:]:
        try:
            path.unlink()
            removed.append(path)
        except OSError:
            pass
    return removed
