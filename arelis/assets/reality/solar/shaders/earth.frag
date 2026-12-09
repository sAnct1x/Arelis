VARYING vec3 vN;
VARYING vec3 vW;
VARYING vec2 vUv;

void MAIN() {
    vec3 N = normalize(vN);
    vec3 L = normalize(uSunPos - vW);
    vec3 V = normalize(CAMERA_POSITION - vW);
    float ndl = dot(N, L);
    float dayMask = smoothstep(-0.14, 0.18, ndl);
    float diff = max(ndl, 0.0);

    // Analytic Moon shadow on Earth (solar eclipse umbra/penumbra)
    float eclipseShadow = 1.0;
    if (uOccRadius > 1e-4 && diff > 0.0) {
        vec3 toOcc = uOccPos - vW;
        float proj = dot(toOcc, L);
        if (proj > 0.0 && proj < length(uSunPos - vW)) {
            float perp = length(toOcc - L * proj);
            eclipseShadow = smoothstep(uOccRadius * 0.72, uOccRadius * 1.35, perp);
        }
    }

    vec3 dayCol = texture(uDayTex, vUv).rgb;
    vec3 nightCol = texture(uNightTex, vUv).rgb;
    vec2 cloudUv = vec2(fract(vUv.x + uTime * 0.0012), vUv.y);
    float cloud = texture(uCloudTex, cloudUv).r;

    float oceanMask = clamp((dayCol.b - dayCol.r) * 2.8, 0.0, 1.0) * (1.0 - cloud * 0.85);
    vec3 H = normalize(L + V);
    float spec = pow(max(dot(N, H), 0.0), 36.0) * oceanMask * 0.42 * diff * eclipseShadow;

    vec3 litDay = mix(dayCol, vec3(0.96, 0.97, 1.0), cloud * 0.68) * (0.06 + 1.08 * diff * eclipseShadow) + vec3(spec);
    vec3 cityGlow = nightCol * vec3(1.35, 1.05, 0.68) * (1.0 - cloud * 0.55) * (1.0 - dayMask);
    vec3 col = litDay * dayMask + (dayCol * 0.045 + cityGlow) * (1.0 - dayMask);

    float fresnel = pow(1.0 - clamp(dot(N, V), 0.0, 1.0), 3.4);
    float sunRim = smoothstep(-0.25, 0.35, ndl);
    col += vec3(0.28, 0.62, 1.0) * fresnel * (0.14 + 0.65 * sunRim * eclipseShadow);

    FRAGCOLOR = vec4(col, 1.0);
}
