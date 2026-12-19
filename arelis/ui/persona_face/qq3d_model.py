"""Model discovery, pipeline cache fingerprinting, and engine selection for QQ3DAvatar."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl

from arelis.paths import PACKAGE_ROOT, user_data_dir

QML_DIR = Path(__file__).resolve().parent / "qq3d"
ENTRY = QML_DIR / "Avatar.qml"
ENGINE_ENV = "ARELIS_AVATAR_ENGINE"
# Who set ENGINE_ENV when it was not the launcher, as "source:value"; source is
# "flag" (main), "user-env" or "default".
_ENGINE_SOURCE_ENV = "ARELIS_AVATAR_ENGINE_SOURCE"
DIR_ENV = "ARELIS_AVATAR_QQ3D_DIR"
MODEL_FILE = "Ellah_anim.qml"
# tools/avatar_q3d_export.py writes the look (aether shaders on the same skeleton and clips).
LOOK_FILE = "Ellah_aether.qml"
# Her built model, committed with the package (docs/avatar.md). The installer copies it to
# the data folder, which wins when it holds a model.
BUNDLED_DIR = PACKAGE_ROOT / "assets" / "qq3d"
_OFF = {"0", "false", "no", "off"}
# Bump when the cache's meaning changes; a key mismatch makes the next start ignore the file.
_PIPELINE_CACHE_FORMAT = 2

# The rooms Quick 3D has landed in; every other room keeps the WebEngine host.
ROOMS = frozenset({"filament", "night", "sodium"})


def _attr(name: str, default: Any) -> Any:
    mod = sys.modules.get("arelis.ui.persona_face.qq3d_avatar")
    return getattr(mod, name, default) if mod is not None else default


def pipeline_cache_path() -> Path:
    """Her compiled pipelines (D3D11 bytecode, GL program binaries) across starts.

    Qt only writes its automatic cache when her window is destroyed, which a killed or
    crashed process never reaches, so every such start compiled every pipeline again
    (Atria: 14 s from ready to her first frame). This file is written by the render
    thread right after her first frame.
    """
    return _attr("user_data_dir", user_data_dir)() / "avatar" / "qq3d" / "pipeline.cache"


def _shader_fingerprint() -> str:
    """Short content digest of avatar & bloom shaders so edits invalidate stale pipeline caches."""
    h = hashlib.sha256()
    if ENTRY.is_file():
        h.update(ENTRY.name.encode("utf-8"))
        try:
            h.update(ENTRY.read_bytes())
        except OSError:
            pass
    roots = (model_dir() / "aether_shaders", PACKAGE_ROOT / "ui" / "persona_q3d" / "bloom")
    for root in roots:
        if not root.is_dir():
            continue
        files = sorted(p for p in root.iterdir() if p.is_file() and p.suffix in (".vert", ".frag"))
        for p in files:
            h.update(p.name.encode("utf-8"))
            try:
                h.update(p.read_bytes())
            except OSError:
                continue
    return h.hexdigest()[:12]


def pipeline_cache_key() -> str:
    from PySide6.QtCore import qVersion

    backend = os.environ.get("ARELIS_QT_RHI") or os.environ.get("QSG_RHI_BACKEND") or "default"
    return (
        f"{_PIPELINE_CACHE_FORMAT}|qt{qVersion()}|{sys.platform}"
        f"|{backend}|{_shader_fingerprint()}"
    )


def _use_pipeline_cache(view: Any) -> tuple[Path, str]:
    """Point her window's QRhi at the cache file; a stale key (other Qt, backend) is ignored."""
    path = _attr("pipeline_cache_path", pipeline_cache_path)()
    key = path.with_suffix(".key")
    cfg = view.graphicsConfiguration()
    cfg.setAutomaticPipelineCache(False)
    expected = _attr("pipeline_cache_key", pipeline_cache_key)()
    try:
        fresh = path.is_file() and key.read_text(encoding="utf-8") == expected
    except OSError:
        fresh = False
    if fresh:
        cfg.setPipelineCacheLoadFile(str(path))
    cfg.setPipelineCacheSaveFile(str(path))  # also asks QRhi to collect the data
    view.setGraphicsConfiguration(cfg)
    return path, expected


def _saved_user_env(name: str) -> str:
    """Windows: the value saved under HKCU\\Environment, or "".

    A user variable set after Explorer started is in the registry but not in what Explorer
    hands a desktop-icon launch until the next sign-in (or a settings broadcast Explorer
    missed). That is how the Arelis (dev) icon ran the web host with
    ARELIS_AVATAR_ENGINE=qq3d set.
    """
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return str(value)


def engine_choice() -> tuple[str, str]:
    """(engine, source): 'qq3d' or 'web', and 'flag', 'env', 'user-env' or 'default'.

    --avatar-engine sets the variable (source 'flag'). Unset in the process, the saved user
    variable decides, so a stale launcher environment cannot pick the web host.
    """
    raw = os.environ.get(ENGINE_ENV, "")
    if raw.strip():
        # The marker counts only while it names the value it was written with.
        mark, _, value = os.environ.get(_ENGINE_SOURCE_ENV, "").partition(":")
        source = mark if mark and value == raw else "env"
    else:
        raw = _attr("_saved_user_env", _saved_user_env)(ENGINE_ENV).strip()
        source = "user-env" if raw else "default"
        raw = raw or "qq3d"
        # Read the registry once: later calls (layout asks often) and children see it.
        os.environ[ENGINE_ENV] = raw
        os.environ[_ENGINE_SOURCE_ENV] = f"{source}:{raw}"
    return ("web" if raw.strip().lower() == "web" else "qq3d"), source


def engine() -> str:
    """'qq3d' (the default) or 'web' (ARELIS_AVATAR_ENGINE=web)."""
    return engine_choice()[0]


def log_engine_choice(theme: str) -> None:
    """One startup INFO line: the engine, why, and the reason for any fallback to web."""
    eng, source = engine_choice()
    room = (theme or "").strip().lower()
    log = logging.getLogger("arelis.avatar")
    if eng != "qq3d":
        log.info("[avatar] engine=web source=%s room=%s", source, room)
        return
    if room not in _attr("ROOMS", ROOMS):
        log.info(
            "[avatar] engine=web source=%s room=%s fallback='qq3d does not host this room'",
            source, room,
        )
        return
    origin, folder = model_source()
    why = _attr("unavailable_reason", unavailable_reason)()
    if why is not None:
        log.info(
            "[avatar] engine=qq3d source=%s room=%s model=%s dir=%r unavailable=%r",
            source, room, origin, str(folder), why,
        )
        return
    log.info(
        "[avatar] engine=qq3d source=%s room=%s model=%s dir=%r", source, room, origin, str(folder)
    )
    install_model_in_background()


def wanted(theme: str) -> bool:
    """Quick 3D hosts her only in the rooms it has landed in (ROOMS)."""
    return engine() == "qq3d" and (theme or "").strip().lower() in _attr("ROOMS", ROOMS)


def surface_format():
    """The default surface format her see-through hub needs, or None (web engine).

    Her render thread asks for the same format on its own window; the default
    keeps every other Quick surface in step with it. Call after the QApplication exists (the
    ideal format needs it) and before the first window.
    """
    if engine() != "qq3d":
        return None
    from PySide6.QtGui import QSurfaceFormat

    try:
        from PySide6.QtQuick3D import QQuick3D
    except Exception:
        return None  # unavailable_reason says why, once the panel starts
    fmt = QQuick3D.idealSurfaceFormat()
    fmt.setAlphaBufferSize(8)
    QSurfaceFormat.setDefaultFormat(fmt)
    return fmt


def app_model_dir() -> Path:
    """Where the app keeps her model: user_data_dir()/avatar/qq3d, as the installer lays it out."""
    return _attr("user_data_dir", user_data_dir)() / "avatar" / "qq3d"


def bundled_model_dir() -> Path:
    """Her model as committed with the package (arelis/assets/qq3d), the last resort."""
    return _attr("BUNDLED_DIR", BUNDLED_DIR)


def override_dir() -> Path | None:
    """ARELIS_AVATAR_QQ3D_DIR from the process, else the saved Windows user variable, or None."""
    saved = _attr("_saved_user_env", _saved_user_env)
    raw = os.environ.get(DIR_ENV, "").strip() or saved(DIR_ENV).strip()
    return Path(raw).expanduser() if raw else None


def _has_model(folder: Path | None) -> bool:
    if folder is None:
        return False
    return (folder / LOOK_FILE).is_file() or (folder / MODEL_FILE).is_file()


def model_source() -> tuple[str, Path]:
    """Where her model is read from: ('app', dir), ('override', dir) or ('bundled', dir).

    The app folder wins when it holds a model, then ARELIS_AVATAR_QQ3D_DIR (process or
    saved user variable) when it holds one, then the model bundled with the package.
    """
    app = app_model_dir()
    if _has_model(app):
        return "app", app
    other = override_dir()
    if other is not None and _has_model(other):
        return "override", other
    return "bundled", bundled_model_dir()


def model_dir() -> Path:
    return model_source()[1]


def install_model() -> Path | None:
    """Copy the override model into the app folder when the app folder has none; returns the copy.

    The port (tools/avatar_q3d_export.py, convert.py, port.py) needs headless Chrome with
    playwright, balsam and ellah-anim.glb, which a user PC does not have, so the app does not
    build the model from ellah.glb; it adopts a built one. The copy goes to a sibling temp
    folder and is renamed into place, so a half copy is never taken for a model.
    """
    import shutil
    import tempfile

    app = app_model_dir()
    src = override_dir()
    if src is None or _has_model(app) or not _has_model(src) or src.resolve() == app.resolve():
        return None
    log = logging.getLogger("arelis.avatar")
    app.parent.mkdir(parents=True, exist_ok=True)
    # A unique temp folder per start: two starts at once never share or wipe a half copy.
    tmp = Path(tempfile.mkdtemp(prefix=app.name + ".installing-", dir=app.parent))
    try:
        shutil.copytree(
            src, tmp, ignore=shutil.ignore_patterns("pipeline.cache"), dirs_exist_ok=True
        )
        if app.exists():  # a folder with no model in it (a pipeline cache, say): keep its files
            for item in app.iterdir():  # copied, not moved, so a failure below loses nothing
                if (tmp / item.name).exists():
                    continue
                if item.is_dir():
                    shutil.copytree(item, tmp / item.name)
                else:
                    shutil.copy2(item, tmp / item.name)
        if _has_model(app) or not _has_model(tmp):  # another start won, or the copy is short
            shutil.rmtree(tmp, ignore_errors=True)
            return app if _has_model(app) else None
        if app.exists():
            shutil.rmtree(app)
        tmp.rename(app)
    except OSError as exc:
        log.error("[avatar] qq3d model copy from %s to %s failed: %s", src, app, exc)
        shutil.rmtree(tmp, ignore_errors=True)
        return app if _has_model(app) else None
    log.info("[avatar] qq3d model copied from %s to %s", src, app)
    return app


def install_model_in_background() -> None:
    """Run install_model off the GUI thread; this start draws from the override meanwhile."""
    import threading

    if model_source()[0] == "override":
        threading.Thread(target=install_model, name="qq3d-model-copy", daemon=True).start()


def model_path() -> Path:
    """Her look (LOOK_FILE, the aether port) when it is there, else the plain balsam model.

    The plain model has PrincipledMaterials lit by the stand-in lights; under the look's
    bloom and linear tonemap it reads as a white blown-out figure, so it is only a fallback.
    """
    look = model_dir() / LOOK_FILE
    return look if look.is_file() else model_dir() / MODEL_FILE


def clips_path() -> Path:
    """Her body clips: balsam writes them to animations/ beside the model."""
    return model_dir() / "animations"


def check_clips() -> bool:
    """True when the clips are there; else one ERROR line naming where they must go."""
    path = clips_path()
    if path.is_dir() and any(path.iterdir()):
        return True
    logging.getLogger("arelis.avatar").error("[avatar] clips missing at %s", path)
    return False


# Quoted file names: "meshes/x.mesh", "animations/x.qad", "aether_shaders/L3.vert",
# resolvedUrl("aether_scene/g3").
_REF = re.compile(r'"((?:file:|/|[A-Za-z]:|[\w.-]+/)[^"\n]*)"')


def missing_files(model: Path) -> list[Path]:
    """Every file the model QML names (meshes, maps, clips, shaders, geometry) that is missing.

    Relative names resolve against the model's folder, as QML does. An absolute path baked in on
    another machine (gate 1: /workspace/... on Windows) is reported as missing too.
    """
    if not model.is_file():
        return [model]
    out: list[Path] = []
    seen: set[str] = set()
    for ref in _REF.findall(model.read_text(encoding="utf-8", errors="replace")):
        if ref in seen or ref.startswith("qrc:"):
            continue
        seen.add(ref)
        if ref.startswith("file:"):
            ref = QUrl(ref).toLocalFile()
        path = Path(ref) if Path(ref).is_absolute() else model.parent / ref
        # LayerGeometry and its morphs name a buffer prefix (".../g3"): its files are g3_*.bin.
        if path.suffix == "" and any(path.parent.glob(path.name + "_*.bin")):
            continue
        if not path.exists():
            out.append(path)
    return out


def model_error() -> str | None:
    """Why her model cannot draw (no model, files or clips), logged as an ERROR, or None."""
    log = logging.getLogger("arelis.avatar")
    model = model_path()
    if not model.is_file():
        searched = [model_dir() / LOOK_FILE, model_dir() / MODEL_FILE]
        log.error(
            "[avatar] qq3d model missing: searched %s (data folder %s, override %s=%s)",
            ", ".join(str(p) for p in searched),
            _attr("user_data_dir", user_data_dir)(),
            DIR_ENV,
            override_dir(),
        )
        return f"no model at {searched[0]}"
    if not check_clips():
        return f"no clips at {clips_path()}"
    gone = missing_files(model)
    if gone:
        log.error(
            "[avatar] qq3d model %s: %d files it names are missing, first: %s",
            model, len(gone), ", ".join(str(p) for p in gone[:5]),
        )
        return f"model files missing ({len(gone)}), first {gone[0]}"
    return None


def unavailable_reason() -> str | None:
    """Why the Quick 3D avatar cannot start, or None when it may try."""
    if os.environ.get("ARELIS_WEB_AVATAR", "1").strip().lower() in _OFF:
        return "turned off by ARELIS_WEB_AVATAR"
    why = model_error()
    if why is not None:
        return why
    if not ENTRY.is_file():
        return "scene files missing"
    try:
        from PySide6.QtQuick import QQuickRenderControl  # noqa: F401
        from PySide6.QtQuick3D import QQuick3D  # noqa: F401
    except Exception as exc:
        return f"QtQuick3D unavailable: {exc}"
    return None


def theme_props() -> dict[str, object]:
    """The room as the scene sees it: tint, colours and backdrop."""
    from arelis.ui.persona_face.web_avatar import backdrop_color
    from arelis.ui.persona_stage import figure_scale, figure_x
    from arelis.ui.theme import active_theme, color
    from arelis.ui.void_idle import aether_hue_shift

    return {
        "tint": float(aether_hue_shift()),
        "accent": color("accent"),
        "bg": color("bg0"),
        "text": color("text"),
        "backdrop": backdrop_color(),
        "figureX": figure_x(active_theme()),
        "figureScale": figure_scale(active_theme()),
    }
