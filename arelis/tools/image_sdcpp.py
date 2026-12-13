"""sdcpp execution flow for ImageTool."""

from __future__ import annotations

import asyncio
import inspect
import sys
import uuid
from pathlib import Path
from typing import Any

from arelis.tools.base import ToolResult
from arelis.tools.image_copy import image_progress_line
from arelis.tools.sdcpp import (
    NOT_WINDOWS,
    STOPPED,
    GenerationCancelledError,
    command_from_config,
    ensure_files,
    run_cli,
    sdcpp_cfg,
)

_SEED_SPACE = 2**31


def _img_attr(name: str, fallback: Any) -> Any:
    mod = sys.modules.get("arelis.tools.image")
    return getattr(mod, name, fallback) if mod is not None else fallback


async def run_sdcpp_job(
    tool: Any,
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
    from arelis.tools.gpu_lease import acquire, mark_generation_done, set_status
    from arelis.tools.image_models import ModelError

    del steps, cfg
    if not tool._sdcpp_supported():
        return ToolResult(ok=False, output=f"[fail:image] {NOT_WINDOWS}")
    try:
        width, height = tool._resolve_sdcpp_size(kwargs)
    except ValueError as exc:
        return ToolResult(ok=False, output=f"[fail:image] {exc}")
    if tool._cancelled():
        return ToolResult(ok=False, output=f"[fail:image] {STOPPED}")
    set_status(tool._note)
    bind_loop = _img_attr("_bind_progress_loop", None)
    if callable(bind_loop):
        bind_loop()

    ensure_fn = _img_attr("ensure_files", ensure_files)
    run_cli_fn = _img_attr("run_cli", run_cli)
    cmd_fn = _img_attr("command_from_config", command_from_config)
    cfg_fn = _img_attr("sdcpp_cfg", sdcpp_cfg)
    progress_fn = _img_attr("image_progress_line", image_progress_line)

    ensure_kwargs: dict[str, Any] = {"cancelled": tool._cancelled}
    try:
        if "progress" in inspect.signature(ensure_fn).parameters:
            ensure_kwargs["progress"] = tool._note
    except (TypeError, ValueError):
        pass
    try:
        files = await asyncio.to_thread(
            ensure_fn,
            tool._config,
            **ensure_kwargs,
        )
    except ModelError as exc:
        return ToolResult(ok=False, output=f"[fail:image] {exc}")
    acquired = False
    success = False
    prompt_path: Path | None = None
    idle = cfg_fn(tool._config).get("idle_timeout_s", 90)
    try:
        # Off the asyncio thread so a slow slot save (and the stop
        # that follows) cannot freeze chat lines or Stop. If Stop
        # cancels this task mid-save, wait for acquire to finish
        # even if Stop is pressed again, then let the finally
        # block restore llama-server if the lease already stopped it.
        acquire_done = asyncio.create_task(
            asyncio.to_thread(acquire, tool._config)
        )
        try:
            await asyncio.shield(acquire_done)
        except asyncio.CancelledError:
            # A later Stop can cancel this wait too. Keep waiting
            # until acquire actually finishes so finally can restore.
            while not acquire_done.done():
                try:
                    await asyncio.shield(acquire_done)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    # acquire already cleared the hold if it failed.
                    break
            if (
                acquire_done.done()
                and not acquire_done.cancelled()
                and acquire_done.exception() is None
            ):
                acquired = True
            raise
        acquired = True
        if tool._cancelled():
            raise GenerationCancelledError()
        paths: list[str] = []
        seeds: list[int] = []
        out_w, out_h = width, height
        prompt_path = tool.output_dir / ".sdcpp-prompt.txt"
        prompt_path.write_text(prompt, encoding="utf-8")
        section = cfg_fn(tool._config)
        job_steps = int(kwargs.get("steps") or section.get("steps") or 4)
        cfg_raw = kwargs.get("cfg")
        job_cfg = float(cfg_raw if cfg_raw is not None else section.get("cfg") or 1.0)
        job_sampler = str(section.get("sampler") or "euler")
        for index in range(n):
            if tool._cancelled():
                raise GenerationCancelledError()
            job_seed = (seed + index) % _SEED_SPACE
            tool._note(progress_fn(index=index + 1, n=n))
            dest = tool.output_dir / f"{uuid.uuid4().hex}.png"
            args = cmd_fn(
                tool._config,
                binary=files["binary"],
                model=files["model"],
                llm=files["llm"],
                vae=files["vae"],
                prompt_file=prompt_path,
                output=dest,
                width=width,
                height=height,
                steps=job_steps,
                cfg=job_cfg,
                sampler=job_sampler,
                seed=job_seed,
            )
            await asyncio.to_thread(
                run_cli_fn,
                args,
                dest,
                cancelled=tool._cancelled,
                cwd=files["model"].parent,
            )
            dest, out_w, out_h = tool._finish_pixels(
                dest, upscale=upscale, remove_bg=remove_bg
            )
            tool._write_meta(
                dest,
                prompt=prompt,
                negative=negative,
                seed=job_seed,
                checkpoint="flux-2-klein-4b-Q4_0",
                width=out_w,
                height=out_h,
                style=style,
                mode="txt2img",
                source="",
                denoise=1.0,
                n=n,
            )
            paths.append(str(dest))
            seeds.append(job_seed)
        listed = ", ".join(paths)
        extra = f", style={style}" if style else ""
        seed_bit = (
            f"seed={seeds[0]}"
            if len(seeds) == 1
            else f"seeds={', '.join(str(s) for s in seeds)}"
        )
        success = True
        return ToolResult(
            ok=True,
            output=(
                f"Image saved to {listed} ({seed_bit}, "
                f"{out_w}x{out_h}{extra})."
            ),
            data={
                "path": paths[0],
                "paths": paths,
                "prompt_id": "",
                "seed": seeds[0],
                "seeds": seeds,
                "checkpoint": "flux-2-klein-4b-Q4_0",
                "width": out_w,
                "height": out_h,
                "style": style,
                "source": "",
                "denoise": 1.0,
                "mode": "txt2img",
                "n": n,
            },
        )
    except GenerationCancelledError:
        return ToolResult(ok=False, output=f"[fail:image] {STOPPED}")
    except ModelError as exc:
        return ToolResult(ok=False, output=f"[fail:image] {exc}")
    except Exception as exc:
        return ToolResult(ok=False, output=f"[fail:image] image failed: {exc}")
    finally:
        if prompt_path is not None:
            try:
                prompt_path.unlink(missing_ok=True)
            except OSError:
                pass
        if acquired:
            try:
                idle_s: float | None = float(idle)
            except (TypeError, ValueError):
                idle_s = None
            # Stop can land while chat is coming back. Keep this turn
            # open until llama-server is up, or the next Send reaches a
            # server that is still loading and fails.
            restore = asyncio.ensure_future(
                asyncio.to_thread(
                    mark_generation_done, success=success, idle_s=idle_s
                )
            )
            stopped = False
            while True:
                try:
                    await asyncio.shield(restore)
                    break
                except asyncio.CancelledError:
                    if restore.cancelled():
                        raise
                    stopped = True
            if stopped:
                raise asyncio.CancelledError()
