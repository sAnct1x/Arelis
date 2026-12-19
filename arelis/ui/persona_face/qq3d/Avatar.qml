// Her Quick 3D scene: the entry point the host (qq3d_avatar.py) loads.
//
// Contract for the scene tracks (A look, B face, C mixer). The host only
// writes the properties below and calls refit(); it reads sceneStatus and
// sceneError. Plug in by editing this file's marked slots, never the host:
//   avatarState  idle | listening | thinking | speaking | done
//   speaking     true while she talks (lip-sync on)
//   level        0..1 voice level for the mouth
//   tint         hue turn in degrees for the room (0 keeps her violet)
//   accent, bg, text   the room's theme colours
//   backdrop     clear colour under her (transparent unless the opaque arm)
//   modelSource  her converted model (balsam Ellah_anim.qml) in the user data folder
//   figure       the loaded model node (null until loaded), for B to drive
//   clip         the body clip the mixer is playing (read only)
import QtQuick
import QtQuick3D
import "../../persona_q3d"
import "../../persona_q3d/face.js" as Face

Item {
    id: root
    property string avatarState: "idle"
    property bool speaking: false
    property real level: 0
    property real tint: 0
    property color accent: "#8f7cff"
    property color bg: "#14101c"
    property color text: "#e6e0f5"
    property color backdrop: "transparent"
    property real figureX: 0.5   // where her centre stands across the view, 0..1 (Filament: right of centre)
    // Her height as a share of head to toe (persona_stage.FIGURE_SCALE; Filament 0.85, else 1).
    // The camera backs off by 1 / figureScale and stays lifted to her soles, so they stay planted.
    property real figureScale: 1
    property real bodySkinOpacity: 0.50
    property string mood: "calm"
    property string gazeTarget: "user"
    property real veilEnergyBoost: 0.0
    Behavior on veilEnergyBoost { NumberAnimation { duration: 700; easing.type: Easing.InOutSine } }
    // Sanctuary locomotion, dance & dynamic motion energy (Mixamo mocap clips).
    property real walkWorldX: 0.0
    property real homeWorldX: 0.0
    property real walkYawDeg: 0.0
    property string walkPhase: "idle"   // idle | walk_to | aim | act | walk_back
    property real motionVelX: 0.0
    property real motionSpeed: 0.0
    property real motionEnergy: 0.0
    property real _prevWalkWorldX: 0.0
    property real _walkGoalX: 0.0
    property real _walkSpeed: 0.0
    property real _aimElapsed: 0.0
    property real _aimStartReachW: 0.0
    property bool _walkSummon: false
    property bool _reachMode: false
    property string _actTag: ""
    property string _actGesture: ""
    property real _actElapsed: 0.0
    property real _actApexS: 0.62
    property real _actTotalS: 1.35
    property bool _actFired: false
    property bool _actGestureStarted: false
    property real _actFaceYaw: 0.0
    property real _reachTargetFx: 0.35
    property real _reachTargetFy: 0.50
    property string nextReachStyle: ""
    property string reachStyle: "et_point"
    property real reachProgress: 0.0
    property real lookYaw: 0.0
    property real lookPitch: 0.0
    property real lookWeight: 0.0
    readonly property bool dancing: mixer.dancing
    readonly property bool walking: walkPhase !== "idle"
    signal actionReached(string tag)
    property url modelSource
    readonly property alias figure: loader.item
    // The camera slides sideways, so she keeps her full height and only moves across the view.
    // Her soles in world metres, about 1 cm under the lowest pixel (box, v14k camera: -0.09).
    readonly property real soleY: -0.10
    // Her width over her height in frame, arms and idle sway in, with margin (box: 0.22 measured).
    // Views narrower than this pull the camera back so she fits head to toe, scaled down.
    readonly property real figureAspect: 0.25
    readonly property real fitScale: view.height > 0 && view.width > 0
        ? Math.max(1, figureAspect * view.height / view.width) : 1
    readonly property real camShift: -(2 * figureX - 1) * Math.tan(15 * Math.PI / 180) * 3.95 * fitScale / figureScale * view.width / Math.max(1, view.height)
    readonly property real worldWidth: 2.0 * Math.tan(15 * Math.PI / 180) * cam.camZ * view.width / Math.max(1, view.height)
    property string sceneStatus: "loading"   // loading | ready | error
    property string sceneError: ""
    readonly property string clip: mixer.clip
    // Body clips in the loaded model (balsam Timelines); 0 means the clips did not come through.
    property int clipCount: 0
    // False until the mixer has written her first clip pose: a loaded model shows its bind pose
    // (the T-pose) until then, and on a cold start that frame stays up through the pipeline
    // compile stall. She is hidden, and the host is not told she is ready, until she is posed.
    property bool posed: false
    property var face: null   // Track B (persona_q3d/face.js), created once the model has loaded
    // Her chest (CC_Base_Spine02) and live hands/fingertip in this item's px; (-1, -1) until then.
    // The Filament chat strand & Living Branch connect here, so they follow her animation.
    property point chest: Qt.point(-1, -1)
    property point rightHand: Qt.point(-1, -1)
    property point leftHand: Qt.point(-1, -1)
    property point reachAnchor: Qt.point(-1, -1)
    property var chestBone: null
    property var rIndexTipBone: null
    property var rIndex2Bone: null
    property var rThumb2Bone: null
    property var rMid1Bone: null
    property var rHandBone: null
    property var lMid1Bone: null
    property var lHandBone: null
    // Her skeleton in this item's px, every frame she is posed ([x0, y0, x1, y1, ...] in
    // jointNames' order; [] until then). The rolling smoke (aether_fluid.py) builds her
    // silhouette from it, so it stays fixed to her whatever she is animating.
    readonly property var jointNames: [
        "CC_Base_Head", "CC_Base_NeckTwist01", "CC_Base_Spine02", "CC_Base_Waist", "CC_Base_Pelvis",
        "CC_Base_L_Thigh", "CC_Base_L_Calf", "CC_Base_L_Foot",
        "CC_Base_R_Thigh", "CC_Base_R_Calf", "CC_Base_R_Foot",
        "CC_Base_L_Upperarm", "CC_Base_L_Forearm", "CC_Base_L_Hand",
        "CC_Base_R_Upperarm", "CC_Base_R_Forearm", "CC_Base_R_Hand"
    ]
    property var joints: []
    property var jointBones: []

    View3D {
        id: view
        objectName: "view"
        anchors.fill: parent
        // Named, not found: mapFrom3DScene (the chest strand) needs the view's camera set, and
        // warns on every call (each frame) without it.
        camera: cam
        // The look's own output path, as tools/avatar_lookmatch.py PORT_SCENE renders iter5: no MSAA,
        // linear tonemap (three's OutputPass), and AetherBloom with config.js LOOK.bloom.
        environment: SceneEnvironment {
            backgroundMode: root.backdrop.a > 0 ? SceneEnvironment.Color : SceneEnvironment.Transparent
            clearColor: root.backdrop
            antialiasingMode: SceneEnvironment.NoAA
            tonemapMode: SceneEnvironment.TonemapModeLinear
            effects: [AetherBloom { objectName: "bloom"; strength: 0.85; radius: 0.5; threshold: 0.55; keyAlpha: root.backdrop.a > 0 ? 0 : 1 }]
        }
        // v14k's camera (aether.js): 30 degrees vertical, at (0, 0.9, 3.95) looking at (0, 0.88, 0),
        // head to toe in her full-height band in every room. The scene is in metres, her model's own unit: the look's
        // shaders compare world positions with world-space uniforms (uNeckY, uFace, ...) in metres.
        // On top of it: lifted so the frame bottom meets her soles, and a view narrower than she is
        // backs the camera off by fitScale (lifted to match), so she stays whole, never cropped.
        PerspectiveCamera { id: cam; objectName: "cam"
            readonly property real tilt: 0.02   // v14k: the camera sits 2 cm above the point it looks at
            readonly property real camZ: 3.95 * root.fitScale / root.figureScale
            readonly property real lookY: root.soleY + Math.tan(fieldOfView * Math.PI / 360) * camZ
            position: Qt.vector3d(root.camShift, lookY + tilt, camZ)
            eulerRotation.x: -Math.atan2(tilt, camZ) * 180 / Math.PI
            clipNear: 0.05; clipFar: 200; fieldOfView: 30; fieldOfViewOrientation: PerspectiveCamera.Vertical }
        // Track A slot: look (materials, rim, bloom, particles) replaces these lights.
        DirectionalLight { eulerRotation.x: -30; eulerRotation.y: 20; brightness: 1.2 }
        DirectionalLight { eulerRotation.x: -10; eulerRotation.y: 200; brightness: 0.5; color: root.accent }
        PointLight { position: Qt.vector3d(0, 1.5, 2.0); brightness: 0.6 }
        Loader3D {
            id: loader
            objectName: "figure"
            position: Qt.vector3d(root.walkWorldX, 0, 0)
            // The camera slides sideways to put her right of centre, so it sees her from her right: unturned she
            // reads as facing screen-right, away from the UI. Turn her to face the camera; face.js HOME_YAW then
            // rests her head a little further toward the UI. walkYawDeg turns her smoothly along walk vectors.
            eulerRotation.y: Math.atan2(cam.position.x - root.walkWorldX, cam.camZ) * 180 / Math.PI + root.walkYawDeg
            source: root.modelSource
            // Her model (a large balsam scene) compiles off the GUI thread and builds over
            // frames, so the window and its loading state draw while she loads.
            asynchronous: true
            visible: root.posed
            onStatusChanged: {
                if (status === Loader3D.Ready) root.startFace(item)
                else if (status === Loader3D.Error) { root.sceneError = "model failed to load"; root.sceneStatus = "error" }
            }
        }
    }

    // Track C: body clips, pools and crossfades (persona_q3d/Mixer.qml).
    Mixer { id: mixer; objectName: "mixer"; model: loader.item }
    onAvatarStateChanged: { if (walkPhase === "idle") mixer.setState(avatarState); if (face) face.setState(avatarState) }
    onWalkPhaseChanged: {
        if (walkPhase === "idle") {
            root._walkSpeed = 0.0
            mixer.walkRateScale = 1.0
            mixer.setState(root.avatarState)
        }
    }
    function syncAvatarState() {
        if (root.walkPhase === "idle" && !mixer.dancing && mixer.mode !== root.avatarState) {
            mixer.setState(root.avatarState)
        }
    }
    Component.onCompleted: mixer.setState(avatarState)

    function _dampAngle(cur, target, rate, dt) {
        return cur + (target - cur) * (1.0 - Math.exp(-dt * rate))
    }
    function _resolveStyle(tag, fx, fy) {
        var s = String(root.nextReachStyle || "")
        root.nextReachStyle = ""
        if (s === "et_point" || s === "open_palm" || s === "gentle_grab" || s === "cradle") return s
        if (tag === "reality") return "cradle"
        if (tag === "chat") return "open_palm"
        if (tag === "sentinels" || fy >= 0.68) return "gentle_grab"
        return "et_point"
    }
    function _smoother(t) {
        var u = Math.max(0.0, Math.min(1.0, t))
        return u * u * u * (u * (6.0 * u - 15.0) + 10.0)
    }
    function walkAndTouch(targetFracX, targetFracY, tag, gestureName) {
        if (mixer.dancing) mixer.setDancing(false, "")
        root._reachMode = false
        var fx = Math.max(0.06, Math.min(0.94, Number(targetFracX)))
        var fy = Math.max(0.06, Math.min(0.94, Number(targetFracY)))
        var ww = Math.max(1.0, root.worldWidth)
        var orbX = (fx - root.figureX) * ww
        var dist = Math.abs(orbX - root.walkWorldX)
        var t = String(tag || "")
        var style = root._resolveStyle(t, fx, fy)
        var g = String(gestureName || "")
        var goalX = root.walkWorldX
        root._walkSummon = dist > 1.65
        if (root._walkSummon) {
            goalX = root.walkWorldX + (orbX < root.walkWorldX ? -0.95 : 0.95)
            if (!g) {
                if (style === "cradle") g = "mx_Thankful"
                else g = "mx_Pointing"
            }
        } else {
            var reach = 0.36
            goalX = orbX < root.walkWorldX ? orbX + reach : orbX - reach
            if (!g) {
                if (style === "cradle") g = "mx_Thankful"
                else if (fy < 0.38) g = "mx_ReachingOut"
                else g = "mx_ButtonPushing"
            }
        }
        var minX = (0.14 - root.figureX) * ww
        var maxX = (0.90 - root.figureX) * ww
        goalX = Math.max(minX, Math.min(maxX, goalX))
        root._reachTargetFx = fx
        root._reachTargetFy = fy
        root.reachStyle = style
        root.reachProgress = 0.0
        mixer.reachStyle = style
        mixer.reachTargetX = fx
        mixer.reachTargetY = fy
        mixer.reachWeight = 0.0
        mixer.reachProgress = 0.0
        root._actTag = t
        root._actGesture = g
        root._actElapsed = 0.0
        root._aimElapsed = 0.0
        root._actFired = false
        root._actGestureStarted = false
        root._actApexS = style === "cradle" ? 0.78 : 0.68
        root._actTotalS = style === "cradle" ? 1.75 : 1.50
        root._actFaceYaw = style === "cradle" ? (orbX < goalX ? -26.0 : 26.0) : (orbX < goalX ? (root._walkSummon ? -24.0 : -20.0) : (root._walkSummon ? 24.0 : 20.0))
        root._walkGoalX = goalX
        if (Math.abs(goalX - root.walkWorldX) <= 0.14) {
            root._aimStartReachW = mixer.reachWeight
            root.walkPhase = "aim"
            root._walkSpeed = 0.0
            mixer.walkRateScale = 1.0
            mixer.setState(root.avatarState)
        } else {
            root.walkPhase = "walk_to"
            root._walkSpeed = Math.max(root._walkSpeed, 0.25)
            mixer.setState("walking")
        }
    }
    function cancelWalkAndTouch() {
        root._actTag = ""
        root._actFired = false
        root._actGestureStarted = false
        root._reachMode = false
        mixer.reachWeight = 0.0
        root.reachProgress = 0.0
        if (Math.abs(root.walkWorldX - root.homeWorldX) > 0.03) {
            root.walkPhase = "walk_back"
            root._walkSpeed = Math.max(root._walkSpeed, 0.25)
            mixer.setState("walking")
        } else {
            root.walkWorldX = root.homeWorldX
            root._walkSpeed = 0.0
            mixer.walkRateScale = 1.0
            root.walkPhase = "idle"
            mixer.setState(root.avatarState)
        }
    }
    function reachForTarget(targetFracX, targetFracY, tag, gestureName) {
        if (mixer.dancing) mixer.setDancing(false, "")
        var fx = Math.max(0.06, Math.min(0.94, Number(targetFracX)))
        var fy = Math.max(0.06, Math.min(0.94, Number(targetFracY)))
        var ww = Math.max(1.0, root.worldWidth)
        var orbX = (fx - root.figureX) * ww
        var farDist = Math.abs(orbX - root.walkWorldX)
        var maxStep = farDist > 1.25 ? 0.56 : 0.30
        var minX = (0.14 - root.figureX) * ww
        var maxX = (0.90 - root.figureX) * ww
        var goalX = root.walkWorldX + Math.max(-maxStep, Math.min(maxStep, (orbX - root.walkWorldX) * 0.42))
        goalX = Math.max(minX, Math.min(maxX, goalX))
        var t = String(tag || "")
        var style = root._resolveStyle(t, fx, fy)
        var g = String(gestureName || "")
        if (!g) {
            if (style === "cradle") g = "mx_Thankful"
            else g = "mx_ReachingOut"
        }
        root._reachMode = true
        root._walkSummon = true
        root._reachTargetFx = fx
        root._reachTargetFy = fy
        root.reachStyle = style
        root.reachProgress = 0.0
        mixer.reachStyle = style
        mixer.reachTargetX = fx
        mixer.reachTargetY = fy
        mixer.reachWeight = 0.0
        mixer.reachProgress = 0.0
        root._actTag = t
        root._actGesture = g
        root._actElapsed = 0.0
        root._aimElapsed = 0.0
        root._actFired = false
        root._actGestureStarted = false
        root._actApexS = style === "cradle" ? 0.78 : 0.70
        root._actTotalS = style === "cradle" ? 1.75 : 1.50
        root._actFaceYaw = style === "cradle" ? (orbX < goalX ? -26.0 : 26.0) : (orbX < goalX ? -20.0 : 20.0)
        root._walkGoalX = goalX
        if (Math.abs(goalX - root.walkWorldX) <= 0.08) {
            root._aimStartReachW = mixer.reachWeight
            root.walkPhase = "aim"
            root._walkSpeed = 0.0
            mixer.walkRateScale = 1.0
            mixer.setState(root.avatarState)
        } else {
            root.walkPhase = "walk_to"
            root._walkSpeed = Math.max(root._walkSpeed, 0.25)
            mixer.setState("walking")
        }
    }
    function triggerGesture(name) {
        if (root.walkPhase === "idle") mixer.triggerGesture(String(name || ""))
    }
    function setDancing(on, style) {
        if (on && root.walkPhase !== "idle") {
            root.walkWorldX = 0.0
            root.walkYawDeg = 0.0
            root._walkSpeed = 0.0
            mixer.walkRateScale = 1.0
            root.walkPhase = "idle"
        }
        mixer.setDancing(!!on, String(style || ""))
    }
    function stepWalk(dt) {
        if (root.walkPhase === "walk_to") {
            var rem = root._walkGoalX - root.walkWorldX
            var dir = rem < 0.0 ? -1.0 : 1.0
            var turnT = root._smoother(1.0 - Math.min(1.0, Math.abs(rem) / 0.28))
            var wantYaw = dir * 84.0 * (1.0 - 0.45 * turnT) + root._actFaceYaw * (0.45 * turnT)
            root.walkYawDeg = root._dampAngle(root.walkYawDeg, wantYaw, 6.0, dt)
            var wantSpd = 1.18 * Math.max(0.24, Math.min(1.0, Math.abs(rem) / 0.42))
            root._walkSpeed += (wantSpd - root._walkSpeed) * Math.min(1.0, 2.8 * dt)
            mixer.walkRateScale = Math.max(0.55, Math.min(1.12, root._walkSpeed / 1.10))
            var step = root._walkSpeed * dt
            var remFrac = Math.min(1.0, Math.abs(rem) / 0.28)
            root.reachProgress += (0.16 * (1.0 - remFrac) - root.reachProgress) * Math.min(1.0, dt * 6.0)
            mixer.reachWeight += ((remFrac < 0.45 ? 0.18 : 0.0) - mixer.reachWeight) * Math.min(1.0, dt * 6.0)
            mixer.reachProgress = root.reachProgress
            if (Math.abs(rem) <= step + 0.015) {
                root.walkWorldX = root._walkGoalX
                root._aimStartReachW = mixer.reachWeight
                root.walkPhase = "aim"
                root._aimElapsed = 0.0
                if (!root._actGestureStarted) {
                    root._actGestureStarted = true
                    mixer.triggerGesture(root._actGesture)
                }
            } else {
                root.walkWorldX += dir * step
            }
        } else if (root.walkPhase === "aim") {
            root._walkSpeed *= Math.exp(-dt * 12.0)
            if (root._walkSpeed < 0.01) root._walkSpeed = 0.0
            mixer.walkRateScale += (1.0 - mixer.walkRateScale) * Math.min(1.0, dt * 10.0)
            root.walkYawDeg = root._dampAngle(root.walkYawDeg, root._actFaceYaw, 7.0, dt)
            root._aimElapsed += dt
            var aimU = Math.min(1.0, root._aimElapsed / 0.28)
            var aimS = root._smoother(aimU)
            var startRP = Math.min(root.reachProgress, 0.36)
            root.reachProgress = Math.max(root.reachProgress, startRP + (0.36 - startRP) * aimS)
            mixer.reachWeight = root._aimStartReachW + (0.58 - root._aimStartReachW) * aimS
            mixer.reachProgress = root.reachProgress
            if (root._aimElapsed >= 0.28) {
                root.walkPhase = "act"
                root._actElapsed = 0.0
                root._actFired = false
                if (!root._actGestureStarted) {
                    root._actGestureStarted = true
                    mixer.triggerGesture(root._actGesture)
                }
            }
        } else if (root.walkPhase === "act") {
            root.walkYawDeg = root._dampAngle(root.walkYawDeg, root._actFaceYaw, 6.5, dt)
            root._actElapsed += dt
            var apex = Math.max(0.25, root._actApexS)
            var holdEnd = Math.min(root._actTotalS - 0.12, apex + 0.26)
            if (root._actElapsed <= apex) {
                var rise = root._smoother(root._actElapsed / apex)
                root.reachProgress = 0.36 + 0.64 * rise
                mixer.reachWeight = 0.58 + 0.42 * rise
            } else if (root._actElapsed <= holdEnd) {
                root.reachProgress = 1.0
                mixer.reachWeight = 1.0
            } else {
                var fall = root._smoother((root._actElapsed - holdEnd) / Math.max(0.15, root._actTotalS - holdEnd))
                root.reachProgress = Math.max(0.0, 1.0 - fall)
                mixer.reachWeight = Math.max(0.0, 1.0 - fall)
            }
            mixer.reachProgress = root.reachProgress
            if (!root._actFired && root._actElapsed >= root._actApexS) {
                root._actFired = true
                if (root._actTag) root.actionReached(root._actTag)
            }
            if (root._actElapsed >= root._actTotalS) {
                root._reachMode = false
                if (Math.abs(root.walkWorldX - root.homeWorldX) > 0.05) {
                    root.walkPhase = "walk_back"
                    root._walkSpeed = 0.25
                    mixer.setState("walking")
                } else {
                    root.walkWorldX = root.homeWorldX
                    root._walkSpeed = 0.0
                    mixer.walkRateScale = 1.0
                    root.walkPhase = "idle"
                    mixer.setState(root.avatarState)
                }
            }
        } else if (root.walkPhase === "walk_back") {
            root.reachProgress *= Math.exp(-dt * 6.5)
            mixer.reachWeight *= Math.exp(-dt * 6.5)
            mixer.reachProgress = root.reachProgress
            if (mixer.reachWeight < 0.01) mixer.reachStyle = "none"
            var remB = root.homeWorldX - root.walkWorldX
            var bDir = remB < 0.0 ? -1.0 : 1.0
            root.walkYawDeg = root._dampAngle(root.walkYawDeg, bDir * 84.0, 5.5, dt)
            var wantB = 1.24 * Math.max(0.24, Math.min(1.0, Math.abs(remB) / 0.42))
            root._walkSpeed += (wantB - root._walkSpeed) * Math.min(1.0, 2.8 * dt)
            mixer.walkRateScale = Math.max(0.55, Math.min(1.12, root._walkSpeed / 1.10))
            var bstep = root._walkSpeed * dt
            if (Math.abs(remB) <= bstep + 0.015) {
                root.walkWorldX = root.homeWorldX
                root._walkSpeed = 0.0
                mixer.walkRateScale = 1.0
                root.walkPhase = "idle"
                mixer.setState(root.avatarState)
            } else {
                root.walkWorldX += bDir * bstep
            }
        } else {
            mixer.walkRateScale = 1.0
            if (root.reachProgress > 0.005 || mixer.reachWeight > 0.005) {
                var decay = Math.exp(-dt * 5.0)
                root.reachProgress *= decay
                mixer.reachWeight *= decay
                if (mixer.reachWeight < 0.01) {
                    mixer.reachWeight = 0.0
                    root.reachProgress = 0.0
                    mixer.reachStyle = "none"
                }
                mixer.reachProgress = root.reachProgress
            }
            var homeDiff = root.homeWorldX - root.walkWorldX
            if (Math.abs(homeDiff) > 0.005) {
                root.walkWorldX += homeDiff * (1.0 - Math.exp(-dt * 2.4))
            } else if (root.walkWorldX !== root.homeWorldX) {
                root.walkWorldX = root.homeWorldX
            }
            if (Math.abs(root.walkYawDeg) > 0.05) {
                root.walkYawDeg = root._dampAngle(root.walkYawDeg, 0.0, 6.5, dt)
            } else if (root.walkYawDeg !== 0.0) {
                root.walkYawDeg = 0.0
            }
        }
    }

    // Track B: the face owns the head and neck, while Mixer preserves their KeyframeGroups in off-scene
    // _keep proxies so selective head-driven clips (bow, neck stretch, look around) can blend cleanly.
    readonly property var faceBones: ["CC_Base_Head", "CC_Base_NeckTwist01"]
    function stripFaceTracks(_model) {
        return 0
    }
    function findBone(n, name) {
        if (!n) return null
        if (n.objectName === name) return n
        var c = n.children || []
        for (var i = 0; i < c.length; i++) { var f = findBone(c[i], name); if (f) return f }
        return null
    }
    function startFace(model) {
        var d = model ? model.data : [], n = 0
        for (var i = 0; i < d.length; i++) if (d[i] && d[i].keyframeGroups !== undefined) n++
        clipCount = n
        chestBone = findBone(model, "CC_Base_Spine02")
        rIndexTipBone = findBone(model, "CC_Base_R_Index3")
        rIndex2Bone = findBone(model, "CC_Base_R_Index2")
        rThumb2Bone = findBone(model, "CC_Base_R_Thumb2")
        rMid1Bone = findBone(model, "CC_Base_R_Mid1")
        rHandBone = findBone(model, "CC_Base_R_Hand")
        lMid1Bone = findBone(model, "CC_Base_L_Mid1")
        lHandBone = findBone(model, "CC_Base_L_Hand")
        var jb = []
        for (var b = 0; b < jointNames.length; b++) jb.push(findBone(model, jointNames[b]))
        jointBones = jb
        stripFaceTracks(model)
        face = Face.create(model, {})
        face.setState(avatarState)
        face.setSpeaking(speaking ? level : 0)
        if (face.setMood) face.setMood(mood)
        if (face.setGazeTarget) face.setGazeTarget(gazeTarget)
    }
    onMoodChanged: if (face && face.setMood) face.setMood(mood)
    onGazeTargetChanged: if (face && face.setGazeTarget) face.setGazeTarget(gazeTarget)
    onSpeakingChanged: if (face) face.setSpeaking(speaking ? level : 0)
    onLevelChanged: if (face) face.setSpeaking(speaking ? level : 0)
    Connections {
        target: mixer
        function onTicked(dt) {
            root.stepWalk(dt)
            var safeDt = Math.max(1e-4, dt)
            var instVx = (root.walkWorldX - root._prevWalkWorldX) / safeDt
            root._prevWalkWorldX = root.walkWorldX
            var kVel = 1.0 - Math.exp(-safeDt * 6.5)
            root.motionVelX += (Math.max(-1.6, Math.min(1.6, instVx)) - root.motionVelX) * kVel
            root.motionSpeed = Math.min(1.0, Math.abs(root.motionVelX) / 1.15)
            var eTarget = Math.min(1.0, root.motionSpeed * 0.72 + (root.dancing ? 0.58 : 0.0) + (root.walkPhase === "act" ? 0.65 : 0.0))
            root.motionEnergy += (eTarget - root.motionEnergy) * (1.0 - Math.exp(-safeDt * 5.0))
            if (!root.posed && loader.status === Loader3D.Ready) { root.posed = true; root.sceneStatus = "ready" }
            if (root.posed && root.chestBone) {
                var c = view.mapFrom3DScene(root.chestBone.scenePosition)
                if (root.chest.x < 0 || Math.abs(c.x - root.chest.x) >= 0.5 || Math.abs(c.y - root.chest.y) >= 0.5)
                    root.chest = Qt.point(c.x, c.y)
            }
            if (root.posed && root.jointBones.length === root.jointNames.length) {
                var js = [], moved = root.joints.length !== root.jointNames.length * 2
                for (var j = 0; j < root.jointBones.length; j++) {
                    var bn = root.jointBones[j]
                    var p = bn ? view.mapFrom3DScene(bn.scenePosition) : Qt.vector3d(-9999, -9999, 0)
                    js.push(p.x, p.y)
                    if (!moved && (Math.abs(p.x - root.joints[2 * j]) >= 0.5 || Math.abs(p.y - root.joints[2 * j + 1]) >= 0.5))
                        moved = true
                }
                if (moved) root.joints = js
                if (js.length >= 34) {
                    var lx = js[26], ly = js[27]
                    if (lx > -5000 && ly > -5000 && (root.leftHand.x < 0 || Math.abs(lx - root.leftHand.x) >= 0.5 || Math.abs(ly - root.leftHand.y) >= 0.5))
                        root.leftHand = Qt.point(lx, ly)
                    var rx = js[32], ry = js[33]
                    if (rx > -5000 && ry > -5000 && (root.rightHand.x < 0 || Math.abs(rx - root.rightHand.x) >= 0.5 || Math.abs(ry - root.rightHand.y) >= 0.5))
                        root.rightHand = Qt.point(rx, ry)
                }
                var anchorVec = null
                if (root.reachStyle === "et_point" && root.rIndexTipBone) {
                    anchorVec = view.mapFrom3DScene(root.rIndexTipBone.scenePosition)
                } else if (root.reachStyle === "open_palm" && root.rHandBone && root.rMid1Bone) {
                    var rhP = root.rHandBone.scenePosition, rmP = root.rMid1Bone.scenePosition
                    anchorVec = view.mapFrom3DScene(Qt.vector3d((rhP.x + rmP.x) * 0.5, (rhP.y + rmP.y) * 0.5, (rhP.z + rmP.z) * 0.5))
                } else if (root.reachStyle === "gentle_grab" && root.rIndex2Bone && root.rThumb2Bone) {
                    var ri2 = root.rIndex2Bone.scenePosition, rt2 = root.rThumb2Bone.scenePosition
                    anchorVec = view.mapFrom3DScene(Qt.vector3d((ri2.x + rt2.x) * 0.5, (ri2.y + rt2.y) * 0.5, (ri2.z + rt2.z) * 0.5))
                } else if (root.reachStyle === "cradle" && root.lMid1Bone && root.rMid1Bone) {
                    var lm = root.lMid1Bone.scenePosition, rm = root.rMid1Bone.scenePosition
                    anchorVec = view.mapFrom3DScene(Qt.vector3d((lm.x + rm.x) * 0.5, (lm.y + rm.y) * 0.5, (lm.z + rm.z) * 0.5))
                }
                if (anchorVec && anchorVec.x > -5000 && anchorVec.y > -5000) {
                    if (root.reachAnchor.x < 0 || Math.abs(anchorVec.x - root.reachAnchor.x) >= 0.5 || Math.abs(anchorVec.y - root.reachAnchor.y) >= 0.5)
                        root.reachAnchor = Qt.point(anchorVec.x, anchorVec.y)
                } else if (root.rightHand.x >= 0) {
                    root.reachAnchor = root.rightHand
                }
            }
            if (!root.face) return
            if (root.face.setLookPoint) {
                if (root.walkPhase === "walk_to") {
                    root.face.setLookPoint(-0.02, 0.0, 0.65)
                } else if (root.walkPhase === "walk_back") {
                    root.face.setLookPoint(0.0, 0.0, 0.0)
                } else if (root.walkPhase !== "idle") {
                    var herFx = root.figureX + root.walkWorldX / Math.max(1.0, root.worldWidth)
                    var dyLook = Math.max(-0.22, Math.min(0.26, (root._reachTargetFy - 0.34) * 0.55))
                    var dxLook = Math.max(-0.36, Math.min(0.36, (root._reachTargetFx - herFx) * 0.85))
                    var sharedGlance = (root.walkPhase === "act" && root._actElapsed > root._actApexS + 0.14)
                    var wReachLook = sharedGlance ? 0.0 : 0.94
                    root.face.setLookPoint(dyLook, dxLook, wReachLook)
                } else {
                    root.face.setLookPoint(root.lookPitch, root.lookYaw, root.lookWeight)
                }
            }
            if (root.face.setClipHead && mixer.hasClipHead) {
                root.face.setClipHead(mixer.clipNeckRot, mixer.clipHeadRot, mixer.clipHeadWeight)
            }
            root.face.update(dt)
            var fig = loader.item
            if (fig) {
                if (fig.speakingLevel !== undefined)
                    fig.speakingLevel = Math.max(0, Math.min(1, root.face.level + Math.max(0, root.veilEnergyBoost) * 0.45 + root.motionEnergy * 0.25))   // the look's uAnim/uFX
                if (fig.motionSpeed !== undefined) fig.motionSpeed = root.motionSpeed
                if (fig.motionVel !== undefined) fig.motionVel = Qt.vector3d(root.motionVelX, 0, 0)
                if (fig.motionEnergy !== undefined) fig.motionEnergy = root.motionEnergy
            }
        }
    }

    // The look sizes its point sprites in framebuffer pixels (persona_q3d/port.py point_sprites).
    readonly property real dpr: view.Window.window ? view.Window.window.effectiveDevicePixelRatio : Screen.devicePixelRatio
    Binding {
        target: loader.item; property: "viewportSize"; when: loader.item && loader.item.viewportSize !== undefined
        value: Qt.vector2d(view.width * root.dpr, view.height * root.dpr)
    }
    Binding { target: loader.item; property: "camera"; when: loader.item && loader.item.camera !== undefined; value: cam }
    Binding { target: loader.item; property: "aetherState"; when: loader.item && loader.item.aetherState !== undefined; value: root.avatarState }
    Binding { target: loader.item; property: "skinOpacity"; when: loader.item && loader.item.skinOpacity !== undefined; value: root.bodySkinOpacity }
    Binding {
        target: loader.item; property: "devicePixelRatio"; when: loader.item && loader.item.devicePixelRatio !== undefined
        value: root.dpr
    }

    // The layout settled. Quick 3D follows its size by itself; kept for the host API.
    function refit() { view.update() }
}
