VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW;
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
