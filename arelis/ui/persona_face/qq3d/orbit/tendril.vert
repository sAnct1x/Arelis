// Living Branch (slender botanical bough): 32 ultra-fine main silk fibers (K=44)
// + 12 open-curl Filament-Tree side shoots (6 fibers each = 72 shoots, K_TWIG=24) -> 3136 cols.
layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;
layout(location = 0) out vec4 vColor;
layout(location = 1) out vec2 vLine;

const float K_MAIN = 44.0;
const float K_TWIG = 24.0;
const float F_TWIG = 32.0;
const float FIBERS = 104.0;                                // 32 main + 72 shoot fibers
const float C_TWIG = F_TWIG * K_MAIN;                      // 1408
const float COLS = C_TWIG + (FIBERS - F_TWIG) * K_TWIG;    // 3136

float wob(float f, float s, float k) {
    return 0.60 * sin(s * (5.0 + 3.5 * th(f, k)) + th(f, k + 1.0) * TAU + flow * 0.38)
         + 0.40 * cos(s * (9.0 + 4.5 * th(f, k + 2.0)) + th(f, k + 3.0) * TAU - flow * 0.28);
}

// Exact tree.vert / common.glsl open-curl botanical shoot leaving anchor along tangent & fanning out.
vec2 shootAt(float shootIdx, float s, float k, float prog, float styleNum) {
    bool lng = mod(shootIdx, 2.0) > 0.5;
    float at = (lng ? 0.14 : 0.24) + th(shootIdx, 11.0) * (lng ? 0.58 : 0.64);
    vec2 p = branchAt(at, prog);
    vec2 tn = branchAt(min(1.0, at + 0.012), prog) - branchAt(max(0.0, at - 0.012), prog);
    tn /= max(length(tn), 1e-4);
    float sd = th(shootIdx, 12.0) < 0.5 ? -1.0 : 1.0;
    float rot = sd * (0.36 + th(shootIdx, 13.0) * 0.44);
    vec2 dn = vec2(tn.x * cos(rot) - tn.y * sin(rot), tn.x * sin(rot) + tn.y * cos(rot));
    dn.y -= 0.16;
    dn = normalize(dn);
    float nearTip = at > 0.72 && (styleNum > 0.5 && styleNum != 2.0) ? 0.75 : 1.0;
    float L = (lng ? 48.0 + th(shootIdx, 14.0) * 32.0 : 26.0 + th(shootIdx, 14.0) * 26.0) * k * nearTip;
    vec2 e = p + dn * L;
    vec2 pp = vec2(-dn.y, dn.x);
    if (s <= 0.72) {
        return bez3(p, p + tn * L * 0.35, e - dn * L * 0.30 + pp * sd * L * 0.20, e, s / 0.72);
    }
    float q = (s - 0.72) / 0.28;
    float size = (5.5 + th(shootIdx, 15.0) * 7.5) * k;
    float turns = 0.52 + th(shootIdx, 16.0) * 0.24;
    float phi = sd * turns * TAU * pow(q, 1.2) + sin(flow * 0.45 + shootIdx) * 0.12 * q;
    float rc = size * (1.0 + 0.28 * q);
    vec2 c = e + pp * sd * size;
    vec2 r0 = -pp * sd;
    vec2 rr = vec2(r0.x * cos(phi) - r0.y * sin(phi), r0.x * sin(phi) + r0.y * cos(phi));
    return c + rr * rc;
}

void main() {
    float col = floor(qt_MultiTexCoord0.x * (COLS - 1.0) + 0.5);
    float f, s;
    if (col < C_TWIG) {
        f = floor(col / K_MAIN);
        s = (col - f * K_MAIN) / (K_MAIN - 1.0);
    } else {
        float c = col - C_TWIG;
        float i = floor(c / K_TWIG);
        f = F_TWIG + i;
        s = (c - i * K_TWIG) / (K_TWIG - 1.0);
    }
    float side = qt_MultiTexCoord0.y * 2.0 - 1.0;
    float k = max(0.55, view.y / 1080.0);
    float prog = clamp(progress, 0.0, 1.0);
    float pFade = sin(prog * PI * 0.5);

    vec2 P, P2;
    float halfW = (0.34 + th(f, 1.0) * 0.30) * k;
    float off = 0.0;
    float a = 0.0;
    float hot = 0.0;
    float gpos = s;

    if (f < F_TWIG) {
        P = branchAt(s, prog);
        P2 = branchAt(min(1.0, s + 0.015), prog);
        // Dramatic botanical taper: slender trunklet at orb (7.5px) -> delicate hairline tip (0.8px)
        float hw = 7.5 * k * pow(1.0 - s * 0.92, 1.55) + 0.75 * k;
        float th0 = th(f, 2.0) * TAU;
        float tw = (mod(f, 2.0) < 0.5 ? 1.0 : -1.0) * (0.9 + th(f, 3.0) * 1.1);
        float tipT = smoothstep(0.74, 1.0, s);
        float flare = 0.0;
        if (styleId < 0.5) {
            flare = -hw * 0.75 * tipT;
        } else if (styleId < 1.5) {
            flare = tipT * tipT * (14.0 * k + 4.0 * bloom * k) * (0.4 + 0.6 * th(f, 8.0));
        } else if (styleId < 2.5) {
            flare = sin(tipT * PI) * 4.5 * k;
        } else {
            flare = tipT * (20.0 * k + 4.0 * bloom * k) * sin(th0 + flow * 0.65);
        }
        float thb = th0 + TAU * tw * s + tw * flow * 0.36;
        off = (hw + flare) * cos(thb) + wob(f, s * 4.0, 4.0) * (1.2 * k + 0.18 * hw);

        float dep = 0.25 + 0.75 * pow(0.5 + 0.5 * sin(thb), 1.45);
        // Peaceful slow bioluminescent drift orb -> tip
        float pHead = fract(flow * 0.24 + floor(mod(f, 3.0)) * 0.33);
        float pDist = fract(s - pHead);
        float pkt = exp(-min(pDist, 1.0 - pDist) * 14.0);
        float endsFade = smoothstep(0.0, 0.06, s) * (1.0 - 0.35 * smoothstep(0.84, 1.0, s));
        bool aura = (f < 2.0);
        if (aura) {
            off *= 0.22;
            halfW = (4.2 * (1.0 - 0.65 * s) + 1.0) * k;
            a = 0.032 * endsFade * (0.85 + 0.25 * pkt);
            hot = 0.04;
        } else {
            a = (0.045 + 0.060 * pow(th(f, 6.0), 1.5)) * dep * endsFade * (1.0 + 0.65 * pkt);
            hot = clamp(pkt * 0.30 + tipT * 0.14 * bloom, 0.0, 0.48);
        }
        gpos = s;
    } else {
        float sf = f - F_TWIG;
        float shootIdx = floor(sf / 6.0);
        float sub = mod(sf, 6.0);
        P = shootAt(shootIdx, s, k, prog, styleId);
        P2 = shootAt(shootIdx, min(1.0, s + 0.02), k, prog, styleId);
        float at = (mod(shootIdx, 2.0) > 0.5 ? 0.14 : 0.24) + th(shootIdx, 11.0) * 0.62;
        off = ((th(sf, 2.0) * 2.0 - 1.0) * 2.1 * (1.0 - s) + wob(f, s * 3.0, 5.0) * 0.7) * k;
        float twigFade = smoothstep(0.0, 0.08, s) * (1.0 - smoothstep(0.58, 1.0, s));
        a = (0.055 + 0.055 * th(sub, 6.0)) * twigFade * pFade;
        halfW *= 0.80 - 0.45 * s;
        hot = 0.08 * (1.0 - s);
        gpos = clamp(at + s * 0.12, 0.0, 1.0);
    }

    vec2 dd = P2 - P;
    vec2 n = normalize(vec2(-dd.y, dd.x) + vec2(1e-6));
    vec2 X = P + n * off;

    float lead = smoothstep(prog + 0.03, prog - 0.12, gpos);
    float tipSpark = exp(-pow((gpos - prog) / 0.07, 2.0)) * smoothstep(0.04, 0.18, prog) * (1.0 - smoothstep(0.92, 1.0, prog));
    a *= lead * intensity * (0.72 + 0.28 * pFade) + tipSpark * 0.06 * intensity;

    float reach = halfW + 0.85;
    if (s <= 0.0 || s >= 1.0 || a <= 0.002 || prog <= 0.005) reach = 0.0;
    vec3 baseCol = (f < 2.0) ? gold.rgb : mix(gold.rgb, ice.rgb, 0.62);
    vec3 rgb = mix(baseCol, coreColor.rgb, clamp(hot + tipSpark * 0.20, 0.0, 0.50));
    vColor = vec4(rgb, clamp(a, 0.0, 0.45));
    vLine = vec2(side * reach, max(halfW, 0.30));
    gl_Position = qt_Matrix * vec4(X + n * side * reach, 0.0, 1.0);
}
