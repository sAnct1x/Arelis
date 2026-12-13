"""Command-line builder, model/mmproj/template lookup, and CPU headroom helpers."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

import httpx

from arelis.llm.legacy import SHIPPED_GGUF_NAME

log = logging.getLogger(__name__)

MODEL_FILENAME = SHIPPED_GGUF_NAME
MMPROJ_FILENAME = "mmproj-Qwen3.6-35B-A3B-Q8_0.gguf"
TEMPLATE_FILENAME = "qwen36_35b_insys.jinja"
_CACHE_DEPTH = 5

HEADROOM_KEY = "avatar_headroom"
HEADROOM_SPARE_CORES = 2
_LOAD_MODES = frozenset({"auto", "none", "mmap", "mlock", "mmap+mlock", "dio"})


def _ll_mod() -> Any:
    return sys.modules.get("arelis.llm.llama_launch")


def mmproj_for(model: Path) -> Path:
    """Q8 projector next to the model GGUF. Same directory, no second store."""
    return model.parent / MMPROJ_FILENAME


def _config_str(section: dict[str, Any], key: str, default: str = "") -> str:
    raw = section.get(key)
    if raw is None or isinstance(raw, bool):
        return default
    text = str(raw).strip()
    return text if text else default


def _config_override_tensors(lc: dict[str, Any]) -> list[str]:
    raw = lc.get("override_tensor")
    if raw is None or isinstance(raw, bool):
        return []
    if isinstance(raw, str):
        text = raw.strip()
        return [text] if text else []
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for item in raw:
            text = str(item or "").strip()
            if text:
                out.append(text)
        return out
    return []


def locate_mmproj(config: dict[str, Any], model: Path) -> Path:
    """Configured mmproj path, or the shipped Q8 projector beside the model."""
    lc = config.get("llamacpp") if isinstance(config, dict) else None
    explicit = _config_str(lc, "mmproj") if isinstance(lc, dict) else ""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_absolute():
            path = model.parent / path
        return path.resolve()
    return mmproj_for(model).resolve()


def _config_int(section: dict[str, Any], key: str, default: int) -> int:
    raw = section.get(key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value <= 0:
        return default
    return value


def _config_load_mode(lc: dict[str, Any]) -> str | None:
    if "load_mode" not in lc:
        return None
    raw = lc.get("load_mode")
    if raw is False or raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    mode = str(raw).strip().lower()
    if mode in _LOAD_MODES:
        return mode
    log.warning("Ignoring unknown llamacpp.load_mode %r", raw)
    return None


def headroom_threads(physical: int | None = None) -> int:
    """llama-server threads that leave two physical cores for the GUI and her render thread.

    During generation llama-server keeps every core busy, so the GUI and render threads
    are scheduled late (Atria frametrace: frames over 33 ms went from 3% idle to 17-27%
    while generating, with only 4-12 ms of render work per frame).
    """
    if physical is None:
        mod = _ll_mod()
        phys_fn = getattr(mod, "_physical_cores", _physical_cores) if mod else _physical_cores
        physical = int(phys_fn())
    return max(1, int(physical or 1) - HEADROOM_SPARE_CORES)


def _physical_cores() -> int:
    try:
        import psutil  # type: ignore

        count = psutil.cpu_count(logical=False)
    except ImportError:
        count = None
    if not count:
        logical = os.cpu_count() or 2
        count = max(1, logical // 2)
    return int(count)


def headroom_on(config: dict[str, Any] | None) -> bool:
    """``llamacpp.avatar_headroom``: on unless set to false."""
    lc = config.get("llamacpp") if isinstance(config, dict) else None
    return not (isinstance(lc, dict) and lc.get(HEADROOM_KEY) is False)


def llama_server_args(
    *,
    binary: str,
    model: str,
    mmproj: str,
    template: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8080,
    config: dict[str, Any] | None = None,
) -> list[str]:
    """Argv for the 35B server. This is the only place those flags are built.

    ``--n-cpu-moe``, ``-c``, and ``-ub`` come from config when set. Same
    defaults for Q3 and Q4: 32, 32768, 512. Q3 setup pins catalog ubatch 2048.
    """
    lc = config.get("llamacpp") if isinstance(config, dict) else None
    if not isinstance(lc, dict):
        lc = {}
    ctx = _config_int(lc, "default_cap", 32768)
    n_cpu_moe = _config_int(lc, "n_cpu_moe", 32)
    ubatch = _config_int(lc, "ubatch", 512)
    raw_fa = lc.get("flash_attn")
    if raw_fa is True:
        flash_attn = "on"
    elif raw_fa is False or raw_fa is None:
        flash_attn = "off"
    else:
        flash_attn = str(raw_fa).strip().lower()
        if flash_attn not in {"on", "off", "auto"}:
            flash_attn = "off"
    cache_k = _config_str(lc, "cache_type_k", "f16")
    cache_v = _config_str(lc, "cache_type_v", "f16")
    args = [
        binary,
        "-m",
        model,
        "--mmproj",
        mmproj,
        "-ngl",
        "99",
        "-fa",
        flash_attn,
        "-c",
        str(ctx),
        "-np",
        "1",
        "--n-cpu-moe",
        str(n_cpu_moe),
        # 512 was measured on the target machine. 1024 used 11.88 GB
        # at peak, over the 11.2 GB memory budget.
        # Q3 was measured at -ub 2048: prompt 2.2x faster than 512,
        # same generation speed, lower VRAM (short prompt).
        "-ub",
        str(ubatch),
        "-b",
        "4096",
        "--cache-type-k",
        cache_k,
        "--cache-type-v",
        cache_v,
        "--image-max-tokens",
        "1024",
        "--jinja",
    ]
    for ot in _config_override_tensors(lc):
        args.extend(["-ot", ot])
    spec_type = _config_str(lc, "spec_type")
    if spec_type:
        args.extend(["--spec-type", spec_type])
    spec_n_max = _config_int(lc, "spec_draft_n_max", 0)
    if spec_n_max > 0:
        args.extend(["--spec-draft-n-max", str(spec_n_max)])
    moe_cache_mib = _config_int(lc, "moe_cache_mib", 0)
    if moe_cache_mib > 0:
        args.extend(["--moe-cache-mib", str(moe_cache_mib)])
    if template:
        # --jinja has to come first or llama-server ignores the file.
        args.extend(["--chat-template-file", template])
    mod = _ll_mod()
    headroom_check = getattr(mod, "headroom_on", headroom_on) if mod else headroom_on
    threads_fn = (
        getattr(mod, "headroom_threads", headroom_threads) if mod else headroom_threads
    )
    if headroom_check(config):
        # _spawn also starts the server at below normal priority when --threads is set.
        args.extend(["--threads", str(threads_fn())])
    load_mode = _config_load_mode(lc)
    if load_mode:
        args.extend(["--load-mode", load_mode])
    # Slot save/restore after a picture. Replayed commands are not rewritten.
    if mod is not None and hasattr(mod, "slot_save_dir"):
        slot_dir = mod.slot_save_dir()
    else:
        from arelis.llm.llama_launch_slots import slot_save_dir

        slot_dir = slot_save_dir()
    args.extend(["--slot-save-path", str(slot_dir)])
    args.extend(["--host", host, "--port", str(port)])
    return args


def launch_args_for(config: dict[str, Any] | None) -> list[str] | None:
    """Args for the configured 35B, or None when the weights are not on disk."""
    try:
        return _launch_args_for(config or {})
    except OSError as exc:
        log.warning("Could not build llama-server args: %s", exc)
        return None


def _launch_args_for(config: dict[str, Any]) -> list[str] | None:
    mod = _ll_mod()
    locate_model = (
        getattr(mod, "locate_model_gguf", locate_model_gguf) if mod else locate_model_gguf
    )
    model = locate_model(config)
    if model is None:
        return None
    model = model.resolve()
    locate_tpl = getattr(mod, "locate_template", locate_template) if mod else locate_template
    template_path = locate_tpl(config, model)
    lc = config.get("llamacpp") or {}
    listen_fn = getattr(mod, "_listen", _listen) if mod else _listen
    host, port = listen_fn(str(lc.get("base_url") or "http://127.0.0.1:8080"))
    bin_fn = getattr(mod, "_binary", _binary) if mod else _binary
    mmproj_fn = getattr(mod, "locate_mmproj", locate_mmproj) if mod else locate_mmproj
    args_fn = getattr(mod, "llama_server_args", llama_server_args) if mod else llama_server_args
    return cast(
        list[str],
        args_fn(
            binary=bin_fn(config),
            model=str(model),
            mmproj=str(mmproj_fn(config, model)),
            template=str(template_path.resolve()) if template_path else None,
            host=host,
            port=port,
            config=config,
        ),
    )


def locate_model_gguf(config: dict[str, Any]) -> Path | None:
    """The UD-Q4_K_M file, from config or the same folders other weights use."""
    lc = config.get("llamacpp") or {}
    explicit = str(lc.get("model") or "").strip()
    if not explicit:
        return _find_weight(MODEL_FILENAME)
    path = Path(explicit).expanduser()
    if path.is_file():
        return path
    if path.is_absolute():
        return None
    found = _find_relative(path)
    if found is not None:
        return found
    if path.parent == Path("."):
        return _find_weight(path.name)
    return None


def _model_roots() -> list[Path]:
    """Folders that hold a bare GGUF name. The installed profile is included."""
    from arelis.paths import models_dir, published_data_dir

    roots = [models_dir()]
    published = published_data_dir()
    if published is not None:
        extra = published / "models"
        if extra not in roots:
            roots.append(extra)
    return roots


def _find_weight(name: str) -> Path | None:
    """One file name in the model folder, its llm subfolder, or the cache."""
    for folder in _model_roots():
        for candidate in (folder / name, folder / "llm" / name):
            if candidate.is_file():
                return candidate
    mod = _ll_mod()
    cache_fn = getattr(mod, "_cache_roots", _cache_roots) if mod else _cache_roots
    for root in cache_fn():
        found = _find_named(root, name)
        if found is not None:
            return found
    return None


def _find_relative(path: Path) -> Path | None:
    """A relative model path, from the data dir rather than the working dir."""
    from arelis.paths import published_data_dir, user_data_dir

    bases = [user_data_dir()]
    published = published_data_dir()
    if published is not None:
        bases.append(published)
    for base in bases:
        candidate = base / path
        if candidate.is_file():
            return candidate
    parts = path.parts
    if len(parts) > 1 and parts[0] == "models":
        return _find_weight(str(Path(*parts[1:])))
    return None


def mmproj_beside_running_server(config: dict[str, Any]) -> bool:
    """Picture file next to the GGUF a live llama-server already loaded."""
    lc = config.get("llamacpp") or {}
    explicit = str(lc.get("model") or "").strip()
    if explicit and Path(explicit).expanduser().is_absolute():
        return False
    base = str(lc.get("base_url") or "").strip()
    if not base:
        return False
    url = base.rstrip("/") + "/props"
    try:
        response = httpx.get(url, timeout=0.4, follow_redirects=False)
    except httpx.HTTPError:
        return False
    if response.status_code >= 400:
        return False
    try:
        payload = response.json()
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    raw = str(payload.get("model_path") or "").strip()
    if not raw:
        return False
    model = Path(raw).expanduser()
    if not model.is_file():
        return False
    return mmproj_for(model).is_file()


def locate_template(config: dict[str, Any], model: Path) -> Path | None:
    """Patched jinja beside the weights, or the path already set in config."""
    lc = config.get("llamacpp") or {}
    raw = lc.get("template")
    if raw is False:
        return None
    explicit = str(raw or "").strip()
    if explicit.lower() in {"none", "off"}:
        return None
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path
    sibling = model.parent / TEMPLATE_FILENAME
    if sibling.is_file():
        return sibling
    return None


def _binary(config: dict[str, Any]) -> str:
    lc = config.get("llamacpp") or {}
    explicit = str(lc.get("binary") or "").strip()
    if explicit:
        return explicit
    found = shutil.which("llama-server")
    return found or "llama-server"


def _listen(base_url: str) -> tuple[str, int]:
    parsed = urlparse((base_url or "").strip() or "http://127.0.0.1:8080")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8080
    return host, port


def _cache_roots() -> list[Path]:
    roots: list[Path] = []
    env = os.environ.get("LLAMA_CACHE", "").strip()
    if env:
        roots.append(Path(env).expanduser())
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        roots.append(Path(local) / "llama.cpp")
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        roots.append(Path(xdg).expanduser() / "llama.cpp")
    else:
        roots.append(Path.home() / ".cache" / "llama.cpp")
    return roots


def _find_named(root: Path, name: str, max_depth: int = _CACHE_DEPTH) -> Path | None:
    if not root.is_dir():
        return None
    base = root.resolve()
    for dirpath, dirnames, filenames in os.walk(base):
        depth = len(Path(dirpath).relative_to(base).parts)
        if depth >= max_depth:
            dirnames[:] = []
        if name in filenames:
            return Path(dirpath) / name
    return None


def _flag_value(args: list[str], flag: str) -> str | None:
    try:
        index = args.index(flag)
    except ValueError:
        return None
    if index + 1 >= len(args):
        return None
    return args[index + 1]
