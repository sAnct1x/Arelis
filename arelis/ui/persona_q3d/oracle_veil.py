# ruff: noqa: E501  (GLSL and QML templates read best unwrapped)
"""Unified couture one-shoulder & live 360-deg underwater sheer silk gown (`L46` / `oracleCloth`).

Expects ``g26_*.bin`` + ``g26_meta.json`` produced by ``tools/blender_oracle_veil.py`` inside
``arelis/assets/qq3d/aether_scene/``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from arelis.paths import PACKAGE_ROOT

QQ3D_DIR = PACKAGE_ROOT / "assets" / "qq3d"
SCENE_DIR = QQ3D_DIR / "aether_scene"
SHADERS_DIR = QQ3D_DIR / "aether_shaders"
LOOK_QML = QQ3D_DIR / "Ellah_aether.qml"

SHELL_LAYERS = (
    "L8", "L10", "L12", "L14", "L16", "L17",
    "L21", "L23", "L29", "L30", "L34", "L35", "L36",
)

GOWN_VERT = """VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW;
VARYING float vU; VARYING float vEdge; VARYING float vRing; VARYING float vCurv;

void MAIN() {
  vU = UV0.x;
  vEdge = UV0.y;
  vRing = UV1.x;
  vCurv = clamp(UV1.y, 0.0, 1.0);

  vec4 w = MODEL_MATRIX * vec4(VERTEX, 1.0);
  vec3 rawN = mat3(MODEL_MATRIX) * NORMAL;
  vec3 wN = length(rawN) > 1e-5 ? normalize(rawN) : vec3(0.0, 0.0, 1.0);

  vec4 mv = VIEW_MATRIX * w;
  vN = normalize(mat3(VIEW_MATRIX) * wN);
  vV = normalize(-mv.xyz);
  vW = w.xyz;
  POSITION = PROJECTION_MATRIX * mv;
}
"""

GOWN_FRAG = """VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW;
VARYING float vU; VARYING float vEdge; VARYING float vRing; VARYING float vCurv;

void MAIN() {
  if (uAppL < 0.01) discard;
  vec3 rawN = normalize(vN);
  vec3 V = normalize(vV);
  bool isFront = gl_FrontFacing && (dot(rawN, V) >= -0.08);
  vec3 N = isFront ? rawN : -rawN;
  float ndv = clamp(abs(dot(N, V)), 0.0, 1.0);

  float spk = clamp(uFX.x, 0.0, 1.0);
  float en = clamp(uEnergy, 0.0, 1.0);

  // 1.0 on single-layer sculpted bodice & shoulder gather, 0.0 on overlapping lower skirt
  float bodiceMask = 1.0 - smoothstep(0.28, 0.46, vRing);

  // Tame downward under-bust/hip grazing spikes while keeping shoulder & chest Fresnel matched!
  float ndvSafe = clamp(ndv + 0.12 * abs(N.y), 0.0, 1.0);
  float fres = pow(max(1e-4, 1.0 - ndvSafe), 2.15);
  float downFacing = smoothstep(0.12, 0.62, -N.y) * mix(0.45, 1.0, bodiceMask);
  fres *= 1.0 - 0.84 * downFacing;

  // Anisotropic studio key + rim silk luster (world/view-driven: zero UV wrap seams!)
  vec3 L = normalize(vec3(-0.30, 0.56, 0.77));
  vec3 L2 = normalize(vec3(0.45, 0.25, 0.86));
  float key = clamp(dot(N, L) * 0.5 + 0.5, 0.0, 1.0);
  float sheen = pow(clamp(dot(N, L), 0.0, 1.0), 3.2) + 0.35 * pow(clamp(dot(N, L2), 0.0, 1.0), 4.0);
  float curv = clamp(vCurv * mix(0.95, 1.18, bodiceMask), 0.0, 1.0) * (1.0 - 0.82 * downFacing);

  // Crisp hardware-derivative fabric border (~1.5 px AA, ZERO 40-px blurry fog!) +
  // delicate luminous rolled-silk selvedge highlight right along real garment edges
  float fw = clamp(fwidth(vEdge), 0.004, 0.060);
  float edgeCut = smoothstep(0.0, fw * 1.55, vEdge);
  float selvedge = edgeCut * (1.0 - smoothstep(fw * 1.35, fw * 4.2 + 0.014, vEdge));

  // Luminous Amethyst & Electric Lavender linear-light silk palette (anchored to uA/uB so G stays
  // low in linear space and sRGB^(1/2.2) renders vivid violet-lavender instead of smoky grey!)
  vec3 deepAmethyst     = mix(uA, vec3(0.30, 0.06, 0.90), 0.48);
  vec3 electricLavender = mix(uB * 1.22, vec3(0.50, 0.17, 1.00), 0.55);
  vec3 orchidIce        = vec3(0.74, 0.36, 1.00);

  float luster = clamp(0.10 + 0.52 * fres + 0.44 * curv + 0.14 * key + 0.24 * sheen, 0.0, 1.0);
  vec3 col = mix(deepAmethyst, electricLavender, luster);
  col = mix(col, orchidIce, clamp(0.78 * selvedge + 0.42 * curv + 0.26 * sheen, 0.0, 0.95));
  col *= 1.0 + 0.10 * spk + 0.08 * en;

  // Crystal-sheer organza interior (~0.042) + luminous electric-lavender lower-skirt rim & selvedge
  float baseAlpha = 0.042;
  float fresW = mix(0.21, 0.12, bodiceMask);
  float curvW = mix(0.17, 0.08, bodiceMask);
  float selvW = mix(0.33, 0.26, bodiceMask);
  float alpha = (baseAlpha + fres * fresW + curv * curvW + sheen * 0.065 + selvedge * selvW) * edgeCut;

  if (!isFront) {
    // Solid torso/shoulder occludes the far inner wall of the bodice/strap; keep sheer back skirt!
    float backKeep = smoothstep(0.32, 0.54, vRing);
    if (backKeep < 0.01) discard;
    col *= 0.55 * backKeep;
    alpha *= 0.40 * backKeep;
  }

  vec3 colCap = mix(vec3(0.84, 0.42, 1.00), vec3(0.70, 0.34, 0.98), bodiceMask);
  float alphaCap = mix(0.48, 0.36, bodiceMask);
  col = clamp(col * uAnim.x * uAppL, vec3(0.0), colCap);
  alpha = clamp(alpha * uAppL, 0.0, alphaCap);
  if (alpha < 0.004) discard;
  FRAGCOLOR = vec4(col, alpha);
  if (any(isnan(FRAGCOLOR)) || any(isinf(FRAGCOLOR))) discard;
}
"""

_SEAMLESS_BODY_BLOCK = """      // Seamless frosted obsidian-violet silhouette (unified Blender silk gown lives on L46):
      // sleek frosted glass interior contrast + crisp silhouette without bra/shorts cutoffs.
      if (uHair < 0.5) {
        float ax = abs(vO.x - uFace.x);
        // Wide 22 cm shoulder-to-forearm taper: zero deltoid/bicep brightness cliff when arms
        // foreshorten toward camera (Talking/Waving), while keeping forearms & hands evenly lit!
        float limbSpan = smoothstep(uHipY + 0.02, uHipY + 0.14, vO.y);
        float armMask = max(smoothstep(0.11, 0.32, ax) * limbSpan, smoothstep(0.24, 0.38, ax));
        float forearmLift = max(smoothstep(0.17, 0.40, ax) * limbSpan, smoothstep(0.26, 0.42, ax));
        float neckKeep = 1.0 - smoothstep(uNeckY - 0.12, uNeckY - 0.03, vO.y);   // face/neck stay bright
        float torsoGrad = smoothstep(0.06, 0.30, vO.y) * (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.04, vO.y));
        float flowSheen = 0.5 + 0.5 * sin(vO.y * 7.5 - uTime * 0.45 + vO.x * 3.0);
        float obsidianTone = 1.0 - 0.34 * (1.0 - 0.85 * armMask) * neckKeep * smoothstep(0.16, 1.48, vO.y) * (0.28 + 0.72 * ndv);
        col *= obsidianTone;
        // Under-bust arcs & rib dashes: suppress ridge/crease AND grazing rim/edge/th (color x alpha!)
        float bustCut = smoothstep(0.145, 0.21, ax);
        float bustBand = smoothstep(uNeckY - 0.46, uNeckY - 0.36, vO.y) * (1.0 - smoothstep(uNeckY - 0.22, uNeckY - 0.16, vO.y)) * (1.0 - bustCut);
        float downBust = smoothstep(-0.08, 0.38, -Nn.y) * bustBand * body;
        col *= 1.0 - 0.94 * downBust;
        col = max(col - mix(uB, vec3(0.92, 0.86, 1.0), 0.35) * ridge * (0.35 + 0.4 * rim) * body * 0.6 * bustBand, vec3(0.0));
        col = max(col - mix(uB, vec3(0.9, 0.85, 1.0), 0.3) * crease * (1.0 - small) * body * 0.12 * shade * bustBand, vec3(0.0));
        rim *= 1.0 - 0.88 * downBust;
        edge *= 1.0 - 0.94 * downBust;
        th *= 1.0 - 0.82 * bustBand;
        // Hot silhouette rim bloomed into bead-like dots along limbs: keep a thin, cooler rim
        float e5 = pow(1.0 - ndv, 5.0) * seam * body;
        col = max(col - (mix(uB, vec3(1.0, 0.95, 1.0), 0.4) * 0.75 + uB * 0.45) * e5 * (1.0 - 0.45 * forearmLift), vec3(0.0));
        // Thread texture read as white scribbles on arms/legs: keep only an ultra-faint silk shimmer
        th *= mix(1.0, 0.12, 1.0 - smoothstep(uNeckY - 0.05, uNeckY, vO.y));
        // Forearms/hands sat murky next to the upper arm: smooth ramp into forearm & palm glow
        glow += forearmLift * body * 0.21;
        float handK = smoothstep(0.0, 0.5, vHand) * body;
        glow += handK * 0.20;
        col += mix(uA, uB, 0.52) * handK * 0.13;
        // Fill sub-chin upper-neck shadow band so neck glows evenly from collar to jawline
        float subChin = smoothstep(uNeckY - 0.04, uNeckY + 0.01, vO.y) * (1.0 - smoothstep(uFace.y - 0.075, uFace.y - 0.038, vO.y)) * (1.0 - smoothstep(0.045, 0.075, ax));
        glow += subChin * 0.22;
        col += mix(uA, uB, 0.55) * subChin * 0.20;
        // Lift dark wedges at the tops of her inner thighs + gentle lower-shin balance below hem
        float thighTop = smoothstep(uHipY - 0.35, uHipY - 0.23, vO.y) * (1.0 - smoothstep(uHipY - 0.14, uHipY - 0.05, vO.y)) * smoothstep(0.016, 0.042, ax) * (1.0 - smoothstep(0.095, 0.145, ax));
        glow += thighTop * body * 0.14;
        col += mix(uA, uB, 0.48) * thighTop * body * 0.10;
        float shinLift = smoothstep(0.06, 0.16, vO.y) * (1.0 - smoothstep(0.34, 0.52, vO.y)) * body;
        glow += shinLift * 0.055;
        col += mix(uA, uB, 0.48) * shinLift * 0.040;
        col += mix(uA, uB, 0.5) * forearmLift * body * (0.085 + 0.15 * pow(1.0 - ndv, 1.6));
        col += mix(uA, uB, 0.45) * torsoGrad * body * (0.04 + 0.03 * flowSheen + 0.16 * pow(1.0 - ndv, 2.1));
      }"""


_THREAD_MARK = "/*weave-calm*/"
_THREAD_SRC = "clamp(th*th*0.2,0.0,1.0))*th*1.05;"
_THREAD_DST = (
    "clamp(th*th*0.2,0.0,1.0))*th*1.05*mix(1.0, 0.12, step(uHair, 0.5) * "
    "(1.0 - smoothstep(uNeckY - 0.05, uNeckY, vO.y))); /*weave-calm*/"
)

_HAND_XRAY_OLD = (
    "col *= 1.0 - 0.25 * hk * smoothstep(0.4, 0.9, ndv); "
    "col += mix(mix(uA, uB, 0.75), vec3(1.0), 0.2) * hr * pow(1.0 - ndv, 1.8) * 1.1; "
    "a = max(a, 0.85 * hr * pow(1.0 - ndv, 1.8));"
)
_HAND_XRAY_NEW = (
    "col *= 1.0 - 0.06 * hk * smoothstep(0.4, 0.9, ndv); "
    "col += mix(uA, uB, 0.72) * hr * pow(1.0 - ndv, 2.0) * 0.40; "
    "a = max(a, 0.48 * hr * pow(1.0 - ndv, 2.0));"
)

_PBACK_WIDE_OLD = (
    "float pBack = smoothstep(uHipY - 0.36, uHipY - 0.18, vO.y) * "
    "(1.0 - smoothstep(uHipY - 0.01, uHipY + 0.08, vO.y)) * "
    "(1.0 - smoothstep(0.13, 0.20, abs(vO.x - uFace.x)));"
)
_PBACK_NARROW_NEW = (
    "float pBack = smoothstep(uHipY - 0.24, uHipY - 0.15, vO.y) * "
    "(1.0 - smoothstep(uHipY - 0.01, uHipY + 0.06, vO.y)) * "
    "(1.0 - smoothstep(0.045, 0.095, abs(vO.x - uFace.x)));"
)

_CAVS_SH_MARK = "/*sh-seam-calm*/"
_CAVS_OLD = "float cavS = vCav * (1.0 - chest) * (1.0 - pelvMid);"
_CAVS_NEW = (
    "float shSeam = smoothstep(0.080, 0.115, abs(vO.x - uFace.x)) * "
    "(1.0 - smoothstep(0.155, 0.195, abs(vO.x - uFace.x))) * "
    "smoothstep(uNeckY - 0.22, uNeckY - 0.16, vO.y) * "
    "(1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.03, vO.y)); "
    "float cavS = vCav * (1.0 - chest) * (1.0 - pelvMid) * (1.0 - shSeam); /*sh-seam-calm*/"
)

_PELVIS_SEAM_RE = re.compile(
    r"float pelvis = smoothstep\(uHipY - 0\.\d+, uHipY - 0\.\d+, vO\.y\) \* "
    r"\(1\.0 - smoothstep\(uHipY - 0\.\d+, uHipY \+ 0\.\d+, vO\.y\)\);\r?\n"
    r"    float seam = mix\(1\.0, smoothstep\(mix\(0\.004, 0\.\d+, pelvis\), "
    r"mix\(0\.02, 0\.\d+, pelvis\), abs\(vO\.x - uFace\.x\)\),"
)
_PELVIS_SEAM_NEW = (
    "float pelvis = smoothstep(uHipY - 0.23, uHipY - 0.16, vO.y) * (1.0 - smoothstep(uHipY - 0.07, uHipY + 0.02, vO.y));\n"
    "    float seam = mix(1.0, smoothstep(mix(0.004, 0.046, pelvis), mix(0.02, 0.084, pelvis), abs(vO.x - uFace.x)),"
)


def write_veil_shaders(shaders_dir: Path = SHADERS_DIR) -> None:
    """Write unified ``L46.{vert,frag}`` sheer silk shaders into ``aether_shaders/``."""
    shaders_dir.mkdir(parents=True, exist_ok=True)
    (shaders_dir / "L46.vert").write_text(GOWN_VERT, encoding="utf-8")
    (shaders_dir / "L46.frag").write_text(GOWN_FRAG, encoding="utf-8")


def apply_seamless_body_shader(shaders_dir: Path = SHADERS_DIR) -> int:
    """Replace legacy painted dress bands & calm forearm scribbles across body shell shaders."""
    updated = 0
    for name in SHELL_LAYERS:
        p = shaders_dir / f"{name}.frag"
        text = p.read_text(encoding="utf-8")
        new_text = text
        for old_arm in (
            "t = mix(t, tc*0.14 + t*0.10, min(uForm, 1.0) * (1.0 - arm));",
            "t = mix(t, tc*0.12 + t*0.08, min(uForm, 1.0) * (1.0 - 0.18 * arm));",
        ):
            new_text = new_text.replace(
                old_arm,
                "t = mix(t, tc*0.10 + t*0.05, min(uForm, 1.0) * (1.0 - 0.04 * arm));",
            )
        if _THREAD_MARK in new_text:
            new_text = re.sub(
                r"clamp\(th\*th\*0\.2,0\.0,1\.0\)\)\*th\*1\.05[^\n]*;/\*weave-calm\*/",
                _THREAD_DST,
                new_text,
            )
            new_text = re.sub(
                r"clamp\(th\*th\*0\.2,0\.0,1\.0\)\)\*th\*1\.05[^\n]*; /\*weave-calm\*/",
                _THREAD_DST,
                new_text,
            )
        else:
            new_text = new_text.replace(_THREAD_SRC, _THREAD_DST)
        new_text = new_text.replace(_HAND_XRAY_OLD, _HAND_XRAY_NEW)
        new_text = new_text.replace(_PBACK_WIDE_OLD, _PBACK_NARROW_NEW)
        if _CAVS_SH_MARK not in new_text:
            new_text = new_text.replace(_CAVS_OLD, _CAVS_NEW)
        new_text = _PELVIS_SEAM_RE.sub(_PELVIS_SEAM_NEW, new_text, count=1)
        replaced = False
        for pat in (
            r"      // Tailored slow-motion rolling-smoke dress[\s\S]*?(?=\n      if \(uDbg > 0\.5\))",
            r"      // Seamless frosted obsidian-violet silhouette[\s\S]*?(?=\n      if \(uDbg > 0\.5\))",
        ):
            out, count = re.subn(pat, _SEAMLESS_BODY_BLOCK, new_text, count=1)
            if count == 1:
                new_text = out
                replaced = True
                break
        if replaced or new_text != text:
            p.write_text(new_text, encoding="utf-8")
            updated += 1
    return updated


def _dress_qml_block() -> str:
    return """    Model { objectName: "L46"; depthBias: 29500
        geometry: OracleClothGeometry { id: oracleCloth; objectName: "oracleCloth"; targetNode: node; source: Qt.resolvedUrl("aether_scene/g26") }
        materials: CustomMaterial { objectName: "M46"; shadingMode: CustomMaterial.Unshaded; sourceBlend: CustomMaterial.SrcAlpha; destinationBlend: CustomMaterial.One; cullMode: Material.NoCulling
            vertexShader: "aether_shaders/L46.vert"; fragmentShader: "aether_shaders/L46.frag"
            property vector3d uA: Qt.vector3d(0.25, 0.07, 0.78)
            property real uAppL: 1.0
            property vector3d uB: Qt.vector3d(0.37, 0.17, 0.87)
            property vector4d uAnim: lookAnim
            property vector4d uFX: Qt.vector4d(fxLevel, motionSpeed, motionVel.x, motionEnergy)
            property real uEnergy: motionEnergy
        } }"""


def wire_look_qml(look_path: Path = LOOK_QML) -> bool:
    """Insert or update unified ``L46`` (``oracleCloth``) and ``lookTick`` hook."""
    block = _dress_qml_block()
    text = look_path.read_text(encoding="utf-8")

    cloth_step_call = '        if (typeof oracleCloth !== "undefined") oracleCloth.step(dt, aetherTime, motionEnergy, fxLevel)'
    if "oracleCloth.step(" not in text:
        anchor = "        if (camera) {"
        if anchor not in text:
            raise ValueError("lookTick anchor not found in Ellah_aether.qml")
        text = text.replace(anchor, cloth_step_call + "\n" + anchor, 1)

    if 'objectName: "L47"' in text and 'objectName: "L46"' in text:
        new_text, count = re.subn(
            r'    Model \{ objectName: "L46";[\s\S]*?objectName: "M47"[\s\S]*?\n        \} \}',
            block,
            text,
            count=1,
        )
        if count == 1:
            look_path.write_text(new_text, encoding="utf-8")
            return True
        return False

    if 'objectName: "L46"' in text:
        new_text, count = re.subn(
            r'    Model \{ objectName: "L46";[\s\S]*?\n        \} \}',
            block,
            text,
            count=1,
        )
        if count == 1:
            look_path.write_text(new_text, encoding="utf-8")
            return True
        return False

    needle = '    Model { objectName: "L45";'
    idx = text.find(needle)
    if idx < 0:
        raise ValueError("L45 marker not found in Ellah_aether.qml")
    end_idx = text.find("\n}", idx)
    if end_idx < 0:
        raise ValueError("Closing brace after L45 not found in Ellah_aether.qml")
    look_path.write_text(text[:end_idx] + "\n" + block + text[end_idx:], encoding="utf-8")
    return True


def tune_body_uniforms(look_path: Path = LOOK_QML) -> int:
    """Ease the wrist-knob dimming that turned her whole lower forearm murky (0.85 -> 0.30)."""
    text = look_path.read_text(encoding="utf-8")
    new_text, count = re.subn(r"property real uWrist: 0\.85\b", "property real uWrist: 0.30", text)
    if count:
        look_path.write_text(new_text, encoding="utf-8")
    return count


def install_oracle_veil(qq3d_dir: Path = QQ3D_DIR) -> dict[str, int | bool]:
    """Write L46 shaders, update body shell shaders, and wire unified gown into Ellah_aether.qml."""
    scene_dir = qq3d_dir / "aether_scene"
    shaders_dir = qq3d_dir / "aether_shaders"
    write_veil_shaders(shaders_dir)
    shells = apply_seamless_body_shader(shaders_dir)
    wired = wire_look_qml(qq3d_dir / "Ellah_aether.qml")
    tune_body_uniforms(qq3d_dir / "Ellah_aether.qml")
    meta = json.loads((scene_dir / "g26_meta.json").read_text(encoding="utf-8"))
    return {
        "verts": int(meta["verts"]),
        "shells_updated": shells,
        "wired": wired,
    }


if __name__ == "__main__":
    print(install_oracle_veil())
