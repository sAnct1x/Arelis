VARYING vec3 vN;
VARYING vec3 vW;
VARYING vec2 vUv;

void MAIN() {
    vec3 N = normalize(vN);
    vec3 V = normalize(CAMERA_POSITION - vW);
    float ndv = clamp(abs(dot(N, V)), 0.0, 1.0);
    float halo = pow(ndv, 2.8) * 0.85 + pow(ndv, 8.0) * 0.65;
    vec3 col = mix(vec3(1.0, 0.44, 0.10), vec3(1.0, 0.86, 0.55), pow(ndv, 1.8));
    FRAGCOLOR = vec4(col * halo * uGain, 1.0);
}
