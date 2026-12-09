VARYING vec3 vWorldPos;
VARYING vec3 vWorldNormal;
VARYING vec3 vLocalPos;
VARYING vec2 vUv;

void MAIN()
{
    vLocalPos = VERTEX;
    vec4 wp = MODEL_MATRIX * vec4(VERTEX, 1.0);
    vWorldPos = wp.xyz;
    vWorldNormal = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
    vUv = UV0;
    POSITION = MODELVIEWPROJECTION_MATRIX * vec4(VERTEX, 1.0);
}
