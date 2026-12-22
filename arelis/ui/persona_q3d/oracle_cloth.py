"""Live real-time underwater XPBD/Verlet cloth solver for Arelis's unified 360-deg sheer gown.

Exposes ``OracleClothGeometry(QQuick3DGeometry)`` to QML (`Arelis.PersonaQ3D 1.0`).
Reads Ellah's live bone transforms (`sceneTransform` / `scenePosition`) every frame, pins the
draped torso (`rows 0..bodice_rows-3`) AND true 3D left-shoulder strap arch identically to
`skinL10`, blends smoothly across waist rows into buoyant, non-collapsing 360-deg underwater
XPBD cloth with calibrated glute/thigh/knee/calf/torso/forearm colliders and wide-arm/bow wakes.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any

import numpy as np
from PySide6.QtCore import Property, QByteArray, QObject, Signal, Slot
from PySide6.QtGui import QMatrix4x4, QVector3D
from PySide6.QtQml import QmlElement
from PySide6.QtQuick3D import QQuick3DGeometry

from arelis.ui.persona_q3d.geometry import LOG, MISSING, local_path
from arelis.ui.persona_q3d.oracle_colliders import (
    COLLIDER_BONE_NAMES,
    ColliderBatch,
    build_collider_batch,
    solve_colliders_vectorized,
)

QML_IMPORT_NAME = "Arelis.PersonaQ3D"
QML_IMPORT_MAJOR_VERSION = 1

_A = QQuick3DGeometry.Attribute

WALK_CARRY = 0.58  # fraction of walking velocity shared by surrounding wake water
WALK_STEP_CARRY = 0.36  # immediate added-mass boundary-water carry at the hem (1.0 at waist)


def _find_child(node: QObject, name: str) -> QObject | None:
    if node is None:
        return None
    if node.objectName() == name:
        return node
    return node.findChild(QObject, name)


def _mat4_row_major(obj: QObject | None) -> np.ndarray | None:
    if obj is None:
        return None
    val = obj.property("sceneTransform")
    if isinstance(val, QMatrix4x4):
        return np.array(val.copyDataTo(), dtype=np.float32).reshape(4, 4)
    return None


def _constrain_grid_slices(
    a: np.ndarray,
    b: np.ndarray,
    rest: np.ndarray,
    wa: float | np.ndarray,
    wb: float | np.ndarray,
    k_stretch: float,
    k_comp: float,
) -> None:
    """Apply unilateral distance constraint directly on contiguous 2D grid slices `(R, T, 3)`."""
    d = b - a
    dist = np.sqrt(np.sum(d * d, axis=-1))
    ratio = dist / np.maximum(rest, 1e-6)
    k = np.where(ratio >= 1.0, k_stretch, np.where(ratio < 0.72, k_comp, 0.0))
    err = np.where(k > 0.0, (dist - rest) * k / np.maximum(dist, 1e-6), 0.0)
    w_tot = wa + wb
    scale = err / np.maximum(w_tot, 1e-6)
    corr = d * scale[..., None]
    if isinstance(wa, np.ndarray) or wa > 0.0:
        a += corr * (wa[..., None] if isinstance(wa, np.ndarray) else wa)
    if isinstance(wb, np.ndarray) or wb > 0.0:
        b -= corr * (wb[..., None] if isinstance(wb, np.ndarray) else wb)


@QmlElement
class OracleClothGeometry(QQuick3DGeometry):
    """Real-time underwater XPBD cloth geometry synced to Ellah's animated skeleton."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = ""
        self._target_node: QObject | None = None
        self._loaded = False
        self._initialized = False

        self._n_rings = 0
        self._n_theta = 0
        self._n_gown = 0
        self._bodice_rows = 13
        self._pin_rows = 11
        self._slit_row = 20
        self._strap_arch = 0
        self._strap_width = 0
        self._strap_verts = 0
        self._strap_front_cols: list[int] = []
        self._strap_back_cols: list[int] = []
        self._v_count = 0

        self._rest_pos = np.zeros((0, 3), dtype=np.float32)
        self._rest_nrm = np.zeros((0, 3), dtype=np.float32)
        self._uv = np.zeros((0, 2), dtype=np.float32)
        self._veil = np.zeros((0, 2), dtype=np.float32)
        self._rest_curv = np.zeros((0, 0), dtype=np.float32)
        self._upper_curv_mask = np.zeros((0, 1), dtype=np.float32)
        self._skirt_v_frac = np.zeros(0, dtype=np.float32)
        self._theta_arr = np.zeros(0, dtype=np.float32)
        self._index_bytes = b""

        self._skin_src_pos = np.zeros((0, 3), dtype=np.float32)
        self._bodice_si = np.zeros((0, 4), dtype=np.int32)
        self._bodice_sw = np.zeros((0, 4), dtype=np.float32)
        self._bodice_bones: list[int] = []
        self._inv_bind = np.zeros((0, 4, 4), dtype=np.float32)
        self._joint_names: list[str] = []
        self._bone_nodes: dict[str, QObject | None] = {}
        self._bones_bound = False

        self._p = np.zeros((0, 3), dtype=np.float32)
        self._p_prev = np.zeros((0, 3), dtype=np.float32)
        self._prev_fig_mat: np.ndarray | None = None
        self._prev_arm_pts: dict[str, np.ndarray] = {}
        self._arm_vel: dict[str, np.ndarray] = {}
        self._vbuf = np.zeros((0, 10), dtype=np.float32)

        self._w_grid = np.zeros((0, 0), dtype=np.float32)
        self._rl_warp_even = np.zeros(0, dtype=np.float32)
        self._rl_warp_odd = np.zeros(0, dtype=np.float32)
        self._rl_weft_even = np.zeros(0, dtype=np.float32)
        self._rl_weft_odd = np.zeros(0, dtype=np.float32)
        self._rl_yoke_seam = np.zeros(0, dtype=np.float32)
        self._rl_shear_a = np.zeros(0, dtype=np.float32)
        self._rl_shear_b = np.zeros(0, dtype=np.float32)
        self._rl_tether = np.zeros((0, 0), dtype=np.float32)
        self._rl_weft2: list[tuple[int, np.ndarray]] = []
        self._rl_warp2: list[tuple[int, np.ndarray]] = []
        self._rl_weft4: list[tuple[int, np.ndarray]] = []

        self._last_step_ms = 0.0
        self._fig_vel = np.zeros(3, dtype=np.float32)
        self._prev_pelvis_fwd: np.ndarray | None = None

    def _get_source(self) -> str:
        return self._source

    def _set_source(self, value: str) -> None:
        if value != self._source:
            self._source = value
            self._load_assets()
            self.changed.emit()

    def _get_target_node(self) -> QObject | None:
        return self._target_node

    def _set_target_node(self, node: QObject | None) -> None:
        if node is not self._target_node:
            self._target_node = node
            self._bone_nodes.clear()
            self._bones_bound = False
            self._initialized = False
            self.changed.emit()

    def _get_last_step_ms(self) -> float:
        return self._last_step_ms

    source = Property(str, _get_source, _set_source, notify=changed)
    targetNode = Property(  # noqa: N815
        QObject, _get_target_node, _set_target_node, notify=changed
    )
    lastStepMs = Property(float, _get_last_step_ms, notify=changed)  # noqa: N815

    def _load_assets(self) -> None:
        if not self._source:
            return
        base = local_path(self._source)
        pos_file = base.with_name(base.name + "_position.bin")
        meta_file = base.with_name(base.name + "_meta.json")
        if not pos_file.is_file() or not meta_file.is_file():
            LOG.error("[avatar] qq3d gown geometry missing: %s", base)
            MISSING.append(str(base))
            return

        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        self._n_rings = int(meta["n_rings"])
        self._n_theta = int(meta["n_theta"])
        self._n_gown = self._n_rings * self._n_theta
        self._bodice_rows = int(meta["bodice_rows"])
        self._pin_rows = min(13, max(1, self._bodice_rows - 2))
        self._slit_row = int(meta["slit_start_row"])
        self._strap_arch = int(meta.get("strap_arch", 0))
        self._strap_width = int(meta.get("strap_width", 0))
        self._strap_verts = int(meta.get("strap_verts", 0))
        self._strap_front_cols = [int(c) for c in meta.get("strap_front_cols", [])]
        self._strap_back_cols = [int(c) for c in meta.get("strap_back_cols", [])]
        self._bodice_bones = [int(x) for x in meta["bodice_bones"]]
        self._joint_names = [str(x) for x in meta["joint_names"]]

        self._rest_pos = np.fromfile(pos_file, np.float32).reshape(-1, 3)
        self._rest_nrm = np.fromfile(
            base.with_name(base.name + "_normal.bin"), np.float32
        ).reshape(-1, 3)
        self._uv = np.fromfile(
            base.with_name(base.name + "_uv.bin"), np.float32
        ).reshape(-1, 2)
        self._veil = np.fromfile(
            base.with_name(base.name + "_veil.bin"), np.float32
        ).reshape(-1, 2)
        self._rest_curv = (
            self._veil[: self._n_gown, 1].reshape(self._n_rings, self._n_theta).copy()
        )
        r_idx = np.arange(self._n_rings, dtype=np.float32)[:, None]
        t_fade = np.clip((r_idx - (self._pin_rows - 2)) / 5.0, 0.0, 1.0)
        self._upper_curv_mask = (1.0 - t_fade).astype(np.float32)

        # Normalized skirt fraction (0 above waist, 1 at hem) for radial buoyancy
        vf_ring = np.clip(
            (np.arange(self._n_rings, dtype=np.float32) - self._pin_rows)
            / max(self._n_rings - 1 - self._pin_rows, 1),
            0.0,
            1.0,
        )
        self._skirt_v_frac = np.repeat(vf_ring, self._n_theta)
        th_ring = np.linspace(0.0, 2.0 * math.pi, self._n_theta, endpoint=False, dtype=np.float32)
        self._theta_arr = np.tile(th_ring, self._n_rings)

        self._index_bytes = base.with_name(base.name + "_index.bin").read_bytes()
        self._bodice_si = (
            np.fromfile(base.with_name(base.name + "_bodice_skinIndex.bin"), np.float32)
            .reshape(-1, 4)
            .astype(np.int32)
        )
        self._bodice_sw = np.fromfile(
            base.with_name(base.name + "_bodice_skinWeight.bin"), np.float32
        ).reshape(-1, 4)
        self._inv_bind = np.fromfile(
            base.with_name(base.name + "_inv_bind.bin"), np.float32
        ).reshape(-1, 4, 4)

        n_br = self._bodice_rows * self._n_theta
        if self._strap_verts > 0:
            self._skin_src_pos = np.concatenate(
                [self._rest_pos[:n_br], self._rest_pos[self._n_gown :]], axis=0
            )
        else:
            self._skin_src_pos = self._rest_pos[:n_br]

        self._v_count = len(self._rest_pos)
        self._build_grid_rest_lengths()

        self._p = self._rest_pos.copy()
        self._p_prev = self._rest_pos.copy()
        self._vbuf = np.zeros((self._v_count, 10), dtype=np.float32)
        self._vbuf[:, 0:3] = self._rest_pos
        self._vbuf[:, 3:6] = self._rest_nrm
        self._vbuf[:, 6:8] = self._uv
        self._vbuf[:, 8:10] = self._veil

        self.clear()
        self.setVertexData(QByteArray(self._vbuf.tobytes()))
        self.setStride(40)
        self.addAttribute(_A.Semantic.PositionSemantic, 0, _A.ComponentType.F32Type)
        self.addAttribute(_A.Semantic.NormalSemantic, 12, _A.ComponentType.F32Type)
        self.addAttribute(_A.Semantic.TexCoord0Semantic, 24, _A.ComponentType.F32Type)
        self.addAttribute(_A.Semantic.TexCoord1Semantic, 32, _A.ComponentType.F32Type)
        self.setIndexData(QByteArray(self._index_bytes))
        self.addAttribute(_A.Semantic.IndexSemantic, 0, _A.ComponentType.U32Type)
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setBounds(QVector3D(-2.0, -0.5, -2.0), QVector3D(2.0, 2.5, 2.0))
        self.update()
        self._loaded = True
        self._initialized = False

    def _build_grid_rest_lengths(self) -> None:
        nr, nt = self._n_rings, self._n_theta
        sr = self._pin_rows - 1
        slit_rel = self._slit_row - sr
        rg = self._rest_pos[: self._n_gown].reshape(nr, nt, 3)[sr:]

        w = np.ones((nr, nt), dtype=np.float32)
        w[: self._pin_rows, :] = 0.0
        n_guide = max(1, self._bodice_rows - self._pin_rows)
        for gi in range(n_guide):
            ri = self._pin_rows + gi
            if ri < nr:
                # Smoothly release from waist pin (row 11) across hip/glute yoke (rows 12..16)
                w[ri, :] = (gi + 1) / (n_guide + 1)
        self._w_grid = w[sr:]

        self._rl_warp_even = np.linalg.norm(rg[1::2] - rg[0:-1:2], axis=-1).astype(np.float32)
        self._rl_warp_odd = np.linalg.norm(rg[2::2] - rg[1:-1:2], axis=-1).astype(np.float32)

        self._rl_weft_even = np.linalg.norm(
            rg[1:, 1::2] - rg[1:, 0:-1:2], axis=-1
        ).astype(np.float32)
        self._rl_weft_odd = np.linalg.norm(
            rg[1:, 2::2] - rg[1:, 1:-1:2], axis=-1
        ).astype(np.float32)
        self._rl_yoke_seam = np.linalg.norm(
            rg[1:slit_rel, 0] - rg[1:slit_rel, -1], axis=-1
        ).astype(np.float32)

        self._rl_shear_a = np.linalg.norm(rg[1:, 1:] - rg[:-1, :-1], axis=-1).astype(np.float32)
        self._rl_shear_b = np.linalg.norm(rg[1:, :-1] - rg[:-1, 1:], axis=-1).astype(np.float32)

        # Hip-anchored silk warp tether (LRA from lower hip ring so torso lean + wide leg lunges
        # in Salsa/Wave never yank the skirt off an outstretched leg!)
        hip_rel = max(0, self._bodice_rows - 1 - sr)
        seg_warp = np.linalg.norm(rg[hip_rel + 1 :] - rg[hip_rel:-1], axis=-1).astype(np.float32)
        self._rl_tether = (np.cumsum(seg_warp, axis=0) * 1.075).astype(np.float32)

        # Disjoint stride-4 skip-2 weft & warp bending springs prevent 180-deg circumferential
        # Z-pleats or horizontal knee shelves while staying slack on soft ripples (ratio >= 0.72)
        self._rl_weft2 = [
            (
                off,
                np.linalg.norm(rg[1:, off + 2 :: 4] - rg[1:, off:-2:4], axis=-1).astype(np.float32),
            )
            for off in range(4)
        ]
        self._rl_warp2 = [
            (
                off,
                np.linalg.norm(rg[off + 2 :: 4] - rg[off:-2:4], axis=-1).astype(np.float32),
            )
            for off in range(4)
        ]

        # Unilateral (stretch-only, k_comp=0) skip-4 weft chords stop bubblegum hoop expansion
        # while offering zero resistance to soft inward silk folding and rippling
        self._rl_weft4 = []
        for off in range(4):
            rl4 = (
                np.linalg.norm(rg[1:, off + 4 :: 4] - rg[1:, off:-4:4], axis=-1) * 1.085
            ).astype(np.float32)
            self._rl_weft4.append((off, rl4))

    def _bind_bones(self) -> bool:
        if self._target_node is None:
            return False
        if self._bones_bound:
            return True
        needed = set(COLLIDER_BONE_NAMES)
        for j in self._bodice_bones:
            needed.add(self._joint_names[j])
        for name in needed:
            self._bone_nodes[name] = _find_child(self._target_node, name)
        self._bones_bound = self._bone_nodes.get("CC_Base_Pelvis") is not None
        return self._bones_bound

    def _bone_pos(self, name: str) -> np.ndarray | None:
        node = self._bone_nodes.get(name)
        if node is None:
            return None
        v = node.property("scenePosition")
        if isinstance(v, QVector3D):
            return np.array([v.x(), v.y(), v.z()], dtype=np.float32)
        return None

    def _eval_skinned_pins(self) -> tuple[np.ndarray, np.ndarray | None] | None:
        """Evaluate world-space skinned positions for bodice rows AND 3D shoulder strap arch."""
        nt, br = self._n_theta, self._bodice_rows
        skin_mats: dict[int, np.ndarray] = {}
        for j in self._bodice_bones:
            node = self._bone_nodes.get(self._joint_names[j])
            m = _mat4_row_major(node)
            if m is None:
                return None
            skin_mats[j] = m @ self._inv_bind[j]

        n_pts = len(self._skin_src_pos)
        pts_h = np.concatenate([self._skin_src_pos, np.ones((n_pts, 1), dtype=np.float32)], axis=1)
        out = np.zeros((n_pts, 3), dtype=np.float32)
        for slot in range(4):
            w = self._bodice_sw[:, slot : slot + 1]
            j_arr = self._bodice_si[:, slot]
            for j in self._bodice_bones:
                sel = j_arr == j
                if sel.any():
                    out[sel] += (pts_h[sel] @ skin_mats[j].T)[:, :3] * w[sel]

        n_br = br * nt
        bodice_pins = out[:n_br].reshape(br, nt, 3)
        strap_pins = out[n_br:] if self._strap_verts > 0 else None
        return bodice_pins, strap_pins

    def _bone_mat(self, name: str) -> np.ndarray | None:
        return _mat4_row_major(self._bone_nodes.get(name))

    def _build_colliders(self) -> ColliderBatch:
        return build_collider_batch(self._bone_pos, self._bone_mat)

    def _compute_gown_normals_and_curv(self, p_grid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        slit = self._slit_row
        dp_r = np.empty_like(p_grid)
        dp_r[0] = p_grid[1] - p_grid[0]
        dp_r[-1] = p_grid[-1] - p_grid[-2]
        dp_r[1:-1] = 0.5 * (p_grid[2:] - p_grid[:-2])

        dp_t = np.roll(p_grid, -1, axis=1) - np.roll(p_grid, 1, axis=1)
        dp_t[slit:, 0] = p_grid[slit:, 1] - p_grid[slit:, 0]
        dp_t[slit:, -1] = p_grid[slit:, -1] - p_grid[slit:, -2]

        nrm = np.cross(dp_r, dp_t)
        pelvis = self._bone_pos("CC_Base_Pelvis")
        spine2 = self._bone_pos("CC_Base_Spine02")
        if pelvis is not None:
            center_x = 0.5 * (pelvis[0] + (spine2[0] if spine2 is not None else pelvis[0]))
            center_z = 0.5 * (pelvis[2] + (spine2[2] if spine2 is not None else pelvis[2]))
            rad = np.empty_like(p_grid[: self._bodice_rows])
            rad[:, :, 0] = p_grid[: self._bodice_rows, :, 0] - center_x
            rad[:, :, 1] = 0.0
            rad[:, :, 2] = p_grid[: self._bodice_rows, :, 2] - center_z
            if float(np.sum(nrm[: self._bodice_rows] * rad)) < 0.0:
                nrm = -nrm

        nrm /= np.maximum(np.sqrt(np.sum(nrm * nrm, axis=2, keepdims=True)), 1e-6)
        # Two-pass shading-only normal smoothing (geometry untouched): folds read as soft rolling
        # liquid silk instead of paper-sharp facets, with zero buckling of the cloth itself
        for _ in range(2):
            sm = nrm.copy()
            sm[1:-1] += 0.5 * (nrm[:-2] + nrm[2:])
            sm_t = 0.5 * (np.roll(nrm, 1, axis=1) + np.roll(nrm, -1, axis=1))
            sm_t[slit:, 0] = nrm[slit:, 0]
            sm_t[slit:, -1] = nrm[slit:, -1]
            sm[self._pin_rows :] += sm_t[self._pin_rows :]
            nrm = sm / np.maximum(np.sqrt(np.sum(sm * sm, axis=2, keepdims=True)), 1e-6)

        lap_t = np.roll(p_grid, -1, axis=1) + np.roll(p_grid, 1, axis=1) - 2.0 * p_grid
        lap_t[slit:, 0] = 0.0
        lap_t[slit:, -1] = 0.0
        curv_live = np.clip(np.sqrt(np.sum(lap_t * lap_t, axis=2)) * 82.0, 0.0, 1.0)
        curv = np.maximum(curv_live, self._rest_curv * self._upper_curv_mask)
        return nrm, curv

    def _compute_strap_normals(self, s_pts: np.ndarray) -> np.ndarray:
        sg = s_pts.reshape(self._strap_arch, self._strap_width, 3)
        da = np.empty_like(sg)
        da[0] = sg[1] - sg[0]
        da[-1] = sg[-1] - sg[-2]
        da[1:-1] = 0.5 * (sg[2:] - sg[:-2])
        dw = np.empty_like(sg)
        dw[:, 0] = sg[:, 1] - sg[:, 0]
        dw[:, -1] = sg[:, -1] - sg[:, -2]
        dw[:, 1:-1] = 0.5 * (sg[:, 2:] - sg[:, :-2])
        sn = np.cross(dw, da)
        pelvis = self._bone_pos("CC_Base_Pelvis")
        spine2 = self._bone_pos("CC_Base_Spine02")
        up_ref = (spine2 - pelvis) if (pelvis is not None and spine2 is not None) else None
        if up_ref is None or float(np.linalg.norm(up_ref)) < 1e-4:
            up_ref = np.array([0.0, 1.0, 0.0], dtype=np.float32)
        else:
            up_ref = up_ref / float(np.linalg.norm(up_ref))
        # Orient the entire continuous strap patch consistently outward as ONE manifold from its
        # shoulder-top crest (never flip per-vertex across dot==0 on vertical chest/back walls!)
        crest_n = sn[self._strap_arch // 2].mean(axis=0)
        if float(np.dot(crest_n, up_ref)) < 0.0:
            sn = -sn
        sn /= np.maximum(np.sqrt(np.sum(sn * sn, axis=2, keepdims=True)), 1e-6)
        return sn.reshape(-1, 3)

    def _blend_strap_root_normals(
        self,
        gown_pts: np.ndarray,
        gown_nrm: np.ndarray,
        strap_pts: np.ndarray,
        strap_nrm: np.ndarray,
    ) -> np.ndarray:
        """Weld shoulder drape normals tangentially into exact matched Row 0 columns."""
        sa, sw = self._strap_arch, self._strap_width
        sg = strap_pts.reshape(sa, sw, 3)
        sn = strap_nrm.reshape(sa, sw, 3).copy()
        row0_p = gown_pts[: self._n_theta]
        row0_n = gown_nrm[0]
        use_exact = (
            len(self._strap_front_cols) == sw and len(self._strap_back_cols) == sw
        )
        pairs = (
            ((0, 1, self._strap_front_cols), (sa - 1, -1, self._strap_back_cols))
            if use_exact
            else ((0, 1, None), (sa - 1, -1, None))
        )
        for root_ai, step_dir, cols in pairs:
            if cols is None:
                d2 = np.sum((sg[root_ai, :, None, :] - row0_p[None, :, :]) ** 2, axis=-1)
                col_idx = np.argmin(d2, axis=1)
            else:
                col_idx = np.asarray(cols, dtype=np.int32)
            # Average boundary normals directly onto BOTH Row 0 and strap root
            for wi, ci in enumerate(col_idx):
                avg_n = row0_n[ci] + sn[root_ai, wi]
                nlen = float(np.linalg.norm(avg_n))
                if nlen > 1e-6:
                    avg_n = avg_n / nlen
                    row0_n[ci] = avg_n
                    sn[root_ai, wi] = avg_n
            target_n = row0_n[col_idx]
            for k, w in ((1, 0.55), (2, 0.25)):
                ai = root_ai + step_dir * k
                sn[ai] = sn[ai] * (1.0 - w) + target_n * w
        sn /= np.maximum(np.sqrt(np.sum(sn * sn, axis=2, keepdims=True)), 1e-6)
        return sn.reshape(-1, 3)

    def _run_constraints(
        self,
        gown_flat: np.ndarray,
        bodice_pins: np.ndarray,
        colliders: ColliderBatch,
        iters: int,
    ) -> None:
        nr, nt = self._n_rings, self._n_theta
        pr = self._pin_rows
        sr = pr - 1
        slit_rel = self._slit_row - sr

        pg_full = gown_flat.reshape(nr, nt, 3)
        pg = pg_full[sr:]
        wg = self._w_grid
        free_slice = gown_flat[pr * nt :]

        for _ in range(iters):
            pg_full[:pr] = bodice_pins[:pr]
            # Softly guide hip/glute yoke (rows pr..bodice_rows-1) so Wave/Salsa hip thrusts
            # never slip the skirt off her glutes while keeping lower skirt 100% free silk
            n_guide = len(bodice_pins) - pr
            for gi in range(n_guide):
                ri = pr + gi
                pin_w = 0.68 * ((1.0 - gi / max(n_guide, 1)) ** 1.35)
                pg_full[ri] = (1.0 - pin_w) * pg_full[ri] + pin_w * bodice_pins[ri]

            _constrain_grid_slices(
                pg[0:-1:2], pg[1::2], self._rl_warp_even, wg[0:-1:2], wg[1::2], 0.94, 0.16
            )
            _constrain_grid_slices(
                pg[1:-1:2], pg[2::2], self._rl_warp_odd, wg[1:-1:2], wg[2::2], 0.94, 0.16
            )
            _constrain_grid_slices(
                pg[1:, 0:-1:2],
                pg[1:, 1::2],
                self._rl_weft_even,
                wg[1:, 0:-1:2],
                wg[1:, 1::2],
                0.64,
                0.05,
            )
            _constrain_grid_slices(
                pg[1:, 1:-1:2],
                pg[1:, 2::2],
                self._rl_weft_odd,
                wg[1:, 1:-1:2],
                wg[1:, 2::2],
                0.64,
                0.05,
            )
            _constrain_grid_slices(
                pg[1:slit_rel, -1],
                pg[1:slit_rel, 0],
                self._rl_yoke_seam,
                wg[1:slit_rel, -1],
                wg[1:slit_rel, 0],
                0.84,
                0.06,
            )
            _constrain_grid_slices(
                pg[:-1, :-1], pg[1:, 1:], self._rl_shear_a, wg[:-1, :-1], wg[1:, 1:], 0.22, 0.0
            )
            _constrain_grid_slices(
                pg[:-1, 1:], pg[1:, :-1], self._rl_shear_b, wg[:-1, 1:], wg[1:, :-1], 0.22, 0.0
            )
            for off, rl2 in self._rl_weft2:
                _constrain_grid_slices(
                    pg[1:, off:-2:4],
                    pg[1:, off + 2 :: 4],
                    rl2,
                    wg[1:, off:-2:4],
                    wg[1:, off + 2 :: 4],
                    0.16,
                    0.34,
                )
            for off, rlw2 in self._rl_warp2:
                _constrain_grid_slices(
                    pg[off:-2:4],
                    pg[off + 2 :: 4],
                    rlw2,
                    wg[off:-2:4],
                    wg[off + 2 :: 4],
                    0.22,
                    0.24,
                )
            for off, rl4 in self._rl_weft4:
                _constrain_grid_slices(
                    pg[1:, off:-4:4],
                    pg[1:, off + 4 :: 4],
                    rl4,
                    wg[1:, off:-4:4],
                    wg[1:, off + 4 :: 4],
                    0.48,
                    0.0,
                )

            # Long-Range Attachment (LRA) anchored to lower hip ring `bodice_pins[-1]`
            hip_rel = max(0, len(bodice_pins) - 1 - sr)
            anchor = bodice_pins[-1][None, :, :]
            d_anc = pg[hip_rel + 1 :] - anchor
            dist_anc = np.sqrt(np.sum(d_anc * d_anc, axis=-1, keepdims=True))
            max_anc = self._rl_tether[..., None]
            over_anc = dist_anc > max_anc
            if over_anc.any():
                pg[hip_rel + 1 :] = np.where(
                    over_anc,
                    anchor + d_anc * (max_anc / np.maximum(dist_anc, 1e-6)),
                    pg[hip_rel + 1 :],
                )

            avg_t = 0.5 * (np.roll(pg[2:], -1, axis=1) + np.roll(pg[2:], 1, axis=1))
            avg_t[slit_rel - 2 :, 0] = pg[slit_rel:, 0]
            avg_t[slit_rel - 2 :, -1] = pg[slit_rel:, -1]
            pg[2:] = 0.99 * pg[2:] + 0.01 * avg_t

            solve_colliders_vectorized(free_slice, colliders)
            free_slice[:, 1] = np.maximum(free_slice[:, 1], 0.035)
            pg_full[:pr] = bodice_pins[:pr]

        # Final post-smoothing collision clamp so zero pelvis/thigh/knee/glute poke-through remains
        solve_colliders_vectorized(free_slice, colliders)

    def _initialize_pose(self, fig_mat: np.ndarray) -> None:
        ones = np.ones((self._v_count, 1), dtype=np.float32)
        world = (np.concatenate([self._rest_pos, ones], axis=1) @ fig_mat.T)[:, :3]

        # Align initial free skirt with live pelvis yaw + pelvis/knee/ankle centerline offset so
        # resetting during a contrapposto weight-shift or turn never spears through a shifted knee!
        pelvis_pos = self._bone_pos("CC_Base_Pelvis")
        pelvis_m = self._bone_mat("CC_Base_Pelvis")
        if pelvis_pos is not None and pelvis_m is not None:
            bind_pelv = (np.array([[0.0, 1.05, 0.0, 1.0]], np.float32) @ fig_mat.T)[0, :3]
            dp_pelv = pelvis_pos - bind_pelv
            lc, rc = self._bone_pos("CC_Base_L_Calf"), self._bone_pos("CC_Base_R_Calf")
            lf, rf = self._bone_pos("CC_Base_L_Foot"), self._bone_pos("CC_Base_R_Foot")
            dp_knee = dp_pelv.copy()
            if lc is not None and rc is not None:
                bind_k = (np.array([[0.0, 0.567, -0.025, 1.0]], np.float32) @ fig_mat.T)[0, :3]
                dp_knee = 0.5 * (lc + rc) - bind_k
            dp_foot = dp_knee.copy()
            if lf is not None and rf is not None:
                bind_f = (np.array([[0.0, 0.095, -0.045, 1.0]], np.float32) @ fig_mat.T)[0, :3]
                dp_foot = 0.5 * (lf + rf) - bind_f

            # Yaw difference between figure forward and live pelvis forward
            fig_f = fig_mat[:3, 2]
            pelv_f = pelvis_m[:3, 2]
            yaw = math.atan2(
                float(fig_f[2] * pelv_f[0] - fig_f[0] * pelv_f[2]),
                float(fig_f[0] * pelv_f[0] + fig_f[2] * pelv_f[2]),
            )
            ca, sa = math.cos(yaw), math.sin(yaw)
            rx = world[: self._n_gown, 0] - bind_pelv[0]
            rz = world[: self._n_gown, 2] - bind_pelv[2]
            world[: self._n_gown, 0] = bind_pelv[0] + ca * rx + sa * rz
            world[: self._n_gown, 2] = bind_pelv[2] - sa * rx + ca * rz

            ry = self._rest_pos[: self._n_gown, 1]
            t_hi = np.clip((1.05 - ry) / 0.48, 0.0, 1.0)[:, None]
            t_lo = np.clip((0.57 - ry) / 0.47, 0.0, 1.0)[:, None]
            shift_xz = (1.0 - t_hi) * dp_pelv[None, :] + t_hi * (
                (1.0 - t_lo) * dp_knee[None, :] + t_lo * dp_foot[None, :]
            )
            world[: self._n_gown, 0] += shift_xz[:, 0]
            world[: self._n_gown, 2] += shift_xz[:, 2]
            world[: self._n_gown, 1] += dp_pelv[1] * (1.0 - 0.5 * t_lo[:, 0])

        self._p = world.copy()
        self._p_prev = world.copy()
        self._prev_fig_mat = fig_mat.copy()
        skinned = self._eval_skinned_pins()
        if skinned is not None:
            bodice_pins, strap_pins = skinned
            pg = self._p[: self._n_gown].reshape(self._n_rings, self._n_theta, 3)
            pg[: self._bodice_rows] = bodice_pins
            if strap_pins is not None:
                self._p[self._n_gown :] = strap_pins
            colliders = self._build_colliders()
            self._run_constraints(self._p[: self._n_gown], bodice_pins, colliders, iters=18)
            self._p_prev = self._p.copy()
        self._prev_arm_pts.clear()
        self._arm_vel.clear()
        self._fig_vel = np.zeros(3, dtype=np.float32)
        self._prev_pelvis_fwd = None
        self._initialized = True

    @Slot()
    def resetCloth(self) -> None:
        """Snap cloth cleanly to current live skeleton rest drape."""
        self._initialized = False
        fig_mat = _mat4_row_major(self._target_node)
        if fig_mat is not None and self._bind_bones():
            self._initialize_pose(fig_mat)
            self._upload(fig_mat)

    @Slot(float, float, float, float)
    def step(self, dt: float, sim_time: float, energy: float = 0.0, speak: float = 0.0) -> None:
        """Advance live underwater cloth simulation by `dt` seconds and upload geometry."""
        if not self._loaded or self._target_node is None:
            return
        t0 = time.perf_counter()
        if not self._bind_bones():
            return
        fig_mat = _mat4_row_major(self._target_node)
        if fig_mat is None or abs(float(np.linalg.det(fig_mat[:3, :3]))) < 1e-8:
            return

        if not self._initialized:
            self._initialize_pose(fig_mat)

        fig_step = np.zeros(3, dtype=np.float32)
        if self._prev_fig_mat is not None:
            delta_pos = float(np.linalg.norm(fig_mat[:3, 3] - self._prev_fig_mat[:3, 3]))
            dot_fwd = float(np.dot(fig_mat[:3, 2], self._prev_fig_mat[:3, 2]))
            if delta_pos > 0.35 or dot_fwd < 0.70:
                rel = fig_mat @ np.linalg.inv(self._prev_fig_mat)
                ones = np.ones((self._v_count, 1), dtype=np.float32)
                self._p = (np.concatenate([self._p, ones], axis=1) @ rel.T)[:, :3]
                self._p_prev = (np.concatenate([self._p_prev, ones], axis=1) @ rel.T)[:, :3]
                self._prev_arm_pts.clear()
            else:
                fig_step = (fig_mat[:3, 3] - self._prev_fig_mat[:3, 3]).astype(np.float32)
                if float(np.dot(fig_step, fig_step)) > 1e-10:
                    # Added-mass boundary water carries a fraction of her step directly so the
                    # skirt drifts gently behind her underwater instead of streaming out like a flag
                    carry = (1.0 - (1.0 - WALK_STEP_CARRY) * self._skirt_v_frac)[:, None]
                    shift = carry * fig_step[None, :]
                    self._p[: self._n_gown] += shift
                    self._p_prev[: self._n_gown] += shift
        self._prev_fig_mat = fig_mat.copy()

        dt = max(0.0, min(float(dt), 0.05))
        if dt <= 1e-6:
            self._upload(fig_mat)
            return
        # Water around her is partly carried along as she walks, so the skirt drifts behind
        # softly instead of streaming out like a flag in wind
        self._fig_vel = 0.7 * self._fig_vel + 0.3 * np.clip(fig_step / dt, -3.0, 3.0)

        skinned = self._eval_skinned_pins()
        if skinned is None:
            return
        bodice_pins, strap_pins = skinned
        if strap_pins is not None:
            self._p[self._n_gown :] = strap_pins
            self._p_prev[self._n_gown :] = strap_pins
        colliders = self._build_colliders()

        for jname in (
            "CC_Base_L_Hand",
            "CC_Base_R_Hand",
            "CC_Base_L_Forearm",
            "CC_Base_R_Forearm",
        ):
            pos = self._bone_pos(jname)
            if pos is not None:
                prev = self._prev_arm_pts.get(jname)
                if prev is not None:
                    v_arm = np.clip((pos - prev) / dt, -3.2, 3.2)
                    old = self._arm_vel.get(jname, np.zeros(3, dtype=np.float32))
                    self._arm_vel[jname] = 0.65 * old + 0.35 * v_arm
                else:
                    self._arm_vel[jname] = np.zeros(3, dtype=np.float32)
                self._prev_arm_pts[jname] = pos

        n_sub = 2 if dt > 0.04 else 1
        h = dt / n_sub
        nt, nr = self._n_theta, self._n_rings
        pelvis = self._bone_pos("CC_Base_Pelvis")
        if pelvis is None:
            pelvis = np.array([0.0, 1.07, 0.0], dtype=np.float32)
        spine2 = self._bone_pos("CC_Base_Spine02")
        pelvis_m = _mat4_row_major(self._bone_nodes.get("CC_Base_Pelvis"))
        fwd = pelvis_m[:3, 2] if pelvis_m is not None else np.array([0.0, 0.0, 1.0], np.float32)
        fwd = fwd / max(float(np.linalg.norm(fwd)), 1e-5)
        if self._prev_pelvis_fwd is not None:
            pf = self._prev_pelvis_fwd
            d_yaw = math.atan2(
                float(pf[2] * fwd[0] - pf[0] * fwd[2]),
                float(pf[0] * fwd[0] + pf[2] * fwd[2]),
            )
            if 1e-4 < abs(d_yaw) < 0.85:
                # Added-mass rotational wake carry keeps slit aligned over left leg during spins
                ang = (0.58 * (1.0 - 0.38 * self._skirt_v_frac)) * d_yaw
                ca, sa = np.cos(ang), np.sin(ang)
                for arr_p in (self._p[: self._n_gown], self._p_prev[: self._n_gown]):
                    rx = arr_p[:, 0] - pelvis[0]
                    rz = arr_p[:, 2] - pelvis[2]
                    arr_p[:, 0] = pelvis[0] + ca * rx + sa * rz
                    arr_p[:, 2] = pelvis[2] - sa * rx + ca * rz
        self._prev_pelvis_fwd = fwd.copy()

        en = max(0.0, min(1.0, float(energy)))
        spk = max(0.0, min(1.0, float(speak)))

        # Bow buoyancy kicks in on genuine forward lean (mx_QuickFormalBow peaks at +0.074m)
        bow_lean = 0.0
        if spine2 is not None:
            sp_off = spine2 - pelvis
            bow_lean = max(0.0, float(np.dot(sp_off, fwd)) - 0.025)

        # Wide-arm spellcasting halo current when hands sweep apart
        lh = self._prev_arm_pts.get("CC_Base_L_Hand")
        rh = self._prev_arm_pts.get("CC_Base_R_Hand")
        halo_amp = 0.0
        if lh is not None and rh is not None:
            span = float(np.linalg.norm(lh - rh))
            halo_amp = max(0.0, min(1.0, (span - 0.78) / 0.45)) * 0.28

        gown_p = self._p[: self._n_gown]
        gown_prev = self._p_prev[: self._n_gown]
        # Zero radial push on waist/hips; buoyant A-line float begins smoothly below mid-thigh
        hip_clear = np.clip((self._skirt_v_frac - 0.34) / 0.66, 0.0, 1.0)
        rad_buoy_w = (0.14 + halo_amp * 0.68) * (hip_clear[:, None] ** 1.5)
        r_target = 0.272 + 0.46 * halo_amp

        for _sub in range(n_sub):
            nrm_grid, _ = self._compute_gown_normals_and_curv(gown_p.reshape(nr, nt, 3))
            nrm_flat = nrm_grid.reshape(-1, 3)

            vel = (gown_p - gown_prev) / h
            rel_p = gown_p - pelvis[None, :]
            rad_xz = rel_p.copy()
            rad_xz[:, 1] = 0.0
            r_len = np.maximum(np.sqrt(np.sum(rad_xz * rad_xz, axis=1, keepdims=True)), 1e-4)
            u_rad = rad_xz / r_len

            # Dreamy 300-Oracle slow-motion underwater cadence: pure m>=2 circumferential harmonics
            # so ripples travel 360-deg around the hem with zero net lateral drift or flag flare!
            ph = sim_time * 0.44
            swirl_amp = (0.068 + 0.030 * spk + 0.040 * en) * self._skirt_v_frac
            w_rad = 0.58 * np.sin(
                self._theta_arr * 2.0 - ph * 1.05 + rel_p[:, 1] * 3.0
            ) + 0.42 * np.cos(self._theta_arr * 3.0 + ph * 0.82 - rel_p[:, 1] * 2.3)
            w_tan = 0.42 * np.cos(self._theta_arr * 2.0 - ph * 0.88) + 0.32 * np.sin(
                self._theta_arr * 4.0 + ph * 1.12
            )
            v_water = np.empty_like(gown_p)
            v_water[:, 0] = swirl_amp * (u_rad[:, 0] * w_rad - u_rad[:, 2] * w_tan)
            v_water[:, 2] = swirl_amp * (u_rad[:, 2] * w_rad + u_rad[:, 0] * w_tan)
            v_water[:, 1] = swirl_amp * 0.34 * np.sin(self._theta_arr * 3.0 + ph * 1.18)
            v_water[:, 1] += 0.020 * spk + 0.020 * en
            v_water += WALK_CARRY * self._fig_vel[None, :]

            # Bounded radial underwater fullness: prevents inward collapse (<0.250m) without
            # inflating the open-slit panel outward into a flat umbrella/flag!
            rad_need = np.clip((r_target - r_len) / 0.055, -0.95, 1.0)
            v_water += u_rad * (rad_buoy_w * rad_need)

            if bow_lean > 0.01:
                v_water[:, 1] += 0.85 * bow_lean * self._skirt_v_frac
                v_water -= fwd[None, :] * (0.80 * bow_lean * self._skirt_v_frac[:, None])

            for jname, v_arm in self._arm_vel.items():
                arm_p = self._prev_arm_pts.get(jname)
                if arm_p is None or float(np.dot(v_arm, v_arm)) < 0.01:
                    continue
                d2 = np.sum((gown_p - arm_p[None, :]) ** 2, axis=1)
                falloff = np.exp(-d2 / 0.055)[:, None] * 0.09
                v_eddy = v_arm.copy()
                v_eddy[1] = min(float(v_eddy[1]), 0.05)  # never yank skirt hem vertically upward!
                v_water += falloff * v_eddy[None, :]

            v_rel = vel - v_water
            vn_mag = np.sum(v_rel * nrm_flat, axis=1, keepdims=True)
            v_n = vn_mag * nrm_flat
            v_t = v_rel - v_n
            vel_new = v_water + v_n * math.exp(-3.6 * h) + v_t * math.exp(-1.55 * h)
            vel_new[:, 1] += -0.96 * h  # supple underwater silk drape weight (no thigh hike)

            spd = np.sqrt(np.sum(vel_new * vel_new, axis=1, keepdims=True))
            over = spd > 2.6
            if over.any():
                vel_new = np.where(over, vel_new * (2.6 / np.maximum(spd, 1e-5)), vel_new)

            gown_prev[:] = gown_p
            gown_p[:] = gown_p + vel_new * h
            p_before_col = gown_p.copy()
            self._run_constraints(gown_p, bodice_pins, colliders, iters=2)
            # Dampen radial velocity kick from hard collider projection so cloth glides smoothly
            # over moving knees/hips instead of popping outward like a stiff spring
            col_delta = gown_p - p_before_col
            gown_prev[:] += 0.42 * col_delta

        self._upload(fig_mat)
        self._last_step_ms = (time.perf_counter() - t0) * 1000.0

    def _upload(self, fig_mat: np.ndarray) -> None:
        inv_fig = np.linalg.inv(fig_mat).astype(np.float32)
        p_grid = self._p[: self._n_gown].reshape(self._n_rings, self._n_theta, 3)
        gown_nrm, gown_curv = self._compute_gown_normals_and_curv(p_grid)

        if self._strap_verts > 0:
            strap_pts = self._p[self._n_gown :]
            strap_nrm = self._compute_strap_normals(strap_pts)
            if self._strap_front_cols and self._strap_back_cols:
                strap_nrm = self._blend_strap_root_normals(
                    self._p[: self._n_gown], gown_nrm, strap_pts, strap_nrm
                )
            all_nrm = np.concatenate([gown_nrm.reshape(-1, 3), strap_nrm], axis=0)
            all_curv = np.concatenate(
                [gown_curv.reshape(-1), self._veil[self._n_gown :, 1]], axis=0
            )
        else:
            all_nrm = gown_nrm.reshape(-1, 3)
            all_curv = gown_curv.reshape(-1)

        ones = np.ones((self._v_count, 1), dtype=np.float32)
        local_pos = (np.concatenate([self._p, ones], axis=1) @ inv_fig.T)[:, :3]
        inv_rot = inv_fig[:3, :3]
        local_nrm = all_nrm @ inv_rot.T
        local_nrm /= np.maximum(np.sqrt(np.sum(local_nrm * local_nrm, axis=1, keepdims=True)), 1e-6)

        self._vbuf[:, 0:3] = local_pos
        self._vbuf[:, 3:6] = local_nrm
        self._vbuf[:, 6:8] = self._uv
        self._vbuf[:, 8] = self._veil[:, 0]
        self._vbuf[:, 9] = all_curv

        self.setVertexData(QByteArray(self._vbuf.tobytes()))
        self.update()

    def diagnostics(self) -> dict[str, Any]:
        if not self._loaded or len(self._p) == 0:
            return {"loaded": False}
        nt = self._n_theta
        hem = self._p[self._n_gown - nt : self._n_gown]
        pelvis = self._bone_pos("CC_Base_Pelvis")
        cx, cy, cz = (float(hem[:, i].mean()) for i in range(3))
        px = float(pelvis[0]) if pelvis is not None else 0.0
        pz = float(pelvis[2]) if pelvis is not None else 0.0
        rad = float(np.sqrt((hem[:, 0] - px) ** 2 + (hem[:, 2] - pz) ** 2).mean())
        return {
            "loaded": True,
            "initialized": self._initialized,
            "step_ms": round(self._last_step_ms, 3),
            "hem_center_xyz": (round(cx, 4), round(cy, 4), round(cz, 4)),
            "pelvis_xz": (round(px, 4), round(pz, 4)),
            "hem_rel_dx": round(cx - px, 4),
            "hem_rel_dz": round(cz - pz, 4),
            "hem_mean_radius": round(rad, 4),
        }
