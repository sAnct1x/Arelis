// Shared uniform block for the GPU Navier-Stokes rolling-smoke display & wrap passes.
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float uTime;
    float uEnergy;
    float uAspect;
    vec2 uDyeTexel;
    vec2 uHer;
    vec2 uTreeBase;
    vec2 uTreeCrown;
    vec4 uIce;
    vec4 uGold;
    vec4 uCore;
};
