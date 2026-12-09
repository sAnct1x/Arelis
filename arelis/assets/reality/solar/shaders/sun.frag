VARYING vec3 vN;
VARYING vec3 vW;
VARYING vec2 vUv;

void MAIN() {
    vec3 N = normalize(vN);
    vec3 V = normalize(CAMERA_POSITION - vW);
    float ndv = clamp(dot(N, V), 0.0, 1.0);

    vec2 uv1 = vec2(fract(vUv.x + uTime * 0.004), vUv.y);
    vec2 uv2 = vec2(fract(vUv.x - uTime * 0.0025 + 0.37), clamp(vUv.y + sin(vUv.x * 18.0 + uTime * 0.4) * 0.004, 0.01, 0.99));
    vec3 c1 = texture(uSunTex, uv1).rgb;
    vec3 c2 = texture(uSunTex, uv2).rgb;
    vec3 base = mix(c1, c2, 0.42);

    // Physical limb darkening + incandescent photosphere boost
    float limb = pow(ndv, 0.42);
    vec3 hotCore = vec3(1.55, 1.32, 0.95);
    vec3 limbTint = vec3(1.25, 0.42, 0.08);
    vec3 col = base * mix(limbTint, hotCore, limb) * uGain;
    FRAGCOLOR = vec4(col, 1.0);
}
