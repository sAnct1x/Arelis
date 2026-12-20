"""Anatomical bone-attached ellipsoid & oval-capsule colliders for Arelis's live gown.

Matches Ellah's real oval pelvis (`±0.182 m` wide, `[-0.149, +0.101]` front-back) and
front-padded thighs (`r_side = 0.091 -> 0.070`, `r_front = 0.108 -> 0.080`) without causing
round-capsule hip wings or front-thigh poke-through.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

COLLIDER_BONE_NAMES = (
    "CC_Base_Hip",
    "CC_Base_Pelvis",
    "CC_Base_Waist",
    "CC_Base_Spine01",
    "CC_Base_Spine02",
    "CC_Base_L_Thigh",
    "CC_Base_L_Calf",
    "CC_Base_L_Foot",
    "CC_Base_R_Thigh",
    "CC_Base_R_Calf",
    "CC_Base_R_Foot",
    "CC_Base_L_Upperarm",
    "CC_Base_L_Forearm",
    "CC_Base_L_Hand",
    "CC_Base_R_Upperarm",
    "CC_Base_R_Forearm",
    "CC_Base_R_Hand",
)


@dataclass(frozen=True, slots=True)
class OvalThighCollider:
    """Anisotropic oval cross-section tapered capsule in a thigh's local bone frame."""

    p0: np.ndarray
    p1: np.ndarray
    axis_x: np.ndarray
    axis_z: np.ndarray
    rx0: float
    rx1: float
    rz0: float
    rz1: float


@dataclass(frozen=True, slots=True)
class EllipsoidCollider:
    """Oriented anatomical ellipsoid in a bone's orthonormal local frame."""

    center: np.ndarray
    axes: np.ndarray  # (3, 3) rows = right, up, fwd unit vectors
    radii: np.ndarray  # (3,) = (rx, ry, rz)


@dataclass(frozen=True, slots=True)
class ColliderBatch:
    """All live colliders evaluated once per frame."""

    cap_a: np.ndarray
    cap_b: np.ndarray
    cap_r0: np.ndarray
    cap_r1: np.ndarray
    ellipsoids: tuple[EllipsoidCollider, ...]
    oval_thighs: tuple[OvalThighCollider, ...]


def _orthonormal_frame(mat: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if mat is None:
        return (
            np.array([1.0, 0.0, 0.0], np.float32),
            np.array([0.0, 1.0, 0.0], np.float32),
            np.array([0.0, 0.0, 1.0], np.float32),
        )
    right = mat[:3, 0].astype(np.float32)
    up = mat[:3, 1].astype(np.float32)
    fwd = mat[:3, 2].astype(np.float32)
    right = right / max(float(np.linalg.norm(right)), 1e-5)
    up = up / max(float(np.linalg.norm(up)), 1e-5)
    fwd = fwd / max(float(np.linalg.norm(fwd)), 1e-5)
    return right, up, fwd


def _bone_side_fwd_frame(
    p0: np.ndarray, p1: np.ndarray, ref_fwd: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    axis_y = p1 - p0
    y_len = float(np.linalg.norm(axis_y))
    if y_len < 1e-5:
        return np.array([1.0, 0.0, 0.0], np.float32), np.array([0.0, 0.0, 1.0], np.float32)
    axis_y = axis_y / y_len
    # Side axis perpendicular to bone shaft and pelvis forward
    axis_x = np.cross(ref_fwd, axis_y)
    x_len = float(np.linalg.norm(axis_x))
    if x_len < 1e-4:
        axis_x = np.cross(np.array([0.0, 0.0, 1.0], np.float32), axis_y)
        x_len = max(float(np.linalg.norm(axis_x)), 1e-5)
    axis_x = (axis_x / x_len).astype(np.float32)
    axis_z = np.cross(axis_y, axis_x)
    axis_z = (axis_z / max(float(np.linalg.norm(axis_z)), 1e-5)).astype(np.float32)
    if float(np.dot(axis_z, ref_fwd)) < 0.0:
        axis_z = -axis_z
    return axis_x, axis_z


def build_collider_batch(
    bone_pos: Callable[[str], np.ndarray | None],
    bone_mat: Callable[[str], np.ndarray | None],
) -> ColliderBatch:
    """Build pelvis/waist ellipsoids, anisotropic oval thighs, and torso/calf/arm capsules."""
    a_list: list[np.ndarray] = []
    b_list: list[np.ndarray] = []
    r0_list: list[float] = []
    r1_list: list[float] = []
    ellipsoids: list[EllipsoidCollider] = []
    oval_thighs: list[OvalThighCollider] = []

    p_right, p_up, p_fwd = _orthonormal_frame(bone_mat("CC_Base_Pelvis"))
    w_right, w_up, w_fwd = _orthonormal_frame(bone_mat("CC_Base_Waist"))

    pelvis = bone_pos("CC_Base_Pelvis")
    waist = bone_pos("CC_Base_Waist")
    spine2 = bone_pos("CC_Base_Spine02")
    lt = bone_pos("CC_Base_L_Thigh")
    lc = bone_pos("CC_Base_L_Calf")
    lf = bone_pos("CC_Base_L_Foot")
    rt = bone_pos("CC_Base_R_Thigh")
    rc = bone_pos("CC_Base_R_Calf")
    rf = bone_pos("CC_Base_R_Foot")

    def add_cap(p0: np.ndarray, p1: np.ndarray, rad0: float, rad1: float) -> None:
        a_list.append(p0)
        b_list.append(p1)
        r0_list.append(rad0)
        r1_list.append(rad1)

    if waist is not None and spine2 is not None:
        add_cap(waist, spine2, 0.104, 0.116)

    if pelvis is not None:
        # Oval pelvis/hip collider centered at widest hip/glute level (zero upper-hip shelf bump)
        ellipsoids.append(
            EllipsoidCollider(
                center=pelvis - p_up * 0.112 - p_fwd * 0.024,
                axes=np.stack([p_right, p_up, p_fwd], axis=0),
                radii=np.array([0.165, 0.150, 0.124], dtype=np.float32),
            )
        )

    if waist is not None:
        w_axes = (
            np.stack([w_right, w_up, w_fwd], axis=0)
            if bone_mat("CC_Base_Waist") is not None
            else np.stack([p_right, p_up, p_fwd], axis=0)
        )
        ellipsoids.append(
            EllipsoidCollider(
                center=waist - w_up * 0.015 - w_fwd * 0.004,
                axes=w_axes,
                radii=np.array([0.112, 0.098, 0.102], dtype=np.float32),
            )
        )

    if lt is not None and rt is not None:
        # Narrow central crotch bridge prevents yoke cloth from tucking into inner-thigh cleft
        mid_crotch = 0.5 * (lt + rt) - p_up * 0.052 + p_fwd * 0.006
        add_cap(mid_crotch - p_right * 0.035, mid_crotch + p_right * 0.035, 0.052, 0.052)

    for t, c, f in ((lt, lc, lf), (rt, rc, rf)):
        if t is not None and c is not None:
            p0 = t + p_fwd * 0.008 - p_up * 0.018
            p1 = c + p_fwd * 0.004
            ax_x, ax_z = _bone_side_fwd_frame(p0, p1, p_fwd)
            oval_thighs.append(
                OvalThighCollider(
                    p0=p0,
                    p1=p1,
                    axis_x=ax_x,
                    axis_z=ax_z,
                    rx0=0.091,
                    rx1=0.078,
                    rz0=0.108,
                    rz1=0.088,
                )
            )
        if c is not None and f is not None:
            add_cap(c, f, 0.085, 0.058)

    for arm_f, arm_h in (
        ("CC_Base_L_Forearm", "CC_Base_L_Hand"),
        ("CC_Base_R_Forearm", "CC_Base_R_Hand"),
    ):
        af = bone_pos(arm_f)
        ah = bone_pos(arm_h)
        if af is not None and ah is not None:
            add_cap(af, ah, 0.050, 0.042)

    return ColliderBatch(
        cap_a=np.asarray(a_list, dtype=np.float32),
        cap_b=np.asarray(b_list, dtype=np.float32),
        cap_r0=np.asarray(r0_list, dtype=np.float32),
        cap_r1=np.asarray(r1_list, dtype=np.float32),
        ellipsoids=tuple(ellipsoids),
        oval_thighs=tuple(oval_thighs),
    )


def _solve_capsules(
    free_pts: np.ndarray,
    ca: np.ndarray,
    cb: np.ndarray,
    cr0: np.ndarray,
    cr1: np.ndarray,
) -> None:
    if len(ca) == 0:
        return
    ab = cb - ca
    len_sq = np.maximum(np.sum(ab * ab, axis=1), 1e-6)
    ap = free_pts[:, None, :] - ca[None, :, :]
    t = np.clip(np.sum(ap * ab[None, :, :], axis=2) / len_sq[None, :], 0.0, 1.0)
    closest = ca[None, :, :] + t[:, :, None] * ab[None, :, :]
    rad = cr0[None, :] + (cr1 - cr0)[None, :] * t
    diff = free_pts[:, None, :] - closest
    dist = np.sqrt(np.sum(diff * diff, axis=2))
    pen = rad - dist
    best_k = np.argmax(pen, axis=1)
    m_idx = np.arange(len(free_pts))
    best_pen = pen[m_idx, best_k]
    hit = best_pen > 0.0
    if hit.any():
        hi = m_idx[hit]
        hk = best_k[hit]
        n = diff[hi, hk] / np.maximum(dist[hi, hk, None], 1e-5)
        free_pts[hi] = closest[hi, hk] + n * rad[hi, hk, None]


def _solve_ellipsoids(free_pts: np.ndarray, ellipsoids: tuple[EllipsoidCollider, ...]) -> None:
    for ell in ellipsoids:
        rel = free_pts - ell.center[None, :]
        # Transform into bone-local (right, up, fwd) coordinates
        loc = rel @ ell.axes.T
        q = loc / ell.radii[None, :]
        q_len = np.sqrt(np.sum(q * q, axis=1))
        hit = q_len < 1.0
        if hit.any():
            qh = q[hit]
            ql = np.maximum(q_len[hit, None], 1e-5)
            pushed_loc = (qh / ql) * ell.radii[None, :]
            free_pts[hit] = ell.center[None, :] + pushed_loc @ ell.axes


def _solve_oval_thighs(free_pts: np.ndarray, thighs: tuple[OvalThighCollider, ...]) -> None:
    for th in thighs:
        ab = th.p1 - th.p0
        len_sq = max(float(np.dot(ab, ab)), 1e-6)
        ap = free_pts - th.p0[None, :]
        t = np.clip((ap @ ab) / len_sq, 0.0, 1.0)
        closest = th.p0[None, :] + t[:, None] * ab[None, :]
        diff = free_pts - closest

        dx = diff @ th.axis_x
        dz = diff @ th.axis_z
        # Keep only axial overflow (zero for interior segment points)
        axis_y = ab / math_sqrt(len_sq)
        dy = diff @ axis_y

        rx = th.rx0 + (th.rx1 - th.rx0) * t
        rz = th.rz0 + (th.rz1 - th.rz0) * t
        # Normalized elliptical distance including hemispherical endcap overflow
        ell = np.sqrt(
            (dx / np.maximum(rx, 1e-4)) ** 2
            + (dz / np.maximum(rz, 1e-4)) ** 2
            + (dy / np.maximum(rx, 1e-4)) ** 2
        )
        hit = ell < 1.0
        if hit.any():
            inv_e = 1.0 / np.maximum(ell[hit], 1e-5)
            nx = dx[hit] * inv_e
            nz = dz[hit] * inv_e
            ny = dy[hit] * inv_e
            free_pts[hit] = (
                closest[hit]
                + nx[:, None] * th.axis_x[None, :]
                + nz[:, None] * th.axis_z[None, :]
                + ny[:, None] * axis_y[None, :]
            )


def math_sqrt(val: float) -> float:
    return float(np.sqrt(val))


def solve_colliders_vectorized(free_pts: np.ndarray, batch: ColliderBatch) -> None:
    """Resolve free cloth vertices against capsules, oval thighs, and pelvis ellipsoids."""
    _solve_capsules(free_pts, batch.cap_a, batch.cap_b, batch.cap_r0, batch.cap_r1)
    _solve_oval_thighs(free_pts, batch.oval_thighs)
    _solve_ellipsoids(free_pts, batch.ellipsoids)
