VARYING vec3 vWorldPos;
VARYING vec3 vWorldNormal;

void MAIN()
{
    vec3 N = normalize(vWorldNormal);
    vec3 V = normalize(CAMERA_POSITION - vWorldPos);
    vec3 L = normalize(sunDir);
    float ndotv = abs(dot(N, V));
    float fresnel = pow(1.0 - ndotv, 3.6);
    float sunSide = smoothstep(-0.35, 0.55, dot(N, L));
    vec3 col = mix(vec3(0.14, 0.34, 0.68), vec3(0.38, 0.74, 1.0), sunSide);
    float alpha = fresnel * (0.22 + 0.52 * sunSide);
    FRAGCOLOR = vec4(col, clamp(alpha, 0.0, 0.78));
}
