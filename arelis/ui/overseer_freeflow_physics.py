"""Pass F free-flow capsule geometry, zone projection, contacts, and presentation."""

from __future__ import annotations

import math

import numpy as np

from arelis.ui.overseer_freeflow_model import (
    BAR_A,
    BAR_C,
    BAR_H,
    CAM_FWD,
    CAM_POS,
    CAM_UP,
    CAP_RS,
    CAP_T,
    CASTES,
    COLLAR_X,
    CONTACT_ITERS,
    CONTACT_SLOP,
    DT,
    HUD_VIEW_H,
    HUD_Y_LIM,
    ORB,
    ORB_KEEP,
    SAN_MASS,
    SAN_RMAX,
    TENT_BEND_MAX,
    TENT_RELAX,
    YAW_BIAS,
    YAW_JIT,
    cap_pairs,
    cap_sample_gaps,
    field_max,
    h,
    head_scale,
    screen_axis,
)
from arelis.ui.overseer_orca import PROJ_MAX_MOVE, PROJ_MAX_PASSES


class _SimPhysics:
    """Capsule geometry, zone projection, contact resolution, and presentation."""

    def work_pt(self, i, g, src):
        """v2: 6 work slots on the source's INNER 200 deg arc (facing the barrier), 40 deg apart, radius 2.45 s + 3.2 m,
        so no slot sits beyond the field edge (v1 put 3 of 6 slots on the far side, 2 of them outside field_max at arXiv)."""
        j = self.slot[i] % 6; a = math.radians(-100.0 + 40.0 * j); s = CASTES['harvester']['scale'] * self.scale_k
        d = -g.n * math.cos(a) + g.t * math.sin(a)          # tails point away from the source
        return src + d * (2.45 * s + 3.2) + np.array([0, 0.6 * s, 0])

    def spine(self, sc, p=None, tent_off=None):
        """(N,3,3) capsule samples matching the rendered silhouette: head ahead on the facing direction,
        tentacle samples on the tail direction, which trails straight behind (fit to the renders).

        tent_off is a (N, 2, 3) world-space bend of the two tentacle samples, used
        so a tentacle can slide or curve off a contact instead of passing through.
        """
        p = self.p if p is None else p
        off = self.tent_off if tent_off is None else tent_off
        f = self.face.copy() if hasattr(self, 'face') else self.v.copy()
        for i in range(self.N):
            A = self.anim[i]
            if 'face' in A: f[i] = np.asarray(A['face']) - p[i]; f[i, 1] *= 0.3
        f[:, 1] = np.clip(f[:, 1], -0.14 * np.linalg.norm(f[:, [0, 2]], axis=1), 0.14 * np.linalg.norm(f[:, [0, 2]], axis=1))   # level: pitch <= 8 deg
        f /= np.linalg.norm(f, axis=1, keepdims=True) + 1e-6
        tail = -f                                       # tails trail level behind the head, even when slow
        sh = head_scale(p, sc); dl = -COLLAR_X * (sh - sc)        # bigger head: tentacles sit further back
        X = np.empty((self.N, 3, 3))
        X[:, 0] = p + f * (CAP_T[0] * sh[:, None])
        X[:, 1] = p + tail * (CAP_T[1] * sc + dl)[:, None] + off[:, 0]
        X[:, 2] = p + tail * (CAP_T[2] * sc + dl)[:, None] + off[:, 1]
        RAD = np.stack([CAP_RS[0] * sh, CAP_RS[1] * sc, CAP_RS[2] * sc], 1)
        return X, RAD

    def mass(self):
        """Spacing mass: 6 while passing a gate (everyone yields), 5 carrying a result home, 4 holding a job spot (work, handoff, queue head), 3 travelling on a job
        (gate approach, outbound travel, carry, return to core, hunters engaged), 1 for free patrol."""
        pk = [bool(a.get('picket')) for a in self.anim]
        sm_ = [SAN_MASS if (c == 'sanitizer' and self.state[i] == 'PATROLLING') else 1.0 for i, c in enumerate(self.caste)]
        return np.array([4.0 if pk[i] else 6.0 if x in ('pass_out', 'pass_in') else 5.0 if (x in ('carry', 'to_core') and self.carry[i]) else 4.0 if (x in ('work', 'handoff') or i in self.qhead) else 3.0 if (x in ('to_gate', 'travel', 'carry', 'to_core') or st in ('ENGAGED_DEFENSE', 'VECTORING', 'ENGAGED_SANITIZE'))
                         else sm_[i] for i, (x, st) in enumerate(zip(self.sub, self.state))])

    def project_spacing(self, sc, iters=None):
        """Safety-net projection only (SPEC 3.2): at most 2 passes, 0.05 m per step."""
        return self.safety_project(sc)

    def safety_project(self, sc):
        """Capped body-only push out of overlap. At most PROJ_MAX_MOVE per call.

        The running step uses resolve_contacts instead. This stays as a
        bounded safety net so a deep overlap cannot be cleared in one snap.
        """
        live = ~self.docked
        m = self.mass()
        p0 = self.p.copy()
        for _ in range(PROJ_MAX_PASSES):
            X, RAD = self.spine(sc)
            I, J, g, vec = cap_pairs(X, RAD, self.p, live, 0.0)
            if len(I) == 0:
                break
            d = (-g)[:, None] * vec
            mi, mj = m[I], m[J]
            wi = np.where(mi > mj, 0.0, np.where(mi < mj, 1.0, 0.5))
            np.add.at(self.p, I, d * wi[:, None])
            np.add.at(self.p, J, -d * (1.0 - wi)[:, None])
            self.project_zones()
        dp = self.p - p0
        nd = np.linalg.norm(dp, axis=1)
        over = nd > PROJ_MAX_MOVE
        if over.any():
            dp[over] *= (PROJ_MAX_MOVE / (nd[over] + 1e-9))[:, None]
            self.p = p0 + dp
            nd = np.linalg.norm(self.p - p0, axis=1)
        moved = float(nd.max()) if self.N else 0.0
        self.proj_steps += 1
        if moved > 1e-6:
            self.proj_active_steps += 1
            self.proj_move_sum += moved
            self.proj_move_max = max(self.proj_move_max, moved)
        return moved

    def project_zones(self, hard=False, clamp_san=True, legalize=False):
        """Zone constraints. Legalize (hard=True) snaps inside units to 0.90 of
        the shell and outside units to 1.10. The running loop only retracts a
        unit that has actually crossed the membrane (0.98 / 1.02) and cancels
        the crossing velocity. A hard snap to 0.90 every step packed wardens
        onto a shared 28.8 m surface (their outer patrol edge) and undid
        velocity-level avoidance."""
        q = self.p - BAR_C; fb = np.sqrt((q[:, 0] ** 2 + q[:, 2] ** 2) / BAR_A ** 2 + q[:, 1] ** 2 / BAR_H ** 2) + 1e-9
        nb = q / np.array([BAR_A ** 2, BAR_H ** 2, BAR_A ** 2])
        nb /= np.linalg.norm(nb, axis=1, keepdims=True) + 1e-9
        # Legalize may use the design shells. The running loop only retracts a
        # unit that has gone through the membrane, and cancels the crossing
        # velocity. A hard snap to 0.90 packed wardens onto a shared 28.8 m
        # surface (their outer patrol edge) and undid velocity avoidance.
        if hard:
            in_lim, out_lim = 0.90, 1.10
        elif legalize:
            in_lim, out_lim = 0.99, 1.02
        else:
            in_lim, out_lim = 1.05, 0.95
        cap = None if (hard or legalize) else PROJ_MAX_MOVE

        def _nudge(i, dest):
            dest = np.asarray(dest, dtype=float)
            if cap is None:
                self.p[i] = dest
                return
            d = dest - self.p[i]
            L = float(np.linalg.norm(d))
            if L > cap:
                self.p[i] = self.p[i] + d * (cap / L)
            else:
                self.p[i] = dest

        for i in range(self.N):
            if self.docked[i] or self.sub[i] in ('pass_out', 'pass_in'): continue
            if self.sub[i] in ('to_gate', 'carry') and 0.85 < fb[i] < 1.15: continue
            vn = float(np.dot(self.v[i], nb[i]))
            if self.side(i):
                if fb[i] > in_lim:
                    tgt = 0.90 if hard else (0.99 if legalize else 1.0)
                    _nudge(i, BAR_C + q[i] * (tgt / fb[i]))
                    q[i] = self.p[i] - BAR_C
                    fb[i] = math.sqrt((q[i, 0] ** 2 + q[i, 2] ** 2) / BAR_A ** 2 + q[i, 1] ** 2 / BAR_H ** 2) + 1e-9
                # Only brake at the membrane (0.97), not at 0.90 (warden patrol edge).
                if (not hard) and fb[i] > 0.97 and vn > 0.0:
                    self.v[i] = self.v[i] - nb[i] * vn
            else:
                if fb[i] < out_lim:
                    tgt = 1.10 if hard else (1.02 if legalize else 1.0)
                    _nudge(i, BAR_C + q[i] * (tgt / fb[i]))
                    q[i] = self.p[i] - BAR_C
                if (not hard) and fb[i] < 1.03 and vn < 0.0:
                    self.v[i] = self.v[i] - nb[i] * vn
                rr = math.hypot(self.p[i, 0], self.p[i, 2]); fm_ = field_max(math.atan2(-self.p[i, 2], self.p[i, 0]))
                if rr > fm_:
                    dest = self.p[i].copy()
                    dest[[0, 2]] = dest[[0, 2]] * (fm_ / rr)
                    _nudge(i, dest)
        if clamp_san and SAN_RMAX < 90:     # v2.1: Sanitizer outer limit. Cancel outward
            # velocity at 19 m; only retract a unit that has gone past 19.5 m.
            # Snapping every patrol onto exactly 19 m packed them on a cylinder.
            for i in self.idx['sanitizer']:
                if self.state[i] != 'PATROLLING' or self.docked[i]: continue
                rr = math.hypot(self.p[i, 0], self.p[i, 2])
                if rr <= 1e-9: continue
                vr = (self.v[i, 0] * self.p[i, 0] + self.v[i, 2] * self.p[i, 2]) / rr
                if rr > SAN_RMAX and vr > 0.0:
                    self.v[i, 0] -= self.p[i, 0] / rr * vr
                    self.v[i, 2] -= self.p[i, 2] / rr * vr
                if rr > SAN_RMAX + 0.5:
                    dest = self.p[i].copy()
                    dest[[0, 2]] = dest[[0, 2]] * (SAN_RMAX / rr)
                    _nudge(i, dest)
        ylo = np.array([CASTES[c]['ylo'] for c in self.caste]) - 1.5; yhi = np.array([CASTES[c]['yhi'] for c in self.caste]) + 1.5
        free = np.array([x not in ('pass_out', 'pass_in') for x in self.sub])  # every unit except one passing a gate
        yc = np.clip(self.p[:, 1], ylo, yhi); hit = free & (yc != self.p[:, 1])
        if cap is None:
            self.p[free, 1] = yc[free]
        else:
            dy = yc - self.p[:, 1]
            step = np.clip(dy, -cap, cap)
            self.p[free, 1] = self.p[free, 1] + step[free]
        self.v[hit, 1] = 0.0
        do = self.p - ORB; do[:, 1] = 0.0; ro = np.linalg.norm(do, axis=1) + 1e-9   # core keep-out: a vertical cylinder
        keep_r = ORB_KEEP if hard else (ORB_KEEP - 2.0)
        m = (ro < keep_r) & ~self.docked & np.array([x not in ('handoff', 'to_core') for x in self.sub])
        # Push toward keep_r (not past it to ORB_KEEP on the running loop, which
        # was a 2 m snap whenever someone crossed 8 m).
        if m.any():
            dest = self.p.copy()
            dest[m] = self.p[m] + do[m] * ((keep_r - ro[m]) / ro[m])[:, None]
            if cap is None:
                self.p[m] = dest[m]
            else:
                d = dest[m] - self.p[m]
                L = np.linalg.norm(d, axis=1, keepdims=True) + 1e-12
                self.p[m] = self.p[m] + d * np.minimum(1.0, cap / L)
        if not hard:
            inward = m | ((ro < ORB_KEEP) & ~self.docked)
            if inward.any():
                nxy = do / ro[:, None]
                vn = np.sum(self.v * (-nxy), 1)
                push = inward & (vn > 0)
                self.v[push] += nxy[push] * vn[push, None]

    def side(self, i):
        """True when unit i belongs inside the barrier now."""
        c = self.caste[i]; sub = self.sub[i]
        if c in ('sanitizer', 'warden'): return True
        if c in ('tripwire', 'stalker'): return False
        return sub in ('', 'to_gate', 'to_core', 'handoff') or self.state[i] == 'PATROLLING'

    def step_threats(self):
        for T in self.threats:
            if not T['alive']: continue
            g = self.gates[T['gate']]; tgt = g.pt(6.0, 0) + np.array([0, 2.0, 0])
            d = tgt - T['p']; dist = np.linalg.norm(d)
            jink = np.array([math.sin(1.7 * self.t), 0.3 * math.sin(2.3 * self.t), math.cos(1.3 * self.t)]) * 2.5
            T['v'] = (d / max(dist, 1e-6)) * min(3.2, dist) + jink
            hunters = [i for i in range(self.N) if self.state[i] == 'ENGAGED_DEFENSE' and self.caste[i] == 'stalker']
            if hunters:
                close = min(np.linalg.norm(self.p[i] - T['p']) for i in hunters)
                if close < 8.0: T['v'] *= 0.35; T['hp'] -= DT / 6.0         # held and struck
            T['p'] = T['p'] + T['v'] * DT
            if T['hp'] <= 0: T['alive'] = False; g.threat = False

    def eye(self, i):
        """Red only on a real threat: hunters engaged on a threat node, wardens walling a threat gate."""
        if self.state[i] == 'ENGAGED_DEFENSE' and self.threats and self.threats[0]['alive']: return 'threat'
        if self.caste[i] == 'harvester' and self.state[i] != 'PATROLLING': return 'fetch'
        return 'caste'

    def set_blocked(self, *, emp=False, egress_muted=False):
        self.emp = bool(emp)
        self.egress_muted = bool(egress_muted)
        for g in self.gates.values():
            g.blocked = bool(self.emp or self.egress_muted)

    def _hud_keepout_force(self, F):
        """Soft Dispatch-bar keep-out for units outside the barrier.

        The free area's bottom edge is the bar top minus 24 px. Units that
        project below that line are eased out along camera-up (velocity only,
        no position snap).
        """
        outside = np.array([
            (not self.side(i)) and (not self.docked[i])
            and self.sub[i] not in ("pass_out", "pass_in")
            for i in range(self.N)
        ], dtype=bool)
        if not outside.any():
            return F
        rel = self.p - CAM_POS
        depth = np.maximum(rel @ CAM_FWD, 0.1)
        up = rel @ CAM_UP
        fy = 0.5 * HUD_VIEW_H / math.tan(math.radians(17.5))
        sy = HUD_VIEW_H / 2.0 - up * fy / depth
        over = outside & (sy > HUD_Y_LIM)
        if not over.any():
            return F
        overflow_m = (sy - HUD_Y_LIM) * depth / fy
        acc = np.clip(overflow_m * 3.0, 0.0, 8.0)
        F = F.copy()
        F[over] = F[over] + CAM_UP * acc[over, None]
        vn = self.v[over] @ CAM_UP
        down = vn < 0.0
        if down.any():
            idx = np.flatnonzero(over)[down]
            self.v[idx] = self.v[idx] - CAM_UP * vn[down, None]
        return F

    def _clamp_present_yaw(self, p, yaw):
        """Last clamp: 27 deg +- 5 cone around the projected camera-up at each unit."""
        if YAW_BIAS <= 0 or len(yaw) == 0:
            return yaw
        ax = screen_axis(p)
        u = np.stack([np.cos(yaw), np.sin(yaw)], 1)
        c_ = np.sum(u * ax, 1)
        s_ = ax[:, 0] * u[:, 1] - ax[:, 1] * u[:, 0]
        phi = np.arctan2(np.abs(s_), np.abs(c_))
        yb = YAW_BIAS + YAW_JIT * (
            2.0 * np.array([h(7.31 * i + 0.5) for i in range(len(yaw))]) - 1.0
        )
        hit = phi < yb
        if not hasattr(self, "present_cone_side") or len(self.present_cone_side) != len(yaw):
            self.present_cone_side = np.zeros(len(yaw))
        side = self.present_cone_side
        side[~hit] = 0.0
        nw = hit & (side == 0)
        side[nw] = np.where(s_[nw] * np.sign(c_[nw] + 1e-9) >= 0, 1.0, -1.0)
        self.present_cone_side = side
        if not hit.any():
            return yaw
        axs = ax * np.sign(c_ + 1e-9)[:, None]
        ca, sa = np.cos(yb), np.sin(yb)
        nx = axs[:, 0] * ca - axs[:, 1] * sa * side
        nz = axs[:, 0] * sa * side + axs[:, 1] * ca
        out = yaw.copy()
        out[hit] = np.arctan2(nz[hit], nx[hit])
        return out

    def resolve_contacts(self, sc, p, v, tent_off, iters=CONTACT_ITERS, body_move_cap=None, resolve_velocity=False):
        """Separate interpenetrating body and tentacle volumes in place.

        Each body (sample 0) and tentacle segment (samples 1 and 2) is a sphere
        from the existing capsule data. Tentacle contacts bend or slide the
        sample first; leftover penetration, and body-body contacts, move the
        head. A fixed iteration count keeps the 12 Hz path bounded. p, v and
        tent_off are updated in place.
        """
        live = ~self.docked
        mass = self.mass()
        n = len(p)
        p0 = p.copy()
        for _ in range(int(iters)):
            X, RAD = self.spine(sc, p=p, tent_off=tent_off)
            I, J, g, vec, si, sj = cap_pairs(X, RAD, p, live, 0.0, kinds=True)
            if len(I) == 0:
                break
            # Target a 0.5 mm clearance so stacked contacts clear in a few
            # passes instead of creeping toward the slop.
            if float((-g).max()) <= CONTACT_SLOP:
                break
            pen = -g + 2e-3
            active = pen > 0.0
            if not active.any():
                break
            I, J, vec, si, sj, pen = I[active], J[active], vec[active], si[active], sj[active], pen[active]
            mi, mj = mass[I], mass[J]
            wi = np.where(mi > mj, 0.0, np.where(mi < mj, 1.0, 0.5))
            di = (pen * wi)[:, None] * vec
            dj = (pen * (1.0 - wi))[:, None] * (-vec)
            dp = np.zeros((n, 3))
            dtent = np.zeros((n, 2, 3))
            tent_i = si > 0
            tent_j = sj > 0
            if (~tent_i).any():
                np.add.at(dp, I[~tent_i], di[~tent_i])
            if (~tent_j).any():
                np.add.at(dp, J[~tent_j], dj[~tent_j])
            for k in np.nonzero(tent_i)[0]:
                dtent[I[k], si[k] - 1] += di[k]
            for k in np.nonzero(tent_j)[0]:
                dtent[J[k], sj[k] - 1] += dj[k]
            tent_off += dtent
            rad = np.linalg.norm(tent_off, axis=2)
            over = rad > TENT_BEND_MAX
            if over.any():
                scale = np.ones_like(rad)
                scale[over] = TENT_BEND_MAX / (rad[over] + 1e-12)
                spill = tent_off * (1.0 - scale)[:, :, None]
                tent_off *= scale[:, :, None]
                dp += spill.sum(axis=1)
            p += dp
        if body_move_cap is not None:
            dp = p - p0
            nd = np.linalg.norm(dp, axis=1)
            over = nd > body_move_cap
            if over.any():
                dp[over] *= (body_move_cap / (nd[over] + 1e-9))[:, None]
                p[:] = p0 + dp
        if resolve_velocity and v is not None:
            X, RAD = self.spine(sc, p=p, tent_off=tent_off)
            I, J, g, vec, si, sj = cap_pairs(X, RAD, p, live, 0.25, kinds=True)
            if len(I):
                vn = np.sum((v[I] - v[J]) * vec, axis=1)
                hit = vn < 0.0
                if hit.any():
                    mi, mj = mass[I[hit]], mass[J[hit]]
                    wi = np.where(mi > mj, 0.0, np.where(mi < mj, 1.0, 0.5))
                    dvn = vn[hit]
                    nrm = vec[hit]
                    np.add.at(v, I[hit], (-wi * dvn)[:, None] * nrm)
                    np.add.at(v, J[hit], ((1.0 - wi) * dvn)[:, None] * nrm)
        return p, v, tent_off

    def penetration_by_kind(self, use_present=False):
        """Max penetration (m) for body-body, body-tentacle and tentacle-tentacle.

        0 if that class of volume is clear. Same 3D capsule metric as cap_pairs. When use_present is True, uses the displayed pose and
        the presented tentacle bends.
        """
        par = [CASTES[c] for c in self.caste]
        sc = np.array([C['scale'] for C in par]) * self.scale_k
        if use_present and self.smoother.ready:
            p = self.smoother.x
            tent = getattr(self, 'present_tent', self.tent_off)
        else:
            p = self.p
            tent = self.tent_off
        X, RAD = self.spine(sc, p=p, tent_off=tent)
        live = ~self.docked
        I, _J, gap, _ = cap_sample_gaps(X, RAD, p, live, 0.0)
        out = {'body_body': 0.0, 'body_tentacle': 0.0, 'tentacle_tentacle': 0.0}
        if len(I) == 0:
            return out
        # 9 sample pairs: (si, sj) with si = k // 3, sj = k % 3.
        keys = []
        for si in range(3):
            for sj in range(3):
                if si == 0 and sj == 0:
                    keys.append('body_body')
                elif si == 0 or sj == 0:
                    keys.append('body_tentacle')
                else:
                    keys.append('tentacle_tentacle')
        for col, key in enumerate(keys):
            worst = float((-gap[:, col]).max()) if len(gap) else 0.0
            if worst > out[key]:
                out[key] = worst
        return out

    def present(self, dt=DT):
        yaw = np.arctan2(self.face[:, 2], self.face[:, 0])
        p, yaw = self.smoother.step(self.p, yaw, dt)
        # Presented tentacle bends follow the sim, then a hard non-penetration
        # pass on the displayed pose replaces the old catch-up walk.
        if self.present_tent.shape != self.tent_off.shape:
            self.present_tent = self.tent_off.copy()
        else:
            self.present_tent += (self.tent_off - self.present_tent) * (1.0 - math.exp(-dt / TENT_RELAX))
        par = [CASTES[c] for c in self.caste]
        sc = np.array([C['scale'] for C in par]) * self.scale_k
        self.resolve_contacts(
            sc, self.smoother.x, self.smoother.v, self.present_tent,
            iters=16,
            resolve_velocity=True,
        )
        p = self.smoother.x.copy()
        # Cone is the last clamp on presented yaw, after 0.25 s smoothing, so
        # the damper cannot pull a silhouette back through screen-vertical.
        return p, self._clamp_present_yaw(p, yaw)

    def overlap_stats(self, use_present=True):
        par = [CASTES[c] for c in self.caste]
        sc = np.array([C['scale'] for C in par]) * self.scale_k
        if use_present and self.smoother.ready:
            p = self.smoother.x
            tent = getattr(self, 'present_tent', self.tent_off)
        else:
            p = self.p
            tent = self.tent_off
        X, RAD = self.spine(sc, p=p, tent_off=tent)
        live = ~self.docked
        I, J, g, _ = cap_pairs(X, RAD, p, live, 8.0)
        n_live = int(live.sum())
        pairs = n_live * (n_live - 1) // 2
        if pairs <= 0 or len(I) == 0:
            return {"touching": 0.0, "real": 0.0, "touching_pairs": 0.0, "real_pairs": 0.0,
                    "pairs": float(pairs), "n_live": float(n_live), "min_gap": 99.0}
        units_touch = len(set(I[g < 0.0].tolist() + J[g < 0.0].tolist()))
        units_real = len(set(I[g < -0.05].tolist() + J[g < -0.05].tolist()))
        return {
            "touching": units_touch / max(n_live, 1),
            "real": units_real / max(n_live, 1),
            "touching_pairs": float(np.count_nonzero(g < 0.0)) / max(pairs, 1),
            "real_pairs": float(np.count_nonzero(g < -0.05)) / max(pairs, 1),
            "pairs": float(pairs),
            "n_live": float(n_live),
            "min_gap": float(g.min()) if len(g) else 99.0,
        }
