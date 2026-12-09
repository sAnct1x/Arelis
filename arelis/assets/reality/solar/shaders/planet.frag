VARYING vec3 vN;
VARYING vec3 vW;
VARYING vec2 vUv;

void MAIN() {
    vec3 N = normalize(vN);
    vec3 L = normalize(uSunPos - vW);
    vec3 V = normalize(CAMERA_POSITION - vW);
    float ndl = dot(N, L);
    float diff = max(ndl, 0.0);
    float wrap = smoothstep(-0.20, 0.28, ndl);

    // Analytic ring shadow cast onto Saturn's cloud tops
    float ringShadow = 1.0;
    if (uHasRingShadow > 0.5 && diff > 0.0) {
        float denom = dot(L, uRingNormal);
        if (abs(denom) > 1e-4) {
            float tHit = dot(uPlanetPos - vW, uRingNormal) / denom;
            if (tHit > 0.0) {
                vec3 hitP = vW + L * tHit;
                float rRatio = length(hitP - uPlanetPos) / max(uPlanetRadius, 1e-4);
                if (rRatio >= 1.282 && rRatio <= 2.349) {
                    // Cassini division gap (ratio ~1.95..2.03) lets sunlight through
                    float cassini = smoothstep(1.93, 1.96, rRatio) * (1.0 - smoothstep(2.01, 2.05, rRatio));
                    float cRingFade = smoothstep(1.28, 1.56, rRatio);
                    ringShadow = mix(1.0, 0.24 + 0.72 * cassini, 0.35 + 0.65 * cRingFade);
                }
            }
        }
    }

    // Analytic spherical eclipse shadow (e.g., Earth eclipsing the Moon)
    float eclipseShadow = 1.0;
    if (uOccRadius > 1e-4 && diff > 0.0) {
        vec3 toOcc = uOccPos - vW;
        float proj = dot(toOcc, L);
        if (proj > 0.0 && proj < length(uSunPos - vW)) {
            float perp = length(toOcc - L * proj);
            eclipseShadow = smoothstep(uOccRadius * 0.85, uOccRadius * 1.18, perp);
        }
    }

    float shadow = ringShadow * (0.12 + 0.88 * eclipseShadow);
    vec3 texCol = texture(uTex, vUv).rgb;
    vec3 col = texCol * (0.055 + (0.98 * diff * 0.92 + 0.08 * wrap) * shadow);

    if (uAtmoStrength > 0.01) {
        float fresnel = pow(1.0 - clamp(dot(N, V), 0.0, 1.0), 3.2);
        float sunSide = smoothstep(-0.22, 0.35, ndl);
        col += uAtmoColor * fresnel * uAtmoStrength * (0.12 + 0.55 * sunSide * shadow);
    }

    FRAGCOLOR = vec4(col, 1.0);
}
