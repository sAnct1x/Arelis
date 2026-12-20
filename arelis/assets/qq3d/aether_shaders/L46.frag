VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW;
VARYING float vU; VARYING float vEdge; VARYING float vRing; VARYING float vCurv;

void MAIN() {
  if (uAppL < 0.01) discard;
  vec3 N = normalize(vN);
  if (!gl_FrontFacing) N = -N;
  vec3 V = normalize(vV);
  float ndv = clamp(abs(dot(N, V)), 0.0, 1.0);

  float spk = clamp(uFX.x, 0.0, 1.0);
  float en = clamp(uEnergy, 0.0, 1.0);

  // Region factor: 1.0 on single-layer draped bodice & shoulder drape,
  // 0.0 on hips & overlapping lower skirt (sheer translucent silk under additive bloom).
  float bodiceMask = 1.0 - smoothstep(0.24, 0.40, vRing);

  // Tame horizontal-surface Fresnel spike on shoulder top (N ~ (0,1,0)) so strap matches chest.
  float ndvSafe = clamp(ndv + mix(0.14, 0.34, bodiceMask) * abs(N.y), 0.0, 1.0);
  float fres = pow(max(1e-4, 1.0 - ndvSafe), 2.25);
  // Under-bust & under-hip ledges face down at grazing: suppress bright horizontal Fresnel arcs
  float downFacing = smoothstep(0.12, 0.62, -N.y) * mix(0.45, 1.0, bodiceMask);
  fres *= 1.0 - 0.85 * downFacing;
  // Grazing upward-facing shoulder crest fades at silhouette so zero bright sliver pokes above shoulder
  float crestEdge = smoothstep(0.76, 0.96, N.y) * (1.0 - smoothstep(0.08, 0.34, ndv)) * bodiceMask;

  // Soft studio key + back-rim illumination so draped silk reads clearly on front, sides, and back
  vec3 L = normalize(vec3(-0.28, 0.52, 0.80));
  float key = clamp(dot(N, L) * 0.5 + 0.5, 0.0, 1.0);
  float sheen = pow(clamp(dot(N, L), 0.0, 1.0), 3.0);
  float curv = clamp(vCurv * mix(0.90, 1.05, bodiceMask), 0.0, 1.0) * (1.0 - 0.88 * downFacing);
  float microWeave = 0.985 + 0.015 * sin(vU * 220.0 + vRing * 78.0);

  // Soft feathered neckline/strap cross-fade + clean gossamer silk hem (zero smoky blur, zero teeth!)
  float upperFeather = mix(1.0, smoothstep(0.0, 0.26, vEdge), bodiceMask) * (1.0 - 0.78 * crestEdge);
  float hemMask = smoothstep(0.38, 0.58, vRing);
  float hemFeather = mix(1.0, smoothstep(0.0, 0.135, vEdge), hemMask);
  float edgeFeather = upperFeather * hemFeather;

  // Pure luminous amethyst-violet organza palette (additive blend: zero grey/mauve muddying!)
  vec3 deepViolet = vec3(0.30, 0.08, 1.00);
  vec3 lavenderSilk = vec3(0.62, 0.34, 1.00);

  vec3 col = mix(deepViolet, lavenderSilk, 0.24 + 0.42 * fres + 0.26 * curv + 0.18 * key);
  col *= microWeave * (1.0 + 0.10 * spk + 0.08 * en);

  // Even skirt opacity gently tapering near the lower calf hem so no horizontal shin band forms
  float flatBody = mix(0.148, 0.118, smoothstep(0.68, 1.0, vRing));
  float alpha = (flatBody + fres * mix(0.13, 0.11, bodiceMask) + curv * mix(0.06, 0.11, bodiceMask) + sheen * 0.06) * edgeFeather;

  if (!gl_FrontFacing) {
    col *= mix(0.60, 0.32, bodiceMask);
    alpha *= mix(0.50, 0.20, bodiceMask);
  }

  vec3 colCap = mix(vec3(0.44, 0.19, 0.80), vec3(0.40, 0.17, 0.74), bodiceMask);
  float alphaCap = mix(0.38, 0.32, bodiceMask);
  col = clamp(col * uAnim.x * uAppL, vec3(0.0), colCap);
  alpha = clamp(alpha * uAppL, 0.0, alphaCap);
  if (alpha < 0.004) discard;
  FRAGCOLOR = vec4(col, alpha);
  if (any(isnan(FRAGCOLOR)) || any(isinf(FRAGCOLOR))) discard;
}
