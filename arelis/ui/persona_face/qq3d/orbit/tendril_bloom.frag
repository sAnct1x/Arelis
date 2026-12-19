// Quiet peaceful botanical mist at her fingertip / open palm / cradle (zero harsh glare).
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

void main() {
    vec2 p = (qt_TexCoord0 - 0.5) * 2.0;
    float r = length(p);
    float ang = atan(p.y, p.x);

    float palmBias = (styleId > 0.5 && styleId < 1.5) || (styleId > 2.5) ? 1.24 : 0.92;
    float petals = 0.86 + 0.14 * sin(5.0 * ang + flow * 0.75) * cos(3.0 * ang - flow * 0.45);
    float halo = exp(-r * r * (4.6 / palmBias)) * 0.15 * petals;
    float heart = exp(-r * r * (18.0 / palmBias)) * 0.14;
    float env = (1.0 - smoothstep(0.68, 0.99, r)) * clamp(bloom, 0.0, 1.1) * clamp(intensity, 0.0, 1.2);

    vec3 baseGlow = mix(gold.rgb, ice.rgb, 0.55);
    vec3 glowCol = baseGlow * halo + mix(ice.rgb, coreColor.rgb, 0.25) * heart;
    fragColor = vec4(glowCol * env, 0.0) * qt_Opacity;
}
