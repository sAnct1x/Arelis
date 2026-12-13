"""Pass F free-flow Sim class: initialization, caste steering, and step loop."""

from __future__ import annotations

import math
import sys

import numpy as np

from arelis.ui import overseer_freeflow_model as _model
from arelis.ui.overseer_freeflow_model import (
    BAR_A,
    BAR_C,
    BAR_H,
    CAM_POS,
    CASTE_IDS,
    CASTES,
    DT,
    G,
    KMIN,
    LANE_GAP,
    LANE_OFF,
    ORB,
    ORB_KEEP,
    PASS_START,
    PICKET_OFF,
    PICKET_OUT,
    PORT_BEARINGS,
    PORTS,
    SAN_LEASH,
    SAN_RHOME,
    SAN_SCAN,
    SOURCES,
    SRC_R,
    TENT_RELAX,
    YAW_BIAS,
    YAW_JIT,
    Gate,
    bearing_pt,
    cap_pairs,
    field_max,
    flow,
    h,
    inside_cap,
    screen_axis,
)
from arelis.ui.overseer_freeflow_physics import _SimPhysics
from arelis.ui.overseer_orca import (
    ORCA_NBR_DIST,
    ORCA_TAU,
    OrcaPairSolver,
    Smoother,
    orca_step,
)


class Sim(_SimPhysics):
    def __init__(self, fixture, seed=7):
        rng = np.random.default_rng(seed); self.t = 0.0
        self.caste = []; P = []
        for c, n in fixture:
            for i in range(n):
                self.caste.append(c); C = CASTES[c]
                r = rng.uniform(C['rlo'], C['rhi']); th = rng.uniform(0, 2 * math.pi)
                P.append(bearing_pt(th, r, rng.uniform(C['ylo'], C['yhi'])))
        self.N = len(self.caste); self.p = np.array(P); self.ci = np.array([CASTE_IDS.index(c) for c in self.caste])
        self.v = np.zeros((self.N, 3)); self.bank = np.zeros(self.N); self.omega = np.zeros(self.N)
        tang = np.cross(np.array([0, 1.0, 0]), self.p - ORB); tang /= np.linalg.norm(tang, axis=1, keepdims=True) + 1e-9
        for i in range(self.N): self.v[i] = tang[i] * CASTES[self.caste[i]]['vmin'] * (1 if i % 2 else -1) + 0.3
        fn = np.linalg.norm(self.v, axis=1, keepdims=True) + 1e-9
        self.face = self.v / fn
        self.face[:, 1] = np.clip(self.face[:, 1], -0.14, 0.14)
        self.face /= np.linalg.norm(self.face, axis=1, keepdims=True) + 1e-9
        self.state = ['PATROLLING'] * self.N; self.sub = [''] * self.N; self.timer = np.zeros(self.N)
        self.gate = [None] * self.N; self.goal = [None] * self.N; self.carry = np.zeros(self.N, bool)
        self.pack = np.full(self.N, -1); self.slot = np.zeros(self.N, int); self.job = [None] * self.N
        self.wp = [0] * self.N; self.eye_threat = np.zeros(self.N, bool); self.anim = [dict() for _ in range(self.N)]; self.qhead = set()
        self.phase = np.array([h(i * 1.7 + 0.3) * 6.2832 for i in range(self.N)])
        self.gates = {}
        for (port, name, bind), th in zip(PORTS, PORT_BEARINGS):
            g = Gate('port-%d' % port, 'port', th, ':%d %s' % (port, name), '#a78bfa', bind); g.want = 'open'; self.gates[g.id] = g
        for sid, label, th, col in SOURCES:
            self.gates['src-' + sid] = Gate('src-' + sid, 'source', th, label, col)
        self.threats = []; self.handoffs = []; self.events = []; self.qstart = {}
        # packs: wardens in packs of 6 (gate-to-gate loops), sanitizers one loose cloud, stalkers solo, tripwires on gates
        idx = {c: [i for i in range(self.N) if self.caste[i] == c] for c in CASTES}
        for k, i in enumerate(idx['warden']): self.pack[i] = k // 6; self.slot[i] = k % 6
        for k, i in enumerate(idx['sanitizer']): self.pack[i] = 100; self.slot[i] = k
        for k, i in enumerate(idx['stalker']): self.slot[i] = k
        for k, i in enumerate(idx['tripwire']): self.slot[i] = k
        for k, i in enumerate(idx['harvester']): self.slot[i] = k
        self.idx = idx
        # overview scale rule and inside-barrier cap (SPEC 2.4): k = clamp(sqrt(30 / n_inside), 0.7, 1)
        n_in = sum(1 for c in self.caste if CASTES[c]['role'] in ('defender', 'gatherer'))
        scale_k = float(np.clip(math.sqrt(30.0 / max(n_in, 1)), KMIN, 1.0))
        self.scale_k = scale_k
        _model.SCALE_K = scale_k
        ff_mod = sys.modules.get("arelis.ui.overseer_freeflow")
        if ff_mod is not None:
            ff_mod.SCALE_K = scale_k  # type: ignore[attr-defined]
        self.cap_inside = inside_cap(scale_k, self.N)
        self.docked = np.zeros(self.N, bool)
        self.smoother = Smoother(self.N)
        self.prev_state = ['PATROLLING'] * self.N
        self.proj_steps = 0
        self.proj_active_steps = 0
        self.proj_move_sum = 0.0
        self.proj_move_max = 0.0
        self.tent_off = np.zeros((self.N, 2, 3))
        self.present_tent = np.zeros((self.N, 2, 3))
        self.egress_muted = False
        self.emp = False
        inside = [i for i in range(self.N) if CASTES[self.caste[i]]['role'] in ('defender', 'gatherer')]
        # keep the cap awake; dock the rest, harvesters first (they wake for jobs), then sanitizers, then wardens
        order = sorted(inside, key=lambda i: (['harvester', 'sanitizer', 'warden'].index(self.caste[i]), -self.slot[i]))
        for i in order[:max(0, len(inside) - self.cap_inside)]:
            self.docked[i] = True; self.state[i] = 'DOCKED'; self.p[i] = ORB + np.array([0, -4.0, 0])
        self.n_wpacks = max(1, (len(idx['warden']) + 5) // 6)
        for i in idx['tripwire']: self.p[i] = self.picket_station(i)[1]      # pickets start on station
        self._legalize_start()

    # ---------- events (what the hive reports) ----------
    def wake(self):
        awake_in = sum(1 for i in range(self.N) if not self.docked[i] and CASTES[self.caste[i]]['role'] in ('defender', 'gatherer') and self.side(i))
        if awake_in < self.cap_inside:
            d = [i for i in range(self.N) if self.docked[i]]
            if d:
                i = d[0]; self.docked[i] = False; self.state[i] = 'PATROLLING'
                self.p[i] = ORB + np.array([0, -2.5, 0]) + bearing_pt(h(i * 0.7) * 6.28, ORB_KEEP + 1.0, 0); self.v[i] = np.array([0.5, 0.0, 0.5])

    def ensure_source(self, source, label=None, theta=None, color=None):
        """Create (or return) a source gateway for any harvest id."""
        sid = str(source or "").strip()
        if not sid:
            raise KeyError("empty harvest source")
        gid = "src-" + sid
        if gid in self.gates:
            g = self.gates[gid]
            if label:
                g.label = label
            return g
        if theta is None or color is None or not label:
            from arelis.ui.overseer_runtime import harvest_source_record
            rec = harvest_source_record(sid, taken=[g.theta for g in self.gates.values()])
            label = label or rec["label"]
            theta = rec["theta"] if theta is None else theta
            color = color or rec["color"]
        g = Gate(gid, "source", float(theta), label, color)
        self.gates[gid] = g
        return g

    def reconcile_source_gates(self, sources):
        """Keep source gateways in sync with snapshot-derived harvest ids.

        Unused source gates with no assigned unit are dropped. Port gates
        are left alone. Preset sources from init go away once the snapshot
        names the real fetches.
        """
        want = []
        for row in sources or []:
            if isinstance(row, str):
                sid = row
                label = theta = color = None
            else:
                sid = str(row.get("id") or row.get("sid") or "")
                label = row.get("label")
                theta = row.get("theta")
                color = row.get("color")
            if sid:
                want.append((sid, label, theta, color))
        keep = set()
        for sid, label, theta, color in want:
            self.ensure_source(sid, label=label, theta=theta, color=color)
            keep.add("src-" + sid)
        in_use = {self.gate[i] for i in range(self.N) if self.gate[i]}
        for gid in list(self.gates):
            g = self.gates[gid]
            if g.kind != "source":
                continue
            if gid in keep or gid in in_use:
                continue
            del self.gates[gid]

    def dispatch(self, i, source):
        g = self.ensure_source(source)
        self.job[i] = source; self.gate[i] = g.id; self.state[i] = 'VECTORING'; self.sub[i] = 'to_gate'; self.timer[i] = 0; self.qstart[i] = self.t
        self.events.append((round(self.t, 2), i, 'VECTORING', source))

    def spawn_threat(self, gate_id, bearing_off=0.0, r0=55.0):
        g = self.gates[gate_id]; th = g.theta + bearing_off
        self.threats.append(dict(gate=gate_id, p=bearing_pt(th, r0, 2.5), v=np.zeros(3), alive=True, t0=self.t, hp=1.0))
        g.threat = True

    # ---------- per-unit goals (state machine) ----------
    def gate_req(self, i, g, lane):
        """Queue at the gate's lane; returns the point to steer at and whether the pass is granted.
        v2: the queue is ordered by distance to the lane's pass spot (2.5 m before the gate plane, on the lane line),
        so the nearest waiting unit goes next; the queue head flies THROUGH the spot when the lane is free (no stop),
        and the pass is granted within 2.5 m of the spot."""
        q = g.queue[lane]
        if i not in q: q.append(i)
        side = -1 if lane > 0 else 1        # out lane queues inside, in lane outside
        spot = g.pt(side * PASS_START, lane)
        if i == q[0] or len(q) > 1:
            q.sort(key=lambda j: float(np.linalg.norm(self.p[j] - spot)))
        k = q.index(i)
        if k == 0: self.qhead.add(i)
        else: self.qhead.discard(i)
        free = g.open > 0.85 and self.t >= g.lane_free[lane] and not g.blocked
        rel = self.p[i] - g.c; al = side * (rel @ g.n); lat = rel @ g.t - lane * LANE_OFF   # al > 0 = still on the queue side
        on_lane = abs(lat) < 1.6 and -1.0 < al < PASS_START + 3.5
        if k == 0:
            # line up on the lane first (a point 4.5 m before the gate, on the lane line), then fly through without braking
            hold = (g.pt(-side * 6.0, lane) if on_lane else g.pt(side * (PASS_START + 2.0), lane)) if free else spot
        elif k == 1:        # next in line waits ON the lane line, one sentinel length behind the pass spot
            hold = g.pt(side * (PASS_START + 9.1 * CASTES['harvester']['scale'] * self.scale_k), lane)
        else:               # later places fan out along the barrier wall either side of the lane, 5 m back from the gate
            hold = g.pt(side * 5.0, lane) + g.t * (lane * 2.0)
            sp = 1.15 * 9.1 * CASTES['harvester']['scale'] * self.scale_k            # 1.15 full sentinel lengths apart
            phi = (1 if k % 2 else -1) * (k // 2 + 1) * sp / max(np.linalg.norm(hold[[0, 2]]), 1.0)
            cph, sph = math.cos(phi), math.sin(phi); x, z = hold[0], hold[2]
            hold = np.array([cph * x - sph * z, hold[1], sph * x + cph * z])
        granted = k == 0 and free and on_lane and al < PASS_START + 0.5   # the pass starts 2.5 m (+0.5) before the gate plane
        return hold, granted

    def picket_station(self, i):
        """Tripwire i's still-picket station: gate (ports first, then sources) by slot, 2 m off the gate axis on the
        out-lane side (second row: the other side), PICKET_OUT m outside the shell, 1.2 m up."""
        gl = [g for g in self.gates.values() if g.kind == 'port'] + [g for g in self.gates.values() if g.kind == 'source']
        if not gl:
            return None, bearing_pt(0.0, BAR_A + 2.0, 1.2)
        g = gl[self.slot[i] % len(gl)]; row = self.slot[i] // len(gl); sideP = 1 if row % 2 == 0 else -1
        st_pt = g.c + g.n * (PICKET_OUT + 3.0 * (row // 2)) + g.t * (PICKET_OFF * sideP); st_pt[1] = 1.2
        return g, st_pt

    def unit_goal(self, i):
        c = self.caste[i]; C = CASTES[c]; st = self.state[i]; sub = self.sub[i]; p = self.p[i]; t = self.t
        A = self.anim[i]; A.clear()
        if self.docked[i]: return p, 0.0
        if c == 'harvester':
            if st == 'PATROLLING':   # staging cloud inside the barrier, biased to the source-gate half
                th = self.slot[i] * 2.39996 + 0.04 * t * (1 if self.slot[i] % 2 else -1)   # golden-angle spread all round, slow drift
                r = 14.8 + 10.9 * h(self.slot[i] * 3.1); A['wIdle'] = 0.35
                return bearing_pt(th, r, 0.5 + 1.5 * math.sin(0.09 * t + self.phase[i])), C['vmax'] * 0.35
            g = self.gates[self.gate[i]]; src = bearing_pt(g.theta, SRC_R, 3.0)
            if sub == 'to_gate':
                g.want = 'open'; hold, ok = self.gate_req(i, g, +1)
                if ok:
                    g.queue[+1].remove(i); self.qhead.discard(i); g.lane_free[+1] = t + LANE_GAP; self.sub[i] = 'pass_out'; g.traffic_out = 1.0
                    self.events.append((round(t, 2), i, 'PASS_OUT', g.id, round(t - self.qstart.pop(i, t), 2)))
                return hold, C['vmax'] * 0.8
            if sub == 'pass_out':
                g.traffic_out = 1.0
                if (p - g.c) @ g.n > 4.0: self.sub[i] = 'travel'
                return g.pt(10.0, +1), C["vmax"] * 0.6        # aim past the exit point so arrive() does not brake inside the gate
            if sub == 'travel':
                stand = self.work_pt(i, g, src)
                if np.linalg.norm(p - stand) < 2.0: self.sub[i] = 'work'; self.state[i] = 'ENGAGED_HARVEST'; self.timer[i] = 0
                bow = -g.t * 1.5 * math.sin(math.pi * np.clip(((p - g.c) @ g.n) / (SRC_R - BAR_A), 0, 1))   # bow away from the picket side (+t)
                return stand + bow, C['vmax']
            if sub == 'work':        # reach 0-1.2 s, grab 1.2-2.2 s, coil 2.2-3.4 s (Pass E timeline), then carry
                w = self.timer[i]; A.update(face=src, wIdle=0.6, wReach=min(1, w / 0.6) * (1 - np.clip((w - 1.2) / 0.4, 0, 1)),
                                            wHold=np.clip((w - 1.2) / 0.4, 0, 1), wCoil=np.clip((w - 2.2) / 1.2, 0, 1),
                                            clawOpenArm=0.75 if w < 1.2 else 0.05, clawOpen=0.6)
                if w > 3.4: self.sub[i] = 'carry'; self.state[i] = 'RETURNING'; self.carry[i] = True; self.qstart[i] = t
                return self.work_pt(i, g, src), 0.6
            if sub == 'carry':
                A.update(wCoil=1.0, clawOpenArm=0.05); hold, ok = self.gate_req(i, g, -1)
                if ok:
                    g.queue[-1].remove(i); self.qhead.discard(i); g.lane_free[-1] = t + LANE_GAP; self.sub[i] = 'pass_in'; g.traffic_in = 1.0
                    self.events.append((round(t, 2), i, 'PASS_IN', g.id, round(t - self.qstart.pop(i, t), 2)))
                return hold, C['carry']
            if sub == 'pass_in':
                A.update(wCoil=1.0, clawOpenArm=0.05); g.traffic_in = 1.0
                if (p - g.c) @ g.n < -4.0: self.sub[i] = 'to_core'
                return g.pt(-10.0, -1), C["carry"] * 0.6
            if sub == 'to_core':
                A.update(wCoil=1.0, clawOpenArm=0.05)
                dock = ORB + (bearing_pt(g.theta + 0.5 * (self.slot[i] % 3 - 1), 1, 0) * (ORB_KEEP + 1.0))
                if np.linalg.norm(p - dock) < 2.5: self.sub[i] = 'handoff'; self.timer[i] = 0
                return dock, C['carry']
            if sub == 'handoff':     # release: coil unwinds 1.2 s, bead flies to the core 0.8 s
                w = self.timer[i]; A.update(face=ORB, wCoil=float(np.clip(1 - w / 1.2, 0, 1)), wIdle=0.5)
                if w > 0.6 and self.carry[i]: self.carry[i] = False; self.handoffs.append((t, i, p.copy()))
                if w > 1.8:
                    self.state[i] = 'PATROLLING'; self.sub[i] = ''; self.job[i] = None; self.gate[i] = None
                    self.events.append((round(t, 2), i, 'PATROLLING', 'handoff'))
                return ORB + bearing_pt(g.theta + 0.5 * (self.slot[i] % 3 - 1), 1, 0) * (ORB_KEEP + 1.0), 0.4
        if c == 'sanitizer':
            if st == 'ENGAGED_SANITIZE':   # meet a returning gatherer just inside its gate, scan, back
                g = self.gates[self.gate[i]]; A.update(face=g.c, wIdle=0.4)
                if self.timer[i] > 6.0: self.state[i] = 'PATROLLING'; self.gate[i] = None
                return g.pt(-SAN_SCAN, -1) - g.t * 5.0, C['vmax']     # v2: always on the in-lane side, 11 m in, clear of the out-lane approach
            th = 0.06 * t * (1 if self.slot[i] % 2 else -1) + self.slot[i] * 2.39996
            r = 15.5 + 2.8 * math.sin(3 * th + 0.11 * t + self.phase[i])
            return bearing_pt(th, r, 1.0 + 1.2 * math.sin(0.13 * t + self.phase[i])), C['vmax'] * 0.6
        if c == 'warden':
            pk = self.pack[i]; dirn = 1 if pk % 2 == 0 else -1
            if st == 'ENGAGED_DEFENSE':   # wall on the inner side of the attacked gate
                g = self.gates[self.gate[i]]; A.update(face=g.c, clawOpen=0.85)
                s = self.slot[i] - 2.5
                return g.pt(-6.5 - 3.0 * (self.slot[i] % 2), 0) + g.t * s * 3.4, C['vmax']
            ports = sorted([g for g in self.gates.values() if g.kind == 'port'], key=lambda g: g.theta)
            # gate-to-gate loop: waypoints alternate gate-inner (r 16) and a pulled-in midpoint (r 11.5)
            wps = []
            for g in ports: wps += [g.theta, None]
            k = len(wps); wi = self.wp[i] % k
            def wpt(j):
                j %= k; th = wps[j] if wps[j] is not None else (wps[j - 1] + ((wps[(j + 1) % k] - wps[j - 1]) % (2 * math.pi)) / 2)
                rr = 24.5 if wps[j] is not None else 21.0 + 1.5 * math.sin(0.07 * t + pk)
                return bearing_pt(th, rr, 0.5 + 1.5 * math.sin(0.1 * t + pk * 1.3))
            anchor_i = [x for x in range(self.N) if self.pack[x] == pk and self.caste[x] == 'warden']
            lead = anchor_i[0]
            if i == lead:
                tgt = wpt(wi if dirn > 0 else -wi)
                if np.linalg.norm(p - tgt) < 3.5: self.wp[i] += 1
                return tgt, C['vmax'] * 0.75
            # followers: loose slot behind the leader (offset jitters slowly: 'shifting' flock)
            L = self.p[lead]; fv = self.v[lead] / (np.linalg.norm(self.v[lead]) + 1e-6); side = np.cross(np.array([0, 1.0, 0]), fv)
            s = self.slot[i]; j = 0.6 * math.sin(0.23 * t + self.phase[i])
            return L - fv * (7.6 * (s // 2 + 1) + j) + side * ((s % 2) * 2 - 1) * (3.0 + j) + np.array([0, 0.8 * math.sin(0.31 * t + s), 0]), C['vmax']
        if c == 'tripwire':
            g, st_pt = self.picket_station(i)
            if st == 'VECTORING' and self.threats:
                T = self.threats[0]; A.update(face=T['p'], clawOpen=0.7)
                return T['p'] + (self.p[i] - T['p']) / (np.linalg.norm(self.p[i] - T['p']) + 1e-6) * 10.0, C['vmax'] * 2.2
            # still picket: a fixed station 2 m off the gate axis (out-lane side, beyond the pass exit), body holds,
            # only the head scans: a +-0.30 rad (17 deg) pendulum round the outward normal, 6 s period
            sc_ = 0.30 * math.sin(2 * math.pi * t / 6.0 + self.phase[i]); fd = g.n * math.cos(sc_) + g.t * math.sin(sc_)
            if YAW_BIAS > 0:      # v2.1: pendulum centre is the cone + 0.30 rad off the screen-vertical axis
                vr = screen_axis(p)[0]; nn = g.n[[0, 2]] / (np.linalg.norm(g.n[[0, 2]]) + 1e-9)
                ph = math.atan2(abs(vr[0] * nn[1] - vr[1] * nn[0]), abs(vr @ nn)); need = YAW_BIAS + 0.30
                if ph < need:
                    cands = [g.n * math.cos(o) + g.t * math.sin(o) for o in (need - ph, ph - need)]
                    ang = lambda c: math.atan2(abs(vr[0] * c[2] - vr[1] * c[0]), abs(vr[0] * c[0] + vr[1] * c[2]))
                    c0 = max(cands, key=ang); t0_ = np.cross(np.array([0, 1.0, 0]), c0)
                    fd = c0 * math.cos(sc_) - t0_ * math.sin(sc_)
            A.update(wIdle=0.15, face=(p + fd * 10.0).tolist(), picket=1)
            return st_pt, (1.2 if np.linalg.norm(p - st_pt) < 4.0 else C['vmax'])
        if c == 'stalker':
            if st == 'ENGAGED_DEFENSE' and self.threats and self.threats[0]['alive']:
                T = self.threats[0]; n = len(self.idx['stalker']); k = self.slot[i]
                d = np.linalg.norm(T['p'] - p); lead = T['p'] + T['v'] * min(1.5, d / max(np.linalg.norm(self.v[i]), 1))
                ang = 2 * math.pi * k / n + 1.9 * t                          # pincer ring round the threat, 1.9 rad/s
                ring = np.array([math.cos(ang), 0.35 * math.sin(2 * ang), math.sin(ang)]) * (7.0 if d < 12 else 0)
                A.update(face=T['p'], clawOpen=0.85, wStrike=float(np.clip(1 - d / 9.0, 0, 1)) * (0.5 + 0.5 * math.sin(6 * t + k)))
                return lead + ring, C['sprint']
            # sector sweep: lawnmower zig-zag between r 26 and r 46 across the stalker's own 360/n wedge
            n = len(self.idx['stalker']); k = self.slot[i]; w0 = 2 * math.pi * k / n; ww = 2 * math.pi / n
            leg = self.wp[i]; th = w0 + ww * (0.15 + 0.7 * ((leg // 2) % 5) / 4.0); r = 43.0 if leg % 2 == 0 else field_max(th) - 1.5
            tgt = bearing_pt(th, r, 2.5 + 2.0 * math.sin(0.2 * t + k))
            if np.linalg.norm(p[[0, 2]] - tgt[[0, 2]]) < 4.0: self.wp[i] += 1
            return tgt, C['vmax']
        return p, 0.0

    # ---------- the step ----------
    def step(self):
        t = self.t; N = self.N
        for g in self.gates.values():
            if g.kind == 'source':
                busy = any(self.gate[i] == g.id for i in range(N) if self.caste[i] == 'harvester')
                g.want = 'open' if busy else 'closed'
        goals = np.zeros((N, 3)); vdes = np.zeros(N)
        for i in range(N):
            gp, vd = self.unit_goal(i); goals[i] = gp; vdes[i] = vd
        if YAW_BIAS > 0:
            ax2 = screen_axis(self.p)
            for i in range(N):
                A = self.anim[i]
                if 'face' not in A or A.get('picket') or A.get('wReach', 0) > 0 or self.caste[i] == 'stalker':
                    continue
                f = np.asarray(A['face'], float) - self.p[i]; fh = f[[0, 2]]; L = np.linalg.norm(fh) + 1e-9; u = fh / L
                c_ = float(u @ ax2[i]); s_ = ax2[i, 0] * u[1] - ax2[i, 1] * u[0]
                ph = math.atan2(abs(s_), abs(c_))
                if ph >= YAW_BIAS:
                    continue
                axs = ax2[i] * (1 if c_ >= 0 else -1); sd = 1.0 if s_ * (1 if c_ >= 0 else -1) >= 0 else -1.0
                nx = axs[0] * math.cos(YAW_BIAS) - axs[1] * math.sin(YAW_BIAS) * sd
                nz = axs[0] * math.sin(YAW_BIAS) * sd + axs[1] * math.cos(YAW_BIAS)
                A['face'] = [float(self.p[i, 0] + nx * L), float(A['face'][1]), float(self.p[i, 2] + nz * L)]
        self.timer += DT
        par = [CASTES[c] for c in self.caste]
        vmax = np.array([C['vmax'] for C in par]); amax = np.array([C['amax'] for C in par])
        turn = np.array([C['turn'] for C in par]); vmin = np.array([C['vmin'] for C in par])
        for i in range(N):
            if self.caste[i] == 'stalker' and self.state[i] == 'ENGAGED_DEFENSE':
                vmax[i] = CASTES['stalker']['sprint']; turn[i] = CASTES['stalker']['turnChase']; amax[i] = 12.0
            if self.caste[i] == 'tripwire' and self.state[i] == 'VECTORING': vmax[i] = 6.0; turn[i] = 1.8
            if self.sub[i] in ('pass_out', 'pass_in'): turn[i] = 2.5
            if self.carry[i]: vmax[i] = CASTES['harvester']['carry']
        # arrive: desired velocity toward goal, slowing inside 6 m
        d = goals - self.p; dist = np.linalg.norm(d, axis=1) + 1e-6
        spd = np.minimum(vdes, vdes * dist / 6.0); spd = np.maximum(spd, np.where(dist > 1.0, vmin, 0.0))
        desired = d / dist[:, None] * spd[:, None]
        # route round the core: if the straight line to the goal cuts the keep-out cylinder, steer for the tangent
        a = self.p[:, [0, 2]] - ORB[[0, 2]]; b = goals[:, [0, 2]] - ORB[[0, 2]]; ab = b - a
        tt = np.clip(-np.sum(a * ab, 1) / (np.sum(ab * ab, 1) + 1e-9), 0, 1)
        closest = np.linalg.norm(a + ab * tt[:, None], axis=1); ra = np.linalg.norm(a, axis=1) + 1e-9
        cut = (closest < ORB_KEEP + 2.5) & (tt > 0) & (tt < 1) & np.array([x not in ('to_core', 'handoff') for x in self.sub])
        if cut.any():
            sgn0 = np.sign(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0] + 1e-9)
            # v2: hysteresis. Keep the side a unit chose while its route still cuts the core (v1 flipped the side near the
            # antipode and parked units behind the core for 10 to 20 s, the main cause of the slow gatherer queue)
            if not hasattr(self, 'route_sgn'): self.route_sgn = np.zeros(N)
            self.route_sgn[~cut] = 0.0; new = cut & (self.route_sgn == 0); self.route_sgn[new] = sgn0[new]
            sgn = np.where(self.route_sgn != 0, self.route_sgn, sgn0)
            tang = np.stack([-a[:, 1], a[:, 0]], 1) * (sgn / ra)[:, None]
            outw = a / ra[:, None] * np.clip(ORB_KEEP + 3.0 - ra, 0, None)[:, None] * 0.5
            dd = tang + outw; dd /= np.linalg.norm(dd, axis=1, keepdims=True) + 1e-9
            desired[cut][:, :] = 0
            desired[cut, 0] = dd[cut, 0] * spd[cut]; desired[cut, 2] = dd[cut, 1] * spd[cut]
        if YAW_BIAS > 0:      # v2.1: bend free headings off the screen-vertical axis so tails never hang straight down
            if not hasattr(self, 'yaw_side'): self.yaw_side = np.zeros(N)
            vr = screen_axis(self.p)
            dz = desired[:, [0, 2]]; sp_ = np.linalg.norm(dz, axis=1) + 1e-9; u = dz / sp_[:, None]
            c_ = np.sum(u * vr, 1); s_ = vr[:, 0] * u[:, 1] - vr[:, 1] * u[:, 0]
            phi = np.arctan2(np.abs(s_), np.abs(c_))
            elig = np.array([(self.sub[i] in ('', 'travel', 'to_gate', 'carry', 'to_core') and not self.anim[i].get('picket') and 'face' not in self.anim[i]
                              and not (self.caste[i] == 'stalker' and self.state[i] == 'ENGAGED_DEFENSE') and i not in self.qhead) for i in range(N)])
            hit = elig & (phi < YAW_BIAS) & (sp_ > 0.3)
            self.yaw_side[~hit] = 0.0; nw = hit & (self.yaw_side == 0); self.yaw_side[nw] = np.where(s_[nw] * np.sign(c_[nw] + 1e-9) >= 0, 1.0, -1.0)
            if hit.any():
                ax_ = vr * np.sign(c_ + 1e-9)[:, None]; sd = self.yaw_side; ca_, sa_ = math.cos(YAW_BIAS), math.sin(YAW_BIAS)
                nx = ax_[:, 0] * ca_ - ax_[:, 1] * sa_ * sd; nz = ax_[:, 0] * sa_ * sd + ax_[:, 1] * ca_
                desired[hit, 0] = nx[hit] * sp_[hit]; desired[hit, 2] = nz[hit] * sp_[hit]
        F = (desired - self.v) * 1.6
        # ORCA plus a later contact resolve stop volumes passing through each
        # other. There is no preferred-velocity push to hold a gap.
        sc = np.array([C['scale'] for C in par]) * self.scale_k
        D = self.p[:, None, :] - self.p[None, :, :]; R = np.linalg.norm(D, axis=2) + np.eye(N) * 1e9
        nbr = np.array([C['nbr'] for C in par]); same = (self.pack[:, None] == self.pack[None, :]) & (self.pack[:, None] >= 0)
        pat = np.array([x == 'PATROLLING' for x in self.state]); same &= pat[:, None] & pat[None, :]
        W = same & (R < nbr[:, None]); cnt = W.sum(1)
        has = cnt > 0
        if has.any():
            ali = (W @ self.v) / np.maximum(cnt, 1)[:, None] - self.v
            coh = (W @ self.p) / np.maximum(cnt, 1)[:, None] - self.p
            kA = np.array([C['kAli'] for C in par]); kC = np.array([C['kCoh'] for C in par])
            F += has[:, None] * (ali * kA[:, None] + coh * kC[:, None] * 0.25)
        # wander (flow field)
        wan = np.array([C['wander'] for C in par]); F += flow(self.p, t, self.phase) * wan[:, None]
        # orb keep-out (quadratic within 2 m of 6.5 m) and barrier sides (only units not passing a gate)
        do = self.p - ORB; ro = np.linalg.norm(do, axis=1) + 1e-6
        F += (do / ro[:, None]) * (np.clip(ORB_KEEP + 2.0 - ro, 0, None) ** 2 * 3.0)[:, None]
        q = self.p - BAR_C; fb = np.sqrt((q[:, 0] ** 2 + q[:, 2] ** 2) / BAR_A ** 2 + q[:, 1] ** 2 / BAR_H ** 2)
        nb = q / np.array([BAR_A ** 2, BAR_H ** 2, BAR_A ** 2]); nb /= np.linalg.norm(nb, axis=1, keepdims=True) + 1e-9
        passing = np.array([self.sub[i] in ('pass_out', 'pass_in') or (self.sub[i] in ('to_gate', 'carry') and (i in self.qhead or 0.9 < fb[i] < 1.1)) for i in range(N)])   # v2: the queue head is exempt (its spot is 2.5 m from the shell)
        inside = np.array([self.side(i) for i in range(N)])
        pin = np.where(inside, -np.clip(fb - 0.86, 0, None), np.clip(1.14 - fb, 0, None)) * 60.0
        F += (~passing)[:, None] * nb * pin[:, None]
        # altitude band
        ylo = np.array([C['ylo'] for C in par]); yhi = np.array([C['yhi'] for C in par])
        F[:, 1] += (np.clip(ylo - self.p[:, 1], 0, None) - np.clip(self.p[:, 1] - yhi, 0, None)) * 1.5
        # accel clamp, then ORCA on the preferred velocity
        fm = np.linalg.norm(F, axis=1) + 1e-9; F *= (np.minimum(fm, amax) / fm)[:, None]
        pk_ = np.array([bool(self.anim[i].get('picket')) for i in range(N)])
        if pk_.any():
            F[pk_] = (desired[pk_] - self.v[pk_]) * 2.5
        if SAN_LEASH > 0:
            for i in self.idx['sanitizer']:
                if self.state[i] != 'PATROLLING' or self.docked[i]: continue
                rr = math.hypot(self.p[i, 0], self.p[i, 2])
                if rr > SAN_RHOME: F[i, [0, 2]] -= self.p[i, [0, 2]] / rr * min(SAN_LEASH * (rr - SAN_RHOME), 2.0 * CASTES['sanitizer']['amax'])
        F = self._hud_keepout_force(F)
        v_pref = self.v + F * DT
        Xsp, Rsp = self.spine(sc)
        radii = np.max(Rsp, axis=1)
        v0 = self.v.copy()
        live = ~self.docked
        reach = ORCA_NBR_DIST + 8.0
        Ip, Jp, gp, vp = cap_pairs(Xsp, Rsp, self.p, live, reach)
        if len(Ip):
            orca = OrcaPairSolver(
                self.p, self.mass(), live, vmax, CAM_POS, Ip, Jp, gp, vp, 0.0, ORCA_TAU
            )
            v1 = orca.solve(self.v, v_pref)
            v1 = orca.solve(v1, v1)
        else:
            v1 = orca_step(self.p, self.v, v_pref, radii, self.mass(), live, amax, vmax, DT, CAM_POS, 0.0)
        # Turn limit applies to preferred velocity only (already in F / caste steering).
        # Clamping the ORCA heading and keeping the ORCA speed on the old heading
        # drives units through each other. Presentation smoothing is 0.25 s.
        s1 = np.linalg.norm(v1, axis=1) + 1e-9
        s1c = np.clip(s1, 0.0, vmax); v1 *= (s1c / s1)[:, None]
        if YAW_BIAS > 0:
            # Heading cone on the integrated velocity. Separation is added back
            # so the cone never cancels avoidance (Iris v2.1).
            ax2 = screen_axis(self.p); hz = v1[:, [0, 2]]; hs = np.linalg.norm(hz, axis=1) + 1e-9; u = hz / hs[:, None]
            c_ = np.sum(u * ax2, 1); s_ = ax2[:, 0] * u[:, 1] - ax2[:, 1] * u[:, 0]
            phi = np.arctan2(np.abs(s_), np.abs(c_))
            yb = YAW_BIAS + YAW_JIT * (2.0 * np.array([h(7.31 * i + 0.5) for i in range(N)]) - 1.0)
            hit = elig & (phi < yb) & (hs > 0.3)
            if not hasattr(self, 'cone_side'): self.cone_side = np.zeros(N)
            self.cone_side[~hit] = 0.0; nw = hit & (self.cone_side == 0)
            self.cone_side[nw] = np.where(s_[nw] * np.sign(c_[nw] + 1e-9) >= 0, 1.0, -1.0)
            if hit.any():
                axs = ax2 * np.sign(c_ + 1e-9)[:, None]; sd = self.cone_side
                ca_, sa_ = np.cos(yb), np.sin(yb)
                nx = axs[:, 0] * ca_ - axs[:, 1] * sa_ * sd; nz = axs[:, 0] * sa_ * sd + axs[:, 1] * ca_
                v1[hit, 0] = nx[hit] * hs[hit]; v1[hit, 2] = nz[hit] * hs[hit]
            # Re-solve ORCA after the cone so heading correction cannot undo avoidance.
            if len(Ip):
                v1 = orca.solve(v1, v1)
        # banking from the turn rate (coordinated turn), smoothed 0.25 s
        hz0 = v0[:, [0, 2]]; hz1 = v1[:, [0, 2]]
        yaw0 = np.arctan2(hz0[:, 1], hz0[:, 0]); yaw1 = np.arctan2(hz1[:, 1], hz1[:, 0])
        om = ((yaw1 - yaw0 + np.pi) % (2 * np.pi) - np.pi) / DT
        self.omega += (om - self.omega) * (DT / 0.25)
        bmax = np.radians([C['bank'] for C in par])
        self.bank = np.clip(np.arctan(np.linalg.norm(v1, axis=1) * self.omega / G), -bmax, bmax)
        v1[self.docked] = 0.0
        self.v = v1
        s1 = np.linalg.norm(v1, axis=1)
        moving = s1 > 0.3
        dest = self.face.copy()
        dest[moving] = v1[moving] / s1[moving, None]
        dest[:, 1] = np.clip(dest[:, 1], -0.14 * np.linalg.norm(dest[:, [0, 2]], axis=1), 0.14 * np.linalg.norm(dest[:, [0, 2]], axis=1))
        dest /= np.linalg.norm(dest, axis=1, keepdims=True) + 1e-9
        cs = np.clip(np.sum(self.face * dest, 1), -1, 1)
        ang = np.arccos(cs)
        lim = turn * DT
        over = ang > lim
        if over.any():
            axis = np.cross(self.face[over], dest[over])
            al = np.linalg.norm(axis, axis=1, keepdims=True) + 1e-9
            axis = axis / al
            # If nearly colinear and opposite, pick a world-up rotation axis
            flip = al[:, 0] < 1e-6
            if np.any(flip):
                axis[flip] = np.array([0.0, 1.0, 0.0])
            ca = np.cos(lim[over])[:, None]; sa = np.sin(lim[over])[:, None]
            f0 = self.face[over]
            dest[over] = f0 * ca + np.cross(axis, f0) * sa + axis * np.sum(axis * f0, 1, keepdims=True) * (1 - ca)
            dest[over] /= np.linalg.norm(dest[over], axis=1, keepdims=True) + 1e-9
        dest[self.docked] = self.face[self.docked]
        self.face = dest
        self.p = self.p + v1 * DT
        self.project_zones()
        for g in self.gates.values(): g.step(DT, t)
        if int(t / DT) % 15 == 0: self.wake()
        # Resolve contacts after wake so a newly undocked unit cannot stay
        # inside a neighbor. Relax tentacle bends afterward, then a short
        # second pass so the spring cannot reopen a volume.
        self.resolve_contacts(sc, self.p, self.v, self.tent_off, resolve_velocity=True)
        self.tent_off *= math.exp(-DT / TENT_RELAX)
        self.resolve_contacts(sc, self.p, self.v, self.tent_off, iters=12, resolve_velocity=True)
        self.step_threats()
        yaw = np.arctan2(self.v[:, 2], self.v[:, 0])
        snap = np.array([(self.state[i] == 'DOCKED') != (self.prev_state[i] == 'DOCKED') for i in range(N)], dtype=bool)
        if not self.smoother.ready:
            self.smoother.snap(self.p, yaw)
        elif snap.any():
            self.smoother.snap(self.p, yaw, snap)
        self.prev_state = list(self.state)
        self.t += DT

    def _legalize_start(self):
        """One-time seed so units do not start overlapping. Not used as the step mechanism."""
        par = [CASTES[c] for c in self.caste]
        sc = np.array([C['scale'] for C in par]) * self.scale_k
        live = ~self.docked
        # Batch inner projection steps, then snap zones once per round. Zoning
        # after every single pass pinned wardens to the 0.90 shell and left
        # ~11 % still touching after 80 tries; 8-iter batches reach 0 %.
        # Push only to clear overlap (no extra kept gap).
        for _ in range(24):
            done = False
            for _it in range(8):
                X, RAD = self.spine(sc)
                I, J, g, vec = cap_pairs(X, RAD, self.p, live, 0.0)
                if len(I) == 0:
                    done = True
                    break
                d = (-g)[:, None] * vec
                # Equal responsibility at init only: mass-weighted projection left
                # mass-2 Sanitizers stuck and shoved Harvesters into residual overlaps.
                wi = np.full(len(I), 0.5)
                np.add.at(self.p, I, d * wi[:, None])
                np.add.at(self.p, J, -d * (1.0 - wi)[:, None])
            self.project_zones(hard=False, clamp_san=False, legalize=True)
            if done and self.overlap_stats(use_present=False)["touching"] == 0.0:
                break
        # Cold start: from rest, preferred velocities briefly pack the field.
        # Settle with the real step (not a position snap) so the first displayed
        # frame is already free of interpenetration.
        for _ in range(90):
            self.step()
        yaw = np.arctan2(self.face[:, 2], self.face[:, 0])
        self.smoother.snap(self.p, yaw)
        self.present_tent = self.tent_off.copy()
        self.proj_steps = 0
        self.proj_active_steps = 0
        self.proj_move_sum = 0.0
        self.proj_move_max = 0.0
