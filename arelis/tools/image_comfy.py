"""ComfyUI execution flow for ImageTool."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

import httpx

from arelis.paths import display_path
from arelis.tools.base import ToolResult
from arelis.tools.comfy_client import (
    DEFAULT_CHECKPOINT,
    clamp_size,
    fetch_image,
    img2img_workflow,
    inpaint_workflow,
    list_checkpoints,
    pick_checkpoint,
    queue_workflow,
    txt2img_workflow,
    wait_for_image,
)
from arelis.tools.comfy_lifecycle import ensure_comfy_running, schedule_comfy_idle_stop
from arelis.tools.image_copy import image_progress_line
from arelis.tools.image_masks import (
    _mask_rgb_bytes,
    _png_bytes,
    _prepare_img2img_bytes,
    mask_from_box,
    mask_from_region,
    pad_for_outpaint,
)

_SEED_SPACE = 2**31


def _img_attr(name: str, fallback: Any) -> Any:
    mod = sys.modules.get("arelis.tools.image")
    return getattr(mod, name, fallback) if mod is not None else fallback


async def run_comfy_job(
    tool: Any,
    kwargs: dict[str, Any],
    *,
    prompt: str,
    negative: str,
    seed: int,
    steps: int,
    cfg: float,
    style: str,
    source: Path | None,
    source_label: str,
    denoise_raw: Any,
    n: int,
    upscale: bool,
    remove_bg: bool,
    mask_region: str,
    outpaint: str,
    mask_box: Any,
) -> ToolResult:
    ensure_comfy_fn = _img_attr("ensure_comfy_running", ensure_comfy_running)
    list_ckpts_fn = _img_attr("list_checkpoints", list_checkpoints)
    pick_ckpt_fn = _img_attr("pick_checkpoint", pick_checkpoint)
    queue_wf_fn = _img_attr("queue_workflow", queue_workflow)
    wait_img_fn = _img_attr("wait_for_image", wait_for_image)
    fetch_img_fn = _img_attr("fetch_image", fetch_image)
    idle_stop_fn = _img_attr("schedule_comfy_idle_stop", schedule_comfy_idle_stop)
    txt2img_fn = _img_attr("txt2img_workflow", txt2img_workflow)
    img2img_fn = _img_attr("img2img_workflow", img2img_workflow)
    inpaint_fn = _img_attr("inpaint_workflow", inpaint_workflow)
    clamp_fn = _img_attr("clamp_size", clamp_size)
    progress_fn = _img_attr("image_progress_line", image_progress_line)

    launch_cwd, auto_start = tool._launch_target()
    try:
        boot_error = await ensure_comfy_fn(
            tool.comfy_url,
            launch_command=tool.launch_command,
            launch_cwd=launch_cwd,
            startup_timeout_s=tool.startup_timeout_s,
            auto_start=auto_start,
        )
        if boot_error:
            return ToolResult(
                ok=False,
                output=f"[fail:image] {boot_error}",
            )

        async with httpx.AsyncClient(timeout=120) as client:
            available = await list_ckpts_fn(client, tool.comfy_url)
            checkpoint = pick_ckpt_fn(available, tool.checkpoint)
            try:
                width, height = tool._resolve_size(kwargs, checkpoint, source)
            except ValueError as exc:
                return ToolResult(ok=False, output=f"[fail:image] {exc}")

            mode = "txt2img"
            denoise = 1.0
            image_name = ""
            mask_name = ""
            work_w, work_h = width, height

            if source is not None and outpaint:
                mode = "outpaint"
                denoise = 0.75 if denoise_raw is None else float(denoise_raw)
                try:
                    canvas, mask = pad_for_outpaint(source, outpaint)
                except ValueError as exc:
                    return ToolResult(ok=False, output=f"[fail:image] {exc}")
                work_w, work_h = canvas.size
                try:
                    payload, upload_name = _png_bytes(canvas, f"{source.stem}-out.png")
                    image_name = await tool._upload_bytes(client, payload, upload_name)
                    mask_payload, mask_upload = _mask_rgb_bytes(
                        mask, f"{source.stem}-outmask.png"
                    )
                    mask_name = await tool._upload_bytes(client, mask_payload, mask_upload)
                except Exception as exc:
                    return ToolResult(
                        ok=False,
                        output=f"[fail:image] Could not prepare outpaint: {exc}",
                    )
            elif source is not None and (mask_region or mask_box is not None):
                mode = "inpaint"
                denoise = 0.75 if denoise_raw is None else float(denoise_raw)
                from PIL import Image

                try:
                    with Image.open(source) as opened:
                        src_w, src_h = opened.size
                        if mask_box is not None:
                            mask = mask_from_box(src_w, src_h, list(mask_box))
                            rgb = opened.convert("RGB")
                            if rgb.size != (width, height):
                                rgb = rgb.resize((width, height), Image.Resampling.LANCZOS)
                                mask = mask.resize((width, height), Image.Resampling.NEAREST)
                        else:
                            rgb = opened.convert("RGB")
                            if rgb.size != (width, height):
                                rgb = rgb.resize((width, height), Image.Resampling.LANCZOS)
                            mask = mask_from_region(rgb.width, rgb.height, mask_region)
                    work_w, work_h = rgb.size
                    payload, upload_name = _png_bytes(rgb, f"{source.stem}-src.png")
                    image_name = await tool._upload_bytes(client, payload, upload_name)
                    mask_payload, mask_upload = _mask_rgb_bytes(
                        mask, f"{source.stem}-mask.png"
                    )
                    mask_name = await tool._upload_bytes(client, mask_payload, mask_upload)
                except Exception as exc:
                    return ToolResult(
                        ok=False,
                        output=f"[fail:image] Could not read {display_path(source)}: {exc}",
                    )
            elif source is not None:
                mode = "img2img"
                denoise = 0.55 if denoise_raw is None else float(denoise_raw)
                try:
                    payload, upload_name = _prepare_img2img_bytes(
                        source, width, height
                    )
                    image_name = await tool._upload_bytes(client, payload, upload_name)
                except Exception as exc:
                    return ToolResult(
                        ok=False,
                        output=f"[fail:image] Could not read {display_path(source)}: {exc}",
                    )

            paths: list[str] = []
            seeds: list[int] = []
            last_prompt_id = ""
            out_w, out_h = work_w, work_h

            for index in range(n):
                job_seed = (seed + index) % _SEED_SPACE
                tool._note(progress_fn(index=index + 1, n=n))
                if mode in {"inpaint", "outpaint"}:
                    workflow = inpaint_fn(
                        prompt=prompt,
                        negative=negative,
                        seed=job_seed,
                        checkpoint=checkpoint,
                        image_name=image_name,
                        mask_name=mask_name,
                        denoise=denoise,
                        steps=steps,
                        cfg=cfg,
                        sampler=tool.sampler,
                    )
                elif mode == "img2img":
                    workflow = img2img_fn(
                        prompt=prompt,
                        negative=negative,
                        seed=job_seed,
                        checkpoint=checkpoint,
                        image_name=image_name,
                        denoise=denoise,
                        steps=steps,
                        cfg=cfg,
                        sampler=tool.sampler,
                    )
                else:
                    workflow = txt2img_fn(
                        prompt=prompt,
                        negative=negative,
                        width=width,
                        height=height,
                        seed=job_seed,
                        checkpoint=checkpoint,
                        steps=steps,
                        cfg=cfg,
                        sampler=tool.sampler,
                    )

                prompt_id, queue_error = await queue_wf_fn(
                    client, tool.comfy_url, workflow, uuid.uuid4().hex
                )
                if queue_error:
                    hint = (
                        f" Install a checkpoint named {checkpoint} or set "
                        "tools.image.checkpoint to one ComfyUI already has."
                        if available
                        else (
                            " Install a checkpoint named "
                            f"{DEFAULT_CHECKPOINT} or set tools.image.checkpoint."
                        )
                    )
                    known = ""
                    if available:
                        shown = ", ".join(available[:8])
                        known = f" Available: {shown}."
                    return ToolResult(
                        ok=False,
                        output=(
                            "[fail:image] ComfyUI rejected the workflow."
                            f"{hint}{known}\nResponse: {queue_error}"
                        ),
                    )

                image_file, wait_error = await wait_img_fn(
                    client,
                    tool.comfy_url,
                    prompt_id or "",
                    on_progress=lambda step, total, i=index: tool._note(
                        progress_fn(index=i + 1, n=n, step=step, total=total)
                    ),
                )
                oom = any(
                    needle in (wait_error or "").lower()
                    for needle in (
                        "memory",
                        "allocate tensor",
                        "out of memory",
                        "oom",
                    )
                )
                if (
                    (wait_error or not image_file)
                    and oom
                    and mode not in {"inpaint", "outpaint", "img2img"}
                    and max(width, height) > 512
                ):
                    width, height = clamp_fn(512, 512)
                    workflow = txt2img_fn(
                        prompt=prompt,
                        negative=negative,
                        width=width,
                        height=height,
                        seed=job_seed,
                        checkpoint=checkpoint,
                        steps=steps,
                        cfg=cfg,
                        sampler=tool.sampler,
                    )
                    prompt_id, queue_error = await queue_wf_fn(
                        client, tool.comfy_url, workflow, uuid.uuid4().hex
                    )
                    if not queue_error:
                        last_prompt_id = prompt_id or last_prompt_id
                        image_file, wait_error = await wait_img_fn(
                            client,
                            tool.comfy_url,
                            prompt_id or "",
                            on_progress=lambda step, total, i=index: tool._note(
                                progress_fn(
                                    index=i + 1, n=n, step=step, total=total
                                )
                            ),
                        )
                if wait_error or not image_file:
                    return ToolResult(
                        ok=False,
                        output=(
                            "[fail:image] "
                            f"{wait_error or 'ComfyUI timed out without an image.'}"
                        ),
                        data={"prompt_id": prompt_id, "paths": paths},
                    )

                local_path = await fetch_img_fn(
                    client, tool.comfy_url, image_file, tool.output_dir
                )
                if local_path is None:
                    return ToolResult(
                        ok=False,
                        output=(
                            f"[fail:image] ComfyUI produced {image_file} "
                            "but it could not be saved."
                        ),
                        data={"prompt_id": prompt_id, "paths": paths},
                    )
                try:
                    local_path, out_w, out_h = tool._finish_pixels(
                        local_path, upscale=upscale, remove_bg=remove_bg
                    )
                except RuntimeError as exc:
                    return ToolResult(ok=False, output=str(exc))
                tool._write_meta(
                    local_path,
                    prompt=prompt,
                    negative=negative,
                    seed=job_seed,
                    checkpoint=checkpoint,
                    width=out_w,
                    height=out_h,
                    style=style,
                    mode=mode,
                    source=source_label,
                    denoise=denoise,
                    n=n,
                )
                paths.append(str(local_path))
                seeds.append(job_seed)
                last_prompt_id = prompt_id or ""

            idle_stop_fn()
            kind = {
                "img2img": "Restyle",
                "inpaint": "Inpaint",
                "outpaint": "Outpaint",
            }.get(mode, "Image")
            extra = ""
            if source is not None:
                extra = f" from {source_label}"
            if style:
                extra += f", style={style}"
            listed = ", ".join(paths)
            seed_bit = (
                f"seed={seeds[0]}"
                if len(seeds) == 1
                else f"seeds={', '.join(str(s) for s in seeds)}"
            )
            return ToolResult(
                ok=True,
                output=(
                    f"{kind} saved to {listed} ({seed_bit}, "
                    f"{out_w}x{out_h}{extra})."
                ),
                data={
                    "path": paths[0],
                    "paths": paths,
                    "prompt_id": last_prompt_id,
                    "seed": seeds[0],
                    "seeds": seeds,
                    "checkpoint": checkpoint,
                    "width": out_w,
                    "height": out_h,
                    "style": style,
                    "source": source_label,
                    "denoise": denoise,
                    "mode": mode,
                    "n": n,
                },
            )
    except Exception as exc:
        return ToolResult(ok=False, output=f"[fail:image] image failed: {exc}")
