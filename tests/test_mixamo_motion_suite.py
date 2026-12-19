"""Regression tests for the 47-clip Mixamo integration, Walk-to-Touch, Dance, and Chat cues."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QUrl, Signal
from PySide6.QtQml import QJSEngine, QQmlComponent, QQmlEngine
from PySide6.QtWidgets import QApplication

import arelis.ui.persona_q3d.geometry  # noqa: F401
from arelis.ui import avatar_actions
from arelis.ui.persona_face import qq3d_model
from tools.retarget_mixamo import ASSETS_QQ3D_DIR, BONE_MAP, clean_clip_name

MIXER_JS = Path(__file__).resolve().parents[1] / "arelis/ui/persona_q3d/mixer.js"
MIXER_QML = Path(__file__).resolve().parents[1] / "arelis/ui/persona_q3d/Mixer.qml"
AVATAR_QML = Path(__file__).resolve().parents[1] / "arelis/ui/persona_face/qq3d/Avatar.qml"

ALL_CLIPS = [
    "Idle",
    "WeightShift",
    "v2_BreathingIdle",
    "v2_HappyIdle",
    "Talking",
    "Agreeing",
    "v2_ThoughtfulHeadNod",
    "Listening",
    "mx_ArmStretching",
    "mx_BellyDance",
    "mx_BootyHipHopDance",
    "mx_ButtonPushing",
    "mx_Clapping",
    "mx_Disappointed",
    "mx_Excited",
    "mx_FemaleWalk",
    "mx_Happy",
    "mx_HipHopDancing",
    "mx_Laughing",
    "mx_LeftTurn",
    "mx_LockingHipHopDance",
    "mx_LookAround",
    "mx_MacarenaDance",
    "mx_MagicSpellCasting",
    "mx_NeckStretching",
    "mx_PointingForward",
    "mx_Pointing",
    "mx_QuickFormalBow",
    "mx_ReachingOut",
    "mx_Reacting",
    "mx_RightTurn",
    "mx_SalsaDancing1",
    "mx_SalsaDancing2",
    "mx_SalsaDancing3",
    "mx_SalsaDancing4",
    "mx_SalsaDancing",
    "mx_Salute",
    "mx_ShakingHeadNo",
    "mx_Shrugging",
    "mx_SnakeHipHopDance",
    "mx_StandUp",
    "mx_Stand",
    "mx_StandingGreeting",
    "mx_StandingUp",
    "mx_Standing",
    "mx_StepHipHopDance",
    "mx_Surprised",
    "mx_Thankful",
    "mx_Thinking",
    "mx_ThoughtfulHeadShake",
    "mx_WalkingTurn180",
    "mx_WaveHipHopDance",
    "mx_Waving1",
    "mx_Waving",
    "mx_WideArmSpellCasting",
]


def test_retarget_bone_map_and_clean_names() -> None:
    assert len(BONE_MAP) == 52
    assert BONE_MAP["CC_Base_Hip"] == "mixamorig:Hips"
    assert BONE_MAP["CC_Base_L_Mid2"] == "mixamorig:LeftHandMiddle2"
    assert clean_clip_name("Female Walk") == "mx_FemaleWalk"
    assert clean_clip_name("Salsa Dancing (3)") == "mx_SalsaDancing3"
    assert clean_clip_name("Waving (1)") == "mx_Waving1"


def test_ellah_aether_has_55_timelines_and_compiles_cleanly(qt_app) -> None:
    aether = ASSETS_QQ3D_DIR / "Ellah_aether.qml"
    assert qq3d_model.missing_files(aether) == []
    text = aether.read_text(encoding="utf-8")
    defined_ids = set(re.findall(r"\bid:\s*(\w+)", text))
    targets = set(re.findall(r"target:\s*(\w+)", text))
    assert not (targets - defined_ids)

    from arelis.ui import app_filters

    QApplication.instance() or QApplication([])
    eng = QQmlEngine()
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(aether)))
    assert comp.status() == QQmlComponent.Status.Ready, comp.errorString()
    with app_filters.quiet():
        obj = comp.create()
        assert obj is not None, comp.errorString()
        tls = [
            c.objectName()
            for c in obj.findChildren(QObject)
            if c.metaObject().indexOfProperty("keyframeGroups") >= 0 and c.objectName()
        ]
        obj.deleteLater()
    assert len(tls) == 55
    assert set(ALL_CLIPS).issubset(set(tls))


def test_mixer_js_pools_oneshot_dance_and_walking(qt_app) -> None:
    js = QJSEngine()
    js.evaluate(MIXER_JS.read_text(encoding="utf-8").replace(".pragma library", "", 1))
    durs = "{" + ",".join(f"{c}: 2.0" for c in ALL_CLIPS) + "}"

    r = js.evaluate(
        "var r = ["
        "POOLS.idle.indexOf('WeightShift') < 0,"
        "POOLS.idle.indexOf('v2_BreathingIdle') >= 0,"
        "POOLS.idle.indexOf('mx_LookAround') >= 0,"
        "POOLS.dancing.length === 13,"
        "POOLS.walking.length === 1 && POOLS.walking[0] === 'mx_FemaleWalk'"
        "]; JSON.stringify(r)"
    )
    assert json.loads(r.toString()) == [True, True, True, True, True]

    # One-shot gesture plays then fades smoothly back to idle
    r2 = js.evaluate(
        f"var m = create({durs}, 7); m.setState('idle'); m.step(0.05);"
        "var ok = m.triggerGesture('mx_Waving');"
        "var st1 = m.state(); m.step(2.2); var st2 = m.state();"
        "JSON.stringify([ok, st1.clip, st2.oneshot, POOLS.idle.indexOf(st2.clip) >= 0])"
    )
    assert json.loads(r2.toString()) == [True, "mx_Waving", "", True]

    # Dance mode plays forced suite/clip, keeps dancing across setState('speaking'), exits cleanly on false
    r3 = js.evaluate(
        f"var d = create({durs}, 9); d.setState('idle'); d.step(0.1);"
        "d.setDance(true, 'macarena'); var s1 = d.state();"
        "d.setState('speaking'); var s2 = d.state();"
        "d.setDance(false, ''); for (var i = 0; i < 60; i++) d.step(0.05); var s3 = d.state();"
        "JSON.stringify([s1.dancing, s1.clip, s2.dancing, s2.clip, s3.dancing, s3.mode])"
    )
    assert json.loads(r3.toString()) == [
        True,
        "mx_MacarenaDance",
        True,
        "mx_MacarenaDance",
        False,
        "speaking",
    ]

    # Quintic smootherstep + calm 45-75s idle rhythm + Salsa & Hip Hop choreographed suites
    r4 = js.evaluate(
        f"var sw0 = smootherstep(0), swm = smootherstep(0.5), sw1 = smootherstep(1), swEdge = smootherstep(0.05);"
        f"var ci = create({durs}, 3); ci.setState('idle'); ci.step(1.0); var stillClip = ci.state().clip;"
        "for (var k = 0; k < 25; k++) ci.step(0.5); var stillAfter13s = ci.state().clip;"
        f"var sal = create({durs}, 1); sal.setDance(true, 'salsa'); var sc = [sal.state().clip];"
        "for (var si = 0; si < 4; si++) { sal.step(1.5); sc.push(sal.state().clip); }"
        f"var hh = create({durs}, 1); hh.setDance(true, 'hiphop'); var hc = [hh.state().clip];"
        "for (var hi = 0; hi < 5; hi++) { hh.step(1.5); hc.push(hh.state().clip); }"
        "JSON.stringify([sw0, swm, sw1, swEdge < 0.002, stillClip, stillAfter13s, sc, hc])"
    )
    sw0, swm, sw1, soft_edge, still0, still13, salsa_seq, hiphop_seq = json.loads(r4.toString())
    assert sw0 == 0 and swm == 0.5 and sw1 == 1 and soft_edge is True
    assert still0 == "v2_BreathingIdle" and still13 == "v2_BreathingIdle"
    assert salsa_seq == [
        "mx_SalsaDancing",
        "mx_SalsaDancing1",
        "mx_SalsaDancing4",
        "mx_SalsaDancing2",
        "mx_SalsaDancing3",
    ]
    assert hiphop_seq == [
        "mx_StepHipHopDance",
        "mx_HipHopDancing",
        "mx_WaveHipHopDance",
        "mx_SnakeHipHopDance",
        "mx_LockingHipHopDance",
        "mx_BootyHipHopDance",
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("dance", ("dance", "")),
        ("can you dance for me?", ("dance", "")),
        ("do the macarena", ("dance", "macarena")),
        ("let's salsa!", ("dance", "salsa")),
        ("stop dancing", ("stop_dance", "")),
        ("wave to me", ("gesture", "mx_Waving")),
        ("two-handed wave", ("gesture", "mx_Waving1")),
        ("take a bow", ("gesture", "mx_QuickFormalBow")),
        ("cast a spell", ("gesture", "mx_MagicSpellCasting")),
        ("what is a salsa recipe?", None),
        ("how do you wave a flag in physics?", None),
        ("hello, how are you?", None),
    ],
)
def test_match_avatar_command(text: str, expected: tuple[str, str] | None) -> None:
    assert avatar_actions.match_avatar_command(text) == expected


def test_walk_and_open_defers_and_cancels_on_second_click(monkeypatch, qt_app) -> None:
    monkeypatch.setattr(avatar_actions, "active_theme", lambda: "filament")

    class FakePanel(QObject):
        action_reached = Signal(str)

        def __init__(self) -> None:
            super().__init__()
            self._allow_walk_for_test = True
            self.web = SimpleNamespace(is_ready=lambda: True)
            self.calls: list[tuple] = []
            self.cancelled = False

        def walk_and_touch(self, fx: float, fy: float, tag: str, gesture: str = "") -> bool:
            self.calls.append((fx, fy, tag, gesture))
            return True

        def cancel_walk(self) -> None:
            self.cancelled = True

    panel = FakePanel()
    win = SimpleNamespace(persona_panel=panel, isVisible=lambda: True)
    opened: list[str] = []

    avatar_actions.walk_and_open(win, "days", 0.3, 0.4, lambda: opened.append("first"))
    assert len(panel.calls) == 1
    assert opened == []
    panel.action_reached.emit("days")
    assert opened == ["first"]

    # Second click while already walking cancels walk and opens immediately
    avatar_actions.walk_and_open(win, "camera", 0.25, 0.5, lambda: opened.append("cam1"))
    assert opened == ["first"]
    avatar_actions.walk_and_open(win, "camera", 0.25, 0.5, lambda: opened.append("cam2"))
    assert panel.cancelled is True
    assert opened == ["first", "cam2"]


def test_qml_choreography_hooks_present_and_invokable(qt_app) -> None:
    avatar_src = AVATAR_QML.read_text(encoding="utf-8")
    mixer_src = MIXER_QML.read_text(encoding="utf-8")
    for token in (
        "walkAndTouch",
        "actionReached",
        "setDancing",
        "triggerGesture",
        "walkWorldX",
        "walkYawDeg",
    ):
        assert token in avatar_src
    for token in (
        "_mxDampAmt",
        "_settleAmt",
        "_headingOffDeg",
        "clipHeadWeight",
        "triggerGesture",
        "playChain",
        "setDancing",
    ):
        assert token in mixer_src

    eng = QQmlEngine()
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(AVATAR_QML)))
    assert comp.status() == QQmlComponent.Status.Ready, comp.errorString()
    obj = comp.create()
    assert obj is not None
    obj.setWidth(1280)
    obj.setHeight(720)
    assert QMetaObject.invokeMethod(
        obj,
        "walkAndTouch",
        Q_ARG("QVariant", 0.55),
        Q_ARG("QVariant", 0.40),
        Q_ARG("QVariant", "days"),
        Q_ARG("QVariant", ""),
    )
    assert obj.property("walkPhase") in ("walk_to", "aim", "act")
    assert QMetaObject.invokeMethod(
        obj,
        "walkAndTouch",
        Q_ARG("QVariant", 0.05),
        Q_ARG("QVariant", 0.25),
        Q_ARG("QVariant", "history"),
        Q_ARG("QVariant", ""),
    )
    assert bool(obj.property("_walkSummon")) is True
    assert obj.property("_actGesture") == "mx_Pointing"

    assert QMetaObject.invokeMethod(
        obj,
        "reachForTarget",
        Q_ARG("QVariant", 0.18),
        Q_ARG("QVariant", 0.28),
        Q_ARG("QVariant", "reality"),
        Q_ARG("QVariant", ""),
    )
    assert abs(float(obj.property("_actFaceYaw"))) <= 30.0

    mixer = obj.findChild(QObject, "mixer")
    assert mixer is not None
    QMetaObject.invokeMethod(mixer, "setState", Q_ARG("QVariant", "walking"))
    obj.setProperty("walkPhase", "idle")
    assert mixer.property("mode") == obj.property("avatarState")
    QMetaObject.invokeMethod(mixer, "setState", Q_ARG("QVariant", "walking"))
    QMetaObject.invokeMethod(obj, "syncAvatarState")
    assert mixer.property("mode") == obj.property("avatarState")


def test_mood_gestures_exclude_blocked_and_disappointed() -> None:
    mood_vals = set(avatar_actions.MOOD_GESTURES.values())
    assert mood_vals.isdisjoint(avatar_actions.BLOCKED_GESTURES)
    assert "mx_Disappointed" not in mood_vals
    assert avatar_actions.MOOD_GESTURES["concerned"] == "mx_ThoughtfulHeadShake"
    assert avatar_actions.MOOD_GESTURES["apologetic"] == "mx_Shrugging"
