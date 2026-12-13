# ruff: noqa: E501  (GLSL and QML templates read best unwrapped)
"""Face morph extraction and vertex morph injection for persona_q3d.port."""

from __future__ import annotations

import json
import re
from pathlib import Path

# Face morphs. aether.js draws the shells and fills on three's skinned meshes, so the face's morph
# weights (visemes, jaw, blinks) move them. The export carries no morph data; it comes from the GLB,
# whose primitives hold the exported vertices in the same order. Only the names face.js writes are
# kept, as absolute target positions (Quick 3D blends base + w * (target - base)).
# QQuick3DGeometry::addTargetAttribute ignores attributes past 32 per geometry
# (QQuick3DGeometryPrivate::MAX_TARGET_ATTRIBUTE_COUNT, Qt 6.11); each face morph is one Position.
MAX_MORPHS = 32
FACE_JS = Path(__file__).with_name("face.js")
DEFAULT_GLB = Path("/workspace/team/avatar-proto/threejs-prep/models/ellah.glb")


def _glb(path: Path):
    import struct

    import numpy as np

    raw = path.read_bytes()
    n = struct.unpack("<I", raw[12:16])[0]
    doc = json.loads(raw[20 : 20 + n])
    o = 20 + n
    blob = raw[o + 8 : o + 8 + struct.unpack("<I", raw[o : o + 4])[0]]

    def acc(i: int):
        a = doc["accessors"][i]
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
        out = np.zeros((a["count"], width), np.float32)
        if "bufferView" in a:
            bv = doc["bufferViews"][a["bufferView"]]
            stride = bv.get("byteStride", 4 * width)
            off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
            rows = np.frombuffer(blob, np.uint8, count=a["count"] * stride, offset=off)
            out[:] = rows.reshape(a["count"], stride)[:, : 4 * width].copy().view(np.float32)
        if "sparse" in a:
            sp = a["sparse"]
            ib, vb = (
                doc["bufferViews"][sp["indices"]["bufferView"]],
                doc["bufferViews"][sp["values"]["bufferView"]],
            )
            it = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32}[sp["indices"]["componentType"]]
            idx = np.frombuffer(
                blob,
                it,
                count=sp["count"],
                offset=ib.get("byteOffset", 0) + sp["indices"].get("byteOffset", 0),
            )
            vals = np.frombuffer(
                blob,
                np.float32,
                count=sp["count"] * width,
                offset=vb.get("byteOffset", 0) + sp["values"].get("byteOffset", 0),
            )
            out[idx] = vals.reshape(-1, width)
        return out

    return doc, acc


# How much face.js drives each morph: mean weight over two minutes in each state (speaking at a
# varied level), measured with tools/face_morph_usage.js. Past the cap, the least used go first.
FACE_USE = {
    "Mouth_Smile_L": 0.2076, "Mouth_Smile_R": 0.1702, "Eye_Squint_L": 0.1499, "Eye_Squint_R": 0.1441,
    "Cheek_Raise_L": 0.1310, "Cheek_Raise_R": 0.1037, "Brow_Raise_Inner_R": 0.0868,
    "Brow_Raise_Inner_L": 0.0864, "Brow_Raise_Outer_L": 0.0739, "Eye_Blink_L": 0.0559,
    "Eye_Blink_R": 0.0545, "Brow_Raise_Outer_R": 0.0508, "Mouth_Press_L": 0.0485,
    "Mouth_Dimple_L": 0.0470, "Mouth_Press_R": 0.0422, "Brow_Compress_R": 0.0368,
    "Brow_Compress_L": 0.0325, "Mouth_Dimple_R": 0.0310, "Mouth_Tighten_L": 0.0301,
    "Mouth_Tighten_R": 0.0243, "V_Wide": 0.0230, "V_Open": 0.0183, "V_Tight_O": 0.0163,
    "V_Lip_Open": 0.0156, "Nose_Crease_L": 0.0154, "V_Explosive": 0.0135, "Jaw_Open": 0.0134,
    "Mouth_Stretch_L": 0.0121, "Mouth_Stretch_R": 0.0107, "Nose_Crease_R": 0.0105,
    "Mouth_Roll_In_Lower_L": 0.0104, "Mouth_Roll_In_Lower_R": 0.0104, "Mouth_Funnel_Up_L": 0.0092,
    "Mouth_Funnel_Up_R": 0.0092, "Nose_Nostril_Dilate_L": 0.0076, "Nose_Nostril_Dilate_R": 0.0076,
    "Brow_Drop_L": 0.0072, "V_Dental_Lip": 0.0069, "Mouth_Shrug_Lower": 0.0061,
    "Mouth_Pucker_Up_L": 0.0056, "Mouth_Pucker_Up_R": 0.0056, "Mouth_Funnel_Down_L": 0.0053,
    "Mouth_Funnel_Down_R": 0.0053, "Mouth_Pucker_Down_L": 0.0051, "Mouth_Pucker_Down_R": 0.0051,
    "Mouth_Close": 0.0049, "Mouth_Roll_In_Upper_L": 0.0049, "Mouth_Roll_In_Upper_R": 0.0049,
    "Nose_Nostril_Raise_L": 0.0048, "V_Tight": 0.0046, "Brow_Drop_R": 0.0045, "Eye_Wide_L": 0.0041,
    "Nose_Nostril_Raise_R": 0.0041, "V_Affricate": 0.0037, "Eye_Wide_R": 0.0034,
    "Mouth_Pull_Upper_L": 0.0027, "Mouth_Frown_L": 0.0025, "Mouth_Smile_Sharp_L": 0.0024,
    "Mouth_Shrug_Upper": 0.0021, "Mouth_Smile_Sharp_R": 0.0021, "Mouth_Frown_R": 0.0020,
    "Nose_Sneer_L": 0.0014, "Cheek_Puff_L": 0.0013, "Cheek_Puff_R": 0.0013,
    "Mouth_Up_Upper_L": 0.0012, "Mouth_Up_Upper_R": 0.0012, "Nose_Sneer_R": 0.0,
    "Eye_L_Look_Down": 0.0, "Eye_R_Look_Down": 0.0,
}  # fmt: skip
# Kept whatever their use: blinks, the visemes and the jaw, then her core expressions.
CORE = re.compile(r"(Mouth_Smile|Brow_Raise_Inner|Brow_Raise_Outer|Eye_Squint|Cheek_Raise)_[LR]")
_CC = r"[A-Z][A-Za-z]*(?:_[A-Za-z0-9]+)+"


def _block(src: str, start: str, end: str) -> str:
    i = src.find(start)
    return src[i : src.index(end, i)] if i >= 0 else ""


def mouth_shapes(src: str) -> dict[str, dict[str, float]]:
    """face.js SH: viseme -> {morph: weight}. Keys are bare (`V_Open: 0.8`), not quoted."""
    gone = set(re.findall(rf"delete s\.({_CC})", src))
    out = {}
    for vis, body in re.findall(
        r"^\s*(\w+):\s*\{([^}]*)\}", _block(src, "const SH = {", "\n  };"), re.M
    ):
        out[vis] = {
            k: float(v) for k, v in re.findall(rf"\b({_CC}):\s*([0-9.]+)", body) if k not in gone
        }
    return out


def face_names(src: str) -> list[str]:
    """Every morph face.js drives (its FACE_NAMES: the SH mouth shapes, the MICRO keys and the
    quoted list), most needed first, which is the order the MAX_MORPHS cap cuts by.

    The quoted list alone misses every mouth shape: SH and MICRO write bare keys, so Quick 3D
    never opened her lips. Order: blinks, visemes and jaw, core expressions, the rest by FACE_USE."""
    mouth = {n for shape in mouth_shapes(src).values() for n in shape}
    names = mouth | set(re.findall(rf"\b({_CC}):", _block(src, "const MICRO = [", "\n  ];")))
    names |= set(re.findall(rf"'({_CC})'", _block(src, "const FACE_NAMES = new Set(", ");")))

    def use(n: str) -> float:  # an L/R pair ranks together, so a cut takes both sides
        side = re.sub(r"_[LR]$", "", n)
        pair = [m for m in (side + "_L", side + "_R") if m in FACE_USE] if side != n else [n]
        return sum(FACE_USE.get(m, 0.0) for m in pair) / max(1, len(pair))

    def rank(n: str) -> tuple:
        if n.startswith(("Eye_Blink_", "V_", "Jaw_")):
            tier = 0
        else:
            tier = 1 if CORE.fullmatch(n) else 2 if n in mouth else 3
        return (tier, -use(n), n)

    return sorted(names, key=rank)


def merged_mouth(src: str) -> dict[str, list[str]]:
    """Mouth shapes face.js always drives together at the same weight (the L and R of a pucker,
    a funnel, a lip roll) share one Quick 3D morph: lead name -> every name in it. Only names SH
    alone drives qualify; anything MICRO or the expression layer moves stays on its own."""
    sh = mouth_shapes(src)
    other = set(re.findall(rf"\b({_CC}):", _block(src, "const MICRO = [", "\n  ];")))
    other |= set(re.findall(rf"morphs\.({_CC})", src))
    sig: dict[tuple, list[str]] = {}
    for n in sorted({n for shape in sh.values() for n in shape} - other):
        sig.setdefault(tuple((v, w[n]) for v, w in sh.items() if n in w), []).append(n)
    return {g[0]: g for g in sig.values()}


def export_morphs(glb: Path, scene: Path, layers: list[dict], out: Path) -> dict[str, list[str]]:
    """Write out/<geom>_<name>.bin (absolute positions) for every face morph that moves a layer's mesh."""
    import numpy as np

    src = FACE_JS.read_text()
    order = face_names(src)
    groups = merged_mouth(src)
    member = {n for g in groups.values() for n in g[1:]}
    doc, acc = _glb(glb)
    prims = []
    for mesh in doc["meshes"]:
        names = (mesh.get("extras") or {}).get("targetNames", [])
        for prim in mesh["primitives"]:
            if prim.get("targets"):
                prims.append((acc(prim["attributes"]["POSITION"]), names, prim["targets"]))
    out.mkdir(parents=True, exist_ok=True)
    found: dict[str, list[str]] = {}
    for gid in sorted({lay["geom"]["id"] for lay in layers if lay["type"] == "SkinnedMesh"}):
        pos = np.fromfile(scene / f"{gid}_position.bin", np.float32).reshape(-1, 3)
        for base, names, targets in prims:
            if base.shape != pos.shape or not np.array_equal(base, pos):
                continue
            deltas = {
                n: d
                for n, t in zip(names, targets, strict=True)
                if n in order and "POSITION" in t and np.abs(d := acc(t["POSITION"])).max() > 1e-6
            }
            keep = []
            for name in order:
                if name in member:
                    continue  # rides on its group's lead morph
                parts = [deltas[n] for n in groups.get(name, [name]) if n in deltas]
                if parts:
                    keep.append((name, sum(parts)))
            if len(keep) > MAX_MORPHS:
                cut = {re.sub(r"_[LR]$", "", n) for n, _ in keep[MAX_MORPHS:]}
                kept = [k for k in keep[:MAX_MORPHS] if re.sub(r"_[LR]$", "", k[0]) not in cut]
                import warnings

                warnings.warn(
                    f"{gid}: {len(keep)} face morphs, Quick 3D keeps {MAX_MORPHS}; "
                    f"dropped {[n for n, _ in keep if n not in {k for k, _ in kept}]}",
                    stacklevel=2,
                )
                keep = kept
            for name, d in keep:
                (pos + d).astype(np.float32).tofile(out / f"{gid}_{name}.bin")
            if keep:
                found[gid] = [n for n, _ in keep]
            break
    return found


class NoFaceMorphs(UserWarning):
    """The port built without face morphs: her mouth and eyes will not move."""


def face_morphs(
    glb: Path | None, scene: Path, layers: list[dict], out: Path
) -> dict[str, list[str]]:
    """export_morphs, but a missing GLB (or one with no face morphs) is a loud warning, not a quiet
    build where face.js runs and nothing on her face moves."""
    import sys
    import warnings

    found = export_morphs(glb, scene, layers, out) if glb and glb.exists() else {}
    if not found:
        why = (
            f"{glb} not found" if not (glb and glb.exists()) else f"no face morphs matched in {glb}"
        )
        msg = f"WARNING: building without face morphs ({why}); her mouth and eyes will not move. Pass --glb."
        print("\n" + "!" * len(msg) + "\n" + msg + "\n" + "!" * len(msg), file=sys.stderr)
        warnings.warn(msg, NoFaceMorphs, stacklevel=2)
    return found


def with_morphs(vert: str, n: int) -> str:
    """Read the morphed position wherever the vertex stage reads VERTEX. Quick 3D only morphs it
    itself when the shader leaves POSITION alone, and every aether vertex stage writes POSITION."""
    i = vert.index("void MAIN() {") + len("void MAIN() {")
    body = vert[i:].replace("VERTEX", "MORPHED_VERTEX")
    blend = (
        " vec3 MORPHED_VERTEX = VERTEX;"
        f" for (int k = 0; k < {n}; k++) MORPHED_VERTEX += MORPH_WEIGHTS[k] * (MORPH_POSITION(k) - VERTEX);"
    )
    return vert[:i] + blend + body
