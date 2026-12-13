"""Overseer unit constants, LOD/mesh metrics, caste bands, and shader validation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

CASTES = ("warden", "stalker", "harvester", "sanitizer", "tripwire")
PARTS = ("head",)
CASTE_COLOR = {
    "warden": "#a78bfa",
    "stalker": "#e879f9",
    "harvester": "#8fd3ff",
    "sanitizer": "#f2c56b",
    "tripwire": "#7ee0c8",
}
# Additional built-in castes rendered in the warden 3D bucket while keeping
# their own caste colour on instances and HUD rows.
EXTRA_CASTE_COLOR = {
    "cryptarch": "#e040fb",
    "interceptor": "#00e5ff",
}
# Eye lenses (GAP.md item 1): caste colour; a fetching Harvester's eyes turn
# #2fc4ff, and red is only for a unit engaged on a real threat.
LENS_COLOR = {
    "warden": "#a473f0",
    "stalker": "#e879f9",
    "harvester": "#8fd3ff",
    "sanitizer": "#f2c56b",
    "tripwire": "#7ee0c8",
}
EYE_FETCHING = "#2fc4ff"
EYE_THREAT = "#ff2a3c"
# Pass F SPEC 2.4 / 7: draw scale is caste scale × SCALE_K, with
# SCALE_K = clamp(sqrt(30 / n_inside), 0.64, 1.0). Pass E heads are
# authored in metres (pod length 2.0 m), so UNIT_MESH_SCALE is 1.
# The pre-Pass-F BAND-SPEC OVERVIEW_SCALE × 1.31 chat-off multiplier
# (warden 1.64, harvester 1.70) is not used: at 100 units it drew
# bodies ~2.6-3.0× too large versus the DESIGN renders (caste × 0.64).
UNIT_MESH_SCALE = 1.0
LOD0_PX = 180.0
LOD1_PX = 60.0
HYST = 0.15
FOV_DEG = 35.0
# Chosen so 18 m at 35 mm on a 1306 px plate projects about 180 px.
UNIT_WORLD_H = 1.56
PARTICLE_BUDGET = 520
MOTE_FRACTION = 0.40
# orb 5 (core, filaments, 2 shells, one ornament draw for three rings
# plus beads), sources 2, tentacles 3, lanes, perimeter, conduits,
# particles, glyphs, 1 star draw (three parallax layers instanced)
SCENE_FIXED_DRAW = 23
MAX_UNIT_DRAW = 6  # 3 LOD x (1 head + 1 tentacle); tentacles stay in the fixed count
MAX_TRIS = 300_000

# Caste bands (Iris BAND-SPEC.md, Nov 9). Spec space is +Z up; the scene is
# +Y up, so spec (x, y, z) draws at (x, z, -y). Values are the spec's fitted
# starting values. caste: (base radius, lane gap, tilt_x, tilt_y, height, lap s)
BAND_SPEC: dict[str, tuple[float, float, float, float, float, float]] = {
    "sanitizer": (3.6, 1.00, 0.30, 0.08, 0.9, 60.0),
    "warden": (7.95, 1.25, -0.16, 0.26, -0.5, 90.0),
    "harvester": (15.2, 1.35, 0.10, -0.18, 0.4, 120.0),
}
BAND_OF_CASTE = {
    "sanitizer": "sanitizer",
    "warden": "warden",
    "stalker": "warden",
    "harvester": "harvester",
}
PERIMETER_MIN = 44.0  # Pass F picket / tripwire outer
PERIMETER_MARGIN = 10.0
SOURCE_PAST_PERIMETER = 1.0  # sources at r 45
TRIPWIRE_LAP_S = 180.0
TRIPWIRE_Y = 0.25
MAX_OVERSEER_UNITS = 128

# Front tentacle reach: one pair per open harvest fetch, capped at the
# three front pairs the close-up mesh has.
MAX_REACH_PAIRS = 3
OPEN_FETCH_STATUSES = frozenset({"active", "extracting", "sanitizing"})

# Hive activity for the starfield drift: open requests, saturating at this many.
ACTIVITY_FULL_REQUESTS = 3

CASTE_MIX = (
    ("warden", 0.34),
    ("harvester", 0.36),
    ("sanitizer", 0.12),
    ("tripwire", 0.12),
    ("stalker", 0.06),
)
SWARM_RINGS = (5.0, 10.0, 16.0, 23.0)


def asset_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "assets" / "sentinel" / "overseer"


def load_mesh_report(path: Path | None = None) -> dict[int, dict[str, Any]]:
    report_path = path or (asset_dir() / "export_report.json")
    rows = json.loads(report_path.read_text())
    by_lod: dict[int, dict[str, Any]] = {}
    for row in rows:
        parts = {}
        raw = row.get("tris_by_part") or {}
        for name, count in raw.items():
            # lod0_hull -> hull
            part = name.split("_", 1)[-1]
            if name.endswith("_head"):
                part = "head"
            elif name.endswith("_tentacle"):
                part = "tentacle"
            elif name.endswith("_hull"):
                part = "hull"
            elif name.endswith("_emissive"):
                part = "emissive"
            elif name.endswith("_lens"):
                part = "lens"
            parts[part] = int(count)
        by_lod[int(row["lod"])] = {
            "tris": int(row["tris"]), "parts": parts, "target": int(row["target"]),
            "strands": int(row.get("strands") or 0),
        }
    return by_lod


def projected_height_px(distance: float, viewport_h: float = 1306.0, scale: float = 1.0) -> float:
    d = max(0.1, float(distance))
    half = math.tan(math.radians(FOV_DEG) / 2.0)
    return (UNIT_WORLD_H * float(scale) * float(viewport_h)) / (d * 2.0 * half)


def choose_lod(height_px: float, prev_lod: int | None = None) -> int:
    enter0 = LOD0_PX * (1 + HYST)
    leave0 = LOD0_PX * (1 - HYST)
    enter1 = LOD1_PX * (1 + HYST)
    leave1 = LOD1_PX * (1 - HYST)
    if prev_lod is None:
        if height_px > LOD0_PX:
            return 0
        if height_px > LOD1_PX:
            return 1
        return 2
    lod = prev_lod
    if lod == 0:
        if height_px < leave0:
            lod = 2 if height_px < leave1 else 1
    elif lod == 1:
        if height_px > enter0:
            lod = 0
        elif height_px < leave1:
            lod = 2
    else:
        if height_px > enter0:
            lod = 0
        elif height_px > enter1:
            lod = 1
    return lod


def claw_open(state: str | None) -> float:
    s = str(state or "").upper()
    if "ENGAGED_DEFENSE" in s or s.endswith("DEFENSE"):
        return 0.85
    if "ENGAGED" in s or "VECTORING" in s or "PURSUIT" in s:
        return 0.7
    if "QUARANTIN" in s:
        return 0.3
    if "HARVEST" in s or "CARRY" in s:
        return 0.2
    if "PATROL" in s or not s or s == "IDLE":
        return 0.45
    return 0.45


def tentacle_speed(state: str | None) -> float:
    """GPU tentacle wave speed from real unit activity. Idle sways; busy curls faster."""
    s = str(state or "").upper()
    if "EMP" in s or "HALT" in s:
        return 0.05
    if "ENGAGED_DEFENSE" in s or s.endswith("DEFENSE"):
        return 2.5
    if "ENGAGED" in s or "VECTORING" in s or "PURSUIT" in s:
        return 2.2
    if "HARVEST" in s or "CARRY" in s or "RETURNING" in s:
        return 1.8
    if "QUARANTIN" in s:
        return 1.1
    if "PATROL" in s or not s or s == "IDLE":
        return 0.55
    return 0.55


def _patrolling(state: object) -> bool:
    # Only units the hive reports as idle; a missing state keeps its own position.
    s = str(state or "").upper()
    return s in {"IDLE", "DOCKED"} or "PATROL" in s


def band_layout(counts: dict[str, int]) -> dict[str, Any]:
    """Lane count, radii and perimeter from units per caste (spec scaling rule)."""
    bands: list[dict[str, Any]] = []
    width_h = 0.0
    radius_h = 0.0
    for band, (base, gap, tx, ty, height, lap) in BAND_SPEC.items():
        n = sum(c for caste, c in counts.items() if BAND_OF_CASTE.get(caste) == band)
        lanes = max(2, min(4, math.ceil(n / 12) if n else 2))
        radius = base + 1.1 * math.sqrt(max(n, 1))
        width = (lanes - 1) * gap
        if band == "harvester":
            radius_h, width_h = radius, width
        lane_rows = []
        for i in range(lanes):
            off = i - (lanes - 1) / 2.0
            omega = (2.0 * math.pi / lap) * (1.0 + 0.08 * (lanes - 1 - i) / (lanes - 1))
            lane_rows.append(
                {"r": round(radius + off * gap, 4), "z": round(off * 0.25, 4), "omega": omega}
            )
        bands.append({
            "caste": band, "units": n, "lanes": lane_rows, "radius": round(radius, 4),
            "width": round(width, 4), "tilt_x": tx, "tilt_y": ty, "height": height,
            "color": CASTE_COLOR[band],
        })
    perimeter = max(PERIMETER_MIN, radius_h + width_h / 2.0 + PERIMETER_MARGIN)
    return {
        "bands": bands,
        "perimeter": round(perimeter, 4),
        "sourceRadius": round(perimeter + SOURCE_PAST_PERIMETER, 4),
    }


def band_point(
    band: dict[str, Any], lane: dict[str, Any], theta: float
) -> tuple[float, float, float]:
    """Scene position of angle theta on one lane: Rx(tilt_x) * Ry(tilt_y), then height."""
    x, y, z = math.cos(theta) * lane["r"], math.sin(theta) * lane["r"], lane["z"]
    cy, sy = math.cos(band["tilt_y"]), math.sin(band["tilt_y"])
    x, z = x * cy + z * sy, -x * sy + z * cy
    cx, sx = math.cos(band["tilt_x"]), math.sin(band["tilt_x"])
    y, z = y * cx - z * sx, y * sx + z * cx
    return (x, z + band["height"], -y)


def _orbit(
    tilt_x: float, tilt_y: float, height: float, lane: dict[str, Any], theta: float
) -> list[float]:
    """[tilt_x, tilt_y, height, r, z, omega, theta]: the view moves a lane unit itself.

    band_point(band, lane, theta + omega * dt) is where the unit is dt seconds after
    this snapshot, so the view needs a new frame only when something else changes.
    """
    return [
        float(tilt_x), float(tilt_y), float(height),
        float(lane["r"]), float(lane["z"]), float(lane["omega"]),
        round(math.fmod(theta, 2.0 * math.pi), 6),
    ]


def place_band_units(
    units: list[dict[str, Any]], snapshot_ts: float | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Put idle units on their caste lane; working units keep their hive position.

    Lanes: units in a band are dealt round-robin in id order (creation order),
    evenly spaced, lanes interleaved, inner lanes lap 8% faster. Position is a
    pure function of the snapshot clock, so laps stay continuous between polls
    and the view extrapolates along the tangent velocity it is given.
    """
    t = float(snapshot_ts or 0.0)
    counts: dict[str, int] = {}
    for u in units:
        caste = str(u.get("caste") or "").lower()
        counts[caste] = counts.get(caste, 0) + 1
    layout = band_layout(counts)
    by_band = {b["caste"]: b for b in layout["bands"]}
    members: dict[str, list[int]] = {}
    tripwires: list[int] = []
    for idx, u in enumerate(units):
        caste = str(u.get("caste") or "").lower()
        if caste == "tripwire":
            tripwires.append(idx)
        elif caste in BAND_OF_CASTE:
            members.setdefault(BAND_OF_CASTE[caste], []).append(idx)
    out = [dict(u) for u in units]

    def put(
        idx: int,
        pos: tuple[float, float, float],
        vel: tuple[float, float, float],
        orbit: list[float],
    ) -> None:
        row = out[idx]
        if not _patrolling(row.get("state")):
            return
        row["position"] = [round(c, 4) for c in pos]
        row["velocity"] = [round(c, 4) for c in vel]
        speed = math.hypot(vel[0], vel[2])
        if speed > 1e-6:
            row["heading"] = [vel[0] / speed, 0.0, vel[2] / speed]
        row["orbit"] = orbit

    for band_id, idxs in members.items():
        band = by_band[band_id]
        lanes = band["lanes"]
        order = sorted(idxs, key=lambda k: str(units[k].get("unit_id") or ""))
        per_lane = [order[i :: len(lanes)] for i in range(len(lanes))]
        for i, lane_units in enumerate(per_lane):
            k = len(lane_units)
            if not k:
                continue
            lane = lanes[i]
            phase = i * 2.0 * math.pi / (k * len(lanes))
            for j, idx in enumerate(lane_units):
                theta = phase + 2.0 * math.pi * j / k + lane["omega"] * t
                a = band_point(band, lane, theta)
                b = band_point(band, lane, theta + 1e-3)
                vel = tuple((bb - aa) / 1e-3 * lane["omega"] for aa, bb in zip(a, b, strict=True))
                orbit = _orbit(band["tilt_x"], band["tilt_y"], band["height"], lane, theta)
                put(idx, a, vel, orbit)  # type: ignore[arg-type]
    n_trip = len(tripwires)
    if n_trip:
        r = layout["perimeter"]
        omega = 2.0 * math.pi / TRIPWIRE_LAP_S
        order = sorted(tripwires, key=lambda k: str(units[k].get("unit_id") or ""))
        for j, idx in enumerate(order):
            theta = 0.3 + 2.0 * math.pi * j / n_trip + omega * t
            pos = (math.cos(theta) * r, TRIPWIRE_Y, -math.sin(theta) * r)
            vel = (-math.sin(theta) * r * omega, 0.0, -math.cos(theta) * r * omega)
            ring = {"r": r, "z": 0.0, "omega": omega}
            put(idx, pos, vel, _orbit(0.0, 0.0, TRIPWIRE_Y, ring, theta))
    return out, layout


def apply_tentacle_layout(units: list[dict[str, Any]]) -> None:
    """lenMul and kappa from the unit's lane gap and radius (SPEC 4.2 / 5.2)."""
    from collections import defaultdict

    from arelis.ui.overseer_curves import lane_len_mul

    lanes: dict[tuple[float, float], list[int]] = defaultdict(list)
    for i, u in enumerate(units):
        orb = u.get("orbit")
        if isinstance(orb, (list, tuple)) and len(orb) >= 4:
            lanes[(round(float(orb[3]), 4), round(float(orb[2]), 4))].append(i)
        else:
            u.setdefault("lenMul", 1.0)
            u.setdefault("kappa", 0.0)
    for (radius, _height), idxs in lanes.items():
        gap = (2.0 * math.pi * max(radius, 0.1)) / max(len(idxs), 1)
        for i in idxs:
            scale = float(units[i].get("scale") or 1.0)
            units[i]["lenMul"] = round(lane_len_mul(gap, scale), 4)
            units[i]["kappa"] = round((1.0 / max(radius, 0.1)) * scale, 5)


def open_fetch_counts(
    units: list[dict[str, Any]] | None = None,
    nodes: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Open harvest fetches per unit id, from the snapshot only.

    The hive spawns one harvest_target node per fetch (metadata.unit_id names
    the unit) and removes it when the result is back, so an open node is an
    open request. A unit whose target_node_id points at an open node also
    counts it once.
    """
    open_nodes: dict[str, str] = {}
    per_unit: dict[str, set[str]] = {}
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        if str(node.get("kind") or "").lower() != "harvest_target":
            continue
        if str(node.get("status") or "active").lower() not in OPEN_FETCH_STATUSES:
            continue
        nid = str(node.get("node_id") or "")
        raw_meta = node.get("metadata")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        owner = str(meta.get("unit_id") or "")
        if nid:
            open_nodes[nid] = owner
        if owner:
            per_unit.setdefault(owner, set()).add(nid or f"anon-{len(per_unit)}")
    for unit in units or []:
        if not isinstance(unit, dict):
            continue
        uid = str(unit.get("unit_id") or "")
        tid = str(unit.get("target_node_id") or "")
        if uid and tid and tid in open_nodes:
            per_unit.setdefault(uid, set()).add(tid)
    return {uid: len(ids) for uid, ids in per_unit.items()}


def unit_fetching(unit: dict[str, Any]) -> bool:
    """A unit with an open harvest request, or one the hive reports harvesting."""
    state = str(unit.get("state") or "").upper()
    return int(unit.get("open_fetches") or 0) > 0 or state == "ENGAGED_HARVEST"


def view_scale(unit: dict[str, Any], scale_k: float | None = None) -> float:
    """Pass F draw scale: caste scale × SCALE_K (SPEC 2.4).

    Not the hive tier scale, and not the pre-Pass-F BAND-SPEC overview
    sizes. SCALE_K is the layout factor (floor 0.64). A missing factor
    is treated as 1.0 (one unit, or a test that did not pass layout).
    """
    from arelis.ui.overseer_freeflow import CASTES as FREEFLOW_CASTES
    from arelis.ui.overseer_freeflow import KMIN

    caste = str(unit.get("caste") or "warden").lower()
    caste_cfg: Any = FREEFLOW_CASTES.get(caste) or FREEFLOW_CASTES["warden"]
    base = float(caste_cfg["scale"])
    if scale_k is None:
        raw = unit.get("scaleK", unit.get("scale_k"))
        scale_k = 1.0 if raw is None else float(raw)
    k = max(float(KMIN), min(1.0, float(scale_k)))
    return round(base * k * UNIT_MESH_SCALE, 4)


def eye_color(unit: dict[str, Any], caste: str) -> str:
    state = str(unit.get("state") or "").upper()
    if "ENGAGED_DEFENSE" in state:
        return EYE_THREAT
    if caste == "harvester" and unit_fetching(unit):
        return EYE_FETCHING
    return LENS_COLOR[caste]


def hive_activity(fetches: dict[str, int]) -> float:
    """0 when idle up to 1 at ACTIVITY_FULL_REQUESTS open requests."""
    return round(min(1.0, sum(fetches.values()) / ACTIVITY_FULL_REQUESTS), 4)


def unit_engaged_defense(unit: dict[str, Any]) -> bool:
    return "ENGAGED_DEFENSE" in str(unit.get("state") or "").upper()


def unit_engaged(unit: dict[str, Any]) -> bool:
    return "ENGAGED" in str(unit.get("state") or "").upper()


def threat_is_open(units: list[dict[str, Any]] | None, nodes: list[dict[str, Any]] | None) -> bool:
    if any(unit_engaged_defense(u) for u in units or [] if isinstance(u, dict)):
        return True
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        if str(node.get("kind") or "").lower() == "threat":
            return True
    return False


def apply_lod_policy(
    assigned: list[dict[str, Any]], selected_id: str | None = None
) -> list[dict[str, Any]]:
    """LOD1 for fetchers, engaged units and the focused unit; LOD0 only in close-up.

    choose_lod already promotes to LOD0 when the projected height is large enough.
    This only lifts overview (LOD2) units that must stay detailed, and never
    forces the nearest 16 to LOD1.
    """
    focus = str(selected_id or "")
    out = []
    for u in assigned:
        row = dict(u)
        lod = int(row.get("lod", 2))
        uid = str(row.get("unit_id") or "")
        must = unit_fetching(row) or unit_engaged(row) or (focus and uid == focus)
        if must and lod == 2:
            row["lod"] = 1
        if must and int(row["lod"]) >= 1:
            row["lod_forced"] = 1
        out.append(row)
    return out


def orb_energy(tok_rate: float) -> float:
    """0.3 idle floor to 1.0 at 60 tok/s. Never faked."""
    rate = max(0.0, float(tok_rate or 0.0))
    return round(0.3 + 0.7 * min(1.0, rate / 60.0), 4)


def memory_from_last_chat(snap: dict[str, Any] | None) -> int:
    """Memories still in context from before chat was suspended. 0 if unknown."""
    if not isinstance(snap, dict):
        return 0
    raw_metrics = snap.get("metrics")
    metrics: dict[str, Any] = raw_metrics if isinstance(raw_metrics, dict) else {}
    for src in (snap, metrics):
        for key in ("memories_in_context", "memory_count", "context_memories"):
            v = src.get(key)
            if isinstance(v, int):
                return max(0, v)
            if isinstance(v, list):
                return len(v)
            if isinstance(v, float):
                return max(0, int(v))
    return 0


def tools_running(snap: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Running tools from the snapshot only. Empty when nothing is running."""
    if not isinstance(snap, dict):
        return []
    raw = snap.get("tools_running")
    if raw is None and isinstance(snap.get("metrics"), dict):
        raw = snap["metrics"].get("tools_running")
    if isinstance(raw, int):
        return [{"id": f"tool-{i}", "elapsed": 0.0, "timeout": 0.0} for i in range(max(0, raw))]
    out: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for i, row in enumerate(raw):
            if isinstance(row, str):
                out.append({"id": row, "elapsed": 0.0, "timeout": 0.0})
                continue
            if not isinstance(row, dict):
                continue
            timeout = float(row.get("timeout") or 0.0)
            elapsed = float(row.get("elapsed") or 0.0)
            out.append({
                "id": str(row.get("id") or row.get("name") or f"tool-{i}"),
                "elapsed": elapsed,
                "timeout": timeout,
            })
    return out


def srgb_to_linear(color: str) -> tuple[float, float, float]:
    """Convert an #rrggbb sRGB colour to linear light."""
    c = str(color or "").lstrip("#")
    if len(c) < 6:
        return (0.0, 0.0, 0.0)
    rgb = (int(c[0:2], 16) / 255.0, int(c[2:4], 16) / 255.0, int(c[4:6], 16) / 255.0)
    return tuple(round(ch ** 2.2, 6) for ch in rgb)  # type: ignore[return-value]


def heading_deg(heading: Any) -> float:
    if isinstance(heading, (int, float)):
        return float(heading) * 180.0 / math.pi
    if isinstance(heading, (list, tuple)) and len(heading) >= 3:
        return math.degrees(math.atan2(float(heading[2]), float(heading[0])))
    if isinstance(heading, (list, tuple)) and len(heading) >= 2:
        return math.degrees(math.atan2(float(heading[1]), float(heading[0])))
    return 0.0


def snapshot_units(snap: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not snap or not isinstance(snap, dict):
        return []
    if snap.get("demo") or snap.get("scenario") or snap.get("theater"):
        return []
    out = []
    for u in snap.get("units") or []:
        if not u or not u.get("unit_id"):
            continue
        if u.get("demo") or u.get("synthetic") or u.get("scenario"):
            continue
        out.append(u)
    return out


def layout_swarm(n: int = 100) -> list[dict[str, Any]]:
    """Approved caste mix on the 5/10/16/23 m rings."""
    labels: list[str] = []
    for caste, frac in CASTE_MIX:
        labels.extend([caste] * round(n * frac))
    while len(labels) < n:
        labels.append("warden")
    labels = labels[:n]
    units = []
    for i, caste in enumerate(labels):
        ring = SWARM_RINGS[i % len(SWARM_RINGS)]
        ang = (2.0 * math.pi * i) / max(1, n) + (i % 4) * 0.15
        units.append({
            "unit_id": f"{caste[:3].upper()}-{i:03d}",
            "caste": caste,
            "position": [ring * math.cos(ang), 0.4, ring * math.sin(ang)],
            "scale": 1.0,
        })
    return units


def clustered_swarm(n: int = 100) -> list[dict[str, Any]]:
    """All units packed near the origin (all-close stress case)."""
    units = []
    for i in range(n):
        units.append({
            "unit_id": f"CL-{i:03d}",
            "caste": CASTES[i % len(CASTES)],
            "position": [0.12 * (i % 10), 0.4, 0.12 * (i // 10)],
            "scale": 1.0,
        })
    return units


def validate_shader_text(name: str, text: str) -> list[str]:
    """Static snippet checks (not a GPU compile)."""
    errors: list[str] = []
    if "void MAIN()" not in text:
        errors.append(f"{name}: missing void MAIN()")
    if text.count("{") != text.count("}"):
        errors.append(f"{name}: unbalanced braces")
    if name in {"hull.vert", "emissive.vert"}:
        if "INSTANCE_DATA" not in text:
            errors.append(f"{name}: missing INSTANCE_DATA")
        if "uTime" not in text:
            errors.append(f"{name}: missing uTime")
    if name == "hull.frag":
        for token in ("uHull", "uRole", "CLEARCOAT_AMOUNT", "EMISSIVE_COLOR"):
            if token not in text:
                errors.append(f"{name}: missing {token}")
    if name == "tentacle.vert":
        for token in (
            "texelFetch", "INSTANCE_DATA", "VIEWPROJECTION_MATRIX", "rotation-minimising",
        ):
            if token not in text:
                errors.append(f"{name}: missing {token}")
    if name == "rim_hull.frag":
        for token in ("EMISSIVE_COLOR", "wearGain", "lipGain", "VAR_WORLD_NORMAL"):
            if token not in text:
                errors.append(f"{name}: missing {token}")
    return errors


def validate_overseer_shaders(asset_root: Path | None = None) -> list[str]:
    root = asset_root or (asset_dir() / "shaders")
    errors: list[str] = []
    for name in (
        "hull.vert", "hull.frag", "emissive.vert", "emissive.frag", "lens.vert", "lens.frag",
        "rim_hull.vert", "rim_hull.frag", "eye_lens.vert", "eye_lens.frag",
        "emission.vert", "emission_instanced.vert", "emission.frag",
        "orb_shell.vert", "orb_shell.frag",
        "source_node.frag", "tentacle.vert",
    ):
        path = root / name
        if not path.is_file():
            errors.append(f"{name}: missing file")
            continue
        errors.extend(validate_shader_text(name, path.read_text()))
    return errors
