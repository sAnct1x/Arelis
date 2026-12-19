"""Spatial world and Reality shared constants.

Everything in this package stays lightweight so the core app has zero
extra runtime dependency cost.
"""

from __future__ import annotations

# Label only. Reality is not a room. Do not gate on this string.
PHYSICS_ROOM_ID = "physics"
PHYSICS_DISPLAY_NAME = "Reality"
PHYSICS_ALIASES = frozenset(
    {"physics", "reality", "world", "solar-lab", "solar-system"}
)
PHYSICS_PURPOSE = (
    "Reality. True-scale solar system, JPL Horizons ICs, REBOUND, the laws "
    "as they are. Approach and orbit. No landing. Forces and periods come "
    "from the engine; you do not invent them. Earth is a zone on that globe."
)
PHYSICS_G = -9.80665
PHYSICS_STEP_HZ = 120
PHYSICS_MAX_SUBSTEPS = 8
PREFERRED_CAMERA = "HD Pro Webcam C920"

__all__ = [
    "PHYSICS_ALIASES",
    "PHYSICS_DISPLAY_NAME",
    "PHYSICS_G",
    "PHYSICS_MAX_SUBSTEPS",
    "PHYSICS_PURPOSE",
    "PHYSICS_ROOM_ID",
    "PHYSICS_STEP_HZ",
    "PREFERRED_CAMERA",
]
