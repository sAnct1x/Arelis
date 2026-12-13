// Aether layer over an unaltered rigged GLB. No network: three.js is vendored.
// v3: stars and ribbons are skinned and animated entirely on the GPU (no per-frame CPU work).
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { ShaderPass } from 'three/addons/postprocessing/ShaderPass.js';
import { createAnimator } from './anim.js';
import { GLB_PATH, FALLBACK_GLB_PATH, LOOK, MODEL_LOOK } from './config.js';
import { patchDualQuatSkinning } from './aether_shaders.js';
import {
  bakeCavity, createReveal, makeAetherFX, makeAura, makeFloor, makeGalaxy,
  makeRibbons, makeSurfaceStars, proceduralIdle, sampleSurface, shellMaterial, skinnedNow,
} from './aether_layers.js';

patchDualQuatSkinning(THREE);
if (new URLSearchParams(location.search).has('freeze')) { let s = 12345; Math.random = () => { s = (s + 0x6D2B79F5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }   // test hook: seeded randoms so ?freeze A/B renders match

const status = document.getElementById('s');
const params = new URLSearchParams(location.search);
const V = (a) => new THREE.Color(...a);

// ?transparent=1 (Arelis dock): clear to alpha 0 and give the final image alpha = its brightest channel,
// premultiplied. Over black that composites to exactly the opaque image; elsewhere only her light shows.
const TRANSPARENT = params.has('transparent');
if (TRANSPARENT) { document.documentElement.style.background = 'transparent'; document.body.style.background = 'transparent'; }
const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: params.get('pdb') !== '0', alpha: TRANSPARENT, premultipliedAlpha: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.setSize(innerWidth, innerHeight);
renderer.setClearColor(0x000000, TRANSPARENT ? 0 : 1);
// A lost context never comes back on its own here; report it so the panel shows the painted face instead of nothing.
renderer.domElement.addEventListener('webglcontextlost', () => { console.warn('[avatar] webgl lost'); window.__error = 'WebGL context lost'; });
renderer.domElement.addEventListener('webglcontextrestored', () => console.info('[avatar] webgl restored'));
console.info('[avatar] renderer init webgl2=' + renderer.capabilities.isWebGL2 + ' ratio=' + renderer.getPixelRatio() + ' size=' + innerWidth + 'x' + innerHeight);
document.body.appendChild(renderer.domElement);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(30, innerWidth / innerHeight, 0.05, 200);
// Full-body framing at any aspect: her rest-pose skinned box (Box3 precise) plus a margin fits both the
// vertical and the horizontal field of view; the slight look-down of the old fixed camera is kept.
const FIT = { box: null, margin: 1.18, minW: 0.5 };   // minW: width floor (x height) so gestures stay in frame
function fitFull() { const b = FIT.box; if (!b) return; const s = b.getSize(new THREE.Vector3()), c = b.getCenter(new THREE.Vector3());
  const tv = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)), H = s.y * FIT.margin, W = Math.max(s.x, s.y * FIT.minW) * FIT.margin;
  const d = Math.max(H / 2 / tv, W / 2 / (tv * camera.aspect)) + s.z / 2;
  camera.position.set(c.x, c.y + d * 0.03, c.z + d); camera.lookAt(c.x, c.y, c.z); }
const uTime = { value: 0 };
const uFlow = { value: 0 };   // anim: flow clock for threads/swirls/stars (runs faster while thinking; equals uTime at rate 1)
const uAnim = { value: new THREE.Vector4(1, 1, 0, 0) };   // anim: x glow mul, y rim mul, z shimmer (neutral = 1,1,0)
const herLayers = [];   // her own layers that fade in with the reveal
const links = { U: null, aura: null, floorRing: null };   // shared with anim.js: look anchors and the parts that follow her walk
let armBones = null;
const state = { mode: 'idle', level: 0 };           // idle | thinking | talking; level = voice 0..1
const face = { blinkAt: 2 + Math.random() * 3, blinkT: -1, visemes: [] };   // filled once morph targets are found
window.aether = { setState: (m) => (state.mode = m), setLevel: (v) => (state.level = v),
  blinkNow: () => { face.blinkT = 0; }, holdBlink: (v) => { face.hold = v; } };

const shellNeck = { value: 1e9 };   // bind-pose height of the neck/chin line, set after load
const HIPY = { value: -99 };
const NAVEL = { value: new THREE.Vector4(0, -99, 0, 0.012) };   // world pos + radius, found from the baked cavity
const FACE = { value: new THREE.Vector4(0, -99, -99, 0) };   // eye-line centre (world), set after load
const WHITE = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1); WHITE.needsUpdate = true;
const uRes = { value: new THREE.Vector2(1, 1) };
const uRvDir = { value: 1 };   // v12f: +1 materializing, -1 dissolving
const uNeckS = { value: 0.8 };   // v12b: neck height in screen space (0 bottom, 1 top)
const uFX = { value: new THREE.Vector4(0, 0, 0, 0) };   // x voice level (smoothed), y walk weight, z travel z, w spare
const uRing = { value: new THREE.Vector3() };
const uArmPts = { value: [0,1,2,3,4,5].map(() => new THREE.Vector3(0, -9, 0)) };   // vr2: L/R shoulder, elbow, wrist (world) for the swirl arm fade
const uApp = { value: 1 };
const uAppL = { value: 1 };   // vr2: presence on a linear clock (the reveal sweep and the head fade use this; uApp stays eased for the aether layers)
const uGain = { value: 1 };  // v11b: LOOK.fx.gain, overall brightness of the aether layers
const FLO = { o: { value: new THREE.Vector2() }, o2: { value: new THREE.Vector2() }, k: { value: 0 }, ph: { value: 0 }, idle: 0 };   // v12d

const ctx = {
  LOOK, V, renderer, uTime, uFlow, uAnim, uFX, uRing, uArmPts, uApp, uAppL,
  uRvDir, uNeckS, uGain, uRes, shellNeck, HIPY, NAVEL, FACE, FLO, WHITE, params,
};
const { revealOn, appear, startAppear } = createReveal(THREE, ctx);

// ---------- load ----------
let mixer = null, idleFn = null, animator = null;
const galaxy = makeGalaxy(THREE, LOOK, V); galaxy.renderOrder = 7; galaxy.position.set(0, 1.4, -9); galaxy.rotation.x = -0.35; scene.add(galaxy);
const partOf = (o) => { const n = (o.name + ' ' + (o.parent ? o.parent.name : '')).toLowerCase();
  return n.includes('hair') ? 'hair' : n.includes('dress') ? 'dress' : 'other'; };

function onModel(gltf) {
  const root = gltf.scene; scene.add(root); window.__root = root;   // test hook (morph checks)
  root.updateMatrixWorld(true);
  if (!gltf.animations.length) idleFn = proceduralIdle(THREE, root, LOOK, state, face);   // arms down before measuring
  root.updateMatrixWorld(true);
  const skinned = [];
  root.traverse((o) => { if (o.isSkinnedMesh) skinned.push(o); });
  for (const o of skinned) { o.skeleton.update(); if (!o.skeleton.boneTexture) o.skeleton.computeBoneTexture(); }
  const box = new THREE.Box3().setFromObject(root, true), size = box.getSize(new THREE.Vector3());
  const report = { meshes: 0, skinned: skinned.length, verts: 0, bones: skinned[0] ? skinned[0].skeleton.bones.length : 0,
    anims: gltf.animations.map((a) => a.name), size: size.toArray().map((x) => +x.toFixed(3)) };
  const ref = skinned[0];
  // GPU particles/ribbons use ref's skeleton for every source mesh: valid when all meshes share one skin.
  report.sharedSkin = skinned.every((o) => o.skeleton.bones.length === ref.skeleton.bones.length
    && o.bindMatrix.equals(ref.bindMatrix) && o.matrixWorld.equals(ref.matrixWorld)
    && o.skeleton.bones.every((b, i) => b === ref.skeleton.bones[i]));
  root.traverse((o) => {
    if (!o.isMesh) return; report.meshes++; report.verts += o.geometry.attributes.position.count;
    if (params.has('orig')) return;   // debug: original materials
    const orig = Array.isArray(o.material) ? o.material[0] : o.material;
    const isHair = partOf(o) === 'hair', inMouth = /teeth|tongue/i.test(o.name + ' ' + (o.parent ? o.parent.name : ''));
    const isCornea = /cornea/i.test(orig && orig.name || '');
    const cardAlpha = !isCornea && (isHair || (orig && orig.transparent)) && orig && orig.map ? orig.map : null;   // hair/brow/lash cards: keep only their cut-out alpha
    o.material = new THREE.MeshBasicMaterial({ color: V(LOOK.interior), transparent: !!cardAlpha, opacity: 1,
      ...(cardAlpha ? (isHair
        ? { color: V(LOOK.violet).multiplyScalar(0.45), alphaMap: cardAlpha, alphaTest: 0.45, transparent: false, opacity: 1, depthWrite: true, side: THREE.DoubleSide }   // cut-out hair volume, writes depth
        : { alphaMap: cardAlpha, alphaTest: 0.3, opacity: 0.6, depthWrite: false }) : {}) });
    if (cardAlpha) { o.material.onBeforeCompile = (sh) => { sh.fragmentShader = sh.fragmentShader.replace('#include <alphamap_fragment>', 'diffuseColor.a *= texture2D( alphaMap, vAlphaMapUv ).a;'); }; }
    o.renderOrder = cardAlpha && !isHair ? 1 : 0;
    if (!cardAlpha && LOOK.bodyForm) o.material.onBeforeCompile = (sh) => {   // see-through body: interior fill only from the neck up (keeps face occluding hair behind)
      sh.uniforms.uNeckY = shellNeck; sh.uniforms.uFace = FACE;
      sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying float vWy; varying float vWx;').replace('#include <project_vertex>', '#include <project_vertex>\nvWy = (modelMatrix * vec4(transformed,1.0)).y; vWx = (modelMatrix * vec4(transformed,1.0)).x;');
      sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying float vWy; varying float vWx; uniform float uNeckY; uniform vec4 uFace;').replace('void main() {', 'void main() {\n float nA = smoothstep(uNeckY - 0.03, uNeckY + 0.05, vWy) * (1.0 - smoothstep(0.055, 0.085, abs(vWx - uFace.x)) * (1.0 - smoothstep(uNeckY - 0.02, uNeckY + 0.06, vWy))); if (nA < 0.03) discard;').replace('#include <opaque_fragment>', 'diffuseColor.a = nA;\n#include <opaque_fragment>');   // pass 8: solid head (p5), wide height fade down the neck
      };
    if (!cardAlpha && LOOK.bodyForm) {   // pass 8: solid face again (hides hair behind it); blended so the neck fades instead of a hard cut
      o.material.transparent = true; o.material.depthWrite = true; o.renderOrder = -1;
      if (inMouth) o.material.colorWrite = false;   // teeth/inner mouth: depth only
    };
    if (o.isSkinnedMesh) o.frustumCulled = false;   // three keeps a SkinnedMesh's bounds from its first pose; walking/gestures then culled her fill and face pass
    if (isCornea) o.visible = false;   // clear cornea layer: no fill, no glow (eyeball below stays)
    if (o.isSkinnedMesh && !inMouth && !isCornea) {
      if (!o.geometry.attributes.aCav) { if (!cardAlpha && o.geometry.attributes.normal) { bakeCavity(THREE, o.geometry); bakeCavity(THREE, o.geometry, 3, 12, 'aCavF', 0.97); } else { const z = new Float32Array(o.geometry.attributes.position.count); o.geometry.setAttribute('aCav', new THREE.BufferAttribute(z, 1)); o.geometry.setAttribute('aCavF', new THREE.BufferAttribute(z, 1)); } }
      if (!o.geometry.attributes.aHand && o.geometry.attributes.skinIndex) {   // pass 14: hand mask from skin weights
        const si = o.geometry.attributes.skinIndex, sw = o.geometry.attributes.skinWeight, hv = new Float32Array(si.count);
        const isH = o.skeleton.bones.map((b) => /_(Hand|Thumb\d|Index\d|Mid\d|Ring\d|Pinky\d)$/.test(b.name));
        for (let i = 0; i < si.count; i++) for (let k = 0; k < 4; k++) if (isH[si.getComponent(i, k)]) hv[i] += sw.getComponent(i, k);
        o.geometry.setAttribute('aHand', new THREE.BufferAttribute(hv, 1)); }
      if (!o.geometry.attributes.aWr && o.geometry.attributes.skinIndex) {   // r8: wrist proximity in bind pose (distance to the _Hand bone, normalised by forearm length)
        const P = o.geometry.attributes.position, wv = new Float32Array(P.count), bs = o.skeleton.bones, inv = o.skeleton.boneInverses;
        const bp = (i) => new THREE.Vector3().setFromMatrixPosition(inv[i].clone().invert());
        const v = new THREE.Vector3(), hs = [];
        bs.forEach((b, i) => { if (/_Hand$/.test(b.name)) { const f = bs.findIndex((c) => c === b.parent); const h = bp(i); let L = 0.25; if (f >= 0) { const fp = bp(f); L = Math.max(h.distanceTo(fp), 1e-4); if (/Twist/.test(bs[f].name) && bs[f].parent) { const g = bs.indexOf(bs[f].parent); if (g >= 0) L = Math.max(L, h.distanceTo(bp(g))); } } hs.push([h, L]); } });
        for (let i = 0; i < P.count; i++) { v.fromBufferAttribute(P, i).applyMatrix4(o.bindMatrix); let m = 0; for (const [h, L] of hs) { const d = v.distanceTo(h) / L; m = Math.max(m, 1 - THREE.MathUtils.smoothstep(d, 0.10, 0.5)); } wv[i] = m; }
        o.geometry.setAttribute('aWr', new THREE.BufferAttribute(wv, 1)); }
      if (!o.geometry.attributes.aElb && o.geometry.attributes.skinIndex) {   // v13: arm-only vertices get dual-quaternion skinning (elbow volume)
        const si = o.geometry.attributes.skinIndex, sw = o.geometry.attributes.skinWeight, ev = new Float32Array(si.count);
        const isA = o.skeleton.bones.map((b) => /_(Upperarm|UpperarmTwist\d+|Forearm|ForearmTwist\d+|Elbow\w*)$/.test(b.name));
        for (let i = 0; i < si.count; i++) { let w = 0; for (let k = 0; k < 4; k++) if (isA[si.getComponent(i, k)]) w += sw.getComponent(i, k); ev[i] = Math.max(0, Math.min(1, (w - 0.9) / 0.09)); ev[i] = ev[i] * ev[i] * (3 - 2 * ev[i]); }
        o.geometry.setAttribute('aElb', new THREE.BufferAttribute(ev, 1)); }
      const shell = new THREE.SkinnedMesh(o.geometry, shellMaterial(THREE, ctx, cardAlpha, !!cardAlpha && !isHair, /Std_Eye_/i.test(orig && orig.name || '')));   // same geometry, same skeleton
      if (isHair) shell.material.side = THREE.DoubleSide;
      shell.bind(o.skeleton, o.bindMatrix); shell.renderOrder = 2; shell.frustumCulled = false;
      if (!cardAlpha && !isHair) { const occ = new THREE.SkinnedMesh(o.geometry, new THREE.MeshBasicMaterial({ colorWrite: false, transparent: true, depthWrite: true })); occ.bind(o.skeleton, o.bindMatrix); occ.renderOrder = 6; occ.frustumCulled = false; o.parent.add(occ); }   // pass 11: depth-only body, drawn just before the galaxy so its dust clumps don't show through the stomach
      if (o.morphTargetInfluences) { shell.morphTargetInfluences = o.morphTargetInfluences; shell.morphTargetDictionary = o.morphTargetDictionary; }
      o.parent.add(shell); shell.position.copy(o.position); shell.quaternion.copy(o.quaternion); shell.scale.copy(o.scale);
    }
  });
  const h = size.y, cx = (box.min.x + box.max.x) / 2, cz = (box.min.z + box.max.z) / 2;
  const view = params.get('view') || 'full';
  if (view === 'torso') { camera.position.set(cx, box.min.y + h * 0.62, h * 0.9); camera.lookAt(cx, box.min.y + h * 0.6, cz); }
  else if (view === '34') { camera.position.set(cx + h * 1.4, box.min.y + h * 0.55, cz + h * 1.9); camera.lookAt(cx, box.min.y + h * 0.48, cz); }
  else if (view === 'stomach') { camera.position.set(cx, box.min.y + h * 0.6, cz + h * 0.3); camera.lookAt(cx, box.min.y + h * 0.6, cz); }
  else if (view === 'side') { camera.position.set(cx + h * 0.4, box.min.y + h * 0.95, cz + h * 0.32); camera.lookAt(cx, box.min.y + h * 0.92, cz); }
  else if (view === 'mid') { camera.position.set(cx, box.min.y + h * 0.79, cz + h * 0.82); camera.lookAt(cx, box.min.y + h * 0.785, cz); }
  else if (view === 'face') { camera.position.set(cx, box.min.y + h * 0.93, h * 0.55); camera.lookAt(cx, box.min.y + h * 0.92, cz); }
  else { FIT.box = box.clone(); fitFull(); }
  window.__cam = camera;   // test hook: inspection renders move the camera directly

  if (gltf.animations.length) {
    mixer = new THREE.AnimationMixer(root);
    const clip = gltf.animations.find((a) => /idle/i.test(a.name)) || gltf.animations[0];
    mixer.clipAction(clip).play(); report.playing = clip.name;
  } else report.playing = 'procedural (no clips in GLB)';

  if (params.get('hide')) { const re = new RegExp(params.get('hide'), 'i'); root.traverse((o) => { if (o.isMesh && re.test(o.name + ' ' + o.parent.name)) o.visible = false; }); }
  { const w = (n) => { const b = root.getObjectByName(n); return b ? b.getWorldPosition(new THREE.Vector3()).toArray().map((x) => +x.toFixed(3)) : null; };
    report.bonesAt = { head: w('CC_Base_Head'), eyeL: w('CC_Base_L_Eye'), hip: w('CC_Base_Hip') }; }
  { const e1 = root.getObjectByName('CC_Base_L_Eye'), e2 = root.getObjectByName('CC_Base_R_Eye');
    if (e1 && e2) { const m = e1.getWorldPosition(new THREE.Vector3()).add(e2.getWorldPosition(new THREE.Vector3())).multiplyScalar(0.5); FACE.value.set(m.x, m.y, m.z, 1); } }
  { const k = LOOK.eyeScale ?? 1; for (const n of ['CC_Base_L_Eye', 'CC_Base_R_Eye']) { const b = root.getObjectByName(n); if (b) b.scale.multiplyScalar(k); } }   // pass 13: eyeballs scaled about the eye-bone pivots
  report.meshNames = []; root.traverse((o) => o.isMesh && report.meshNames.push(o.name + '<' + o.parent.name + '>' + (o.material.alphaMap ? '*' : '')));
  { let top = -1e9, bot = 1e9; for (const o of skinned) { o.geometry.computeBoundingBox(); top = Math.max(top, o.geometry.boundingBox.max.y); bot = Math.min(bot, o.geometry.boundingBox.min.y); }
    shellNeck.value = box.min.y + h * 0.855;
    { // navel: deepest coarse-cavity vertex on the front midline of the stomach
      const hipB = root.getObjectByName('CC_Base_Hip'), hy = hipB ? hipB.getWorldPosition(new THREE.Vector3()).y : box.min.y + h * 0.52;
      let best = -1e9; const v = new THREE.Vector3();
      for (const o of skinned) { const c = o.geometry.attributes.aCav, P = o.geometry.attributes.position; if (!c || /hair|eye|teeth|tongue/i.test(o.name)) continue;
        for (let i = 0; i < P.count; i++) { o.getVertexPosition(i, v).applyMatrix4(o.matrixWorld);
          if (v.y < hy || v.y > hy + 0.25 || Math.abs(v.x - cx) > 0.02 || v.z < cz) continue;
          if (c.getX(i) > best) { best = c.getX(i); NAVEL.value.set(v.x, v.y, v.z, 0.0065); } } }
      report.navel = NAVEL.value.toArray().map((x) => +x.toFixed(3)).concat([+hy.toFixed(3), +cz.toFixed(3)]);
    }
    const hip = root.getObjectByName('CC_Base_Hip'); HIPY.value = hip ? hip.getWorldPosition(new THREE.Vector3()).y : box.min.y + h * 0.52; }   // world space
  const floorY = box.min.y, center = new THREE.Vector3(cx, floorY, cz);
  const hair = skinned.filter((o) => partOf(o) === 'hair'), dress = skinned.filter((o) => partOf(o) === 'dress');
  const notHair = skinned.filter((o) => partOf(o) !== 'hair');
  const starSrc = [...sampleSurface(THREE, notHair, Math.round(LOOK.particles * 0.95)).filter((s) => { const q = skinnedNow(THREE, s, new THREE.Vector3());
      const y = (q.y - floorY) / Math.max(0.1, shellNeck.value - floorY); return q.y < shellNeck.value ? Math.random() < 1.0 - 0.7 * Math.pow(Math.min(1, Math.max(0, y)), 0.8) : Math.random() < 0.15; }),   // v13: thinning going up
                   ...sampleSurface(THREE, hair.length ? hair : skinned, Math.round(LOOK.particles * 0.01))];
  { const ss = makeSurfaceStars(THREE, ctx, starSrc, ref); scene.add(ss); herLayers.push(ss); }
  { const au = makeAura(THREE, ctx, center, h); scene.add(au); links.aura = au; herLayers.push(au); }   // v10 walk: aura follows her travel
  report.fx = (makeAetherFX(THREE, ctx, notHair, ref, floorY, h, scene) || {}).counts || 'off';   // v11 animated aether
  const pick = (meshes, k, test) => sampleSurface(THREE, meshes.length ? meshes : skinned, k * 8)
    .filter((s) => test(skinnedNow(THREE, s, new THREE.Vector3()))).slice(0, k);
  const evenAround = (meshes, k) => {
    const hc = new THREE.Vector3(FACE.value.x, FACE.value.y, FACE.value.z - 0.08), bins = Array.from({ length: 24 }, () => []);
    for (const s of sampleSurface(THREE, meshes.length ? meshes : skinned, k * 40)) {
      const p = skinnedNow(THREE, s, new THREE.Vector3());
      if (p.y < FACE.value.y - 0.06 || p.y > box.max.y - h * 0.03) continue;
      const a = Math.atan2(p.x - hc.x, -(p.z - hc.z));   // 0 = back, ±pi = face
      if (Math.abs(a) > 2.2) continue;
      bins[Math.min(23, Math.floor((a + 2.2) / 4.4 * 24))].push(s);
    }
    const out = []; for (let i = 0; out.length < k && i < k; i++) for (const b of bins) if (b[i] && out.length < k) out.push(b[i]);
    return out;
  };
  const roots = [
    ...pick(dress, LOOK.dressRibbons, LOOK.hemFromLegs ? (p) => p.y < floorY + h * 0.56 && p.y > floorY + h * 0.1 && Math.abs(p.x - cx) < 0.16   // hips + thighs only
      : (p) => p.y < floorY + h * 0.6 && p.y > floorY + h * 0.25).map((s) => ({ ...s, kind: 0 })),
    ...(LOOK.hairLen > 1 ? evenAround(hair, LOOK.hairWisps) : pick(hair, LOOK.hairWisps, (p) => p.y > box.max.y - h * 0.12)).map((s) => ({ ...s, kind: 1 })),
    ...pick(hair, LOOK.flyaways, (p) => p.y > box.max.y - h * 0.08 && Math.abs(p.x - cx) > 0.04).map((s) => ({ ...s, kind: 1, flyaway: true })),
    ...[...(LOOK.noHeadSwirls ? [] : pick(notHair, 60, (p) => p.y > floorY + h * 0.78 && p.y < floorY + h * 0.83 && Math.abs(p.x - cx) > 0.1).slice(0, 2)),
        ...pick(notHair, 60, (p) => p.y > floorY + h * 0.47 && p.y < floorY + h * 0.55 && Math.abs(p.x - cx) > 0.08).slice(0, Math.max(0, LOOK.featureRibbons - (LOOK.noHeadSwirls ? 0 : 2)))]
      .map((s, fi) => ({ ...s, kind: 2, fi })),
  ];
  { const rb = makeRibbons(THREE, ctx, roots, ref, floorY, center, h); scene.add(rb); herLayers.push(rb); }
  { const fl = makeFloor(THREE, ctx, floorY + 0.001); scene.add(fl); links.floorRing = fl; }   // v10 walk: the ring disc follows her
  report.ribbons = { dress: roots.filter((r) => r.kind === 0).length, hair: roots.filter((r) => r.kind === 1).length, feature: roots.filter((r) => r.kind === 2).length };
  const VIS = ['V_Open', 'V_Wide', 'V_Tight_O', 'V_Explosive', 'V_Lip_Open', 'V_Dental_Lip', 'V_Affricate'];
  root.traverse((o) => {
    const d = o.morphTargetDictionary; if (!d || o.material.type === 'ShaderMaterial') return;
    face.visemes.push({ inf: o.morphTargetInfluences, dict: d, vis: VIS.map((n) => d[n]),
      blink: ['Eye_Blink_L', 'Eye_Blink_R', 'Eye_Blink'].map((n) => d[n]).filter((i) => i !== undefined) });
  });
  report.morphMeshes = face.visemes.length;
  report.mapped = { visemes: VIS.filter((n) => face.visemes.some((f) => f.vis[VIS.indexOf(n)] !== undefined)),
    blink: [...new Set(face.visemes.flatMap((f) => f.blink.length ? ['Eye_Blink_L/R'] : []))] };
  if (!mixer) {   // anim: motion layer (breath, sway, gaze, blinks, expressions, states)
    animator = createAnimator(THREE, root, face, uAnim, { links });
    window.avatar = animator.api; window.avatar.refit = () => window.aether.refit();   // m1: host refit after a layout settles
    animator.api.setTint = (deg) => window.aether.setTint(+deg || 0);   // v11: tint on the avatar API too
    window.aether.setState = (m) => animator.api.setState(m); window.aether.setLevel = (v) => animator.api.setLevel(v);
  }
  window.__report = report;
  status.remove();
  root.traverse((o) => { if (o.isMesh || o.isPoints) o.frustumCulled = false; });   // v10 walk (walk-copy fix): bounding spheres are cached at the origin, so once she walks off it the hair occluder got culled (white head flare)
  links.U = { FACE, NAVEL, HIPY, rest: { face: FACE.value.clone(), navel: NAVEL.value.clone(), hipY: HIPY.value } };   // v10 walk: world-space look anchors, moved with her by anim.js
  revealOn(root); herLayers.forEach(revealOn);   // v12
  if (animator) { animator.api.materialize = (d) => startAppear(1, d); animator.api.dissolve = (d) => startAppear(0, d);
    Object.defineProperty(animator.api, 'appear', { get: () => appear.a }); }
  window.__ready = true;
  console.info('[avatar] scene ready ms=' + Math.round(performance.now() - GLB_T0));
}
const loader = new GLTFLoader();
const GLB_T0 = performance.now();
const failed = (err) => { console.error('[avatar] glb failed ' + err); status.textContent = 'GLB load failed: ' + err; window.__error = String(err); };
const PRIMARY = params.get('glb') || GLB_PATH;   // ?glb= override for testing the fallback
const BASE_LOOK = { ...LOOK };
const useLook = (path) => { Object.assign(LOOK, BASE_LOOK); for (const [k, v] of Object.entries(MODEL_LOOK)) if (path.includes(k)) Object.assign(LOOK, v); };
loader.load(PRIMARY, (g) => { console.info('[avatar] glb loaded ms=' + Math.round(performance.now() - GLB_T0)); window.__model = PRIMARY; useLook(PRIMARY); onModel(g); }, undefined, (err) => {
  console.warn('[avatar] glb primary failed, using fallback ' + err);
  loader.load(FALLBACK_GLB_PATH, (g) => { window.__model = FALLBACK_GLB_PATH; useLook(FALLBACK_GLB_PATH); onModel(g); }, undefined, failed);
});

// ---------- post ----------
const composer = new EffectComposer(renderer);
composer.addPass(new RenderPass(scene, camera));
const bloom = new UnrealBloomPass(new THREE.Vector2(innerWidth, innerHeight), LOOK.bloom.strength, LOOK.bloom.radius, LOOK.bloom.threshold);
composer.addPass(bloom); composer.addPass(new OutputPass());
// v11: room tint, same HSV hue pass as the app (?hue= degrees, setTint at runtime); off at 0, so the untinted scene is unchanged
const tint = (() => { const rnd = Math.random; Math.random = () => 0.5; const p = new ShaderPass({
  uniforms: { tDiffuse: { value: null }, uHue: { value: 0 } }, vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: `uniform sampler2D tDiffuse; uniform float uHue; varying vec2 vUv; void main(){ vec4 c = texture2D(tDiffuse, vUv);
    vec4 K = vec4(0.0, -1.0 / 3.0, 2.0 / 3.0, -1.0); vec4 p = mix(vec4(c.bg, K.wz), vec4(c.gb, K.xy), step(c.b, c.g));
    vec4 q = mix(vec4(p.xyw, c.r), vec4(c.r, p.yzx), step(p.x, c.r)); float d = q.x - min(q.w, q.y);
    vec3 h = vec3(fract(abs(q.z + (q.w - q.y) / (6.0 * d + 1e-10)) + uHue), d / (q.x + 1e-10), q.x);
    vec3 rgb = h.z * mix(vec3(1.0), clamp(abs(fract(h.xxx + vec3(1.0, 2.0 / 3.0, 1.0 / 3.0)) * 6.0 - 3.0) - 1.0, 0.0, 1.0), h.y);
    gl_FragColor = vec4(rgb, c.a); }` }); Math.random = rnd; return p; })();
window.aether.setTint = (deg) => { tint.uniforms.uHue.value = (((+deg || 0) % 360) + 360) % 360 / 360; tint.enabled = !!(+deg); };
window.aether.setTint(params.get('hue'));
composer.addPass(tint);
// Built with Math.random parked: its material UUID must not shift the ?freeze seed (A/B renders).
if (TRANSPARENT) { const rnd = Math.random; Math.random = () => 0.5; composer.addPass(new ShaderPass({ uniforms: { tDiffuse: { value: null } },
  vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: 'uniform sampler2D tDiffuse; varying vec2 vUv; void main(){ vec3 c = texture2D(tDiffuse, vUv).rgb;'
    + ' float e = 1.0 - smoothstep(0.45, 0.98, length((vUv - 0.5) * 2.0));'
    + ' e = mix(e, 1.0, smoothstep(0.2, 0.6, max(c.r, max(c.g, c.b))) * smoothstep(0.0, 0.3, e));'
    + ' c *= e; gl_FragColor = vec4(c, max(c.r, max(c.g, c.b))); }' })); Math.random = rnd; }


// Follow the view's size every frame, not only on 'resize': the dock can resize the view while
// it is hidden, and a missed event left the canvas at its old size, clipped by the dock edge.
const _sz = new THREE.Vector2();
function fitView() { renderer.getSize(_sz); if (_sz.x === innerWidth && _sz.y === innerHeight) return false;
  camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix(); fitFull();
  renderer.setSize(innerWidth, innerHeight); composer.setSize(innerWidth, innerHeight);
  console.info('[avatar] canvas resize size=' + innerWidth + 'x' + innerHeight); return true; }
// m1 blank: one draw, counted. A frame that throws or draws nothing is logged (at most once a second), and a throw before
// the final pass leaves the buffer as it was: preserveDrawingBuffer keeps the last good frame, so nothing empty is presented.
renderer.info.autoReset = false;
const FS = { calls: 0, frames: 0, zero: 0, errs: 0, logAt: 0 };
function safeRender(why) { renderer.info.reset(); try { composer.render(); } catch (e) { FS.errs++; flog('render error ' + why + ' ' + (e && e.message)); return false; }
  const c = renderer.info.render.calls; FS.calls += c; FS.frames++; if (c === 0) { FS.zero++; flog('zero-call frame ' + why); } return true; }
function flog(msg) { const now = performance.now(); if (now - FS.logAt < 1000) return; FS.logAt = now; console.warn('[avatar] ' + msg); }
// m1 blank: setSize reassigns canvas.width/height, which clears it. From the resize event the next RAF draw could be
// a compositor frame away, so a grab could catch the cleared canvas (blank on resize/maximize/restore). Redraw at once.
addEventListener('resize', () => { if (fitView() && window.__ready) safeRender('resize'); });
// m1: the host calls refit() once a layout settles. The page takes its real size, the camera its aspect and
// framing, and one frame is drawn now, so a view resized while frames were held never shows an empty canvas.
window.aether.refit = () => { fitView(); camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix(); fitFull(); if (window.__ready) safeRender('refit'); };

// Talking: level 0..1 drives a slow cycle through CC visemes (crossfaded). Blinking: random 2-6 s, ~150 ms.
let visT = 0, visLvl = 0;
function updateFace(t, dt) {
  if (!face.visemes.length) return;
  const talking = state.mode === 'talking';
  visLvl += ((talking ? state.level : 0) - visLvl) * Math.min(1, dt * 18);
  visT += dt * (5 + 4 * visLvl);                       // ~5-9 viseme changes per second
  if (t > face.blinkAt && face.blinkT < 0) face.blinkT = 0;
  let blink = 0;
  if (face.blinkT >= 0) { face.blinkT += dt; const x = face.blinkT / 0.16; blink = x < 1 ? Math.sin(Math.PI * x) : 0;
    if (x >= 1) { face.blinkT = -1; face.blinkAt = t + 2 + Math.random() * 4 + (Math.random() < 0.15 ? -1.8 : 0); } }
  if (face.hold !== undefined) blink = face.hold;
  for (const f of face.visemes) {
    const n = f.vis.length, k = Math.floor(visT) % n, fr = visT % 1;
    f.vis.forEach((idx, i) => { if (idx === undefined) return;
      const w = i === k ? 1 - fr * fr : i === (k + 1) % n ? fr * fr : 0;
      f.inf[idx] = w * visLvl * (i === 0 ? 1.0 : 0.8); });
    for (const b of f.blink) f.inf[b] = blink;
  }
}
const clock = new THREE.Clock();
const FREEZE = new URLSearchParams(location.search).has('freeze') ? +new URLSearchParams(location.search).get('freeze') : null;   // test hook: fixed time so A/B renders match
const ft = []; window.__frameMs = () => ft.length ? ft.reduce((a, b) => a + b) / ft.length : null;
function frame(dt) {
  try { frameBody(dt); } catch (e) { FS.errs++; flog('frame error ' + (e && e.message)); }   // the draw is skipped: the last good frame stays
}
function frameBody(dt) {
  const t0 = performance.now();
  fitView();
  uTime.value += dt;
  let flow = 1;
  if (animator && FREEZE === null) flow = animator.update(dt);
  else { if (mixer) mixer.update(dt); if (idleFn) idleFn(uTime.value); updateFace(uTime.value, dt); }
  uFlow.value += dt * flow;
  if (appear.t < 1) { appear.t = Math.min(1, appear.t + dt / appear.dur); const e = appear.t * appear.t * (3 - 2 * appear.t); appear.a = appear.from + (appear.to - appear.from) * e; }   // v12
  uApp.value = appear.a; uAppL.value = appear.t >= 1 ? appear.to : appear.from + (appear.to - appear.from) * appear.t; if (appear.to !== appear.from) uRvDir.value = appear.to > appear.from ? 1 : -1; renderer.getDrawingBufferSize(uRes.value);
  if (window.__root) { const AB = armBones || (armBones = ['L_Upperarm','L_Forearm','L_Hand','R_Upperarm','R_Forearm','R_Hand'].map((n) => window.__root.getObjectByName('CC_Base_' + n))); AB.forEach((b, i) => b && b.getWorldPosition(uArmPts.value[i])); }   // vr2
  if (window.__cam) { const v = new THREE.Vector3(uRing.value.x, shellNeck.value, uRing.value.z).project(window.__cam); uNeckS.value = Math.min(1, Math.max(0.05, (v.y + 1) / 2)); }   // v12b
  { const A = animator && animator.api, lv = A ? (A.level || 0) : 0, wk = A ? (A.walkW || 0) : 0;   // v11: aether reacts to speaking and walking (smoothed)
    uFX.value.x += (lv - uFX.value.x) * Math.min(1, dt * 3); uFX.value.y += (wk - uFX.value.y) * Math.min(1, dt * 3);
    if (links.floorRing) uRing.value.set(links.floorRing.position.x, 0, links.floorRing.position.z); }
  if (links.floorRing) {   // v12d: ring drift stops while walking; after she settles, the pattern crossfades (never slides) to recentre on her
    const P = links.floorRing.position, wph = animator && animator.api ? animator.api.walkPhase : 0, still = !wph && uFX.value.y < 0.02;
    FLO.ph.value += dt * 0.35 * Math.max(0, 1 - uFX.value.y * 4) * (still ? 1 : 0);
    FLO.idle = still ? FLO.idle + dt : 0;
    if (FLO.k.value === 0 && FLO.idle > 0.8 && Math.hypot(FLO.o.value.x - P.x, FLO.o.value.y - P.z) > 0.001) FLO.o2.value.set(P.x, P.z), FLO.k.value = 1e-6;
    if (FLO.k.value > 0) { FLO.k.value = Math.min(1, FLO.k.value + dt / 1.5); if (FLO.k.value >= 1) { FLO.o.value.copy(FLO.o2.value); FLO.k.value = 0; } } }
  if (FREEZE !== null) uTime.value = uFlow.value = FREEZE;
  galaxy.rotation.z = uTime.value * 0.03;
  safeRender('frame');
  ft.push(performance.now() - t0); if (ft.length > 120) ft.shift();
}
/* m1d: Babbage saw her go blank at a steady size with frames running. Log what Chromium thinks of her visibility: every change, */
/* every frame gap over 250 ms, and a 10 s heartbeat, so a blank shot can be matched to hidden/occluded in arelis.log. */
const visTag = () => 'state=' + document.visibilityState + ' hidden=' + document.hidden;
document.addEventListener('visibilitychange', () => console.info('[avatar] visibility ' + visTag()));
let lastFrameAt = 0, heartFrames = 0;
setInterval(() => { console.info('[avatar] heartbeat frames=' + heartFrames + ' drawn=' + FS.frames + ' calls/frame=' + (FS.frames ? (FS.calls / FS.frames).toFixed(1) : '-') + ' zero=' + FS.zero + ' errors=' + FS.errs + ' visibility=' + document.visibilityState + ' hidden=' + document.hidden); heartFrames = 0; FS.calls = FS.frames = FS.zero = FS.errs = 0; }, 10000);
renderer.setAnimationLoop(() => { const now = performance.now(); if (lastFrameAt && now - lastFrameAt > 250) console.info('[avatar] frame stall ms=' + Math.round(now - lastFrameAt) + ' visibility=' + document.visibilityState + ' hidden=' + document.hidden);
  lastFrameAt = now; heartFrames++; const dt = Math.min(clock.getDelta(), 0.1); if (window.__ready) frame(dt); });
