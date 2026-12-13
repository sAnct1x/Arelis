// GLSL shaders and dual-quaternion skinning patch for the three.js aether scene.

export function patchDualQuatSkinning(THREE) {
  // v13: elbow volume. Linear blend skinning collapses the forearm/biceps where the elbow bends (the "candy wrapper").
  // Vertices weighted only to arm bones (aElb, baked from skin weights) are skinned with dual quaternions instead,
  // which keeps their volume; everything else (face, hands, shoulders, legs) keeps the exact linear skinning, and aElb is
  // smooth at the edges so there is no seam. Applies to every skinned layer (hard body, depth, shell) so they stay in register.
  THREE.ShaderChunk.skinning_pars_vertex += /* glsl */`
#ifdef USE_SKINNING
  attribute float aElb;
  vec4 m2q(mat3 m){ float t=m[0][0]+m[1][1]+m[2][2]; vec4 q;
    if(t>0.0){ float s=sqrt(t+1.0)*2.0; q=vec4((m[1][2]-m[2][1])/s,(m[2][0]-m[0][2])/s,(m[0][1]-m[1][0])/s,0.25*s); }
    else if(m[0][0]>m[1][1]&&m[0][0]>m[2][2]){ float s=sqrt(1.0+m[0][0]-m[1][1]-m[2][2])*2.0; q=vec4(0.25*s,(m[1][0]+m[0][1])/s,(m[2][0]+m[0][2])/s,(m[1][2]-m[2][1])/s); }
    else if(m[1][1]>m[2][2]){ float s=sqrt(1.0+m[1][1]-m[0][0]-m[2][2])*2.0; q=vec4((m[1][0]+m[0][1])/s,0.25*s,(m[2][1]+m[1][2])/s,(m[2][0]-m[0][2])/s); }
    else { float s=sqrt(1.0+m[2][2]-m[0][0]-m[1][1])*2.0; q=vec4((m[2][0]+m[0][2])/s,(m[2][1]+m[1][2])/s,0.25*s,(m[0][1]-m[1][0])/s); }
    return normalize(q); }
  vec4 qmul(vec4 a, vec4 b){ return vec4(a.w*b.xyz+b.w*a.xyz+cross(a.xyz,b.xyz), a.w*b.w-dot(a.xyz,b.xyz)); }
  vec3 qrot(vec4 q, vec3 v){ return v + 2.0*cross(q.xyz, cross(q.xyz, v) + q.w*v); }
  void dqOf(mat4 M, out vec4 r, out vec4 d){ mat3 R=mat3(M); float sc=length(R[0]); r=m2q(R/max(sc,1e-6)); d=0.5*qmul(vec4(M[3].xyz,0.0), r); }
#endif
`;
  THREE.ShaderChunk.skinning_vertex = THREE.ShaderChunk.skinning_vertex.replace('transformed = ( bindMatrixInverse * skinned ).xyz;', `transformed = ( bindMatrixInverse * skinned ).xyz;
  if (aElb > 0.001) { vec3 dqp = ( bindMatrixInverse * vec4( qrot(dqR, skinVertex.xyz) + 2.0*( dqR.w*dqD.xyz - dqD.w*dqR.xyz + cross(dqR.xyz, dqD.xyz) ), 1.0 ) ).xyz;
    transformed = mix(transformed, dqp, aElb); }`);
  THREE.ShaderChunk.skinbase_vertex += /* glsl */`
#ifdef USE_SKINNING
  vec4 dqR = vec4(0.0,0.0,0.0,1.0), dqD = vec4(0.0);
  if (aElb > 0.001) { vec4 r0,d0,r1,d1,r2,d2,r3,d3; dqOf(boneMatX,r0,d0); dqOf(boneMatY,r1,d1); dqOf(boneMatZ,r2,d2); dqOf(boneMatW,r3,d3);
    float s1=sign(dot(r0,r1)+1e-6), s2=sign(dot(r0,r2)+1e-6), s3=sign(dot(r0,r3)+1e-6);
    vec4 R=r0*skinWeight.x + r1*s1*skinWeight.y + r2*s2*skinWeight.z + r3*s3*skinWeight.w;
    vec4 D=d0*skinWeight.x + d1*s1*skinWeight.y + d2*s2*skinWeight.z + d3*s3*skinWeight.w;
    float L=length(R); dqR=R/L; dqD=D/L; }
#endif
`;
  THREE.ShaderChunk.skinnormal_vertex = THREE.ShaderChunk.skinnormal_vertex.replace('objectNormal = vec4( skinMatrix * vec4( objectNormal, 0.0 ) ).xyz;', `vec3 nB = objectNormal; objectNormal = vec4( skinMatrix * vec4( objectNormal, 0.0 ) ).xyz;
  if (aElb > 0.001) objectNormal = mix(objectNormal, mat3(bindMatrixInverse) * qrot(dqR, mat3(bindMatrix) * nB), aElb);`);
}

// ---------- shared GLSL ----------
export const NOISE = /* glsl */`
  vec3 hash3(vec3 p){ p=vec3(dot(p,vec3(127.1,311.7,74.7)),dot(p,vec3(269.5,183.3,246.1)),dot(p,vec3(113.5,271.9,124.6)));
    return -1.0+2.0*fract(sin(p)*43758.5453123); }
  float noise(vec3 p){ vec3 i=floor(p), f=fract(p); vec3 u=f*f*(3.0-2.0*f);
    return mix(mix(mix(dot(hash3(i),f),dot(hash3(i+vec3(1,0,0)),f-vec3(1,0,0)),u.x),
                   mix(dot(hash3(i+vec3(0,1,0)),f-vec3(0,1,0)),dot(hash3(i+vec3(1,1,0)),f-vec3(1,1,0)),u.x),u.y),
               mix(mix(dot(hash3(i+vec3(0,0,1)),f-vec3(0,0,1)),dot(hash3(i+vec3(1,0,1)),f-vec3(1,0,1)),u.x),
                   mix(dot(hash3(i+vec3(0,1,1)),f-vec3(0,1,1)),dot(hash3(i+vec3(1,1,1)),f-vec3(1,1,1)),u.x),u.y),u.z); }`;

// Skin a bind-pose point with the shared skeleton's bone texture (same layout as three's skinning chunk).
export const SKIN = /* glsl */`
  uniform highp sampler2D boneTex; uniform mat4 bindM; uniform mat4 bindMInv; uniform mat4 uModel;
  mat4 boneM(float i){ int size=textureSize(boneTex,0).x; int j=int(i)*4; int x=j%size; int y=j/size;
    return mat4(texelFetch(boneTex,ivec2(x,y),0),texelFetch(boneTex,ivec2(x+1,y),0),texelFetch(boneTex,ivec2(x+2,y),0),texelFetch(boneTex,ivec2(x+3,y),0)); }
  vec3 skinPoint(vec3 p, vec4 si, vec4 sw){ vec4 b=bindM*vec4(p,1.0);
    vec4 s=boneM(si.x)*b*sw.x + boneM(si.y)*b*sw.y + boneM(si.z)*b*sw.z + boneM(si.w)*b*sw.w;
    return (uModel*(bindMInv*s)).xyz; }`;

// ---------- body shell: rim + dense irregular threads + inner glow ----------
export const SHELL_VS = /* glsl */`
  #include <common>
  #include <morphtarget_pars_vertex>
  #include <skinning_pars_vertex>
  varying vec3 vN; varying vec3 vV; varying vec3 vW; varying vec3 vO; varying vec2 vUv2;
  attribute float aCav; attribute float aCavF; varying float vCav; varying float vCavF;
  attribute float aHand; varying float vHand; attribute float aWr; varying float vWr;   // pass 14: skin weight on hand/finger bones
  void main(){
    vO = position; vUv2 = uv; vCav = aCav; vCavF = aCavF; vHand = aHand; vWr = aWr;
    #include <beginnormal_vertex>
    #include <morphnormal_vertex>
    #include <skinbase_vertex>
    #include <skinnormal_vertex>
    #include <defaultnormal_vertex>
    #include <begin_vertex>
    #include <morphtarget_vertex>
    #include <skinning_vertex>
    #include <project_vertex>
    vN = normalize(transformedNormal); vV = normalize(-mvPosition.xyz);
    vW = (modelMatrix * vec4(transformed,1.0)).xyz;
  }`;

export const SHELL_FS = /* glsl */`
  uniform vec4 uAnim;
  uniform float uTime; uniform vec3 uA; uniform vec3 uB; uniform float uGlow; uniform float uDen; uniform float uNeckY; uniform float uCollar; uniform float uWrist; uniform float uPalm; uniform vec2 uWrK; uniform vec2 uSeam;
  uniform sampler2D uAlphaMap; uniform float uHair; uniform vec4 uFace; uniform float uHipY; uniform float uFeat; uniform float uForm; uniform vec4 uNavel; uniform float uDbg; varying vec2 vUv2;
  varying vec3 vN; varying vec3 vV; varying vec3 vW; varying vec3 vO; varying float vCav; varying float vCavF; varying float vHand; varying float vWr;
  ${NOISE}
  float thread(float x){ float d=abs(fract(x)-0.5); float w=fwidth(x)*0.7; return smoothstep(w,0.0,d); }
  void main(){
    float ndv = abs(dot(normalize(vN), normalize(vV)));
    float rim = pow(1.0 - ndv, 2.4);
    // v8: the dress has a vertical mesh seam on the centre line (split normals), which the rim lit up. Turn the rim down there (below the neck).
    // Pelvis band: widen the fade so no small anatomical creases catch the rim (stylized, light not skin).
    float pelvis = smoothstep(uHipY - 0.2, uHipY - 0.12, vW.y) * (1.0 - smoothstep(uHipY - 0.02, uHipY + 0.04, vW.y));
    float seam = mix(1.0, smoothstep(0.004, mix(0.02, 0.07, pelvis), abs(vW.x - uFace.x)), (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.03, vW.y)));   // world space: works whatever the mesh's bind axes
    seam *= 1.0 - 0.8*smoothstep(0.5, 0.85, normalize(vN).y) * (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.03, vW.y)) * smoothstep(0.025, 0.06, abs(vW.x - uFace.x));   /* vr3: probe showed the neck-base line is the up-facing trapezius rim inside |x|<0.07 (row 183 contrast 1.45; layer toggles: body shells only); gate now reaches in to the neck */   // pass 9: shoulder tops at grazing angle lit a rim strip that bloomed into soft boxes
    rim *= seam;
    vec3 p = vO * uDen;
    // Domain-warped thread families -> irregular, interlaced, mostly running along the body.
    vec3 w1 = vec3(noise(p*0.18 + vec3(0.0,uTime*0.04,0.0)), noise(p*0.18+5.2), noise(p*0.18+9.7));
    vec3 q = p + w1*3.5;
    float t = 0.0;
    t += thread(q.x*0.55 + q.z*0.3 + noise(q*0.3)*1.5);
    t += thread(-q.x*0.5 + q.z*0.45 + noise(q*0.33+3.1)*1.6);
    t += 0.8*thread(q.z*0.6 + q.y*0.12 + noise(q*0.27+7.3)*1.8);
    t += 0.6*thread(q.x*1.3 + q.y*0.2 + noise(q*0.5+1.7)*2.0);
    t += 0.5*thread(q.y*0.25 + noise(q*0.22+4.4)*2.2);
    if (uForm > 0.0 && vW.y < uNeckY) {   // body: contour threads that wrap her curves (height iso-lines + two gentle spirals around the body axis)
      float az = atan(vW.x - uFace.x, vW.z - uFace.z + 0.06);
      float wob = noise(vW*6.0 + vec3(0.0, uTime*0.05, 0.0));
      float tc = 0.55*thread(vW.y*42.0 + wob*1.4)
               + 0.8*thread(vW.y*26.0 + az*1.6 + wob*1.2)
               + 0.8*thread(vW.y*26.0 - az*1.6 + wob*1.2 + 0.5);
      float arm = smoothstep(0.13, 0.2, abs(vW.x - uFace.x));   // pass 8: arms keep the woven threads (iso-lines striped them)
      t = mix(t, tc*1.3 + t*0.25, min(uForm, 1.0) * (1.0 - arm));
    }
    float vary = 0.45 + 0.55*smoothstep(-0.3, 0.5, noise(p*0.12 + vec3(0.0,-uTime*0.12,0.0)));  // brightness varies along threads
    float flow = 0.7 + 0.3*sin(vW.y*6.0 - uTime*1.3 + noise(p*0.1)*4.0);
    float patchy = smoothstep(-0.35, 0.45, noise(p*0.07 + vec3(3.0, uTime*0.03, 1.0)));   // uneven inner fill
    vec3 c = mix(uA, uB, 0.15 + 0.85*rim);
    float th = t*vary*flow;
    float calm = smoothstep(uNeckY - 0.11, uNeckY + 0.03, vW.y + 0.02*(1.0 - ndv));   // pass 8: same wide band as the interior fade (height + normal)      // head/face: few threads, smooth glow (world space)
    rim *= mix(1.0, 0.45, calm * uFace.w);
    th *= mix(1.0, 0.12, calm);
    float glow = uGlow*mix(0.65 + 0.35*patchy, 1.25, calm)*(0.6 + 0.4*(1.0-ndv));
    vec3 col = c*(rim*0.95 + glow) + mix(uB, vec3(0.62,0.44,1.0), clamp(th*th*0.2,0.0,1.0))*th*1.05;
    // v7: bright white-edged rim on the outline only (bloom turns it into the soft halo).
    // v8: the dress has a vertical mesh seam at the centre line (split normals), which the rim lit up. Turn the rim down there.
    float edge = pow(1.0 - ndv, 5.0) * seam * mix(1.0, 0.4, calm * uFace.w);
    col += mix(uB, vec3(1.0,0.95,1.0), 0.4) * edge * 1.1 + uB * pow(1.0-ndv, 2.0) * 0.35 * seam;
    // Face detail (pass 2): curvature lines pick out eyelids, nostrils, lips; front-facing areas sit darker for relief.
    if (uFeat > 0.0) {
      vec3 Nn = normalize(vN);
      float curv = length(fwidth(Nn)) / max(length(fwidth(vW)), 1e-5);      // ~1/m
      float fz = calm * uFeat * uFace.w;
      float line = smoothstep(90.0, 220.0, curv) * fz * 0.35;   // only the sharpest creases (lid, lip line, nostril)
      float gf = mix(1.0, 0.3 + 1.2*pow(1.0-ndv, 1.5), fz);
      col += c*glow*(gf - 1.0) + mix(uB, vec3(0.95,0.9,1.0), 0.4) * line * 0.9;
      th += line*0.6;
    }
    if (uForm > 0.0) {
      vec3 Nn = normalize(vN);
      float body = (1.0 - calm) * min(uForm, 1.0);
      float key = dot(Nn, normalize(vec3(-0.35, 0.6, 0.72)));            // soft key from upper front-left (view space)
      float fill = dot(Nn, normalize(vec3(0.6, -0.1, 0.8)));
      float shade = clamp(0.62*smoothstep(-0.25, 1.0, key) + 0.38*smoothstep(-0.3, 1.0, fill), 0.0, 1.0);
      float chestR = smoothstep(uNeckY - 0.40, uNeckY - 0.26, vW.y) * (1.0 - smoothstep(uNeckY - 0.24, uNeckY + 0.02, vW.y)) * (1.0 - smoothstep(0.08, 0.2, abs(vW.x - uFace.x)));   // pass 8: wide, rounded (no box edges)
      shade = mix(shade, smoothstep(-0.2, 1.0, 0.5*shade + 0.3), chestR * 0.6);   // pass 10: pass 8 chest shading   // chest: soft, subdued
      float curv = length(fwidth(Nn)) / max(length(fwidth(vW)), 1e-5);
      float crease = smoothstep(25.0, 90.0, curv) * (1.0 - pelvis);     // collarbones, navel, stomach line, under-bust: soft light lines
      float small = smoothstep(25.0, 70.0, curv) * body * (1.0 - vHand);   // pass 14: fingers are tight curvature too, which killed their rim; hands keep the body rim
      // navel: a small soft hollow with a faint light ring (region-limited fine curvature)
      float nav = smoothstep(uHipY - 0.02, uHipY + 0.04, vW.y) * (1.0 - smoothstep(uHipY + 0.2, uHipY + 0.26, vW.y)) * (1.0 - smoothstep(0.04, 0.07, abs(vW.x - uFace.x))) * body;
      float dn = length((vW - uNavel.xyz) * vec3(1.0, 0.62, 1.0)) / max(uNavel.w, 1e-4);   // pass 11: slightly vertical
      float navC = smoothstep(2.3, 0.2, dn) * body;   // pass 12: a touch wider   // pass 7: located navel hollow
      nav = smoothstep(0.8, 1.15, dn) * smoothstep(2.0, 1.25, dn) * body;   // its light rim                // tiny tight bumps: no rim/edge catch (stylized, no anatomical detail)
      col -= (c*rim*0.95 + mix(uB, vec3(1.0,0.95,1.0), 0.4)*edge*1.1) * small;
      col *= mix(1.0, 0.55 * (0.3 + 0.9*shade), body);   // flat fill cut way down; soft normal shading
      // baked concavity (AO-like): hollows go dark, ridges catch light lines -> collarbones, sternum, stomach line, navel, waist/hip creases
      float chest = chestR;
      float cavS = vCav * (1.0 - chest);                             // chest stays soft and subdued
      float hol = smoothstep(0.0, 0.55, cavS) * (1.0 - 0.6*smoothstep(uNeckY - 0.24, uNeckY - 0.04, vW.y)), ridge = smoothstep(0.1, 0.8, -cavS);
      col *= mix(1.0, 1.0 - 0.85*hol, body);
      col *= 1.0 - 0.92*navC;   // pass 12: a touch deeper
      float nlip = smoothstep(0.9, 1.6, dn) * smoothstep(2.8, 1.7, dn) * smoothstep(0.004, -0.012, vW.y - uNavel.y) * body;
      col += mix(uB, vec3(0.9,0.85,1.0), 0.2) * nlip * 0.3;   // pass 11: soft light on the lower inner curve (shading, not an outline)   // pass 11: soft shaded hollow
      float sline = (1.0 - smoothstep(0.004, 0.016, abs(vW.x - uFace.x))) * smoothstep(uHipY + 0.04, uHipY + 0.1, vW.y) * (1.0 - smoothstep(uHipY + 0.24, uHipY + 0.32, vW.y)) * body;
      col *= 1.0 - 0.3*sline;   // pass 8: soft stomach line
      // pass 11: no outline ring around the navel
      col += uA * 0.16 * body * (0.6 + 0.4*shade);   // violet body glow so the see-through torso stays violet, not grey
      th *= mix(1.0, (1.0 - 0.8*hol) * (1.0 + 0.8*ridge), body);
      col += mix(uB, vec3(0.92,0.86,1.0), 0.35) * ridge * (0.35 + 0.4*rim) * body * 0.6;
      col += uB * (pow(1.0-ndv, 2.2) * 0.75 + pow(1.0-ndv, 5.0) * 0.6) * body * seam * (1.0 - small) * (1.0 - 0.65*chest);
      th *= mix(1.0, 0.3 + 1.0*shade, body);                          // threads lit by the form, so they follow it
      col += mix(uB, vec3(0.9,0.85,1.0), 0.3) * crease * (1.0 - small) * body * 0.12 * shade;
      glow *= mix(1.0, 0.55 + 0.6*shade, body);
      if (uDbg > 0.5) { float d = uDbg < 1.5 ? calm : uDbg < 2.5 ? chest : uDbg < 3.5 ? shade : uDbg < 4.5 ? hol : uDbg < 5.5 ? ridge : uDbg < 6.5 ? crease*(1.0-small) : uDbg < 7.5 ? th*0.3 : rim;
        gl_FragColor = vec4(vec3(d), 1.0); return; }
    }
    if (uForm > 1.5 && uForm < 2.5) { gl_FragColor = vec4(max(vCav,0.0), max(-vCav,0.0), max(vCavF,0.0), 1.0); return; }   // debug: ?cavdbg
    if (uForm > 2.5) { gl_FragColor = vec4(col, 1.0); return; }
    if (uHair > 2.5) {   // eyeball: glowing iris, dark pupil, soft catchlight (UV centre = iris)
      vec2 e = vUv2 - 0.5; float d = length(e);
      float ang = atan(e.y, e.x);
      float iris = smoothstep(0.15, 0.135, d), pupil = smoothstep(0.055, 0.045, d);
      float streak = 0.75 + 0.25*sin(ang*28.0 + noise(vec3(e*30.0, 1.0))*4.0);
      float limbus = smoothstep(0.09, 0.145, d) * iris;
      vec3 ic = mix(uB*1.5, vec3(0.75,0.6,1.0), smoothstep(0.13, 0.05, d)) * streak * (1.0 - 0.6*limbus);
      float catchl = smoothstep(0.03, 0.0, length(e - vec2(0.045, 0.05)));
      col = mix(uA*0.25, ic, iris) * (1.0 - pupil*0.92) + vec3(1.0,0.97,1.0) * catchl * 1.3;
      gl_FragColor = vec4(col, 1.0); return;
    }
    if (uHair < 0.5) {   // anim: listening rim boost + thinking shimmer (both zero at rest)
      col += mix(uB, vec3(1.0,0.95,1.0), 0.4) * (edge*1.1 + pow(1.0-ndv, 2.4)*0.35*seam) * (uAnim.y - 1.0);
      if (uAnim.z > 0.001) { float sp = smoothstep(0.55, 0.85, noise(vW*70.0 + vec3(0.0, -uTime*0.9, uTime*0.3)));
        col += vec3(0.85,0.8,1.0) * sp * (0.55 + 0.45*sin(uTime*6.0 + vW.y*40.0)) * uAnim.z * 0.45; }
    }
    float a = clamp(rim*0.95 + th + glow + edge, 0.0, 1.0);
    if (uForm > 0.0 && uHair < 0.5) a = mix(a, 1.0, (1.0 - calm) * 0.2);   // let the light/shadow modelling carry through instead of washing out
    if (uHair > 1.5) {   // brow / lash cards: fine bright strokes
      float ca = texture2D(uAlphaMap, vUv2).a; if (ca < 0.1) discard;
      col = mix(uB, vec3(0.92,0.86,1.0), 0.3) * ca * 1.1; a = ca * 0.8;
    } else if (uHair > 0.5) {   // hair cards: alpha from the card texture, soft glow instead of hard rim/threads
      float ca = texture2D(uAlphaMap, vUv2).a; if (ca < 0.08) discard;
      ca = smoothstep(0.08, 0.7, ca);
      ca = mix(ca, 1.0, 0.35);
      // own bright violet glow + strand-direction streaks and a sliding sheen band
      float strand = 0.55 + 0.45*sin(vUv2.x*260.0 + noise(vec3(vUv2*40.0, 0.0))*3.0);
      float sheen = pow(clamp(1.0 - abs(ndv - 0.55)*2.2, 0.0, 1.0), 3.0) * (0.6 + 0.4*sin(vW.y*40.0 - uTime*0.6));
      col = mix(uA, uB, 0.6) * (0.75 + 0.5*rim) * (0.6 + 0.5*strand) + vec3(0.85,0.78,1.0) * sheen * 0.45;
      a = ca * 0.9; col *= ca;
      // fringe over the face: fade it so the face reads through (shape unchanged)
      float fm = smoothstep(uFace.z - 0.05, uFace.z - 0.01, vW.z) * (1.0 - smoothstep(0.05, 0.09, abs(vW.x - uFace.x)))
               * smoothstep(uFace.y - 0.12, uFace.y - 0.08, vW.y) * (1.0 - smoothstep(uFace.y + 0.03, uFace.y + 0.06, vW.y));
      col *= 1.0 - 0.3*fm; a *= 1.0 - 0.3*fm;   // fringe stays, only slightly translucent
    }
    if (uHair < 0.5) { float lim = smoothstep(0.13, 0.2, abs(vW.x - uFace.x)) * (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.03, vW.y)); col *= mix(1.0, gl_FrontFacing ? 0.78 : 0.25, max(smoothstep(0.0, 0.35, vHand), 0.6 * lim * (gl_FrontFacing ? 0.0 : 1.0))); a *= mix(1.0, 0.75, smoothstep(0.0, 0.35, vHand)); }   // v13: stacked additive finger layers summed into a glow ball; hands now sit at the forearm's level so fingers stay readable
    if (uHair < 0.5) { float hk = smoothstep(0.0, 0.35, vHand), hr = smoothstep(0.6, 1.0, vHand) * (1.0 - 0.6 * smoothstep(uWrK.x, uWrK.y, vWr)); col *= 1.0 - 0.25 * hk * smoothstep(0.4, 0.9, ndv); col += mix(mix(uA, uB, 0.75), vec3(1.0), 0.2) * hr * pow(1.0 - ndv, 1.8) * 1.1; a = max(a, 0.85 * hr * pow(1.0 - ndv, 1.8)); }   /* vr6: hands beside the thigh glow (speaking f390) read faint: front-face hand dim 0.6 -> 0.78 (r7; vr6f 0.95), rim 0.8 -> 1.1 with edge power 1.8 (narrower) and 20% whiter, rim only on vHand 0.6-1.0 (vr6c rim 1.3 / power 1.3 / 0.35-0.95 made a glow ball on the wrist: walk f320, speaking f300) so the outline separates from the violet thigh */   /* vr5: rim 0.5 -> 0.8 so hands beside the thighs separate */   /* vr4: soft hand rim: fingers outline at 1x instead of summing to a blob (interior a little dimmer, edges lit) */
    if (uHair < 0.5 && uForm > 0.0) { float nb = smoothstep(uNeckY - 0.14, uNeckY - 0.04, vW.y) * (1.0 - smoothstep(uNeckY + 0.01, uNeckY + 0.07, vW.y));
      col += mix(uA, uB, 0.5) * nb * (0.22 + 0.3 * (1.0 - ndv) * (1.0 - smoothstep(0.4, 0.8, normalize(vN).y)));   /* vr3: no grazing boost on up-facing shoulder tops */ col *= 1.0 - 0.18 * smoothstep(uNeckY + 0.02, uNeckY + 0.1, vW.y); col += mix(uA, uB, 0.5) * (uCollar) * smoothstep(uNeckY - 0.20, uNeckY - 0.06, vW.y) * (1.0 - smoothstep(uNeckY - 0.05, uNeckY - 0.015, vW.y)) * (1.0 - smoothstep(0.05, 0.12, abs(vW.x - uFace.x))); }   /* r7: f450 neck-base step (neck ~112 -> chest ~70 lum in 3 px): collar side glow ramps up to the neck so the head layer's bright neck fades into the body; zero above uNeckY+0.01, face untouched */   // v13: neck seam lifted (was a dark band under the jaw), head glow eased toward the body's level
    if (uHair < 0.5 && uForm > 0.0) { float sd = (vW.y - (uNeckY - uSeam.y)) / 0.012; col += mix(uA, uB, 0.5) * uSeam.x * exp(-sd*sd) * (1.0 - smoothstep(uNeckY - 0.03, uNeckY - 0.015, vW.y)) * (1.0 - smoothstep(0.06, 0.13, abs(vW.x - uFace.x))); }   // r8: fill the thin dark neck/chest seam line (body side, below the chin)
    if (uHair < 0.5) { float wz = smoothstep(uWrK.x, uWrK.y, vWr); col *= 1.0 - uWrist * wz; col *= 1.0 + uPalm * smoothstep(0.6, 1.0, vHand) * (1.0 - smoothstep(0.2, 0.6, vWr)); a *= 1.0 - 0.5 * uWrist * wz; }   // r8: wrist knob (hand/forearm skin-weight blend zone) dimmed incl. its bloom
    col *= uAnim.x;   // anim: breath / voice glow (1.0 at rest)
    gl_FragColor = vec4(col, a);
  }`;

export const STAR_FS = /* glsl */`
  uniform vec3 uA; uniform vec3 uB; varying float vS; varying float vTw;
  void main(){ vec2 q=gl_PointCoord-0.5; float d=length(q); if(d>0.5) discard;
    float core=smoothstep(0.5,0.25,d); float halo=0.0;
    float big=step(0.9,vS);
    float spike=0.0;
    // big stars: gaussian-like falloff and lower peak, so bloom spreads a round glow instead of a square sprite edge
    float soft=exp(-d*d*28.0);
    core=mix(core, soft, big);
    float a=core*vTw*mix(1.0, 0.55, big);
    gl_FragColor=vec4(mix(uA,vec3(0.88,0.82,1.0),clamp(core*0.7+big*0.2,0.0,1.0))*a*1.6,a); }`;

export const REVEAL_GLSL = `uniform float uApp; uniform float uAppL; uniform vec2 uRes; uniform float uNeckS; uniform float uRvDir;
  float rvH(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float rvN(vec2 p){ vec2 i=floor(p), f=fract(p); f=f*f*(3.0-2.0*f);
    return mix(mix(rvH(i), rvH(i+vec2(1,0)), f.x), mix(rvH(i+vec2(0,1)), rvH(i+vec2(1,1)), f.x), f.y); }
  float revealT(){ vec2 q=gl_FragCoord.xy/uRes; float n=0.6*rvN(gl_FragCoord.xy/14.0)+0.4*rvN(gl_FragCoord.xy/4.0);
    float yy=min(q.y, uNeckS)/max(uNeckS,0.05); float hd=smoothstep(uNeckS-0.01, uNeckS+0.03, q.y); n=mix(n, 0.5+0.17*uRvDir+0.25*(rvN(gl_FragCoord.xy/40.0)-0.5), hd);   /* v12f: the head follows the neck and shoulders in both directions (arrives after them, leaves after them) */ return clamp(yy*0.3+0.7*n,0.0,1.0); }   /* v12e: the head fades as one soft piece at the shoulders' mean pace (no blotches) */   /* head shares the shoulders' threshold */
  float rvHead(){ float lo=uRvDir>0.0?0.50:0.48, hi=uRvDir>0.0?1.0:0.96;   /* vr3: dissolve head left after the body (floating head at f65-75); window raised from 0.30-0.84 */ float x=clamp((uAppL-lo)/(hi-lo),0.0,1.0); return x*x*(3.0-2.0*x); }   /* vr2: the whole head/hair fades as one piece on its own ~1.2-1.5 s smootherstep window of the appear clock (was a 0.5 R sweep: 17->77 luminance in ~20 frames, read as a pop); arrives after the shoulders, leaves after them */
  float revealM(){ float R=uAppL*2.8-0.9; float t=revealT(); float hd=smoothstep(uNeckS-0.01, uNeckS+0.03, gl_FragCoord.y/uRes.y); return mix(smoothstep(t, t+0.9, R), rvHead(), hd); }   /* vr2: body front 0.9 R wide (was 0.4) = ~0.8-1.2 s per pixel at the 3.6 s pace */
  float revealD(){ float R=uAppL*2.8-0.9; float t=revealT(); float hd=smoothstep(uNeckS-0.01, uNeckS+0.03, gl_FragCoord.y/uRes.y); return mix(smoothstep(t-0.3, t+0.35, R), rvHead(), hd); }   /* vr2: solid layers dither in over most of the glow ramp (and on the head the same curve as its glow), so the solid surface itself fades rather than appearing behind the glow */`;

export const CURL = /* glsl */`
  vec3 pot(vec3 p){ return vec3(noise(p), noise(p+vec3(31.4,7.1,2.9)), noise(p+vec3(-9.3,17.7,41.1))); }
  vec3 curl(vec3 p){ const float e=0.12; vec3 dx=vec3(e,0,0), dy=vec3(0,e,0), dz=vec3(0,0,e);
    vec3 a=pot(p+dy)-pot(p-dy), b=pot(p+dz)-pot(p-dz), c=pot(p+dx)-pot(p-dx);
    return vec3(a.z-b.y, b.x-c.z, c.y-a.x)/(2.0*e); }`;

export const FX_FS = /* glsl */`
  uniform vec3 uA; uniform vec3 uB; uniform vec2 uRes; varying float vA; varying float vC;
  void main(){ vec2 e=min(gl_FragCoord.xy, uRes-gl_FragCoord.xy); float edge=smoothstep(0.0, 0.09*uRes.y, min(e.x,e.y));   // v11b: fade near the frame edge (no bright border pixels)
    vec2 q=gl_PointCoord-0.5; float d=length(q); if(d>0.5) discard;
    float s=exp(-d*d*18.0); float a=min(s*vA,1.0)*edge;
    gl_FragColor=vec4(mix(mix(uA,uB,clamp(vC,0.0,1.0)),vec3(0.86,0.8,1.0),clamp(vC-1.0,0.0,1.0))*a*1.5,a); }`;

export const RIBBON_VS = /* glsl */`
  ${SKIN}
  attribute float u; attribute float side; attribute vec4 sIdx; attribute vec4 sW;
  attribute vec4 prm;    // x seed, y spread, z width, w brightness
  attribute vec2 kind;   // x kind, y base angle
  uniform float uTime; uniform float uFloor; uniform float uShinLo; uniform vec3 uCenter; uniform float uH; uniform float uHairLen; uniform float uSwirlMax; uniform vec3 uArm[6];
  varying vec2 vUv; varying float vSeed; varying float vBright; varying float vKind;
  vec3 bez(vec3 a, vec3 b, vec3 c, vec3 d, float t){ float s=1.0-t; return a*s*s*s+b*3.0*s*s*t+c*3.0*s*t*t+d*t*t*t; }
  vec3 path(vec3 r, float t){
    float sd=prm.x, sp=prm.y, k=kind.x, ang=kind.y, T=uTime;
    float sw=sin(T*(0.25+0.3*fract(sd*7.0))+sd*30.0), sw2=cos(T*(0.2+0.25*fract(sd*13.0))+sd*17.0);
    vec3 out2 = normalize(vec3(r.x-uCenter.x, 0.0, r.z-uCenter.z) + vec3(1e-4,0.0,0.0));
    if (k < 0.5) {            // dress ribbon: hugs, then S-waves down onto the floor
      float sideS = sign(r.x-uCenter.x+1e-4);
      vec3 p1 = r + vec3(sideS*(0.015+sp*0.04)+sw*0.03, -0.3, sw2*0.03-0.01);
      vec3 p2 = vec3(uCenter.x + sideS*(0.08+sp*0.12) + sin(T*0.4+sd*9.0)*0.04, uFloor+0.06+0.03*sw2, uCenter.z+sw*0.04);
      float hem = 0.3 + sp*0.95;        // pooled hem radius
      float a2 = ang + 0.25*sin(T*0.2+sd*6.0);
      vec3 p3 = vec3(uCenter.x + cos(a2)*hem, uFloor+0.003, uCenter.z + sin(a2)*hem*0.85);
      vec3 p = bez(r,p1,p2,p3,t); float env=sin(3.14159*t)*(1.0-t);
      float wrap = (0.04 + 0.05*sp) * smoothstep(0.0, 0.25, t) * (1.0 - smoothstep(0.75, 1.0, t));
      float ph = t*(6.0+sp*5.0) - T*0.7 + sd*20.0;
      p.x += env*sin(t*(5.0+sp*4.0) - T*0.8 + sd*20.0)*0.03 + wrap*sin(ph);
      p.z += env*cos(t*4.0 - T*0.6 + sd*11.0)*0.03 + wrap*cos(ph);   // spirals around the legs on the way down
      { vec2 cd = normalize((cameraPosition - r).xz + vec2(1e-4, 0.0)); vec2 rel = (p - r).xz; float fw = dot(rel, cd), lat = abs(rel.x*cd.y - rel.y*cd.x);
        float band = smoothstep(uFloor+uShinLo, uFloor+uShinLo+0.07, p.y) * (1.0 - smoothstep(uFloor+uH*0.40, uFloor+uH*0.46, p.y));
        float m = band * (1.0 - smoothstep(0.12, 0.21, lat)); p.xz += cd * (mix(fw, min(fw, -0.08), m) - fw); }   /* r7: strands that fall across the camera side of the shins (walk f60) are eased behind the legs; floor pool (y < 5 cm) and knees up untouched */
      p.y = max(p.y, uFloor+0.003);
      return p;
    } else if (k < 1.5) {     // hair wisp: lifts off the head, drifts out and falls a little
      float len = (0.25 + sp*0.55) * uHairLen;
      vec3 p1, p2, p3;
      if (uHairLen > 1.0) {   // long hair: drops close to the head, then falls straight down over back/shoulders, swaying gently
        float lift = 0.07 + sp*0.05;
        p1 = r + out2*0.03 + vec3(0.0, -len*0.15, 0.0);
        p2 = r + out2*lift + vec3(sw*0.012, -len*0.55, sw2*0.012);
        p3 = r + out2*(lift + 0.02) + vec3(sin(T*0.35+sd*5.0)*0.025, -len, cos(T*0.3+sd*3.0)*0.02);
      } else {
        p1 = r + out2*0.035 + vec3(0.0, 0.01, 0.0);
        p2 = r + out2*(0.06+sp*0.08) + vec3(sw*0.05, -len*0.5, sw2*0.05);
        p3 = r + out2*(0.1+sp*0.16)*uHairLen + vec3(sin(T*0.3+sd*5.0)*0.1, -len, cos(T*0.27+sd*3.0)*0.08);
      }
      vec3 p = bez(r,p1,p2,p3,t);
      p += vec3(sin(t*6.0 - T*0.9 + sd*40.0), 0.0, cos(t*5.0 - T*0.7 + sd*21.0))*(uHairLen > 1.0 ? 0.008 : 0.02)*t;
      return p;
    } else {                  // feature ribbon: wide loop that rises and swirls around her down to the floor
      // Dominant sweep: one long lopsided arc (not a full loop), mostly to one side, rising then falling away.
      // v6: curling S-curve. Angle advances ~0.85 turn (wraps behind her and comes forward again),
      // while the radius breathes in and out, so the projected curve reads as an S, not a ring.
      float dir = fract(sd*3.7) > 0.35 ? 1.0 : -1.0;
      float turns = 0.75 + fract(sd*5.3)*0.2;
      float th = ang + dir*(t*turns*6.2832 + 0.35*sin(t*6.2832) + 0.12*sin(T*0.15+sd*4.0));
      float rad = 0.12 + (0.38 + sp*0.25)*t + 0.16*sin(3.14159*t*1.5 + sd)*t;
      // v7: rise first (wrapping up her body), then spiral down to the floor.
      float y = mix(r.y, uFloor + 0.01, smoothstep(0.35, 1.0, t)) + (0.18 + 0.1*fract(sd*9.1))*sin(3.14159*min(t/0.5,1.0))
              + 0.05*sin(t*9.0 + sd*5.0 - T*0.3)*(1.0-t);
      vec3 helix = vec3(uCenter.x + cos(th)*rad*1.1, y, uCenter.z + sin(th)*rad*0.8);
      helix.x += sin(t*5.0 - T*0.5 + sd*7.0)*0.03*t;
      vec3 q = mix(r, helix, smoothstep(0.0, 0.12, t));
      // v8: keep sweeps out of the face. Above the chin line, near the head, push them behind it.
      float headBand = smoothstep(uFloor + uH*0.78, uFloor + uH*0.82, q.y) * (1.0 - smoothstep(0.12, 0.22, abs(q.x - uCenter.x)));
      q.z = mix(q.z, min(q.z, uCenter.z - 0.16), headBand);
      float frontB = (1.0 - smoothstep(0.16, 0.3, abs(q.x - uCenter.x))) * smoothstep(0.0, 0.2, t); q.z = mix(q.z, min(q.z, uCenter.z - 0.12), frontB);   // v13: no sweeps across the front of her body
      if (uSwirlMax > 0.0) { float top = uFloor + uH*uSwirlMax; if (q.y > top) q.y = top + (q.y - top)*0.15; }   // keep swirls below the head
      return q;
    }
  }
  void main(){
    vec3 r = skinPoint(position, sIdx, sW);
    float t = u;
    vec3 p = path(r, t), pa = path(r, max(t-0.01,0.0)), pb = path(r, min(t+0.01,1.0));
    // Screen-space facing: offset perpendicular to the projected tangent, so the strip always faces the camera.
    vec4 c0 = projectionMatrix*viewMatrix*vec4(p,1.0);
    vec4 ca = projectionMatrix*viewMatrix*vec4(pa,1.0), cb = projectionMatrix*viewMatrix*vec4(pb,1.0);
    float aspect = projectionMatrix[1][1]/projectionMatrix[0][0];
    vec2 d = (cb.xy/cb.w - ca.xy/ca.w)*vec2(aspect,1.0);
    vec2 nrm = length(d) > 1e-6 ? normalize(vec2(-d.y, d.x)) : vec2(1.0,0.0);
    float wTaper = kind.x > 1.5 ? sin(3.14159*clamp(t*1.05,0.0,1.0))*0.8+0.2 : (kind.x > 0.5 ? (1.0-t*0.85) : 0.5+2.2*t*t);
    c0.xy += vec2(nrm.x/aspect, nrm.y) * side * prm.z * wTaper * projectionMatrix[1][1];
    gl_Position = c0;
    vUv = vec2(t, side*0.5+0.5); vSeed = prm.x; vBright = prm.w; vKind = kind.x;
    { // keep the front of the stomach clear: swirls fade out where they'd cross it (reads as passing behind her)
      float band = smoothstep(uFloor + uH*0.5, uFloor + uH*0.54, p.y) * (1.0 - smoothstep(uFloor + uH*0.68, uFloor + uH*0.72, p.y));
      float overlap = 1.0 - smoothstep(0.1, 0.17, abs(p.x - uCenter.x));
      if (kind.x > 1.5) vBright *= 1.0 - band*overlap;
    }
    if (kind.x > 1.5) { // vr2: the wide swirls also fade where they cross an arm on screen (they cut across her left arm at 0:13); reads as passing behind it
      vec2 q = c0.xy/c0.w*vec2(aspect,1.0); float dm = 9.0;
      for (int j=0;j<2;j++) for (int i=0;i<3;i++) { vec3 PA = uArm[j*3+min(i,2)], PB = i<2 ? uArm[j*3+i+1] : uArm[j*3+2] + (uArm[j*3+2]-uArm[j*3+1])*0.4; vec4 A = projectionMatrix*viewMatrix*vec4(PA,1.0), B = projectionMatrix*viewMatrix*vec4(PB,1.0);   /* i=2: the hand, ~40% of a forearm past the wrist */
        vec2 a2 = A.xy/A.w*vec2(aspect,1.0), b2 = B.xy/B.w*vec2(aspect,1.0), ab = b2-a2; float h = clamp(dot(q-a2,ab)/max(dot(ab,ab),1e-6),0.0,1.0); dm = min(dm, length(q-a2-ab*h)); }
      vBright *= mix(0.12, 1.0, smoothstep(0.035, 0.09, dm));
    }
  }`;

export const RIBBON_FS = /* glsl */`
  uniform float uTime; uniform vec3 uA; uniform vec3 uB;
  varying vec2 vUv; varying float vSeed; varying float vBright; varying float vKind;
  void main(){
    float t=vUv.x, across=vUv.y; float edge=1.0-abs(across*2.0-1.0);
    float a;
    if (vKind > 1.5) {        // wide ribbon = a bundle of fine threads with soft body
      float fib = 0.0;
      for (int i=0;i<4;i++){ float fi=float(i); float c=0.5+0.38*sin(t*(9.0+fi*3.0)+vSeed*50.0+fi*1.7 - uTime*0.3);
        fib += smoothstep(0.06,0.0,abs(across-c)); }
      a = (pow(edge,2.0)*0.22 + fib*0.55) * smoothstep(0.0,0.08,t) * smoothstep(1.0,0.75,t);
    } else {
      a = pow(edge,1.6) * smoothstep(0.0,0.06,t) * (vKind > 0.5 ? smoothstep(1.0,0.4,t) : mix(1.0,0.3,t*t));
    }
    float flow = 0.55 + 0.45*sin(t*13.0 - uTime*1.1 - vSeed*40.0);
    a *= flow * vBright;
    gl_FragColor = vec4(mix(uB, uA, 0.25+0.6*t)*a*1.5, a);
  }`;
