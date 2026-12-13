"""Overseer LOD/triangle budgeting, instancing buckets, frame builder, and timelines."""

from __future__ import annotations

import math
from typing import Any

from arelis.ui.overseer_camera import camera_eye, unit_camera_distance
from arelis.ui.overseer_conduits import build_conduits
from arelis.ui.overseer_sources import (
    active_harvest_sources,
    build_glyph_trails,
    build_source_nodes,
    harvest_target_of,
    orb_state,
    source_open_counts,
)
from arelis.ui.overseer_units import (
    CASTE_COLOR,
    CASTES,
    EXTRA_CASTE_COLOR,
    EYE_THREAT,
    LENS_COLOR,
    MAX_OVERSEER_UNITS,
    MAX_REACH_PAIRS,
    MAX_TRIS,
    MAX_UNIT_DRAW,
    MOTE_FRACTION,
    PARTICLE_BUDGET,
    PARTS,
    SCENE_FIXED_DRAW,
    apply_lod_policy,
    apply_tentacle_layout,
    choose_lod,
    claw_open,
    eye_color,
    heading_deg,
    hive_activity,
    load_mesh_report,
    open_fetch_counts,
    projected_height_px,
    tentacle_speed,
    threat_is_open,
    unit_engaged,
    unit_engaged_defense,
    unit_fetching,
    view_scale,
)

# What the view derives itself between frames: a lane unit's place and heading
# (from its orbit) and a glyph trail's age (from its first sight).
_ORBIT_MOTION = frozenset({"x", "y", "z", "vx", "vy", "vz", "heading_deg"})


def part_tris(lod: int, report: dict[int, dict[str, Any]]) -> int:
    row = report.get(int(lod)) or {}
    parts = row.get("parts") or {}
    head = int(parts.get("head") or 0)
    tent = int(parts.get("tentacle") or 0)
    strands = int(row.get("strands") or 0)
    if head or tent:
        return head + strands * tent
    return sum(int(parts.get(part) or 0) for part in PARTS)


def assigned_tris(units: list[dict[str, Any]], report: dict[int, dict[str, Any]]) -> int:
    total = 0
    for u in units:
        if u.get("culled"):
            continue
        total += part_tris(int(u.get("lod", 2)), report)
    return total


def enforce_budget(
    assigned: list[dict[str, Any]],
    report: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Demote smallest on-screen units, then cull, until unit tris fit MAX_TRIS."""
    rows = [dict(u) for u in assigned]
    for row in rows:
        row["culled"] = bool(row.get("culled"))
        row["lod"] = int(row.get("lod", 1))

    def key(row: dict[str, Any]) -> tuple[float, str]:
        return (float(row.get("height_px") or 0.0), str(row.get("unit_id") or ""))

    def protected(row: dict[str, Any]) -> bool:
        # Fetchers, engaged and focused units stay at least at LOD1.
        return bool(row.get("lod_forced")) or unit_fetching(row) or unit_engaged(row)

    while assigned_tris(rows, report) > MAX_TRIS:
        demote = [
            u for u in rows
            if not u["culled"] and int(u["lod"]) < 2
            and not (protected(u) and int(u["lod"]) == 1)
        ]
        if not demote:
            break
        demote.sort(key=key)
        demote[0]["lod"] = int(demote[0]["lod"]) + 1
    while assigned_tris(rows, report) > MAX_TRIS:
        visible = [u for u in rows if not u["culled"]]
        if not visible:
            break
        visible.sort(key=key)
        visible[0]["culled"] = True
    return rows


def assign_lods(
    units: list[dict[str, Any]],
    camera_distance: float,
    viewport_h: float = 1306.0,
    prev: dict[str, int] | None = None,
    pitch: float | None = None,
    target: tuple[float, float, float] | None = None,
) -> list[dict[str, Any]]:
    prev = prev or {}
    eye = camera_eye(camera_distance, pitch, target=target)
    assigned = []
    for u in units:
        uid = str(u.get("unit_id") or "")
        scale = float(u.get("scale") or 1.0)
        dist = unit_camera_distance(u, eye)
        height = projected_height_px(dist, viewport_h, scale)
        lod = choose_lod(height, prev.get(uid))
        row = dict(u)
        row["lod"] = lod
        row["height_px"] = height
        row["view_distance"] = dist
        row["culled"] = False
        assigned.append(row)
    return assigned


def bucket_key(caste: str, lod: int) -> str:
    return f"{caste}:{int(lod)}"


def build_buckets(units: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    buckets: dict[str, list[dict[str, Any]]] = {
        f"{c}:{lod}": [] for c in CASTES for lod in (0, 1, 2)
    }
    for i, u in enumerate(units):
        if u.get("culled"):
            continue
        raw_caste = str(u.get("caste") or "warden").lower()
        caste = raw_caste if raw_caste in CASTE_COLOR else "warden"
        display_color = (
            CASTE_COLOR.get(raw_caste)
            or EXTRA_CASTE_COLOR.get(raw_caste)
            or CASTE_COLOR[caste]
        )
        display_lens = (
            LENS_COLOR.get(raw_caste)
            or EXTRA_CASTE_COLOR.get(raw_caste)
            or LENS_COLOR[caste]
        )
        lod = int(u.get("lod", 1))
        lod = 0 if lod < 0 else 2 if lod > 2 else lod
        pos = u.get("position") or [u.get("x") or 0, u.get("y") or 0, u.get("z") or 0]
        x, y, z = float(pos[0]), float(pos[1]), float(pos[2] if len(pos) > 2 else 0)
        vel = u.get("velocity")
        if isinstance(vel, (list, tuple)) and len(vel) >= 3:
            vx, vy, vz = float(vel[0]), float(vel[1]), float(vel[2])
        else:
            vx = float(u.get("vx") or 0.0)
            vy = float(u.get("vy") or 0.0)
            vz = float(u.get("vz") or 0.0)
        state = str(u.get("state") or "")
        limp = 1.0 if "EMP" in state.upper() or "HALT" in state.upper() else 0.0
        raw_scale = u.get("scale")
        scale = float(raw_scale) if raw_scale is not None else 0.36
        dim = 0.2 if u.get("threat_dim") else 1.0
        tgt = u.get("harvest_target")
        target = None
        if isinstance(tgt, (list, tuple)) and len(tgt) >= 3:
            target = [float(tgt[0]), float(tgt[1]), float(tgt[2])]
        buckets[bucket_key(caste, lod)].append(
            {
                "unit_id": u.get("unit_id"),
                "caste": caste,
                "lod": lod,
                "index": int(u.get("unit_index") or i),
                "x": x,
                "y": y,
                "z": z,
                "vx": vx,
                "vy": vy,
                "vz": vz,
                "heading_deg": heading_deg(u.get("heading")),
                "scale": scale,
                "color": display_color,
                "lens": display_lens,
                "eye": eye_color(u, caste) if raw_caste in CASTE_COLOR else display_lens,
                "phase": float(u.get("phase") or (i * 1.7)),
                "claw": claw_open(state),
                "limp": limp,
                "speed": tentacle_speed(state),
                "reach": max(0, min(MAX_REACH_PAIRS, int(u.get("open_fetches") or 0))),
                "dim": dim,
                "eyeGain": 1.0,
                "threatMix": 1.0 if unit_engaged_defense(u) else 0.0,
                "target": target,
                "state": state,
                "lenMul": float(u.get("lenMul") or 1.0),
                "kappa": float(u.get("kappa") or 0.0),
                "eyeMul": (
                    0.1 if limp
                    else 0.0 if "DOCKED" in state.upper()
                    else 2.9 if eye_color(u, caste) == EYE_THREAT
                    else 1.0
                ),
                "open_fetches": int(u.get("open_fetches") or 0),
            }
        )
        if u.get("orbit"):
            buckets[bucket_key(caste, lod)][-1]["orbit"] = list(u["orbit"])
    return buckets


def scene_key(frame: dict[str, Any]) -> dict[str, Any]:
    """The part of a frame the view cannot work out on its own.

    Two polls with equal keys draw the same scene, so the second needs no
    applyFrame: idle lane units keep moving from their orbit in the view.
    """
    buckets = {}
    for key, rows in (frame.get("buckets") or {}).items():
        out = []
        for row in rows:
            orbit = row.get("orbit")
            if orbit:
                row = {k: v for k, v in row.items() if k not in _ORBIT_MOTION}
                row["orbit"] = orbit[:6]
            out.append(row)
        buckets[key] = out
    trails = [
        {k: v for k, v in t.items() if k != "age_s"} for t in frame.get("glyphTrails") or []
    ]
    rest = {
        k: v
        for k, v in frame.items()
        if k not in ("units", "prevLods", "buckets", "glyphTrails")
    }
    return {**rest, "buckets": buckets, "glyphTrails": trails}


def budget_from_buckets(
    buckets: dict[str, list[dict[str, Any]]],
    report: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    lod_counts = {0: 0, 1: 0, 2: 0}
    tris = 0
    unit_draw = 0
    active = []
    lod_used = {0: False, 1: False, 2: False}
    for caste in CASTES:
        for lod in (0, 1, 2):
            rows = buckets.get(bucket_key(caste, lod)) or []
            n = len(rows)
            lod_counts[lod] += n
            if n == 0:
                continue
            per = part_tris(lod, report)
            tris += per * n
            lod_used[lod] = True
            active.append({
                "caste": caste, "lod": lod, "part": "head",
                "count": n, "tris": per * n,
            })
    unit_draw = sum(1 for used in lod_used.values() if used)
    return {
        "unitTris": tris,
        "unitDrawCalls": unit_draw,
        "drawCalls": unit_draw + SCENE_FIXED_DRAW,
        "lodCounts": lod_counts,
        "activeModels": active,
        "withinTriBudget": tris <= MAX_TRIS,
        "withinDrawBudget": unit_draw <= MAX_UNIT_DRAW,
    }


def build_frame(
    units: list[dict[str, Any]],
    camera_distance: float,
    viewport_h: float = 1306.0,
    prev_lods: dict[str, int] | None = None,
    report: dict[int, dict[str, Any]] | None = None,
    target: tuple[float, float, float] | None = None,
    *,
    nodes: list[dict[str, Any]] | None = None,
    fx_events: list[dict[str, Any]] | None = None,
    receipts: list[dict[str, Any]] | None = None,
    snapshot_ts: float | None = None,
    selected_id: str | None = None,
    snap: dict[str, Any] | None = None,
    tok_rate: float = 0.0,
) -> dict[str, Any]:
    mesh_report: dict[int, dict[str, Any]] = (
        report if report is not None else load_mesh_report()
    )
    units = list(units)[:MAX_OVERSEER_UNITS]
    session = None
    if isinstance(snap, dict):
        session = snap.get("_freeflow_session")
    if session is not None:
        session.sync(units, snap, now=snapshot_ts)
        layout = session.frame_extras(snap)
    else:
        from arelis.ui.overseer_freeflow import layout_static, resolve_egress_muted

        layout = layout_static(len(units))
        layout["egressMuted"] = resolve_egress_muted(snap)
        layout["gates"] = []
        layout["links"] = []
        layout["memoryMotes"] = []
        layout["toolSparks"] = []
        # Keep incoming positions. Band orbits no longer place the swarm.
    fetches = open_fetch_counts(units, nodes)
    threat_open = threat_is_open(units, nodes)
    opens = source_open_counts(units, nodes)
    source_nodes, source_labels = build_source_nodes(opens, radius=layout["sourceRadius"])
    scale_k = float(layout.get("scaleK") if layout.get("scaleK") is not None else 1.0)
    for i, u in enumerate(units):
        u["open_fetches"] = fetches.get(str(u.get("unit_id") or ""), 0)
        u["scaleK"] = scale_k
        u["scale"] = view_scale(u, scale_k)
        u["unit_index"] = i
        u["threat_dim"] = bool(threat_open and not unit_engaged_defense(u))
        tgt = harvest_target_of(u, layout["sourceRadius"])
        if tgt:
            u["harvest_target"] = tgt
    apply_tentacle_layout(units)
    assigned = assign_lods(units, camera_distance, viewport_h, prev_lods, target=target)
    assigned = apply_lod_policy(assigned, selected_id=selected_id)
    assigned = enforce_budget(assigned, mesh_report)
    buckets = build_buckets(assigned)
    budget = budget_from_buckets(buckets, mesh_report)
    source_active = active_harvest_sources(assigned, nodes)
    conduits = build_conduits(
        assigned,
        nodes=nodes,
        fx_events=fx_events,
        active_sources=source_active,
        source_radius=layout["sourceRadius"],
    )
    glyph_trails = build_glyph_trails(receipts, snapshot_ts)
    prev = {str(u.get("unit_id")): int(u["lod"]) for u in assigned if not u.get("culled")}
    for u in assigned:
        if u.get("culled"):
            prev[str(u.get("unit_id"))] = int(u["lod"])
    orb = orb_state(snap, tok_rate)
    return {
        "units": assigned,
        "buckets": buckets,
        "budget": budget,
        "prevLods": prev,
        "conduits": conduits,
        "sourceLabels": source_labels,
        "sourceNodes": source_nodes,
        "activeSources": sorted(source_active),
        "glyphTrails": glyph_trails,
        "bands": layout.get("bands") or [],
        "perimeter": layout.get("perimeter", 44.0),
        "hiveActivity": hive_activity(fetches),
        "threatOpen": threat_open,
        "orb": orb,
        "egressMuted": bool(layout.get("egressMuted")),
        "gates": layout.get("gates") or [],
        "links": layout.get("links") or [],
        "memoryMotes": layout.get("memoryMotes") or [],
        "toolSparks": layout.get("toolSparks") or [],
        "barrier": layout.get("barrier") or {"cx": 0.0, "cy": 0.5, "cz": 0.0, "a": 38.0, "h": 13.0},
        "fieldEdge": layout.get("fieldEdge") or [],
        "insideCap": layout.get("insideCap"),
        "scaleK": layout.get("scaleK"),
    }


def out_cubic(t: float) -> float:
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return 1.0 - (1.0 - t) ** 3


def in_out_sine(t: float) -> float:
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return 0.5 - 0.5 * math.cos(math.pi * t)


def bezier(
    p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], t: float
) -> tuple[float, float]:
    u = 1.0 - t
    return (
        u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
        u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1],
    )


def _span(ms: float, start: float, end: float) -> float:
    if end <= start:
        return 1.0 if ms >= end else 0.0
    return max(0.0, min(1.0, (ms - start) / (end - start)))


def entry_timeline(
    ms: float, *, reduced: bool = False, reversing: bool = False
) -> dict[str, float | bool]:
    if reduced:
        t = _span(ms, 0, 200)
        fade = 0.20
        return {
            "moteRadius": 7.0,
            "moteAlpha": 1.0,
            "fade": fade,
            "edge": t,
            "fill": t * 0.58,
            "reveal": t,
            "moteFlight": t,
            "panelTop": t,
            "panelLeft": t,
            "panelRight": t,
            "panelConsole": t,
            "panelTags": t,
            "inputLive": ms >= 200,
            "duration": 200,
        }
    duration = 500 if reversing else 1600
    fade_end = 500 if reversing else 650
    fade_t = in_out_sine(_span(ms, 0, fade_end))
    fade = 1.0 - fade_t * 0.80
    swell = in_out_sine(_span(ms, 0, 200))
    dim = in_out_sine(_span(ms, 500, 900))
    mote_r = 4.0 + 3.0 * swell
    mote_a = swell * (1.0 - 0.60 * dim)
    if reversing:
        # Exit: panels out first, scene collapses, mote returns.
        panel = 1.0 - out_cubic(_span(ms, 0, 180))
        reveal = 1.0 - out_cubic(_span(ms, 80, 500))
        flight = 1.0 - out_cubic(_span(ms, 0, 500))
        return {
            "moteRadius": 7.0,
            "moteAlpha": 1.0,
            "fade": 0.20 + 0.80 * out_cubic(_span(ms, 0, 500)),
            "edge": reveal,
            "fill": reveal * 0.58,
            "reveal": reveal,
            "moteFlight": flight,
            "panelTop": panel,
            "panelLeft": panel,
            "panelRight": panel,
            "panelConsole": panel,
            "panelTags": panel,
            "inputLive": False,
            "duration": 500,
        }
    return {
        "moteRadius": mote_r,
        "moteAlpha": max(0.0, mote_a) if swell else 0.0,
        "fade": fade,
        "edge": in_out_sine(_span(ms, 200, 700)),
        "fill": out_cubic(_span(ms, 300, 850)) * 0.58,
        "reveal": out_cubic(_span(ms, 300, 1100)),
        "moteFlight": out_cubic(_span(ms, 900, 1350)),
        "panelTop": out_cubic(_span(ms, 950, 1300)),
        "panelLeft": out_cubic(_span(ms, 1050, 1400)),
        "panelRight": out_cubic(_span(ms, 1120, 1470)),
        "panelConsole": out_cubic(_span(ms, 1180, 1530)),
        "panelTags": out_cubic(_span(ms, 1250, 1600)),
        "inputLive": ms >= 1250,
        "duration": duration,
        "moteCloseX": in_out_sine(_span(ms, 900 + 0.6 * 450, 1350)),
    }


def particle_paths(
    units: list[dict[str, Any]],
    *,
    width: float = 2110.0,
    height: float = 1306.0,
    mote: tuple[float, float] = (2064.0, 48.0),
    count: int = PARTICLE_BUDGET,
) -> list[dict[str, Any]]:
    n_mote = round(count * MOTE_FRACTION)
    ends: list[tuple[float, float]] = []
    for u in units:
        pos = u.get("position") or [u.get("x") or 0, u.get("y") or 0]
        # Map a world x,y roughly into the inset so paths have landing targets.
        ends.append((width * 0.5 + float(pos[0]) * 18.0, height * 0.55 - float(pos[1]) * 18.0))
    if not ends:
        ends = [(width * (0.2 + 0.6 * (i / max(1, count - 1))), height * 0.5) for i in range(count)]
    while len(ends) < count:
        ends.extend(ends[: count - len(ends)])
    paths = []
    for i in range(count):
        from_mote = i < n_mote
        if from_mote:
            start = mote
        else:
            gx = (i * 97) % int(width)
            gy = (i * 53) % int(height)
            start = (float(gx), float(gy))
        end = ends[i]
        # Bowed control point.
        mid = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0 - 180.0)
        start_ms = 100.0 + (250.0 * (i / max(1, count - 1)))
        paths.append({
            "fromMote": from_mote, "start": start, "control": mid,
            "end": end, "startMs": start_ms,
        })
    return paths


def particle_position(path: dict[str, Any], ms: float) -> tuple[float, float, float]:
    """Return (x, y, visible 0..1). Flight 520-760 ms after each start, out cubic."""
    local = ms - float(path["startMs"])
    if local < 0:
        return path["start"][0], path["start"][1], 0.0
    t = out_cubic(local / 240.0) if local < 240 else 1.0
    x, y = bezier(tuple(path["start"]), tuple(path["control"]), tuple(path["end"]), t)
    visible = 1.0 if local < 660 else max(0.0, 1.0 - (local - 660) / 80.0)
    return x, y, visible
