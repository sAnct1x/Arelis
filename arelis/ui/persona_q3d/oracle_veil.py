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
  vec3 N = normalize(vN);
  if (!gl_FrontFacing) N = -N;
  vec3 V = normalize(vV);
  float ndv = clamp(abs(dot(N, V)), 0.0, 1.0);
  float fres = pow(max(1e-4, 1.0 - ndv), 2.15);

  float spk = clamp(uFX.x, 0.0, 1.0);
  float en = clamp(uEnergy, 0.0, 1.0);

  // Region factor: 1.0 on single-layer draped bodice (richer & softly luminous like Draft A),
  // 0.0 on hips & overlapping lower skirt (ultra-sheer, zero bloom whiteout when folds stack).
  float bodiceMask = 1.0 - smoothstep(0.24, 0.40, vRing);

  // Soft studio key + back-rim illumination so draped silk reads clearly on front, sides, and back
  vec3 L = normalize(vec3(-0.28, 0.52, 0.80));
  float key = clamp(dot(N, L) * 0.5 + 0.5, 0.0, 1.0);
  float sheen = pow(clamp(dot(N, L), 0.0, 1.0), 3.0);
  float curv = clamp(vCurv * mix(0.88, 1.15, bodiceMask), 0.0, 1.0);
  float microWeave = 0.96 + 0.04 * sin(vU * 220.0 + vRing * 78.0);

  // Couture edge sheen only on free upper neckline; wispy gossamer feather on skirt hem & slit
  float topMask = 1.0 - smoothstep(0.06, 0.18, vRing);
  float topEdge = (1.0 - smoothstep(0.0, 0.16, vEdge)) * topMask;
  float hemMask = smoothstep(0.42, 0.65, vRing);
  float wispy = 0.06 * sin(vU * 34.0 + vRing * 10.0) + 0.04 * cos(vU * 58.0 - vRing * 8.0);
  float hemFeather = mix(1.0, smoothstep(0.0, 0.34 + wispy, vEdge), hemMask);

  // Rich pure amethyst-lavender silk palette matching Draft A (low green keeps bloom down)
  vec3 deepSilk = mix(uA * 0.90, vec3(0.32, 0.10, 0.78), 0.60);
  vec3 lilac = mix(uB, vec3(0.70, 0.42, 1.00), 0.64);

  vec3 col = mix(deepSilk, lilac, 0.24 + 0.30 * fres + 0.20 * curv + 0.16 * key + 0.06 * topEdge);
  col += lilac * (fres * mix(0.14, 0.24, bodiceMask) + curv * mix(0.07, 0.16, bodiceMask) + sheen * 0.08 + topEdge * 0.05) * (1.0 + 0.08 * spk + 0.06 * en);
  col *= microWeave;
  if (!gl_FrontFacing) col *= mix(0.62, 0.78, bodiceMask);

  // Bodice veil reads clearly over chest & back; skirt stays luminous purple under AetherBloom
  float flatBody = mix(0.072, 0.195, bodiceMask);
  float alpha = (flatBody + fres * mix(0.18, 0.26, bodiceMask) + curv * mix(0.09, 0.18, bodiceMask) + sheen * 0.06 + topEdge * 0.04) * hemFeather;
  alpha *= gl_FrontFacing ? 1.0 : mix(0.50, 0.68, bodiceMask);

  vec3 colCap = mix(vec3(0.35, 0.17, 0.52), vec3(0.45, 0.27, 0.58), bodiceMask);
  float alphaCap = mix(0.29, 0.40, bodiceMask);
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
        float torsoGrad = smoothstep(0.06, 0.30, vO.y) * (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.04, vO.y));
        float flowSheen = 0.5 + 0.5 * sin(vO.y * 7.5 - uTime * 0.45 + vO.x * 3.0);
        float obsidianTone = 1.0 - 0.40 * smoothstep(0.16, 1.48, vO.y) * (0.28 + 0.72 * ndv);
        col *= obsidianTone;
        col += mix(uA, uB, 0.45) * torsoGrad * body * (0.04 + 0.03 * flowSheen + 0.16 * pow(1.0 - ndv, 2.1));
      }"""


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
        new_text = text.replace(
            "t = mix(t, tc*0.14 + t*0.10, min(uForm, 1.0) * (1.0 - arm));",
            "t = mix(t, tc*0.12 + t*0.08, min(uForm, 1.0) * (1.0 - 0.18 * arm));",
        )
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
    return """    Model { objectName: "L46"; depthBias: 5600
        geometry: OracleClothGeometry { id: oracleCloth; objectName: "oracleCloth"; targetNode: node; source: Qt.resolvedUrl("aether_scene/g26") }
        materials: CustomMaterial { objectName: "M46"; shadingMode: CustomMaterial.Unshaded; sourceBlend: CustomMaterial.SrcAlpha; destinationBlend: CustomMaterial.OneMinusSrcAlpha; cullMode: Material.NoCulling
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


def install_oracle_veil(qq3d_dir: Path = QQ3D_DIR) -> dict[str, int | bool]:
    """Write L46 shaders, update body shell shaders, and wire unified gown into Ellah_aether.qml."""
    scene_dir = qq3d_dir / "aether_scene"
    shaders_dir = qq3d_dir / "aether_shaders"
    write_veil_shaders(shaders_dir)
    shells = apply_seamless_body_shader(shaders_dir)
    wired = wire_look_qml(qq3d_dir / "Ellah_aether.qml")
    meta = json.loads((scene_dir / "g26_meta.json").read_text(encoding="utf-8"))
    return {
        "verts": int(meta["verts"]),
        "shells_updated": shells,
        "wired": wired,
    }


if __name__ == "__main__":
    print(install_oracle_veil())
