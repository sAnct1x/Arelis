// GPU Silk-Fluid Display Shader (QuickSurface.qml):
// Renders the live 512x288 float32 MacCormack Navier-Stokes + Vorticity Confinement dye
// buffer at full window resolution with 3D fluid-ridge specular silk sheen, pearlescent curl
// crests, deep cosmic-amethyst richness, and subtle atmospheric unity between Arelis & Tree.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(binding = 1) uniform sampler2D dyeTex;

float aspectDist2(vec2 a, vec2 b) {
    vec2 d = (a - b) * vec2(uAspect, 1.0);
    return dot(d, d);
}

void main() {
    vec2 uv = qt_TexCoord0;
    vec2 tx = uDyeTexel;

    // 5-tap sample for smooth sculptural fluid-ridge surface normal (N = grad(density))
    vec3 dC = texture(dyeTex, uv).rgb;
    vec3 dL = texture(dyeTex, uv - vec2(tx.x, 0.0)).rgb;
    vec3 dR = texture(dyeTex, uv + vec2(tx.x, 0.0)).rgb;
    vec3 dB = texture(dyeTex, uv - vec2(0.0, tx.y)).rgb;
    vec3 dT = texture(dyeTex, uv + vec2(0.0, tx.y)).rgb;

    float hC = dot(dC, vec3(0.42, 0.42, 0.36));
    float hL = dot(dL, vec3(0.42, 0.42, 0.36));
    float hR = dot(dR, vec3(0.42, 0.42, 0.36));
    float hB = dot(dB, vec3(0.42, 0.42, 0.36));
    float hT = dot(dT, vec3(0.42, 0.42, 0.36));

    // Fluid-ridge lighting: rolling Kelvin-Helmholtz curl folds catch pearlescent silk sheen!
    vec2 grad = vec2(hR - hL, hT - hB);
    float ridge = clamp(length(grad) * 9.5, 0.0, 1.0);
    vec3 N = normalize(vec3(-grad.x * 7.0, -grad.y * 7.0, 0.22));
    vec3 Lkey = normalize(vec3(-0.32, -0.58, 0.74));
    vec3 Lrim = normalize(vec3(0.68, 0.28, 0.56));
    float diff = smoothstep(-0.22, 1.0, dot(N, Lkey));
    float spec = pow(max(0.0, dot(N, normalize(Lkey + vec3(0.0, 0.0, 1.0)))), 16.0);
    float rim = pow(max(0.0, dot(N, Lrim)), 2.8);

    // Unified Filament cosmic palette: deep royal amethyst -> electric violet-lilac -> lilac-pearl
    // (rich violet saturation so crests glow like pearlescent amethyst smoke, never muddy grey!)
    vec3 deepAmethyst = mix(uGold.rgb * 0.72, vec3(0.24, 0.055, 0.72), 0.62);
    vec3 electricLilac = mix(vec3(0.46, 0.18, 0.92), uIce.rgb, 0.48);
    vec3 pearlIce = mix(uIce.rgb, vec3(0.92, 0.80, 1.00), 0.65);

    // Stratified 3-channel rolling smoke: luminous lilac-pearl curls folded inside velvety amethyst
    vec3 inkCol = deepAmethyst * pow(dC.r, 0.90) * 1.05
                + electricLilac * pow(dC.g, 0.96) * 0.92
                + pearlIce * pow(dC.b, 1.15) * 0.56;

    float mask = smoothstep(0.012, 0.25, hC);
    vec3 silkHighlight = mix(electricLilac, pearlIce, 0.64)
                       * (ridge * (0.36 + 0.56 * diff) + spec * 0.42 + rim * 0.20)
                       * mask;

    vec3 outRgb = (inkCol * (0.50 + 0.60 * diff) + silkHighlight) * (0.80 + 0.24 * uEnergy);

    // Smooth filmic compression so overlapping curls stay lush & velvety (zero white clipping!)
    outRgb = outRgb / (1.0 + outRgb * 0.76);

    // Subtle deep velvety cosmic aura uniting Arelis and the Filament Tree (easy on eyes 8+ hrs)
    float haloHer = exp(-aspectDist2(uv, uHer) * 2.1) * 0.075;
    float haloTree = exp(-aspectDist2(uv, uTreeCrown) * 1.8) * 0.050;
    outRgb += mix(deepAmethyst, electricLilac, 0.35) * (haloHer + haloTree);

    // Additive premultiplied light composited seamlessly over the Filament void
    fragColor = vec4(outRgb, 0.0) * qt_Opacity;
}
