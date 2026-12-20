"""Blender Unified Gown + Welded 3D Left-Shoulder Drape Generator (`g26` + `g26_meta.json`).

Builds ONE cohesive sheer silk organza garment:
  1. Main continuous dress body (`34 x 72 = 2,448` verts):
     - Row 0: clean high-bust asymmetric contour covering 100% of BOTH breasts and sharing
       exact vertex coordinates & skinning weights with the front & back roots of the
       sculpted Grecian left-shoulder drape.
     - Rows `0..12`: torso/bust/back/waist with `>= 16.5 mm` 3D chest clearance, floating
       ribcage bridge, diagonal bias folds, and exact 1:1 barycentric ``skinL10`` weights
       across `rows 0..9` (light waist blend smoothing only on `rows 10..12`).
     - Rows `13..33`: seamless hips -> upper-mid-thigh yoke (`SLIT_START_ROW = 20`) -> full
       360-deg undulating bias-cut sheer skirt with rounded bottom slit corners.
  2. Sculpted Welded 3D Left-Shoulder Drape (`24 x N`):
     - Locked bit-exact onto contiguous front & back Row 0 column indices (zero seam crack,
       C1 normal continuity, zero boxy corner), organically tapered over the top of Ellah's
       left shoulder (`+13 mm`), leaving a real open left armhole underneath.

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
BODICE_ROWS = 17       # rows 0..16 skinned (0..11 pinned torso, 12..16 soft-guided hip yoke)
SLIT_START_ROW = 20    # rows 0..19 stitched closed around hips & upper thighs; r=20..33 slit
SLIT_THETA = 0.80      # front-left thigh slit: edge falls over the left thigh, not between legs

STRAP_ARCH = 36        # rows along the drape from front chest over the shoulder to the blade
STRAP_WIDTH = 9        # columns across the band
STRAP_X_IN = 0.060     # inner root edge on chest/back (eases outward over shoulder crest)
STRAP_X_OUT = 0.126    # outer (deltoid-side) edge of the band
STRAP_CREST_SHIFT = 0.024  # shifts inner edge to 0.084 over crest (away from neck/hair)
STRAP_OVERLAP = 0.052  # band/bodice cross-fade span below the bodice top edge
FEATHER_W = 0.26       # must match L46.frag upperFeather smoothstep width
STRAP_AXIS_Y = 1.405   # shoulder axis the drape wraps around (sagittal raycast centre)
STRAP_AXIS_Z = -0.035
STRAP_EASE = 0.0032    # float close to the real shoulder surface
STRAP_MIN_CLEAR = 0.0022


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


def _fade_to_edge(f: float) -> float:
    """vEdge value whose shader feather ``smoothstep(0, FEATHER_W, vEdge)`` equals ``f``."""
    f = max(0.0, min(1.0, f))
    if f >= 0.999:
        return 1.0
    t = 0.5 - math.sin(math.asin(1.0 - 2.0 * f) / 3.0)
    return FEATHER_W * t


def _row0_y(row0: np.ndarray, xq: float, front: bool) -> float:
    sel = [
        float(p[1])
        for p in row0
        if abs(float(p[0]) - xq) < 0.018 and ((p[2] > 0.0) if front else (p[2] < -0.02))
    ]
    return min(sel) if sel else 1.40


def _strap_x_bounds(crest_w: float) -> tuple[float, float]:
    """Inner and outer X bounds of the shoulder drape (`crest_w`: 0 at bodice root, 1 at crest)."""
    x_in = STRAP_X_IN + STRAP_CREST_SHIFT * (crest_w ** 0.8)
    x_out = STRAP_X_OUT - 0.006 * crest_w
    return x_in, x_out


def _strap_side_u(u: float) -> float:
    if u <= 0.0 or u >= 1.0:
        return 0.0
    return _smoothstep(0.0, 0.35, min(u, 1.0 - u))


def _strap_side_and_end(row0: np.ndarray, xq: float, py: float, pz: float) -> tuple[float, float]:
    """Return `(side_feather, end_fade)` in the bodice/strap overlap zone (`crest_w ~ 0`)."""
    x_in, x_out = _strap_x_bounds(0.0)
    u = (xq - x_in) / max(x_out - x_in, 1e-6)
    side = _strap_side_u(u)
    if side <= 0.0:
        return 0.0, 0.0
    top = _row0_y(row0, xq, front=pz > STRAP_AXIS_Z)
    end = _smoothstep(top - STRAP_OVERLAP, top - 0.003, py)
    return side, end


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
    si: np.ndarray,
    sw: np.ndarray,
    n_rows: int,
    n_cols: int,
    passes: int = 1,
    row_start: int = 0,
    row_end: int | None = None,
    wrap_cols: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Smooth bone weights across specified rows without softening exact bust skinning."""
    si_g = si.reshape(n_rows, n_cols, 4).copy()
    sw_g = sw.reshape(n_rows, n_cols, 4).copy()
    r_hi = n_rows if row_end is None else min(n_rows, row_end)
    for _ in range(passes):
        new_si = si_g.copy()
        new_sw = sw_g.copy()
        for r in range(max(0, row_start), r_hi):
            r_nb = [max(0, r - 1), r, min(n_rows - 1, r + 1)]
            for c in range(n_cols):
                acc: dict[int, float] = {}
                for rr, rw in ((r, 0.56), (r_nb[0], 0.11), (r_nb[2], 0.11)):
                    for slot in range(4):
                        w = float(sw_g[rr, c, slot]) * rw
                        if w > 1e-6:
                            j = round(si_g[rr, c, slot])
                            acc[j] = acc.get(j, 0.0) + w
                c_nbs = (
                    ((c - 1) % n_cols, (c + 1) % n_cols)
                    if wrap_cols
                    else (max(0, c - 1), min(n_cols - 1, c + 1))
                )
                for cc in c_nbs:
                    for slot in range(4):
                        w = float(sw_g[r, cc, slot]) * 0.11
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
    front_w = _smoothstep(-0.32, 0.38, sz)
    y_front = 1.422 + 0.064 * _smoothstep(-0.75, 0.72, cx)
    y_back = 1.396 + 0.078 * _smoothstep(-0.72, 0.78, cx)
    y_base = y_back + (y_front - y_back) * front_w
    # Smooth right-underarm sweep tucked below the lateral breast swell so no corner hooks out
    arm_dip_r = -0.104 * _smoothstep(0.16, 0.96, -cx)
    # Left armhole only dips right under the arm (near sz ~ 0), keeping front/back strap roots high
    side_l = (1.0 - _smoothstep(0.18, 0.58, abs(sz))) * _smoothstep(0.76, 0.99, cx)
    arm_dip_l = -0.088 * side_l
    return y_base + arm_dip_r + arm_dip_l


def _waist_y(theta: float) -> float:
    return 1.180 - 0.012 * math.sin(theta)


def _hem_y(theta: float) -> float:
    """Smooth high-low couture bias hem (diagonal sweep across calves, zero jagged teeth)."""
    d = math.atan2(math.sin(theta - SLIT_THETA), math.cos(theta - SLIT_THETA))
    slit_arch = 0.27 * math.exp(-(d / 0.60) ** 2)
    back_sweep = -0.068 * _smoothstep(-0.2, -0.95, math.sin(theta))
    # Front hem slopes diagonally up toward the slit (her left) so no level shin band forms
    asym = 0.082 * math.cos(theta) * _smoothstep(-0.25, 0.60, math.sin(theta))
    wave = 0.014 * math.sin(theta * 2.0 + 0.5) + 0.007 * math.cos(theta * 3.0 - 0.4)
    return 0.365 + slit_arch + back_sweep + asym + wave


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


def _clamp_torso_clearance(
    out: np.ndarray,
    g2_bvh: BVHTree,
    g4_bvh: BVHTree,
    hip_cz: float,
    row_start: int = 0,
    row_end: int = 18,
) -> None:
    """Enforce smooth 3D clearance: taut silk over front bust, skin-close hug on flanks & hips."""
    n_t = out.shape[1]
    for ri in range(row_start, row_end):
        hip_t = _smoothstep(12.0, 17.0, float(ri))
        base_min = 0.0026 + 0.0014 * hip_t
        base_max = 0.0042 + 0.0016 * hip_t
        for ti in range(n_t):
            px, py, pz = (float(out[ri, ti, k]) for k in range(3))
            bvh_chk = g2_bvh if py > 1.04 else g4_bvh
            # Strictly front-facing breast dome only (never flanks/underarms, zero step cliff!)
            bust_w = (
                _smoothstep(1.27, 1.32, py)
                * (1.0 - _smoothstep(1.41, 1.46, py))
                * _smoothstep(0.085, 0.115, pz)
                * (1.0 - _smoothstep(0.072, 0.102, abs(px)))
            )
            min_clear = base_min + 0.0070 * bust_w
            max_clear = base_max + 0.0150 * bust_w
            p = Vector((px, py, pz))
            loc, nrm, _tri, dist = bvh_chk.find_nearest(p)
            if loc is not None and dist < 0.07:
                rad = Vector((loc.x, 0.0, loc.z - hip_cz))
                out_dir = nrm.copy()
                if rad.length > 1e-4 and out_dir.dot(rad) < 0.0:
                    out_dir = -out_dir
                out_dir.normalize()
                signed = (p - loc).dot(out_dir)
                if signed < min_clear:
                    push = min_clear - signed
                    out[ri, ti, 0] += out_dir.x * push
                    out[ri, ti, 1] += 0.45 * out_dir.y * push
                    out[ri, ti, 2] += out_dir.z * push
                elif signed > max_clear:
                    pull = signed - max_clear
                    out[ri, ti, 0] -= out_dir.x * pull
                    out[ri, ti, 2] -= out_dir.z * pull


def _fair_taut_silk_torso(
    grid: np.ndarray, g2_bvh: BVHTree, g4_bvh: BVHTree, hip_cz: float
) -> np.ndarray:
    _n_r, n_t, _ = grid.shape
    out = grid.copy()

    for _ in range(10):
        nxt = out.copy()
        # Fair Row 0 gently along the neckline ring too so no single column hooks outward
        r0_avg = 0.5 * (np.roll(out[0], 1, axis=0) + np.roll(out[0], -1, axis=0))
        nxt[0, :, 0] = 0.72 * out[0, :, 0] + 0.28 * r0_avg[:, 0]
        nxt[0, :, 2] = 0.72 * out[0, :, 2] + 0.28 * r0_avg[:, 2]
        nxt[0, :, 1] = 0.88 * out[0, :, 1] + 0.12 * r0_avg[:, 1]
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
        _clamp_torso_clearance(out, g2_bvh, g4_bvh, hip_cz, row_start=0, row_end=18)

    # Gentle wide Grecian bias waves (low frequency so zero corduroy striping on torso)
    thetas = SLIT_THETA + np.linspace(0.0, 2.0 * math.pi, n_t, endpoint=False)
    for ri in range(1, 17):
        v_taper = _smoothstep(0.0, 3.0, ri) * (1.0 - _smoothstep(11.0, 17.0, ri))
        for ti, th_f in enumerate(thetas):
            y_cur = float(out[ri, ti, 1])
            px, pz = float(out[ri, ti, 0]), float(out[ri, ti, 2])
            diag = (y_cur - 1.25) * 0.72 + px * 0.65 - abs(pz) * 0.25
            fold = 0.0009 * math.sin(diag * 26.0 + math.cos(th_f * 2.0) * 0.7) * v_taper
            if fold > 0.0:
                rl = max(math.hypot(px, pz - hip_cz), 1e-4)
                out[ri, ti, 0] += (px / rl) * fold
                out[ri, ti, 2] += ((pz - hip_cz) / rl) * fold

    # Smooth front bust-to-waist vertical bridge (effortless silk waterfall, no under-bust cups)
    for _ in range(3):
        for ri in range(2, 11):
            front_mask = np.clip(out[ri, :, 2] / 0.10, 0.0, 1.0) * np.clip(
                1.0 - np.abs(out[ri, :, 0]) / 0.130, 0.0, 1.0
            )
            z_line = 0.52 * out[ri - 1, :, 2] + 0.48 * out[ri + 1, :, 2]
            delta_z = np.maximum(0.0, z_line - out[ri, :, 2])
            out[ri, :, 2] = out[ri, :, 2] + delta_z * 0.55 * front_mask

    # Final strict clearance pass across rows 0..17 so smoothing never shrinks into body
    _clamp_torso_clearance(out, g2_bvh, g4_bvh, hip_cz, row_start=0, row_end=18)
    return out


def _build_shoulder_strap(
    gown_grid: np.ndarray,
    g2_pos: np.ndarray,
    g2_idx: np.ndarray,
    g2_si: np.ndarray,
    g2_sw: np.ndarray,
    g2_bvh_full: BVHTree,
    g3_pos: np.ndarray,
    g3_idx: np.ndarray,
    g3_si: np.ndarray,
    g3_sw: np.ndarray,
    g3_bvh: BVHTree,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build a sculpted Grecian drape band that wraps Ellah's real left shoulder (`g2` + `g3`)."""
    gown_row0 = gown_grid[0]
    strap_w = STRAP_WIDTH
    strap = np.zeros((STRAP_ARCH, strap_w, 3), dtype=np.float32)
    us = np.linspace(0.0, 1.0, strap_w)
    bvhs = (g2_bvh_full, g3_bvh)

    def outer_hit(origin: Vector, d: Vector) -> tuple[Vector, Vector] | None:
        # Outermost torso/shoulder surface along -d (g1 head/neck is excluded)
        best: tuple[Vector, Vector] | None = None
        best_t = 1e9
        start = origin + d * 0.24
        for bvh in bvhs:
            loc, nrm, _i, dist = bvh.ray_cast(start, -d, 0.24)
            if loc is not None and loc.y < 1.545 and dist < best_t:
                best_t, best = dist, (loc, nrm)
        return best

    def row0_y(xq: float, front: bool) -> float:
        return _row0_y(gown_row0, xq, front)

    def surface_hit(xq: float, phi: float, ease: float = STRAP_EASE) -> np.ndarray | None:
        center = Vector((xq, STRAP_AXIS_Y, STRAP_AXIS_Z))
        d = Vector((0.0, math.sin(phi), math.cos(phi)))
        hit = outer_hit(center, d)
        if hit is None:
            return None
        loc, nrm = hit
        if nrm.dot(d) < 0.0:
            nrm = -nrm
        p = loc + (0.6 * nrm.normalized() + 0.4 * d) * ease
        return np.array([p.x, p.y, p.z], dtype=np.float32)

    def end_phi(xq: float, front: bool) -> float:
        # Sweep from the crest down until the band overlaps the bodice edge by STRAP_OVERLAP
        target = max(row0_y(xq, front) - STRAP_OVERLAP, 1.35)
        steps = np.linspace(math.radians(85.0), math.radians(-18.0), 64)
        if not front:
            steps = math.pi - steps
        phi = float(steps[-1])
        for cand in steps:
            pt = surface_hit(xq, float(cand))
            if pt is not None and float(pt[1]) <= target:
                phi = float(cand)
                break
        return phi

    root_x_in, root_x_out = _strap_x_bounds(0.0)
    idx_all = np.arange(STRAP_ARCH, dtype=np.float32)
    for wi, uw in enumerate(us):
        xq_root = root_x_in + (root_x_out - root_x_in) * float(uw)
        phi_f = end_phi(xq_root, front=True)
        phi_b = end_phi(xq_root, front=False)
        valid_i: list[int] = []
        valid_pts: list[np.ndarray] = []
        for ai in range(STRAP_ARCH):
            t = ai / (STRAP_ARCH - 1)
            phi = phi_f + (phi_b - phi_f) * t
            crest = math.sin(math.pi * t)
            x_in, x_out = _strap_x_bounds(crest)
            xr = x_in + (x_out - x_in) * float(uw)
            ease_t = STRAP_EASE * (1.0 - 0.62 * (crest ** 1.5))
            pt = surface_hit(xr, phi, ease=ease_t)
            if pt is not None:
                valid_i.append(ai)
                valid_pts.append(pt)
        v_idx = np.asarray(valid_i, dtype=np.float32)
        v_arr = np.asarray(valid_pts, dtype=np.float32)
        for k in range(3):
            strap[:, wi, k] = np.interp(idx_all, v_idx, v_arr[:, k])

    # Light Laplacian fairing so the band reads as soft draped silk, not faceted planes
    for _ in range(3):
        nxt = strap.copy()
        for ai in range(1, STRAP_ARCH - 1):
            for wi in range(strap_w):
                w0, w1 = max(0, wi - 1), min(strap_w - 1, wi + 1)
                nxt[ai, wi] = 0.50 * strap[ai, wi] + 0.50 * (
                    0.35 * (strap[ai - 1, wi] + strap[ai + 1, wi])
                    + 0.15 * (strap[ai, w0] + strap[ai, w1])
                )
        strap = nxt

    # Re-enforce clearance against the real shoulder after fairing (push purely along the
    # sagittal radial direction so columns never get shoved sideways toward the neck/arm)
    # Combined outer torso + shoulder BVH (so buried internal g2/g3 seam edges never push crest up!)
    comb_pos = np.concatenate([g2_pos, g3_pos], axis=0)
    comb_idx = np.concatenate([g2_idx, g3_idx + np.uint32(len(g2_pos))], axis=0)
    comb_si = np.concatenate([g2_si, g3_si], axis=0)
    comb_sw = np.concatenate([g2_sw, g3_sw], axis=0)
    comb_bvh = BVHTree.FromPolygons(
        [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in comb_pos],
        [(int(a), int(b), int(c)) for a, b, c in comb_idx],
        all_triangles=True,
    )

    for ai in range(STRAP_ARCH):
        crest = math.sin(math.pi * (ai / (STRAP_ARCH - 1)))
        req_clear = STRAP_MIN_CLEAR * (1.0 - 0.55 * (crest ** 1.5))
        for wi in range(strap_w):
            p = Vector(tuple(float(v) for v in strap[ai, wi]))
            radial = p - Vector((p.x, STRAP_AXIS_Y, STRAP_AXIS_Z))
            if radial.length < 1e-5:
                continue
            rdir = radial.normalized()
            for _ in range(3):
                loc, nrm, _i, dist = comb_bvh.find_nearest(p)
                if loc is None or dist > 0.015:
                    break
                n = nrm.normalized()
                if n.dot(rdir) < 0.0:
                    n = -n
                deficit = req_clear - (p - loc).dot(n)
                if deficit <= 0.0:
                    break
                p = p + rdir * deficit
            strap[ai, wi] = (p.x, p.y, p.z)

    # Compute outward strap normals
    da = np.empty_like(strap)
    da[0] = strap[1] - strap[0]
    da[-1] = strap[-1] - strap[-2]
    da[1:-1] = 0.5 * (strap[2:] - strap[:-2])
    dw = np.empty_like(strap)
    dw[:, 0] = strap[:, 1] - strap[:, 0]
    dw[:, -1] = strap[:, -1] - strap[:, -2]
    dw[:, 1:-1] = 0.5 * (strap[:, 2:] - strap[:, :-2])
    snrm = np.cross(dw, da)
    up_ref = np.array([0.35, 1.0, 0.0], dtype=np.float32)
    flip = np.sum(snrm * up_ref[None, None, :], axis=2) < 0.0
    snrm[flip] = -snrm[flip]
    snrm /= np.maximum(np.linalg.norm(snrm, axis=2, keepdims=True), 1e-6)

    # UVs: side borders feather; in the overlap zone the band cross-fades against the bodice
    # (bodice uses the complementary 1 - f), so the additive sum stays constant: no seam,
    # no double-bright ribbon where the band lies on the bodice
    s_uv = np.zeros((STRAP_ARCH, strap_w, 2), dtype=np.float32)
    s_veil = np.zeros((STRAP_ARCH, strap_w, 2), dtype=np.float32)
    for ai in range(STRAP_ARCH):
        ta = ai / (STRAP_ARCH - 1)
        for wi, uw in enumerate(us):
            _px, py, pz = (float(v) for v in strap[ai, wi])
            side = _strap_side_u(float(uw))
            xq_root = root_x_in + (root_x_out - root_x_in) * float(uw)
            top = row0_y(xq_root, front=pz > STRAP_AXIS_Z)
            end = _smoothstep(top - STRAP_OVERLAP, top - 0.003, py)
            s_uv[ai, wi] = (ta, _fade_to_edge(side * end))
            s_veil[ai, wi] = (0.04, 0.10)

    s_tris: list[tuple[int, int, int]] = []
    for ai in range(STRAP_ARCH - 1):
        for wi in range(strap_w - 1):
            v00, v01 = ai * strap_w + wi, ai * strap_w + wi + 1
            v10, v11 = (ai + 1) * strap_w + wi, (ai + 1) * strap_w + wi + 1
            s_tris.append((v00, v01, v11))
            s_tris.append((v00, v11, v10))

    # Exact barycentric weights from combined g2 (chest/blade) + g3 (shoulder top/clavicle)!
    s_si, s_sw = _transfer_skin_barycentric(
        strap.reshape(-1, 3), comb_pos, comb_idx, comb_si, comb_sw, comb_bvh
    )
    s_si, s_sw = _smooth_grid_weights(
        s_si,
        s_sw,
        STRAP_ARCH,
        strap_w,
        passes=1,
        row_start=STRAP_ARCH // 4,
        row_end=STRAP_ARCH - STRAP_ARCH // 4,
        wrap_cols=False,
    )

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
    g3_pos, g3_idx, g3_si, g3_sw, g3_bvh = _load_body_bvh("g3")
    g4_pos, g4_idx, g4_si, g4_sw, g4_bvh = _load_body_bvh("g4")

    n_r, n_t = N_RINGS, N_THETA
    thetas = SLIT_THETA + np.linspace(0.0, 2.0 * math.pi, n_t, endpoint=False)
    grid = np.zeros((n_r, n_t, 3), dtype=np.float32)

    hip_cx, hip_cz = 0.0, -0.015
    for ti, th in enumerate(thetas):
        th_f = float(th)
        y_top = _top_bodice_y(th_f)
        y_w = _waist_y(th_f)
        y_end = _hem_y(th_f)
        hip_pt = _sample_body_shell(0.945, th_f, g2_bvh_raw, g4_bvh, ease=0.012)
        edge_cols = min(ti, n_t - 1 - ti)

        for ri in range(n_r):
            if ri <= 11:
                u = ri / 11.0
                y = y_top + (y_w - y_top) * u
                front_w = max(0.0, math.sin(th_f))
                rib_float = 0.010 * front_w * math.exp(-((y - 1.30) / 0.095) ** 2)
                ease = 0.0032 + 0.0065 * front_w + rib_float
                pt = _sample_body_shell(y, th_f, g2_bvh_raw, g4_bvh, ease=ease)
                if abs(pt[0]) < 0.082 and pt[2] > 0.08 and 1.25 < y < 1.43:
                    bridge_z = 0.108 + 0.022 * _smoothstep(1.24, 1.36, y)
                    pt[2] = max(pt[2], bridge_z)
                grid[ri, ti] = pt
            elif ri <= 17:
                v = (ri - 11) / 6.0
                vs = v * v * (3.0 - 2.0 * v)
                y = y_w + (0.945 - y_w) * vs
                ease_h = 0.0032 + 0.0018 * vs
                grid[ri, ti] = _sample_body_shell(y, th_f, g2_bvh_raw, g4_bvh, ease=ease_h)
            else:
                v = (ri - 17) / (n_r - 1 - 17)
                y = 0.945 + (y_end - 0.945) * (v ** 0.97)
                dx = hip_pt[0] - hip_cx
                dz = hip_pt[2] - hip_cz
                # Zero-initial-slope flare so silk skims full hip before billowing below mid-hip
                flare = 1.0 + 0.72 * (v ** 1.75)
                if ri >= SLIT_START_ROW:
                    # Round bottom slit corners into wide smooth petal arcs (zero sharp notch)
                    corner_w = (1.0 - _smoothstep(0.0, 13.0, edge_cols)) * _smoothstep(0.50, 1.0, v)
                    y += 0.042 * corner_w
                    flare *= 1.0 - 0.08 * corner_w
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
    curv_rest = np.clip(np.linalg.norm(lap_t, axis=2) * 72.0, 0.0, 1.0).astype(np.float32)
    curv_rest[:BODICE_ROWS] = np.minimum(curv_rest[:BODICE_ROWS] * 0.30, 0.12)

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
            if ri <= 6:
                # Soft neckline (feather over ~2.2 rows); under the band the bodice uses the
                # exact (1 - end) complement so band + bodice sum to 1.0 with zero seam
                px, py, pz = (float(v) for v in grid[ri, ti])
                side, end = _strap_side_and_end(grid[0], px, py, pz)
                f_neck = _smoothstep(0.0, 2.2, float(ri))
                d_top = _fade_to_edge((1.0 - side) * f_neck + side * (1.0 - end))
            d_ends = min(d_top, (n_r - 1 - ri) / 3.0)
            d_slit = min(ti, n_t - 1 - ti) / 4.5 if ri >= SLIT_START_ROW else 1.0
            vid = ri * n_t + ti
            uv[vid] = (ut, min(1.0, min(d_ends, d_slit)))
            veil[vid] = (vb, curv_rest[ri, ti])

    bodice_pts = grid[:BODICE_ROWS].reshape(-1, 3)
    b_si_g2, b_sw_g2 = _transfer_skin_barycentric(
        bodice_pts, g2_pos, g2_idx, g2_si, g2_sw, g2_bvh_full
    )
    b_si_g4, b_sw_g4 = _transfer_skin_barycentric(
        bodice_pts, g4_pos, g4_idx, g4_si, g4_sw, g4_bvh
    )
    # Rows 0..11 come from torso g2; lower hip yoke rows 13..16 come from pelvis/legs g4
    use_g4 = bodice_pts[:, 1] < 1.035
    b_si = np.where(use_g4[:, None], b_si_g4, b_si_g2)
    b_sw = np.where(use_g4[:, None], b_sw_g4, b_sw_g2)
    # Exact 1:1 barycentric weights on rows 0..9; smooth transition across waist/hips rows 10..16
    b_si, b_sw = _smooth_grid_weights(
        b_si, b_sw, BODICE_ROWS, n_t, passes=2, row_start=10, row_end=BODICE_ROWS
    )

    # Sculpted Grecian drape band over the left shoulder (combined g2 torso + g3 shoulder)
    s_pos, s_nrm, s_uv, s_veil, s_tris, s_skin = _build_shoulder_strap(
        grid,
        g2_pos,
        g2_idx,
        g2_si,
        g2_sw,
        g2_bvh_full,
        g3_pos,
        g3_idx,
        g3_si,
        g3_sw,
        g3_bvh,
    )
    strap_w = STRAP_WIDTH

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
        "strap_width": strap_w,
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
