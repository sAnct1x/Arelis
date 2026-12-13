# ruff: noqa: E501  (GLSL and QML templates read best unwrapped)
"""Build the Quick 3D aether scene from a v14k export (tools/avatar_q3d_export.py).

Translation rules, three.js ShaderMaterial -> Quick 3D unshaded CustomMaterial:
  * three built-ins become Quick 3D ones through #defines (modelMatrix -> MODEL_MATRIX, ...);
  * attributes become #defines onto the Quick 3D vertex slots chosen per layer (SPECS);
  * uniforms become QML properties of the same name (arrays are split into uName0..N);
  * GPU skinning (aether.js skinPoint, three skinning chunks) uses BONE_TRANSFORMS, with the
    three bind matrix folded into each Skin's inverse bind poses;
  * blending, culling and depth flags map onto the CustomMaterial properties.
The materials that aether.js builds from MeshBasicMaterial (the interior fills, hair cut-outs,
card fills) and the PointsMaterial galaxy are written out here by hand from their aether.js
source, since three generates their shaders.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

from arelis.ui.persona_q3d.port_morphs import (
    _CC,
    CORE,
    DEFAULT_GLB,
    FACE_JS,
    FACE_USE,
    MAX_MORPHS,
    NoFaceMorphs,
    _block,
    _glb,
    export_morphs,
    face_morphs,
    face_names,
    merged_mouth,
    mouth_shapes,
    with_morphs,
)
from arelis.ui.persona_q3d.port_shaders import (
    ARM_BONES,
    ATTR_SLOT,
    COMMON,
    DRIVEN,
    FILL_FRAG,
    FILL_MESH,
    FILL_VERT,
    FRAG_PRE,
    GALAXY_FRAG,
    GALAXY_VERT,
    GLOW_SRC,
    GLSL_QML,
    HEAD_GLOW,
    LOOK_STATES,
    MESH,
    RIM_GAIN,
    RIM_SRC,
    SCREEN,
    SHELL_VERT,
    SKIN_OPACITY,
    SKIP_UNIFORMS,
    SPEC_OF,
    VERT_PRE,
    _remove_func,
    _split_arrays,
    driven,
    look_clock,
    look_gains,
    no_depth_test,
    point_sprites,
    sprite_size,
    translate,
)

__all__ = [
    "ARM_BONES",
    "ATTR_SLOT",
    "COMMON",
    "CORE",
    "DEFAULT_GLB",
    "DEFAULT_SCENE",
    "DRIVEN",
    "FACE_JS",
    "FACE_USE",
    "FILL_FRAG",
    "FILL_MESH",
    "FILL_VERT",
    "FRAG_PRE",
    "GALAXY_FRAG",
    "GALAXY_VERT",
    "GLOW_SRC",
    "GLSL_QML",
    "HEAD_GLOW",
    "LOOK_STATES",
    "MAX_MORPHS",
    "MESH",
    "RIM_GAIN",
    "RIM_SRC",
    "SCENE_SUBDIR",
    "SCREEN",
    "SHELL_VERT",
    "SKIN_OPACITY",
    "SKIP_UNIFORMS",
    "SPEC_OF",
    "VERT_PRE",
    "_CC",
    "NoFaceMorphs",
    "_block",
    "_decompose",
    "_glb",
    "_mat",
    "_mul",
    "_qml_value",
    "_remove_func",
    "_split_arrays",
    "balsam_ids",
    "build",
    "copy_scene",
    "driven",
    "export_morphs",
    "face_morphs",
    "face_names",
    "geom_ref",
    "layer_plan",
    "look_clock",
    "look_gains",
    "main",
    "merged_mouth",
    "morph_ref",
    "mouth_shapes",
    "no_depth_test",
    "point_sprites",
    "sprite_size",
    "transform_props",
    "translate",
    "with_morphs",
]

DEFAULT_SCENE = Path("/workspace/team/avatar-qq3d/scene")


def _qml_value(typ: str, v) -> str:
    if typ in ("float", "int"):
        return repr(float(v)) if typ == "float" else str(int(v))
    if typ == "bool":
        return "true" if v else "false"
    if typ in ("vec2", "vec3", "vec4"):
        n = int(typ[-1])
        return f"Qt.vector{n}d({', '.join(repr(float(x)) for x in list(v)[:n])})"
    return "undefined"


def _mat(m16: list[float]) -> str:  # three column-major -> Qt.matrix4x4 row-major args
    rows = [m16[c * 4 + r] for r in range(4) for c in range(4)]
    return "Qt.matrix4x4(" + ", ".join(f"{x:.9g}" for x in rows) + ")"


def _mul(a: list[float], b: list[float]) -> list[float]:  # column-major a*b
    return [sum(a[k * 4 + r] * b[c * 4 + k] for k in range(4)) for c in range(4) for r in range(4)]


def _decompose(m16: list[float]):
    sx = math.dist(m16[0:3], (0, 0, 0))
    sy = math.dist(m16[4:7], (0, 0, 0))
    sz = math.dist(m16[8:11], (0, 0, 0))
    r = [[m16[c * 4 + rr] / s for c, s in enumerate((sx, sy, sz))] for rr in range(3)]
    tr = r[0][0] + r[1][1] + r[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        q = (0.25 * s, (r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s)
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        s = math.sqrt(1.0 + r[0][0] - r[1][1] - r[2][2]) * 2
        q = ((r[2][1] - r[1][2]) / s, 0.25 * s, (r[0][1] + r[1][0]) / s, (r[0][2] + r[2][0]) / s)
    elif r[1][1] > r[2][2]:
        s = math.sqrt(1.0 + r[1][1] - r[0][0] - r[2][2]) * 2
        q = ((r[0][2] - r[2][0]) / s, (r[0][1] + r[1][0]) / s, 0.25 * s, (r[1][2] + r[2][1]) / s)
    else:
        s = math.sqrt(1.0 + r[2][2] - r[0][0] - r[1][1]) * 2
        q = ((r[1][0] - r[0][1]) / s, (r[0][2] + r[2][0]) / s, (r[1][2] + r[2][1]) / s, 0.25 * s)
    return m16[12:15], q, (sx, sy, sz)


def transform_props(m16: list[float]) -> dict[str, str]:
    p, q, s = _decompose(m16)
    return {
        "position": "Qt.vector3d({:.9g}, {:.9g}, {:.9g})".format(*p),
        "rotation": "Qt.quaternion({:.9g}, {:.9g}, {:.9g}, {:.9g})".format(*q),
        "scale": "Qt.vector3d({:.9g}, {:.9g}, {:.9g})".format(*s),
    }


def balsam_ids(qml: str) -> dict[str, str]:
    return {
        m.group(2): m.group(1)
        for m in re.finditer(r"id:\s*(\w+)\s*\n\s*objectName:\s*\"([^\"]+)\"", qml)
    }


def layer_plan(layers: list[dict]) -> list[dict]:
    """Decide, per exported object, what Quick 3D draws (or that it is skipped, and why)."""
    plan = []
    for lay in layers:
        m, g = lay["mat"], lay["geom"]
        at = set(g["at"])
        p = {"i": lay["i"], "geom": g["id"], "points": lay["type"] == "Points", "skin": lay["skin"]}
        if m["type"] == "ShaderMaterial" and lay["skin"] and lay["skin"]["ref"] is None:
            p.update(kind="shell", spec=MESH)
        elif m["type"] == "ShaderMaterial":
            spec = ["VERTEX=position"] + [SPEC_OF[a] for a in sorted(at) if a in SPEC_OF]
            if "u" in at:
                spec = [s for s in spec if not s.startswith("UV0=")] + ["UV0=u,side"]
            p.update(kind="shader", spec=";".join(spec))
        elif m["type"] == "PointsMaterial":
            p.update(kind="galaxy", spec="VERTEX=position;COLOR=color")
        elif not m["cw"]:
            # Depth only. Opaque black is the same thing here: Quick 3D draws opaque Models
            # first, over the black clear, so only the depth is left for the additive layers.
            p.update(kind="fill", frag="solid", spec=FILL_MESH, occluder=True)
        elif m["alphaMap"] is not None:
            p.update(kind="fill", frag="card", spec=FILL_MESH)
        elif lay["parent"] == "CC_Base_Body":
            p.update(kind="fill", frag="neck", spec=FILL_MESH)
        else:
            p.update(kind="fill", frag="solid", spec=FILL_MESH)
        plan.append(p)
    return plan


# The export's geometry and textures are copied beside the look and named relative to it, so the
# folder works wherever it is put (gate 1: paths baked as /workspace/... drew nothing on Windows).
SCENE_SUBDIR = "aether_scene"


def geom_ref(gid: str) -> str:
    """A LayerGeometry source, relative to the look's own file."""
    return f'Qt.resolvedUrl("{SCENE_SUBDIR}/{gid}")'


def morph_ref(gid: str, names: list[str]) -> str:
    """LayerGeometry.morphs: the morph buffer prefix (relative to the look) and the target names."""
    return f'Qt.resolvedUrl("morphs/{gid}") + ":{",".join(names)}"'


def copy_scene(scene: Path, converted: Path) -> Path:
    import shutil

    dest = converted / SCENE_SUBDIR
    dest.mkdir(parents=True, exist_ok=True)
    for f in scene.iterdir():
        if f.suffix in (".bin", ".png"):
            shutil.copy2(f, dest / f.name)
    return dest


def build(
    scene: Path, converted: Path, out_name: str = "Ellah_aether.qml", glb: Path | None = DEFAULT_GLB
) -> Path:
    layers = json.loads((scene / "layers.json").read_text())
    copy_scene(scene, converted)
    morph_dir = converted / "morphs"
    morphs = face_morphs(glb, scene, layers, morph_dir)
    unis = json.loads((scene / "uniforms.json").read_text())["idle"]
    base = (converted / "Ellah_anim.qml").read_text()
    ids = balsam_ids(base)
    shaders = converted / "aether_shaders"
    shaders.mkdir(exist_ok=True)
    body: list[str] = []
    # three draws transparent objects by renderOrder, then scene order. Quick 3D sorts them
    # back to front by camera distance plus Model.depthBias, so a large bias per rank keeps
    # three's order. Depth-only passes that three draws after the shells (the body
    # occluders, renderOrder 6) go in that ordered pass too, or they would hide shells
    # behind other body parts that v14k shows (the torso edge under the arm).
    first_colour = min(x["ro"] for x in layers if x["mat"]["tr"] and x["mat"]["cw"])
    late_depth = {
        x["i"] for x in layers if x["mat"]["tr"] and not x["mat"]["cw"] and x["ro"] > first_colour
    }
    order = sorted((x["ro"], x["i"]) for x in layers if x["mat"]["tr"])
    rank = {i: n for n, (_, i) in enumerate(order)}
    for p in layer_plan(layers):
        lay, i = layers[p["i"]], p["i"]
        m = lay["mat"]
        if p["kind"] == "skip":
            continue
        uniforms: dict[str, tuple[str, int]] = {}
        if p["kind"] == "shell":
            vert = SHELL_VERT
            frag = look_gains(translate(m["fs"], "frag", uniforms))
            uniforms.update(uRimGain=("float", 0), uHeadGlow=("float", 0))
        elif p["kind"] == "shader":
            vert = translate(m["vs"], "vert", uniforms)
            frag = translate(m["fs"], "frag", uniforms)
            if p["points"]:
                vert, frag = point_sprites(vert, "vert"), point_sprites(frag, "frag")
            if not m["dt"]:
                vert = no_depth_test(vert)
        elif p["kind"] == "galaxy":
            vert, frag = GALAXY_VERT, GALAXY_FRAG
            uniforms = {"uSize": ("float", 0), "uScale": ("float", 0)}
        else:
            vert, frag = FILL_VERT, FILL_FRAG[p["frag"]]
            uniforms = {
                "uColor": ("vec3", 0),
                "uNeckY": ("float", 0),
                "uFace": ("vec4", 0),
                "uOpacity": ("float", 0),
                "uPush": ("float", 0),
                "uAlphaTest": ("float", 0),
                "uAlphaMap": ("sampler2D", 0),
            }
        if p["points"]:
            uniforms["uVp"] = ("vec2", 0)
        names = morphs.get(p["geom"], []) if p["kind"] in ("shell", "fill") else []
        if names:
            vert = with_morphs(vert, len(names))
        (shaders / f"L{i}.vert").write_text(vert)
        (shaders / f"L{i}.frag").write_text(frag)
        vals = dict(unis[i])
        if p["kind"] == "fill":
            shell = next(u for u in unis if "uNeckY" in u)
            vals.update(
                uColor=[0, 0, 0] if p.get("occluder") else m["color"],
                uNeckY=shell["uNeckY"],
                uFace=shell["uFace"],
                uOpacity=m["opacity"],
                uPush=0.004 if p.get("occluder") else 0.0,
                uAlphaTest=m["alphaTest"],
            )
        if p["kind"] == "shell":
            vals.update(uRimGain=1.0 if lay["parent"] == "Hair" else RIM_GAIN, uHeadGlow=HEAD_GLOW)
        if p["kind"] == "galaxy":
            vals.update(uSize=m["size"], uScale=480.0)
        props = []
        for name, (typ, _) in sorted(uniforms.items()):
            if typ == "sampler2D":
                tex = m["utex"].get(name, m["alphaMap"])
                if tex is None:
                    props.append(f"property TextureInput {name}: TextureInput {{ enabled: false }}")
                else:
                    props.append(
                        f'property TextureInput {name}: TextureInput {{ texture: Texture {{ source: "{SCENE_SUBDIR}/tex_{tex}.png"; generateMipmaps: true; mipFilter: Texture.Linear }} }}'
                    )
            else:
                arr = re.match(r"(\w+?)(\d+)$", name)
                v = vals.get(name)
                if v is None and arr and isinstance(vals.get(arr.group(1)), list):
                    v = vals[arr.group(1)][int(arr.group(2))]
                val = (
                    SCREEN.get(name)
                    or driven(name, "uPh" in unis[i], ids)
                    or _qml_value(typ, v if v is not None else 0)
                )
                props.append(f"property {GLSL_QML[typ]} {name}: {val}")
        if i in late_depth:
            blend = (
                "sourceBlend: CustomMaterial.Zero; destinationBlend: CustomMaterial.One; "
                "depthDrawMode: Material.AlwaysDepthDraw"
            )
        elif m["blend"] == 2:
            blend = "sourceBlend: CustomMaterial.SrcAlpha; destinationBlend: CustomMaterial.One"
        elif (m["tr"] and p["kind"] in ("shader", "shell")) or (
            p.get("frag") == "card" and m["alphaTest"] < 0.4
        ):
            blend = "sourceBlend: CustomMaterial.SrcAlpha; destinationBlend: CustomMaterial.OneMinusSrcAlpha"
        else:
            blend = ""
        cull = (
            "cullMode: Material.NoCulling"
            if m["side"] == 2
            else "cullMode: Material.BackFaceCulling"
        )
        skin = ""
        if p["skin"]:
            sk = p["skin"]
            joints = ", ".join(ids[b] for b in sk["bones"])
            ibp = ", ".join(_mat(_mul(inv, sk["bind"])) for inv in sk["inv"])
            body.append(
                f"    Skin {{ id: skinL{i}; joints: [{joints}]\n        inverseBindPoses: [{ibp}] }}"
            )
            skin = f"skin: skinL{i}; "
        tf = (
            ""
            if p["skin"] and p["skin"]["ref"] is None
            else "; ".join(f"{k}: {v}" for k, v in transform_props(lay["world"]).items())
        )
        if p["kind"] == "galaxy":
            # aether.js: galaxy.rotation.z = uTime * 0.03, on top of its fixed tilt
            _, q, _ = _decompose(lay["world"])
            a = -0.03 * next(u["uTime"] for u in unis if "uPh" in u) / 2
            ca, sa = math.cos(a), math.sin(a)
            w_, x_, y_, z_ = q
            q0 = (w_ * ca - z_ * sa, x_ * ca + y_ * sa, y_ * ca - x_ * sa, z_ * ca + w_ * sa)
            tf = tf.replace(
                transform_props(lay["world"])["rotation"],
                "Qt.quaternion({:.9g}, {:.9g}, {:.9g}, {:.9g})".format(*q0)
                + ".times(Quaternion.fromAxisAndAngle(0, 0, 1, aetherTime * 0.03 * 57.2957795))",
            )
        if blend and i in rank:
            tf = (tf + "; " if tf else "") + f"depthBias: {(len(order) - rank[i]) * 1000}"
        morph_src = f"; morphs: {morph_ref(p['geom'], names)}" if names else ""
        morph_targets = (
            "        morphTargets: ["
            + ", ".join(
                f'MorphTarget {{ objectName: "{n}"; attributes: MorphTarget.Position }}'
                for n in names
            )
            + "]\n"
            if names
            else ""
        )
        if p.get("frag") == "neck":
            shell_bias = (len(order) - min(rank[x["i"]] for x in layers if x["ro"] == 2)) * 1000
            (shaders / f"S{i}.frag").write_text(FILL_FRAG["skin"])
            body.append(
                f'    Model {{ objectName: "S{i}"; visible: skinOpacity > 0; {skin}{tf}{"; " if tf else ""}depthBias: {shell_bias + 500}\n'
                f'        geometry: LayerGeometry {{ source: {geom_ref(p["geom"])}; spec: "{p["spec"]}"; points: false{morph_src} }}\n'
                f"{morph_targets}"
                f'        materials: CustomMaterial {{ objectName: "SM{i}"; shadingMode: CustomMaterial.Unshaded; sourceBlend: CustomMaterial.SrcAlpha; destinationBlend: CustomMaterial.OneMinusSrcAlpha; {cull}\n'
                f'            vertexShader: "aether_shaders/L{i}.vert"; fragmentShader: "aether_shaders/S{i}.frag"\n'
                + "".join(f"            {pr}\n" for pr in props)
                + "            property real uSkinOpacity: skinOpacity\n"
                + "        } }"
            )
        body.append(
            f'    Model {{ objectName: "L{i}"; {skin}{tf}\n'
            f'        geometry: LayerGeometry {{ source: {geom_ref(p["geom"])}; spec: "{p["spec"]}"; points: {"true" if p["points"] else "false"}{morph_src} }}\n'
            f"{morph_targets}"
            f'        materials: CustomMaterial {{ objectName: "M{i}"; shadingMode: CustomMaterial.Unshaded; {blend + "; " if blend else ""}{cull}\n'
            f'            vertexShader: "aether_shaders/L{i}.vert"; fragmentShader: "aether_shaders/L{i}.frag"\n'
            + "".join(f"            {pr}\n" for pr in props)
            + "        } }"
        )
    # hide balsam's own Models; the skeleton, skins and timelines stay
    src = re.sub(r"(\n(\s*)Model \{\n)", r"\1\2    visible: false\n", base)
    src = src.replace("import QtQuick3D\n", "import QtQuick3D\nimport Arelis.PersonaQ3D\n", 1)
    k = src.rstrip().rindex("}")
    src = (
        src[:k]
        + "\n    // ---- aether layers (arelis/ui/persona_q3d/port.py) ----\n"
        + "    // voice level 0..1 from the host/face track; drives uAnim (glow, rim) and uFX.x (motes, strands)\n"
        + "    property real speakingLevel: 0\n"
        + "    // render target size in framebuffer pixels; point sprites are sized in it (see point_sprites)\n"
        + "    property vector2d viewportSize: Qt.vector2d(720, 960)\n"
        + "    property real devicePixelRatio: 1\n"
        + "    // how much her skin hides what is behind it (0 = v14k; see SKIN_OPACITY)\n"
        + f"    property real skinOpacity: {SKIN_OPACITY!r}\n"
        + look_clock(unis)
        + "\n".join(body)
        + "\n}\n"
    )
    out = converted / out_name
    out.write_text(src)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scene", type=Path, default=DEFAULT_SCENE)
    ap.add_argument("--converted", type=Path, required=True)
    ap.add_argument("--glb", type=Path, default=DEFAULT_GLB, help="source of the face morphs")
    a = ap.parse_args(argv)
    print(build(a.scene, a.converted, glb=a.glb))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
