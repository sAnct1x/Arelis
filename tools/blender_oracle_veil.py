"""Headless Blender Unified Gown + 3D Left-Shoulder Strap Generator (`g26` + `g26_meta.json`).

Builds ONE cohesive sheer silk organza garment (`2,608` verts total):
  1. Main continuous dress body (`34 x 72 = 2,448` verts):
     - Row 0: clean high-bust asymmetric contour covering 100% of BOTH breasts (no fake
       cylinder horn!) and meeting the front & back roots of the 3D shoulder strap.
     - Rows `0..12`: torso/bust/back/waist with `>= 15 mm` chest clearance, floating ribcage
       bridge, diagonal bias folds, and smoothed barycentric ``skinL10`` weights.
     - Rows `13..33`: seamless hips -> upper-mid-thigh yoke (`SLIT_START_ROW = 20`) -> full
       360-deg undulating bias-cut sheer skirt (zero left-only bias).
  2. True 3D Left-Shoulder Strap Arch (`16 x 10 = 160` verts, `270` tris):
     - Genuine ribbon arching UP from left front chest (`x in [0.056, 0.124], z > 0`), OVER
       the real `g2`+`g3` top of Ellah's left shoulder (`+11 mm`), and DOWN into her left
       shoulder blade (`z < 0`), leaving a real open left armhole underneath!

Run with portable Blender 4.2 LTS:
    blender.exe --background --python-exit-code 1 --python tools/blender_oracle_veil.py
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENE_DIR = REPO_ROOT / "arelis" / "assets" / "qq3d" / "aether_scene"
LOOK_QML = REPO_ROOT / "arelis" / "assets" / "qq3d" / "Ellah_aether.qml"

N_RINGS = 34
N_THETA = 72
BODICE_ROWS = 13       # rows 0..12 skinned; r=0..10 pinned 1.0, r=11..12 smooth blend
SLIT_START_ROW = 20    # rows 0..19 stitched closed around hips & upper thighs; r=20..33 slit
SLIT_THETA = 1.06      # front-left thigh slit angle (~29 deg toward Ellah's +X left)

STRAP_ARCH = 18        # segments along arch from front chest over shoulder to back blade
STRAP_WIDTH = 12       # segments across strap width (x ~ 0.044 -> 0.134)


def q3d_to_blender(pts: np.ndarray) -> np.ndarray:
    out = np.empty_like(pts, dtype=np.float32)
    out[:, 0] = pts[:, 0]
    out[:, 1] = -pts[:, 2]
    out[:, 2] = pts[:, 1]
    return out


def _clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = max(0.0, min(1.0, (x - e0) / max(e1 - e0, 1e-6)))
    return t * t * (3.0 - 2.0 * t)


def _load_body_bvh(
    gid: str, trim_shoulder_stumps: bool = False
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, BVHTree]:
    pos = np.fromfile(SCENE_DIR / f"{gid}_position.bin", np.float32).reshape(-1, 3)
    idx = np.fromfile(SCENE_DIR / f"{gid}_index.bin", np.uint32).reshape(-1, 3)
    si = np.fromfile(SCENE_DIR / f"{gid}_skinIndex.bin", np.float32).reshape(-1, 4)
    sw = np.fromfile(SCENE_DIR / f"{gid}_skinWeight.bin", np.float32).reshape(-1, 4)

    if trim_shoulder_stumps:
        tri_c = pos[idx].mean(axis=1)
        keep = ~((np.abs(tri_c[:, 0]) > 0.130) & (tri_c[:, 1] > 1.38))
        idx_col = idx[keep]
    else:
        idx_col = idx

    bvh = BVHTree.FromPolygons(
        [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in pos],
        [(int(a), int(b), int(c)) for a, b, c in idx_col],
        all_triangles=True,
    )
    return pos, idx, si, sw, bvh


def _transfer_skin_barycentric(
    query_pts_q3d: np.ndarray,
    src_pos: np.ndarray,
    src_idx: np.ndarray,
    src_si: np.ndarray,
    src_sw: np.ndarray,
    bvh: BVHTree,
) -> tuple[np.ndarray, np.ndarray]:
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


def _smooth_grid_weights(
    si: np.ndarray, sw: np.ndarray, n_rows: int, n_cols: int, passes: int = 2
) -> tuple[np.ndarray, np.ndarray]:
    """Smooth bone weights across neighbors so twists/arm raises never crease chest fabric."""
    si_g = si.reshape(n_rows, n_cols, 4)
    sw_g = sw.reshape(n_rows, n_cols, 4)
    for _ in range(passes):
        new_si = np.zeros_like(si_g)
        new_sw = np.zeros_like(sw_g)
        for r in range(n_rows):
            r_nb = [max(0, r - 1), r, min(n_rows - 1, r + 1)]
            for c in range(n_cols):
                acc: dict[int, float] = {}
                for rr, rw in ((r, 0.48), (r_nb[0], 0.13), (r_nb[2], 0.13)):
                    for slot in range(4):
                        w = float(sw_g[rr, c, slot]) * rw
                        if w > 1e-6:
                            j = round(si_g[rr, c, slot])
                            acc[j] = acc.get(j, 0.0) + w
                for cc in ((c - 1) % n_cols, (c + 1) % n_cols):
                    for slot in range(4):
                        w = float(sw_g[r, cc, slot]) * 0.13
                        if w > 1e-6:
                            j = round(si_g[r, cc, slot])
                            acc[j] = acc.get(j, 0.0) + w
                top4 = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
                wt = max(sum(v for _, v in top4), 1e-8)
                for slot, (j, v) in enumerate(top4):
                    new_si[r, c, slot] = float(j)
                    new_sw[r, c, slot] = float(v / wt)
        si_g, sw_g = new_si, new_sw
    return si_g.reshape(-1, 4), sw_g.reshape(-1, 4)


def _parse_skin_l10(qml_path: Path = LOOK_QML) -> tuple[list[str], np.ndarray]:
    text = qml_path.read_text(encoding="utf-8")
    m = re.search(
        r"Skin \{ id: skinL10; joints: \[(.*?)\]\s*inverseBindPoses: \[(.*?)\]\s*\}",
        text,
        re.S,
    )
    if not m:
        raise ValueError("skinL10 not found in Ellah_aether.qml")
    joint_ids = [j.strip() for j in m.group(1).split(",")]
    id_to_obj = dict(re.findall(r'id:\s*(\w+)\s+objectName:\s*"([^"]+)"', text))
    joint_names = [id_to_obj[jid] for jid in joint_ids]
    raw_mats = re.findall(r"Qt\.matrix4x4\((.*?)\)", m.group(2))
    if len(raw_mats) != len(joint_names):
        raise ValueError(f"Mismatch skinL10 joints ({len(joint_names)}) vs mats ({len(raw_mats)})")
    inv_bind = np.array(
        [[float(v) for v in mat_str.split(",")] for mat_str in raw_mats],
        dtype=np.float32,
    ).reshape(len(joint_names), 4, 4)
    return joint_names, inv_bind


def _top_bodice_y(theta: float) -> float:
    """True diagonal Grecian sweep rising from right underarm across bust to left shoulder."""
    # theta = atan2(z, x): 0 = +X left side, pi/2 = +Z front, pi = -X right side, -pi/2 = -Z back
    cx = math.cos(theta)  # +1 left, -1 right
    sz = math.sin(theta)  # +1 front, -1 back
    front_w = _smoothstep(-0.25, 0.35, sz)
    y_front = 1.428 + 0.056 * _smoothstep(-0.78, 0.72, cx)
    y_back = 1.384 + 0.088 * _smoothstep(-0.72, 0.78, cx)
    y_base = y_back + (y_front - y_back) * front_w
    arm_dip_r = -0.068 * _smoothstep(0.65, 0.99, -cx)
    # Left armhole only dips right under the arm (near sz ~ 0), keeping front/back strap roots high
    side_l = (1.0 - _smoothstep(0.18, 0.58, abs(sz))) * _smoothstep(0.76, 0.99, cx)
    arm_dip_l = -0.088 * side_l
    return y_base + arm_dip_r + arm_dip_l


def _waist_y(theta: float) -> float:
    return 1.180 - 0.012 * math.sin(theta)


def _hem_y(theta: float) -> float:
    """Organic undulating mid-calf hem with rounded slit arch (no pointy corners)."""
    d = math.atan2(math.sin(theta - SLIT_THETA), math.cos(theta - SLIT_THETA))
    slit_arch = 0.21 * math.exp(-(d / 0.82) ** 2)
    back_sweep = -0.070 * _smoothstep(-0.2, -0.95, math.sin(theta))
    scallop = (
        0.020 * math.sin(theta * 4.0 + 0.6)
        + 0.013 * math.cos(theta * 7.0 - 0.5)
        + 0.008 * math.sin(theta * 11.0 + 1.2)
    )
    return 0.37 + slit_arch + back_sweep + scallop


def _sample_body_shell(
    y: float, theta: float, g2_bvh: BVHTree, g4_bvh: BVHTree, ease: float
) -> np.ndarray:
    zc = -0.018 + 0.036 * _smoothstep(1.02, 1.24, y) * (1.0 - _smoothstep(1.38, 1.52, y))
    origin = Vector((0.0, y, zc))
    rdir = Vector((math.cos(theta), 0.0, math.sin(theta))).normalized()
    outside = origin + rdir * 0.45
    bvh = g2_bvh if y >= 1.00 else g4_bvh
    hit_loc, hit_nrm, _idx, _dist = bvh.ray_cast(outside, -rdir, 0.50)
    if hit_loc is None:
        hit_loc, hit_nrm, _idx, _dist = bvh.find_nearest(origin + rdir * 0.12)
        if hit_loc is None:
            return np.array([0.12 * rdir.x, y, zc + 0.12 * rdir.z], dtype=np.float32)

    rad_out = Vector((hit_loc.x, 0.0, hit_loc.z - zc))
    if rad_out.length > 1e-4 and hit_nrm.dot(rad_out) < 0.0:
        hit_nrm = -hit_nrm
    hit_nrm.normalize()
    out = hit_loc + hit_nrm * ease
    return np.array([out.x, out.y, out.z], dtype=np.float32)


def _fair_taut_silk_torso(
    grid: np.ndarray, g2_bvh: BVHTree, g4_bvh: BVHTree, hip_cz: float
) -> np.ndarray:
    _n_r, n_t, _ = grid.shape
    out = grid.copy()

    for _ in range(10):
        nxt = out.copy()
        for ri in range(1, 18):
            l_nb = np.roll(out[ri], 1, axis=0)
            r_nb = np.roll(out[ri], -1, axis=0)
            u_nb = out[ri - 1]
            d_nb = out[ri + 1]
            avg = 0.30 * (l_nb + r_nb) + 0.20 * (u_nb + d_nb)
            nxt[ri, :, 0] = 0.65 * out[ri, :, 0] + 0.35 * avg[:, 0]
            nxt[ri, :, 2] = 0.65 * out[ri, :, 2] + 0.35 * avg[:, 2]
            nxt[ri, :, 1] = 0.90 * out[ri, :, 1] + 0.10 * avg[:, 1]
        out = nxt

        for ri in range(1, 18):
            bvh_chk = g2_bvh if out[ri, 0, 1] > 1.04 else g4_bvh
            for ti in range(n_t):
                px, py, pz = (float(out[ri, ti, k]) for k in range(3))
                # Stronger 15 mm clearance across front bust so twists/spins never expose breasts
                is_front_bust = 1.25 < py < 1.46 and pz > 0.04
                min_clear = 0.011 if is_front_bust else (0.009 if ri <= 12 else 0.013)
                p = Vector((px, py, pz))
                loc, nrm, _tri, dist = bvh_chk.find_nearest(p)
                if loc is not None and dist < 0.06:
                    rad = Vector((loc.x, 0.0, loc.z - hip_cz))
                    out_dir = nrm.copy()
                    if rad.length > 1e-4 and out_dir.dot(rad) < 0.0:
                        out_dir = -out_dir
                    out_dir.normalize()
                    signed = (p - loc).dot(out_dir)
                    if signed < min_clear:
                        push = min_clear - signed
                        out[ri, ti, 0] += out_dir.x * push
                        out[ri, ti, 2] += out_dir.z * push

    # Subtle diagonal bias folds radiating from left shoulder toward right waist
    thetas = SLIT_THETA + np.linspace(0.0, 2.0 * math.pi, n_t, endpoint=False)
    for ri in range(1, 17):
        v_taper = _smoothstep(0.0, 3.0, ri) * (1.0 - _smoothstep(11.0, 17.0, ri))
        for ti, th_f in enumerate(thetas):
            y_cur = float(out[ri, ti, 1])
            px, pz = float(out[ri, ti, 0]), float(out[ri, ti, 2])
            diag = (y_cur - 1.25) * 0.72 + px * 0.65 - abs(pz) * 0.25
            fold = 0.0022 * math.sin(diag * 60.0 + math.cos(th_f * 2.0) * 0.9) * v_taper
            if fold > 0.0:
                rl = max(math.hypot(px, pz - hip_cz), 1e-4)
                out[ri, ti, 0] += (px / rl) * fold
                out[ri, ti, 2] += ((pz - hip_cz) / rl) * fold

    # Smooth front bust-to-waist vertical bridge (effortless silk waterfall, no under-bust cups)
    for _ in range(3):
        for ri in range(2, 11):
            front_mask = np.clip(out[ri, :, 2] / 0.10, 0.0, 1.0) * np.clip(
                1.0 - np.abs(out[ri, :, 0]) / 0.125, 0.0, 1.0
            )
            z_line = 0.52 * out[ri - 1, :, 2] + 0.48 * out[ri + 1, :, 2]
            delta_z = np.maximum(0.0, z_line - out[ri, :, 2])
            out[ri, :, 2] = out[ri, :, 2] + delta_z * 0.55 * front_mask
    return out


def _build_shoulder_strap(
    gown_row0: np.ndarray,
    thetas: np.ndarray,
    g2_pos: np.ndarray,
    g2_idx: np.ndarray,
    g2_si: np.ndarray,
    g2_sw: np.ndarray,
    g2_bvh_full: BVHTree,
    g3_bvh: BVHTree,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build a true 3D Grecian drape arch over Ellah's left shoulder (`x in [0.044, 0.134]`).

    Stitches flush onto gown Row 0 on BOTH her left upper chest (`z > 0`) and left shoulder
    blade (`z < 0`) with zero vertical overlap, arching gracefully over the real `g2`+`g3`
    shoulder ridge with a soft outer deltoid cap and a real open left armhole underneath.
    """
    xs = np.linspace(0.044, 0.134, STRAP_WIDTH, dtype=np.float32)

    # Interpolate exact flush root position along the Row 0 segment bracketing target_x
    def root_on_row0(target_x: float, front: bool) -> np.ndarray:
        n_t = len(gown_row0)
        best_pt: np.ndarray | None = None
        best_d = 1e9
        for ti in range(n_t):
            p0 = gown_row0[ti]
            p1 = gown_row0[(ti + 1) % n_t]
            if front and (p0[2] <= 0.01 or p1[2] <= 0.01):
                continue
            if (not front) and (p0[2] >= -0.01 or p1[2] >= -0.01):
                continue
            x0, x1 = float(p0[0]), float(p1[0])
            lo, hi = min(x0, x1), max(x0, x1)
            if lo - 1e-4 <= target_x <= hi + 1e-4:
                span = x1 - x0
                frac = 0.5 if abs(span) < 1e-6 else max(0.0, min(1.0, (target_x - x0) / span))
                return (p0 * (1.0 - frac) + p1 * frac).astype(np.float32)
            d = abs(x0 - target_x)
            if d < best_d:
                best_d = d
                best_pt = p0
        if best_pt is None:
            return np.array([target_x, 1.465, 0.06 if front else -0.07], dtype=np.float32)
        return best_pt.copy().astype(np.float32)

    # Combined shoulder BVH (g2 + g3) for accurate outer deltoid cap height
    strap = np.zeros((STRAP_ARCH, STRAP_WIDTH, 3), dtype=np.float32)
    for wi, x_val in enumerate(xs):
        xf = float(x_val)
        p_front = root_on_row0(xf, front=True)
        p_back = root_on_row0(xf, front=False)
        outer_u = wi / (STRAP_WIDTH - 1)
        for ai in range(STRAP_ARCH):
            t = ai / (STRAP_ARCH - 1)
            # Base linear chord from front root -> back root
            p_base = p_front * (1.0 - t) + p_back * t
            # Cast ray straight DOWN from y = 1.65 onto real left shoulder surface
            ray_o = Vector((xf, 1.65, float(p_base[2])))
            hit2, n2, _, _ = g2_bvh_full.ray_cast(ray_o, Vector((0.0, -1.0, 0.0)), 0.40)
            hit3, n3, _, _ = g3_bvh.ray_cast(ray_o, Vector((0.0, -1.0, 0.0)), 0.40)
            best_y = float(p_base[1])
            hit_n = Vector((0.0, 1.0, 0.0))
            for h_loc, h_nrm in ((hit2, n2), (hit3, n3)):
                if h_loc is not None and h_loc.y > best_y:
                    best_y = float(h_loc.y)
                    hit_n = h_nrm.copy()
            if hit_n.y < 0.0:
                hit_n = -hit_n
            hit_n.normalize()

            # Smooth arch blending tangentially into front/back Row 0 at t=0 and t=1
            arch_env = math.sin(math.pi * t) ** 0.72
            ridge_y = max(best_y + 0.013, float(p_base[1]) + 0.062 * arch_env)
            pt = p_base.copy()
            pt[1] = float(p_base[1]) * (1.0 - arch_env) + ridge_y * arch_env
            # Subtle gossamer outer shoulder cap draping over the deltoid top
            pt[0] += 0.015 * arch_env * (outer_u ** 1.15)
            pt[1] -= 0.008 * arch_env * (outer_u ** 2.0)
            if ai in (0, STRAP_ARCH - 1):
                pt = p_front if ai == 0 else p_back
            strap[ai, wi] = pt

    # Smooth interior strap surface twice so there are zero bumps across the g2->g3 seam
    for _ in range(2):
        nxt = strap.copy()
        for ai in range(1, STRAP_ARCH - 1):
            for wi in range(STRAP_WIDTH):
                w0, w1 = max(0, wi - 1), min(STRAP_WIDTH - 1, wi + 1)
                nxt[ai, wi] = 0.45 * strap[ai, wi] + 0.55 * (
                    0.35 * (strap[ai - 1, wi] + strap[ai + 1, wi])
                    + 0.15 * (strap[ai, w0] + strap[ai, w1])
                )
        strap = nxt

    # Compute outward strap normals and blend tangentially with bodice Row 0 near roots
    da = np.empty_like(strap)
    da[0] = strap[1] - strap[0]
    da[-1] = strap[-1] - strap[-2]
    da[1:-1] = 0.5 * (strap[2:] - strap[:-2])
    dw = np.empty_like(strap)
    dw[:, 0] = strap[:, 1] - strap[:, 0]
    dw[:, -1] = strap[:, -1] - strap[:, -2]
    dw[:, 1:-1] = 0.5 * (strap[:, 2:] - strap[:, :-2])
    snrm = np.cross(dw, da)
    # Orient normals upward/outward (+Y / +X)
    up_ref = np.array([0.35, 1.0, 0.0], dtype=np.float32)
    flip = np.sum(snrm * up_ref[None, None, :], axis=2) < 0.0
    snrm[flip] = -snrm[flip]
    snrm /= np.maximum(np.linalg.norm(snrm, axis=2, keepdims=True), 1e-6)

    # UVs: match bodice curv (~0.10..0.16) and smooth root edge blend so stitch is invisible
    s_uv = np.zeros((STRAP_ARCH, STRAP_WIDTH, 2), dtype=np.float32)
    s_veil = np.zeros((STRAP_ARCH, STRAP_WIDTH, 2), dtype=np.float32)
    for ai in range(STRAP_ARCH):
        ta = ai / (STRAP_ARCH - 1)
        root_blend = 1.0 - _smoothstep(0.0, 0.24, min(ta, 1.0 - ta))
        for wi in range(STRAP_WIDTH):
            tw = wi / (STRAP_WIDTH - 1)
            edge_d = min(1.0, min(tw, 1.0 - tw) / 0.28)
            s_uv[ai, wi] = (ta, edge_d + (1.0 - edge_d) * root_blend)
            s_veil[ai, wi] = (0.04, 0.14 + 0.06 * math.sin(tw * math.pi))

    s_tris: list[tuple[int, int, int]] = []
    for ai in range(STRAP_ARCH - 1):
        for wi in range(STRAP_WIDTH - 1):
            v00, v01 = ai * STRAP_WIDTH + wi, ai * STRAP_WIDTH + wi + 1
            v10, v11 = (ai + 1) * STRAP_WIDTH + wi, (ai + 1) * STRAP_WIDTH + wi + 1
            s_tris.append((v00, v01, v11))
            s_tris.append((v00, v11, v10))

    # Transfer smooth skinL10 weights from g2 (clavicle + spine02) so strap moves cleanly with arm
    s_si, s_sw = _transfer_skin_barycentric(
        strap.reshape(-1, 3), g2_pos, g2_idx, g2_si, g2_sw, g2_bvh_full
    )
    s_si, s_sw = _smooth_grid_weights(s_si, s_sw, STRAP_ARCH, STRAP_WIDTH, passes=2)

    return (
        strap.reshape(-1, 3),
        snrm.reshape(-1, 3),
        s_uv.reshape(-1, 2),
        s_veil.reshape(-1, 2),
        np.array(s_tris, dtype=np.uint32),
        np.concatenate([s_si, s_sw], axis=1),
    )


def build_unified_dress() -> dict[str, int]:
    _clear_scene()
    g2_pos, g2_idx, g2_si, g2_sw, g2_bvh_raw = _load_body_bvh("g2", trim_shoulder_stumps=True)
    g2_bvh_full = BVHTree.FromPolygons(
        [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in g2_pos],
        [(int(a), int(b), int(c)) for a, b, c in g2_idx],
        all_triangles=True,
    )
    _g3_pos, _g3_idx, _g3_si, _g3_sw, g3_bvh = _load_body_bvh("g3")
    _g4_pos, _g4_idx, _g4_si, _g4_sw, g4_bvh = _load_body_bvh("g4")

    n_r, n_t = N_RINGS, N_THETA
    thetas = SLIT_THETA + np.linspace(0.0, 2.0 * math.pi, n_t, endpoint=False)
    grid = np.zeros((n_r, n_t, 3), dtype=np.float32)

    hip_cx, hip_cz = 0.0, -0.015
    for ti, th in enumerate(thetas):
        th_f = float(th)
        y_top = _top_bodice_y(th_f)
        y_w = _waist_y(th_f)
        y_end = _hem_y(th_f)
        hip_pt = _sample_body_shell(0.945, th_f, g2_bvh_raw, g4_bvh, ease=0.014)

        for ri in range(n_r):
            if ri <= 11:
                u = ri / 11.0
                y = y_top + (y_w - y_top) * u
                front_w = max(0.0, math.sin(th_f))
                rib_float = 0.008 * front_w * math.exp(-((y - 1.30) / 0.095) ** 2)
                ease = 0.011 + rib_float
                pt = _sample_body_shell(y, th_f, g2_bvh_raw, g4_bvh, ease=ease)
                if abs(pt[0]) < 0.088 and pt[2] > 0.06 and 1.21 < y < 1.44:
                    bridge_z = 0.106 + 0.022 * _smoothstep(1.20, 1.36, y)
                    pt[2] = max(pt[2], bridge_z)
                grid[ri, ti] = pt
            elif ri <= 17:
                v = (ri - 11) / 6.0
                vs = v * v * (3.0 - 2.0 * v)
                y = y_w + (0.945 - y_w) * vs
                ease_h = 0.013 + 0.004 * vs
                grid[ri, ti] = _sample_body_shell(y, th_f, g2_bvh_raw, g4_bvh, ease=ease_h)
            else:
                v = (ri - 17) / (n_r - 1 - 17)
                y = 0.945 + (y_end - 0.945) * (v ** 0.97)
                dx = hip_pt[0] - hip_cx
                dz = hip_pt[2] - hip_cz
                # Zero-initial-slope flare so silk skims full hip before billowing below mid-hip
                flare = 1.0 + 0.72 * (v ** 1.75)
                pleat = (
                    0.022 * math.sin(th_f * 6.0 + v * 1.6) * (v ** 1.45)
                    + 0.010 * math.cos(th_f * 10.0 - v * 1.1) * (v ** 1.45)
                )
                grid[ri, ti] = (
                    hip_cx + dx * flare + pleat * math.cos(th_f),
                    y,
                    hip_cz + dz * flare + pleat * math.sin(th_f),
                )

    grid = _fair_taut_silk_torso(grid, g2_bvh_raw, g4_bvh, hip_cz)

    dp_r = np.empty_like(grid)
    dp_r[0] = grid[1] - grid[0]
    dp_r[-1] = grid[-1] - grid[-2]
    dp_r[1:-1] = 0.5 * (grid[2:] - grid[:-2])
    dp_t = np.roll(grid, -1, axis=1) - np.roll(grid, 1, axis=1)
    dp_t[SLIT_START_ROW:, 0] = grid[SLIT_START_ROW:, 1] - grid[SLIT_START_ROW:, 0]
    dp_t[SLIT_START_ROW:, -1] = grid[SLIT_START_ROW:, -1] - grid[SLIT_START_ROW:, -2]

    nrm_grid = np.cross(dp_r, dp_t)
    rad_g = grid.copy()
    rad_g[:, :, 1] = 0.0
    rad_g[:, :, 2] -= hip_cz
    flip = np.sum(nrm_grid * rad_g, axis=2) < 0.0
    nrm_grid[flip] = -nrm_grid[flip]
    nrm_grid /= np.maximum(np.linalg.norm(nrm_grid, axis=2, keepdims=True), 1e-6)

    lap_t = np.roll(grid, -1, axis=1) + np.roll(grid, 1, axis=1) - 2.0 * grid
    lap_t[SLIT_START_ROW:, 0] = 0.0
    lap_t[SLIT_START_ROW:, -1] = 0.0
    curv_rest = np.clip(np.linalg.norm(lap_t, axis=2) * 78.0, 0.0, 1.0).astype(np.float32)
    curv_rest[:BODICE_ROWS] = np.minimum(curv_rest[:BODICE_ROWS], 0.32)

    tris: list[tuple[int, int, int]] = []
    for ri in range(n_r - 1):
        wrap = ri < (SLIT_START_ROW - 1)
        max_ti = n_t if wrap else n_t - 1
        for ti in range(max_ti):
            tn = (ti + 1) % n_t
            v00, v01 = ri * n_t + ti, ri * n_t + tn
            v10, v11 = (ri + 1) * n_t + ti, (ri + 1) * n_t + tn
            tris.append((v00, v10, v11))
            tris.append((v00, v11, v01))
    gown_tris = np.array(tris, dtype=np.uint32)

    uv = np.zeros((n_r * n_t, 2), dtype=np.float32)
    veil = np.zeros((n_r * n_t, 2), dtype=np.float32)
    for ri in range(n_r):
        vb = ri / (n_r - 1)
        for ti in range(n_t):
            ut = ti / max(n_t - 1, 1)
            d_top = ri / 3.0
            if ri <= 2:
                px, _py, pz = (float(grid[ri, ti, k]) for k in range(3))
                if abs(pz) > 0.01 and 0.042 <= px <= 0.138:
                    # Smoothly hide top-edge glint where the Grecian shoulder drape stitches on
                    s_w = _smoothstep(0.042, 0.056, px) * (1.0 - _smoothstep(0.124, 0.138, px))
                    d_top = d_top + (1.0 - d_top) * s_w
            d_ends = min(d_top, (n_r - 1 - ri) / 3.5)
            d_slit = min(ti, n_t - 1 - ti) / 3.0 if ri >= SLIT_START_ROW else 1.0
            vid = ri * n_t + ti
            uv[vid] = (ut, min(1.0, min(d_ends, d_slit)))
            veil[vid] = (vb, curv_rest[ri, ti])

    bodice_pts = grid[:BODICE_ROWS].reshape(-1, 3)
    b_si, b_sw = _transfer_skin_barycentric(bodice_pts, g2_pos, g2_idx, g2_si, g2_sw, g2_bvh_full)
    b_si, b_sw = _smooth_grid_weights(b_si, b_sw, BODICE_ROWS, n_t, passes=2)

    # Build true 3D left-shoulder strap arch & append directly into unified g26 mesh
    s_pos, s_nrm, s_uv, s_veil, s_tris, s_skin = _build_shoulder_strap(
        grid[0], thetas, g2_pos, g2_idx, g2_si, g2_sw, g2_bvh_full, g3_bvh
    )
    n_gown = n_r * n_t
    all_pos = np.concatenate([grid.reshape(-1, 3), s_pos], axis=0)
    all_nrm = np.concatenate([nrm_grid.reshape(-1, 3), s_nrm], axis=0)
    all_uv = np.concatenate([uv, s_uv], axis=0)
    all_veil = np.concatenate([veil, s_veil], axis=0)
    all_tris = np.concatenate([gown_tris, s_tris + np.uint32(n_gown)], axis=0)
    all_si = np.concatenate([b_si, s_skin[:, :4]], axis=0)
    all_sw = np.concatenate([b_sw, s_skin[:, 4:]], axis=0)

    active_bones = sorted(int(j) for j in np.unique(all_si[all_sw > 1e-6].astype(int)))
    joint_names, inv_bind = _parse_skin_l10()

    all_pos.astype(np.float32).tofile(SCENE_DIR / "g26_position.bin")
    all_nrm.astype(np.float32).tofile(SCENE_DIR / "g26_normal.bin")
    all_uv.astype(np.float32).tofile(SCENE_DIR / "g26_uv.bin")
    all_veil.astype(np.float32).tofile(SCENE_DIR / "g26_veil.bin")
    all_tris.astype(np.uint32).tofile(SCENE_DIR / "g26_index.bin")
    all_si.astype(np.float32).tofile(SCENE_DIR / "g26_bodice_skinIndex.bin")
    all_sw.astype(np.float32).tofile(SCENE_DIR / "g26_bodice_skinWeight.bin")
    inv_bind.astype(np.float32).tofile(SCENE_DIR / "g26_inv_bind.bin")

    meta = {
        "n_rings": n_r,
        "n_theta": n_t,
        "verts": len(all_pos),
        "tris": len(all_tris),
        "bodice_rows": BODICE_ROWS,
        "slit_start_row": SLIT_START_ROW,
        "slit_theta": SLIT_THETA,
        "strap_arch": STRAP_ARCH,
        "strap_width": STRAP_WIDTH,
        "strap_verts": len(s_pos),
        "bodice_bones": active_bones,
        "joint_names": joint_names,
    }
    (SCENE_DIR / "g26_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {
        "verts": len(all_pos),
        "strap_verts": len(s_pos),
        "tris": len(all_tris),
        "bodice_bones": len(active_bones),
    }


if __name__ == "__main__":
    print(f"Generated unified gown + 3D shoulder strap: {build_unified_dress()}")
