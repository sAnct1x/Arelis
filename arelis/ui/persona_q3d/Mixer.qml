import QtQuick
import QtQuick.Timeline
import "mixer.js" as Logic

// Mixer.qml: body clips for the Quick 3D avatar. Attach to the balsam model root (Ellah_anim) and call setState(name)
// with the anim-mixer.js state names (idle, listening, thinking, speaking, done; talking and rest are aliases).
// Qt Quick 3D Timelines cannot blend, so each frame the mixer samples the one or two weighted clips by setting each
// Timeline's currentFrame and reading the values back, then writes the blend itself.
// The Timelines write to proxy objects outside her scene, never to her bones. Every write to a bone of hers makes Qt
// recompute the scene transform of that bone and every bone below it at once and notify each of her 48 Skins, so
// sampling on the bones themselves (rest, then clip, then blend, then settle and upright) cost the GUI thread several
// passes over her whole skeleton per frame. Now each bone is written once per frame with its final value, and
// settle() and upright() work on the frame's pose in JS before it is written.
// Before each sample every proxy goes back to rest, so a track balsam dropped (the constant Thumb2/3 rotations)
// reads as rest instead of whatever the previous clip left. Head, neck, jaw, eye, tongue and teeth bones are never
// written (KEEP_BASE in anim-mixer.js): the face module drives them.
QtObject {
    id: mix
    property var model: null
    property bool running: true
    property int seed: 1234567
    readonly property string clip: _clip
    readonly property string mode: _mode
    readonly property real weight: _w   // weight of the incoming clip, 1 when no fade is running
    signal ticked(real dt)   // after each frame's clip pose is written: the face drives on top of it here
    property string _clip: ""
    property string _mode: "idle"
    property real _w: 1
    property var _logic: null
    property var _tl: ({})        // clip name -> Timeline
    property var _bones: []       // [{node, prop, rest, proxy}] union of every clip's tracks, minus KEEP_BASE
    property var _keep: []        // [{node, prop, rest, proxy}] bones a clip touches that the mixer must leave alone

    // The clips (Mixamo, retargeted onto her CC skeleton) carry her trunk ~6 deg further forward than her own rest
    // pose (hip to neck: +1 deg in v2_BreathingIdle against -5.4 at rest). Every frame the blended waist is turned
    // back about the world x axis by this much, so she stands as upright as her rest pose (POSES.md). The turn is
    // spread evenly over Waist, Spine01 and Spine02: all of it on the Waist alone folded her belly at that one joint
    // (Talking: ~16 deg there against ~5 on each spine bone above it).
    property real uprightDeg: 6.5
    // The clips swing her hips about the vertical, and some hold a turn for seconds (Talking sits ~17 deg toward
    // viewer's right), so her resting body angle drifted right of the camera. settle() takes the slow part of the
    // Hip's turn (a ~3 s average) off every frame and rests her restYawDeg toward viewer's left; quick sways stay.
    property real restYawDeg: -3
    property bool graceIdleEnabled: true
    property real _hipYaw: 0
    property int _hip: -1         // index in _bones of the Hip rotation
    property int _hipPos: -1      // index in _bones of the Hip position
    property real _idleAmt: 1.0   // smooth 0..1 weight for graceful idle posture
    property real _graceTime: 0   // continuous clock for organic finger/breath micro-motion
    property var _fingers: []     // [{idx, sign, baseDeg, ampDeg, phase}]
    property var _posture: []     // [{idx, rx, ry, rz}] figure-space feminine stance & arm/leg poise
    property var _lowerIdx: []    // lower-body bone indices planted to a fixed stance in idle (zero foot slide)
    property var _plantedLower: null
    readonly property var uprightBones: ["CC_Base_Waist", "CC_Base_Spine01", "CC_Base_Spine02"]
    property var _spine: []       // indices in _bones of the uprightBones rotations, base first
    property var _proxies: []
    property var _poseA: []
    property var _poseB: []
    property var _last: []
    property var _rotIdx: null    // Map: bone node -> index in _bones of its rotation
    property var _moved: null     // Set: nodes whose sceneRotation depends on the pose
    readonly property var keepBase: /^CC_Base_(NeckTwist0[12]|Head|FacialBone|JawRoot|.*Eye|Tongue.*|Teeth.*|UpperJaw)$/

    function setState(name) { if (_logic) _logic.setState(name); else _pending = name }
    function play(name) { if (_logic) _logic.play(name) }   // test hook: hold one clip
    property string _pending: ""

    function init() {
        var d = model.data, tl = {}, dur = {}, seen = {}, bones = [], keep = [], proxies = new Map(), held = []
        var proxyType = Qt.createComponent("MixerProxy.qml")   // no parent: nothing is added to this object
        for (var i = 0; i < d.length; i++) {
            var t = d[i]
            if (!t || !t.objectName || t.keyframeGroups === undefined) continue
            tl[t.objectName] = t
            dur[t.objectName] = (t.endFrame - t.startFrame) / 1000 / rate(t.objectName)
            t.animations[0].running = false
            for (var k = 0; k < t.keyframeGroups.length; k++) {
                var g = t.keyframeGroups[k], node = g.target, key = node.objectName + "." + g.property
                var proxy = proxies.get(node)
                if (!proxy) { proxy = proxyType.createObject(null); proxies.set(node, proxy); held.push(proxy) }
                // the group keeps the value its target holds when it is set as the one before the first keyframe,
                // so the proxy takes the bone's value first
                proxy[g.property] = copy(node[g.property])
                g.target = proxy
                if (seen[key]) continue
                seen[key] = true
                var b = { node: node, prop: g.property, rest: copy(node[g.property]), proxy: proxy }
                if (keepBase.test(node.objectName)) keep.push(b); else bones.push(b)
            }
        }
        // Ensure every finger bone is in _bones even if balsam dropped its constant track
        var fingerSpecs = [
            ["Index1", 12, 2.0, 0.0], ["Index2", 16, 2.5, 0.15], ["Index3", 10, 1.8, 0.25],
            ["Mid1",   17, 2.2, 0.35], ["Mid2",   22, 2.8, 0.50], ["Mid3",   14, 2.0, 0.60],
            ["Ring1",  22, 2.5, 0.70], ["Ring2",  28, 3.2, 0.85], ["Ring3",  17, 2.2, 0.95],
            ["Pinky1", 28, 2.8, 1.05], ["Pinky2", 34, 3.6, 1.20], ["Pinky3", 20, 2.4, 1.30],
            ["Thumb1",  7, 1.2, 0.20], ["Thumb2", 12, 1.8, 0.40], ["Thumb3", 14, 2.0, 0.55]
        ]
        function findNodeByName(n, name) {
            if (!n) return null
            if (n.objectName === name) return n
            var ch = n.children || []
            for (var c = 0; c < ch.length; c++) { var r = findNodeByName(ch[c], name); if (r) return r }
            return null
        }
        var fingers = []
        var sides = [["L", -1], ["R", 1]]
        for (var si = 0; si < sides.length; si++) {
            var side = sides[si][0], sign = sides[si][1]
            for (var fi = 0; fi < fingerSpecs.length; fi++) {
                var fs = fingerSpecs[fi]
                var bname = "CC_Base_" + side + "_" + fs[0]
                var idx = -1
                for (i = 0; i < bones.length; i++) {
                    if (bones[i].node.objectName === bname && bones[i].prop === "rotation") { idx = i; break }
                }
                if (idx < 0) {
                    var fnode = findNodeByName(model, bname)
                    if (fnode) {
                        var fp = proxies.get(fnode)
                        if (!fp) { fp = proxyType.createObject(null); proxies.set(fnode, fp); held.push(fp) }
                        fp.rotation = copy(fnode.rotation)
                        idx = bones.length
                        bones.push({ node: fnode, prop: "rotation", rest: copy(fnode.rotation), proxy: fp })
                    }
                }
                if (idx >= 0) {
                    fingers.push({ idx: idx, sign: sign, baseDeg: fs[1], ampDeg: fs[2], phase: fs[3] + (si ? 0.55 : 0) })
                }
            }
        }
        _fingers = fingers
        // Figure-space feminine stance & relaxed arm/leg poise (+X=left, +Y=up, +Z=forward)
        // Feet stay planted on the ground; arms hang naturally at her sides beside her hips.
        var posture = []
        var postureSpecs = [
            // Subtle narrower feminine stance (keep both feet planted squarely on the floor)
            ["CC_Base_R_Thigh",     0.0,  -1.5,   1.2],
            ["CC_Base_L_Thigh",     0.0,   1.8,  -1.2],
            // Softly relaxed shoulders; arms hang naturally at her sides (never pulled in front of hips)
            ["CC_Base_L_Clavicle",  0.0,   0.0,  -1.8],
            ["CC_Base_R_Clavicle",  0.0,   0.0,   1.8],
            ["CC_Base_L_Upperarm",  0.0,   0.0,   1.5],
            ["CC_Base_R_Upperarm",  0.0,   0.0,  -1.5],
            ["CC_Base_L_Forearm",   3.0,   0.0,   0.0],
            ["CC_Base_R_Forearm",   3.0,   0.0,   0.0],
            ["CC_Base_L_Hand",      0.0,   0.0,   0.0],
            ["CC_Base_R_Hand",      0.0,   0.0,   0.0]
        ]
        for (var pi = 0; pi < postureSpecs.length; pi++) {
            var ps = postureSpecs[pi]
            for (i = 0; i < bones.length; i++) {
                if (bones[i].node.objectName === ps[0] && bones[i].prop === "rotation") {
                    posture.push({ idx: i, rx: ps[1], ry: ps[2], rz: ps[3] }); break
                }
            }
        }
        _posture = posture
        var lowerNames = {
            "CC_Base_Hip": 1, "CC_Base_Pelvis": 1,
            "CC_Base_L_Thigh": 1, "CC_Base_R_Thigh": 1,
            "CC_Base_L_Calf": 1, "CC_Base_R_Calf": 1,
            "CC_Base_L_Foot": 1, "CC_Base_R_Foot": 1,
            "CC_Base_L_ToeBase": 1, "CC_Base_R_ToeBase": 1
        }
        var lowerIdx = []
        for (i = 0; i < bones.length; i++) {
            if (lowerNames[bones[i].node.objectName]) lowerIdx.push(i)
        }
        _lowerIdx = lowerIdx
        _plantedLower = null
        _tl = tl; _bones = bones; _keep = keep; _proxies = held   // held here so the JS heap keeps every proxy
        _poseA = new Array(bones.length)
        _poseB = new Array(bones.length)
        _last = new Array(bones.length)
        var rot = new Map()
        for (i = 0; i < bones.length; i++) if (bones[i].prop === "rotation") rot.set(bones[i].node, i)
        _rotIdx = rot
        var moved = new Set()
        for (i = 0; i < bones.length; i++) {
            var nd = bones[i].node
            for (var n = nd; n; n = n.parent) {
                if (rot.has(n)) { moved.add(nd); break }
            }
            for (var p = nd.parent; p; p = p.parent) {
                if (moved.has(p)) break
                for (var a = p; a; a = a.parent) {
                    if (rot.has(a)) { moved.add(p); break }
                }
            }
        }
        _moved = moved
        var spine = []
        for (var u = 0; u < uprightBones.length; u++)
            for (i = 0; i < bones.length; i++) if (bones[i].node.objectName === uprightBones[u] && bones[i].prop === "rotation") spine.push(i)
        _spine = spine
        for (i = 0; i < bones.length; i++) {
            if (bones[i].node.objectName === "CC_Base_Hip" && bones[i].prop === "rotation") _hip = i
            if (bones[i].node.objectName === "CC_Base_Hip" && bones[i].prop === "position") _hipPos = i
        }
        // dropped constant tracks: the bone still has to be reset, and it is not in any group of most clips, but it
        // is in Talking's, so the union above already holds it. Every Timeline stays enabled and idle; a sample is
        // a currentFrame write.
        for (var n in tl) tl[n].enabled = true
        _logic = Logic.create(dur, seed)
        if (_pending) _logic.setState(_pending)
        _mode = _logic.state().mode
    }

    function rate(name) { return Logic.RATE[name] || 1 }

    function sample(name, t, out) {   // the clip's pose at t, from the proxies (her bones are not touched)
        for (var i = 0; i < _bones.length; i++) _bones[i].proxy[_bones[i].prop] = _bones[i].rest
        var tl = _tl[name], f = tl.startFrame + t * rate(name) * 1000
        if (tl.currentFrame === f) tl.currentFrame = f + 0.001   // a write only evaluates on change
        tl.currentFrame = f
        if (!out) out = new Array(_bones.length)
        for (i = 0; i < _bones.length; i++) out[i] = copy(_bones[i].proxy[_bones[i].prop])
        return out
    }

    function sameVal(a, b) {
        if (a.scalar !== undefined) {
            return Math.abs(a.scalar - b.scalar) <= 1e-6 && Math.abs(a.x - b.x) <= 1e-6
                && Math.abs(a.y - b.y) <= 1e-6 && Math.abs(a.z - b.z) <= 1e-6
        }
        return Math.abs(a.x - b.x) <= 1e-6 && Math.abs(a.y - b.y) <= 1e-6 && Math.abs(a.z - b.z) <= 1e-6
    }

    // A node's scene rotation with this frame's pose (not yet written): its parent's times its local rotation,
    // from the nearest node whose scene rotation the pose does not move (read from Qt) on down.
    function sceneRot(node, pose) {
        if (!node) return Qt.quaternion(1, 0, 0, 0)
        if (!_moved || !_moved.has(node)) { var s = node.sceneRotation; return Qt.quaternion(s.scalar, s.x, s.y, s.z) }
        var i = _rotIdx.get(node)
        return sceneRot(node.parent, pose).times(i === undefined ? node.rotation : pose[i])
    }

    // Qt 6 hands value types to JS as live references that re-read the property, so a sample has to be copied out
    // before the next clip is sampled over the same proxies.
    function copy(v) {
        return v.scalar !== undefined ? Qt.quaternion(v.scalar, v.x, v.y, v.z) : Qt.vector3d(v.x, v.y, v.z)
    }

    function mixValue(a, b, w) {   // a at 1 - w, b at w
        if (a.scalar !== undefined) {   // quaternion: nlerp on the short arc
            var sg = (a.scalar * b.scalar + a.x * b.x + a.y * b.y + a.z * b.z) < 0 ? -1 : 1, u = 1 - w, v = w * sg
            return Qt.quaternion(u * a.scalar + v * b.scalar, u * a.x + v * b.x, u * a.y + v * b.y, u * a.z + v * b.z).normalized()
        }
        return Qt.vector3d(a.x + (b.x - a.x) * w, a.y + (b.y - a.y) * w, a.z + (b.z - a.z) * w)
    }

    function upright(pose) {   // each spine bone: local = parent^-1 * F Rx(-uprightDeg / n) F^-1 * parent * local, base first
        if (!_spine.length || !uprightDeg) return
        // Lean about her own side-to-side axis (F = her figure turn): Avatar.qml yaws the whole figure to face the
        // camera, and a lean about world x would then roll her sideways.
        var a = -uprightDeg / _spine.length * Math.PI / 360
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0), fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        var rx = fq.times(Qt.quaternion(Math.cos(a), Math.sin(a), 0, 0)).times(fq.inverted())
        for (var i = 0; i < _spine.length; i++) {
            var k = _spine[i], pq = sceneRot(_bones[k].node.parent, pose)
            pose[k] = pq.inverted().times(rx).times(pq).times(pose[k])
        }
    }

    function settle(dt, pose) {   // hip local = parent^-1 * F Ry(restYawDeg - yaw) F^-1 * parent * hip
        if (_hip < 0) return
        var hip = _bones[_hip].node
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0), fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        var hq = fq.inverted().times(sceneRot(hip, pose))
        var z = hq.times(Qt.quaternion(0, 0, 0, 1)).times(hq.conjugated())   // her forward, in her own frame
        var yaw = Math.atan2(z.x, z.z) * 180 / Math.PI
        _hipYaw += (yaw - _hipYaw) * Math.min(1, dt / 3)
        // In idle, lock Hip yaw firmly to restYawDeg so her whole body & feet never twist like a turntable;
        // during speaking, only remove the 3 s drift so expressive torso turns stay natural.
        var mode = _logic ? _logic.state().mode : "idle"
        var refYaw = (graceIdleEnabled && (mode === "idle" || mode === "done")) ? yaw : _hipYaw
        var a = (restYawDeg - refYaw) * Math.PI / 360, pq = sceneRot(hip.parent, pose)
        var ry = fq.times(Qt.quaternion(Math.cos(a), 0, Math.sin(a), 0)).times(fq.inverted())
        pose[_hip] = pq.inverted().times(ry).times(pq).times(pose[_hip])
    }

    function _applyFigRot(pose, idx, fq, rxDeg, ryDeg, rzDeg) {
        var ax = rxDeg * Math.PI / 360, ay = ryDeg * Math.PI / 360, az = rzDeg * Math.PI / 360
        var qx = Qt.quaternion(Math.cos(ax), Math.sin(ax), 0, 0)
        var qy = Qt.quaternion(Math.cos(ay), 0, Math.sin(ay), 0)
        var qz = Qt.quaternion(Math.cos(az), 0, 0, Math.sin(az))
        var qf = fq.times(qy.times(qz.times(qx))).times(fq.inverted())
        var pq = sceneRot(_bones[idx].node.parent, pose)
        pose[idx] = pq.inverted().times(qf).times(pq).times(pose[idx]).normalized()
    }

    function graceIdle(dt, pose) {
        if (!graceIdleEnabled) return
        _graceTime += dt
        var mode = _logic ? _logic.state().mode : "idle"
        var wantIdle = (mode === "idle" || mode === "done") ? 1.0 : (mode === "speaking" ? 0.15 : 0.55)
        _idleAmt += (wantIdle - _idleAmt) * Math.min(1, dt * 2.2)
        // Smooth cubic Hermite ease so state transitions feel weightless and fluid
        var w = _idleAmt * _idleAmt * (3.0 - 2.0 * _idleAmt)

        // 1. Plant the entire lower body (Hip, Pelvis, Thighs, Calves, Feet) to a single fixed
        // frame in idle so her feet stay 100% glued to the floor (zero foot sliding/skating),
        // while her upper body (waist, spine, shoulders, arms, hands, fingers, head) breathes freely.
        if (_lowerIdx.length > 0 && w > 0.01) {
            if (!_plantedLower) {
                var snap = new Array(_lowerIdx.length)
                for (var li = 0; li < _lowerIdx.length; li++) snap[li] = copy(pose[_lowerIdx[li]])
                _plantedLower = snap
            }
            for (var lj = 0; lj < _lowerIdx.length; lj++) {
                var bi = _lowerIdx[lj]
                pose[bi] = (w >= 0.99) ? copy(_plantedLower[lj]) : mixValue(pose[bi], _plantedLower[lj], w)
            }
        }

        // 2. Grounded feminine poise: keep Hip yaw owned by settle() (restYawDeg),
        // and apply only a gentle lateral S-curve in Waist -> Spine02 without adding
        // extra backward X-pitch on top of upright().
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0)
        var fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        if (_hip >= 0 && _spine.length >= 2 && w > 0.01) {
            _applyFigRot(pose, _spine[0], fq, 0.0, -0.4 * w, 0.8 * w)
            for (var si = 1; si < _spine.length; si++) {
                _applyFigRot(
                    pose,
                    _spine[si],
                    fq,
                    0.0,
                    -0.4 * w / (_spine.length - 1),
                    -0.8 * w / (_spine.length - 1)
                )
            }
        }

        // 3. Feminine legs (narrower contrapposto stance, soft knee) & relaxed shoulders/arms/wrists
        //    plus a slow, natural 0.22 Hz breathing lift on the clavicles/arms
        if (w > 0.01) {
            var breath = Math.sin(_graceTime * 1.38) * 0.5 + 0.5
            for (var pi = 0; pi < _posture.length; pi++) {
                var po = _posture[pi]
                var bLift = 0.0
                var bname = _bones[po.idx].node.objectName
                if (bname === "CC_Base_L_Clavicle") bLift = 0.95 * breath
                else if (bname === "CC_Base_R_Clavicle") bLift = -0.95 * breath
                else if (bname === "CC_Base_L_Upperarm") bLift = -0.55 * breath
                else if (bname === "CC_Base_R_Upperarm") bLift = 0.55 * breath
                _applyFigRot(pose, po.idx, fq, po.rx * w, po.ry * w, (po.rz + bLift) * w)
            }
        }

        // 4. Natural anatomical finger cascade curl + slow organic breathing micro-motion
        // Active in all states (100% in idle, 55% in speaking so hands never revert to stiff paddles)
        var handW = 0.55 + 0.45 * w
        for (var fi = 0; fi < _fingers.length; fi++) {
            var fn = _fingers[fi]
            var wave = Math.sin(_graceTime * 0.72 + fn.phase) * 0.65 + Math.sin(_graceTime * 0.41 + fn.phase * 1.4) * 0.35
            var deg = fn.sign * (fn.baseDeg + fn.ampDeg * wave) * handW
            var fa = deg * Math.PI / 360
            var qf = Qt.quaternion(Math.cos(fa), 0, 0, Math.sin(fa))
            pose[fn.idx] = pose[fn.idx].times(qf).normalized()
        }
    }

    function tick(dt) {
        if (!_logic) return
        var bl = _logic.step(dt)
        if (bl) {
            var pose = sample(bl.cur.name, bl.cur.t, _poseA)
            if (bl.prev) {
                var prev = sample(bl.prev.name, bl.prev.t, _poseB)
                for (var i = 0; i < _bones.length; i++) pose[i] = mixValue(prev[i], pose[i], bl.w)
            }
            _clip = bl.cur.name; _w = bl.w
            settle(dt, pose)
            graceIdle(dt, pose)
            upright(pose)
            for (i = 0; i < _bones.length; i++) {
                if (!_last[i] || !sameVal(_last[i], pose[i])) {
                    _bones[i].node[_bones[i].prop] = pose[i]   // each changed bone once, final
                    _last[i] = pose[i]
                }
            }
        }
        _mode = _logic.state().mode
    }

    property FrameAnimation _frames: FrameAnimation {
        running: mix.running && mix.model !== null
        onTriggered: { if (!mix._logic) mix.init(); var dt = Math.min(frameTime, 0.1); mix.tick(dt); mix.ticked(dt) }
    }
}
