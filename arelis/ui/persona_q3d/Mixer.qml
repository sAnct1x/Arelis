import QtQuick
import QtQuick.Timeline
import "mixer.js" as Logic
import "hand_choreo.js" as HandChoreo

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
    readonly property bool dancing: _dancing
    readonly property bool hasOneshot: _oneshot !== ""
    signal ticked(real dt)   // after each frame's clip pose is written: the face drives on top of it here
    property string _clip: ""
    property string _prevClip: ""
    property real _blendW: 1.0
    property string _mode: "idle"
    property string _oneshot: ""
    property bool _dancing: false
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
    property real walkRateScale: 1.0
    readonly property var headClipWeights: ({
        mx_NeckStretching: 0.90, mx_QuickFormalBow: 0.85,
        mx_ShakingHeadNo: 0.90, mx_ThoughtfulHeadShake: 0.85,
        mx_LookAround: 0.85, mx_Laughing: 0.70,
        mx_BellyDance: 0.55, mx_SalsaDancing: 0.45, mx_SalsaDancing2: 0.45
    })
    property real clipHeadWeight: 0.0
    property quaternion clipNeckRot: Qt.quaternion(1, 0, 0, 0)
    property quaternion clipHeadRot: Qt.quaternion(1, 0, 0, 0)
    property bool hasClipHead: false
    property real _headingOffDeg: 0.0
    property int _lastTransId: -1
    property real _lastOutYaw: 0.0
    property bool _hasLastOutYaw: false
    property int _keepNeck: -1
    property int _keepHead: -1
    property var _headA: ({ neck: null, head: null })
    property var _headB: ({ neck: null, head: null })
    property bool graceIdleEnabled: true
    property real _hipYaw: 0
    property int _hip: -1         // index in _bones of the Hip rotation
    property int _hipPos: -1      // index in _bones of the Hip position
    property real _idleAmt: 1.0   // smooth 0..1 weight for graceful idle posture
    property real _mxDampAmt: 1.0 // 0 during mx_* / walking / dancing / oneshot so mocap runs clean
    property real _settleAmt: 1.0 // 0 during walking / dancing / oneshot so spins and turns stay true
    property real _graceTime: 0   // continuous clock for organic finger/breath micro-motion
    property real _choreoW: 0.0   // smoothed 0..1 active reach choreography weight
    property string reachStyle: "none"
    property real reachWeight: 0.0
    property real reachTargetX: 0.35
    property real reachTargetY: 0.50
    property real reachProgress: 0.0
    property var _armIdx: ({})    // boneName -> index in _bones for procedural arm reach
    property var _fingers: []     // [{idx, side, part, sign, baseDeg, ampDeg, phase}]
    property var _posture: []     // [{idx, rx, ry, rz}] figure-space relaxed shoulder/arm poise
    readonly property var uprightBones: ["CC_Base_Waist", "CC_Base_Spine01", "CC_Base_Spine02"]
    readonly property var lowerBodyBones: [
        "CC_Base_Pelvis",
        "CC_Base_L_Thigh", "CC_Base_R_Thigh",
        "CC_Base_L_Calf",  "CC_Base_R_Calf",
        "CC_Base_L_Foot",  "CC_Base_R_Foot",
        "CC_Base_L_ToeBase", "CC_Base_R_ToeBase"
    ]
    property var _spine: []       // indices in _bones of the uprightBones rotations, base first
    property var _lowerBody: []   // indices in _bones of lower-body rotations, damped in lockstep with _hip
    property var _proxies: []
    property var _poseA: []
    property var _poseB: []
    property var _last: []
    property var _rotIdx: null    // Map: bone node -> index in _bones of its rotation
    property var _moved: null     // Set: nodes whose sceneRotation depends on the pose
    readonly property var keepBase: /^CC_Base_(NeckTwist0[12]|Head|FacialBone|JawRoot|.*Eye|Tongue.*|Teeth.*|UpperJaw)$/

    function setState(name) {
        if (_logic) {
            _logic.setState(name)
            var st = _logic.state()
            _mode = st.mode; _dancing = !!st.dancing; _oneshot = st.oneshot || ""
        } else _pending = name
    }
    function play(name) { if (_logic) _logic.play(name) }   // test hook: hold one clip
    function triggerGesture(name) {
        if (_logic && _logic.triggerGesture && _logic.triggerGesture(name)) {
            var st = _logic.state()
            _oneshot = st.oneshot || ""; _mode = st.mode; _dancing = !!st.dancing
        }
    }
    function playChain(names) {
        if (_logic && _logic.playChain && _logic.playChain(names)) {
            var st = _logic.state()
            _oneshot = st.oneshot || ""; _mode = st.mode; _dancing = !!st.dancing
        }
    }
    function setDancing(on, style) {
        if (_logic && _logic.setDance) {
            _logic.setDance(!!on, style || "")
            var st = _logic.state()
            _dancing = !!st.dancing; _mode = st.mode; _oneshot = st.oneshot || ""
        }
    }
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
                    fingers.push({ idx: idx, side: side, part: fs[0], sign: sign, baseDeg: fs[1], ampDeg: fs[2], phase: fs[3] + (si ? 0.55 : 0) })
                }
            }
        }
        _fingers = fingers
        var armNames = [
            "CC_Base_Spine01", "CC_Base_Spine02",
            "CC_Base_L_Clavicle", "CC_Base_L_Upperarm", "CC_Base_L_Forearm", "CC_Base_L_Hand",
            "CC_Base_R_Clavicle", "CC_Base_R_Upperarm", "CC_Base_R_Forearm", "CC_Base_R_Hand"
        ]
        var armMap = {}
        for (var ai = 0; ai < armNames.length; ai++) {
            for (i = 0; i < bones.length; i++) {
                if (bones[i].node.objectName === armNames[ai] && bones[i].prop === "rotation") {
                    armMap[armNames[ai]] = i; break
                }
            }
        }
        _armIdx = armMap
        // Figure-space relaxed shoulder & arm poise (+X=left, +Y=up, +Z=forward); legs stay clip-driven
        var posture = []
        var postureSpecs = [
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
        _tl = tl; _bones = bones; _keep = keep; _proxies = held   // held here so the JS heap keeps every proxy
        _keepNeck = -1; _keepHead = -1
        for (i = 0; i < keep.length; i++) {
            if (keep[i].node.objectName === "CC_Base_NeckTwist01" && keep[i].prop === "rotation") _keepNeck = i
            else if (keep[i].node.objectName === "CC_Base_Head" && keep[i].prop === "rotation") _keepHead = i
        }
        hasClipHead = (_keepNeck >= 0 && _keepHead >= 0)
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
        var lower = []
        for (var lb = 0; lb < lowerBodyBones.length; lb++) {
            for (i = 0; i < bones.length; i++) {
                if (bones[i].node.objectName === lowerBodyBones[lb] && bones[i].prop === "rotation") {
                    lower.push(i); break
                }
            }
        }
        _lowerBody = lower
        // dropped constant tracks: the bone still has to be reset, and it is not in any group of most clips, but it
        // is in Talking's, so the union above already holds it. Every Timeline stays enabled and idle; a sample is
        // a currentFrame write.
        for (var n in tl) tl[n].enabled = true
        _logic = Logic.create(dur, seed)
        if (_pending) _logic.setState(_pending)
        _mode = _logic.state().mode
    }

    function rate(name) {
        var base = Logic.RATE[name] || 1
        return name === "mx_FemaleWalk" ? base * walkRateScale : base
    }

    function sample(name, t, out, headOut) {   // the clip's pose at t, from the proxies (her bones are not touched)
        for (var i = 0; i < _bones.length; i++) _bones[i].proxy[_bones[i].prop] = _bones[i].rest
        if (_keepNeck >= 0) _keep[_keepNeck].proxy[_keep[_keepNeck].prop] = _keep[_keepNeck].rest
        if (_keepHead >= 0) _keep[_keepHead].proxy[_keep[_keepHead].prop] = _keep[_keepHead].rest
        var tl = _tl[name], f = tl.startFrame + t * rate(name) * 1000
        if (tl.currentFrame === f) tl.currentFrame = f + 0.001   // a write only evaluates on change
        tl.currentFrame = f
        if (!out) out = new Array(_bones.length)
        for (i = 0; i < _bones.length; i++) out[i] = copy(_bones[i].proxy[_bones[i].prop])
        if (headOut) {
            headOut.neck = _keepNeck >= 0 ? copy(_keep[_keepNeck].proxy[_keep[_keepNeck].prop]) : null
            headOut.head = _keepHead >= 0 ? copy(_keep[_keepHead].proxy[_keep[_keepHead].prop]) : null
        }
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
        var scale = (_mode === "dancing") ? 0.35 : 1.0
        var a = -uprightDeg * scale / _spine.length * Math.PI / 360
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0), fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        var rx = fq.times(Qt.quaternion(Math.cos(a), Math.sin(a), 0, 0)).times(fq.inverted())
        for (var i = 0; i < _spine.length; i++) {
            var k = _spine[i], pq = sceneRot(_bones[k].node.parent, pose)
            pose[k] = pq.inverted().times(rx).times(pq).times(pose[k])
        }
    }

    function settle(dt, pose) {   // hip local = parent^-1 * F Ry(restYawDeg - yaw) F^-1 * parent * hip
        if (_hip < 0 || _settleAmt <= 0.001) return
        var hip = _bones[_hip].node
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0), fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        var hq = fq.inverted().times(sceneRot(hip, pose))
        var z = hq.times(Qt.quaternion(0, 0, 0, 1)).times(hq.conjugated())   // her forward, in her own frame
        var yaw = Math.atan2(z.x, z.z) * 180 / Math.PI
        _hipYaw += (yaw - _hipYaw) * Math.min(1, dt / 3)
        // Remove the slow ~3 s drift toward viewer's right while preserving organic hip/weight-shift sways.
        var a = _settleAmt * (restYawDeg - _hipYaw) * Math.PI / 360, pq = sceneRot(hip.parent, pose)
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
        var st = _logic ? _logic.state() : null
        var mode = st ? st.mode : "idle"
        var hasShot = st ? !!(st.oneshot) : false
        var clipName = _clip || (st ? st.clip : "")
        var isFreeAction = (mode === "walking" || mode === "dancing" || hasShot)
        var curIsMx = clipName.indexOf("mx_") === 0 ? 1.0 : 0.0
        var prevIsMx = _prevClip.indexOf("mx_") === 0 ? 1.0 : 0.0
        var mxBlend = _prevClip ? (prevIsMx * (1.0 - _blendW) + curIsMx * _blendW) : curIsMx
        var mxWeight = isFreeAction ? 1.0 : mxBlend
        _mxDampAmt += ((1.0 - mxWeight) - _mxDampAmt) * Math.min(1, dt * 4.5)
        _settleAmt += ((isFreeAction ? 0.0 : 1.0) - _settleAmt) * Math.min(1, dt * 3.8)
        var wantIdle = isFreeAction ? 0.0 : ((mode === "idle" || mode === "done") ? 0.80 : (mode === "speaking" ? 0.0 : 0.30))
        _idleAmt += (wantIdle - _idleAmt) * Math.min(1, dt * 2.2)
        // Smooth cubic Hermite ease so state transitions feel weightless and fluid
        var w = _idleAmt * _idleAmt * (3.0 - 2.0 * _idleAmt) * _mxDampAmt

        // 0. Calm legacy idle hip rocking across the entire lower-body chain in lockstep
        //    so hips and legs scale sway together (disabled smoothly on mx_* mocap clips)
        if (w > 0.01) {
            var shiftPulse = Math.pow(Math.max(0.0, Math.sin(_graceTime * 0.13)), 6.0)
            var hipDamp = (0.36 - 0.14 * shiftPulse) * w
            if (_hip >= 0 && _bones[_hip] && _bones[_hip].rest) {
                pose[_hip] = mixValue(pose[_hip], _bones[_hip].rest, hipDamp)
            }
            if (_hipPos >= 0 && _bones[_hipPos] && _bones[_hipPos].rest) {
                pose[_hipPos] = mixValue(pose[_hipPos], _bones[_hipPos].rest, hipDamp)
            }
            for (var li = 0; li < _lowerBody.length; li++) {
                var lidx = _lowerBody[li]
                if (_bones[lidx] && _bones[lidx].rest) {
                    pose[lidx] = mixValue(pose[lidx], _bones[lidx].rest, hipDamp)
                }
            }
            if (_spine.length > 0 && _bones[_spine[0]] && _bones[_spine[0]].rest) {
                pose[_spine[0]] = mixValue(pose[_spine[0]], _bones[_spine[0]].rest, 0.20 * w)
            }
        }

        // 1. Relaxed shoulder/arm poise + slow 0.22 Hz breathing lift on clavicles/arms (lower body moves freely)
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0)
        var fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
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

        // 2. Natural anatomical finger cascade curl + slow organic breathing micro-motion
        // Attenuate on active choreographed hand(s) so E.T. point & open-palm poses stay crisp.
        var handW = 0.15 * mxWeight + (0.55 + 0.45 * w) * (1.0 - mxWeight)
        for (var fi = 0; fi < _fingers.length; fi++) {
            var fn = _fingers[fi]
            var activeMask = HandChoreo.hasHand(reachStyle, fn.side) ? Math.max(0.0, 1.0 - _choreoW) : 1.0
            if (activeMask <= 0.01) continue
            var wave = Math.sin(_graceTime * 0.72 + fn.phase) * 0.65 + Math.sin(_graceTime * 0.41 + fn.phase * 1.4) * 0.35
            var deg = fn.sign * (fn.baseDeg + fn.ampDeg * wave) * handW * activeMask
            var fa = deg * Math.PI / 360
            var qf = Qt.quaternion(Math.cos(fa), 0, 0, Math.sin(fa))
            pose[fn.idx] = pose[fn.idx].times(qf).normalized()
        }
    }

    function applyReachChoreo(dt, pose) {
        var want = (reachStyle && reachStyle !== "none") ? Math.max(0.0, Math.min(1.0, reachWeight)) : 0.0
        _choreoW += (want - _choreoW) * Math.min(1.0, dt * 8.5)
        if (_choreoW <= 0.002 || !reachStyle || reachStyle === "none") return

        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0)
        var fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        var offs = HandChoreo.armOffsets(reachStyle, reachTargetX, reachTargetY, 1.0)
        for (var bname in offs) {
            var idx = _armIdx[bname]
            if (idx === undefined || !_bones[idx]) continue
            var spec = offs[bname]
            var mixR = Math.max(0.0, Math.min(1.0, (spec.restMix || 0.0) * _choreoW))
            if (mixR > 0.001 && _bones[idx].rest) {
                pose[idx] = mixValue(pose[idx], _bones[idx].rest, mixR)
            }
            _applyFigRot(pose, idx, fq, spec.rx * _choreoW, spec.ry * _choreoW, spec.rz * _choreoW)
        }

        for (var fi = 0; fi < _fingers.length; fi++) {
            var fn = _fingers[fi]
            var deg = HandChoreo.fingerTargetDeg(reachStyle, fn.side, fn.part, reachProgress)
            if (deg === null || deg === undefined || !_bones[fn.idx] || !_bones[fn.idx].rest) continue
            var fa = (fn.sign * deg) * Math.PI / 360
            var qf = Qt.quaternion(Math.cos(fa), 0, 0, Math.sin(fa))
            var targetQ = _bones[fn.idx].rest.times(qf).normalized()
            pose[fn.idx] = mixValue(pose[fn.idx], targetQ, _choreoW)
        }
    }

    function hipYawInFig(pose) {
        if (_hip < 0) return 0
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0)
        var fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        var hq = fq.inverted().times(sceneRot(_bones[_hip].node, pose))
        var z = hq.times(Qt.quaternion(0, 0, 0, 1)).times(hq.conjugated())
        return Math.atan2(z.x, z.z) * 180 / Math.PI
    }
    function wrap180(d) { return ((d + 540) % 360) - 180 }
    function applyHeadingYaw(pose, deg) {
        if (_hip < 0 || Math.abs(deg) <= 0.05) return
        var hip = _bones[_hip].node
        var f = model && model.sceneRotation ? model.sceneRotation : Qt.quaternion(1, 0, 0, 0)
        var fq = Qt.quaternion(f.scalar, f.x, f.y, f.z)
        var a = deg * Math.PI / 360
        var ry = fq.times(Qt.quaternion(Math.cos(a), 0, Math.sin(a), 0)).times(fq.inverted())
        var pq = sceneRot(hip.parent, pose)
        pose[_hip] = pq.inverted().times(ry).times(pq).times(pose[_hip]).normalized()
    }

    function tick(dt) {
        if (!_logic) return
        var bl = _logic.step(dt)
        if (bl) {
            var pose = sample(bl.cur.name, bl.cur.t, _poseA, _headA)
            if (bl.prev) {
                var prev = sample(bl.prev.name, bl.prev.t, _poseB, _headB)
                for (var i = 0; i < _bones.length; i++) pose[i] = mixValue(prev[i], pose[i], bl.w)
                if (_headA.neck && _headB.neck) clipNeckRot = mixValue(_headB.neck, _headA.neck, bl.w)
                if (_headA.head && _headB.head) clipHeadRot = mixValue(_headB.head, _headA.head, bl.w)
            } else {
                if (_headA.neck) clipNeckRot = _headA.neck
                if (_headA.head) clipHeadRot = _headA.head
            }
            if (graceIdleEnabled && _hip >= 0 && bl.transitionId !== _lastTransId) {
                _lastTransId = bl.transitionId
                if (_hasLastOutYaw && _mode !== "walking" && (_mode === "dancing" || _oneshot !== "" || bl.cur.name.indexOf("mx_") === 0)) {
                    var inYaw = hipYawInFig(pose)
                    var dYaw = wrap180(_lastOutYaw - inYaw)
                    _headingOffDeg = Math.abs(dYaw) > 3.0 ? Math.max(-45.0, Math.min(45.0, dYaw)) : 0.0
                } else if (_mode === "walking") {
                    _headingOffDeg = 0.0
                }
            }
            _clip = bl.cur.name; _prevClip = bl.prev ? bl.prev.name : ""; _blendW = bl.w; _w = bl.w
            var wantHeadW = headClipWeights[_clip] || 0.0
            clipHeadWeight += (wantHeadW - clipHeadWeight) * (1 - Math.exp(-dt / 0.30))
            if (clipHeadWeight < 0.002 && wantHeadW === 0.0) clipHeadWeight = 0.0
            graceIdle(dt, pose)
            applyReachChoreo(dt, pose)
            if (graceIdleEnabled) {
                var headDecay = _mode === "walking" ? 0.30 : 2.2
                _headingOffDeg *= Math.exp(-dt / headDecay)
                if (Math.abs(_headingOffDeg) <= 0.05) _headingOffDeg = 0.0
                else applyHeadingYaw(pose, _headingOffDeg)
            }
            settle(dt, pose)
            upright(pose)
            if (graceIdleEnabled && _hip >= 0) {
                _lastOutYaw = hipYawInFig(pose)
                _hasLastOutYaw = true
            }
            for (i = 0; i < _bones.length; i++) {
                if (!_last[i] || !sameVal(_last[i], pose[i])) {
                    _bones[i].node[_bones[i].prop] = pose[i]   // each changed bone once, final
                    _last[i] = pose[i]
                }
            }
        }
        var st = _logic.state()
        _mode = st.mode
        _oneshot = st.oneshot || ""
        _dancing = !!st.dancing
    }

    property FrameAnimation _frames: FrameAnimation {
        running: mix.running && mix.model !== null
        onTriggered: { if (!mix._logic) mix.init(); var dt = Math.min(frameTime, 0.1); mix.tick(dt); mix.ticked(dt) }
    }
}
