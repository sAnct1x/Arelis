"""Scene geometry the rolling-smoke solver can *see*: Arelis's silhouette and the tree's limbs.

* Her body is a signed-distance field of tapered capsules hung on her **live skeleton**
  (Avatar.qml ``joints``: 17 CC_Base bones projected to the screen every frame she is posed),
  so the smoke stays fixed to her whatever she animates. Radii and offsets were calibrated
  against her idle render (1440x810, FIGURE_SCALE 0.85) and are in units of her height
  ``H = 2 * (1 - her_y)`` (her hub sits half her height above her soles, persona_stage).
  Before she is posed (or without a skeleton) the calibrated idle skeleton stands in.
* The tree is the exact trunk and limb Beziers of ``qq3d/orbit/common.glsl`` (trunkAt,
  limbStart, nodeTip, minorSpec, limbAt), so the smoke runs along the branches actually drawn.

All outputs are in normalized window coordinates (u right, v down, 0..1).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from arelis.ui.persona_face.aether_fluid import FluidAnchors

# Calibration frame: her height in px at 1440x810 (0.85 * 810).
_H_PX = 688.5

# Avatar.qml jointNames, in order.
JOINT_NAMES = (
    "CC_Base_Head", "CC_Base_NeckTwist01", "CC_Base_Spine02", "CC_Base_Waist", "CC_Base_Pelvis",
    "CC_Base_L_Thigh", "CC_Base_L_Calf", "CC_Base_L_Foot",
    "CC_Base_R_Thigh", "CC_Base_R_Calf", "CC_Base_R_Foot",
    "CC_Base_L_Upperarm", "CC_Base_L_Forearm", "CC_Base_L_Hand",
    "CC_Base_R_Upperarm", "CC_Base_R_Forearm", "CC_Base_R_Hand",
)
HEAD, NECK, CHEST, WAIST, PELVIS = 0, 1, 2, 3, 4
L_THIGH, L_CALF, L_FOOT, R_THIGH, R_CALF, R_FOOT = 5, 6, 7, 8, 9, 10
L_UP, L_FORE, L_HAND, R_UP, R_FORE, R_HAND = 11, 12, 13, 14, 15, 16

# Her idle skeleton as measured live (px from her hub at the calibration frame).
IDLE_JOINTS_PX = np.array(
    [
        (-6.4, -209.9), (-4.9, -188.2), (-3.4, -104.2), (-3.3, -51.0), (-3.8, -29.2),
        (28.3, -20.8), (28.5, 137.9), (25.8, 291.4),
        (-36.0, -22.0), (-56.4, 132.6), (-59.8, 288.6),
        (47.0, -169.3), (72.9, -87.8), (72.6, -20.9),
        (-53.3, -167.3), (-80.8, -88.0), (-91.3, -23.6),
    ],
    dtype=np.float64,
)
# Her hub sits this far below her pelvis along her spine (H units): the body frame's origin.
_HUB_BELOW_PELVIS = 29.2 / _H_PX

# Capsule chain points: ("lerp", a, b, t) is a + (b - a) t; ("ext", a, b, d) runs on past b
# along a -> b by d calibration px. Each with a radius in calibration px.
_Pt = tuple[str, int, int, float, float]
_TORSO: tuple[_Pt, ...] = (
    ("lerp", NECK, CHEST, 0.643, 44), ("lerp", NECK, CHEST, 0.833, 47),
    ("lerp", CHEST, WAIST, 0.377, 39), ("lerp", WAIST, PELVIS, 0.136, 36),
    ("ext", CHEST, PELVIS, 39, 63), ("ext", CHEST, PELVIS, 47, 56), ("ext", CHEST, PELVIS, 55, 26),
)


def _leg(th: int, ca: int, ft: int) -> tuple[_Pt, ...]:
    return (
        ("lerp", th, ca, 0.39, 32), ("lerp", th, ca, 0.85, 22), ("lerp", ca, ft, 0.27, 20),
        ("ext", ca, ft, 11, 11), ("ext", ca, ft, 47, 11),
    )


def _arm(up: int, fo: int, ha: int) -> tuple[_Pt, ...]:
    return (
        ("lerp", up, fo, 0.0, 16), ("lerp", up, fo, 1.0, 12),
        ("ext", fo, ha, 14, 10), ("ext", fo, ha, 46, 11),
    )


_LEGS = (_leg(L_THIGH, L_CALF, L_FOOT), _leg(R_THIGH, R_CALF, R_FOOT))
_ARMS = (_arm(L_UP, L_FORE, L_HAND), _arm(R_UP, R_FORE, R_HAND))
_HEAD = (("ext", NECK, HEAD, 12, 36), ("ext", NECK, HEAD, 35, 36))
_NECK = (("ext", CHEST, NECK, 4, 14), ("lerp", NECK, CHEST, 0.27, 16))

# Bands along her spine in H units (dy from the hub, + down): the bodice starts under her
# collarbones, her midriff stays bare in the middle.
BUST_TOP = -0.215
MIDRIFF = (-0.150, -0.040)


def her_height(anchors: FluidAnchors) -> float:
    return max(0.2, 2.0 * (1.0 - anchors.her_y))


def idle_joints(anchors: FluidAnchors) -> np.ndarray:
    """Her calibrated idle skeleton in normalized window (u, v), (17, 2)."""
    hh = her_height(anchors)
    off = IDLE_JOINTS_PX / _H_PX * hh
    return np.stack(
        [anchors.her_x + off[:, 0] / anchors.aspect, anchors.her_y + off[:, 1]], axis=1
    )


def _to_h(anchors: FluidAnchors, u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Normalized window coords -> H units (isotropic), relative to her anchor hub."""
    hh = her_height(anchors)
    return (u - anchors.her_x) * anchors.aspect / hh, (v - anchors.her_y) / hh


def _points(chain: tuple[_Pt, ...], j: np.ndarray) -> list[tuple[float, float, float]]:
    out: list[tuple[float, float, float]] = []
    for kind, a, b, t, r in chain:
        pa, pb = j[a], j[b]
        if kind == "lerp":
            p = pa + (pb - pa) * t
        else:
            d = pb - pa
            p = pb + d / max(float(np.hypot(*d)), 1e-6) * (t / _H_PX)
        out.append((float(p[0]), float(p[1]), r / _H_PX))
    return out


def _chain_sdf(
    px: np.ndarray,
    py: np.ndarray,
    pts: list[tuple[float, float, float]],
    vel: list[tuple[float, float]] | None = None,
    out_v: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """Signed distance (H units) to a chain of tapered capsules.

    With ``vel`` (each point's velocity) and ``out_v`` (best distance, vx, vy), the velocity of
    the nearest capsule point is written wherever this chain is the nearest so far.
    """
    n_seg = len(pts) - 1
    if n_seg <= 0:
        return np.full(px.shape, 1e3, dtype=np.float32)
    f0 = np.float32(0.0)
    f1 = np.float32(1.0)
    if n_seg == 1:
        ax, ay, ar = np.float32(pts[0][0]), np.float32(pts[0][1]), np.float32(pts[0][2])
        bx, by, br = np.float32(pts[1][0]), np.float32(pts[1][1]), np.float32(pts[1][2])
        dx, dy = np.float32(bx - ax), np.float32(by - ay)
        inv_ll = np.float32(1.0 / max(float(dx * dx + dy * dy), 1e-9))
        h = (((px - ax) * dx + (py - ay) * dy) * inv_ll).clip(f0, f1)
        qx = px - (ax + dx * h)
        qy = py - (ay + dy * h)
        d = np.sqrt(qx * qx + qy * qy) - (ar + np.float32(br - ar) * h)
        if vel is not None and out_v is not None:
            best, bvx, bvy = out_v
            win = d < best
            if np.any(win):
                hw = h[win]
                bvx[win] = np.float32(vel[0][0]) + np.float32(vel[1][0] - vel[0][0]) * hw
                bvy[win] = np.float32(vel[0][1]) + np.float32(vel[1][1] - vel[0][1]) * hw
                best[win] = d[win]
        return d

    # Vectorize all segments of the chain in a single (K, H, W) float32 tensor pass.
    p = np.asarray(pts, dtype=np.float32)
    pa = p[:-1]
    pb = p[1:]
    ax, ay, ar = pa[:, 0:1, None], pa[:, 1:2, None], pa[:, 2:3, None]
    dx = pb[:, 0:1, None] - ax
    dy = pb[:, 1:2, None] - ay
    dr = pb[:, 2:3, None] - ar
    inv_ll = np.float32(1.0) / np.maximum(dx * dx + dy * dy, np.float32(1e-9))
    px3, py3 = px[None, ...], py[None, ...]
    h = (((px3 - ax) * dx + (py3 - ay) * dy) * inv_ll).clip(f0, f1)
    qx = px3 - (ax + dx * h)
    qy = py3 - (ay + dy * h)
    d_all = np.sqrt(qx * qx + qy * qy) - (ar + dr * h)
    if vel is not None and out_v is not None:
        best, bvx, bvy = out_v
        idx = np.argmin(d_all, axis=0)
        yy, xx = np.ogrid[: px.shape[0], : px.shape[1]]
        d_min = d_all[idx, yy, xx]
        win = d_min < best
        if np.any(win):
            wi = idx[win]
            hw = h[wi, win]
            v_arr = np.asarray(vel, dtype=np.float32)
            v0 = v_arr[:-1]
            dv = v_arr[1:] - v0
            bvx[win] = v0[wi, 0] + dv[wi, 0] * hw
            bvy[win] = v0[wi, 1] + dv[wi, 1] * hw
            best[win] = d_min[win]
        return d_min
    return d_all.min(axis=0)


def body_sdfs(
    anchors: FluidAnchors,
    u: np.ndarray,
    v: np.ndarray,
    joints: np.ndarray | None = None,
    joint_vel: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Her silhouette's signed-distance fields (H units, negative inside) on the grid (u, v).

    ``joints``: her live skeleton (17, 2) in normalized window coords (None: her idle pose).
    ``joint_vel``: their velocities in normalized window units per second (optional).

    ``body``: all of her (the obstacle). ``dress``: torso + legs (where smoke may wrap).
    ``bare``: head, neck and arms (kept clean). ``dx``/``dy``: her body frame (H units,
    along and across her spine from her hub, so the bands follow her when she leans).
    With ``joint_vel``: ``vx``/``vy`` her surface velocity (normalized units / s) nearest each cell.
    """
    hh = her_height(anchors)
    jw = idle_joints(anchors) if joints is None else np.asarray(joints, dtype=np.float64)
    jx, jy = _to_h(anchors, jw[:, 0], jw[:, 1])
    j = np.stack([jx, jy], axis=1)
    px, py = _to_h(anchors, u, v)
    px = px.astype(np.float32)
    py = py.astype(np.float32)

    out_v = None
    vels: list[list[tuple[float, float]] | None] = [None] * 7
    chains = (_TORSO, _LEGS[0], _LEGS[1], _ARMS[0], _ARMS[1], _HEAD, _NECK)
    if joint_vel is not None:
        # Velocities in H units / s; capsule points move with their bones (lerp is linear,
        # "ext" points ride their far bone).
        jv = np.asarray(joint_vel, dtype=np.float64)
        jvh = np.stack([jv[:, 0] * anchors.aspect / hh, jv[:, 1] / hh], axis=1)
        for k, ch in enumerate(chains):
            vels[k] = [
                tuple(jvh[a] + (jvh[b] - jvh[a]) * t) if kind == "lerp" else tuple(jvh[b])
                for kind, a, b, t, _r in ch
            ]  # type: ignore[misc]
        out_v = (
            np.full(px.shape, 1e3, dtype=np.float32),
            np.zeros(px.shape, dtype=np.float32),
            np.zeros(px.shape, dtype=np.float32),
        )

    sd = [_chain_sdf(px, py, _points(ch, j), vels[k], out_v) for k, ch in enumerate(chains)]
    torso, leg_l, leg_r, arm_l, arm_r, head, neck = sd
    dress = np.minimum(torso, np.minimum(leg_l, leg_r))
    bare = np.minimum(np.minimum(arm_l, arm_r), np.minimum(head, neck))

    # Her body frame: origin under her pelvis along her spine, dy down her spine.
    up = j[NECK] - j[PELVIS]
    up = up / max(float(np.hypot(*up)), 1e-6)
    origin = j[PELVIS] - up * _HUB_BELOW_PELVIS
    rx, ry = px - origin[0], py - origin[1]
    dyf = -(rx * up[0] + ry * up[1])
    dxf = rx * -up[1] + ry * up[0]
    res = {
        "body": np.minimum(dress, bare),
        "dress": dress,
        "bare": bare,
        "dx": dxf.astype(np.float32),
        "dy": dyf.astype(np.float32),
    }
    if out_v is not None:
        res["vx"] = (out_v[1] * hh / anchors.aspect).astype(np.float32)
        res["vy"] = (out_v[2] * hh).astype(np.float32)
    return res


def body_bounds(
    anchors: FluidAnchors, joints: np.ndarray | None, pad: float
) -> tuple[float, float, float, float]:
    """(u0, u1, v0, v1) around her skeleton, padded by ``pad`` H units (plus her head)."""
    jw = idle_joints(anchors) if joints is None else np.asarray(joints, dtype=np.float64)
    hh = her_height(anchors)
    pu = (pad + 0.06) * hh / anchors.aspect
    pv = (pad + 0.06) * hh
    return (
        float(jw[:, 0].min() - pu), float(jw[:, 0].max() + pu),
        float(jw[:, 1].min() - pv - 0.06 * hh), float(jw[:, 1].max() + pv),
    )


def floor_polyline(
    anchors: FluidAnchors, joints: np.ndarray | None, samples: int = 48
) -> np.ndarray:
    """Her feet -> the tree's foot along the floor, (N, 2) normalized: the base's smoke rail.

    It starts under her trailing (tree-side) foot and settles onto the floor line the tree
    stands on, with the same low wandering arc as common.glsl floorAt.
    """
    jw = idle_joints(anchors) if joints is None else np.asarray(joints, dtype=np.float64)
    hh = her_height(anchors)
    foot = jw[R_FOOT] if jw[R_FOOT, 0] < jw[L_FOOT, 0] else jw[L_FOOT]
    a = np.array([foot[0], min(0.992, foot[1] + 0.042 * hh)])
    b = np.array([anchors.tree_base_x, anchors.tree_base_y - 0.016])
    s = np.linspace(0.0, 1.0, samples)
    c1 = a + (b - a) * 0.36 + np.array([0.0, 0.003])
    c2 = b + np.array([0.050, 0.022])
    pts = _bez3(a, c1, c2, b, s)
    pts[:, 1] += 0.005 * np.sin(math.tau * s * 1.6 + 0.5) * np.sin(math.pi * s)
    return pts.astype(np.float32)


# ---- The Filament Tree (common.glsl): mockup px scaled by k = view_h / 1392 -------------------

_CROWN_DEG = (172.0, 214.0, 252.0, 290.0, 328.0, 8.0)
_MINOR = (
    (-225.0, -220.0, 0.84),
    (205.0, -270.0, 0.90),
    (-265.0, 130.0, 0.62),
    (245.0, 70.0, 0.66),
    (-185.0, -440.0, 0.95),
)


def _bez3(a: np.ndarray, b: np.ndarray, c: np.ndarray, d: np.ndarray, s: np.ndarray) -> np.ndarray:
    o = (1.0 - s)[:, None]
    t = s[:, None]
    return o * o * o * a + 3.0 * o * o * t * b + 3.0 * o * t * t * c + t * t * t * d


def tree_polylines(anchors: FluidAnchors, samples: int = 40) -> list[tuple[np.ndarray, float]]:
    """The trunk and its 11 limbs as (N, 2) polylines in normalized (u, v), base -> tip.

    Each comes with a relative thickness (trunk 1.0, main limb 0.62, minor 0.42).
    """
    h = max(1.0, anchors.view_h)
    w = h * anchors.aspect
    k = h / 1392.0
    base = np.array([anchors.tree_base_x * w, anchors.tree_base_y * h])
    fork = np.array([anchors.tree_crown_x * w, anchors.tree_crown_y * h])
    c1 = base + np.array([-135.0, -270.0]) * k
    c2 = fork + np.array([140.0, 240.0]) * k

    def trunk_at(uu: np.ndarray) -> np.ndarray:
        return _bez3(base, c1, c2, fork, np.clip(uu, 0.0, 1.0))

    def norm(p: np.ndarray) -> np.ndarray:
        return np.stack([p[:, 0] / w, p[:, 1] / h], axis=1).astype(np.float32)

    s = np.linspace(0.0, 1.0, samples)
    out: list[tuple[np.ndarray, float]] = [(norm(trunk_at(s)), 1.0)]

    rcx, rcy, rrx, rry = anchors.ring
    tips: list[tuple[np.ndarray, float, float, float]] = []
    if rrx > 0.0 and rry > 0.0:
        ec = np.array([rcx * w, rcy * h])
        for j, deg in enumerate(_CROWN_DEG):
            a = math.radians(deg)
            p = ec + np.array([math.cos(a) * rrx * w, math.sin(a) * rry * h]) * 0.9
            r = p - ec
            ln = float(np.hypot(*r)) or 1.0
            tip = p + r / ln * (62.0 if j == 3 else 58.0) * 0.62
            e0, e1 = fork[1] + 120.0 * k, fork[1] - 420.0 * k
            t = min(1.0, max(0.0, (tip[1] - e0) / (e1 - e0)))
            u0 = 0.72 + 0.28 * t * t * (3.0 - 2.0 * t)
            tips.append((tip, u0, 0.2, 0.62))
    for mx, my, mu in _MINOR:
        tips.append((fork + np.array([mx, my]) * k, mu, 0.25, 0.42))

    for tip, u0, bend, thick in tips:
        st = trunk_at(np.array([u0]))[0]
        tn = trunk_at(np.array([u0 + 0.004]))[0] - trunk_at(np.array([u0 - 0.004]))[0]
        tn = tn / max(float(np.hypot(*tn)), 1e-4)
        dd = tip - st
        ll = max(float(np.hypot(*dd)), 1.0)
        d = dd / ll
        et = d + np.array([0.0, -0.35])
        et = et / max(float(np.hypot(*et)), 1e-4)
        side = 1.0 if tip[0] > st[0] else -1.0
        perp = np.array([-d[1], d[0]]) * side * bend * ll
        pts = _bez3(st, st + tn * ll * 0.38, tip - et * ll * 0.30 + perp, tip, s)
        out.append((norm(pts), thick))
    return out
