"""Garment-true skinning transfer, limb-bone sanitization, and welded weight smoothing for `g26`.

Split from `tools/blender_oracle_veil.py` to keep every module compact (`< 900` LOC).
Ensures the sleeveless one-shoulder bodice and shoulder bridge follow Ellah's torso and left
clavicle smoothly without inheriting humerus (`Upperarm`) or neck weights that would spike or
invert the armholes when she gestures or talks.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

_STRIP_TO_SPINE02_SUBSTR = (
    "Upperarm",
    "Forearm",
    "Elbow",
    "Hand",
    "Thumb",
    "Index",
    "Mid",
    "Ring",
    "Pinky",
    "Neck",
    "Head",
    "Facial",
    "Jaw",
    "Tongue",
    "Teeth",
    "Eye",
    "R_Clavicle",
)


def parse_skin_l10(qml_path: Path) -> tuple[list[str], np.ndarray]:
    """Extract `skinL10` joint names and `(N, 4, 4)` inverse-bind matrices from QML."""
    text = qml_path.read_text(encoding="utf-8")
    pat = r"Skin \{ id: skinL10; joints: \[(.*?)\]\s*inverseBindPoses: \[(.*?)\]\s*\}"
    m = re.search(pat, text, re.S)
    if not m:
        raise ValueError("skinL10 not found in Ellah_aether.qml")
    joint_ids = [j.strip() for j in m.group(1).split(",")]
    id_to_obj = dict(re.findall(r'id:\s*(\w+)\s+objectName:\s*"([^"]+)"', text))
    joint_names = [id_to_obj[jid] for jid in joint_ids]
    raw_mats = [
        [float(v) for v in s.split(",")] for s in re.findall(r"Qt\.matrix4x4\((.*?)\)", m.group(2))
    ]
    return joint_names, np.array(raw_mats, dtype=np.float32).reshape(len(joint_names), 4, 4)


def transfer_skin_barycentric(
    query_pts_q3d: np.ndarray,
    src_pos: np.ndarray,
    src_idx: np.ndarray,
    src_si: np.ndarray,
    src_sw: np.ndarray,
    bvh: BVHTree,
) -> tuple[np.ndarray, np.ndarray]:
    """Barycentrically interpolate 4-bone skin indices/weights from nearest triangle on `bvh`."""
    n = len(query_pts_q3d)
    out_si = np.zeros((n, 4), dtype=np.float32)
    out_sw = np.zeros((n, 4), dtype=np.float32)
    for i, p in enumerate(query_pts_q3d):
        qp = Vector((float(p[0]), float(p[1]), float(p[2])))
        loc, _nrm, tri_idx, _dist = bvh.find_nearest(qp)
        if tri_idx is None:
            tri_idx = 0
        ia, ib, ic = src_idx[tri_idx]
        va, vb, vc = src_pos[ia], src_pos[ib], src_pos[ic]
        v0, v1 = vb - va, vc - va
        v2 = np.array([loc.x, loc.y, loc.z], np.float32) - va
        d00, d01, d11 = float(np.dot(v0, v0)), float(np.dot(v0, v1)), float(np.dot(v1, v1))
        d20, d21 = float(np.dot(v2, v0)), float(np.dot(v2, v1))
        denom = d00 * d11 - d01 * d01
        if abs(denom) < 1e-12:
            w_b, w_c = 0.0, 0.0
        else:
            w_b = (d11 * d20 - d01 * d21) / denom
            w_c = (d00 * d21 - d01 * d20) / denom
        w_a = 1.0 - w_b - w_c
        bary = np.clip(np.array([w_a, w_b, w_c], dtype=np.float64), 0.0, 1.0)
        bary = bary / max(bary.sum(), 1e-8)

        acc: dict[int, float] = {}
        for vid, bw in zip((ia, ib, ic), bary, strict=True):
            if bw <= 1e-6:
                continue
            for slot in range(4):
                w_val = float(src_sw[vid, slot]) * float(bw)
                if w_val > 1e-6:
                    j_id = round(src_si[vid, slot])
                    acc[j_id] = acc.get(j_id, 0.0) + w_val
        top4 = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        if not top4:
            out_si[i, 0], out_sw[i, 0] = 2.0, 1.0
        else:
            w_tot = sum(w for _, w in top4)
            for slot, (jid, w) in enumerate(top4):
                out_si[i, slot] = float(jid)
                out_sw[i, slot] = float(w / max(w_tot, 1e-8))
    return out_si, out_sw


def sanitize_garment_weights(
    pts: np.ndarray,
    si: np.ndarray,
    sw: np.ndarray,
    joint_names: list[str],
) -> tuple[np.ndarray, np.ndarray]:
    """Strip arm/neck bones and temper localized rib/breast spikes onto `CC_Base_Spine02`."""
    spine2_idx = joint_names.index("CC_Base_Spine02")
    l_clav_idx = joint_names.index("CC_Base_L_Clavicle")

    out_si = np.zeros_like(si, dtype=np.float32)
    out_sw = np.zeros_like(sw, dtype=np.float32)

    for i in range(len(pts)):
        py = float(pts[i, 1])
        acc: dict[int, float] = {}
        for slot in range(4):
            w = float(sw[i, slot])
            if w <= 1e-6:
                continue
            jid = round(float(si[i, slot]))
            bname = joint_names[jid]

            if any(tok in bname for tok in _STRIP_TO_SPINE02_SUBSTR):
                acc[spine2_idx] = acc.get(spine2_idx, 0.0) + w
            elif "Thigh" in bname and py > 1.08:
                acc[spine2_idx] = acc.get(spine2_idx, 0.0) + w
            elif jid == l_clav_idx:
                # Over the shoulder crest (y > 1.44) follow clavicle smoothly; fade out on chest
                t_sh = max(0.0, min(1.0, (py - 1.36) / 0.12))
                keep = 0.22 + 0.43 * t_sh
                acc[l_clav_idx] = acc.get(l_clav_idx, 0.0) + w * keep
                acc[spine2_idx] = acc.get(spine2_idx, 0.0) + w * (1.0 - keep)
            elif "RibsTwist" in bname:
                acc[jid] = acc.get(jid, 0.0) + w * 0.25
                acc[spine2_idx] = acc.get(spine2_idx, 0.0) + w * 0.75
            elif "Breast" in bname:
                acc[jid] = acc.get(jid, 0.0) + w * 0.45
                acc[spine2_idx] = acc.get(spine2_idx, 0.0) + w * 0.55
            else:
                acc[jid] = acc.get(jid, 0.0) + w

        top4 = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        if not top4:
            out_si[i, 0], out_sw[i, 0] = float(spine2_idx), 1.0
        else:
            wt = max(sum(v for _, v in top4), 1e-8)
            for slot, (jid, v) in enumerate(top4):
                out_si[i, slot] = float(jid)
                out_sw[i, slot] = float(v / wt)
    return out_si, out_sw


def smooth_welded_garment_weights(
    b_si: np.ndarray,
    b_sw: np.ndarray,
    s_si: np.ndarray,
    s_sw: np.ndarray,
    bodice_rows: int,
    n_theta: int,
    strap_arch: int,
    strap_width: int,
    front_cols: list[int],
    back_cols: list[int],
    passes: int = 5,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Smooth bone weights seamlessly across all bodice rows, strap rows, and welded Row-0 roots."""
    bg_si = b_si.reshape(bodice_rows, n_theta, 4).copy()
    bg_sw = b_sw.reshape(bodice_rows, n_theta, 4).copy()
    sg_si = s_si.reshape(strap_arch, strap_width, 4).copy()
    sg_sw = s_sw.reshape(strap_arch, strap_width, 4).copy()

    f_map = {c: wi for wi, c in enumerate(front_cols)}
    b_map = {c: wi for wi, c in enumerate(back_cols)}

    def _pack_top4(acc: dict[int, float]) -> tuple[np.ndarray, np.ndarray]:
        si_v = np.zeros(4, dtype=np.float32)
        sw_v = np.zeros(4, dtype=np.float32)
        top4 = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        wt = max(sum(v for _, v in top4), 1e-8)
        for slot, (j, v) in enumerate(top4):
            si_v[slot] = float(j)
            sw_v[slot] = float(v / wt)
        return si_v, sw_v

    def _add(acc: dict[int, float], si_v: np.ndarray, sw_v: np.ndarray, mult: float) -> None:
        for slot in range(4):
            w = float(sw_v[slot]) * mult
            if w > 1e-6:
                j = round(float(si_v[slot]))
                acc[j] = acc.get(j, 0.0) + w

    sg_si[0], sg_sw[0] = bg_si[0, front_cols], bg_sw[0, front_cols]
    sg_si[-1], sg_sw[-1] = bg_si[0, back_cols], bg_sw[0, back_cols]

    for _ in range(passes):
        nb_si, nb_sw = bg_si.copy(), bg_sw.copy()
        ns_si, ns_sw = sg_si.copy(), sg_sw.copy()

        for r in range(bodice_rows):
            r_dn = min(bodice_rows - 1, r + 1)
            for c in range(n_theta):
                acc: dict[int, float] = {}
                _add(acc, bg_si[r, c], bg_sw[r, c], 0.48)
                _add(acc, bg_si[r_dn, c], bg_sw[r_dn, c], 0.13)
                if r > 0:
                    _add(acc, bg_si[r - 1, c], bg_sw[r - 1, c], 0.13)
                elif c in f_map:
                    _add(acc, sg_si[1, f_map[c]], sg_sw[1, f_map[c]], 0.13)
                elif c in b_map:
                    _add(acc, sg_si[-2, b_map[c]], sg_sw[-2, b_map[c]], 0.13)
                else:
                    _add(acc, bg_si[0, c], bg_sw[0, c], 0.13)
                _add(acc, bg_si[r, (c - 1) % n_theta], bg_sw[r, (c - 1) % n_theta], 0.13)
                _add(acc, bg_si[r, (c + 1) % n_theta], bg_sw[r, (c + 1) % n_theta], 0.13)
                nb_si[r, c], nb_sw[r, c] = _pack_top4(acc)

        for ai in range(1, strap_arch - 1):
            for wi in range(strap_width):
                acc = {}
                _add(acc, sg_si[ai, wi], sg_sw[ai, wi], 0.48)
                _add(acc, sg_si[ai - 1, wi], sg_sw[ai - 1, wi], 0.15)
                _add(acc, sg_si[ai + 1, wi], sg_sw[ai + 1, wi], 0.15)
                _add(acc, sg_si[ai, max(0, wi - 1)], sg_sw[ai, max(0, wi - 1)], 0.11)
                _add(
                    acc,
                    sg_si[ai, min(strap_width - 1, wi + 1)],
                    sg_sw[ai, min(strap_width - 1, wi + 1)],
                    0.11,
                )
                ns_si[ai, wi], ns_sw[ai, wi] = _pack_top4(acc)

        ns_si[0], ns_sw[0] = nb_si[0, front_cols], nb_sw[0, front_cols]
        ns_si[-1], ns_sw[-1] = nb_si[0, back_cols], nb_sw[0, back_cols]
        bg_si, bg_sw = nb_si, nb_sw
        sg_si, sg_sw = ns_si, ns_sw

    return (
        bg_si.reshape(-1, 4),
        bg_sw.reshape(-1, 4),
        sg_si.reshape(-1, 4),
        sg_sw.reshape(-1, 4),
    )
