# ruff: noqa: E501  (GLSL and QML templates read best unwrapped)
"""Shader templates, GLSL translation, and look clock for persona_q3d.port."""

from __future__ import annotations

import re

FILL_MESH = "VERTEX=position;UV0=uv;JOINTS=skinIndex;WEIGHTS=skinWeight"  # fills need no shell attributes (teeth/tongue lack aCav)
MESH = "VERTEX=position;NORMAL=normal;UV0=uv;UV1=aCav,aCavF;TANGENT=aHand,aWr,aElb;JOINTS=skinIndex;WEIGHTS=skinWeight"
ATTR_SLOT = {  # three attribute -> Quick 3D expression (vertex stage)
    "position": "VERTEX",
    "normal": "NORMAL",
    "uv": "UV0",
    "aCav": "UV1.x",
    "aCavF": "UV1.y",
    "aHand": "TANGENT.x",
    "aWr": "TANGENT.y",
    "aElb": "TANGENT.z",
    "skinIndex": "vec4(JOINTS)",
    "skinWeight": "WEIGHTS",
    "sIdx": "vec4(JOINTS)",
    "sW": "WEIGHTS",
    "seed": "UV0.x",
    "fx": "COLOR",
    "prm": "COLOR",
    "u": "UV0.x",
    "side": "UV0.y",
    "kind": "UV1",
}
SPEC_OF = {  # attribute -> spec fragment for LayerGeometry
    "sIdx": "JOINTS=sIdx",
    "sW": "WEIGHTS=sW",
    "seed": "UV0=seed",
    "fx": "COLOR=fx",
    "prm": "COLOR=prm",
    "kind": "UV1=kind",
    "normal": "NORMAL=normal",
    "uv": "UV0=uv",
}
SKIP_UNIFORMS = {"boneTex", "bindM", "bindMInv", "uModel"}
GLSL_QML = {
    "float": "real",
    "int": "int",
    "bool": "bool",
    "vec2": "vector2d",
    "vec3": "vector3d",
    "vec4": "vector4d",
    "mat4": "matrix4x4",
    "sampler2D": "TextureInput",
}

COMMON = """#define modelMatrix MODEL_MATRIX
#define viewMatrix VIEW_MATRIX
#define projectionMatrix PROJECTION_MATRIX
#define modelViewMatrix (VIEW_MATRIX * MODEL_MATRIX)
#define cameraPosition CAMERA_POSITION
#define texture2D texture
"""
VERT_PRE = (
    COMMON
    + """#define gl_Position POSITION
// aether.js skinPoint: bindM and the bone inverse live in the Skin's inverse bind poses, so the
// bone transform maps the bind-space point straight to world space (uModel * bindMInv is identity).
vec3 skinPoint(vec3 p, vec4 si, vec4 sw) { vec4 b = vec4(p, 1.0);
  vec4 s = BONE_TRANSFORMS[int(si.x)] * b * sw.x + BONE_TRANSFORMS[int(si.y)] * b * sw.y
         + BONE_TRANSFORMS[int(si.z)] * b * sw.z + BONE_TRANSFORMS[int(si.w)] * b * sw.w;
  return s.xyz; }
"""
)
# three samples glTF textures with flipY false (v = 0 is the top row of the image); Quick 3D's
# texture() has v = 0 at the bottom row, and Texture.flipV only reaches the built-in materials'
# texture transform. Unflipped, every card read its alpha upside down: hair strands broke into
# specks and the brows thinned to a few dots. aether.js only samples the card alpha maps, so
# every texture2D in a translated fragment stage becomes glTFTex.
FRAG_PRE = (
    COMMON
    + """#define gl_FragColor FRAGCOLOR
#define gl_FragCoord FRAGCOORD
#define glTFTex(s, uv) texture(s, vec2((uv).x, 1.0 - (uv).y))
"""
)

DQ_SKIN = """vec4 dqM2q(mat3 m) {
  float t = m[0][0] + m[1][1] + m[2][2]; vec4 q;
  if (t > 0.0) { float s = sqrt(t + 1.0) * 2.0; q = vec4((m[1][2] - m[2][1]) / s, (m[2][0] - m[0][2]) / s, (m[0][1] - m[1][0]) / s, 0.25 * s); }
  else if (m[0][0] > m[1][1] && m[0][0] > m[2][2]) { float s = sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2.0; q = vec4(0.25 * s, (m[1][0] + m[0][1]) / s, (m[2][0] + m[0][2]) / s, (m[1][2] - m[2][1]) / s); }
  else if (m[1][1] > m[2][2]) { float s = sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2.0; q = vec4((m[1][0] + m[0][1]) / s, 0.25 * s, (m[2][1] + m[1][2]) / s, (m[2][0] - m[0][2]) / s); }
  else { float s = sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2.0; q = vec4((m[2][0] + m[0][2]) / s, (m[2][1] + m[1][2]) / s, 0.25 * s, (m[0][1] - m[1][0]) / s); }
  return normalize(q);
}
vec4 dqMul(vec4 a, vec4 b) { return vec4(a.w * b.xyz + b.w * a.xyz + cross(a.xyz, b.xyz), a.w * b.w - dot(a.xyz, b.xyz)); }
vec3 dqRot(vec4 q, vec3 v) { return v + 2.0 * cross(q.xyz, cross(q.xyz, v) + q.w * v); }
void dqOf(mat4 M, out vec4 r, out vec4 d) { mat3 R = mat3(M); float sc = length(R[0]); r = dqM2q(R / max(sc, 1e-6)); d = 0.5 * dqMul(vec4(M[3].xyz, 0.0), r); }
"""

# Shell vertex stage (aether.js SHELL_VS with linear + dual-quat elbow skinning; morphs added by with_morphs).
SHELL_VERT = (
    VERT_PRE
    + DQ_SKIN
    + """VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW; VARYING vec3 vO; VARYING vec2 vUv2;
VARYING float vCav; VARYING float vCavF; VARYING float vHand; VARYING float vWr;
void MAIN() {
  vO = VERTEX; vUv2 = UV0; vCav = UV1.x; vCavF = UV1.y; vHand = TANGENT.x; vWr = TANGENT.y;
  mat4 S = BONE_TRANSFORMS[JOINTS.x] * WEIGHTS.x + BONE_TRANSFORMS[JOINTS.y] * WEIGHTS.y
         + BONE_TRANSFORMS[JOINTS.z] * WEIGHTS.z + BONE_TRANSFORMS[JOINTS.w] * WEIGHTS.w;
  vec4 w = S * vec4(VERTEX, 1.0);
  vec3 wN = mat3(S) * NORMAL;
  if (TANGENT.z > 0.001) {
    vec4 r0, d0, r1, d1, r2, d2, r3, d3;
    dqOf(BONE_TRANSFORMS[JOINTS.x], r0, d0); dqOf(BONE_TRANSFORMS[JOINTS.y], r1, d1);
    dqOf(BONE_TRANSFORMS[JOINTS.z], r2, d2); dqOf(BONE_TRANSFORMS[JOINTS.w], r3, d3);
    float s1 = dot(r0, r1) < 0.0 ? -1.0 : 1.0;
    float s2 = dot(r0, r2) < 0.0 ? -1.0 : 1.0;
    float s3 = dot(r0, r3) < 0.0 ? -1.0 : 1.0;
    vec4 R = r0 * WEIGHTS.x + r1 * s1 * WEIGHTS.y + r2 * s2 * WEIGHTS.z + r3 * s3 * WEIGHTS.w;
    vec4 D = d0 * WEIGHTS.x + d1 * s1 * WEIGHTS.y + d2 * s2 * WEIGHTS.z + d3 * s3 * WEIGHTS.w;
    float L = max(length(R), 1e-6); vec4 dqR = R / L; vec4 dqD = D / L;
    float dqSc = length(mat3(BONE_TRANSFORMS[JOINTS.x])[0]);
    vec3 dqp = dqRot(dqR, VERTEX * dqSc) + 2.0 * (dqR.w * dqD.xyz - dqD.w * dqR.xyz + cross(dqR.xyz, dqD.xyz));
    w.xyz = mix(w.xyz, dqp, TANGENT.z);
    wN = mix(wN, dqRot(dqR, NORMAL), TANGENT.z);
  }
  vec4 mv = VIEW_MATRIX * w;
  vN = normalize(mat3(VIEW_MATRIX) * wN); vV = normalize(-mv.xyz);
  vW = w.xyz;
  POSITION = PROJECTION_MATRIX * mv;
}
"""
)
# Interior fills (onModel MeshBasicMaterial + its onBeforeCompile patches).
FILL_VERT = (
    VERT_PRE
    + """VARYING vec2 vUv; VARYING vec3 vWp;
void MAIN() {
  mat4 S = BONE_TRANSFORMS[JOINTS.x] * WEIGHTS.x + BONE_TRANSFORMS[JOINTS.y] * WEIGHTS.y
         + BONE_TRANSFORMS[JOINTS.z] * WEIGHTS.z + BONE_TRANSFORMS[JOINTS.w] * WEIGHTS.w;
  // vWp feeds the neck cut (FILL_FRAG neck/skin), so it is the bind-pose point, not the posed one:
  // a world-space cut stays put while her head moves, and looking down took the chin and lower
  // face under uNeckY, so that fill was discarded and her eyes, teeth and hair showed through
  vec4 w = S * vec4(VERTEX, 1.0); vUv = UV0; vWp = VERTEX;
  w.xyz += normalize(w.xyz - CAMERA_POSITION) * uPush;   // occluders sit behind the shells
  // same expression as SHELL_VERT: the shells draw over these fills at the same depth (three's
  // LessEqual), and VIEWPROJECTION * w rounds differently, so the shells z-fought them in specks
  vec4 mv = VIEW_MATRIX * w;
  POSITION = PROJECTION_MATRIX * mv;
}
"""
)
FILL_FRAG = {
    # see-through body: interior only from the neck up, wide fade down the neck (pass 8).
    # three blends this fade over what is behind; Quick 3D has no depth-writing blended
    # material, so the fade is premultiplied onto black and drawn opaque.
    "neck": FRAG_PRE
    + """VARYING vec2 vUv; VARYING vec3 vWp;
void MAIN() {
  float nA = smoothstep(uNeckY - 0.03, uNeckY + 0.05, vWp.y) * (1.0 - smoothstep(0.055, 0.085, abs(vWp.x - uFace.x)) * (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.06, vWp.y)));
  if (nA < 0.03) discard;
  FRAGCOLOR = vec4(uColor * nA, 1.0);
}
""",
    "solid": FRAG_PRE
    + """VARYING vec2 vUv; VARYING vec3 vWp;
void MAIN() { FRAGCOLOR = vec4(uColor, 1.0); }
""",
    # skin opacity pass (see SKIN_OPACITY): her interior colour laid over what is behind her body
    "skin": FRAG_PRE
    + """VARYING vec2 vUv; VARYING vec3 vWp;
void MAIN() {
  // only where the neck fill above leaves her see-through: the head is already solid, and laying
  // the colour over it would only veil the eyes and brows drawn before this pass
  float nA = smoothstep(uNeckY - 0.03, uNeckY + 0.05, vWp.y) * (1.0 - smoothstep(0.055, 0.085, abs(vWp.x - uFace.x)) * (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.06, vWp.y)));
  float a = uSkinOpacity * (1.0 - nA);
  if (a < 0.003) discard;
  FRAGCOLOR = vec4(uColor, a);
}
""",
    # alphaMap cut-out (hair volume: alphaTest 0.45, opaque; cards: alphaTest 0.3, opacity 0.6)
    "card": FRAG_PRE
    + """VARYING vec2 vUv; VARYING vec3 vWp;
void MAIN() { float a = uOpacity * glTFTex(uAlphaMap, vUv).a; if (a < uAlphaTest) discard;
  FRAGCOLOR = vec4(uColor, a); }
""",
}


# Point layers. gl_PointSize (Quick 3D POINT_SIZE) is honoured on OpenGL and Vulkan only; D3D11
# and Metal draw every point at 1 px. So LayerGeometry(points: true) turns each point into a quad
# whose 4 vertices carry the corner in UV1 (-0.5..0.5), and the vertex stage moves each corner by
# the same size in framebuffer pixels that aether.js gives gl_PointSize. vPc replaces
# gl_PointCoord (0..1 across the sprite; y runs up rather than down, and every aether sprite
# fragment shader is radially symmetric).
def sprite_size(size: str) -> str:
    return f"vPc = UV1 + 0.5; POSITION.xy += UV1 * ({size}) * 2.0 / uVp * POSITION.w;"


def point_sprites(src: str, stage: str) -> str:
    """Rewrite a point layer's gl_PointSize / gl_PointCoord onto the quad expansion."""
    if stage == "vert":
        out, n = re.subn(r"gl_PointSize\s*=\s*([^;]+);", lambda m: sprite_size(m.group(1)), src)
        if n != 1:
            raise ValueError(f"expected one gl_PointSize write, found {n}")
    else:
        out = src.replace("gl_PointCoord", "vPc")
    i = out.index("\nvoid MAIN")
    return out[:i] + "\nVARYING vec2 vPc;\n" + out[i:]


GALAXY_VERT = point_sprites(
    VERT_PRE
    + """VARYING vec3 vC;
void MAIN() { vC = COLOR.rgb; vec4 mv = VIEW_MATRIX * MODEL_MATRIX * vec4(VERTEX, 1.0);
  POSITION = PROJECTION_MATRIX * mv; gl_PointSize = uSize * (uScale / -mv.z); }
""",
    "vert",
)
GALAXY_FRAG = point_sprites(
    FRAG_PRE
    + """VARYING vec3 vC;
void MAIN() { float dq = length(gl_PointCoord - 0.5); if (dq > 0.5) discard;
  FRAGCOLOR = vec4(vC * smoothstep(0.5, 0.0, dq), 1.0); }
""",
    "frag",
)


# Look gains on top of the aether shell (iter5, by eye against v14k): rim peaks sat near 222 where
# v14k reaches 255, and the glow over the head read weaker. Hair cards keep their own rim, so
# the body rim stays brighter than the hair.
RIM_GAIN = 1.25
HEAD_GLOW = 2.0
# Skin opacity (root skinOpacity; 0 = v14k, where the body below the neck is see-through and only
# the additive shell glow draws it). Above 0, each body fill is drawn a second time in the
# blended pass, just before the shells, as its interior colour at that alpha wherever the neck
# fill leaves her see-through (below the neck): what is behind her body dims toward it and her
# shell glow reads over a surface.
# Hidden at 0, so the default frame is v14k's exactly.
SKIN_OPACITY = 0.0
RIM_SRC = "float rim = pow(1.0 - ndv, 2.4);"
GLOW_SRC = re.compile(r"float glow = uGlow[^;]*;")


def look_gains(frag: str) -> str:
    """Scale the shell rim by uRimGain and the glow above the neck by uHeadGlow."""
    if frag.count(RIM_SRC) != 1 or len(GLOW_SRC.findall(frag)) != 1:
        raise ValueError("shell fragment shader no longer has one rim and one glow term")
    frag = frag.replace(RIM_SRC, RIM_SRC + " rim *= uRimGain;")
    return GLOW_SRC.sub(
        lambda m: (
            m.group(0)
            + " glow *= mix(1.0, uHeadGlow, smoothstep(uNeckY - 0.02, uNeckY + 0.06, vW.y));"
        ),
        frag,
    )


# Uniforms that follow the render target instead of the export: aether.js feeds them from the
# renderer (uPx = pixel ratio; the galaxy's size attenuation scale is half the drawing-buffer height).
SCREEN = {"uVp": "viewportSize", "uPx": "devicePixelRatio", "uScale": "viewportSize.y / 2"}


def _remove_func(src: str, sig: str) -> str:
    i = src.find(sig)
    if i < 0:
        return src
    j = src.index("{", i)
    depth = 0
    for k in range(j, len(src)):
        depth += {"{": 1, "}": -1}.get(src[k], 0)
        if depth == 0:
            return src[:i] + src[k + 1 :]
    raise ValueError(sig)


def _split_arrays(src: str, arrays: dict[str, int], vec: str) -> str:
    for name, n in arrays.items():
        helper = (
            f"{vec} {name}At(int k) {{ "
            + " ".join(f"if (k == {i}) return {name}{i};" for i in range(n))
            + f" return {name}0; }}\n"
        )
        out, i = [], 0
        while (j := src.find(name + "[", i)) >= 0:
            out.append(src[i:j] + name + "At(")
            depth, k = 0, j + len(name)
            while True:
                depth += {"[": 1, "]": -1}.get(src[k], 0)
                if depth == 0:
                    break
                k += 1
            out.append(src[j + len(name) + 1 : k] + ")")
            i = k + 1
        out.append(src[i:])
        src = helper + "".join(out)
    return src


def translate(src: str, stage: str, uniforms: dict[str, tuple[str, int]]) -> str:
    """three.js GLSL (ShaderMaterial source) -> Quick 3D CustomMaterial snippet."""
    src = re.sub(r"^\s*#extension[^\n]*\n", "", src, flags=re.M)
    src = re.sub(r"precision\s+\w+\s+\w+\s*;", "", src)
    arrays: dict[str, int] = {}
    vec_of: dict[str, str] = {}

    def uni(m: re.Match) -> str:
        typ = m.group(2)
        for part in m.group(3).split(","):
            part = part.strip()
            am = re.match(r"(\w+)\s*\[\s*(\d+)\s*\]", part)
            if am:
                arrays[am.group(1)] = int(am.group(2))
                vec_of[am.group(1)] = typ
                for i in range(int(am.group(2))):
                    uniforms[f"{am.group(1)}{i}"] = (typ, 0)
            elif part not in SKIP_UNIFORMS:
                uniforms[part] = (typ, 0)
        return ""

    src = re.sub(r"uniform\s+(highp\s+|mediump\s+|lowp\s+)?(\w+)\s+([^;]+);", uni, src)
    defines = []
    if stage == "vert":
        src = _remove_func(src, "mat4 boneM(")
        src = _remove_func(src, "vec3 skinPoint(")

        loads = []

        def attr(m: re.Match) -> str:
            # a global copied from the slot in MAIN, so locals of the same name (noise's u) still shadow it
            defines.append(f"{m.group(1)} {m.group(2)};")
            loads.append(f"{m.group(2)} = {ATTR_SLOT[m.group(2)]};")
            return ""

        src = re.sub(r"attribute\s+(\w+)\s+(\w+)\s*;", attr, src)
        defines.append("vec3 position;")
        loads.append("position = VERTEX;")
        src = re.sub(r"void\s+main\s*\(\s*\)\s*\{", "void main() { " + " ".join(loads), src)
    if stage == "frag":
        src = re.sub(r"\btexture2D\s*\(", "glTFTex(", src)  # see FRAG_PRE
    src = re.sub(r"\bvarying\b", "VARYING", src)
    src = re.sub(r"void\s+main\s*\(\s*\)", "\nvoid MAIN()", src)
    src = re.sub(
        r"(VARYING[^;]*;)", r"\n\1\n", src
    )  # Quick 3D wants VARYING and MAIN on their own lines
    for name in arrays:
        src = _split_arrays(src, {name: arrays[name]}, vec_of[name])
    if stage == "frag":
        # pow() of a slightly negative base (thin strips, interpolation error) is NaN on Mesa and
        # some GPUs and 0 on ANGLE; one NaN pixel blooms into a white square, so drop such fragments.
        src = src.replace("void MAIN()", "void aether_main()") + (
            "\nvoid MAIN() { aether_main(); if (any(isnan(FRAGCOLOR)) || any(isinf(FRAGCOLOR))) discard; }\n"
        )
    pre = VERT_PRE if stage == "vert" else FRAG_PRE
    if "skinPoint(" not in src:
        pre = (
            pre.replace(
                pre[pre.index("// aether.js skinPoint") :],
                "#define gl_Position POSITION\n",
            )
            if stage == "vert"
            else pre
        )
    return pre + "\n".join(defines) + "\n" + src


def no_depth_test(vert: str) -> str:
    """three's depthTest:false. Put the vertex at the near plane so the layer passes the depth test.

    Inserted at the end of MAIN rather than wrapping it: Quick 3D only declares the
    attributes MAIN itself uses.
    """
    i = vert.index("void MAIN")
    i = vert.index("{", i)
    depth = 0
    for k in range(i, len(vert)):
        depth += {"{": 1, "}": -1}.get(vert[k], 0)
        if depth == 0:
            z = " POSITION.z = mix(NEAR_CLIP_VALUE, 1.0, 1e-3) * POSITION.w; "
            return vert[:k] + z + vert[k:]
    raise ValueError("no MAIN")


# aether.js anim loop at a steady voice level L (lvl.med = lvl.slow = L, uFX.x eased to L):
# uAnim = (glow * (1 + 0.16 L) * (1 + 0.1 L), rim + 0.12 L, shimmer, 0)


# ---- the look clock: aether.js frameBody() per-frame uniforms, driven from the look itself ----
# Each entry is the QML expression a material uniform binds to. The review tool sets material
# properties directly for its frozen poses, which replaces these bindings (and it stops the clock).
DRIVEN = {
    "uAnim": "lookAnim",  # anim.js light terms: breath/voice glow, state rim, thinking shimmer
    "uFX": "Qt.vector4d(fxLevel, 0, 0, 0)",  # x voice level (smoothed), y walk weight (no walk)
    "uPh": "floorPhase",  # FLO.ph: the floor rings' drift
    "uNeckS": "neckScreenY",  # the neck line's height on screen (0 bottom, 1 top)
    "uRes": "viewportSize",  # renderer.getDrawingBufferSize
}
ARM_BONES = ["L_Upperarm", "L_Forearm", "L_Hand", "R_Upperarm", "R_Forearm", "R_Hand"]
# anim.js P: per-state flow clock rate, rim gain, shimmer and breaths per second
LOOK_STATES = {
    "idle": (1.0, 1.0, 0, 0.23),
    "listening": (1.1, 1.38, 0, 0.22),
    "thinking": (2.3, 1.08, 1, 0.21),
    "speaking": (1.25, 1.12, 0, 0.26),
    "done": (0.8, 1.0, 0, 0.2),
}


def driven(name: str, real_clock: bool, ids: dict[str, str]) -> str | None:
    """The look-clock expression for uniform `name`, or None when it stays a constant.
    real_clock: the layer reads aether.js's uTime (floor rings) rather than uFlow (the rest)."""
    if name == "uTime":
        return "aetherTime" if real_clock else "aetherFlow"
    arm = re.fullmatch(r"uArm(\d)", name)
    if arm:
        return f"{ids['CC_Base_' + ARM_BONES[int(arm.group(1))]]}.scenePosition"
    return DRIVEN.get(name)


def look_clock(unis: list[dict]) -> str:
    """Root properties and the FrameAnimation that advance them (aether.js frameBody + anim.js light)."""
    t0 = next(u["uTime"] for u in unis if "uAnim" in u)
    ph0 = next((u["uPh"] for u in unis if "uPh" in u), 0.0)
    ring = next((u["uRing"] for u in unis if "uRing" in u), [0, 0, 0])
    neck = next(u["uNeckY"] for u in unis if "uNeckY" in u)
    ns0 = next((u["uNeckS"] for u in unis if "uNeckS" in u), 0.8)
    states = ", ".join(f"{k}: [{', '.join(str(x) for x in v)}]" for k, v in LOOK_STATES.items())
    return f"""    // ---- look clock (arelis/ui/persona_q3d/port.py look_clock): what aether.js frameBody() animates ----
    // Any host gets it: set aetherState and speakingLevel, and camera for the neck line. The review
    // tool sets clockRunning false and writes the frozen pose's uniforms itself.
    property bool clockRunning: true
    property string aetherState: "idle"
    property var camera: null
    property real aetherTime: {t0!r}
    property real aetherFlow: {t0!r}
    property real fxLevel: 0
    property real slowLevel: 0
    property real floorPhase: {ph0!r}
    property real neckScreenY: {ns0!r}
    property vector4d lookAnim: Qt.vector4d(1, 1, 0, 0)
    readonly property var lookStates: ({{ {states} }})
    property var lookW: ({{ idle: 1 }})
    property var lookW1: ({{ idle: 1 }})
    FrameAnimation {{ running: clockRunning; onTriggered: lookTick(Math.min(frameTime, 0.1)) }}
    function lookTick(dt) {{
        var k = 1 - Math.exp(-dt / 0.11), p = [0, 0, 0, 0]
        for (var m in lookStates) {{
            var w1 = (lookW1[m] || 0) + ((m === aetherState ? 1 : 0) - (lookW1[m] || 0)) * k
            var w = (lookW[m] || 0) + (w1 - (lookW[m] || 0)) * k
            lookW1[m] = w1; lookW[m] = w
            for (var j = 0; j < 4; j++) p[j] += w * lookStates[m][j]
        }}
        aetherTime += dt
        aetherFlow += dt * p[0]
        fxLevel += (speakingLevel - fxLevel) * Math.min(1, dt * 3)
        slowLevel += (speakingLevel - slowLevel) * (1 - Math.exp(-dt / 0.6))
        floorPhase += dt * 0.35
        var b = 0.5 + 0.5 * Math.sin(2 * Math.PI * p[3] * aetherTime)
        lookAnim = Qt.vector4d((1 + 0.04 * (b - 0.5)) * (1 + 0.16 * speakingLevel + 0.1 * slowLevel),
                               p[1] + 0.12 * speakingLevel, p[2] * (0.875 + 0.125 * Math.sin(aetherTime * 0.9 * 6.2832)), 0)
        if (camera) {{
            var v = camera.mapToViewport(Qt.vector3d({ring[0]!r}, {neck!r}, {ring[2]!r}))
            neckScreenY = Math.min(1, Math.max(0.05, 1 - v.y))
        }}
    }}
"""
