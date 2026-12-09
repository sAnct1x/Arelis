VARYING vec2 vUv;
VARYING vec3 vTint;

void MAIN() {
    float d = length(vUv);
    float a = 1.0 - smoothstep(0.25, 1.0, d);
    float core = exp(-d * d * 4.5);
    FRAGCOLOR = vec4(vTint * (0.45 * a + 0.75 * core), a);
}
