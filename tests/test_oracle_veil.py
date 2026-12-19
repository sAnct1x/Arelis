"""Tests for the unified sheer organza gown + 3D shoulder strap (`g26`/`L46`)."""

from __future__ import annotations

import json

import numpy as np
from PySide6.QtCore import QUrl
from PySide6.QtGui import QVector3D
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtWidgets import QApplication

import arelis.ui.persona_q3d.geometry  # noqa: F401
from arelis.ui.persona_face import qq3d_model
from arelis.ui.persona_q3d import oracle_veil


def test_g26_unified_gown_and_strap_buffers_valid(qt_app) -> None:
    QApplication.instance() or QApplication([])
    scene = oracle_veil.SCENE_DIR

    for suffix in (
        "position",
        "normal",
        "uv",
        "veil",
        "index",
        "bodice_skinIndex",
        "bodice_skinWeight",
        "inv_bind",
    ):
        assert (scene / f"g26_{suffix}.bin").is_file(), f"Missing g26_{suffix}.bin"
    meta_path = scene / "g26_meta.json"
    assert meta_path.is_file(), "Missing g26_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    pos = np.fromfile(scene / "g26_position.bin", np.float32).reshape(-1, 3)
    nrm = np.fromfile(scene / "g26_normal.bin", np.float32).reshape(-1, 3)
    si = np.fromfile(scene / "g26_bodice_skinIndex.bin", np.float32).reshape(-1, 4)
    sw = np.fromfile(scene / "g26_bodice_skinWeight.bin", np.float32).reshape(-1, 4)
    idx = np.fromfile(scene / "g26_index.bin", np.uint32)
    inv_bind = np.fromfile(scene / "g26_inv_bind.bin", np.float32).reshape(-1, 4, 4)

    n_gown = int(meta["n_rings"]) * int(meta["n_theta"])
    strap_verts = int(meta["strap_verts"])
    assert strap_verts > 0
    assert int(meta["verts"]) == len(pos) == n_gown + strap_verts
    assert len(si) == int(meta["bodice_rows"]) * int(meta["n_theta"]) + strap_verts
    assert len(meta["joint_names"]) == 101
    assert inv_bind.shape == (101, 4, 4)
    assert np.isfinite(pos).all() and np.isfinite(nrm).all() and np.isfinite(inv_bind).all()
    assert (si >= 0).all() and (si < 101).all()
    assert np.allclose(sw.sum(axis=1), 1.0, atol=1e-4)
    assert idx.max() < len(pos) and len(idx) % 3 == 0
    # Centered gown body centroid (zero left-only bias)
    assert abs(float(pos[:n_gown, 0].mean())) < 0.02


def test_oracle_cloth_volume_bidirectional_wake_and_teleport_guard(qt_app) -> None:
    QApplication.instance() or QApplication([])
    eng = QQmlEngine()
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(oracle_veil.LOOK_QML)))
    assert comp.status() == QQmlComponent.Status.Ready, comp.errorString()
    root = comp.create()
    assert root is not None
    cloth = root.findChild(object, "oracleCloth")
    assert cloth is not None

    # Non-collapsing buoyant underwater volume after 45 idle steps
    root.setProperty("position", QVector3D(0.0, 0.0, 0.0))
    root.setProperty("eulerRotation", QVector3D(0.0, 0.0, 0.0))
    cloth.resetCloth()
    for i in range(45):
        cloth.step(1.0 / 30.0, (i + 1) / 30.0, 0.0, 0.0)
    idle_d = cloth.diagnostics()
    assert idle_d["hem_mean_radius"] >= 0.22, f"Skirt collapsed in idle: {idle_d}"

    # Walk Left (-X) -> skirt trails opposite (+X); Walk Right (+X) -> skirt trails opposite (-X)
    def run_walk(vx: float) -> float:
        root.setProperty("position", QVector3D(0.0, 0.0, 0.0))
        root.setProperty("eulerRotation", QVector3D(0.0, 0.0, 0.0))
        cloth.resetCloth()
        x = 0.0
        t = 0.0
        for _ in range(14):
            x += vx * (1.0 / 30.0)
            t += 1.0 / 30.0
            root.setProperty("position", QVector3D(x, 0.0, 0.0))
            cloth.step(1.0 / 30.0, t, 0.4, 0.0)
        return float(cloth.diagnostics()["hem_rel_dx"])

    dx_when_walking_left = run_walk(-1.1)
    dx_when_walking_right = run_walk(+1.1)
    assert dx_when_walking_left > 0.06, f"Expected +X trail on -X walk, got {dx_when_walking_left}"
    assert dx_when_walking_right < -0.06, f"Expected -X trail on +X walk, got {dx_when_walking_right}"

    # Instant 180-deg teleport snap stays finite and bounded
    root.setProperty("eulerRotation", QVector3D(0.0, 180.0, 0.0))
    cloth.step(1.0 / 30.0, 1.0, 0.0, 0.0)
    d = cloth.diagnostics()
    assert np.isfinite(cloth._p).all()
    assert 0.15 < d["hem_mean_radius"] < 0.70
    assert d["step_ms"] < 25.0


def test_ellah_aether_wires_unified_l46_and_seamless_shells(qt_app) -> None:
    QApplication.instance() or QApplication([])
    qml_text = oracle_veil.LOOK_QML.read_text(encoding="utf-8")
    for token in (
        'objectName: "L46"',
        'objectName: "M46"',
        "OracleClothGeometry",
        "oracleCloth.step(",
        "aether_scene/g26",
        "aether_shaders/L46.vert",
        "aether_shaders/L46.frag",
    ):
        assert token in qml_text, f"Missing {token} in Ellah_aether.qml"
    assert 'objectName: "L47"' not in qml_text
    assert qq3d_model.missing_files(oracle_veil.LOOK_QML) == []

    for name in oracle_veil.SHELL_LAYERS:
        frag = (oracle_veil.SHADERS_DIR / f"{name}.frag").read_text(encoding="utf-8")
        assert "bustVeil" not in frag and "hipVeil" not in frag, f"{name}.frag still has painted bands"
