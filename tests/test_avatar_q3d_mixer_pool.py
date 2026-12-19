"""Quick 3D mixer: listening shares no clip with idle, so entering listening always starts a crossfade."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtQml import QJSEngine

MIXER = Path(__file__).resolve().parents[1] / "arelis/ui/persona_q3d/mixer.js"
CLIPS = [
    "Idle",
    "WeightShift",
    "v2_BreathingIdle",
    "v2_HappyIdle",
    "Talking",
    "Agreeing",
    "v2_ThoughtfulHeadNod",
    "Listening",
]


def test_listening_pool_has_no_idle_clip_so_entering_listening_always_fades(qt_app) -> None:
    js = QJSEngine()
    src = MIXER.read_text(encoding="utf-8").replace(".pragma library", "", 1)
    js.evaluate(src)
    durs = "{" + ",".join(f"{c}: 10" for c in CLIPS) + "}"
    for seed in range(20):
        r = js.evaluate(
            f"var m = create({durs}, {seed}); m.setState('idle'); for (var i = 0; i <= {seed}; i++) m.step(0.5);"
            "m.setState('listening'); var b = m.step(0.03), n = 0;"
            "while (POOLS.listening.indexOf(b.cur.name) < 0 && n++ < 40) b = m.step(0.03);"  # a running fade ends first
            "JSON.stringify([POOLS.listening.indexOf(b.cur.name) >= 0, b.prev ? b.prev.name : '', b.w])"
        )
        assert not r.isError(), r.toString()
        in_listen, prev, w = json.loads(r.toString())
        assert in_listen and prev in CLIPS[:4] and 0 < w < 1


def test_non_looping_fade_caps_to_remaining_and_looping_wraps_prev_t(qt_app) -> None:
    js = QJSEngine()
    src = MIXER.read_text(encoding="utf-8").replace(".pragma library", "", 1)
    js.evaluate(src)
    durs = "{v2_BreathingIdle: 4.0, mx_Pointing: 1.5, mx_FemaleWalk: 1.2}"

    # Short non-looping mx_* clip transitioning into idle caps fade to remaining time so prev.t never freezes.
    r1 = js.evaluate(
        f"var m = create({durs}, 1); m.setState('idle'); m.triggerGesture('mx_Pointing');"
        "for (var i = 0; i < 40; i++) m.step(0.03);"  # t = 1.20s, left = 0.30s (< 1.20s idle fade)
        "m.setState('idle');"
        "var b0 = m.step(0.02), b1 = m.step(0.10), b2 = m.step(0.10), b3 = m.step(0.20);"
        "JSON.stringify([b0.prev ? b0.prev.t : -1, b1.prev ? b1.prev.t : -1, b2.prev ? b2.prev.t : -1, b3.prev])"
    )
    assert not r1.isError(), r1.toString()
    t0, t1, t2, b3_prev = json.loads(r1.toString())
    assert 1.2 < t0 < t1 < t2 <= 1.5
    assert b3_prev is None  # fade completed cleanly without stalling at 1.5s

    # Looping clip wraps prev.t past its end instead of clamping flat mid-crossfade.
    r2 = js.evaluate(
        f"var m2 = create({durs}, 1); m2.setState('walking'); m2.step(0.75);"
        "m2.setState('idle'); var b = m2.step(0.60);"
        "JSON.stringify([b.prev ? b.prev.name : '', b.prev ? b.prev.t : -1])"
    )
    assert not r2.isError(), r2.toString()
    prev_name, prev_t = json.loads(r2.toString())
    assert prev_name == "mx_FemaleWalk" and 0.05 < prev_t < 0.25


def test_mixer_qml_blends_mx_damping_and_does_not_double_attenuate_reach(qt_app, tmp_path: Path) -> None:
    from PySide6.QtCore import Q_RETURN_ARG, QMetaObject, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    pkg = MIXER.parent
    qml = f"""import QtQuick
import "{pkg.as_uri()}"
QtObject {{
    function run() {{
        const q = Qt.quaternion(1, 0, 0, 0)
        const mk = (s) => Qt.createQmlObject("import QtQuick; QtObject {{ " + s + " }}", this)
        const bone = (n, parent) => {{
            const b = mk("property quaternion rotation; property var parent; property quaternion sceneRotation: parent ? parent.sceneRotation.times(rotation) : rotation")
            b.objectName = n; b.rotation = q; b.parent = parent || null; return b
        }}
        const hip = bone("CC_Base_Hip"), waist = bone("CC_Base_Waist", hip), s1 = bone("CC_Base_Spine01", waist), s2 = bone("CC_Base_Spine02", s1)
        const rclav = bone("CC_Base_R_Clavicle", s2), rarm = bone("CC_Base_R_Upperarm", rclav)
        const groups = [hip, waist, s1, s2, rclav, rarm].map((b) => {{
            const g = mk("property var target; property string property: 'rotation'"); g.target = b; return g
        }})
        const tl1 = mk("property var keyframeGroups; property real startFrame: 0; property real endFrame: 2000; property real currentFrame; property bool enabled; property var animations")
        tl1.objectName = "v2_BreathingIdle"; tl1.keyframeGroups = groups; tl1.animations = [mk("property bool running")]
        const tl2 = mk("property var keyframeGroups; property real startFrame: 0; property real endFrame: 1500; property real currentFrame; property bool enabled; property var animations")
        tl2.objectName = "mx_Pointing"; tl2.keyframeGroups = groups; tl2.animations = [mk("property bool running")]
        const mx = Qt.createQmlObject('import "{pkg.as_uri()}"; Mixer {{ running: false }}', this)
        mx.model = {{ data: [tl1, tl2] }}; mx.init()
        mx.triggerGesture("mx_Pointing")
        for (let i = 0; i < 15; i++) mx.tick(1 / 30)
        const mxDampDuringGesture = mx._mxDampAmt
        mx.setState("idle")
        mx.tick(1 / 30)
        const mxDampOnFadeStart = mx._mxDampAmt

        // Verify reach choreography does not double-attenuate arm lift when reachProgress=0.5, reachWeight=0.5.
        mx.reachStyle = "et_point"; mx.reachTargetX = 0.35; mx.reachTargetY = 0.35
        mx.reachProgress = 0.5; mx.reachWeight = 0.5; mx._choreoW = 0.5
        const poseA = [q, q, q, q, q, q]
        mx.applyReachChoreo(0.0, poseA)
        mx.reachProgress = 1.0
        const poseB = [q, q, q, q, q, q]
        mx._choreoW = 0.5; mx.reachWeight = 0.5
        mx.applyReachChoreo(0.0, poseB)
        const diff = Math.abs(poseA[5].x - poseB[5].x) + Math.abs(poseA[5].y - poseB[5].y) + Math.abs(poseA[5].z - poseB[5].z)
        return JSON.stringify([mxDampDuringGesture, mxDampOnFadeStart, diff])
    }}
}}
"""
    src = tmp_path / "m.qml"
    src.write_text(qml, encoding="utf-8")
    eng = QQmlEngine()
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(src)))
    obj = comp.create()
    assert obj is not None, [e.toString() for e in comp.errors()]
    damp_gesture, damp_fade_start, reach_diff = json.loads(
        QMetaObject.invokeMethod(obj, "run", Q_RETURN_ARG("QVariant"))
    )
    assert damp_gesture < 0.25 and damp_fade_start < 0.35
    assert reach_diff < 1e-6


def test_blocked_gestures_and_immediate_walking_transition(qt_app) -> None:
    js = QJSEngine()
    src = MIXER.read_text(encoding="utf-8").replace(".pragma library", "", 1)
    js.evaluate(src)
    blocked = [
        "mx_StandUp",
        "mx_Stand",
        "mx_StandingUp",
        "mx_Standing",
        "mx_LeftTurn",
        "mx_RightTurn",
        "mx_WalkingTurn180",
    ]
    durs = "{" + ",".join(f"{c}: 1.8" for c in [*CLIPS, "mx_FemaleWalk", "mx_Waving", *blocked]) + "}"
    r = js.evaluate(
        f"var m = create({durs}, 1); m.setState('idle'); m.step(0.1);"
        "var blockedRes = ["
        + ",".join(f"m.triggerGesture('{c}')" for c in blocked)
        + "];"
        "m.setState('listening'); m.step(0.05);"  # active crossfade into listening (prev != null)
        "m.setState('walking'); var b = m.step(0.01);"
        "JSON.stringify([blockedRes, b.cur.name, m.state().mode])"
    )
    assert not r.isError(), r.toString()
    blocked_res, walk_clip, mode = json.loads(r.toString())
    assert blocked_res == [False] * len(blocked)
    assert walk_clip == "mx_FemaleWalk" and mode == "walking"


def test_heading_off_deg_does_not_accumulate_across_transitions(qt_app, tmp_path: Path) -> None:
    from PySide6.QtCore import Q_RETURN_ARG, QMetaObject, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    pkg = MIXER.parent
    qml = f"""import QtQuick
import "{pkg.as_uri()}"
QtObject {{
    function run() {{
        const q = Qt.quaternion(1, 0, 0, 0)
        const degQ = (deg) => {{
            const a = deg * Math.PI / 360.0
            return Qt.quaternion(Math.cos(a), 0, Math.sin(a), 0)
        }}
        const mk = (s) => Qt.createQmlObject("import QtQuick; QtObject {{ " + s + " }}", this)
        const bone = (n, parent) => {{
            const b = mk("property quaternion rotation; property var parent; property quaternion sceneRotation: parent ? parent.sceneRotation.times(rotation) : rotation")
            b.objectName = n; b.rotation = q; b.parent = parent || null; return b
        }}
        const hip = bone("CC_Base_Hip"), waist = bone("CC_Base_Waist", hip)
        const makeTl = (name, deg) => {{
            const g = mk("property var target; property string property: 'rotation'; property quaternion val: Qt.quaternion(1,0,0,0)")
            g.target = hip
            const tl = mk("property var keyframeGroups; property real startFrame: 0; property real endFrame: 2000; property real currentFrame; property bool enabled; property var animations; property quaternion rotVal: Qt.quaternion(1,0,0,0)")
            tl.rotVal = degQ(deg)
            tl.onCurrentFrameChanged.connect(() => {{ g.target.rotation = tl.rotVal }})
            tl.objectName = name; tl.keyframeGroups = [g]; tl.animations = [mk("property bool running")]
            return tl
        }}
        const tlIdle = makeTl("v2_BreathingIdle", 0)
        const tlThank = makeTl("mx_Thankful", -35)
        const tlReach = makeTl("mx_ReachingOut", 25)
        const mx = Qt.createQmlObject('import "{pkg.as_uri()}"; Mixer {{ running: false }}', this)
        mx.model = {{ data: [tlIdle, tlThank, tlReach] }}; mx.init()
        mx.tick(1 / 30)
        const seen = []
        const seq = ["mx_Thankful", "mx_ReachingOut", "mx_Thankful", "mx_ReachingOut", "mx_Thankful"]
        for (let i = 0; i < seq.length; i++) {{
            mx.triggerGesture(seq[i])
            mx.tick(1 / 30)
            seen.push(mx._headingOffDeg)
        }}
        return JSON.stringify(seen)
    }}
}}
"""
    src = tmp_path / "hdg.qml"
    src.write_text(qml, encoding="utf-8")
    eng = QQmlEngine()
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(src)))
    obj = comp.create()
    assert obj is not None, [e.toString() for e in comp.errors()]
    seen = json.loads(QMetaObject.invokeMethod(obj, "run", Q_RETURN_ARG("QVariant")))
    assert len(seen) == 5
    assert all(abs(v) <= 45.0 for v in seen), f"headingOffDeg exceeded bound: {seen}"
    assert abs(seen[3]) <= abs(seen[1]) + 1.0, f"headingOffDeg accumulated: {seen}"
