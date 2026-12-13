"""Pass F free-flow session driver, scenarios, links, and static layout."""

from __future__ import annotations

import math

import numpy as np

from arelis.ui.overseer_freeflow_model import (
    BAR_A,
    BAR_C,
    BAR_H,
    CASTES,
    DT,
    GATE_R_AP,
    KMIN,
    ORB,
    PERIM,
    SRC_R,
    field_edge_points,
    inside_cap,
    pack_for,
)
from arelis.ui.overseer_freeflow_sim import Sim

FIXTURE = [('sanitizer', 10), ('warden', 18), ('stalker', 8), ('tripwire', 8), ('harvester', 36)]   # 80 units (design hero)


def app_fixture(n):   # shot_passD.py proportions (100 = 16 / 28 / 2 / 44 / 10)
    base = [('sanitizer', 16), ('warden', 28), ('stalker', 2), ('harvester', 44), ('tripwire', 10)]
    out = [(c, max(1, round(k * n / 100))) for c, k in base]; return [(c, k) for c, k in out]


def scenario(T_END=46.0, record_from=0.0, fixture=None, threat=True):
    sim = Sim(fixture or FIXTURE)
    hv = sim.idx['harvester']
    # jobs: arXiv x8, Wikipedia x6, Web x4 dispatched in waves; Horizons idle (its gate stays shut)
    plan = [('arxiv', 6, 0.0, 2.6), ('wikipedia', 6, 1.0, 2.6), ('web', 4, 3.0, 3.0)]
    disp = []; k = 0
    for src, n, t0, dtp in plan:
        for j in range(n): disp.append((t0 + j * dtp, hv[k], src)); k += 1
    # second wave reuses whoever has handed off
    rec = dict(docked=[], t=[], p=[], v=[], bank=[], state=[], sub=[], carry=[], eye=[], gate=[], anim=[], gates=[], threats=[], handoffs=[])
    threat_t = 24.0; engaged = False; last_src = {}
    while sim.t < T_END:
        for td, i, src in list(disp):
            if sim.docked[i]:
                disp.remove((td, i, src)); aw = [j for j in hv if sim.state[j] == 'PATROLLING' and not sim.docked[j] and not any(d[1] == j for d in disp)]
                if aw: disp.append((td, aw[0], src))
                continue
            if sim.t >= td and sim.state[i] == 'PATROLLING': sim.dispatch(i, src); disp.remove((td, i, src))
        for i in hv:                          # a gatherer that handed off goes again 4 s later (same source)
            if i in last_src and sim.state[i] == 'PATROLLING' and not any(d[1] == i for d in disp):
                disp.append((sim.t + 4.0, i, last_src[i]))
        for i in hv:
            if sim.job[i]: last_src[i] = sim.job[i]
        if threat and sim.t >= threat_t and not sim.threats:
            sim.spawn_threat('port-8765', bearing_off=0.12, r0=51.0)
            sim.events.append((round(sim.t, 2), -1, 'THREAT', 'port-8765 UNDER ATTACK'))
        if sim.threats and not engaged and sim.t >= threat_t + 0.8:
            engaged = True
            for i in sim.idx['stalker']: sim.state[i] = 'ENGAGED_DEFENSE'
            g = sim.gates['port-8765']
            trips = sorted(sim.idx['tripwire'], key=lambda i: np.linalg.norm(sim.p[i] - g.c))[:2]
            for i in trips: sim.state[i] = 'VECTORING'
            pk0 = sim.pack[sorted(sim.idx['warden'], key=lambda i: np.linalg.norm(sim.p[i] - g.c))[0]]
            for i in sim.idx['warden']:
                if sim.pack[i] == pk0: sim.state[i] = 'ENGAGED_DEFENSE'; sim.gate[i] = 'port-8765'
        if sim.threats and not sim.threats[0]['alive'] and engaged:
            for i in range(sim.N):
                if sim.state[i] in ('ENGAGED_DEFENSE', 'VECTORING') and sim.caste[i] in ('stalker', 'tripwire', 'warden'):
                    sim.state[i] = 'PATROLLING'; sim.gate[i] = None if sim.caste[i] == 'warden' else sim.gate[i]
            engaged = None
        # sanitizers scan returning payloads (ENGAGED_SANITIZE 'Scanning payload from <source>')
        for i in hv:
            if sim.sub[i] == 'pass_in' and not sim.anim[i].get('_scanned'):
                g = sim.gates[sim.gate[i]]
                free = [s for s in sim.idx['sanitizer'] if sim.state[s] == 'PATROLLING']
                if free:
                    s = min(free, key=lambda s: np.linalg.norm(sim.p[s] - g.c)); sim.state[s] = 'ENGAGED_SANITIZE'; sim.gate[s] = g.id; sim.timer[s] = 0
                sim.anim[i]['_scanned'] = True
        sim.step()
        if sim.t >= record_from:
            rec['docked'].append(sim.docked.copy()); rec['t'].append(sim.t); rec['p'].append(sim.p.copy()); rec['v'].append(sim.v.copy()); rec['bank'].append(sim.bank.copy())
            rec['state'].append(list(sim.state)); rec['sub'].append(list(sim.sub)); rec['carry'].append(sim.carry.copy())
            rec['eye'].append([sim.eye(i) for i in range(sim.N)]); rec['gate'].append(list(sim.gate))
            rec['anim'].append([{k: (v.tolist() if hasattr(v, 'tolist') else v) for k, v in a.items() if not k.startswith('_')} for a in sim.anim])
            rec['gates'].append({g.id: dict(open=g.open, state=g.state, tin=g.traffic_in, tout=g.traffic_out) for g in sim.gates.values()})
            rec['threats'].append([dict(p=T['p'].copy(), alive=T['alive']) for T in sim.threats])
            rec['handoffs'].append(list(sim.handoffs))
    return sim, rec


def jitter_shares(rec, caste):
    P = np.array(rec["present_p"] if rec.get("present_p") else rec["p"])
    dk = np.array(rec["docked"])
    vmax = np.array([max(CASTES[c]["vmax"], CASTES[c].get("sprint", 0)) for c in caste])
    dP = np.diff(P, axis=0)
    sp = np.linalg.norm(dP, axis=2) / DT
    ok = ~dk[1:] & ~dk[:-1]
    tele = (sp > 1.5 * vmax[None, :]) & ok
    a, b = dP[1:], dP[:-1]
    cs = np.sum(a * b, 2) / (np.linalg.norm(a, axis=2) * np.linalg.norm(b, axis=2) + 1e-9)
    zz = (cs < 0.5) & (sp[1:] > 0.5) & ok[1:]
    denom_t = max(int(ok.sum()), 1)
    denom_z = max(int(ok[1:].sum()), 1)
    return {"teleport_share": float(tele.sum() / denom_t), "zigzag_share": float(zz.sum() / denom_z)}


def memory_mote_points(count, radius=2.444):
    n = max(0, min(int(count), 48))
    pts = []
    for k in range(n):
        y = 1.0 - 2.0 * (k + 0.5) / max(n, 1)
        r = math.sqrt(max(0.0, 1.0 - y * y))
        a = 2.399963 * k
        pts.append((r * math.cos(a) * radius, y * radius, r * math.sin(a) * radius))
    return pts


def tool_spark_pose(i, spin_deg, radius=1.352):
    ax = np.array([0.8 * math.sin(2.399963 * i), 1.0, 0.8 * math.cos(2.399963 * i)])
    ax = ax / (np.linalg.norm(ax) + 1e-9)
    tmp = np.array([1.0, 0.0, 0.0]) if abs(ax[1]) < 0.9 else np.array([0.0, 0.0, 1.0])
    b1 = np.cross(ax, tmp)
    b1 /= np.linalg.norm(b1) + 1e-9
    b2 = np.cross(ax, b1)
    ang = math.radians(spin_deg) + 2.1 * i
    pos = b1 * math.cos(ang) * radius + b2 * math.sin(ang) * radius
    return {"x": float(pos[0]), "y": float(pos[1]), "z": float(pos[2]), "axis": ax.tolist(), "angle": ang}


def build_links(sim, present=None):
    p = present if present is not None else sim.p
    used = {}
    for i in range(sim.N):
        if sim.docked[i]:
            continue
        if not sim.side(i) and (
            sim.sub[i] in ("pass_out", "travel", "work", "carry", "pass_in")
            or sim.state[i] in ("VECTORING", "ENGAGED_DEFENSE", "ENGAGED_HARVEST")
        ):
            gid = sim.gate[i]
            if not gid:
                open_ports = [g for g in sim.gates.values() if g.kind == "port" and g.open > 0.5 and not g.blocked]
                if not open_ports:
                    continue
                gid = min(open_ports, key=lambda g: float(np.linalg.norm(p[i] - g.c))).id
            used.setdefault(gid, []).append(i)
    links = []
    for gid, ids in used.items():
        g = sim.gates.get(gid)
        if g is None:
            continue
        arc = g.c + np.array([0.0, 2.5, 0.0])
        inward = bool(any(sim.sub[i] in ("carry", "pass_in", "to_core") or sim.carry[i] for i in ids))
        links.append({
            "kind": "trunk", "gate": gid,
            "sx": 0.0, "sy": float(ORB[1]), "sz": 0.0,
            "cx": float(arc[0]), "cy": float(arc[1]), "cz": float(arc[2]),
            "ex": float(g.c[0]), "ey": float(g.c[1]), "ez": float(g.c[2]),
            "radius": 0.06, "inward": inward, "color": "#8fd3ff",
        })
        for i in ids:
            links.append({
                "kind": "branch", "gate": gid, "unit": i,
                "sx": float(g.c[0]), "sy": float(g.c[1]), "sz": float(g.c[2]),
                "cx": float((g.c[0] + p[i, 0]) * 0.5),
                "cy": float((g.c[1] + p[i, 1]) * 0.5 + 0.4),
                "cz": float((g.c[2] + p[i, 2]) * 0.5),
                "ex": float(p[i, 0]), "ey": float(p[i, 1]), "ez": float(p[i, 2]),
                "radius": 0.06,
                "inward": bool(sim.sub[i] in ("carry", "pass_in", "to_core") or sim.carry[i]),
                "color": "#8fd3ff",
            })
    return links


def layout_static(n_units=0):
    n_in = max(1, n_units)
    k = float(np.clip(math.sqrt(30.0 / n_in), KMIN, 1.0))
    return {
        "bands": [],
        "perimeter": PERIM,
        "sourceRadius": SRC_R,
        "fieldEdge": field_edge_points(16),
        "scaleK": k,
        "insideCap": inside_cap(k, n_units),
        "pack": pack_for(n_units),
        "barrier": {"cx": float(BAR_C[0]), "cy": float(BAR_C[1]), "cz": float(BAR_C[2]), "a": BAR_A, "h": BAR_H},
    }


class FreeflowSession:
    """Live driver: maps hive units onto the Pass F sim and writes positions back.

    Callers that only want layout (tests that already placed a unit) can skip
    this and use layout_static(). Positions already on the unit are kept
    until sync() runs.
    """

    def __init__(self):
        self.sim = None
        self.ids = []
        self._last = None

    def _rebuild(self, units):
        counts = {}
        ids = []
        caste_list = []
        for u in units:
            c = str(u.get("caste") or "warden").lower()
            if c not in CASTES:
                c = "warden"
            counts[c] = counts.get(c, 0) + 1
            ids.append(str(u.get("unit_id") or f"u{len(ids)}"))
            caste_list.append(c)
        fixture = [(c, counts.get(c, 0)) for c in CASTES if counts.get(c, 0)]
        if not fixture:
            fixture = [("warden", 1)]
        self.sim = Sim(fixture, seed=7)
        # Reorder sim rows to match unit list order when counts allow.
        # Sim builds in fixture (CASTES) order; remap by taking each caste queue.
        queues = {c: [i for i, cc in enumerate(self.sim.caste) if cc == c] for c in CASTES}
        order = []
        for c in caste_list:
            q = queues.get(c) or queues["warden"]
            order.append(q.pop(0) if q else 0)
        if order and len(order) == self.sim.N:
            idx = np.array(order)
            # If the mapping is not identity, permute sim arrays.
            if not np.all(idx == np.arange(self.sim.N)):
                inv = np.empty(self.sim.N, dtype=int)
                inv[idx] = np.arange(self.sim.N)
                # simpler: just record index map
                self._map = idx
            else:
                self._map = np.arange(self.sim.N)
        else:
            self._map = np.arange(self.sim.N)
        self.ids = ids
        self._last = None
        self.sim.smoother.snap(self.sim.p, np.arctan2(self.sim.face[:, 2], self.sim.face[:, 0]))

    def sync(self, units, snap=None, now=None):
        units = list(units)
        ids = [str(u.get("unit_id") or f"u{i}") for i, u in enumerate(units)]
        if self.sim is None or ids != self.ids or self.sim.N != len(units):
            self._rebuild(units)
        snap = snap or {}
        emp = False
        if isinstance(snap, dict):
            emp = bool(snap.get("emp") or snap.get("emp_active"))
        muted = bool(snap.get("egress_muted")) if isinstance(snap, dict) and "egress_muted" in snap else False
        self.sim.set_blocked(emp=emp, egress_muted=muted)
        if isinstance(snap, dict):
            from arelis.ui.overseer_runtime import harvest_source_record, source_open_counts
            counts = source_open_counts(units, snap.get("nodes") if isinstance(snap.get("nodes"), list) else [])
            recs = []
            taken = [g.theta for g in self.sim.gates.values()]
            for sid, n in counts.items():
                if n <= 0:
                    continue
                rec = harvest_source_record(sid, taken)
                taken.append(rec["theta"])
                recs.append(rec)
            self.sim.reconcile_source_gates(recs)
        tnow = float(now if now is not None else (snap.get("timestamp") if isinstance(snap, dict) else 0) or 0)
        steps = 1
        if self._last is not None and tnow > self._last:
            steps = int(max(1, min(4, round((tnow - self._last) / DT))))
        elif self._last is not None:
            steps = 1
        self._last = tnow
        for _ in range(steps):
            self.sim.step()
        p, yaw = self.sim.present()
        for i, u in enumerate(units):
            j = int(self._map[i]) if i < len(self._map) else i
            u["position"] = [round(float(p[j, 0]), 4), round(float(p[j, 1]), 4), round(float(p[j, 2]), 4)]
            v = self.sim.v[j]
            u["velocity"] = [round(float(v[0]), 4), round(float(v[1]), 4), round(float(v[2]), 4)]
            u["heading"] = [round(float(math.cos(yaw[j])), 4), 0.0, round(float(math.sin(yaw[j])), 4)]
            u.pop("orbit", None)
        return units

    def frame_extras(self, snap=None):
        snap = snap or {}
        sim = self.sim
        layout = layout_static(sim.N if sim else 0)
        gates = []
        links = []
        if sim is not None:
            traffic_n = {}
            for i in range(sim.N):
                gid = sim.gate[i]
                if gid:
                    traffic_n[gid] = traffic_n.get(gid, 0) + 1
            for g in sim.gates.values():
                traffic = float(traffic_n.get(g.id, 0))
                st = "blocked" if g.blocked else ("open" if g.open > 0.5 else "closed")
                edge = g.color if st != "blocked" else "#cbd5e1"
                eg = 0.30 if st == "blocked" else (0.45 if st == "open" else 0.10)
                portal = 0.0 if st != "open" else 0.05 * (0.4 + 0.6 * min(1.0, traffic / 4.0))
                halo = 0.0 if st == "closed" else 0.015 + 0.04 * min(1.0, traffic / 4.0)
                if g.blocked:
                    halo = 0.0
                    portal = 0.0
                    eg = 0.30
                gates.append({
                    "id": g.id, "kind": g.kind, "theta": g.theta, "label": g.label,
                    "color": g.color, "edgeColor": edge, "blocked": bool(g.blocked),
                    "open": float(g.open), "state": st, "locked": bool(g.blocked),
                    "x": float(g.c[0]), "y": float(g.c[1]), "z": float(g.c[2]),
                    "nx": float(g.n[0]), "ny": float(g.n[1]), "nz": float(g.n[2]),
                    "r": GATE_R_AP, "halo": halo, "edgeGain": eg, "portal": portal,
                    "traffic": traffic, "waveK": 18.0,
                    "wavePh": (1.0 if any(sim.sub[i] in ("carry", "pass_in") and sim.gate[i] == g.id for i in range(sim.N)) else -1.0) * 6.0 * float(sim.t),
                })
            links = build_links(sim, present=sim.smoother.x if sim.smoother.ready else sim.p)
        mem = 0
        if isinstance(snap, dict):
            mem = int(snap.get("memories_in_context") or snap.get("memory_count") or 0)
        tools = []
        if isinstance(snap, dict):
            tools = list(snap.get("tools_running") or [])
        layout["gates"] = gates
        layout["links"] = links
        layout["memoryMotes"] = [{"x": x, "y": y, "z": z} for x, y, z in memory_mote_points(mem)]
        layout["toolSparks"] = [tool_spark_pose(i, 0.0) for i in range(min(8, len(tools)))]
        layout["egressMuted"] = bool(sim.egress_muted) if sim is not None else bool(snap.get("egress_muted"))
        if sim is not None:
            # layout_static(N) uses N as n_inside; the sim counts only
            # defenders and gatherers, which is the SPEC 2.4 rule.
            layout["scaleK"] = float(sim.scale_k)
            layout["insideCap"] = int(sim.cap_inside)
        return layout


def resolve_egress_muted(snap=None):
    if isinstance(snap, dict) and "egress_muted" in snap:
        return bool(snap.get("egress_muted"))
    try:
        from arelis.guard.watch import get_watch
        watch = get_watch()
        if hasattr(watch, "snapshot"):
            return bool(watch.snapshot().egress_muted)
        if hasattr(watch, "egress_open"):
            return not bool(watch.egress_open())
    except Exception:
        # Watch is not always started (tests, box shots, a detached snapshot).
        # Treat a missing watch as unmuted; a live hive always has the key or the Watch.
        return False
    return False
