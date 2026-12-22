"""Single-Piece Blender Cloth-Simulated Couture Gown Generator (`g26` + `g26_meta.json`).

Models ONE continuous topological garment mesh (zero disconnected strap patch) and drapes it
over Ellah's full 3D body (`g1 + g2 + g3 + g4`) using Blender 4.2's `CLOTH` + `COLLISION` solver.
Run: `blender.exe --background --python-exit-code 1 --python tools/blender_oracle_veil.py`
"""

from __future__ import annotations

import heapq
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

N_RINGS = 38
N_THETA = 84
BODICE_ROWS = 18       # rows 0..17 skinned (0..12 torso/waist, 13..17 smooth full-hip skim)
SLIT_START_ROW = 18    # rows 0..17 closed rings; rows 18..37 open inverted-V thigh slit (no pinch!)
SLIT_THETA = 0.54      # outer-front left thigh slit (~31 deg, matches Draft B & clears right lunge)

STRAP_ARCH = 18        # ai=0 IS front Row 0, ai=1..16 internal bridge, ai=17 IS back Row 0
STRAP_WIDTH = 14       # wide Grecian funnel over left shoulder tapering to gathered clavicle knot
STRAP_AXIS_Y = 1.415
STRAP_AXIS_Z = -0.032
EDGE_BAND_M = 0.040    # 4 cm physical border band mapped to vEdge 0..1
SIM_SCALE = 10.0       # 10x Blender Cloth unit scale (1 BU = 10 cm) prevents sub-mm solver spikes


def _q3d_to_bl(pts: np.ndarray) -> np.ndarray:
    """Convert Q3D `(x, y_up, z_fwd)` to Blender `(x, -z_fwd, y_up)`."""
    out = np.empty_like(pts, dtype=np.float32)
    out[:, 0] = pts[:, 0]
    out[:, 1] = -pts[:, 2]
    out[:, 2] = pts[:, 1]
    return out


def _bl_to_q3d(pts: np.ndarray) -> np.ndarray:
    """Convert Blender `(x, y_bl, z_up)` back to Q3D `(x, z_up, -y_bl)`."""
    out = np.empty_like(pts, dtype=np.float32)
    out[:, 0] = pts[:, 0]
    out[:, 1] = pts[:, 2]
    out[:, 2] = -pts[:, 1]
    return out


def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = max(0.0, min(1.0, (x - e0) / max(e1 - e0, 1e-6)))
    return t * t * (3.0 - 2.0 * t)


def _wrap_angle(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


def _make_bvh(pos: np.ndarray, idx: np.ndarray) -> BVHTree:
    return BVHTree.FromPolygons(
        [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in pos],
        [(int(a), int(b), int(c)) for a, b, c in idx],
        all_triangles=True,
    )


def _load_body_part(gid: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, BVHTree]:
    pos = np.fromfile(SCENE_DIR / f"{gid}_position.bin", np.float32).reshape(-1, 3)
    idx = np.fromfile(SCENE_DIR / f"{gid}_index.bin", np.uint32).reshape(-1, 3)
    si = np.fromfile(SCENE_DIR / f"{gid}_skinIndex.bin", np.float32).reshape(-1, 4)
    sw = np.fromfile(SCENE_DIR / f"{gid}_skinWeight.bin", np.float32).reshape(-1, 4)
    return pos, idx, si, sw, _make_bvh(pos, idx)


def _create_blender_body_collider(
    g1_pos: np.ndarray,
    g1_idx: np.ndarray,
    g2_pos: np.ndarray,
    g2_idx: np.ndarray,
    g3_pos: np.ndarray,
    g3_idx: np.ndarray,
    g4_pos: np.ndarray,
    g4_idx: np.ndarray,
) -> bpy.types.Object:
    """Build a non-overlapping outer-skin collision body in Blender (`COLLISION` modifier).

    Trims internal seam-overlap bands between `g1`/`g2`/`g3`/`g4` so cloth vertices can never get
    trapped between two overlapping shell layers.
    """
    parts: list[tuple[np.ndarray, np.ndarray]] = []

    c1 = g1_pos[g1_idx].mean(axis=1)
    parts.append((g1_pos, g1_idx[c1[:, 1] > 1.525]))

    c2 = g2_pos[g2_idx].mean(axis=1)
    arm_overlap = (np.abs(c2[:, 0]) > 0.132) & (c2[:, 1] > 1.37)
    keep2 = (c2[:, 1] >= 0.915) & (c2[:, 1] <= 1.515) & ~arm_overlap
    parts.append((g2_pos, g2_idx[keep2]))

    c3 = g3_pos[g3_idx].mean(axis=1)
    keep3 = (np.abs(c3[:, 0]) >= 0.082) & (np.abs(c3[:, 0]) <= 0.175) & (c3[:, 1] > 1.42)
    parts.append((g3_pos, g3_idx[keep3]))

    c4 = g4_pos[g4_idx].mean(axis=1)
    parts.append((g4_pos, g4_idx[c4[:, 1] < 0.915]))

    v_list: list[np.ndarray] = []
    f_list: list[np.ndarray] = []
    v_off = 0
    for pos_q3d, idx in parts:
        v_list.append(_q3d_to_bl(pos_q3d))
        f_list.append(idx + np.uint32(v_off))
        v_off += len(pos_q3d)
    all_v = np.concatenate(v_list, axis=0)
    all_f = np.concatenate(f_list, axis=0)

    mesh = bpy.data.meshes.new("EllahColliderMesh")
    scaled_v = all_v * SIM_SCALE
    mesh.from_pydata(
        [(float(p[0]), float(p[1]), float(p[2])) for p in scaled_v],
        [],
        [(int(a), int(b), int(c)) for a, b, c in all_f],
    )
    mesh.update()

    obj = bpy.data.objects.new("EllahCollider", mesh)
    bpy.context.collection.objects.link(obj)
    obj.modifiers.new("BodyCollision", "COLLISION")
    obj.collision.thickness_outer = 0.018
    obj.collision.thickness_inner = 0.012
    obj.collision.damping = 0.88
    obj.collision.cloth_friction = 5.0
    return obj


def _top_bodice_y(theta: float) -> float:
    """Unbroken diagonal Grecian neckline matching the exact front & back shoulder gather roots."""
    cx = math.cos(theta)  # +1 left (+X), -1 right (-X)
    sz = math.sin(theta)  # +1 front (+Z), -1 back (-Z)
    front_w = _smoothstep(-0.28, 0.34, sz)
    # Reaches 1.481 at cx=+0.22 (front_cols[0]) so front neckline has zero step into shoulder!
    tf = max(0.0, min(1.0, (cx + 0.86) / 1.24)) ** 1.22
    tb = max(0.0, min(1.0, (cx + 0.84) / 1.38)) ** 1.35
    y_front = 1.412 + 0.082 * tf
    y_back = 1.384 + 0.098 * tb
    y_base = y_back + (y_front - y_back) * front_w
    side_r = (1.0 - _smoothstep(0.20, 0.58, abs(sz))) * _smoothstep(0.72, 0.99, -cx)
    arm_dip_r = -0.022 * side_r
    side_l = (1.0 - _smoothstep(0.08, 0.54, abs(sz))) * _smoothstep(0.66, 0.99, cx)
    arm_dip_l = -0.105 * side_l
    return y_base + arm_dip_r + arm_dip_l


def _waist_y(theta: float) -> float:
    # Subtle couture asymmetrical bias dip toward her left hip (above the slit apex)
    return 1.168 - 0.014 * math.cos(theta - SLIT_THETA)


def _hem_y(theta: float) -> float:
    """Ankle-grazing couture organza hem (`y ~ 0.21..0.28 m`, matching Draft B)."""
    d = _wrap_angle(theta - SLIT_THETA)
    slit_lift = 0.045 * math.exp(-(d / 0.52) ** 2)
    back_train = -0.032 * _smoothstep(-0.15, -0.95, math.sin(theta))
    flute = 0.012 * math.sin(theta * 3.0 + 0.4) + 0.006 * math.cos(theta * 5.0 - 0.3)
    return 0.228 + slit_lift + back_train + flute


def _sample_body_shell(
    y: float, theta: float, torso_legs_bvh: BVHTree, ease: float
) -> np.ndarray:
    zc = -0.018 + 0.036 * _smoothstep(1.02, 1.24, y) * (1.0 - _smoothstep(1.38, 1.52, y))
    origin = Vector((0.0, y, zc))
    rdir = Vector((math.cos(theta), 0.0, math.sin(theta))).normalized()
    outside = origin + rdir * 0.45
    hit_loc, hit_nrm, _idx, _dist = torso_legs_bvh.ray_cast(outside, -rdir, 0.50)
    if hit_loc is None:
        hit_loc, hit_nrm, _idx, _dist = torso_legs_bvh.find_nearest(origin + rdir * 0.12)
        if hit_loc is None:
            return np.array([0.12 * rdir.x, y, zc + 0.12 * rdir.z], dtype=np.float32)
    rad_out = Vector((hit_loc.x, 0.0, hit_loc.z - zc))
    if rad_out.length > 1e-4 and hit_nrm.dot(rad_out) < 0.0:
        hit_nrm = -hit_nrm
    hit_nrm.normalize()
    out = hit_loc + hit_nrm * ease
    return np.array([out.x, out.y, out.z], dtype=np.float32)


def _convex_section_hull(
    y: float, torso_legs_bvh: BVHTree, ease: float
) -> list[tuple[float, float]]:
    """Compute the 2D outer convex hull `(x, z)` of the body cross-section at height `y`."""
    pts_2d: list[tuple[float, float]] = []
    for k in range(120):
        ang = 2.0 * math.pi * (k / 120.0)
        p3 = _sample_body_shell(y, ang, torso_legs_bvh, ease=ease)
        pts_2d.append((float(p3[0]), float(p3[2])))
    pts_sorted = sorted(set(pts_2d))

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts_sorted:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts_sorted):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _eval_hull_at_theta(
    hull: list[tuple[float, float]], y: float, theta: float, zc: float = -0.015
) -> np.ndarray:
    """Intersect ray `(0, zc) + r*(cos(theta), sin(theta))` with a 2D convex hull."""
    dx, dz = math.cos(theta), math.sin(theta)
    n_h = len(hull)
    best_r = 0.0
    for i in range(n_h):
        ax, az = hull[i][0], hull[i][1] - zc
        bx, bz = hull[(i + 1) % n_h][0], hull[(i + 1) % n_h][1] - zc
        ex, ez = bx - ax, bz - az
        denom = dx * ez - dz * ex
        if abs(denom) < 1e-9:
            continue
        t_edge = (ax * dz - az * dx) / denom
        r_ray = (ax * ez - az * ex) / denom
        if -1e-4 <= t_edge <= 1.0001 and r_ray > best_r:
            best_r = r_ray
    if best_r <= 1e-4:
        best_r = 0.13
    return np.array([dx * best_r, y, zc + dz * best_r], dtype=np.float32)


def _select_shoulder_bridge_cols(thetas: np.ndarray) -> tuple[list[int], list[int]]:
    """Pick `STRAP_WIDTH` contiguous front-left and back-left `Row 0` columns (inner->outer)."""
    n_t = len(thetas)
    front_scored = sorted(
        range(n_t),
        key=lambda ti: abs(_wrap_angle(float(thetas[ti]) - math.radians(52.0))),
    )
    f_center = front_scored[0]
    f_start = (f_center - STRAP_WIDTH // 2) % n_t
    front_cols = [(f_start + STRAP_WIDTH - 1 - k) % n_t for k in range(STRAP_WIDTH)]

    back_scored = sorted(
        range(n_t),
        key=lambda ti: abs(_wrap_angle(float(thetas[ti]) - math.radians(-52.0))),
    )
    b_center = back_scored[0]
    b_start = (b_center - STRAP_WIDTH // 2) % n_t
    # Increasing theta (-68 deg -> -30 deg) goes from inner scapula to outer deltoid
    back_cols = [(b_start + k) % n_t for k in range(STRAP_WIDTH)]
    return front_cols, back_cols


def _build_initial_welded_pattern(
    thetas: np.ndarray,
    front_cols: list[int],
    back_cols: list[int],
    body_bvh: BVHTree,
    comb_sh_bvh: BVHTree,
) -> tuple[np.ndarray, np.ndarray]:
    """Construct the pre-drape connected pattern: `(N_RINGS, N_THETA, 3)` + `(STRAP_ARCH, W, 3)`."""
    n_r, n_t = N_RINGS, len(thetas)
    grid = np.zeros((n_r, n_t, 3), dtype=np.float32)
    hip_cx, hip_cz = 0.0, -0.015

    # Precompute 2D outer convex hulls from upper thighs (0.935) to collarbone (1.515) so silk
    # spans smoothly across sternum cleavage, navel, spine groove, and glute/pubic clefts!
    hull_ys = np.linspace(0.935, 1.515, 25)
    hulls = [_convex_section_hull(float(yh), body_bvh, ease=0.0042) for yh in hull_ys]
    base_skirt_hull = hulls[0]

    def sample_hull_interp(y_q: float, th_q: float) -> np.ndarray:
        yc = max(0.935, min(1.515, y_q))
        pos_f = (yc - 0.935) / (1.515 - 0.935) * (len(hull_ys) - 1)
        i0 = min(int(pos_f), len(hull_ys) - 2)
        frac = pos_f - i0
        zc_q = -0.018 + 0.036 * _smoothstep(1.02, 1.24, yc) * (1.0 - _smoothstep(1.38, 1.52, yc))
        p0 = _eval_hull_at_theta(hulls[i0], y_q, th_q, zc=zc_q)
        p1 = _eval_hull_at_theta(hulls[i0 + 1], y_q, th_q, zc=zc_q)
        return (1.0 - frac) * p0 + frac * p1

    for ti, th in enumerate(thetas):
        th_f = float(th)
        y_top = _top_bodice_y(th_f)
        y_w = _waist_y(th_f)
        y_end = _hem_y(th_f)
        u_col = ti / max(n_t - 1, 1)

        for ri in range(n_r):
            if ri <= 11:
                u = ri / 11.0
                y = y_top + (y_w - y_top) * u
                front_w = max(0.0, math.sin(th_f))
                raw_pt = _sample_body_shell(y, th_f, body_bvh, ease=0.0042)
                hull_pt = sample_hull_interp(y, th_f)
                # 80% convex hull bridges sternum & navel smoothly while keeping subtle bust contour
                pt = 0.22 * raw_pt + 0.78 * hull_pt
                # Gentle low-frequency diagonal silk folds (3 soft gathers, zero cloudy bust bib!)
                ang_sh = math.atan2(1.54 - y, 0.095 - float(pt[0]))
                sh_fan = math.sin(ang_sh * 7.5 + 0.3)
                pt[2] += max(0.0, 0.0014 * front_w * sh_fan * math.sin(math.pi * u))
                grid[ri, ti] = pt
            elif ri <= 17:
                v = (ri - 11) / 6.0
                vs = v * v * (3.0 - 2.0 * v)
                y = y_w + (0.935 - y_w) * vs
                hull_pt = sample_hull_interp(y, th_f)
                raw_pt = _sample_body_shell(y, th_f, body_bvh, ease=0.0042)
                hull_w = 0.78 + 0.22 * _smoothstep(11.0, 14.5, float(ri))
                grid[ri, ti] = (1.0 - hull_w) * raw_pt + hull_w * hull_pt
            else:
                v = (ri - 17) / (n_r - 1 - 17)
                y = 0.935 + (y_end - 0.935) * (v ** 0.98)
                slit_v = _smoothstep(0.0, 1.0, v)
                gap_rad = math.radians(15.0) * (slit_v ** 1.08)
                th_eff = SLIT_THETA + 0.5 * gap_rad + u_col * (2.0 * math.pi - gap_rad)
                hip_eff = _eval_hull_at_theta(base_skirt_hull, 0.935, th_eff, zc=hip_cz)
                dx = hip_eff[0] - hip_cx
                dz = hip_eff[2] - hip_cz
                flare = 1.0 + 0.74 * (v ** 1.42)
                flute = 0.020 * math.sin(th_eff * 6.0 + v * 0.9) * (v ** 1.35)
                grid[ri, ti] = (
                    hip_cx + dx * flare + flute * math.cos(th_eff),
                    y,
                    hip_cz + dz * flare + flute * math.sin(th_eff),
                )

    # Welded left-shoulder gather bridging front_cols[w] -> clavicle crest -> back_cols[w]
    strap = np.zeros((STRAP_ARCH, STRAP_WIDTH, 3), dtype=np.float32)
    us = np.linspace(0.0, 1.0, STRAP_WIDTH)
    idx_all = np.arange(STRAP_ARCH, dtype=np.float32)

    for wi, uw in enumerate(us):
        f_col, b_col = front_cols[wi], back_cols[wi]
        # Wide 10 cm Grecian funnel [0.022..0.120] tapering to 4.6 cm knot [0.060..0.106]
        x_root = 0.022 + 0.098 * float(uw)
        x_crest = 0.060 + 0.046 * float(uw)
        y_root_f = 1.482 - 0.056 * (float(uw) ** 1.15)
        y_root_b = 1.468 - 0.050 * (float(uw) ** 1.15)
        p_front = grid[0, f_col].copy()
        p_back = grid[0, b_col].copy()
        lf, _nf, _if, _df = comb_sh_bvh.ray_cast(
            Vector((x_root, y_root_f, 0.24)), Vector((0.0, 0.0, -1.0)), 0.26
        )
        lb, _nb, _ib, _db = comb_sh_bvh.ray_cast(
            Vector((x_root, y_root_b, -0.28)), Vector((0.0, 0.0, 1.0)), 0.26
        )
        zf = (float(lf.z) + 0.0045) if lf is not None else float(p_front[2])
        zb = (float(lb.z) - 0.0045) if lb is not None else float(p_back[2])
        p_front = np.array([x_root, y_root_f, zf], dtype=np.float32)
        p_back = np.array([x_root, y_root_b, zb], dtype=np.float32)

        phi_f = math.atan2(float(p_front[1]) - STRAP_AXIS_Y, float(p_front[2]) - STRAP_AXIS_Z)
        phi_b = math.atan2(float(p_back[1]) - STRAP_AXIS_Y, float(p_back[2]) - STRAP_AXIS_Z)
        if phi_b < phi_f:
            phi_b += 2.0 * math.pi

        valid_i = [0]
        valid_pts = [p_front]
        for ai in range(1, STRAP_ARCH - 1):
            t = ai / (STRAP_ARCH - 1)
            crest = math.sin(math.pi * t)
            xr = x_root + (x_crest - x_root) * (crest ** 0.85)
            phi = phi_f + (phi_b - phi_f) * t
            center = Vector((xr, STRAP_AXIS_Y, STRAP_AXIS_Z))
            d = Vector((0.0, math.sin(phi), math.cos(phi))).normalized()
            # max_distance=0.23 < start_offset=0.25: ray can NEVER pass center to the back wall!
            loc, nrm, _i, _dist = comb_sh_bvh.ray_cast(center + d * 0.25, -d, 0.23)
            if loc is not None and 1.435 < loc.y < 1.542:
                if nrm.dot(d) < 0.0:
                    nrm = -nrm
                ease = 0.0040 * (1.0 - 0.25 * crest)
                p = loc + (0.6 * nrm.normalized() + 0.4 * d) * ease
                valid_i.append(ai)
                valid_pts.append(np.array([p.x, p.y, p.z], dtype=np.float32))
        valid_i.append(STRAP_ARCH - 1)
        valid_pts.append(p_back)

        v_idx = np.asarray(valid_i, dtype=np.float32)
        v_arr = np.asarray(valid_pts, dtype=np.float32)
        for k in range(3):
            strap[:, wi, k] = np.interp(idx_all, v_idx, v_arr[:, k])

        # Continuous 3-pleat couture gather flowing seamlessly over clavicle into bodice
        g_fold = (
            0.0011 * math.sin(math.pi * float(uw)) * max(0.0, math.sin(float(uw) * 3.0 * math.pi))
        )
        for ai in range(STRAP_ARCH):
            t_a = ai / (STRAP_ARCH - 1)
            strap[ai, wi, 1] += g_fold * math.sin(math.pi * t_a)
            strap[ai, wi, 2] += g_fold * (1.0 - 2.0 * t_a)
        for r_g in range(1, 7):
            fade_g = (1.0 - r_g / 7.0) ** 1.4
            grid[r_g, f_col, 2] += g_fold * fade_g
            grid[r_g, b_col, 2] -= g_fold * fade_g

        # C2 smooth the continuous warp curve across chest Row 4..0 <-> strap <-> back Row 0..4
        strip = np.concatenate(
            [grid[4:0:-1, f_col], strap[:, wi], grid[1:5, b_col]], axis=0
        )
        for _ in range(3):
            sm_s = strip.copy()
            sm_s[1:7] = 0.25 * strip[0:6] + 0.50 * strip[1:7] + 0.25 * strip[2:8]
            sm_s[-7:-1] = 0.25 * strip[-8:-2] + 0.50 * strip[-7:-1] + 0.25 * strip[-6:]
            strip = sm_s
        grid[4:0:-1, f_col] = strip[:4]
        strap[:, wi] = strip[4 : 4 + STRAP_ARCH]
        grid[1:5, b_col] = strip[4 + STRAP_ARCH :]
        grid[0, f_col] = strap[0, wi]
        grid[0, b_col] = strap[-1, wi]

    # Relax non-bridge Row 0..3 columns so neckline & armhole flow C1-smoothly into bridge roots
    bridge_set = set(front_cols) | set(back_cols)
    free_cols = [ti for ti in range(n_t) if ti not in bridge_set]
    for _ in range(10):
        for r_sm in range(4):
            avg = 0.25 * np.roll(grid[r_sm], -1, axis=0) + 0.50 * grid[r_sm] + 0.25 * np.roll(
                grid[r_sm], 1, axis=0
            )
            grid[r_sm, free_cols] = avg[free_cols]
    return grid, strap


def _simulate_single_piece_blender_cloth(
    grid_q3d: np.ndarray,
    strap_q3d: np.ndarray,
    front_cols: list[int],
    back_cols: list[int],
    comb_body_bvh: BVHTree,
) -> tuple[np.ndarray, np.ndarray]:
    """Run real Blender 4.2 `CLOTH` physics on the ONE welded manifold mesh over Ellah's body."""
    n_r, n_t, _ = grid_q3d.shape
    n_gown = n_r * n_t
    n_int_rows = STRAP_ARCH - 2  # ai = 1 .. STRAP_ARCH - 2 (internal shoulder bridge vertices)
    w_s = STRAP_WIDTH

    # Unified welded vertex array: gown [0..n_gown-1] + internal bridge [n_gown..n_gown+n_int-1]
    welded_q3d = np.concatenate(
        [grid_q3d.reshape(-1, 3), strap_q3d[1:-1].reshape(-1, 3)], axis=0
    )
    welded_bl = _q3d_to_bl(welded_q3d) * SIM_SCALE

    def bridge_vid(ai: int, wi: int) -> int:
        if ai == 0:
            return front_cols[wi]
        if ai == STRAP_ARCH - 1:
            return back_cols[wi]
        return n_gown + (ai - 1) * w_s + wi

    quads: list[tuple[int, int, int, int]] = []
    for ri in range(n_r - 1):
        wrap = ri < (SLIT_START_ROW - 1)
        max_ti = n_t if wrap else n_t - 1
        for ti in range(max_ti):
            tn = (ti + 1) % n_t
            quads.append((ri * n_t + ti, ri * n_t + tn, (ri + 1) * n_t + tn, (ri + 1) * n_t + ti))

    for ai in range(STRAP_ARCH - 1):
        for wi in range(w_s - 1):
            b00, b01 = bridge_vid(ai, wi), bridge_vid(ai, wi + 1)
            b10, b11 = bridge_vid(ai + 1, wi), bridge_vid(ai + 1, wi + 1)
            quads.append((b00, b01, b11, b10))

    mesh = bpy.data.meshes.new("OracleCoutureGownMesh")
    mesh.from_pydata([(float(p[0]), float(p[1]), float(p[2])) for p in welded_bl], [], quads)
    mesh.update()

    gown_obj = bpy.data.objects.new("OracleCoutureGown", mesh)
    bpy.context.collection.objects.link(gown_obj)

    # Couture pin group: anchor shoulder crest & upper neckline border so asymmetric drape holds,
    # while letting bust, waist, hips, and full skirt relax under real Blender silk physics!
    pin_vg = gown_obj.vertex_groups.new(name="CoutureAnchor")
    for ti in range(n_t):
        is_root = ti in front_cols or ti in back_cols
        pin_vg.add([ti], 0.65 if is_root else 0.92, "REPLACE")
        pin_vg.add([n_t + ti], 0.35 if is_root else 0.52, "REPLACE")
        pin_vg.add([2 * n_t + ti], 0.16 if is_root else 0.24, "REPLACE")
    for ri in range(12, 18):
        # Gentle hip-skim guide prevents waist drop while letting cloth contour naturally
        w_hip = 0.28 * (1.0 - abs(ri - 14.5) / 3.5)
        if w_hip > 0.02:
            pin_vg.add([ri * n_t + ti for ti in range(n_t)], float(w_hip), "REPLACE")
    for ai in range(1, STRAP_ARCH - 1):
        crest = math.sin(math.pi * (ai / (STRAP_ARCH - 1)))
        w_sh = 0.65 + 0.30 * crest
        for wi in range(w_s):
            pin_vg.add([bridge_vid(ai, wi)], float(w_sh), "REPLACE")

    cloth_mod = gown_obj.modifiers.new("SilkDrape", "CLOTH")
    cs = cloth_mod.settings
    cs.quality = 10
    cs.mass = 0.16
    cs.air_damping = 2.2
    cs.tension_stiffness = 18.0
    cs.compression_stiffness = 3.0
    cs.shear_stiffness = 4.5
    cs.bending_stiffness = 0.16
    cs.vertex_group_mass = "CoutureAnchor"
    cs.pin_stiffness = 0.90

    col_s = cloth_mod.collision_settings
    col_s.use_collision = True
    col_s.distance_min = 0.020
    if hasattr(col_s, "impulse_clamp"):
        col_s.impulse_clamp = 2.0
    col_s.collision_quality = 5

    scene = bpy.context.scene
    scene.gravity = (0.0, 0.0, -6.5)  # gentle underwater couture silk settle at 10x scale
    for frame in range(1, 19):
        scene.frame_set(frame)

    dg = bpy.context.evaluated_depsgraph_get()
    eval_obj = gown_obj.evaluated_get(dg)
    eval_mesh = eval_obj.to_mesh()
    sim_bl = (
        np.array([[v.co.x, v.co.y, v.co.z] for v in eval_mesh.vertices], dtype=np.float32)
        / SIM_SCALE
    )
    eval_obj.to_mesh_clear()

    sim_q3d = _bl_to_q3d(sim_bl)

    # Hard physical stability guard: never allow any unstable collision spike!
    disp = np.linalg.norm(sim_q3d - welded_q3d, axis=1)
    raw_max_disp = float(disp.max())
    bad_mask = disp > 0.065
    print(f"[blender_cloth] raw_max_disp={raw_max_disp:.4f}m, clamped_verts={int(bad_mask.sum())}")
    if bad_mask.any():
        sim_q3d[bad_mask] = welded_q3d[bad_mask]
    max_disp = float(np.linalg.norm(sim_q3d - welded_q3d, axis=1).max())
    if max_disp > 0.070:
        raise RuntimeError(f"Unstable cloth vertex displacement: {max_disp:.4f} m")

    out_grid = sim_q3d[:n_gown].reshape(n_r, n_t, 3)
    out_strap = np.zeros((STRAP_ARCH, w_s, 3), dtype=np.float32)
    out_strap[0] = out_grid[0, front_cols]
    out_strap[1:-1] = sim_q3d[n_gown:].reshape(n_int_rows, w_s, 3)
    out_strap[-1] = out_grid[0, back_cols]

    # Post-sim C2 weld & 1D border fairing across neckline/armhole junctions (zero corner notch!)
    for wi in range(w_s):
        fc, bc = front_cols[wi], back_cols[wi]
        out_grid[0, fc] = 0.30 * out_grid[1, fc] + 0.40 * out_grid[0, fc] + 0.30 * out_strap[1, wi]
        out_grid[0, bc] = 0.30 * out_grid[1, bc] + 0.40 * out_grid[0, bc] + 0.30 * out_strap[-2, wi]
        out_strap[0, wi] = out_grid[0, fc]
        out_strap[-1, wi] = out_grid[0, bc]

    for root_c, step_c, w_idx, w_dir in (
        (front_cols[0], +1, 0, +1),
        (front_cols[-1], -1, w_s - 1, -1),
    ):
        g_ids = [(root_c + step_c * k) % n_t for k in (4, 3, 2, 1)]
        poly = np.concatenate([out_grid[0, g_ids], out_strap[:5, w_idx]], axis=0)
        orig_s = out_strap[:5, w_idx].copy()
        for _ in range(7):
            poly[1:-1] = 0.25 * poly[:-2] + 0.50 * poly[1:-1] + 0.25 * poly[2:]
        out_grid[0, g_ids] = poly[:4]
        s_delta = poly[4:] - orig_s
        for k_w in range(5):
            wt = 1.0 - k_w / 5.0
            ci_w = w_idx + w_dir * k_w
            out_strap[:5, ci_w] += s_delta * wt
            out_grid[0, front_cols[ci_w]] = out_strap[0, ci_w]
            out_grid[1, front_cols[ci_w]] += s_delta[0] * (0.55 * wt)

    # Second-skin clearance hug: 0.6 mm over clavicle crest, 2.0 mm over bodice & hips
    all_pts = [out_grid, out_strap]
    for arr in all_pts:
        flat = arr.reshape(-1, 3)
        for idx_p in range(len(flat)):
            px, py, pz = (float(flat[idx_p, k]) for k in range(3))
            if py < 0.86:
                continue
            p = Vector((px, py, pz))
            loc, nrm, _tri, dist = comb_body_bvh.find_nearest(p)
            if loc is None or dist > 0.055:
                continue
            zc = -0.032 if py > 1.44 else -0.015
            rad = Vector((loc.x, max(0.0, py - 1.42), loc.z - zc))
            out_dir = nrm.copy()
            if rad.length > 1e-4 and out_dir.dot(rad) < 0.0:
                out_dir = -out_dir
            out_dir.normalize()
            min_c = 0.0006 if py > 1.495 else 0.0020
            signed = (p - loc).dot(out_dir)
            if signed < min_c or (py > 1.495 and signed > 0.0014):
                target_c = min_c if signed < min_c else 0.0009
                flat[idx_p] += np.array(
                    [out_dir.x, out_dir.y, out_dir.z], np.float32
                ) * (target_c - signed)
    out_strap[0] = out_grid[0, front_cols]
    out_strap[-1] = out_grid[0, back_cols]
    return out_grid, out_strap


def _compute_welded_geodesic_edge(
    welded_pos: np.ndarray,
    welded_tris: np.ndarray,
    n_gown: int,
    front_cols: list[int],
    back_cols: list[int],
) -> tuple[np.ndarray, np.ndarray]:
    """Compute true physical distance to open garment borders across the single welded mesh.

    Because the shoulder bridge is topologically welded to `Row 0`, edges across the chest-to-strap
    and back-to-strap junctions belong to 2 triangles and are NOT borders -> `vEdge = 1.0`!
    """
    n_w = len(welded_pos)
    edge_counts: dict[tuple[int, int], int] = {}
    adj: list[list[tuple[int, float]]] = [[] for _ in range(n_w)]

    for a, b, c in welded_tris:
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            edge_counts[key] = edge_counts.get(key, 0) + 1

    boundary_verts: set[int] = set()
    for (u, v), cnt in edge_counts.items():
        w = float(np.linalg.norm(welded_pos[u] - welded_pos[v]))
        adj[u].append((v, w))
        adj[v].append((u, w))
        if cnt == 1:
            boundary_verts.add(u)
            boundary_verts.add(v)

    dist = np.full(n_w, 1e9, dtype=np.float64)
    pq: list[tuple[float, int]] = []
    for bv in boundary_verts:
        dist[bv] = 0.0
        heapq.heappush(pq, (0.0, bv))

    while pq:
        d_cur, u = heapq.heappop(pq)
        if d_cur > dist[u] + 1e-9:
            continue
        if d_cur > EDGE_BAND_M * 1.5:
            continue
        for v, w in adj[u]:
            nd = d_cur + w
            if nd < dist[v]:
                dist[v] = nd
                heapq.heappush(pq, (nd, v))

    v_edge_welded = np.clip(dist / EDGE_BAND_M, 0.0, 1.0).astype(np.float32)
    gown_edge = v_edge_welded[:n_gown]
    strap_edge = np.zeros((STRAP_ARCH, STRAP_WIDTH), dtype=np.float32)
    strap_edge[0] = gown_edge[front_cols]
    strap_edge[1:-1] = v_edge_welded[n_gown:].reshape(STRAP_ARCH - 2, STRAP_WIDTH)
    strap_edge[-1] = gown_edge[back_cols]
    return gown_edge, strap_edge.reshape(-1)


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


def build_unified_dress() -> dict[str, int]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    g1_pos, g1_idx, _g1_si, _g1_sw, _g1_bvh = _load_body_part("g1")
    g2_pos, g2_idx, g2_si, g2_sw, g2_bvh_full = _load_body_part("g2")
    g3_pos, g3_idx, g3_si, g3_sw, _g3_bvh = _load_body_part("g3")
    g4_pos, g4_idx, g4_si, g4_sw, g4_bvh = _load_body_part("g4")
    _create_blender_body_collider(g1_pos, g1_idx, g2_pos, g2_idx, g3_pos, g3_idx, g4_pos, g4_idx)

    c1_sh = g1_pos[g1_idx].mean(axis=1)
    g1_sh_idx = g1_idx[(c1_sh[:, 1] > 1.46) & (c1_sh[:, 1] < 1.555)]
    c3_all = g3_pos[g3_idx].mean(axis=1)
    g3_sh_idx = g3_idx[(c3_all[:, 0] > 0.03) & (c3_all[:, 0] < 0.165) & (c3_all[:, 1] > 1.38)]
    sh_pos = np.concatenate([g2_pos, g3_pos], axis=0)
    sh_idx = np.concatenate([g2_idx, g3_sh_idx + np.uint32(len(g2_pos))], axis=0)
    sh_si, sh_sw = np.concatenate([g2_si, g3_si], axis=0), np.concatenate([g2_sw, g3_sw], axis=0)
    comb_sh_bvh = _make_bvh(sh_pos, sh_idx)

    c2_all = g2_pos[g2_idx].mean(axis=1)
    g2_trim_idx = g2_idx[~((np.abs(c2_all[:, 0]) > 0.132) & (c2_all[:, 1] > 1.37))]
    body_pos = np.concatenate([g1_pos, g2_pos, g3_pos, g4_pos], axis=0)
    o1, o2 = len(g1_pos), len(g1_pos) + len(g2_pos)
    o3 = o2 + len(g3_pos)
    body_idx = np.concatenate(
        [
            g1_sh_idx,
            g2_trim_idx + np.uint32(o1),
            g3_sh_idx + np.uint32(o2),
            g4_idx + np.uint32(o3),
        ],
        axis=0,
    )
    comb_body_bvh = _make_bvh(body_pos, body_idx)

    n_r, n_t = N_RINGS, N_THETA
    thetas = SLIT_THETA + np.linspace(0.0, 2.0 * math.pi, n_t, endpoint=False)
    front_cols, back_cols = _select_shoulder_bridge_cols(thetas)

    grid_init, strap_init = _build_initial_welded_pattern(
        thetas, front_cols, back_cols, comb_body_bvh, comb_body_bvh
    )
    grid, strap = _simulate_single_piece_blender_cloth(
        grid_init, strap_init, front_cols, back_cols, comb_body_bvh
    )

    # Compute smooth normals & real cloth fold curvature across the simulated mesh
    hip_cz = -0.015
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

    da = np.empty_like(strap)
    da[0] = strap[1] - strap[0]
    da[-1] = strap[-1] - strap[-2]
    da[1:-1] = 0.5 * (strap[2:] - strap[:-2])
    dw = np.empty_like(strap)
    dw[:, 0] = strap[:, 1] - strap[:, 0]
    dw[:, -1] = strap[:, -1] - strap[:, -2]
    dw[:, 1:-1] = 0.5 * (strap[:, 2:] - strap[:, :-2])
    snrm = np.cross(dw, da)
    up_ref = np.array([0.30, 1.0, 0.0], dtype=np.float32)
    sflip = np.sum(snrm * up_ref[None, None, :], axis=2) < 0.0
    snrm[sflip] = -snrm[sflip]
    snrm /= np.maximum(np.linalg.norm(snrm, axis=2, keepdims=True), 1e-6)

    # C1 normal weld across the shared Row 0 shoulder-bridge vertices
    for root_ai, cols in ((0, front_cols), (STRAP_ARCH - 1, back_cols)):
        for wi, ci in enumerate(cols):
            avg_n = nrm_grid[0, ci] + snrm[root_ai, wi]
            avg_n /= max(float(np.linalg.norm(avg_n)), 1e-6)
            nrm_grid[0, ci] = avg_n
            snrm[root_ai, wi] = avg_n

    # Circumferential fold curvature ONLY (zero vertical breast/waist anatomy `lap_r` bands!)
    lap_t = np.roll(grid, -1, axis=1) + np.roll(grid, 1, axis=1) - 2.0 * grid
    lap_t[SLIT_START_ROW:, 0] = 0.0
    lap_t[SLIT_START_ROW:, -1] = 0.0
    curv_rest = np.clip(np.linalg.norm(lap_t, axis=2) * 72.0, 0.0, 1.0).astype(np.float32)

    lap_sw = np.zeros_like(strap)
    lap_sw[:, 1:-1] = strap[:, 2:] + strap[:, :-2] - 2.0 * strap[:, 1:-1]
    s_curv = np.clip(np.linalg.norm(lap_sw, axis=2) * 72.0, 0.0, 1.0).astype(np.float32)
    s_curv[0] = curv_rest[0, front_cols]
    s_curv[-1] = curv_rest[0, back_cols]

    # Build welded triangle topology for geodesic boundary distance + runtime buffer indices
    n_gown = n_r * n_t
    welded_tris_list: list[tuple[int, int, int]] = []
    gown_tris_list: list[tuple[int, int, int]] = []
    for ri in range(n_r - 1):
        wrap = ri < (SLIT_START_ROW - 1)
        max_ti = n_t if wrap else n_t - 1
        for ti in range(max_ti):
            tn = (ti + 1) % n_t
            v00, v01 = ri * n_t + ti, ri * n_t + tn
            v10, v11 = (ri + 1) * n_t + ti, (ri + 1) * n_t + tn
            gown_tris_list.extend(((v00, v01, v11), (v00, v11, v10)))
            welded_tris_list.extend(((v00, v01, v11), (v00, v11, v10)))

    def welded_bvid(ai: int, wi: int) -> int:
        if ai == 0:
            return front_cols[wi]
        if ai == STRAP_ARCH - 1:
            return back_cols[wi]
        return n_gown + (ai - 1) * STRAP_WIDTH + wi

    s_tris_list: list[tuple[int, int, int]] = []
    for ai in range(STRAP_ARCH - 1):
        for wi in range(STRAP_WIDTH - 1):
            # Runtime triangle indices (ai=0 and ai=STRAP_ARCH-1 share bit-exact coords/weights/UVs)
            r00 = front_cols[wi] if ai == 0 else n_gown + ai * STRAP_WIDTH + wi
            r01 = front_cols[wi + 1] if ai == 0 else n_gown + ai * STRAP_WIDTH + wi + 1
            r10 = (
                back_cols[wi]
                if (ai + 1) == (STRAP_ARCH - 1)
                else n_gown + (ai + 1) * STRAP_WIDTH + wi
            )
            r11 = (
                back_cols[wi + 1]
                if (ai + 1) == (STRAP_ARCH - 1)
                else n_gown + (ai + 1) * STRAP_WIDTH + wi + 1
            )
            s_tris_list.extend(((r00, r01, r11), (r00, r11, r10)))
            w00, w01 = welded_bvid(ai, wi), welded_bvid(ai, wi + 1)
            w10, w11 = welded_bvid(ai + 1, wi), welded_bvid(ai + 1, wi + 1)
            welded_tris_list.extend(((w00, w01, w11), (w00, w11, w10)))

    welded_pos = np.concatenate([grid.reshape(-1, 3), strap[1:-1].reshape(-1, 3)], axis=0)
    gown_edge, strap_edge = _compute_welded_geodesic_edge(
        welded_pos, np.asarray(welded_tris_list, dtype=np.uint32), n_gown, front_cols, back_cols
    )
    u_row = np.linspace(0.0, 1.0, n_t, dtype=np.float32)
    v_col = np.linspace(0.0, 1.0, n_r, dtype=np.float32)
    uv = np.column_stack([np.tile(u_row, n_r), gown_edge])
    veil = np.column_stack([np.repeat(v_col, n_t), curv_rest.reshape(-1)])
    s_u = np.linspace(0.0, 1.0, STRAP_WIDTH, dtype=np.float32)
    s_uv = np.column_stack([np.tile(s_u, STRAP_ARCH), strap_edge])
    s_veil = np.column_stack([np.zeros(STRAP_ARCH * STRAP_WIDTH, np.float32), s_curv.reshape(-1)])

    bodice_pts = grid[:BODICE_ROWS].reshape(-1, 3)
    b_si_up, b_sw_up = _transfer_skin_barycentric(
        bodice_pts, g2_pos, g2_idx, g2_si, g2_sw, g2_bvh_full
    )
    b_si_lo, b_sw_lo = _transfer_skin_barycentric(
        bodice_pts, g4_pos, g4_idx, g4_si, g4_sw, g4_bvh
    )
    use_lo = bodice_pts[:, 1] < 1.035
    b_si = np.where(use_lo[:, None], b_si_lo, b_si_up)
    b_sw = np.where(use_lo[:, None], b_sw_lo, b_sw_up)
    b_si, b_sw = _smooth_grid_weights(b_si, b_sw, BODICE_ROWS, n_t, 2, 10, BODICE_ROWS)
    s_si, s_sw = _transfer_skin_barycentric(
        strap.reshape(-1, 3), sh_pos, sh_idx, sh_si, sh_sw, comb_sh_bvh
    )
    s_si, s_sw = _smooth_grid_weights(
        s_si, s_sw, STRAP_ARCH, STRAP_WIDTH, 1, 2, STRAP_ARCH - 2, False
    )
    # Lock root weights bit-identical to Row 0
    s_si_g = s_si.reshape(STRAP_ARCH, STRAP_WIDTH, 4)
    s_sw_g = s_sw.reshape(STRAP_ARCH, STRAP_WIDTH, 4)
    b_si_g = b_si.reshape(BODICE_ROWS, n_t, 4)
    b_sw_g = b_sw.reshape(BODICE_ROWS, n_t, 4)
    s_si_g[0], s_sw_g[0] = b_si_g[0, front_cols], b_sw_g[0, front_cols]
    s_si_g[-1], s_sw_g[-1] = b_si_g[0, back_cols], b_sw_g[0, back_cols]

    all_pos = np.concatenate([grid.reshape(-1, 3), strap.reshape(-1, 3)], axis=0)
    all_nrm = np.concatenate([nrm_grid.reshape(-1, 3), snrm.reshape(-1, 3)], axis=0)
    all_uv = np.concatenate([uv, s_uv], axis=0)
    all_veil = np.concatenate([veil, s_veil], axis=0)
    all_tris = np.asarray(gown_tris_list + s_tris_list, dtype=np.uint32)
    all_si = np.concatenate([b_si, s_si_g.reshape(-1, 4)], axis=0)
    all_sw = np.concatenate([b_sw, s_sw_g.reshape(-1, 4)], axis=0)

    active_bones = sorted(int(j) for j in np.unique(all_si[all_sw > 1e-6].astype(int)))
    joint_names, inv_bind = _parse_skin_l10()

    for name, arr, dt in (
        ("g26_position.bin", all_pos, np.float32),
        ("g26_normal.bin", all_nrm, np.float32),
        ("g26_uv.bin", all_uv, np.float32),
        ("g26_veil.bin", all_veil, np.float32),
        ("g26_index.bin", all_tris, np.uint32),
        ("g26_bodice_skinIndex.bin", all_si, np.float32),
        ("g26_bodice_skinWeight.bin", all_sw, np.float32),
        ("g26_inv_bind.bin", inv_bind, np.float32),
    ):
        arr.astype(dt).tofile(SCENE_DIR / name)
    meta = {
        "n_rings": n_r, "n_theta": n_t, "verts": len(all_pos), "tris": len(all_tris),
        "bodice_rows": BODICE_ROWS, "slit_start_row": SLIT_START_ROW, "slit_theta": SLIT_THETA,
        "strap_arch": STRAP_ARCH, "strap_width": STRAP_WIDTH, "strap_verts": strap.size // 3,
        "strap_front_cols": front_cols, "strap_back_cols": back_cols,
        "bodice_bones": active_bones, "joint_names": joint_names,
    }
    (SCENE_DIR / "g26_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {
        "verts": len(all_pos),
        "strap_verts": strap.size // 3,
        "tris": len(all_tris),
        "bodice_bones": len(active_bones),
    }


if __name__ == "__main__":
    print(f"Simulated single-piece Blender cloth gown: {build_unified_dress()}")
