// Unified Foreground Rolling-Smoke Wrap (QuickSurface.qml, drawn over the tree + avatar):
// Samples the EXACT SAME live Navier-Stokes rolling-smoke texture. Its alpha channel is the
// wrap mask the solver builds from her real silhouette and the tree's real limbs
// (aether_fluid.py / aether_geometry.py):
//   1. A Fresnel-like shell of her dress silhouette: sheer across the front of her curves,
//      richest hugging her outer bust/waist/hip/thigh contour, fading off past it. Zero over
//      her face and arms; her midriff bare.
//   2. Soft tubes along the Filament Tree's trunk and limbs, so smoke weaves in front of them.
// Over her the smoke partially occludes her (a veil in front, not light added on top); over
// the tree it stays purely additive so the crisp fibers are never dimmed.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(binding = 1) uniform sampler2D dyeTex;

void main() {
    vec2 uv = qt_TexCoord0;
    vec2 tx = uDyeTexel;

    vec4 c4 = texture(dyeTex, uv);
    float wrapMask = c4.a;
    if (wrapMask < 0.004) {
        fragColor = vec4(0.0);
        return;
    }

    vec3 dC = c4.rgb;
    vec4 L4 = texture(dyeTex, uv - vec2(tx.x, 0.0));
    vec4 R4 = texture(dyeTex, uv + vec2(tx.x, 0.0));
    vec4 B4 = texture(dyeTex, uv - vec2(0.0, tx.y));
    vec4 T4 = texture(dyeTex, uv + vec2(0.0, tx.y));

    const vec3 W = vec3(0.42, 0.42, 0.36);
    float hC = dot(dC, W);
    vec2 grad = vec2(dot(R4.rgb, W) - dot(L4.rgb, W), dot(T4.rgb, W) - dot(B4.rgb, W));
    float ridge = clamp(length(grad) * 11.5, 0.0, 1.0);

    // Silhouette-edge normal from the mask: a pearlescent rim where smoke wraps round her side
    vec2 mgrad = vec2(R4.a - L4.a, T4.a - B4.a);
    float rimEdge = clamp(length(mgrad) * 6.0, 0.0, 1.0);

    vec3 deepAmethyst = mix(uGold.rgb * 0.72, vec3(0.24, 0.055, 0.72), 0.62);
    vec3 electricLilac = mix(vec3(0.46, 0.18, 0.92), uIce.rgb, 0.48);
    vec3 pearlIce = mix(uIce.rgb, vec3(0.92, 0.80, 1.00), 0.65);

    float dens = smoothstep(0.012, 0.30, hC);
    vec3 smokeCol = deepAmethyst * dC.r * 0.94
                  + electricLilac * dC.g * 0.82
                  + pearlIce * (dC.b * 0.28 + (ridge * 0.46 + rimEdge * 0.08) * dens);

    vec3 outRgb = smokeCol * wrapMask * 0.78 * (0.82 + 0.18 * uEnergy);
    outRgb = outRgb / (1.0 + outRgb * 1.55);

    // Velvet veil depth over her only (never over the tree's fibers)
    float overHer = 1.0 - smoothstep(0.11, 0.18, abs(uv.x - uHer.x));
    float veil = clamp(dens * wrapMask * 0.72, 0.0, 0.54) * overHer;
    outRgb += deepAmethyst * veil * 0.18;
    fragColor = vec4(outRgb, veil) * qt_Opacity;
}
