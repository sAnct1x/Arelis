VARYING vec3 vWorldNormal;
VARYING vec3 vColor;
VARYING vec3 vWorldPos;

void MAIN()
{
    vWorldNormal = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
    vWorldPos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
    vColor = COLOR.rgb;
    POSITION = MODELVIEWPROJECTION_MATRIX * vec4(VERTEX, 1.0);
}
