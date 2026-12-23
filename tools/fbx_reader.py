"""Pure-Python FBX Binary (7400/7500/7700) skeleton and animation clip reader."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

try:
    from scipy.spatial.transform import Rotation
except ImportError:  # optional offline retargeting tool dependency
    Rotation = None  # type: ignore[assignment,misc]

FBX_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"
FBX_TICKS_PER_SEC = 46186158000.0
_ROT_ORDERS = ("xyz", "xzy", "yzx", "yxz", "zxy", "zyx", "xyz")
_ARRAY_DTYPES = {
    "f": ("<f4", 4),
    "d": ("<f8", 8),
    "i": ("<i4", 4),
    "l": ("<i8", 8),
    "b": ("<?", 1),
}


@dataclass
class _Node:
    name: str
    props: list[Any]
    children: list[_Node]


@dataclass
class FBXBone:
    uid: int
    name: str
    parent_uid: int | None = None
    lcl_trans: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float64))
    lcl_rot: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float64))
    lcl_scale: np.ndarray = field(default_factory=lambda: np.ones(3, dtype=np.float64))
    pre_rot: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float64))
    post_rot: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float64))
    rot_order: int = 0
    trans_curves: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    trans_default: np.ndarray | None = None
    rot_curves: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    rot_default: np.ndarray | None = None


@dataclass
class FBXClip:
    path: Path
    version: int
    unit_scale: float
    duration_s: float
    bones: dict[str, FBXBone]
    root_names: list[str]
    order: list[str]


def _read_prop(data: bytes, pos: int) -> tuple[Any, int]:
    ptype = chr(data[pos])
    pos += 1
    if ptype == "Y":
        return struct.unpack_from("<h", data, pos)[0], pos + 2
    if ptype == "C":
        return bool(data[pos]), pos + 1
    if ptype == "I":
        return struct.unpack_from("<i", data, pos)[0], pos + 4
    if ptype == "F":
        return struct.unpack_from("<f", data, pos)[0], pos + 4
    if ptype == "D":
        return struct.unpack_from("<d", data, pos)[0], pos + 8
    if ptype == "L":
        return struct.unpack_from("<q", data, pos)[0], pos + 8
    if ptype in ("S", "R"):
        length = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        raw = data[pos : pos + length]
        val: Any = raw.decode("utf-8", "replace") if ptype == "S" else raw
        return val, pos + length
    if ptype in _ARRAY_DTYPES:
        arr_len, enc, comp_len = struct.unpack_from("<III", data, pos)
        pos += 12
        raw = data[pos : pos + comp_len]
        pos += comp_len
        if enc == 1:
            raw = zlib.decompress(raw)
        dtype, _ = _ARRAY_DTYPES[ptype]
        arr = np.frombuffer(raw, dtype=dtype, count=arr_len).copy()
        return arr, pos
    raise ValueError(f"Unsupported FBX property type {ptype!r} at byte {pos - 1}")


def _read_node(data: bytes, pos: int, is_64: bool) -> tuple[_Node | None, int]:
    if is_64:
        end_off, num_props, _ = struct.unpack_from("<QQQ", data, pos)
        pos += 24
    else:
        end_off, num_props, _ = struct.unpack_from("<III", data, pos)
        pos += 12
    name_len = data[pos]
    pos += 1
    if end_off == 0:
        return None, pos
    name = data[pos : pos + name_len].decode("utf-8", "replace")
    pos += name_len
    props: list[Any] = []
    for _ in range(num_props):
        val, pos = _read_prop(data, pos)
        props.append(val)
    children: list[_Node] = []
    while pos < end_off:
        child, pos = _read_node(data, pos, is_64)
        if child is None:
            break
        children.append(child)
    return _Node(name=name, props=props, children=children), end_off


def _parse_nodes(data: bytes) -> tuple[int, list[_Node]]:
    if not data.startswith(FBX_MAGIC):
        raise ValueError("Not a Kaydara FBX Binary file")
    version = struct.unpack_from("<I", data, len(FBX_MAGIC))[0]
    is_64 = version >= 7500
    pos = len(FBX_MAGIC) + 4
    nodes: list[_Node] = []
    while pos < len(data):
        node, pos = _read_node(data, pos, is_64)
        if node is None:
            break
        nodes.append(node)
    return version, nodes


def _clean_name(raw: str) -> str:
    head = raw.split("\x00\x01", 1)[0]
    if head.startswith("Model::"):
        return head[len("Model::") :]
    return head


def _props70(node: _Node) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for ch in node.children:
        if ch.name != "Properties70":
            continue
        for p in ch.children:
            if p.name == "P" and p.props:
                out[str(p.props[0])] = p.props[4:]
    return out


def _vec3(props: dict[str, list[Any]], key: str, default: tuple[float, float, float]) -> np.ndarray:
    vals = props.get(key)
    if not vals or len(vals) < 3:
        return np.array(default, dtype=np.float64)
    return np.array([float(vals[0]), float(vals[1]), float(vals[2])], dtype=np.float64)


def fbx_euler_to_rot(xyz_deg: np.ndarray, order: int = 0) -> Rotation:
    """Convert FBX Euler angles (degrees) into a scipy Rotation."""
    seq = _ROT_ORDERS[order] if 0 <= order < len(_ROT_ORDERS) else "xyz"
    return Rotation.from_euler(seq, xyz_deg, degrees=True)


def load_fbx_clip(path: str | Path) -> FBXClip:
    """Load skeleton bind pose and primary animation curves from an FBX Binary file."""
    fbx_path = Path(path)
    version, top_nodes = _parse_nodes(fbx_path.read_bytes())

    unit_scale = 1.0
    span_stop = 0.0
    for top in top_nodes:
        if top.name == "GlobalSettings":
            gs = _props70(top)
            if "UnitScaleFactor" in gs:
                unit_scale = float(gs["UnitScaleFactor"][0])
            if "TimeSpanStop" in gs:
                span_stop = max(0.0, float(gs["TimeSpanStop"][0]) / FBX_TICKS_PER_SEC)

    models_by_uid: dict[int, FBXBone] = {}
    curve_nodes: dict[int, dict[str, Any]] = {}
    curves: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    for top in top_nodes:
        if top.name != "Objects":
            continue
        for obj in top.children:
            if obj.name == "Model" and len(obj.props) >= 2:
                uid = int(obj.props[0])
                bname = _clean_name(str(obj.props[1]))
                p70 = _props70(obj)
                rot_order = int(p70["RotationOrder"][0]) if "RotationOrder" in p70 else 0
                models_by_uid[uid] = FBXBone(
                    uid=uid,
                    name=bname,
                    lcl_trans=_vec3(p70, "Lcl Translation", (0.0, 0.0, 0.0)),
                    lcl_rot=_vec3(p70, "Lcl Rotation", (0.0, 0.0, 0.0)),
                    lcl_scale=_vec3(p70, "Lcl Scaling", (1.0, 1.0, 1.0)),
                    pre_rot=_vec3(p70, "PreRotation", (0.0, 0.0, 0.0)),
                    post_rot=_vec3(p70, "PostRotation", (0.0, 0.0, 0.0)),
                    rot_order=rot_order,
                )
            elif obj.name == "AnimationCurveNode" and obj.props:
                uid = int(obj.props[0])
                p70 = _props70(obj)
                defaults = np.array(
                    [
                        float(p70.get("d|X", [0.0])[0]),
                        float(p70.get("d|Y", [0.0])[0]),
                        float(p70.get("d|Z", [0.0])[0]),
                    ],
                    dtype=np.float64,
                )
                curve_nodes[uid] = {"defaults": defaults, "axes": {}}
            elif obj.name == "AnimationCurve" and obj.props:
                uid = int(obj.props[0])
                kt = np.empty(0, dtype=np.float64)
                kv = np.empty(0, dtype=np.float64)
                for ch in obj.children:
                    if ch.name == "KeyTime" and ch.props:
                        kt = ch.props[0].astype(np.float64) / FBX_TICKS_PER_SEC
                    elif ch.name == "KeyValueFloat" and ch.props:
                        kv = ch.props[0].astype(np.float64)
                curves[uid] = (kt, kv)

    max_curve_t = 0.0
    for top in top_nodes:
        if top.name != "Connections":
            continue
        for c in top.children:
            if c.name != "C" or len(c.props) < 3:
                continue
            ctype = str(c.props[0])
            src_id = int(c.props[1])
            dst_id = int(c.props[2])
            prop_name = str(c.props[3]) if len(c.props) > 3 else ""
            if ctype == "OO" and src_id in models_by_uid and dst_id in models_by_uid:
                models_by_uid[src_id].parent_uid = dst_id
            elif ctype == "OP":
                if (
                    src_id in curves
                    and dst_id in curve_nodes
                    and prop_name in ("d|X", "d|Y", "d|Z")
                ):
                    kt, kv = curves[src_id]
                    curve_nodes[dst_id]["axes"][prop_name] = (kt, kv)
                    if kt.size:
                        max_curve_t = max(max_curve_t, float(kt[-1]))
                elif src_id in curve_nodes and dst_id in models_by_uid:
                    bone = models_by_uid[dst_id]
                    cn = curve_nodes[src_id]
                    if prop_name == "Lcl Translation":
                        bone.trans_curves = cn["axes"]
                        bone.trans_default = cn["defaults"]
                    elif prop_name == "Lcl Rotation":
                        bone.rot_curves = cn["axes"]
                        bone.rot_default = cn["defaults"]

    bones = {b.name: b for b in models_by_uid.values()}
    children_map: dict[int | None, list[FBXBone]] = {}
    for b in models_by_uid.values():
        children_map.setdefault(b.parent_uid, []).append(b)
    root_uids = [u for u, b in models_by_uid.items() if b.parent_uid not in models_by_uid]
    root_names = [models_by_uid[u].name for u in root_uids]

    order: list[str] = []
    stack = list(reversed(root_uids))
    while stack:
        uid = stack.pop()
        order.append(models_by_uid[uid].name)
        for ch in reversed(children_map.get(uid, [])):
            stack.append(ch.uid)

    duration_s = max_curve_t if max_curve_t > 0.0 else span_stop
    return FBXClip(
        path=fbx_path,
        version=version,
        unit_scale=unit_scale,
        duration_s=duration_s,
        bones=bones,
        root_names=root_names,
        order=order,
    )


def _sample_vec3(
    curves: dict[str, tuple[np.ndarray, np.ndarray]],
    default: np.ndarray,
    time_s: float,
) -> np.ndarray:
    out = default.copy()
    for i, axis in enumerate(("d|X", "d|Y", "d|Z")):
        if axis in curves:
            kt, kv = curves[axis]
            if kt.size == 1:
                out[i] = float(kv[0])
            elif kt.size > 1:
                out[i] = float(np.interp(time_s, kt, kv))
    return out


def bone_local_transform(
    bone: FBXBone,
    time_s: float | None = None,
    meter_scale: float = 0.01,
) -> tuple[Rotation, np.ndarray]:
    """Return local (Rotation, translation_meters) at bind pose or time_s."""
    if time_s is None:
        trans = bone.lcl_trans
        lcl_euler = bone.lcl_rot
    else:
        t_def = bone.trans_default if bone.trans_default is not None else bone.lcl_trans
        r_def = bone.rot_default if bone.rot_default is not None else bone.lcl_rot
        trans = (
            _sample_vec3(bone.trans_curves, t_def, time_s)
            if bone.trans_curves
            else bone.lcl_trans
        )
        lcl_euler = (
            _sample_vec3(bone.rot_curves, r_def, time_s)
            if bone.rot_curves
            else bone.lcl_rot
        )

    r_pre = fbx_euler_to_rot(bone.pre_rot, 0)
    r_lcl = fbx_euler_to_rot(lcl_euler, bone.rot_order)
    r_post = fbx_euler_to_rot(bone.post_rot, 0)
    rot_local = r_pre * r_lcl * r_post.inv()
    return rot_local, trans * meter_scale


def evaluate_skeleton(
    clip: FBXClip,
    time_s: float | None = None,
) -> dict[str, tuple[Rotation, np.ndarray]]:
    """Compute world-space {bone_name: (Rotation, pos_meters)} at bind pose or time_s."""
    meter_scale = clip.unit_scale * 0.01
    uid_to_name = {b.uid: b.name for b in clip.bones.values()}
    world: dict[str, tuple[Rotation, np.ndarray]] = {}
    for name in clip.order:
        bone = clip.bones[name]
        r_loc, t_loc = bone_local_transform(bone, time_s=time_s, meter_scale=meter_scale)
        parent_name = uid_to_name.get(bone.parent_uid) if bone.parent_uid is not None else None
        if parent_name and parent_name in world:
            r_par, p_par = world[parent_name]
            world[name] = (r_par * r_loc, p_par + r_par.apply(t_loc))
        else:
            world[name] = (r_loc, t_loc)
    return world


def _sample_vec3_batch(
    curves: dict[str, tuple[np.ndarray, np.ndarray]],
    default: np.ndarray,
    times: np.ndarray,
) -> np.ndarray:
    out = np.broadcast_to(default, (len(times), 3)).copy()
    for i, axis in enumerate(("d|X", "d|Y", "d|Z")):
        if axis in curves:
            kt, kv = curves[axis]
            if kt.size == 1:
                out[:, i] = float(kv[0])
            elif kt.size > 1:
                out[:, i] = np.interp(times, kt, kv)
    return out


def evaluate_clip_frames(
    clip: FBXClip,
    times: np.ndarray,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Vectorized FK across all sample times: returns ({name: (N,3,3)}, {name: (N,3)})."""
    meter_scale = clip.unit_scale * 0.01
    uid_to_name = {b.uid: b.name for b in clip.bones.values()}
    w_mats: dict[str, np.ndarray] = {}
    w_pos: dict[str, np.ndarray] = {}
    nf = len(times)
    for name in clip.order:
        bone = clip.bones[name]
        t_def = bone.trans_default if bone.trans_default is not None else bone.lcl_trans
        r_def = bone.rot_default if bone.rot_default is not None else bone.lcl_rot
        trans = (
            _sample_vec3_batch(bone.trans_curves, t_def, times)
            if bone.trans_curves
            else np.broadcast_to(bone.lcl_trans, (nf, 3)).copy()
        ) * meter_scale
        euler = (
            _sample_vec3_batch(bone.rot_curves, r_def, times)
            if bone.rot_curves
            else np.broadcast_to(bone.lcl_rot, (nf, 3)).copy()
        )
        seq = _ROT_ORDERS[bone.rot_order] if 0 <= bone.rot_order < len(_ROT_ORDERS) else "xyz"
        r_pre = fbx_euler_to_rot(bone.pre_rot, 0).as_matrix()
        r_post_inv = fbx_euler_to_rot(bone.post_rot, 0).inv().as_matrix()
        r_lcl = Rotation.from_euler(seq, euler, degrees=True).as_matrix()
        loc_m = r_pre @ r_lcl @ r_post_inv

        parent_name = uid_to_name.get(bone.parent_uid) if bone.parent_uid is not None else None
        if parent_name and parent_name in w_mats:
            pm = w_mats[parent_name]
            w_mats[name] = pm @ loc_m
            w_pos[name] = w_pos[parent_name] + np.einsum("nij,nj->ni", pm, trans)
        else:
            w_mats[name] = loc_m
            w_pos[name] = trans
    return w_mats, w_pos

