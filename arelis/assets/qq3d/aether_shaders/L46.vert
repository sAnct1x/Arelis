VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW;
VARYING float vU; VARYING float vEdge; VARYING float vRing; VARYING float vCurv;

void MAIN() {
  vU = UV0.x;
  vEdge = UV0.y;
  vRing = UV1.x;
  vCurv = clamp(UV1.y, 0.0, 1.0);

  vec4 w = MODEL_MATRIX * vec4(VERTEX, 1.0);
  vec3 rawN = mat3(MODEL_MATRIX) * NORMAL;
  vec3 wN = length(rawN) > 1e-5 ? normalize(rawN) : vec3(0.0, 0.0, 1.0);

  vec4 mv = VIEW_MATRIX * w;
  vN = normalize(mat3(VIEW_MATRIX) * wN);
  vV = normalize(-mv.xyz);
  vW = w.xyz;
  POSITION = PROJECTION_MATRIX * mv;
}
