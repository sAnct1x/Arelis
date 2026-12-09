VARYING vec3 vN;
VARYING vec3 vW;
VARYING vec2 vUv;

void MAIN() {
    vec3 col = texture(uSkyTex, vUv).rgb * uGain;
    FRAGCOLOR = vec4(col, 1.0);
}
