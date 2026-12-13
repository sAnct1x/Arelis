"""Pass F free-flow constants, geometry/field helpers, capsule pair math, and Gate."""

from __future__ import annotations

import math
import os

import numpy as np

DT = 1.0 / 30.0
ORB = np.array([0.0, 1.6, 0.0]); ORB_KEEP = 11.0           # core keep-out: no unit capsule inside 11 m of the orb centre
BAR_C = np.array([0.0, 0.5, 0.0]); BAR_A = 38.0; BAR_H = 13.0  # barrier: 38 / 13 / 38 (35 missed the touching cap; sphere scale 0.76 / 0.26 / 0.76)
PERIM = 44.0; SRC_R = 45.0; FIELD_MAX = 54.6875               # FIELD_MAX is the far-side limit; field_max(theta) is the real bound
# Official overview plate, used by the Dispatch-bar keep-out (no snap).
HUD_VIEW_W = 2110.0
HUD_VIEW_H = 1306.0
HUD_DISPATCH_H = 80.0  # 48 + 20 + 12, matches overseer_runtime.HUD_DISPATCH_H
HUD_MARGIN_Y = float(round(HUD_VIEW_H * 0.02))
HUD_Y_LIM = HUD_VIEW_H - HUD_MARGIN_Y - HUD_DISPATCH_H - 24.0  # bar top minus 24 px


def field_max(theta):
    """Outer limit of the field by bearing, scaled with the barrier (BAR_A/32 of the v2 44/50/40 shape)."""
    s_ = math.sin(theta)
    return (44.0 + 6.0 * max(0.0, s_) ** 2 - 4.0 * max(0.0, -s_) ** 2) * (BAR_A / 32.0)


GATE_R_AP = 1.7                                              # gateway aperture radius (frame 1.28 x)
LANE_OFF = 0.85                                              # two lanes per gate, side by side: out lane +t, in lane -t
PASS_START = 2.5                                             # the pass state (right of way) starts 2.5 m before the gate plane
LANE_GAP = 0.4                                               # s between two passes in the same lane (v1: 0.8)
# v2.1 knobs (TYCHO-v2.1.md): end-on yaw bias, Sanitizer leash, Sanitizer mass, Sanitizer scan depth
YAW_BIAS = math.radians(float(os.environ.get('FF_YAWBIAS', '27')))     # v2.1: cone half-angle off screen-vertical
YAW_JIT = math.radians(float(os.environ.get('FF_YAWJIT', '5')))        # v2.1: per-unit spread of the cone angle (+-)
SAN_LEASH = float(os.environ.get('FF_SANLEASH', '1.5'))                 # radial spring (m/s^2 per m) beyond SAN_RHOME, after the separation share
SAN_RHOME = float(os.environ.get('FF_SANRHOME', '15.5')); SAN_RMAX = float(os.environ.get('FF_SANRMAX', '18.5'))  # leash start, hard clamp (zone 11-18.5)
SAN_MASS = float(os.environ.get('FF_SANMASS', '2'))                     # spacing mass of a patrolling Sanitizer (v2.1: 2)
SAN_SCAN = float(os.environ.get('FF_SANSCAN', '15.0'))                  # scan spot depth inside the gate (m); v2.1: 15
PICKET_OFF = float(os.environ.get('FF_PICKOFF', '5.0')); PICKET_OUT = float(os.environ.get('FF_PICKOUT', '4.0'))
# Tripwire picket station: 4 m outside the shell, 5 m beside the gate axis = 2 m clear of the gate frame edge (frame radius 1.28 x 1.7 = 2.2 m,
# + 2 m, + 0.8 m head radius). A literal 2 m off the axis put the picket inside the lane corridor (+-2.5 m) and on the work slots.
G = 9.81
SCALE_K = 1.0   # overview scale rule factor (set by Sim from the inside-barrier count)
KMIN = float(os.environ.get("FF_KMIN", "0.64"))  # overview scale floor (v1: 0.6; the camera is 12 % further back)
HEAD_L = 2.0                                     # head length at scale 1 (sentinel_geo.HEAD_L)
HEAD_MIN_PX = float(os.environ.get("FF_HEADPX", "24"))   # minimum head length on screen at the overview (px at 1306 px tall)
HEAD_MAX_MUL = 1.4                               # the head floor never makes a head more than 1.4 x its body scale
COLLAR_X = -0.93                                 # tentacle roots (sentinel_geo.COLLAR_X); tentacles shift back by COLLAR_X x (sh - s)
# silhouette capsule per unit (head + trailing tentacles + comet spread), in units of scale s:
# spine samples at +0.6 s (head, r 1.4 s), -1.6 s (r 1.5 s), -4.4 s (r 2.7 s) along the facing direction
# -> covers nose +2.0 s .. tail -7.1 s: full sentinel length L = 9.1 s, comet spread up to 5.4 s, mean width 3.7 s
CAP_X = np.array([0.6, -1.6, -4.4]); CAP_R = 1.4      # legacy names kept for capgap.py (head-centred view)
CAP_RS = np.array([1.4, 1.5, 2.7])                   # per-sample radius (x scale): head+claws, mid tentacles, comet-spread tips
CAP_T = np.array([0.6, 1.6, 4.4])                    # sample offsets (x scale): head ahead on the facing dir, tentacles behind
# CAP_T / CAP_RS were fitted to the rendered Pass E silhouettes (src/fit_spine.py): 3.0% of silhouette pixels fall outside
# tentacle speed per state (same table as scene_f / Pass E runtime tentacle_speed)
TENT_SPEED = dict(PATROLLING=0.55, DOCKED=0.55, VECTORING=2.2, ENGAGED_DEFENSE=2.5, ENGAGED_HARVEST=1.8, RETURNING=1.8, ENGAGED_SANITIZE=1.1)
# Density-cap footprint padding (m). Not a motion keep-away floor.
GAP_CAP = 1.0
# Contact resolve: fixed iterations, a tiny allowed remainder, and how far a
# tentacle sample may bend before leftover penetration moves the body.
CONTACT_ITERS = 12
CONTACT_SLOP = 1e-4
TENT_BEND_MAX = 2.5
TENT_RELAX = 1.0  # seconds; tentacle offsets spring back to the trailing pose
CAM_D = 126.4                                 # overview camera (barrier 38); target, pitch, fov unchanged
CAM_TARGET = np.array([0.0, -6.0, -3.0])
CAM_PITCH = math.radians(31.6864)
CAM_FWD = np.array([0.0, -math.sin(CAM_PITCH), -math.cos(CAM_PITCH)])
CAM_UP = np.array([0.0, math.cos(CAM_PITCH), -math.sin(CAM_PITCH)])
CAM_RIGHT = np.array([1.0, 0.0, 0.0])
CAM_POS = CAM_TARGET - CAM_FWD * CAM_D
CAM_FPX = 653.0 / math.tan(math.radians(17.5))


def screen_axis(P):
    """Plan direction that projects to screen-vertical at the overview camera."""
    n = np.cross(np.atleast_2d(P) - CAM_POS, CAM_UP)
    ax = np.stack([-n[:, 2], n[:, 0]], 1)
    return ax / (np.linalg.norm(ax, axis=1, keepdims=True) + 1e-9)


def head_scale(P, s):
    """Head scale with the overview pixel floor: head length >= HEAD_MIN_PX, capped at HEAD_MAX_MUL x s."""
    depth = np.maximum((np.atleast_2d(P) - CAM_POS) @ CAM_FWD, 1.0)
    return np.minimum(np.maximum(s, HEAD_MIN_PX * depth / (HEAD_L * CAM_FPX)), HEAD_MAX_MUL * s)


def bearing_pt(theta, r, y):
    return np.array([r * math.cos(theta), y, -r * math.sin(theta)])


# ---- castes: role, zone and motion signature (SPEC.md section 3 table) ----
CASTES = {
    #            role        vmin vmax amax turn  sepR  nbr  kAli kCoh wander ylo  yhi  bankMax scale
    'sanitizer': dict(role='defender', vmin=1.2, vmax=3.2, amax=3.0, turn=1.6, sepR=3.2, nbr=9.0, kAli=0.35, kCoh=0.30,
                      wander=0.9, ylo=0.0, yhi=2.5, bank=20, scale=0.72, rlo=11.0, rhi=18.5),
    'warden':    dict(role='defender', vmin=2.5, vmax=5.5, amax=4.5, turn=1.2, sepR=4.2, nbr=12.0, kAli=1.0, kCoh=0.45,
                      wander=0.6, ylo=-0.5, yhi=2.5, bank=28, scale=0.90, rlo=18.5, rhi=27.0),
    'tripwire':  dict(role='hunter', vmin=0.0, vmax=2.6, amax=2.0, turn=0.9, sepR=6.0, nbr=0.0, kAli=0.0, kCoh=0.0,
                      wander=0.0, ylo=0.5, yhi=2.0, bank=10, scale=0.95, rlo=34.0, rhi=44.0),
    'stalker':   dict(role='hunter', vmin=4.0, vmax=9.0, amax=8.0, turn=0.9, sepR=9.0, nbr=0.0, kAli=0.0, kCoh=0.0,
                      wander=0.5, ylo=1.0, yhi=4.0, bank=40, scale=1.00, rlo=36.0, rhi=51.0, sprint=15.0, turnChase=2.2),
    'harvester': dict(role='gatherer', vmin=1.0, vmax=6.5, amax=5.0, turn=1.4, sepR=3.6, nbr=8.0, kAli=0.6, kCoh=0.0,
                      wander=0.35, ylo=-0.5, yhi=2.5, bank=24, scale=0.90, rlo=14.2, rhi=30.6, carry=4.6),
}
CASTE_IDS = list(CASTES)
SOURCES = [('arxiv', 'arXiv', math.radians(8.0), '#8fd3ff'), ('wikipedia', 'Wikipedia', math.radians(128.0), '#a78bfa'),
           ('horizons', 'Horizons', math.radians(62.0), '#7ee0c8'), ('web', 'Web', math.radians(160.0), '#e879f9')]
# watched ports (warden.py:31-36 _DEFAULT_WATCHED_PORTS) -> port gateways in the near half
PORTS = [(8765, 'LAN ingest', 'lan'), (8766, 'Core IPC', 'loopback'), (11434, 'Ollama', 'loopback'), (8790, 'Command bridge', 'loopback')]
PORT_BEARINGS = [math.radians(a) for a in (348.0, 292.0, 248.0, 205.0)]
MAX_GATES = 8


def h(x):   # GLSL hash, same as the tentacle seeds
    v = math.sin(x) * 43758.5453; return v - math.floor(v)


def flow(p, t, ph):
    """Wander flow field (sum of sines, divergence-light): same maths in the app step."""
    x, y, z = p[..., 0], p[..., 1], p[..., 2]
    return np.stack([np.sin(0.21 * z + 0.37 * t + ph) + 0.5 * np.sin(0.13 * y - 0.23 * t + 2.1 * ph),
                     0.35 * np.sin(0.17 * x + 0.29 * t + 1.3 * ph),
                     np.sin(0.19 * x - 0.31 * t + 0.7 * ph) + 0.5 * np.sin(0.11 * y + 0.41 * t + ph)], -1)


def footprint(k):
    """m^2 one unit needs: (L 9.1 s + gap) x (mean silhouette width 3.7 s + gap) at mean inside scale 0.86 x k"""
    s = 0.86 * k; return (9.1 * s + GAP_CAP) * (3.7 * s + GAP_CAP)


A_INSIDE = math.pi * ((BAR_A - 2.0) ** 2 - ORB_KEEP ** 2)        # usable annulus, 2 m off the wall
PACK_LOW = 0.65
PACK_HIGH = 0.55  # SPEC 7.2: above 100 units
DENSITY_SWITCH = 100


def pack_for(n_units):
    env = os.environ.get("FF_PACK")
    if env:
        return float(env)
    return PACK_HIGH if int(n_units) > DENSITY_SWITCH else PACK_LOW


def inside_cap(k, n_units=0):
    return int(pack_for(n_units) * A_INSIDE / footprint(k))


def field_edge_points(n=16):
    pts = []
    for i in range(n):
        th = 2.0 * math.pi * i / n
        r = field_max(th)
        pts.append({
            "x": r * math.cos(th),
            "y": 0.02,
            "z": -r * math.sin(th),
        })
    return pts


def cap_sample_gaps(X, RAD, P, live, reach):
    """Broad phase on head centres, then all 3x3 sample gaps in world space.

    Sample 0 is the body (head), samples 1 and 2 are tentacle segments.
    Returns I, J, gap (M, 9), and unit directions (M, 9, 3) pointing from
    j's sample toward i's sample. M may be 0. This is a 3D solid metric, so
    two units stacked in depth can be close on screen without penetrating.
    """
    DP = P[:, None, :] - P[None, :, :]
    D = np.linalg.norm(DP, axis=2)
    ext = np.max(np.linalg.norm(X - P[:, None, :], axis=2) + RAD, axis=1)          # per-unit reach of its samples
    lim = ext[:, None] + ext[None, :] + reach
    I, J = np.nonzero(np.triu(D < lim, 1) & live[:, None] & live[None, :])
    empty_v = np.zeros((0, 9, 3))
    if len(I) == 0:
        return I, J, np.zeros((0, 9)), empty_v
    DX = X[I][:, :, None, :] - X[J][:, None, :, :]                                       # (M,3,3,3)
    RX = np.linalg.norm(DX, axis=-1).reshape(len(I), 9) + 1e-6
    rr = (RAD[I][:, :, None] + RAD[J][:, None, :]).reshape(len(I), 9)
    gap = RX - rr
    v = DX.reshape(len(I), 9, 3) / RX[:, :, None]
    return I, J, gap, v


def cap_pairs(X, RAD, P, live, reach, kinds=False):
    """Candidate pairs i<j with a sample gap under reach.

    Returns I, J, the closest-sample clear gap, and the unit 3D push vector
    (i away from j). With kinds=True, also the sample indices of that closest
    pair (0 is body, 1 and 2 are tentacle segments).
    """
    I, J, gap, dirs = cap_sample_gaps(X, RAD, P, live, reach)
    if len(I) == 0:
        empty = (I, J, np.zeros(0), np.zeros((0, 3)))
        if kinds:
            return (*empty, np.zeros(0, dtype=int), np.zeros(0, dtype=int))
        return empty
    a = gap.argmin(1)
    rows = np.arange(len(I))
    g = gap[rows, a]
    v = dirs[rows, a]
    keep = g < reach
    si = a // 3
    sj = a % 3
    out = (I[keep], J[keep], g[keep], v[keep])
    if kinds:
        return (*out, si[keep], sj[keep])
    return out


class Gate:
    def __init__(self, gid, kind, theta, label, color, sub=''):
        self.id, self.kind, self.theta, self.label, self.color, self.sub = gid, kind, theta, label, color, sub
        self.c = bearing_pt(theta, BAR_A, BAR_C[1]); self.n = np.array([math.cos(theta), 0, -math.sin(theta)])
        self.t = np.cross(np.array([0, 1.0, 0]), self.n)
        self.want = 'closed'; self.open = 0.0; self.state = 'closed'; self.traffic_in = 0.0; self.traffic_out = 0.0
        self.lane_free = {+1: 0.0, -1: 0.0}; self.queue = {+1: [], -1: []}; self.threat = False; self.blocked = False

    def pt(self, along, lane):   # along > 0 outside, < 0 inside
        return self.c + self.n * along + self.t * (LANE_OFF * lane)

    def step(self, dt, now):
        target = 0.0 if (self.blocked or self.want == 'closed') else 1.0
        rate = dt / 0.6 if target > self.open else dt / 0.8     # open 0.6 s, close 0.8 s
        self.open = min(target, self.open + rate) if target > self.open else max(target, self.open - rate)
        self.traffic_in *= math.exp(-dt / 0.8); self.traffic_out *= math.exp(-dt / 0.8)
        self.state = ('threat' if self.threat else 'blocked' if self.blocked else
                      'in' if self.traffic_in > 0.2 else 'out' if self.traffic_out > 0.2 else 'open' if self.open > 0.5 else 'closed')
