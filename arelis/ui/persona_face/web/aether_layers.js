// Surface sampling, GPU particle/ribbon layer builders, cavity baking, and procedural idle for aether.js.
import {
  CURL, FX_FS, NOISE, REVEAL_GLSL, RIBBON_FS, RIBBON_VS, SHELL_FS, SHELL_VS, SKIN, STAR_FS,
} from './aether_shaders.js';

// ---------- surface sampling -> bind-pose position + skin weights (for GPU skinning) ----------
export function sampleSurface(THREE, meshes, count) {
  const tris = []; let total = 0;
  const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3();
  for (const m of meshes) {
    const g = m.geometry, idx = g.index, pos = g.attributes.position;
    const n = idx ? idx.count / 3 : pos.count / 3;
    for (let t = 0; t < n; t++) {
      const i0 = idx ? idx.getX(3*t) : 3*t, i1 = idx ? idx.getX(3*t+1) : 3*t+1, i2 = idx ? idx.getX(3*t+2) : 3*t+2;
      a.fromBufferAttribute(pos, i0); b.fromBufferAttribute(pos, i1); c.fromBufferAttribute(pos, i2);
      total += b.clone().sub(a).cross(c.clone().sub(a)).length() * 0.5; tris.push({ m, i: [i0, i1, i2], cum: total });
    }
  }
  const out = [];
  for (let k = 0; k < count; k++) {
    const r = Math.random() * total; let lo = 0, hi = tris.length - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (tris[mid].cum < r) lo = mid + 1; else hi = mid; }
    let u = Math.random(), v = Math.random(); if (u + v > 1) { u = 1 - u; v = 1 - v; }
    const t = tris[lo], w = [1 - u - v, u, v], g = t.m.geometry;
    const p = new THREE.Vector3();
    for (let j = 0; j < 3; j++) p.addScaledVector(a.fromBufferAttribute(g.attributes.position, t.i[j]), w[j]);
    const dom = t.i[w.indexOf(Math.max(...w))];     // skin weights of the dominant corner
    const si = g.attributes.skinIndex, sw = g.attributes.skinWeight;
    out.push({ mesh: t.m, p, si: [si.getX(dom), si.getY(dom), si.getZ(dom), si.getW(dom)],
      sw: [sw.getX(dom), sw.getY(dom), sw.getZ(dom), sw.getW(dom)] });
  }
  return out;
}

// CPU version of the same skinning, used once at load to pick ribbon roots by height.
export function skinnedNow(THREE, s, target) {
  target.copy(s.p); const m = s.mesh; const tmp = new THREE.Vector3(), acc = new THREE.Vector3();
  const v = target.clone().applyMatrix4(m.bindMatrix); const bm = m.skeleton.boneMatrices, M = new THREE.Matrix4();
  for (let k = 0; k < 4; k++) { if (!s.sw[k]) continue; M.fromArray(bm, s.si[k] * 16);
    acc.addScaledVector(tmp.copy(v).applyMatrix4(M), s.sw[k]); }
  return target.copy(acc).applyMatrix4(m.bindMatrixInverse).applyMatrix4(m.matrixWorld);
}

export function skinUniforms(ref) {
  return { boneTex: { value: ref.skeleton.boneTexture }, bindM: { value: ref.bindMatrix },
    bindMInv: { value: ref.bindMatrixInverse }, uModel: { value: ref.matrixWorld } };
}

export function shellMaterial(THREE, ctx, alphaMap = null, isCard = false, isEye = false) {
  const { LOOK, V, uFlow, uAnim, shellNeck, FACE, HIPY, NAVEL, WHITE, params } = ctx;
  return new THREE.ShaderMaterial({
    uniforms: { uTime: uFlow, uAnim, uA: { value: V(LOOK.violet) }, uB: { value: V(LOOK.lilac) },
      uGlow: { value: LOOK.innerGlow }, uDen: { value: LOOK.threadDensity }, uNeckY: shellNeck, uCollar: { value: 1.0 }, uSeam: { value: new THREE.Vector2(0.6, 0.035) }, uWrK: { value: new THREE.Vector2(0.0, 1.0) }, uPalm: { value: 0.2 }, uWrist: { value: 0.85 },
      uAlphaMap: { value: alphaMap || WHITE }, uHair: { value: isEye ? 3 : alphaMap ? (isCard ? 2 : 1) : 0 }, uFace: FACE, uHipY: HIPY, uFeat: { value: LOOK.faceDetail ?? 0 }, uDbg: { value: +(new URLSearchParams(location.search).get('term') || 0) }, uNavel: NAVEL, uForm: { value: params.has('cavdbg') ? +params.get('cavdbg') + 1 : (LOOK.bodyForm ?? 0) } },
    vertexShader: SHELL_VS, fragmentShader: SHELL_FS,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    extensions: { derivatives: true },
  });
}

// ---------- stars (GPU-skinned surface stars + loose aura) ----------
function starMaterial(THREE, ctx, skinned, ref) {
  const { LOOK, V, uFlow, renderer } = ctx;
  return new THREE.ShaderMaterial({
    uniforms: { uTime: uFlow, uA: { value: V(LOOK.violet) }, uB: { value: V(LOOK.lilac) }, uPx: { value: renderer.getPixelRatio() },
      ...(skinned ? skinUniforms(ref) : {}) },
    vertexShader: `${skinned ? SKIN : ''}
      attribute float seed; ${skinned ? 'attribute vec4 sIdx; attribute vec4 sW;' : ''}
      uniform float uTime; uniform float uPx; varying float vS; varying float vTw;
      void main(){ vS=seed;
        vec3 p = ${skinned ? 'skinPoint(position, sIdx, sW)' : '(modelMatrix*vec4(position,1.0)).xyz'};
        float ph=fract(seed*7.13+uTime*0.06);
        p += normalize(vec3(sin(seed*40.0),0.7,cos(seed*31.0)))*ph*${skinned ? '0.03' : '0.12'};
        vTw = (0.45+0.55*sin(uTime*(1.2+seed*3.0)+seed*60.0)) * (1.0-ph*0.8);
        float big=step(0.9,seed);
        vec4 mv=viewMatrix*vec4(p,1.0); gl_Position=projectionMatrix*mv;
        float att=3.0/-mv.z;
        gl_PointSize=(0.9+1.1*seed)*uPx*att + big*uPx*max(${skinned ? "2.4" : "2.0"}*att, 2.0); vTw*=0.6+big*0.6; }`,
    fragmentShader: STAR_FS,
    transparent: true, depthWrite: false, depthTest: !skinned, blending: THREE.AdditiveBlending,
  });
}

export function makeSurfaceStars(THREE, ctx, samples, ref) {
  const n = samples.length, g = new THREE.BufferGeometry();
  const pos = new Float32Array(n * 3), si = new Float32Array(n * 4), sw = new Float32Array(n * 4), seed = new Float32Array(n);
  samples.forEach((s, i) => { pos.set([s.p.x, s.p.y, s.p.z], 3*i); si.set(s.si, 4*i); sw.set(s.sw, 4*i); seed[i] = Math.random(); });
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('sIdx', new THREE.BufferAttribute(si, 4));
  g.setAttribute('sW', new THREE.BufferAttribute(sw, 4)); g.setAttribute('seed', new THREE.BufferAttribute(seed, 1));
  const pts = new THREE.Points(g, starMaterial(THREE, ctx, true, ref)); pts.frustumCulled = false; pts.renderOrder = 5; return pts;
}

export function makeAura(THREE, ctx, center, h) {
  const n = ctx.LOOK.auraStars, pos = new Float32Array(n * 3), seed = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const y = Math.pow(Math.random(), 1.2) * h * 1.15, r = (0.15 + Math.pow(Math.random(), 0.8) * 1.4) * (1.1 - 0.5 * y / h);
    const a = Math.random() * Math.PI * 2;
    pos.set([center.x + Math.cos(a) * r, center.y + y, center.z + Math.sin(a) * r * 0.6], 3 * i); seed[i] = Math.random();
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('seed', new THREE.BufferAttribute(seed, 1));
  const pts = new THREE.Points(g, starMaterial(THREE, ctx, false)); pts.frustumCulled = false; return pts;
}

// v12 materialize/dissolve
export function createReveal(THREE, ctx) {
  const { uApp, uAppL, uRes, uNeckS, uRvDir } = ctx;
  function addReveal(m) {
    if (!m || m.__rev) return; m.__rev = true; const hard = !(m.blending === THREE.AdditiveBlending) && (m.depthWrite !== false);
    const wrap = (fs) => fs.replace(/void\s+main\s*\(\s*\)/, 'void main_rv()') + `\n${REVEAL_GLSL}\nvoid main(){ float m_rv=revealM(); ${hard ? 'float m_d=revealD(); if (m_d < rvH(gl_FragCoord.xy * 0.731 + 3.7)) discard;' : ''} m_rv *= mix(1.0, sqrt(m_rv), smoothstep(uNeckS-0.06, uNeckS+0.06, gl_FragCoord.y/uRes.y)); if (${hard ? 'false' : 'm_rv < 0.01'}) discard; main_rv(); ${hard ? 'gl_FragColor.rgb *= m_rv; gl_FragColor.a *= m_rv;' : 'gl_FragColor *= m_rv;'} }\n`;
    if (m.isShaderMaterial) { m.uniforms.uApp = uApp; m.uniforms.uAppL = uAppL; m.uniforms.uRes = uRes; m.uniforms.uNeckS = uNeckS; m.uniforms.uRvDir = uRvDir; m.fragmentShader = wrap(m.fragmentShader); m.needsUpdate = true; }
    else { const prev = m.onBeforeCompile; m.onBeforeCompile = (sh, r) => { prev && prev(sh, r); sh.uniforms.uApp = uApp; sh.uniforms.uAppL = uAppL; sh.uniforms.uRes = uRes; sh.uniforms.uNeckS = uNeckS; sh.uniforms.uRvDir = uRvDir; sh.fragmentShader = wrap(sh.fragmentShader); }; m.customProgramCacheKey = () => 'rv8' + (hard ? 1 : 0); m.needsUpdate = true; }
  }
  const revealOn = (o) => o && o.traverse((c) => { if (c.material) (Array.isArray(c.material) ? c.material : [c.material]).forEach(addReveal); });
  const appear = { a: 1, from: 1, to: 1, t: 1, dur: 3.6 };
  function startAppear(to, dur) { appear.from = appear.a; appear.to = to; appear.t = 0; appear.dur = Math.max(0.1, (+dur || 3.6) * (to > appear.a ? 1.35 : 1)); }   /* vr3: materialize builds 35% longer */
  return { revealOn, appear, startAppear };
}

// ---------- v11 animated aether: curl-noise flow, limb energy, moving rim light, floor motes ----------
function fxMaterial(THREE, ctx, vs, ref, extra = {}) {
  const { LOOK, V, uFlow, uFX, uRing, uApp, uGain, uRes, shellNeck, renderer } = ctx;
  return new THREE.ShaderMaterial({
    uniforms: { uTime: uFlow, uFX, uRing, uApp, uGain, uRes, uNeck: shellNeck, uA: { value: V(LOOK.violet) }, uB: { value: V(LOOK.lilac) }, uPx: { value: renderer.getPixelRatio() },
      ...(ref ? skinUniforms(ref) : {}), ...extra },
    vertexShader: `${NOISE}${CURL}${ref ? SKIN : ''}
      uniform float uTime; uniform vec4 uFX; uniform vec3 uRing; uniform float uApp; uniform float uGain; uniform float uNeck; uniform float uPx; varying float vA; varying float vC;
      ${vs}`,
    fragmentShader: FX_FS, transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending });
}
const headFade = /* glsl */`(1.0 - smoothstep(uNeck - 0.06, uNeck + 0.02, p.y))`;
function surfaceGeo(THREE, samples, fill) {
  const n = samples.length, g = new THREE.BufferGeometry();
  const pos = new Float32Array(n * 3), si = new Float32Array(n * 4), sw = new Float32Array(n * 4), sd = new Float32Array(n * 4);
  samples.forEach((s, i) => { pos.set([s.p.x, s.p.y, s.p.z], 3 * i); si.set(s.si, 4 * i); sw.set(s.sw, 4 * i); sd.set(fill(s, i), 4 * i); });
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('sIdx', new THREE.BufferAttribute(si, 4));
  g.setAttribute('sW', new THREE.BufferAttribute(sw, 4)); g.setAttribute('fx', new THREE.BufferAttribute(sd, 4)); return g;
}
const pointsOf = (THREE, g, m, order) => { const p = new THREE.Points(g, m); p.frustumCulled = false; p.renderOrder = order; return p; };
function makeFlow(THREE, ctx, samples, ref) {
  const g = surfaceGeo(THREE, samples, () => [Math.random(), Math.random(), Math.random(), Math.random()]);
  return pointsOf(THREE, g, fxMaterial(THREE, ctx, `attribute vec4 sIdx; attribute vec4 sW; attribute vec4 fx;
    void main(){ vec3 b=skinPoint(position,sIdx,sW);
      float L=12.0+10.0*fx.y, sp=0.8+0.2*uFX.x;   /* vr3: slower, longer lives (was 8+8, 1.0) */ float ph=fract(fx.x+uTime*sp/L);
      vec3 q=b*1.6+vec3(0.0,-uTime*0.07,fx.z*5.0);
      vec3 p=b + curl(q)*0.085*ph + vec3(0.0,0.2*ph*(0.5+fx.w),0.0) + normalize(curl(q*0.5+3.0))*0.05*ph + vec3(sin(uTime*0.23+fx.z*31.0),0.0,cos(uTime*0.19+fx.w*27.0))*0.025*ph;   /* vr3: wider curl + slow lateral sway: more drifting life, same count */
      p.z -= uFX.y*0.55*ph*ph;   // walking: the flow streams back off her
      float g=smoothstep(0.0,0.6,uApp);   // v12: gather -- motes drift in from around her and settle onto her skin
      vec3 dir=normalize(fract(sin(vec3(fx.x*91.7+fx.w*13.1, fx.y*47.3+fx.z*7.9, fx.z*63.1+fx.x*29.3))*43758.5453)*2.0-1.0+vec3(0.0,0.0,0.001))*vec3(1.0,0.6,1.0);
      vec3 far=b+dir*(0.35+0.9*fx.w)+curl(b*0.8+vec3(0.0,uTime*0.05,fx.z))*0.25;
      p=mix(far,p,g*g*(3.0-2.0*g));
      float aN=sin(3.14159*ph)*(0.8+0.7*fx.w)*(0.85+0.5*uFX.x);
      vA=mix((0.55+0.6*fx.w)*smoothstep(0.0,0.15,uApp)*(0.85+0.15*sin(uTime*0.5+fx.z*30.0)), aN, smoothstep(0.55,0.85,uApp))*uGain * ${headFade};
      vC=0.35+0.9*fx.z;
      vec4 mv=viewMatrix*vec4(p,1.0); gl_Position=projectionMatrix*mv; gl_PointSize=(2.0+2.6*fx.w)*uPx*(3.0/-mv.z); }`, ref), 6);
}
function makeEnergy(THREE, ctx, samples, ref) {
  const g = surfaceGeo(THREE, samples, (s) => [s.lc, s.lid, Math.random(), Math.random()]);
  return pointsOf(THREE, g, fxMaterial(THREE, ctx, `attribute vec4 sIdx; attribute vec4 sW; attribute vec4 fx;
    void main(){ vec3 b=skinPoint(position,sIdx,sW); vec3 p=b + curl(b*3.0+vec3(0.0,uTime*0.05,0.0))*0.006;
      float v=0.12*(1.0+0.7*uFX.x+0.4*uFX.y);   /* vr3: was 0.16 */
      float j=fx.z*0.05+floor(fx.w*6.0)/6.0; float x=fract(fx.x*0.9 + j - uTime*v + fx.y*0.37), x2=fract(fx.x*0.9 + j*1.7 - uTime*v*0.63 + fx.y*0.71 + 0.5);
      float pulse=exp(-pow((x-0.5)*7.0,2.0)) + 0.6*exp(-pow((x2-0.5)*10.0,2.0));
      float tw=0.75+0.25*sin(uTime*(0.35+fx.w*0.4)+fx.z*40.0);   /* v13: slow shimmer, no per-particle flicker (read as boiling) */
      vA=(0.08*tw + 1.3*pulse*(0.8+0.6*uFX.x)*(1.0-0.8*smoothstep(0.6,0.95,fx.x))*(fx.y<2.5?0.2:(fx.y>9.5?0.12:(fx.y>5.5?0.7:1.0))))*(0.5+0.5*fx.z) * ${headFade};
      vA=min(vA,0.55)*uGain;
      float tr=clamp((uApp-0.2)/0.5,0.0,1.0)*1.15, hump=exp(-pow((uApp-0.6)/0.17,2.0));   // v12: filaments trace her form, core -> hands/feet
      float damp=(fx.y<2.5?0.3:(fx.y>9.5?0.25:1.0)); float vis=smoothstep(fx.x-0.08,fx.x,tr)*step(0.001,tr), front=exp(-pow((fx.x-tr)*11.0,2.0))*hump*damp;
      vA=vis*vA + (front*0.7 + vis*hump*0.18)*(0.5+0.5*fx.z)*${headFade}; pulse=max(pulse,front);
      vC=0.6+0.9*pulse;
      vec4 mv=viewMatrix*vec4(p,1.0); gl_Position=projectionMatrix*mv; gl_PointSize=(1.5+1.6*fx.w+2.2*pulse)*uPx*(3.0/-mv.z); }`, ref), 6);
}
function makeRim(THREE, ctx, samples, ref) {
  const g = surfaceGeo(THREE, samples, (s) => [s.n.x, s.n.y, s.n.z, Math.random()]);
  return pointsOf(THREE, g, fxMaterial(THREE, ctx, `attribute vec4 sIdx; attribute vec4 sW; attribute vec4 fx;
    void main(){ vec3 b=skinPoint(position,sIdx,sW), bn=skinPoint(position+fx.xyz*0.03,sIdx,sW); vec3 n=normalize(bn-b);
      float br=0.5+0.5*sin(uTime*1.25 + fx.w*0.6);   // ~5 s breath
      vec3 p=b + n*(0.012+0.008*br);   /* v13: no per-point radial jitter */
      vec3 vd=normalize(cameraPosition-p); float rim=pow(1.0-abs(dot(n,vd)),3.0);
      float band=0.35+0.65*pow(0.5+0.5*sin(p.y*5.0 - uTime*0.55 + 1.7*sin(uTime*0.13)),3.0);
      vA=rim*band*(0.6+0.45*br+0.5*uFX.x)*uGain*smoothstep(0.55,0.95,uApp) * ${headFade};
      vC=0.8+0.5*band;
      vec4 mv=viewMatrix*vec4(p,1.0); gl_Position=projectionMatrix*mv; gl_PointSize=(2.2+1.2*fx.w)*uPx*(3.0/-mv.z); }`, ref), 6);
}
function makeMotes(THREE, ctx, n, floorY, h) {
  const g = new THREE.BufferGeometry(), pos = new Float32Array(n * 3), sd = new Float32Array(n * 4);
  for (let i = 0; i < n; i++) { pos.set([Math.random() * 6.283, 0.28 + Math.pow(Math.random(), 0.7) * 0.8, floorY], 3 * i); sd.set([Math.random(), Math.random(), Math.random(), Math.random()], 4 * i); }
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('fx', new THREE.BufferAttribute(sd, 4));
  return pointsOf(THREE, g, fxMaterial(THREE, ctx, `attribute vec4 fx;
    void main(){ float L=9.5+6.5*fx.y, ph=fract(fx.x+uTime/L);   /* vr3: slower rise (was 7+5) */
      float a=position.x + ph*(0.8+0.6*fx.z)*(fx.w<0.5?1.0:-1.0), r=position.y*(1.0+0.35*ph);
      vec3 p=vec3(uRing.x+cos(a)*r, position.z + ph*${(h * 0.75).toFixed(3)}*(0.45+0.55*fx.z), uRing.z+sin(a)*r*0.85);
      p += curl(p*1.2+vec3(0.0,-uTime*0.06,fx.w*7.0))*0.06*ph;
      p.z -= uFX.y*0.8*ph;
      float col=smoothstep(0.22,0.4,length(p.xz-uRing.xz));   // keep clear of her body column
      vA=pow(sin(3.14159*ph),1.5)*(1.2+1.2*fx.w)*mix(1.0,col,smoothstep(${(floorY + h * 0.55).toFixed(3)},${(floorY + h * 0.8).toFixed(3)},p.y))*(1.0-smoothstep(${(floorY + h * 0.62).toFixed(3)},${(floorY + h * 0.85).toFixed(3)},p.y))*(0.9+0.3*uFX.x)*uGain*smoothstep(0.3,0.9,uApp);
      vC=0.3+0.9*fx.z;
      vec4 mv=viewMatrix*vec4(p,1.0); gl_Position=projectionMatrix*mv; gl_PointSize=(3.4+4.2*fx.w)*uPx*(3.0/-mv.z); }`, null), 4);
}
const CHAINS = [[/Hip$|Pelvis/, /Waist/, /Spine01/, /Spine02/], [/Clavicle/, /Upperarm/, /Forearm/, /Hand$/, /(Thumb|Index|Mid|Ring|Pinky)/], [/Thigh/, /Calf/, /Foot$/, /ToeBase$/]];
function limbCoord(THREE, s, ref) { const bones = ref.skeleton.bones, k = s.sw.indexOf(Math.max(...s.sw)), bn = bones[s.si[k]]; if (!bn) return null;
  const nm = bn.name.replace(/^CC_Base_/, ''); const side = /^L_/.test(nm) ? 0 : /^R_/.test(nm) ? 1 : 2;
  for (let c = 0; c < CHAINS.length; c++) { const o = CHAINS[c].findIndex((r) => r.test(nm.replace(/^[LR]_/, ''))); if (o < 0) continue;
    const ch = bn.children.find((x) => x.isBone); const p = skinnedNow(THREE, s, new THREE.Vector3()), b0 = bn.getWorldPosition(new THREE.Vector3());
    let t = 0.5; if (ch) { const b1 = ch.getWorldPosition(new THREE.Vector3()), d = b1.clone().sub(b0); t = Math.max(0, Math.min(1, p.clone().sub(b0).dot(d) / Math.max(1e-6, d.lengthSq()))); }
    return { lc: (o + t) / CHAINS[c].length, lid: c * 3 + side + (c > 0 && o >= CHAINS[c].length - 2 ? 10 : 0) }; }   // +10: hand/finger/foot/toe (dense, would bloom)
  return null; }
function triNormal(THREE, s) { const g = s.mesh.geometry, P = g.attributes.position; let best = null, bd = 1e9; const v = new THREE.Vector3();
  if (!g.attributes.normal) g.computeVertexNormals(); const N = g.attributes.normal;
  if (!s.mesh.__grid) { const G = new Map(); for (let i = 0; i < P.count; i += 1) { v.fromBufferAttribute(P, i); const key = `${Math.round(v.x * 40)},${Math.round(v.y * 40)},${Math.round(v.z * 40)}`; if (!G.has(key)) G.set(key, i); } s.mesh.__grid = G; }
  const key = `${Math.round(s.p.x * 40)},${Math.round(s.p.y * 40)},${Math.round(s.p.z * 40)}`; let i = s.mesh.__grid.get(key);
  if (i === undefined) { for (let j = 0; j < P.count; j += 7) { v.fromBufferAttribute(P, j); const d = v.distanceToSquared(s.p); if (d < bd) { bd = d; best = j; } } i = best; }
  return new THREE.Vector3().fromBufferAttribute(N, i).normalize(); }
export function makeAetherFX(THREE, ctx, notHair, ref, floorY, h, scene) {
  const { LOOK, shellNeck, uGain } = ctx;
  const F = LOOK.fx || {}; if (F.on === false) return null;
  const below = (s) => skinnedNow(THREE, s, new THREE.Vector3()).y < shellNeck.value - 0.03;
  const grad = (s) => { const y = (skinnedNow(THREE, s, new THREE.Vector3()).y - floorY) / Math.max(0.1, shellNeck.value - floorY); return Math.random() < 1.0 - 0.85 * Math.pow(Math.min(1, Math.max(0, y)), 0.8); };
  const isArm = (s) => { const c = limbCoord(THREE, s, ref); return !!c && c.lid >= 3 && c.lid <= 5; };
  const isHand = (s) => { const c = limbCoord(THREE, s, ref); return !!c && c.lid >= 13 && c.lid <= 15; };
  const gradV = (s) => isArm(s) ? Math.random() < 0.9 : isHand(s) ? Math.random() < 0.25 * (grad(s) ? 1 : 0) : grad(s);
  const body = notHair.filter((o) => !/eye|teeth|tongue|brow|lash|tear|occlu/i.test(o.name));
  const flowV = (s) => isArm(s) ? Math.random() < 0.2 : grad(s) && (skinnedNow(THREE, s, new THREE.Vector3()).y < shellNeck.value - 0.22 || Math.random() < 0.5);
  const flow = sampleSurface(THREE, body, Math.round((F.flow ?? 7000) * 6)).filter(below).filter(flowV).slice(0, F.flow ?? 7000);
  const en = sampleSurface(THREE, body, Math.round((F.energy ?? 9000) * 8)).filter(below).filter(gradV).map((s) => { const c = limbCoord(THREE, s, ref); return c ? Object.assign(s, c) : null; }).filter(Boolean).slice(0, F.energy ?? 9000);
  const rim = sampleSurface(THREE, body, Math.round((F.rim ?? 6000) * 4)).filter(below).filter(grad).slice(0, F.rim ?? 6000).map((s) => Object.assign(s, { n: triNormal(THREE, s) }));
  uGain.value = F.gain ?? 1;
  const arms = sampleSurface(THREE, body, Math.round((F.arms ?? 0) * 30)).filter(below).filter(grad).filter((s) => { const c = limbCoord(THREE, s, ref); return c && c.lid >= 3 && c.lid <= 5; }).slice(0, F.arms ?? 0);
  const objs = [makeFlow(THREE, ctx, flow, ref), makeEnergy(THREE, ctx, en, ref), makeRim(THREE, ctx, rim, ref), makeMotes(THREE, ctx, F.motes ?? 1600, floorY, h)];
  if (arms.length) objs.push(makeFlow(THREE, ctx, arms, ref));
  for (const o of objs) scene.add(o);
  return { counts: { flow: flow.length, arms: arms.length, energy: en.length, rim: rim.length, motes: F.motes ?? 1600 } };
}

// ---------- ribbons (GPU): dress ribbons, hair wisps, wide feature swirls ----------
export function makeRibbons(THREE, ctx, roots, ref, floorY, center, h) {
  const { LOOK, V, uFlow, uArmPts } = ctx;
  const SEG = 96, n = roots.length, V2 = n * SEG * 2;
  const pos = new Float32Array(V2 * 3), u = new Float32Array(V2), side = new Float32Array(V2),
    si = new Float32Array(V2 * 4), sw = new Float32Array(V2 * 4), prm = new Float32Array(V2 * 4), kind = new Float32Array(V2 * 2), index = [];
  roots.forEach((r, s) => {
    const seed = Math.random(), K = r.kind;
    const width = K === 2 ? 0.05 + Math.random() * 0.03 : K === 1 ? (r.flyaway ? 0.0025 : 0.002 + Math.random() * 0.004) : (0.003 + Math.pow(Math.random(), 2) * 0.012) * (LOOK.dressWidth ?? 1);
    const bright = K === 0 ? (0.35 + Math.pow(Math.random(), 1.5) * 1.1) * (LOOK.dressBright ?? 1) : K === 2 ? 1.1 + Math.random() * 0.3 : r.flyaway ? 1.2 : 0.35 + Math.pow(Math.random(), 1.5) * 1.1;
    const FEAT = [0.15, -0.45, 0.55, 2.7];   // lopsided: three sweeps start toward her right side, one to the left
    const spread = r.flyaway ? 1.4 + Math.random() * 0.5 : Math.random();
    const ang = K === 2 ? FEAT[r.fi % FEAT.length] + (Math.random() - 0.5) * 0.3 : Math.random() * Math.PI * 2;
    for (let k = 0; k < SEG; k++) for (let e = 0; e < 2; e++) {
      const v = (s * SEG + k) * 2 + e;
      pos.set([r.p.x, r.p.y, r.p.z], v * 3); u[v] = k / (SEG - 1); side[v] = e ? 1 : -1;
      si.set(r.si, v * 4); sw.set(r.sw, v * 4); prm.set([seed, spread, width, bright], v * 4); kind.set([K, ang], v * 2);
    }
    for (let k = 1; k < SEG; k++) { const v = (s * SEG + k) * 2; index.push(v - 2, v - 1, v, v - 1, v + 1, v); }
  });
  const g = new THREE.BufferGeometry();
  for (const [name, arr, sz] of [['position', pos, 3], ['u', u, 1], ['side', side, 1], ['sIdx', si, 4], ['sW', sw, 4], ['prm', prm, 4], ['kind', kind, 2]])
    g.setAttribute(name, new THREE.BufferAttribute(arr, sz));
  g.setIndex(index);
  const m = new THREE.ShaderMaterial({
    uniforms: { uTime: uFlow, uA: { value: V(LOOK.violet) }, uB: { value: V(LOOK.lilac) }, uFloor: { value: floorY }, uShinLo: { value: 0.02 },
      uCenter: { value: center }, uH: { value: h }, uHairLen: { value: LOOK.hairLen ?? 1 }, uSwirlMax: { value: LOOK.swirlMaxY ?? 0 }, uArm: uArmPts, ...skinUniforms(ref) },
    vertexShader: RIBBON_VS, fragmentShader: RIBBON_FS,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(g, m); mesh.frustumCulled = false; mesh.renderOrder = 3; return mesh;
}

// ---------- floor: dotted concentric rings + radial lines ----------
export function makeFloor(THREE, ctx, y) {
  const { LOOK, V, uTime, uFX, FLO } = ctx;
  const m = new THREE.ShaderMaterial({
    uniforms: { uTime, uFX, uA: { value: V(LOOK.violet) }, uB: { value: V(LOOK.lilac) }, uO: FLO.o, uO2: FLO.o2, uK: FLO.k, uPh: FLO.ph },
    vertexShader: `varying vec2 vP; varying vec2 vW; void main(){ vP=position.xy; vW=(modelMatrix*vec4(position,1.0)).xz; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0);}`,
    fragmentShader: `uniform float uTime; uniform vec4 uFX; uniform vec3 uA; uniform vec3 uB; uniform vec2 uO; uniform vec2 uO2; uniform float uK; uniform float uPh; varying vec2 vP; varying vec2 vW;
      float rg(vec2 o){ vec2 d=vW-o; d.y=-d.y; float r=length(d*vec2(1.0,1.15)); float x=r*9.0-uPh; float w=fwidth(x)*1.1;
        return smoothstep(w,0.0,abs(fract(x)-0.5))*(0.6+0.4*sin(atan(d.y,d.x)*3.0 + r*4.0 - uTime*0.3)); }
      void main(){ float r=length(vP*vec2(1.0,1.15));
        /* v12d: ring lines are world-locked (centred on uO, crossfading to uO2), only the light pool follows her, so planted feet never slide against them */
        float ring=mix(rg(uO),rg(uO2),uK); float wob=1.0;
        float fall=exp(-r*0.9)*smoothstep(0.08,0.35,r);
        float a=ring*fall*wob*0.35 + exp(-r*r*10.0)*0.12*(1.0-0.9*clamp(uFX.y,0.0,1.0));   /* v14: the light pool rides with her, so while she walks it fades (it read as the floor sliding under the planted feet) */
        gl_FragColor=vec4(mix(uA,uB,0.3)*a,1.0);}`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, extensions: { derivatives: true },
  });
  const f = new THREE.Mesh(new THREE.PlaneGeometry(14, 14), m);
  f.rotation.x = -Math.PI / 2; f.position.y = y; return f;
}

// ---------- background galaxy swirl ----------
export function makeGalaxy(THREE, LOOK, V) {
  const n = 22000, pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
  const A = V(LOOK.violet), B = V(LOOK.lilac), W = new THREE.Color(1, 1, 1), c = new THREE.Color();
  for (let i = 0; i < n; i++) {
    const arm = i % 3, r = Math.pow(Math.random(), 1.6) * 9 + 0.3;
    const ang = arm * 2.094 + r * 0.55 + (Math.random() - 0.5) * (0.9 / (1 + r * 0.2));
    pos[3*i] = Math.cos(ang) * r; pos[3*i+1] = Math.sin(ang) * r; pos[3*i+2] = (Math.random() - 0.5) * 0.6;
    c.copy(A).lerp(B, Math.random() * 0.6).lerp(W, Math.max(0, 0.6 - r * 0.15)); c.multiplyScalar(0.05 + Math.random() * 0.16);
    col.set([c.r, c.g, c.b], 3 * i);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.BufferAttribute(col, 3));
  const m = new THREE.PointsMaterial({ size: 0.03, vertexColors: true, transparent: true,
    depthWrite: false, blending: THREE.AdditiveBlending, sizeAttenuation: true });
  // round soft sprites (plain PointsMaterial draws squares, which bloom into square halos)
  m.onBeforeCompile = (sh) => { sh.fragmentShader = sh.fragmentShader.replace('#include <color_fragment>',
    '#include <color_fragment>\n float dq = length(gl_PointCoord - 0.5); if (dq > 0.5) discard; diffuseColor.rgb *= smoothstep(0.5, 0.0, dq);'); };
  return new THREE.Points(g, m);
}

// ---------- procedural idle for rigs without clips ----------
export function proceduralIdle(THREE, root, LOOK, state, face) {
  const bone = (n) => root.getObjectByName(n) || root.getObjectByName(n.replace(/\./g, ''));
  const rest = new Map(); root.traverse((o) => o.isBone && rest.set(o, o.quaternion.clone()));
  for (const [sh, fa, side] of [['Shldr.L', 'ForeArm.L', 1], ['Shldr.R', 'ForeArm.R', -1],
                                ['CC_Base_L_Upperarm', 'CC_Base_L_Forearm', 1], ['CC_Base_R_Upperarm', 'CC_Base_R_Forearm', -1]]) {
    const s = bone(sh), f = bone(fa); if (!s || !f) continue;
    root.updateMatrixWorld(true);
    const a = s.getWorldPosition(new THREE.Vector3()), b = f.getWorldPosition(new THREE.Vector3());
    const from = b.sub(a).normalize();
    const to = new THREE.Vector3(Math.sign(from.x || side) * 0.22, -1, 0.05).normalize();
    const dq = new THREE.Quaternion().setFromUnitVectors(from, to);
    const pw = s.parent.getWorldQuaternion(new THREE.Quaternion()), bw = s.getWorldQuaternion(new THREE.Quaternion());
    s.quaternion.copy(pw.clone().invert().multiply(dq).multiply(bw));
    rest.set(s, s.quaternion.clone());
  }
  if (LOOK.handPose) {
    const W = (b) => b.getWorldPosition(new THREE.Vector3());
    const turn = (b, axis, ang) => { root.updateMatrixWorld(true); const pw = b.parent.getWorldQuaternion(new THREE.Quaternion());
      const w = pw.clone().multiply(b.quaternion).premultiply(new THREE.Quaternion().setFromAxisAngle(axis, ang)); b.quaternion.copy(pw.invert().multiply(w)); rest.set(b, b.quaternion.clone()); };
    const best = (b, axis, ang, score) => { const q0 = b.quaternion.clone(); turn(b, axis, ang); root.updateMatrixWorld(true); const s1 = score();
      b.quaternion.copy(q0); turn(b, axis, -ang); root.updateMatrixWorld(true); if (score() < s1) { b.quaternion.copy(q0); turn(b, axis, ang); } root.updateMatrixWorld(true); };
    const P = LOOK.handPose;
    for (const S of ['L', 'R']) {
      const b = (n) => bone('CC_Base_' + S + '_' + n); if (!b('Hand') || !b('Index1')) continue;
      root.updateMatrixWorld(true);
      const fa = b('Forearm'), H = W(b('Hand')), tw = H.clone().sub(W(fa)).normalize();
      best(fa, tw, P.twist, () => Math.abs(W(b('Thumb3')).x) + 0.5 * W(b('Thumb3')).z);
      root.updateMatrixWorld(true);
      const h = W(b('Hand')), across = W(b('Index1')).sub(W(b('Pinky1'))).normalize(), down = W(b('Mid1')).sub(h).normalize();
      const nrm = new THREE.Vector3().crossVectors(across, down).normalize();
      if (nrm.dot(W(b('Thumb3')).sub(h)) < 0) nrm.negate();
      for (const [f, nb, a] of [['Index1', 'Mid3', P.spread], ['Ring1', 'Mid3', P.spread * 0.35], ['Pinky1', 'Ring3', P.spread * 1.1]])
        best(b(f), nrm, a, () => W(b(f.replace('1', '3'))).distanceTo(W(b(nb))));
      for (const [f, k] of [['Index', 0.8], ['Mid', 1.0], ['Ring', 1.15], ['Pinky', 1.3]]) for (const seg of ['1', '2', '3'])
        best(b(f + seg), across, P.curl * k * (seg === '1' ? 0.6 : 1), () => W(b(f + '3')).clone().sub(h).dot(nrm));
    }
  }
  const chest = bone('chest') || bone('CC_Base_Spine02'), head = bone('head') || bone('CC_Base_Head'),
    neck = bone('neck') || bone('CC_Base_NeckTwist01'), jaw = bone('lowerJaw') || bone('CC_Base_JawRoot');
  root.updateMatrixWorld(true);
  const jawAxis = jaw ? new THREE.Vector3(1, 0, 0).applyQuaternion(jaw.getWorldQuaternion(new THREE.Quaternion()).invert()) : null;
  const jq = new THREE.Quaternion();
  const e = new THREE.Euler(), q = new THREE.Quaternion();
  return (t) => {
    const think = state.mode === 'thinking' ? 1 : 0;
    const set = (b, x, y, z) => { if (!b) return; q.setFromEuler(e.set(x, y, z)); b.quaternion.copy(rest.get(b)).multiply(q); };
    set(chest, Math.sin(t * 1.3) * 0.015, 0, 0);
    set(neck, Math.sin(t * 0.5) * 0.02, Math.sin(t * 0.31) * 0.05, think * 0.06);
    set(head, Math.sin(t * 0.7) * 0.02 - think * 0.06, Math.sin(t * 0.43) * 0.06, Math.sin(t * 0.37) * 0.02);
    if (jaw) jaw.quaternion.copy(rest.get(jaw)).multiply(jq.setFromAxisAngle(jawAxis, (state.mode === 'talking' ? state.level : 0) * (face.visemes.length ? 0.12 : 0.18) * (0.6 + 0.4 * Math.abs(Math.sin(t * 9)))));
  };
}

// ---------- baked concavity: Laplacian along the normal, diffused to body-feature scale ----------
export function bakeCavity(THREE, geo, ITER = 40, HP = 80, NAME = 'aCav', PCT = 0.9) {
  const P = geo.attributes.position, N = geo.attributes.normal, n = P.count;
  const key = new Map(), id = new Int32Array(n); let m = 0;
  for (let i = 0; i < n; i++) { const k = `${P.getX(i).toFixed(4)},${P.getY(i).toFixed(4)},${P.getZ(i).toFixed(4)}`;
    let j = key.get(k); if (j === undefined) { j = m++; key.set(k, j); } id[i] = j; }
  const pos = new Float32Array(m * 3), nor = new Float32Array(m * 3);
  for (let i = 0; i < n; i++) { const j = id[i]; pos[3*j] = P.getX(i); pos[3*j+1] = P.getY(i); pos[3*j+2] = P.getZ(i);
    nor[3*j] += N.getX(i); nor[3*j+1] += N.getY(i); nor[3*j+2] += N.getZ(i); }
  const nb = Array.from({ length: m }, () => new Set()), idx = geo.index ? geo.index.array : null, T = idx ? idx.length : n;
  for (let t = 0; t < T; t += 3) { const a = id[idx ? idx[t] : t], b = id[idx ? idx[t+1] : t+1], c = id[idx ? idx[t+2] : t+2];
    nb[a].add(b).add(c); nb[b].add(a).add(c); nb[c].add(a).add(b); }
  let sp = pos.slice();
  for (let it = 0; it < ITER; it++) { const nx = new Float32Array(m * 3);
    for (let j = 0; j < m; j++) { let x = 0, y = 0, z = 0, k = 0; for (const q of nb[j]) { x += sp[3*q]; y += sp[3*q+1]; z += sp[3*q+2]; k++; }
      if (!k) { nx.set(sp.subarray(3*j, 3*j+3), 3*j); continue; } nx[3*j] = (sp[3*j] + x / k) / 2; nx[3*j+1] = (sp[3*j+1] + y / k) / 2; nx[3*j+2] = (sp[3*j+2] + z / k) / 2; }
    sp = nx; }
  const cav = new Float32Array(m);
  for (let j = 0; j < m; j++) { const l = Math.hypot(nor[3*j], nor[3*j+1], nor[3*j+2]) || 1;
    cav[j] = ((sp[3*j]-pos[3*j])*nor[3*j] + (sp[3*j+1]-pos[3*j+1])*nor[3*j+1] + (sp[3*j+2]-pos[3*j+2])*nor[3*j+2]) / l; }
  let base = cav.slice();
  for (let it = 0; it < HP; it++) { const nx = new Float32Array(m);
    for (let j = 0; j < m; j++) { let x = 0, k = 0; for (const q of nb[j]) { x += base[q]; k++; } nx[j] = k ? (base[j] + x / k) / 2 : base[j]; }
    base = nx; }
  for (let j = 0; j < m; j++) cav[j] -= base[j];
  const sorted = Array.from(cav).map(Math.abs).sort((a, b) => a - b), s95 = sorted[Math.floor(m * PCT)] || 1;
  const out = new Float32Array(n); for (let i = 0; i < n; i++) out[i] = Math.max(-1, Math.min(1, cav[id[i]] / s95));
  geo.setAttribute(NAME, new THREE.BufferAttribute(out, 1));
}
