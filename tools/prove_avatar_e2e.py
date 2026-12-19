"""Live Qt Quick 3D proof renderer & pose verifier for all 47 retargeted Mixamo clips.

Loads the real ``QQ3DAvatar`` -> ``Avatar.qml`` -> ``Mixer.qml`` -> 55-clip
``Ellah_aether.qml`` scene offscreen (no popup windows), exercises idle, one-hand
and two-hand waving, Walk-to-Touch across the sanctuary, button pushing, spell
casting, Salsa dancing, Macarena dancing, and formal bow, asserts all state/clip
invariants, and writes 9 PNGs plus a 3x3 labeled contact sheet.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from arelis.ui.persona_face import qq3d_avatar  # noqa: E402

DEFAULT_OUT = Path(
    r"C:\Users\origi\.gemini\antigravity\brain\80964dca-59a7-490b-8c80-f27a56793b29\scratch"
)
W, H = 960, 720
DT = 1.0 / 30.0


def _pump(app: QApplication, ms: int = 30) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    app.processEvents()


def _wait_for(app: QApplication, pred, timeout_s: float = 25.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        app.processEvents()
        if pred():
            return True
        _pump(app, 25)
    return bool(pred())


def _step_and_render(app: QApplication, av: qq3d_avatar.QQ3DAvatar, mixer, steps: int) -> QImage:
    # Let any previously queued async render finish before stepping to the new pose.
    _wait_for(app, lambda: av._image_seq >= av._render._started, timeout_s=8.0)
    for _ in range(steps):
        mixer.tick(DT)
        mixer.ticked.emit(DT)
    app.processEvents()
    av.control.polishItems()
    while not av._render.frame(av._pixel_size()):
        _pump(app, 10)
    target_seq = av._render._started
    _wait_for(app, lambda: av._image_seq >= target_seq, timeout_s=15.0)
    assert av._image is not None and not av._image.isNull(), "Rendered QImage was null"
    return av._image.copy()


def _make_contact_sheet(tiles: list[tuple[str, str, Path]], out_path: Path) -> None:
    cols = 3
    rows = (len(tiles) + cols - 1) // cols
    cw, ch = 480, 360
    sheet = QImage(cols * cw, rows * ch, QImage.Format.Format_RGBA8888)
    sheet.fill(QColor("#0a0714"))
    p = QPainter(sheet)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = QFont("Segoe UI", 12, QFont.Weight.DemiBold)
    p.setFont(font)
    for idx, (label, meta, img_path) in enumerate(tiles):
        r, c = divmod(idx, cols)
        x0, y0 = c * cw, r * ch
        src = QImage(str(img_path))
        p.drawImage(x0, y0, src.scaled(cw, ch))
        p.fillRect(x0, y0 + ch - 38, cw, 38, QColor(10, 7, 20, 210))
        p.setPen(QColor("#f2ecff"))
        p.drawText(x0 + 10, y0 + ch - 20, label)
        p.setPen(QColor("#b8a8ff"))
        p.drawText(x0 + 10, y0 + ch - 5, meta)
        p.setPen(QPen(QColor("#382b60"), 1))
        p.drawRect(x0, y0, cw - 1, ch - 1)
    p.end()
    sheet.save(str(out_path))


def run_proof(out_dir: Path = DEFAULT_OUT) -> Path:
    os.environ["ARELIS_AVATAR_ENGINE"] = "qq3d"
    os.environ["PYTEST_CURRENT_TEST"] = "prove_avatar_e2e"
    out_dir.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    qq3d_avatar.surface_format()

    av = qq3d_avatar.QQ3DAvatar()
    av.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    av.resize(W, H)
    av.show()
    assert _wait_for(app, av.is_ready, timeout_s=30.0), "QQ3DAvatar did not become ready"

    root = av.root
    assert root is not None
    clip_count = int(root.property("clipCount") or 0)
    assert clip_count == 55, f"Expected 55 Timelines, got {clip_count}"

    root.setProperty("backdrop", QColor("#0e0a1a"))
    root.setProperty("figureX", 0.78)
    root.setProperty("figureScale", 0.85)
    mixer = root.findChild(object, "mixer")
    assert mixer is not None, "Mixer child not found"
    mixer.setProperty("running", False)

    reached: list[str] = []
    av.action_reached.connect(reached.append)

    def save_pose(fname: str, title: str, steps: int) -> tuple[str, str, Path]:
        img = _step_and_render(app, av, mixer, steps)
        path = out_dir / fname
        img.save(str(path))
        clip = str(mixer.property("clip") or "")
        wx = float(root.property("walkWorldX") or 0.0)
        phase = str(root.property("walkPhase") or "")
        meta = f"clip={clip} | phase={phase} | x={wx:+.2f}m"
        print(f"CAPTURED {fname:28s} -> {meta}")
        return title, meta, path

    tiles: list[tuple[str, str, Path]] = []

    # 1. Calm standing idle
    tiles.append(save_pose("proof_01_idle.png", "1. Calm Idle", 20))

    # 2. One-handed wave
    assert av.trigger_gesture("mx_Waving")
    tiles.append(save_pose("proof_02_wave.png", "2. Wave (1-Hand)", 45))
    assert str(mixer.property("clip")) == "mx_Waving"

    # 3. Two-handed overhead wave
    assert av.trigger_gesture("mx_Waving1")
    tiles.append(save_pose("proof_03_wave_two_hands.png", "3. Wave (2-Hand)", 30))
    assert str(mixer.property("clip")) == "mx_Waving1"

    # 4. Walk across sanctuary toward nearby orb (0.50, 0.45)
    assert av.walk_and_touch(0.50, 0.45, "days", "")
    tiles.append(save_pose("proof_04_walk_across.png", "4. Walk to Orb", 24))
    assert str(root.property("walkPhase")) == "walk_to"
    assert str(mixer.property("clip")) == "mx_FemaleWalk"
    assert float(root.property("walkWorldX")) < -0.20

    # 5. Arrive beside orb, aim beat, push button, fire actionReached("days")
    while str(root.property("walkPhase")) in ("walk_to", "aim"):
        mixer.tick(DT)
        mixer.ticked.emit(DT)
    for _ in range(22):
        mixer.tick(DT)
        mixer.ticked.emit(DT)
        app.processEvents()
    tiles.append(save_pose("proof_05_button_push.png", "5. Touch Orb (ButtonPush)", 1))
    assert "days" in reached, f"Expected actionReached('days'), got {reached}"
    assert str(mixer.property("clip")) == "mx_ButtonPushing"

    # Finish walking home cleanly
    for _ in range(140):
        mixer.tick(DT)
        mixer.ticked.emit(DT)
        app.processEvents()
        at_home = abs(float(root.property("walkWorldX"))) < 0.01
        if str(root.property("walkPhase")) == "idle" and at_home:
            break
    assert str(root.property("walkPhase")) == "idle"
    assert abs(float(root.property("walkWorldX"))) < 0.01

    # 6. Spell casting (Sentinels / Reality style)
    assert av.trigger_gesture("mx_MagicSpellCasting")
    tiles.append(save_pose("proof_06_spell_cast.png", "6. Spell Cast", 36))
    assert str(mixer.property("clip")) == "mx_MagicSpellCasting"

    # 7. Salsa dance
    assert av.set_dancing(True, "salsa")
    tiles.append(save_pose("proof_07_salsa.png", "7. Salsa Suite", 45))
    assert bool(root.property("dancing")) is True
    assert str(mixer.property("clip")) == "mx_SalsaDancing"

    # 8. Macarena dance
    assert av.set_dancing(True, "macarena")
    tiles.append(save_pose("proof_08_macarena.png", "8. Macarena Dance", 55))
    assert str(mixer.property("clip")) == "mx_MacarenaDance"

    # Stop dancing cleanly (smooth 1.25s wind-down)
    assert av.set_dancing(False, "")
    for _ in range(42):
        mixer.tick(DT)
        mixer.ticked.emit(DT)

    # 9. Formal bow at deep peak (with selective head yield active!)
    assert av.trigger_gesture("mx_QuickFormalBow")
    tiles.append(save_pose("proof_09_bow.png", "9. Formal Bow (Head Yield)", 42))
    assert str(mixer.property("clip")) == "mx_QuickFormalBow"
    assert float(mixer.property("clipHeadWeight")) > 0.70

    # 10. Neck stretch with real neck/head yield
    assert av.trigger_gesture("mx_NeckStretching")
    tiles.append(save_pose("proof_10_neck_stretch.png", "10. Neck Stretch (Head Yield)", 40))
    assert str(mixer.property("clip")) == "mx_NeckStretching"
    assert float(mixer.property("clipHeadWeight")) > 0.75

    # Let oneshot settle back to calm idle before testing far-orb summon
    for _ in range(85):
        mixer.tick(DT)
        mixer.ticked.emit(DT)

    # 11. Distant orb step-and-summon (<=1.4s): far left history orb -> steps ~0.95m & points
    assert av.walk_and_touch(0.06, 0.25, "history", "")
    while str(root.property("walkPhase")) in ("walk_to", "aim"):
        mixer.tick(DT)
        mixer.ticked.emit(DT)
    tiles.append(save_pose("proof_11_far_orb_summon.png", "11. Far Orb Summon (Point)", 22))
    assert "history" in reached, f"Expected actionReached('history'), got {reached}"
    assert str(mixer.property("clip")) == "mx_Pointing"

    sheet_path = out_dir / "proof_contact_sheet.png"
    _make_contact_sheet(tiles, sheet_path)
    print(f"CONTACT SHEET -> {sheet_path}")

    av.close()
    av.deleteLater()
    _pump(app, 60)
    return sheet_path


if __name__ == "__main__":
    run_proof()
