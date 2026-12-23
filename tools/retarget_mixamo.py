"""Retarget all 47 Mixamo FBX animations onto Ellah and rebuild Qt Quick 3D assets.

Pipeline:
1. Back up ``avatar/ellah-anim.glb`` -> ``avatar/ellah-anim.backup.glb`` if needed.
2. Read every ``*.fbx`` clip under ``avatar/mixamo/`` using ``tools/fbx_reader.py``.
3. Calibrate Ellah's ~30 deg A-pose arms (and minor thigh pose delta) onto Mixamo's
   T-pose skeleton top-down, then transfer world-space joint rotations onto Ellah's
   ``CC_Base_*`` skeleton with root drift removal and foot grounding.
4. Append all retargeted clips to ``avatar/ellah-anim.glb`` alongside the 8 original clips.
5. Run ``pyside6-balsam.exe`` -> apply ``convert.disable_timelines`` +
   ``convert.fill_missing_tracks`` -> install ``animations/*.qad`` + ``Ellah_anim.qml``
   -> splice updated ``Timeline`` blocks into ``arelis/assets/qq3d/Ellah_aether.qml``.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

try:
    from scipy.spatial.transform import Rotation
except ImportError:  # optional offline retargeting tool dependency
    Rotation = None  # type: ignore[assignment,misc]

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from arelis.ui.persona_face import qq3d_model  # noqa: E402
from arelis.ui.persona_q3d import convert  # noqa: E402
from tools.fbx_reader import (  # noqa: E402
    FBXClip,
    evaluate_clip_frames,
    evaluate_skeleton,
    load_fbx_clip,
)

GLB_PATH = REPO_ROOT / "avatar" / "ellah-anim.glb"
GLB_BACKUP_PATH = REPO_ROOT / "avatar" / "ellah-anim.backup.glb"
MIXAMO_DIR = REPO_ROOT / "avatar" / "mixamo"
ASSETS_QQ3D_DIR = REPO_ROOT / "arelis" / "assets" / "qq3d"
BALSAM_EXE = REPO_ROOT / ".venv" / "Scripts" / "pyside6-balsam.exe"

SAMPLE_FPS = 30.0
IN_PLACE_CLIPS = frozenset(
    {"mx_FemaleWalk", "mx_WalkingTurn180", "mx_LeftTurn", "mx_RightTurn"}
)


def _build_bone_map() -> dict[str, str]:
    bmap = {
        "CC_Base_Hip": "mixamorig:Hips",
        "CC_Base_Waist": "mixamorig:Spine",
        "CC_Base_Spine01": "mixamorig:Spine1",
        "CC_Base_Spine02": "mixamorig:Spine2",
        "CC_Base_NeckTwist01": "mixamorig:Neck",
        "CC_Base_Head": "mixamorig:Head",
    }
    finger_map = {
        "Thumb": "HandThumb",
        "Index": "HandIndex",
        "Mid": "HandMiddle",
        "Ring": "HandRing",
        "Pinky": "HandPinky",
    }
    for e_side, m_side in (("L", "Left"), ("R", "Right")):
        bmap[f"CC_Base_{e_side}_Clavicle"] = f"mixamorig:{m_side}Shoulder"
        bmap[f"CC_Base_{e_side}_Upperarm"] = f"mixamorig:{m_side}Arm"
        bmap[f"CC_Base_{e_side}_Forearm"] = f"mixamorig:{m_side}ForeArm"
        bmap[f"CC_Base_{e_side}_Hand"] = f"mixamorig:{m_side}Hand"
        bmap[f"CC_Base_{e_side}_Thigh"] = f"mixamorig:{m_side}UpLeg"
        bmap[f"CC_Base_{e_side}_Calf"] = f"mixamorig:{m_side}Leg"
        bmap[f"CC_Base_{e_side}_Foot"] = f"mixamorig:{m_side}Foot"
        bmap[f"CC_Base_{e_side}_ToeBase"] = f"mixamorig:{m_side}ToeBase"
        for e_f, m_f in finger_map.items():
            for idx in (1, 2, 3):
                bmap[f"CC_Base_{e_side}_{e_f}{idx}"] = f"mixamorig:{m_side}{m_f}{idx}"
    return bmap


BONE_MAP = _build_bone_map()

# Top-down calibration pairs aligning Ellah's A-pose arms and legs to Mixamo's T-pose.
# Feet are intentionally excluded: both rigs already represent flat soles in bind pose.
_CALIBRATION_CHAINS: tuple[tuple[str, str, str, str], ...] = (
    ("CC_Base_L_Upperarm", "CC_Base_L_Forearm", "mixamorig:LeftArm", "mixamorig:LeftForeArm"),
    ("CC_Base_L_Forearm", "CC_Base_L_Hand", "mixamorig:LeftForeArm", "mixamorig:LeftHand"),
    ("CC_Base_L_Hand", "CC_Base_L_Mid1", "mixamorig:LeftHand", "mixamorig:LeftHandMiddle1"),
    ("CC_Base_R_Upperarm", "CC_Base_R_Forearm", "mixamorig:RightArm", "mixamorig:RightForeArm"),
    ("CC_Base_R_Forearm", "CC_Base_R_Hand", "mixamorig:RightForeArm", "mixamorig:RightHand"),
    ("CC_Base_R_Hand", "CC_Base_R_Mid1", "mixamorig:RightHand", "mixamorig:RightHandMiddle1"),
    ("CC_Base_L_Thigh", "CC_Base_L_Calf", "mixamorig:LeftUpLeg", "mixamorig:LeftLeg"),
    ("CC_Base_R_Thigh", "CC_Base_R_Calf", "mixamorig:RightUpLeg", "mixamorig:RightLeg"),
)


def clean_clip_name(stem: str) -> str:
    """Convert an FBX filename stem into a unique, QML-safe ``mx_*`` identifier."""
    tokens = re.sub(r"[^A-Za-z0-9]+", " ", stem).strip().split()
    return "mx_" + "".join(t[0].upper() + t[1:] for t in tokens)


def _shortest_arc(v_from: np.ndarray, v_to: np.ndarray) -> Rotation:
    a = v_from / max(1e-12, float(np.linalg.norm(v_from)))
    b = v_to / max(1e-12, float(np.linalg.norm(v_to)))
    dot = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if dot > 1.0 - 1e-10:
        return Rotation.identity()
    if dot < -1.0 + 1e-10:
        axis = np.cross(a, np.array([0.0, 0.0, 1.0]))
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, np.array([0.0, 1.0, 0.0]))
        return Rotation.from_rotvec(np.pi * axis / np.linalg.norm(axis))
    cross = np.cross(a, b)
    quat = np.array([cross[0], cross[1], cross[2], 1.0 + dot], dtype=np.float64)
    return Rotation.from_quat(quat / np.linalg.norm(quat))


def read_glb(path: Path) -> tuple[dict[str, Any], bytearray]:
    """Read GLB v2 JSON dictionary and binary buffer payload."""
    raw = path.read_bytes()
    magic, ver, _ = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67 or ver != 2:
        raise ValueError(f"{path} is not a valid GLB v2 file")
    pos = 12
    json_dict: dict[str, Any] | None = None
    bin_buf = bytearray()
    while pos < len(raw):
        clen, ctype = struct.unpack_from("<II", raw, pos)
        payload = raw[pos + 8 : pos + 8 + clen]
        if ctype == 0x4E4F534A:
            json_dict = json.loads(payload.decode("utf-8"))
        elif ctype == 0x004E4942:
            bin_buf = bytearray(payload)
        pos += 8 + clen
    if json_dict is None:
        raise ValueError(f"{path} missing GLB JSON chunk")
    return json_dict, bin_buf


def write_glb(path: Path, gltf: dict[str, Any], bin_buf: bytearray) -> None:
    """Write a valid 4-byte aligned GLB v2 file."""
    while len(bin_buf) % 4 != 0:
        bin_buf.append(0)
    gltf["buffers"][0]["byteLength"] = len(bin_buf)
    json_bytes = bytearray(json.dumps(gltf, separators=(",", ":")).encode("utf-8"))
    while len(json_bytes) % 4 != 0:
        json_bytes.append(0x20)
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
    header = struct.pack("<III", 0x46546C67, 2, total)
    jhdr = struct.pack("<II", len(json_bytes), 0x4E4F534A)
    bhdr = struct.pack("<II", len(bin_buf), 0x004E4942)
    path.write_bytes(header + jhdr + json_bytes + bhdr + bin_buf)


class _EllahRig:
    """Precomputed hierarchy and calibrated T-pose rest frame for Ellah's glTF skeleton."""

    def __init__(self, nodes: list[dict[str, Any]]) -> None:
        self.nodes = nodes
        self.n = len(nodes)
        self.parent: list[int] = [-1] * self.n
        self.by_name: dict[str, int] = {}
        for i, node in enumerate(nodes):
            if "name" in node:
                self.by_name[node["name"]] = i
            for ch in node.get("children", []):
                self.parent[ch] = i

        self.order: list[int] = []
        roots = [i for i in range(self.n) if self.parent[i] < 0]
        stack = list(reversed(roots))
        while stack:
            idx = stack.pop()
            self.order.append(idx)
            for ch in reversed(nodes[idx].get("children", [])):
                stack.append(ch)

        self.local_t = [
            np.array(nd.get("translation", [0.0, 0.0, 0.0]), dtype=np.float64) for nd in nodes
        ]
        self.local_s = [
            np.array(nd.get("scale", [1.0, 1.0, 1.0]), dtype=np.float64) for nd in nodes
        ]
        self.cum_s: list[np.ndarray] = [np.ones(3, dtype=np.float64)] * self.n
        for idx in self.order:
            p = self.parent[idx]
            self.cum_s[idx] = self.cum_s[p] * self.local_s[idx] if p >= 0 else self.local_s[idx]
        self.bind_q = [
            Rotation.from_quat(nd.get("rotation", [0.0, 0.0, 0.0, 1.0])) for nd in nodes
        ]
        self.bind_mats, self.bind_world_r = self._fk_all(self.bind_q, self.local_t)

        hip_idx = self.by_name["CC_Base_Hip"]
        root_idx = self.parent[hip_idx]
        self.hip_idx = hip_idx
        self.hip_parent_inv = np.linalg.inv(self.bind_mats[root_idx])
        self.hip_bind_world = self.bind_mats[hip_idx][:3, 3].copy()
        l_foot = self.bind_mats[self.by_name["CC_Base_L_Foot"]][:3, 3]
        r_foot = self.bind_mats[self.by_name["CC_Base_R_Foot"]][:3, 3]
        self.bind_foot_y = float(min(l_foot[1], r_foot[1]))
        self.l_foot_idx = self.by_name["CC_Base_L_Foot"]
        self.r_foot_idx = self.by_name["CC_Base_R_Foot"]
        self.head_idx = self.by_name["CC_Base_Head"]
        self.l_hand_idx = self.by_name["CC_Base_L_Hand"]
        self.r_hand_idx = self.by_name["CC_Base_R_Hand"]

        self.mapped_nodes = [
            (self.by_name[ename], mname)
            for ename, mname in BONE_MAP.items()
            if ename in self.by_name
        ]
        self.rev_map = {idx: mname for idx, mname in self.mapped_nodes}

    def _fk_all(
        self,
        local_q: list[Rotation],
        local_t: list[np.ndarray],
    ) -> tuple[list[np.ndarray], list[Rotation]]:
        mats: list[np.ndarray] = [np.eye(4)] * self.n
        wrots: list[Rotation] = [Rotation.identity()] * self.n
        for idx in self.order:
            p = self.parent[idx]
            lm = np.eye(4, dtype=np.float64)
            lm[:3, :3] = local_q[idx].as_matrix() * self.local_s[idx]
            lm[:3, 3] = local_t[idx]
            if p >= 0:
                mats[idx] = mats[p] @ lm
                wrots[idx] = wrots[p] * local_q[idx]
            else:
                mats[idx] = lm
                wrots[idx] = local_q[idx]
        return mats, wrots

    def calibrate_t_pose(self, src_bind: dict[str, tuple[Rotation, np.ndarray]]) -> list[Rotation]:
        """Align Ellah's bind pose onto Mixamo's T-pose along upperarm/thigh chains."""
        q_cal = list(self.bind_q)
        mats, wrots = self._fk_all(q_cal, self.local_t)
        for b_e, c_e, b_m, c_m in _CALIBRATION_CHAINS:
            bi, ci = self.by_name[b_e], self.by_name[c_e]
            v_cur = mats[ci][:3, 3] - mats[bi][:3, 3]
            v_src = src_bind[c_m][1] - src_bind[b_m][1]
            align = _shortest_arc(v_cur, v_src)
            p_rot = wrots[self.parent[bi]] if self.parent[bi] >= 0 else Rotation.identity()
            q_cal[bi] = p_rot.inv() * (align * wrots[bi])
            mats, wrots = self._fk_all(q_cal, self.local_t)

        for side in ("L", "R"):
            ms = "Left" if side == "L" else "Right"
            p_fa = mats[self.by_name[f"CC_Base_{side}_Forearm"]][:3, 3]
            p_ua = mats[self.by_name[f"CC_Base_{side}_Upperarm"]][:3, 3]
            vu = p_fa - p_ua
            vs = src_bind[f"mixamorig:{ms}ForeArm"][1] - src_bind[f"mixamorig:{ms}Arm"][1]
            vu /= np.linalg.norm(vu)
            vs /= np.linalg.norm(vs)
            err_deg = float(np.degrees(np.arccos(np.clip(np.dot(vu, vs), -1.0, 1.0))))
            if err_deg >= 2.0:
                raise RuntimeError(
                    f"A-pose calibration error for {side}_Upperarm: {err_deg:.2f} deg"
                )
        return wrots


def _detrend_root(
    hip_world: np.ndarray,
    clip_name: str,
) -> np.ndarray:
    """Keep character centered horizontally while preserving dance bounce/sway and yaw."""
    n = hip_world.shape[0]
    out = hip_world.copy()
    t_norm = np.linspace(0.0, 1.0, n)[:, None]
    start_xz = out[0:1, (0, 2)]
    drift_xz = out[-1:, (0, 2)] - start_xz
    out[:, (0, 2)] -= start_xz + drift_xz * t_norm

    is_loco = clip_name in IN_PLACE_CLIPS
    if is_loco:
        out[:, (0, 2)] -= np.mean(out[:, (0, 2)], axis=0, keepdims=True)
        out[:, (0, 2)] = np.clip(out[:, (0, 2)], -0.06, 0.06)
    else:
        out[:, (0, 2)] = np.clip(out[:, (0, 2)], -0.28, 0.28)
    return out


def _enforce_quat_continuity(quats: np.ndarray) -> np.ndarray:
    """Flip consecutive quaternion signs when dot < 0 so linear/nlerp stays short-arc."""
    dots = np.sum(quats[1:] * quats[:-1], axis=1)
    flips = np.cumprod(np.where(dots < 0.0, -1.0, 1.0))
    quats[1:] *= flips[:, None]
    return quats


def retarget_clip(
    rig: _EllahRig,
    fbx_clip: FBXClip,
    clip_name: str,
) -> tuple[np.ndarray, dict[int, np.ndarray], np.ndarray, dict[str, Any]]:
    """Retarget one Mixamo FBXClip onto Ellah, returning tracks and FK diagnostics."""
    dur = max(0.033, fbx_clip.duration_s)
    num_frames = max(2, round(dur * SAMPLE_FPS) + 1)
    times = np.linspace(0.0, dur, num_frames, dtype=np.float32)

    src_bind = evaluate_skeleton(fbx_clip, None)
    src_bind_inv = {k: rot.inv().as_matrix() for k, (rot, _) in src_bind.items()}
    tgt_t_mats = [r.as_matrix() for r in rig.calibrate_t_pose(src_bind)]
    bind_q_mats = [r.as_matrix() for r in rig.bind_q]

    src_hip_h = max(0.2, float(src_bind["mixamorig:Hips"][1][1]))
    hip_scale = float(rig.hip_bind_world[1]) / src_hip_h
    src_hip_bind_pos = src_bind["mixamorig:Hips"][1]

    src_mats, src_pos = evaluate_clip_frames(fbx_clip, times.astype(np.float64))
    hip_delta = (src_pos["mixamorig:Hips"] - src_hip_bind_pos[None, :]) * hip_scale
    hip_world_pos = rig.hip_bind_world[None, :] + hip_delta

    rot_tracks: dict[int, np.ndarray] = {}
    frame_wmat: list[np.ndarray] = [np.empty(0)] * rig.n
    for idx in rig.order:
        p = rig.parent[idx]
        p_rot = frame_wmat[p] if p >= 0 else np.broadcast_to(np.eye(3), (num_frames, 3, 3))
        mname = rig.rev_map.get(idx)
        if mname is not None:
            d_rot = src_mats[mname] @ src_bind_inv[mname]
            w_rot = d_rot @ tgt_t_mats[idx]
            q_loc_mat = np.swapaxes(p_rot, 1, 2) @ w_rot
            q_loc = Rotation.from_matrix(q_loc_mat).as_quat()
            q_loc = _enforce_quat_continuity(q_loc)
            rot_tracks[idx] = q_loc.astype(np.float32)
            frame_wmat[idx] = w_rot
        else:
            frame_wmat[idx] = p_rot @ bind_q_mats[idx]

    hip_world_pos = _detrend_root(hip_world_pos, clip_name)
    hip_local_pos = _to_hip_local(rig, hip_world_pos)

    foot_mins, _, _, _, _ = _inspect_fk(rig, rot_tracks, hip_local_pos)
    is_floor_rise = float(hip_world_pos[:, 1].min()) < 0.65 and float(hip_world_pos[-1, 1]) > 0.90
    if is_floor_rise:
        tail_start = int(0.8 * num_frames)
        ref_foot_y = float(np.percentile(foot_mins[tail_start:], 10))
    else:
        ref_foot_y = float(np.percentile(foot_mins, 10))
    hip_world_pos[:, 1] += rig.bind_foot_y - ref_foot_y
    hip_local_pos = _to_hip_local(rig, hip_world_pos)

    foot_mins, head_ys, lhand_ys, rhand_ys, hip_yaws = _inspect_fk(
        rig, rot_tracks, hip_local_pos
    )

    stats = {
        "name": clip_name,
        "duration_s": float(dur),
        "frames": num_frames,
        "hip_y_min": float(hip_world_pos[:, 1].min()),
        "hip_y_max": float(hip_world_pos[:, 1].max()),
        "foot_min_y": float(np.min(foot_mins)),
        "foot_p10_y": float(np.percentile(foot_mins, 10)),
        "l_hand_max_y": float(np.max(lhand_ys)),
        "r_hand_max_y": float(np.max(rhand_ys)),
        "head_min_y": float(np.min(head_ys)),
        "yaw_span_deg": float(np.max(hip_yaws) - np.min(hip_yaws)),
    }
    return times, rot_tracks, hip_local_pos.astype(np.float32), stats


def _to_hip_local(rig: _EllahRig, hip_world: np.ndarray) -> np.ndarray:
    ones = np.ones((hip_world.shape[0], 1), dtype=np.float64)
    hom = np.hstack([hip_world, ones])
    return (hom @ rig.hip_parent_inv.T)[:, :3]


def _inspect_fk(
    rig: _EllahRig,
    rot_tracks: dict[int, np.ndarray],
    hip_local_pos: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    nf = hip_local_pos.shape[0]
    w_rot = [np.empty(0)] * rig.n
    w_pos = [np.empty(0)] * rig.n
    local_r = {
        idx: Rotation.from_quat(arr).as_matrix() for idx, arr in rot_tracks.items()
    }
    bind_r = [r.as_matrix() for r in rig.bind_q]

    for idx in rig.order:
        p = rig.parent[idx]
        rmat = local_r.get(idx)
        tvec = hip_local_pos if idx == rig.hip_idx else np.broadcast_to(rig.local_t[idx], (nf, 3))
        if p >= 0:
            pr = w_rot[p]
            scaled_t = tvec * rig.cum_s[p][None, :]
            w_pos[idx] = w_pos[p] + np.einsum("nij,nj->ni", pr, scaled_t)
            w_rot[idx] = pr @ rmat if rmat is not None else pr @ bind_r[idx]
        else:
            w_pos[idx] = tvec.copy()
            w_rot[idx] = (
                rmat
                if rmat is not None
                else np.broadcast_to(bind_r[idx], (nf, 3, 3)).copy()
            )

    foot_mins = np.minimum(w_pos[rig.l_foot_idx][:, 1], w_pos[rig.r_foot_idx][:, 1])
    head_ys = w_pos[rig.head_idx][:, 1]
    lhand_ys = w_pos[rig.l_hand_idx][:, 1]
    rhand_ys = w_pos[rig.r_hand_idx][:, 1]
    hip_fwd = w_rot[rig.hip_idx][:, :, 2]
    hip_yaws = np.degrees(np.arctan2(hip_fwd[:, 0], hip_fwd[:, 2]))
    return foot_mins, head_ys, lhand_ys, rhand_ys, hip_yaws


def _append_accessor(
    gltf: dict[str, Any],
    bin_buf: bytearray,
    arr: np.ndarray,
    acc_type: str,
    include_minmax: bool = False,
) -> int:
    while len(bin_buf) % 4 != 0:
        bin_buf.append(0)
    raw = np.ascontiguousarray(arr, dtype=np.float32).tobytes()
    bv_idx = len(gltf["bufferViews"])
    gltf["bufferViews"].append(
        {"buffer": 0, "byteOffset": len(bin_buf), "byteLength": len(raw)}
    )
    bin_buf.extend(raw)
    acc: dict[str, Any] = {
        "bufferView": bv_idx,
        "componentType": 5126,
        "count": int(arr.shape[0]),
        "type": acc_type,
    }
    if include_minmax:
        acc["min"] = [float(np.min(arr))]
        acc["max"] = [float(np.max(arr))]
    acc_idx = len(gltf["accessors"])
    gltf["accessors"].append(acc)
    return acc_idx


def _append_gltf_animation(
    gltf: dict[str, Any],
    bin_buf: bytearray,
    rig: _EllahRig,
    name: str,
    times: np.ndarray,
    rot_tracks: dict[int, np.ndarray],
    hip_local_pos: np.ndarray,
) -> None:
    if not np.all(np.isfinite(times)) or not np.all(np.isfinite(hip_local_pos)):
        raise ValueError(f"{name}: non-finite time/translation track")
    for arr in rot_tracks.values():
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{name}: non-finite quaternion track")

    t_acc = _append_accessor(gltf, bin_buf, times, "SCALAR", include_minmax=True)
    samplers: list[dict[str, Any]] = []
    channels: list[dict[str, Any]] = []

    hip_t_acc = _append_accessor(gltf, bin_buf, hip_local_pos, "VEC3")
    samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": hip_t_acc})
    channels.append({"sampler": 0, "target": {"node": rig.hip_idx, "path": "translation"}})

    for idx, arr in rot_tracks.items():
        r_acc = _append_accessor(gltf, bin_buf, arr, "VEC4")
        s_idx = len(samplers)
        samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": r_acc})
        channels.append({"sampler": s_idx, "target": {"node": idx, "path": "rotation"}})

    gltf["animations"].append({"name": name, "channels": channels, "samplers": samplers})


def _splice_ellah_aether(converted_anim_qml: str, aether_path: Path) -> int:
    """Replace Timeline blocks in Ellah_aether.qml while keeping custom nodes and shaders."""
    anim_marker = "    // Animations:\n"
    layer_marker = "    // ---- aether layers"
    s0 = converted_anim_qml.find(anim_marker)
    if s0 < 0:
        raise RuntimeError("Converted Ellah_anim.qml missing '// Animations:' section")
    body = converted_anim_qml[s0 + len(anim_marker) :]
    tl_end = body.rfind("\n}\n")
    if tl_end < 0:
        tl_end = body.rfind("}")
    else:
        # Step back before the root Node closing brace
        tl_end = body.rfind("}", 0, tl_end) + 1
    if tl_end <= 0:
        raise RuntimeError("Could not locate end of Timelines in converted Ellah_anim.qml")
    timelines_block = body[:tl_end].rstrip() + "\n\n"

    aether = aether_path.read_text(encoding="utf-8")
    a0 = aether.find(anim_marker)
    a1 = aether.find(layer_marker)
    if a0 < 0 or a1 < 0 or a1 <= a0:
        raise RuntimeError("Ellah_aether.qml markers missing or out of order")

    updated = aether[: a0 + len(anim_marker)] + timelines_block + aether[a1:]
    defined_ids = set(re.findall(r"\bid:\s*(\w+)", updated))
    missing_targets = sorted(set(re.findall(r"target:\s*(\w+)", updated)) - defined_ids)
    if missing_targets:
        raise RuntimeError(f"Spliced Ellah_aether.qml references missing IDs: {missing_targets}")

    aether_path.write_text(updated, encoding="utf-8")
    return len(re.findall(r"^\s*Timeline\s*\{", timelines_block, flags=re.M))


def rebuild_qq3d_assets(glb_path: Path, assets_dir: Path, balsam: Path) -> int:
    """Convert glb_path via balsam, install animations, and splice Ellah_aether.qml."""
    with tempfile.TemporaryDirectory(prefix="ellah-balsam-") as tmp:
        out_dir = Path(tmp) / "out"
        subprocess.run([str(balsam), "-o", str(out_dir), str(glb_path)], check=True)
        raw_qml = out_dir / "Ellah_anim.qml"
        fixed_text, added = convert.fill_missing_tracks(
            convert.disable_timelines(raw_qml.read_text(encoding="utf-8"))
        )
        raw_qml.write_text(fixed_text, encoding="utf-8")

        dst_anims = assets_dir / "animations"
        if dst_anims.exists():
            shutil.rmtree(dst_anims)
        shutil.copytree(out_dir / "animations", dst_anims)
        shutil.copy2(raw_qml, assets_dir / "Ellah_anim.qml")

        tl_count = _splice_ellah_aether(fixed_text, assets_dir / "Ellah_aether.qml")
        print(f"balsam rebuilt {tl_count} timelines (+{added} rest-pose tracks)")

    missing = qq3d_model.missing_files(qq3d_model.model_path())
    if missing:
        raise RuntimeError(f"qq3d_model reports missing files after rebuild: {missing}")
    return tl_count


def _print_summary(all_stats: list[dict[str, Any]]) -> None:
    print(
        f"\n{'Clip Name':24s} {'Dur':>5s} {'Frm':>4s} {'HipY':>11s} "
        f"{'FootMin':>7s} {'LHMax':>6s} {'RHMax':>6s} {'HeadMin':>7s} {'YawSpan':>7s}"
    )
    print("-" * 88)
    for s in all_stats:
        hip_rng = f"{s['hip_y_min']:.2f}..{s['hip_y_max']:.2f}"
        print(
            f"{s['name']:24s} {s['duration_s']:5.2f} {s['frames']:4d} {hip_rng:>11s} "
            f"{s['foot_min_y']:7.3f} {s['l_hand_max_y']:6.2f} {s['r_hand_max_y']:6.2f} "
            f"{s['head_min_y']:7.2f} {s['yaw_span_deg']:7.1f}"
        )


def _assert_sanity(all_stats: list[dict[str, Any]]) -> None:
    by_name = {s["name"]: s for s in all_stats}
    for s in all_stats:
        assert s["duration_s"] > 0.2, f"{s['name']} too short: {s['duration_s']}"
    for name in ("mx_FemaleWalk", "mx_Waving", "mx_Waving1"):
        s = by_name[name]
        assert 1.40 <= s["head_min_y"] <= 1.78, f"{name} head_min_y out of range: {s}"
        assert -0.04 <= s["foot_p10_y"] <= 0.16, f"{name} foot_p10_y out of range: {s}"
    walk = by_name["mx_FemaleWalk"]
    assert walk["l_hand_max_y"] < 1.25 and walk["r_hand_max_y"] < 1.25, f"Walk arms raised: {walk}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mixamo-dir", type=Path, default=MIXAMO_DIR)
    ap.add_argument("--glb", type=Path, default=GLB_PATH)
    ap.add_argument("--backup", type=Path, default=GLB_BACKUP_PATH)
    ap.add_argument("--assets-dir", type=Path, default=ASSETS_QQ3D_DIR)
    ap.add_argument("--skip-balsam", action="store_true")
    args = ap.parse_args(argv)

    if not args.backup.exists():
        shutil.copy2(args.glb, args.backup)
        print(f"Created backup: {args.backup}")

    gltf, bin_buf = read_glb(args.backup)
    gltf = copy.deepcopy(gltf)
    existing_names = {a["name"] for a in gltf["animations"]}
    rig = _EllahRig(gltf["nodes"])

    fbx_files = sorted(args.mixamo_dir.glob("*.fbx"))
    if not fbx_files:
        raise SystemExit(f"No FBX files found in {args.mixamo_dir}")

    seen_names: set[str] = set()
    all_stats: list[dict[str, Any]] = []
    for fbx_path in fbx_files:
        cname = clean_clip_name(fbx_path.stem)
        if cname in existing_names or cname in seen_names:
            raise ValueError(f"Duplicate/colliding clip name: {cname} ({fbx_path.name})")
        seen_names.add(cname)
        clip = load_fbx_clip(fbx_path)
        times, rots, hip_pos, stats = retarget_clip(rig, clip, cname)
        _append_gltf_animation(gltf, bin_buf, rig, cname, times, rots, hip_pos)
        all_stats.append(stats)

    _print_summary(all_stats)
    _assert_sanity(all_stats)

    write_glb(args.glb, gltf, bin_buf)
    print(f"\nWrote {len(gltf['animations'])} animations into {args.glb}")

    if not args.skip_balsam:
        tl_count = rebuild_qq3d_assets(args.glb, args.assets_dir, BALSAM_EXE)
        print(f"Done: {tl_count} timelines verified with 0 missing files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
