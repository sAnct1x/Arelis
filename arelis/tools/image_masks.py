"""Mask, outpaint, upscale, and background-cutout helpers for ImageTool."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from arelis.tools.comfy_client import snap_px

MASK_REGIONS = ("left", "right", "top", "bottom", "center")
OUTPAINT_DIRS = ("left", "right", "up", "down", "all")
REMBG_MISSING = "[fail:image] Background remove needs rembg (pip install rembg)."


def clamp_n(value: Any, default: int = 1) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = int(default)
    return max(1, min(4, parsed))


def mask_from_region(width: int, height: int, region: str) -> Any:
    """White = change, black = keep. Sides ~40%; center is 50%."""
    from PIL import Image, ImageDraw

    key = (region or "").strip().lower()
    if key not in MASK_REGIONS:
        known = ", ".join(MASK_REGIONS)
        raise ValueError(f"Unknown mask_region `{region}`. Known: {known}.")
    mask = Image.new("L", (int(width), int(height)), 0)
    draw = ImageDraw.Draw(mask)
    w, h = int(width), int(height)
    if key == "left":
        draw.rectangle([0, 0, max(0, int(w * 0.4) - 1), h - 1], fill=255)
    elif key == "right":
        draw.rectangle([int(w * 0.6), 0, w - 1, h - 1], fill=255)
    elif key == "top":
        draw.rectangle([0, 0, w - 1, max(0, int(h * 0.4) - 1)], fill=255)
    elif key == "bottom":
        draw.rectangle([0, int(h * 0.6), w - 1, h - 1], fill=255)
    else:
        x0, y0 = w // 4, h // 4
        draw.rectangle([x0, y0, x0 + w // 2 - 1, y0 + h // 2 - 1], fill=255)
    return mask


def mask_from_box(width: int, height: int, box: list[Any]) -> Any:
    from PIL import Image, ImageDraw

    if len(box) != 4:
        raise ValueError("mask_box must be [x, y, w, h] in source pixels.")
    x, y, box_w, box_h = (int(v) for v in box)
    mask = Image.new("L", (int(width), int(height)), 0)
    ImageDraw.Draw(mask).rectangle(
        [x, y, x + max(0, box_w) - 1, y + max(0, box_h) - 1], fill=255
    )
    return mask


def pad_for_outpaint(source: Any, direction: str) -> tuple[Any, Any]:
    """Grow the canvas ~25% and mask only the pad so original pixels stay."""
    from PIL import Image, ImageDraw

    key = (direction or "").strip().lower()
    if key not in OUTPAINT_DIRS:
        known = ", ".join(OUTPAINT_DIRS)
        raise ValueError(f"Unknown outpaint `{direction}`. Known: {known}.")
    if isinstance(source, (str, Path)):
        with Image.open(source) as opened:
            rgb = opened.convert("RGB")
    else:
        rgb = source.convert("RGB")
    w, h = rgb.size
    pad_w = snap_px(max(8, round(w * 0.25)))
    pad_h = snap_px(max(8, round(h * 0.25)))
    left = pad_w if key in {"left", "all"} else 0
    right = pad_w if key in {"right", "all"} else 0
    top = pad_h if key in {"up", "all"} else 0
    bottom = pad_h if key in {"down", "all"} else 0
    canvas = Image.new("RGB", (w + left + right, h + top + bottom), (0, 0, 0))
    canvas.paste(rgb, (left, top))
    mask = Image.new("L", canvas.size, 255)
    ImageDraw.Draw(mask).rectangle(
        [left, top, left + w - 1, top + h - 1], fill=0
    )
    return canvas, mask


def upscale_png(path: Path, factor: int = 2) -> Path:
    from PIL import Image

    with Image.open(path) as opened:
        frame = opened.copy()
    out = frame.resize(
        (max(1, frame.width * factor), max(1, frame.height * factor)),
        Image.Resampling.LANCZOS,
    )
    out.save(path)
    return path


def rembg_cut(path: Path) -> Path:
    try:
        from rembg import remove as rembg_remove
    except ImportError:
        raise RuntimeError(REMBG_MISSING) from None
    from PIL import Image

    with Image.open(path) as opened:
        cut = rembg_remove(opened)
    if isinstance(cut, (bytes, bytearray)):
        path.write_bytes(cut)
    else:
        cut.save(path, format="PNG")
    return path


def _png_bytes(frame: Any, name: str) -> tuple[bytes, str]:
    buffer = io.BytesIO()
    frame.save(buffer, format="PNG")
    return buffer.getvalue(), name


def _prepare_img2img_bytes(source: Path, width: int, height: int) -> tuple[bytes, str]:
    """Resize to the sampler size so the latent matches what was asked for."""
    from PIL import Image

    with Image.open(source) as opened:
        frame = opened.convert("RGB")
        if frame.size != (width, height):
            frame = frame.resize((width, height), Image.Resampling.LANCZOS)
        return _png_bytes(frame, f"{source.stem}-src.png")


def _mask_rgb_bytes(mask_l: Any, name: str) -> tuple[bytes, str]:
    from PIL import Image

    rgb = Image.new("RGB", mask_l.size, (0, 0, 0))
    rgb.paste(mask_l.convert("RGB"))
    return _png_bytes(rgb, name)
