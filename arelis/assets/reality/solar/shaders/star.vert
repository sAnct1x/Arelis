VARYING vec2 vUv;
VARYING vec3 vTint;

void MAIN() {
    vec3 localOrigin = VERTEX - vec3(UV0.x, UV0.y, 0.0) * 0.01;
    vec3 origin = (MODEL_MATRIX * vec4(localOrigin, 1.0)).xyz;
    vec4 clip = VIEWPROJECTION_MATRIX * vec4(origin, 1.0);
    if (clip.w < 0.25) {
        POSITION = vec4(0.0, 0.0, -2.0, 1.0);
        vUv = vec2(0.0);
        vTint = vec3(0.0);
        return;
    }
    float px = max(1.1, UV1.x * max(uViewportW, 800.0) / 1920.0);
    vUv = UV0;
    clip.xy += vUv * vec2(px / max(uViewportW, 1.0), px / max(uViewportH, 1.0)) * clip.w * 2.0;
    POSITION = clip;
    vTint = COLOR.rgb;
}
