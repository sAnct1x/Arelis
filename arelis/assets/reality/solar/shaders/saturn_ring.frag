VARYING vec3 vN;
VARYING vec3 vW;
VARYING vec2 vUv;

void MAIN() {
    vec4 tex = texture(uRingTex, vec2(clamp(vUv.x, 0.0, 1.0), 0.5));
    // Analytic ray-sphere shadow cast by Saturn onto its rings
    vec3 toSun = normalize(uSunPos - vW);
    vec3 oc = vW - uPlanetPos;
    float b = dot(oc, toSun);
    float shadow = 1.0;
    if (b < 0.0) {
        vec3 closest = oc - toSun * b;
        float dist2 = dot(closest, closest);
        float r2 = uPlanetRadius * uPlanetRadius;
        shadow = smoothstep(r2 * 0.94, r2 * 1.06, dist2);
    }
    vec3 col = tex.rgb * (0.16 + 0.92 * shadow);
    FRAGCOLOR = vec4(col, tex.a * 0.92);
}
