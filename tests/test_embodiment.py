"""Tests for Qwen4 <-> Arelis embodied presence (inline somatic cues, event dispatch, prompt)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from arelis.core.embodiment import (
    SomaticCue,
    SomaticCueParser,
    embodiment_prompt_line,
    strip_somatic_cues,
)
from arelis.core.events import Event, EventType


def test_strip_somatic_cues_extracts_mood_gaze_aura_without_leakage() -> None:
    raw = (
        "[presence: warm] Good evening. "
        "[presence: curious, gaze=tree, aura=0.9] Let's look at the orbit together."
    )
    clean, cues = strip_somatic_cues(raw)
    assert clean == "Good evening. Let's look at the orbit together."
    assert cues == [
        SomaticCue(mood="warm", gaze=None, aura=None),
        SomaticCue(mood="curious", gaze="tree", aura=0.9),
    ]


def test_streaming_parser_handles_single_char_chunks_and_aliases() -> None:
    raw = "[mood: smiling, look=orbit, energy=1.25] Hey [expr: teasing] there!"
    parser = SomaticCueParser()
    out_parts: list[str] = []
    cues: list[SomaticCue] = []
    for ch in raw:
        piece, found = parser.feed(ch)
        out_parts.append(piece)
        cues.extend(found)
    tail, tail_cues = parser.flush()
    out_parts.append(tail)
    cues.extend(tail_cues)

    assert "".join(out_parts) == "Hey there!"
    assert cues == [
        SomaticCue(mood="warm", gaze="tree", aura=1.25),
        SomaticCue(mood="playful", gaze=None, aura=None),
    ]


def test_streaming_parser_preserves_normal_brackets_with_zero_buffering() -> None:
    parser = SomaticCueParser()
    for sample in (
        "See [1] and [TODO] for details.",
        "Markdown [link](https://example.com) stays intact.",
        "Array [1, 2, 3] and unclosed [brace",
    ):
        p = SomaticCueParser()
        out, cues = p.feed(sample)
        rem, rem_cues = p.flush()
        assert out + rem == sample
        assert cues == [] and rem_cues == []

    # Verify non-matching bracket emits immediately without waiting for ']'
    immediate, cues = parser.feed("item [1")
    assert immediate == "item [1"
    assert cues == []


def test_aura_clamped_and_unknown_values_ignored() -> None:
    clean, cues = strip_somatic_cues("[presence: awe, aura=9.9] Wow [presence: unknown_only]!")
    assert clean == "Wow !"
    assert cues == [SomaticCue(mood="awe", gaze=None, aura=1.5)]


def test_embodiment_prompt_line_respects_config_opt_out() -> None:
    assert "Embodied presence:" in embodiment_prompt_line({})
    assert embodiment_prompt_line({"agent": {"embodiment_cues": False}}) == ""


def test_event_host_dispatches_avatar_presence_to_persona_panel() -> None:
    from arelis.ui.event_host import dispatch_event

    recorded: list[dict[str, object]] = []

    class _FakePanel:
        def set_presence(self, *, mood=None, gaze=None, aura=None) -> None:
            recorded.append({"mood": mood, "gaze": gaze, "aura": aura})

    win = SimpleNamespace(persona_panel=_FakePanel())
    dispatch_event(
        win,
        Event(EventType.AVATAR_PRESENCE, {"mood": "playful", "gaze": "tree", "aura": 0.85}),
    )
    assert recorded == [{"mood": "playful", "gaze": "tree", "aura": 0.85}]


def test_face_js_preserves_directed_gaze_target_while_listening(qapp: object, tmp_path: Path) -> None:
    """Active gaze targets (like gazing toward the tree) must not be damped back to viewer."""
    import json

    from PySide6.QtCore import Q_RETURN_ARG, QMetaObject, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    face_uri = (
        Path(__file__).resolve().parents[1] / "arelis" / "ui" / "persona_q3d" / "face.js"
    ).as_uri()
    qml = (
        'import QtQml\n'
        f'import "{face_uri}" as Face\n'
        'QtObject {\n'
        '    function run() {\n'
        '        const q = Qt.quaternion(1, 0, 0, 0)\n'
        '        const bone = (n, kids) => ({ objectName: n, rotation: q, sceneRotation: q, position: Qt.vector3d(0, 0, 0), children: kids || [] })\n'
        '        const head = bone("CC_Base_Head", [bone("CC_Base_L_Eye"), bone("CC_Base_R_Eye")])\n'
        '        const neck = bone("CC_Base_NeckTwist01", [head])\n'
        '        const root = { objectName: "ellah", sceneRotation: q, children: [neck] }\n'
        '        const link = (n) => n.children.forEach((c) => { c.parent = n; link(c) }); link(root)\n'
        '        const f = Face.create(root, { seed: 7 })\n'
        '        f.setState("listening")\n'
        '        f.setGazeTarget("tree")\n'
        '        for (let i = 0; i < 60; i++) f.update(1 / 30)\n'
        '        const h = head.rotation\n'
        '        const yaw = 2 * Math.atan2(h.y, h.scalar)\n'
        '        return JSON.stringify({ gazeTarget: f.gazeTarget, yaw })\n'
        '    }\n'
        '}\n'
    )
    src = tmp_path / "gaze.qml"
    src.write_text(qml, encoding="utf-8")
    eng = QQmlEngine()
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(src)))
    obj = comp.create()
    assert obj is not None, [e.toString() for e in comp.errors()]
    res = json.loads(QMetaObject.invokeMethod(obj, "run", Q_RETURN_ARG("QVariant")))
    assert res["gazeTarget"] == "tree"
    assert res["yaw"] < -0.15


def test_quick_surface_avatar_forwards_aura_to_fluid_surface(qapp: object) -> None:
    from PySide6.QtWidgets import QWidget

    from arelis.ui.persona_face.quick_surface import QuickSurfaceAvatar

    win = QWidget()
    avatar = QuickSurfaceAvatar.__new__(QuickSurfaceAvatar)
    QWidget.__init__(avatar, win)
    avatar._dead = False
    seen: list[float | None] = []
    avatar.surface = SimpleNamespace(set_fluid_aura=lambda v: seen.append(v))
    avatar._props = []
    avatar._set = lambda k, v: avatar._props.append((k, v))
    avatar.set_presence(mood="warm", gaze="tree", aura=1.2)
    assert ("mood", "warm") in avatar._props
    assert ("gazeTarget", "tree") in avatar._props
    assert any(k == "veilEnergyBoost" and abs(float(v) - 0.468) < 1e-4 for k, v in avatar._props)
    assert seen == [1.2]
    win.close()
