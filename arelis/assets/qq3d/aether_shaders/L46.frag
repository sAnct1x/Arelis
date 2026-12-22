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

  // Reference silvery pearl-lilac / ice-lavender couture organza palette (matches Draft A/B & hair!)
  // Ultra-sheer interior so her sculpted bust, waist & legs read through clearly, with crisp
  // bright silvery-lilac highlights on fold crests, grazing contours, and rolled-silk borders!
  vec3 sheerIris    = vec3(0.35, 0.20, 0.76);
  vec3 frostedLilac = vec3(0.78, 0.65, 1.00);
  vec3 pearlSilk    = vec3(0.96, 0.90, 1.00);

  float luster = clamp(0.08 + 0.48 * fres + 0.40 * curv + 0.14 * key + 0.22 * sheen, 0.0, 1.0);
  vec3 col = mix(sheerIris, frostedLilac, luster);
  col = mix(col, pearlSilk, clamp(0.74 * selvedge + 0.38 * curv + 0.24 * sheen, 0.0, 0.94));
  col *= 1.0 + 0.10 * spk + 0.08 * en;

  // Crystal-sheer organza interior (~0.038) with zero waist band + crisp silvery folds & selvedge
  float baseAlpha = 0.038;
  float fresW = mix(0.15, 0.11, bodiceMask);
  float curvW = mix(0.13, 0.075, bodiceMask);
  float alpha = (baseAlpha + fres * fresW + curv * curvW + sheen * 0.055 + selvedge * 0.25) * edgeCut;

  if (!isFront) {
    // Solid torso/shoulder occludes the far inner wall of the bodice/strap; keep sheer back skirt!
    float backKeep = smoothstep(0.32, 0.54, vRing);
    if (backKeep < 0.01) discard;
    col *= 0.50 * backKeep;
    alpha *= 0.36 * backKeep;
  }

  vec3 colCap = mix(vec3(0.88, 0.77, 1.00), vec3(0.84, 0.73, 0.98), bodiceMask);
  float alphaCap = mix(0.42, 0.35, bodiceMask);
  col = clamp(col * uAnim.x * uAppL, vec3(0.0), colCap);
  alpha = clamp(alpha * uAppL, 0.0, alphaCap);
  if (alpha < 0.004) discard;
  FRAGCOLOR = vec4(col, alpha);
  if (any(isnan(FRAGCOLOR)) || any(isinf(FRAGCOLOR))) discard;
}
