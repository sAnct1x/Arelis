VARYING vec3 vWorldPos;
VARYING vec3 vWorldNormal;
VARYING vec3 vLocalPos;
VARYING vec2 vUv;

const float PI = 3.14159265359;

void MAIN()
{
    vec3 N = normalize(vWorldNormal);
    vec3 L = normalize(sunDir);
    vec3 V = normalize(CAMERA_POSITION - vWorldPos);
    float ndotl = dot(N, L);

    vec3 dayCol = texture(dayMap, vUv).rgb;
    vec3 nightCol = texture(nightMap, vUv).rgb;
    vec2 cloudUv = vec2(fract(vUv.x + cloudDrift), vUv.y);
    float clouds = texture(cloudMap, cloudUv).r;

    // Seamless two-ring Web-Mercator tile LOD (wide backdrop + crisp inner detail patch)
    float patchAlpha = 0.0;
    vec3 patchCol = dayCol;
    if (bgPatchEnabled > 0.5 || patchEnabled > 0.5) {
        vec3 ln = normalize(vLocalPos);
        float latRad = asin(clamp(ln.y, -0.996, 0.996));
        float lonRad = atan(ln.x, ln.z);
        float mx = lonRad / (2.0 * PI) + 0.5;
        float my = 0.5 - log(tan(latRad) + 1.0 / cos(latRad)) / (2.0 * PI);

        if (bgPatchEnabled > 0.5) {
            vec4 bg = bgPatchBounds;
            if (mx >= bg.x && mx <= bg.y && my >= bg.z && my <= bg.w) {
                float bu = (mx - bg.x) / max(1e-6, bg.y - bg.x);
                float bv = (my - bg.z) / max(1e-6, bg.w - bg.z);
                float bedge = min(min(bu, 1.0 - bu), min(bv, 1.0 - bv));
                patchAlpha = smoothstep(0.0, 0.08, bedge);
                patchCol = texture(bgPatchMap, vec2(bu, 1.0 - bv)).rgb;
            }
        }
        if (patchEnabled > 0.5) {
            vec4 b = patchBounds;
            if (mx >= b.x && mx <= b.y && my >= b.z && my <= b.w) {
                float pu = (mx - b.x) / max(1e-6, b.y - b.x);
                float pv = (my - b.z) / max(1e-6, b.w - b.z);
                float edge = min(min(pu, 1.0 - pu), min(pv, 1.0 - pv));
                float innerA = smoothstep(0.0, 0.08, edge);
                vec3 innerCol = texture(patchMap, vec2(pu, 1.0 - pv)).rgb;
                patchCol = mix(patchCol, innerCol, innerA);
                patchAlpha = max(patchAlpha, innerA);
            }
        }
    }

    float dayFactor = smoothstep(-0.14, 0.22, ndotl);
    float diffuse = max(ndotl, 0.0);

    vec3 color;
    if (styleMode < 0.5) {
        // Satellite mode: blend high-res Esri tiles with 2K base + clouds + night lights
        vec3 surf = mix(dayCol, patchCol, patchAlpha);
        float cloudVis = clouds * (1.0 - patchAlpha * 0.78) * showClouds;
        vec3 dayLit = mix(surf, vec3(0.95, 0.97, 1.0), cloudVis * 0.72) * (0.14 + 0.96 * diffuse);

        // Specular ocean glint on base satellite view
        float oceanMask = smoothstep(0.02, 0.14, surf.b - max(surf.r, surf.g)) * (1.0 - cloudVis);
        vec3 H = normalize(L + V);
        float spec = pow(max(dot(N, H), 0.0), 42.0) * oceanMask * 0.45 * dayFactor;

        // From space (patchAlpha=0), show Black Marble city lights on the night hemisphere.
        // When zoomed into crisp Esri tiles (patchAlpha->1), fade out low-res 2K night lights
        // and reveal the high-res imagery with readable moonlit/tactical night illumination.
        float nightGlow = (1.0 - cloudVis * 0.55) * (1.0 - patchAlpha * 0.92);
        vec3 nightSurfTint = mix(vec3(0.035, 0.055, 0.095), vec3(0.62, 0.70, 0.82), patchAlpha);
        vec3 nightLit = nightCol * vec3(1.15, 0.92, 0.65) * 1.45 * nightGlow
                        + surf * nightSurfTint;
        color = mix(nightLit, dayLit + vec3(spec), dayFactor);
    } else if (styleMode < 1.5) {
        // Dark Tactical mode: crisp dark cartography + subtle solar shading
        vec3 baseDark = mix(dayCol * vec3(0.10, 0.14, 0.20) + nightCol * 0.65, patchCol, patchAlpha);
        float shade = mix(0.72, 1.08, dayFactor);
        color = baseDark * shade;
    } else {
        // Streets mode: crisp OSM cartography + gentle day/night shading
        vec3 baseStreet = mix(dayCol, patchCol, patchAlpha);
        float shade = mix(0.55, 1.02, dayFactor);
        color = baseStreet * shade;
    }

    // Live global RainViewer precipitation radar overlay
    if (radarEnabled > 0.5) {
        vec3 ln = normalize(vLocalPos);
        float latRad = asin(clamp(ln.y, -0.996, 0.996));
        float lonRad = atan(ln.x, ln.z);
        float mx = lonRad / (2.0 * PI) + 0.5;
        float my = 0.5 - log(tan(latRad) + 1.0 / cos(latRad)) / (2.0 * PI);
        vec4 rb = radarBounds;
        if (mx >= rb.x && mx <= rb.y && my >= rb.z && my <= rb.w) {
            float ru = (mx - rb.x) / max(1e-6, rb.y - rb.x);
            float rv = (my - rb.z) / max(1e-6, rb.w - rb.z);
            vec4 radCol = texture(radarMap, vec2(ru, 1.0 - rv));
            color = mix(color, radCol.rgb * 1.15, radCol.a * 0.68);
        }
    }

    // Optional subtle lat/lon graticule grid
    if (showGrid > 0.5) {
        vec3 ln = normalize(vLocalPos);
        float latDeg = degrees(asin(clamp(ln.y, -1.0, 1.0)));
        float lonDeg = degrees(atan(ln.x, ln.z));
        float gLat = abs(fract(latDeg / 15.0 + 0.5) - 0.5) * 15.0;
        float gLon = abs(fract(lonDeg / 15.0 + 0.5) - 0.5) * 15.0;
        float line = 1.0 - smoothstep(0.08, 0.20, min(gLat, gLon));
        color = mix(color, vec3(0.38, 0.72, 0.96), line * 0.22);
    }

    // Twilight & Rayleigh atmospheric rim glow
    float rim = pow(1.0 - max(dot(N, V), 0.0), 3.2);
    float twilight = exp(-pow((ndotl + 0.02) * 7.0, 2.0));
    color += vec3(0.95, 0.44, 0.18) * twilight * 0.16 * (1.0 - step(0.5, styleMode) * 0.6);
    color += vec3(0.28, 0.62, 1.0) * rim * (0.28 + 0.62 * dayFactor);

    FRAGCOLOR = vec4(color, 1.0);
}
