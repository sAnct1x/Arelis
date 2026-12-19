#define modelMatrix MODEL_MATRIX
#define viewMatrix VIEW_MATRIX
#define projectionMatrix PROJECTION_MATRIX
#define modelViewMatrix (VIEW_MATRIX * MODEL_MATRIX)
#define cameraPosition CAMERA_POSITION
#define texture2D texture
#define gl_Position POSITION
// aether.js skinPoint: bindM and the bone inverse live in the Skin's inverse bind poses, so the
// bone transform maps the bind-space point straight to world space (uModel * bindMInv is identity).
vec3 skinPoint(vec3 p, vec4 si, vec4 sw) { vec4 b = vec4(p, 1.0);
  vec4 s = BONE_TRANSFORMS[int(si.x)] * b * sw.x + BONE_TRANSFORMS[int(si.y)] * b * sw.y
         + BONE_TRANSFORMS[int(si.z)] * b * sw.z + BONE_TRANSFORMS[int(si.w)] * b * sw.w;
  return s.xyz; }
vec4 dqM2q(mat3 m) {
  float t = m[0][0] + m[1][1] + m[2][2]; vec4 q;
  if (t > 0.0) { float s = sqrt(t + 1.0) * 2.0; q = vec4((m[1][2] - m[2][1]) / s, (m[2][0] - m[0][2]) / s, (m[0][1] - m[1][0]) / s, 0.25 * s); }
  else if (m[0][0] > m[1][1] && m[0][0] > m[2][2]) { float s = sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2.0; q = vec4(0.25 * s, (m[1][0] + m[0][1]) / s, (m[2][0] + m[0][2]) / s, (m[1][2] - m[2][1]) / s); }
  else if (m[1][1] > m[2][2]) { float s = sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2.0; q = vec4((m[1][0] + m[0][1]) / s, 0.25 * s, (m[2][1] + m[1][2]) / s, (m[2][0] - m[0][2]) / s); }
  else { float s = sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2.0; q = vec4((m[2][0] + m[0][2]) / s, (m[2][1] + m[1][2]) / s, 0.25 * s, (m[0][1] - m[1][0]) / s); }
  return normalize(q);
}
vec4 dqMul(vec4 a, vec4 b) { return vec4(a.w * b.xyz + b.w * a.xyz + cross(a.xyz, b.xyz), a.w * b.w - dot(a.xyz, b.xyz)); }
vec3 dqRot(vec4 q, vec3 v) { return v + 2.0 * cross(q.xyz, cross(q.xyz, v) + q.w * v); }
void dqOf(mat4 M, out vec4 r, out vec4 d) { mat3 R = mat3(M); float sc = length(R[0]); r = dqM2q(R / max(sc, 1e-6)); d = 0.5 * dqMul(vec4(M[3].xyz, 0.0), r); }
VARYING vec3 vN; VARYING vec3 vV; VARYING vec3 vW; VARYING vec3 vO; VARYING vec2 vUv2;
VARYING float vCav; VARYING float vCavF; VARYING float vHand; VARYING float vWr;
void MAIN() { vec3 MORPHED_VERTEX = VERTEX; for (int k = 0; k < 20; k++) MORPHED_VERTEX += MORPH_WEIGHTS[k] * (MORPH_POSITION(k) - VERTEX);
  vO = MORPHED_VERTEX; vUv2 = UV0; vCav = UV1.x; vCavF = UV1.y; vHand = TANGENT.x; vWr = TANGENT.y;
  mat4 S = BONE_TRANSFORMS[JOINTS.x] * WEIGHTS.x + BONE_TRANSFORMS[JOINTS.y] * WEIGHTS.y
         + BONE_TRANSFORMS[JOINTS.z] * WEIGHTS.z + BONE_TRANSFORMS[JOINTS.w] * WEIGHTS.w;
  vec4 w = S * vec4(MORPHED_VERTEX, 1.0);
  vec3 wN = mat3(S) * NORMAL;
  if (TANGENT.z > 0.001) {
    vec4 r0, d0, r1, d1, r2, d2, r3, d3;
    dqOf(BONE_TRANSFORMS[JOINTS.x], r0, d0); dqOf(BONE_TRANSFORMS[JOINTS.y], r1, d1);
    dqOf(BONE_TRANSFORMS[JOINTS.z], r2, d2); dqOf(BONE_TRANSFORMS[JOINTS.w], r3, d3);
    float s1 = dot(r0, r1) < 0.0 ? -1.0 : 1.0;
    float s2 = dot(r0, r2) < 0.0 ? -1.0 : 1.0;
    float s3 = dot(r0, r3) < 0.0 ? -1.0 : 1.0;
    vec4 R = r0 * WEIGHTS.x + r1 * s1 * WEIGHTS.y + r2 * s2 * WEIGHTS.z + r3 * s3 * WEIGHTS.w;
    vec4 D = d0 * WEIGHTS.x + d1 * s1 * WEIGHTS.y + d2 * s2 * WEIGHTS.z + d3 * s3 * WEIGHTS.w;
    float L = max(length(R), 1e-6); vec4 dqR = R / L; vec4 dqD = D / L;
    float dqSc = length(mat3(BONE_TRANSFORMS[JOINTS.x])[0]);
    vec3 dqp = dqRot(dqR, MORPHED_VERTEX * dqSc) + 2.0 * (dqR.w * dqD.xyz - dqD.w * dqR.xyz + cross(dqR.xyz, dqD.xyz));
    w.xyz = mix(w.xyz, dqp, TANGENT.z);
    wN = mix(wN, dqRot(dqR, NORMAL), TANGENT.z);
  }
  vec4 mv = VIEW_MATRIX * w;
  vN = normalize(mat3(VIEW_MATRIX) * wN); vV = normalize(-mv.xyz);
  vW = w.xyz;
  POSITION = PROJECTION_MATRIX * mv;
}
