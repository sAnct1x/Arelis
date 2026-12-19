// Shared uniform block for the Living Branch GPU shaders (QuickTendril.qml).
// build_orbit_shaders.py prepends this to tendril.vert / tendril_line.frag / tendril_bloom.frag.
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float progress;
    float intensity;
    float flow;
    float styleId;
    float bloom;
    vec2 view;
    vec2 source;
    vec2 target;
    vec4 ice;
    vec4 gold;
    vec4 coreColor;
};

const float PI = 3.14159265358979;
const float TAU = 6.28318530717959;

float th(float i, float k) { return fract(sin(i * 12.9898 + k * 78.233) * 43758.5453); }

vec2 bez3(vec2 a, vec2 b, vec2 c, vec2 d, float s) {
    float o = 1.0 - s;
    return o * o * o * a + 3.0 * o * o * s * b + 3.0 * o * s * s * c + s * s * s * d;
}

// Graceful willow/Filament overarching bough leaving source toward target.
vec2 spineAt(float s) {
    vec2 dd = target - source;
    float L = max(length(dd), 1.0);
    vec2 dir = dd / L;
    vec2 perp = vec2(-dir.y, dir.x);
    // Outward side-bow keeps the arch lofty (never dipping awkwardly downward in screen space).
    float lift = min(155.0, max(44.0, L * 0.28));
    float lowBias = (abs(styleId - 2.0) < 0.5) ? 1.25 : 1.0;
    vec2 sw1 = vec2(sin(flow * 0.52) * 5.0, cos(flow * 0.44) * 7.0);
    vec2 sw2 = vec2(cos(flow * 0.46) * 4.0, sin(flow * 0.58) * 6.0);
    vec2 archUp = vec2(0.0, -lift * 0.65 * lowBias) + perp * (lift * 0.34);
    vec2 tipIn = normalize(vec2(-dir.x, -dir.y - 0.32));
    vec2 c1 = source + dir * (L * 0.30) + archUp + sw1;
    vec2 c2 = target + tipIn * (L * 0.28) + vec2(0.0, -lift * 0.22) + sw2;
    return bez3(source, c1, c2, target, clamp(s, 0.0, 1.0));
}

// Slight dynamic extension/graceful unfurl as progress -> 1.0.
vec2 branchAt(float s, float prog) {
    vec2 p = spineAt(s);
    float settle = (1.0 - smoothstep(0.0, 1.0, prog)) * sin(PI * clamp(s, 0.0, 1.0));
    return p + vec2(-10.0 * settle, -18.0 * settle);
}
