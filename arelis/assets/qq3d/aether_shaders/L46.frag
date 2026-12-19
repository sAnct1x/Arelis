VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW;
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
