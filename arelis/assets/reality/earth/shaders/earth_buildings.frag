VARYING vec3 vWorldNormal;
VARYING vec3 vColor;
VARYING vec3 vWorldPos;

void MAIN()
{
    vec3 N = normalize(vWorldNormal);
    vec3 L = normalize(sunDir);
    vec3 V = normalize(CAMERA_POSITION - vWorldPos);
    float ndotl = max(dot(N, L), 0.0);
    float rim = pow(1.0 - abs(dot(N, V)), 2.5);
    vec3 col = vColor * (0.42 + 0.72 * ndotl) + vec3(0.18, 0.62, 0.88) * rim * 0.35;
    FRAGCOLOR = vec4(col, 0.90);
}
