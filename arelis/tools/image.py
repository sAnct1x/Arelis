from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import httpx

from arelis.paths import display_path
from arelis.tools.base import ToolResult
from arelis.tools.comfy_client import (
    ASPECT_RATIOS,
    DEFAULT_CHECKPOINT,
    DEFAULT_NEGATIVE,
    STYLE_PRESETS,
    apply_style,
    clamp_size,
    fetch_image,
    img2img_workflow,
    inpaint_workflow,
    list_checkpoints,
    long_edge_for,
    pick_checkpoint,
    queue_workflow,
    size_for_aspect,
    snap_px,
    txt2img_workflow,
    upload_image,
    wait_for_image,
)
from arelis.tools.comfy_lifecycle import (
    comfy_is_healthy,
    discover_comfy,
    ensure_comfy_running,
    schedule_comfy_idle_stop,
)
from arelis.tools.image_comfy import run_comfy_job
from arelis.tools.image_copy import image_progress_line
from arelis.tools.image_masks import (
    MASK_REGIONS,
    OUTPAINT_DIRS,
    REMBG_MISSING,
    _mask_rgb_bytes,
    _png_bytes,
    _prepare_img2img_bytes,
    clamp_n,
    mask_from_box,
    mask_from_region,
    pad_for_outpaint,
    rembg_cut,
    upscale_png,
)
from arelis.tools.image_meta import write_sidecar
from arelis.tools.image_sdcpp import run_sdcpp_job
from arelis.tools.sdcpp import (
    NOT_WINDOWS,
    NOT_YET,
    STOPPED,
    GenerationCancelledError,
    command_from_config,
    default_size,
    ensure_files,
    resolve_backend,
    run_cli,
    sdcpp_cfg,
)
from arelis.workspace import WorkspaceRoots

# Seeds are drawn from this range so a run is reproducible: the value used is
# echoed back in ToolResult.data, and passing it again as the seed argument
# reproduces the image. 2**31 keeps it inside what ComfyUI accepts.
_SEED_SPACE = 2**31

# Kept as a name the error text and older notes still point at. The live
# tool builds a workflow per call so size / style / img2img can change.
DEFAULT_WORKFLOW = txt2img_workflow(
    prompt="PROMPT",
    negative="ugly, blurry",
    width=512,
    height=512,
    seed=0,
    checkpoint=DEFAULT_CHECKPOINT,
    steps=20,
    cfg=7,
)

__all__ = [
    "ASPECT_RATIOS",
    "DEFAULT_CHECKPOINT",
    "DEFAULT_NEGATIVE",
    "DEFAULT_WORKFLOW",
    "MASK_REGIONS",
    "NOT_WINDOWS",
    "NOT_YET",
    "OUTPAINT_DIRS",
    "REMBG_MISSING",
    "STOPPED",
    "STYLE_PRESETS",
    "_SEED_SPACE",
    "GenerationCancelledError",
    "ImageTool",
    "_bind_progress_loop",
    "_mask_rgb_bytes",
    "_png_bytes",
    "_prepare_img2img_bytes",
    "apply_style",
    "clamp_n",
    "clamp_size",
    "comfy_is_healthy",
    "command_from_config",
    "default_size",
    "discover_comfy",
    "ensure_comfy_running",
    "ensure_files",
    "fetch_image",
    "image_progress_line",
    "img2img_workflow",
    "inpaint_workflow",
    "list_checkpoints",
    "long_edge_for",
    "mask_from_box",
    "mask_from_region",
    "pad_for_outpaint",
    "pick_checkpoint",
    "queue_workflow",
    "rembg_cut",
    "resolve_backend",
    "run_cli",
    "schedule_comfy_idle_stop",
    "schedule_image_progress",
    "sdcpp_cfg",
    "size_for_aspect",
    "snap_px",
    "txt2img_workflow",
    "upload_image",
    "upscale_png",
    "wait_for_image",
    "write_sidecar",
]


class ImageTool:
    name = "image"
    description = (
        "Generate pixels via local ComfyUI, or restyle an existing image "
        "(img2img) when you pass path. "
        "A discoverable local ComfyUI install is started on the first call. "
        "The finished file is saved. "
        "Args: prompt; optional negative/width/height/seed/aspect/style/steps/cfg; "
        "n (1–4 variations, different seeds); upscale=2 (LANCZOS 2×); "
        "path + optional denoise to restyle; "
        "mask_region or mask_box to inpaint; outpaint to grow a side; "
        "remove_background (needs rembg). "
        "aspect is square, landscape, portrait, 16:9, 9:16, 4:3, 3:2, 21:9. "
        "style is photoreal, illustration, anime, watercolor, oil, sketch, cinematic. "
        "This cannot do an exact resize, crop, rotate, or text overlay, those have "
        "a right answer and belong on image_edit. Using this to 'resize' a file "
        "returns a different picture. To look at one use vision."
    )
    risk = "side_effect"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "Positive image prompt"},
            "negative": {"type": "string", "description": "Negative prompt"},
            "width": {"type": "integer", "description": "Width in pixels"},
            "height": {"type": "integer", "description": "Height in pixels"},
            "aspect": {
                "type": "string",
                "enum": sorted(ASPECT_RATIOS),
                "description": "Named shape. Ignored when width and height are given.",
            },
            "style": {
                "type": "string",
                "enum": sorted(STYLE_PRESETS),
                "description": "Look to fold into the prompt.",
            },
            "seed": {"type": "integer", "description": "Sampler seed"},
            "steps": {"type": "integer", "description": "Sampler steps (default from config)."},
            "cfg": {"type": "number", "description": "Classifier-free guidance."},
            "n": {
                "type": "integer",
                "description": "Variations (1–4). Sequential jobs, different seeds.",
            },
            "upscale": {
                "type": "integer",
                "enum": [2],
                "description": "2 = Pillow LANCZOS 2× on each result. No extra model.",
            },
            "path": {
                "type": "string",
                "description": (
                    "Existing local image to restyle (img2img), inpaint, or outpaint. "
                    "Required for 'make this look like a watercolor' / 'in the style of'."
                ),
            },
            "denoise": {
                "type": "number",
                "description": (
                    "How far img2img/inpaint may wander from the source. 0.35 keeps the "
                    "composition, 0.55 is a restyle, 0.75 is the inpaint default."
                ),
            },
            "mask_region": {
                "type": "string",
                "enum": list(MASK_REGIONS),
                "description": "Inpaint this side or the center (white=change).",
            },
            "mask_box": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 4,
                "maxItems": 4,
                "description": "Inpaint box [x, y, w, h] in source pixels.",
            },
            "outpaint": {
                "type": "string",
                "enum": list(OUTPAINT_DIRS),
                "description": "Grow the canvas on this side (or all) and inpaint the pad.",
            },
            "remove_background": {
                "type": "boolean",
                "description": "Cut the background (needs rembg). PNG with alpha.",
            },
        },
        "required": ["prompt"],
    }

    def __init__(
        self,
        comfy_url: str,
        output_dir: str,
        *,
        # Starting a program on someone's machine is not a thing to do by
        # omission. The shipped config says false; discovering a Comfy folder
        # is the other grant.
        auto_start: bool = False,
        launch_command: str = "",
        launch_cwd: str = "",
        startup_timeout_s: float = 120.0,
        workspace: WorkspaceRoots | None = None,
        checkpoint: str = "",
        default_width: int = 768,
        default_height: int = 768,
        steps: int = 25,
        cfg: float = 7.0,
        sampler: str = "euler",
        default_n: int = 1,
        on_progress: Any = None,
        backend: str = "sdcpp",
        config: dict[str, Any] | None = None,
    ) -> None:
        self.comfy_url = comfy_url.rstrip("/")
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.auto_start = auto_start
        self.launch_command = launch_command
        self.launch_cwd = launch_cwd
        self.startup_timeout_s = startup_timeout_s
        self.workspace = workspace
        self.checkpoint = (checkpoint or "").strip()
        self.default_width = int(default_width)
        self.default_height = int(default_height)
        self.steps = int(steps)
        self.cfg = float(cfg)
        self.sampler = (sampler or "euler").strip() or "euler"
        self.default_n = clamp_n(default_n, 1)
        self._on_progress = on_progress
        self.backend = resolve_backend(backend)
        self._config = config
        self.is_cancelled: Any = None

    def set_progress(self, fn: Any) -> None:
        """Optional ``fn(line)`` for the composer shimmer while Comfy samples."""
        self._on_progress = fn

    def _note(self, line: str) -> None:
        cb = self._on_progress
        if cb is None:
            return
        try:
            cb(line)
        except Exception:
            pass

    def _resolve_source(self, path_str: str) -> Path:
        from arelis.tools.image_io import resolve_image

        return resolve_image(self.workspace, path_str)

    def _resolve_size(
        self,
        kwargs: dict[str, Any],
        checkpoint: str,
        source: Path | None,
    ) -> tuple[int, int]:
        width = kwargs.get("width")
        height = kwargs.get("height")
        if width is not None or height is not None:
            if width is None or height is None:
                raise ValueError(
                    "Give both width and height, or an aspect. A single "
                    "dimension is ambiguous."
                )
            return clamp_size(int(width), int(height))
        aspect = str(kwargs.get("aspect") or "").strip()
        edge = long_edge_for(checkpoint)
        if aspect:
            return size_for_aspect(aspect, edge)
        if source is not None:
            from PIL import Image

            with Image.open(source) as opened:
                src_w, src_h = opened.size
            scale = min(1.0, edge / float(max(src_w, src_h)))
            return clamp_size(
                snap_px(round(src_w * scale)),
                snap_px(round(src_h * scale)),
            )
        return clamp_size(self.default_width, self.default_height)

    def _launch_target(self) -> tuple[str, bool]:
        cwd = (self.launch_cwd or "").strip()
        if cwd:
            return cwd, self.auto_start
        found = discover_comfy()
        if found is not None:
            return str(found), True
        return "", self.auto_start

    async def _upload_bytes(
        self, client: httpx.AsyncClient, data: bytes, name: str
    ) -> str:
        tmp = self.output_dir / name
        tmp.write_bytes(data)
        try:
            return await upload_image(client, self.comfy_url, tmp)
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def _write_meta(
        self,
        local_path: Path,
        *,
        prompt: str,
        negative: str,
        seed: int,
        checkpoint: str,
        width: int,
        height: int,
        style: str,
        mode: str,
        source: str,
        denoise: float,
        n: int,
    ) -> None:
        write_sidecar(
            local_path,
            prompt=prompt,
            negative=negative,
            seed=seed,
            checkpoint=checkpoint,
            width=width,
            height=height,
            style=style,
            mode=mode,
            source=source,
            denoise=denoise,
            n=n,
        )

    def _finish_pixels(
        self,
        local_path: Path,
        *,
        upscale: bool,
        remove_bg: bool,
    ) -> tuple[Path, int, int]:
        if upscale:
            local_path = upscale_png(local_path, 2)
        if remove_bg:
            local_path = rembg_cut(local_path)
        from PIL import Image

        with Image.open(local_path) as opened:
            width, height = opened.size
        return local_path, width, height

    def _cancelled(self) -> bool:
        probe = getattr(self, "is_cancelled", None)
        if probe is None:
            return False
        try:
            return bool(probe())
        except Exception:
            # A broken cancel hook must not crash the picture job.
            return False

    def _comfy_configured(self) -> bool:
        """True when a ComfyUI install or server is actually set up."""
        if self.backend == "comfy":
            return True
        if (self.launch_cwd or "").strip():
            return True
        if discover_comfy() is not None:
            return True
        try:
            if comfy_is_healthy(self.comfy_url, timeout_s=1.0):
                return True
        except Exception:
            # A down or unreachable Comfy URL is treated as not configured.
            return False
        return False

    def confirm_detail(self, args: dict[str, Any]) -> str:
        if self.backend != "sdcpp":
            return ""
        from arelis.tools.sdcpp import allow_detail

        return allow_detail(args, config=self._config)

    def _sdcpp_supported(self) -> bool:
        import sys

        return sys.platform == "win32"

    def _resolve_sdcpp_size(self, kwargs: dict[str, Any]) -> tuple[int, int]:
        width = kwargs.get("width")
        height = kwargs.get("height")
        if width is not None or height is not None:
            if width is None or height is None:
                raise ValueError(
                    "Give both width and height, or an aspect. A single "
                    "dimension is ambiguous."
                )
            return clamp_size(int(width), int(height))
        aspect = str(kwargs.get("aspect") or "").strip()
        default_w, default_h = default_size(self._config)
        if aspect:
            return size_for_aspect(aspect, max(default_w, default_h))
        return clamp_size(default_w, default_h)

    async def _run_sdcpp(
        self,
        kwargs: dict[str, Any],
        *,
        prompt: str,
        negative: str,
        seed: int,
        steps: int,
        cfg: float,
        style: str,
        n: int,
        upscale: bool,
        remove_bg: bool,
    ) -> ToolResult:
        return await run_sdcpp_job(
            self,
            kwargs,
            prompt=prompt,
            negative=negative,
            seed=seed,
            steps=steps,
            cfg=cfg,
            style=style,
            n=n,
            upscale=upscale,
            remove_bg=remove_bg,
        )

    async def run(self, **kwargs: Any) -> ToolResult:
        prompt = str(
            kwargs.get("prompt") or kwargs.get("description") or kwargs.get("text") or ""
        ).strip()
        if not prompt:
            return ToolResult(ok=False, output="Missing prompt")
        negative = str(kwargs.get("negative") or DEFAULT_NEGATIVE)
        seed = int(kwargs.get("seed", uuid.uuid4().int % _SEED_SPACE))
        steps = int(kwargs.get("steps") or self.steps)
        cfg_raw = kwargs.get("cfg")
        cfg = float(cfg_raw if cfg_raw is not None else self.cfg)
        style = str(kwargs.get("style") or "").strip()
        path_str = str(
            kwargs.get("path")
            or kwargs.get("image")
            or kwargs.get("source")
            or kwargs.get("file")
            or ""
        ).strip()
        denoise_raw = kwargs.get("denoise")
        n = clamp_n(kwargs.get("n"), self.default_n)
        upscale = int(kwargs.get("upscale") or 0) == 2
        remove_bg = bool(kwargs.get("remove_background"))
        mask_region = str(kwargs.get("mask_region") or "").strip().lower()
        outpaint = str(kwargs.get("outpaint") or "").strip().lower()
        mask_box = kwargs.get("mask_box")

        try:
            prompt, negative = apply_style(prompt, negative, style)
        except ValueError as exc:
            return ToolResult(ok=False, output=f"[fail:image] {exc}")

        source: Path | None = None
        if path_str:
            try:
                source = self._resolve_source(path_str)
            except (ValueError, PermissionError, FileNotFoundError) as exc:
                return ToolResult(ok=False, output=f"[fail:image] {exc}")

        if mask_box is not None and not isinstance(mask_box, (list, tuple)):
            return ToolResult(
                ok=False, output="[fail:image] mask_box must be [x, y, w, h]."
            )
        if mask_region and mask_region not in MASK_REGIONS:
            known = ", ".join(MASK_REGIONS)
            return ToolResult(
                ok=False,
                output=f"[fail:image] Unknown mask_region `{mask_region}`. Known: {known}.",
            )
        if outpaint and outpaint not in OUTPAINT_DIRS:
            known = ", ".join(OUTPAINT_DIRS)
            return ToolResult(
                ok=False,
                output=f"[fail:image] Unknown outpaint `{outpaint}`. Known: {known}.",
            )
        if (mask_region or mask_box is not None or outpaint) and source is None:
            return ToolResult(
                ok=False,
                output="[fail:image] Inpaint and outpaint need path= to the source image.",
            )
        if remove_bg:
            try:
                from rembg import remove as _rembg_probe
            except ImportError:
                return ToolResult(ok=False, output=REMBG_MISSING)
            del _rembg_probe

        rembg_only = (
            remove_bg
            and source is not None
            and not mask_region
            and mask_box is None
            and not outpaint
            and denoise_raw is None
            and not style
        )
        source_label = display_path(source) if source else ""

        if rembg_only:
            assert source is not None
            dest = self.output_dir / f"{source.stem}-nobg.png"
            dest.write_bytes(source.read_bytes())
            try:
                dest = rembg_cut(dest)
            except RuntimeError as exc:
                return ToolResult(ok=False, output=str(exc))
            from PIL import Image

            with Image.open(dest) as opened:
                width, height = opened.size
            self._write_meta(
                dest,
                prompt=prompt,
                negative=negative,
                seed=seed,
                checkpoint="",
                width=width,
                height=height,
                style=style,
                mode="remove_bg",
                source=source_label,
                denoise=0.0,
                n=1,
            )
            return ToolResult(
                ok=True,
                output=f"Background removed, saved to {dest}.",
                data={
                    "path": str(dest),
                    "paths": [str(dest)],
                    "seed": seed,
                    "width": width,
                    "height": height,
                    "style": style,
                    "source": source_label,
                    "mode": "remove_bg",
                    "n": 1,
                },
            )

        if source is not None:
            if not self._comfy_configured():
                return ToolResult(ok=False, output=f"[fail:image] {NOT_YET}")
        elif self.backend != "comfy":
            return await self._run_sdcpp(
                kwargs,
                prompt=prompt,
                negative=negative,
                seed=seed,
                steps=steps,
                cfg=cfg,
                style=style,
                n=n,
                upscale=upscale,
                remove_bg=remove_bg,
            )

        return await run_comfy_job(
            self,
            kwargs,
            prompt=prompt,
            negative=negative,
            seed=seed,
            steps=steps,
            cfg=cfg,
            style=style,
            source=source,
            source_label=source_label,
            denoise_raw=denoise_raw,
            n=n,
            upscale=upscale,
            remove_bg=remove_bg,
            mask_region=mask_region,
            outpaint=outpaint,
            mask_box=mask_box,
        )


# Set when a progress line is posted on the event loop, so a worker-thread
# resume line can still reach chat while llama-server is starting.
_progress_loop: Any = None


def _bind_progress_loop() -> None:
    """Remember the asyncio loop so lease status posted off-thread still lands."""
    global _progress_loop
    try:
        _progress_loop = asyncio.get_running_loop()
    except RuntimeError:
        pass


def schedule_image_progress(bus: Any, line: str) -> None:
    """Push pause wording to chat, or a composer shimmer for sampler lines."""
    import asyncio

    from arelis.core.events import Event, EventType
    from arelis.tools.gpu_lease import CHAT_PAUSED, CHAT_RESUMING

    if line in {CHAT_PAUSED, CHAT_RESUMING}:
        event = Event(EventType.REPLY_NOTE, {"message": line})
    else:
        event = Event(EventType.STATUS, {"message": line, "image_progress": True})

    def _queue(loop: asyncio.AbstractEventLoop) -> None:
        loop.create_task(bus.publish(event))

    global _progress_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = _progress_loop
        if loop is None or not loop.is_running():
            return
        try:
            loop.call_soon_threadsafe(_queue, loop)
        except RuntimeError:
            return
        return
    _progress_loop = loop
    _queue(loop)
