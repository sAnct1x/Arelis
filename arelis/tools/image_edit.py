"""Change a picture that already exists: size, crop, rotate, strength, and text.

The gap this fills was found by a real ask -- "make this more vibrant and resize
it to 1280 x 720 for a YouTube thumbnail" -- which had no tool that could do it.
Arelis reached for the three that existed and all three were wrong: `vision`
looks at an image and cannot alter one, `image` creates pixels from a text
prompt and produced an unrelated picture at the right size, and the calculator
was forced in at the end because "1280 x 720" reads as arithmetic. Three Allow
cards, three minutes, and nothing the user asked for.

Resizing and saturation are arithmetic on pixels with an exactly right answer,
so they are done in-process by Pillow. remove_background and upscale are the
exception: a small ONNX model on the CPU, downloaded the first time, with the
GPU left for the chat model. The source file is never
modified: every edit is written as a new file, because the input is usually the
only copy of something somebody sent you. Generative restyle ("make this a
watercolor") is the image tool with path=, not this module.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from arelis.paths import display_path, ensure, outputs_dir
from arelis.tools.base import ToolResult
from arelis.tools.image_edit_marks import _apply_stretch, _draw_marks, _Marks, _read_marks
from arelis.tools.image_edit_ops import (
    _ADJUSTMENTS,
    _FORMAT_ALIASES,
    _MAX_EDGE,
    _MAX_OVERLAY_CHARS,
    _MAX_PAD,
    _MAX_PIXELS,
    _MAX_SCALE,
    _MIN_SCALE,
    CROP_SIDES,
    EDIT_SUFFIXES,
    FIT_MODES,
    FLIP_MODES,
    OUTPUT_SUFFIX,
    SIZE_PRESETS,
    TEXT_ALIGNS,
    _apply_crop_box,
    _apply_learned,
    _apply_warmth,
    _clamp_factor,
    _crop_side,
    _draw_overlay_text,
    _fit_to,
    _pad_colour,
    _parse_crop_box,
    _percent,
    _reject_huge,
    _truthy,
    _unique_dest,
    overlay_font_paths,
)
from arelis.tools.image_io import pillow_error, resolve_image
from arelis.workspace import WorkspaceRoots

__all__ = [
    "CROP_SIDES",
    "EDIT_SUFFIXES",
    "FIT_MODES",
    "FLIP_MODES",
    "OUTPUT_SUFFIX",
    "SIZE_PRESETS",
    "TEXT_ALIGNS",
    "ImageEditTool",
    "overlay_font_paths",
]


class ImageEditTool:
    name = "image_edit"
    description = (
        "Edit a local image that already exists: resize, crop, scale or pad it, "
        "rotate or flip it, overlay text, convert to grayscale, blur, invert, "
        "shift warmth, and make it more (or less) vibrant, contrasty, bright or "
        "sharp. Use this for 'resize this', 'make this more vibrant', 'crop the "
        "left half', 'crop this to 16:9', 'upscale this 2×', 'add a border', "
        "'warm it up', 'rotate 90', 'flip it', 'make it black and white', 'add "
        "text in the middle that says Arelis', 'turn this into a YouTube "
        "thumbnail'. Writes a NEW file and never changes the original. "
        "Args: path, then any of width+height or preset (youtube_thumbnail, "
        "youtube_banner, instagram_square, instagram_story, tiktok, twitter_post, "
        "linkedin_post, wallpaper_1080p, wallpaper_1440p, phone_wallpaper, icon), "
        "fit (cover crops to fill, contain pads, stretch distorts), crop "
        "(left/right/top/bottom/center, keep that half; center is the middle "
        "50% on both axes), crop_box (left, top, right, bottom in pixels on the "
        "source), scale (2.0 is 2×, clamped 0.1–4.0, arithmetic, not a model), "
        "pad (border pixels, black or transparent PNG), rotate (degrees "
        "clockwise), flip (horizontal/vertical), grayscale, invert, blur "
        "(radius), text (centered overlay), text_align (center/top/bottom), "
        "warmth (-1.0 cooler … +1.0 warmer), and vibrance/contrast/brightness/"
        "sharpness where 1.0 is unchanged, 1.3 is noticeably more and 0.8 is "
        "less. annotate draws arrows, boxes, and labels in pixels. scale_bar "
        "is a length in pixels plus a label. stretch is linear, asinh, log, "
        "or zscale and does not resample. remove_background cuts the "
        "background out (a PNG with transparency). upscale is 2 or 4 with a "
        "small model. scale stays arithmetic. This is exact pixel work, not "
        "generation: 'make this look like "
        "a watercolor' or 'in the style of' is the image tool with path= "
        "(img2img). Use vision to look at one. 'Add text' on a picture is this "
        "tool, never send_sms."
    )
    risk = "side_effect"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": (
                    "The image to edit: workspace-relative, name:rel, or a staged "
                    "attachment path such as data/drops/<day>/<file>.png."
                ),
            },
            "preset": {
                "type": "string",
                "enum": sorted(SIZE_PRESETS),
                "description": "A named output size. Ignored when width/height are given.",
            },
            "width": {"type": "integer", "description": "Target width in pixels."},
            "height": {"type": "integer", "description": "Target height in pixels."},
            "fit": {
                "type": "string",
                "enum": list(FIT_MODES),
                "description": (
                    "How to reconcile a different shape: cover (default) scales to "
                    "fill and centre-crops, contain scales to fit and pads, stretch "
                    "distorts to the exact size."
                ),
            },
            "crop": {
                "type": "string",
                "enum": list(CROP_SIDES),
                "description": (
                    "Keep that half of the picture. center keeps the middle 50% "
                    "on both axes."
                ),
            },
            "crop_box": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 4,
                "maxItems": 4,
                "description": (
                    "Pixel rectangle on the source: left, top, right, bottom. "
                    "An object or four numbers. Must be a valid rectangle inside "
                    "the image."
                ),
            },
            "scale": {
                "type": "number",
                "description": (
                    "Exact enlarge or shrink. 2.0 is 2×. Clamped to 0.1–4.0. "
                    "Arithmetic, not a model."
                ),
            },
            "pad": {
                "type": "integer",
                "description": (
                    "Border in pixels on every side (0–512). Black, or "
                    "transparent on PNG."
                ),
            },
            "warmth": {
                "type": "number",
                "description": (
                    "Colour temperature. -1.0 cooler, +1.0 warmer. 0 is unchanged."
                ),
            },
            "vibrance": {
                "type": "number",
                "description": "Colour saturation. 1.0 unchanged, 1.3 more vibrant, 0.5 muted.",
            },
            "contrast": {"type": "number", "description": "1.0 unchanged, 1.2 punchier."},
            "brightness": {"type": "number", "description": "1.0 unchanged, 1.15 brighter."},
            "sharpness": {"type": "number", "description": "1.0 unchanged, 1.5 crisper."},
            "rotate": {
                "type": "number",
                "description": "Degrees clockwise. 90 / 180 / 270 are the usual asks.",
            },
            "flip": {
                "type": "string",
                "enum": list(FLIP_MODES),
                "description": "Mirror the picture: horizontal or vertical.",
            },
            "grayscale": {
                "type": "boolean",
                "description": "True converts to black and white.",
            },
            "invert": {
                "type": "boolean",
                "description": "True inverts the colours.",
            },
            "blur": {
                "type": "number",
                "description": "Gaussian blur radius. 1 is a hint, 4 is soft, 12 is heavy.",
            },
            "text": {
                "type": "string",
                "description": (
                    "Glyphs to stamp on the picture (e.g. Arelis). Centered by "
                    "default. Not an SMS, this draws on the image."
                ),
            },
            "text_align": {
                "type": "string",
                "enum": list(TEXT_ALIGNS),
                "description": "Where to place text: center (default), top, or bottom.",
            },
            "format": {
                "type": "string",
                "enum": list(OUTPUT_SUFFIX),
                "description": (
                    "Output format. Defaults to png (lossless). A format on "
                    "its own converts the file."
                ),
            },
            # 1b marks. One block so a parallel image_edit edit can rebase.
            "annotate": {
                "type": "array",
                "description": "Arrow, box, and label marks in pixels from the top left.",
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {
                            "type": "string",
                            "enum": ["arrow", "box", "label"],
                        },
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "x2": {"type": "integer"},
                        "y2": {"type": "integer"},
                        "text": {"type": "string"},
                    },
                },
            },
            "scale_bar": {
                "type": "object",
                "description": "Bar length in pixels, plus a label.",
                "properties": {
                    "length": {"type": "integer"},
                    "label": {"type": "string"},
                },
            },
            "stretch": {
                "type": "string",
                "enum": ["linear", "asinh", "log", "zscale"],
                "description": "linear, asinh, log, or zscale. Same size, no resample.",
            },
            "remove_background": {
                "type": "boolean",
                "description": "Cut out the background. Writes a PNG with transparency.",
            },
            "upscale": {
                "type": "integer",
                "enum": [2, 4],
                "description": "Model enlarge, 2 or 4. scale stays arithmetic.",
            },
        },
        "required": ["path"],
    }

    def __init__(self, workspace: WorkspaceRoots, *, output_dir: str | Path = "") -> None:
        self.workspace = workspace
        self._output_dir = Path(output_dir) if output_dir else None

    def confirm_detail(self, args: dict[str, Any]) -> str:
        from arelis.tools.image_models import allow_detail

        return allow_detail(args)

    def output_dir(self) -> Path:
        """Resolved late so a test that moves the data root is believed."""
        return self._output_dir or (outputs_dir() / "images")

    def _target_size(
        self, kwargs: dict[str, Any], *, source: Path | None = None
    ) -> tuple[int, int] | None:
        width = kwargs.get("width")
        height = kwargs.get("height")
        if width is not None or height is not None:
            if width is None or height is None:
                if source is None:
                    raise ValueError(
                        "Give both width and height, or a preset. A single dimension is "
                        "ambiguous: it could keep the shape or crop to it."
                    )
                from PIL import Image

                with Image.open(source) as opened:
                    orig_w, orig_h = opened.size
                if orig_w < 1 or orig_h < 1:
                    raise ValueError("Source image has invalid dimensions.")
                if width is not None:
                    w_px = int(width)
                    h_px = max(1, round(orig_h * w_px / orig_w))
                    size = (w_px, h_px)
                else:
                    h_px = int(height)
                    w_px = max(1, round(orig_w * h_px / orig_h))
                    size = (w_px, h_px)
            else:
                size = (int(width), int(height))
        else:
            preset = str(kwargs.get("preset") or "").strip().lower()
            if not preset:
                return None
            if preset not in SIZE_PRESETS:
                known = ", ".join(sorted(SIZE_PRESETS))
                raise ValueError(f"Unknown preset `{preset}`. Known: {known}.")
            size = SIZE_PRESETS[preset]
        if min(size) < 1:
            raise ValueError(f"Size must be positive, got {size[0]}x{size[1]}.")
        if max(size) > _MAX_EDGE or (size[0] * size[1]) > _MAX_PIXELS:
            raise ValueError(
                f"{size[0]}x{size[1]} is larger than this tool will produce "
                f"(max edge {_MAX_EDGE}px)."
            )
        return size

    async def run(self, **kwargs: Any) -> ToolResult:
        missing = pillow_error()
        if missing:
            return ToolResult(ok=False, output=f"[fail:image_edit] {missing}")
        try:
            source = resolve_image(
                self.workspace,
                str(
                    kwargs.get("path")
                    or kwargs.get("image")
                    or kwargs.get("file")
                    or kwargs.get("source")
                    or ""
                ),
                suffixes=EDIT_SUFFIXES,
            )
        except (ValueError, PermissionError, FileNotFoundError) as exc:
            return ToolResult(ok=False, output=f"[fail:image_edit] {exc}")

        try:
            size = self._target_size(kwargs, source=source)
            factors = {
                key: _clamp_factor(kwargs[key], key)
                for key in _ADJUSTMENTS
                if kwargs.get(key) is not None
            }
        except ValueError as exc:
            return ToolResult(ok=False, output=f"[fail:image_edit] {exc}")

        adjusting = {k: v for k, v in factors.items() if abs(v - 1.0) > 1e-6}
        overlay = str(
            kwargs.get("text")
            or kwargs.get("caption")
            or kwargs.get("overlay")
            or kwargs.get("label")
            or ""
        ).strip()
        if overlay:
            overlay = overlay[:_MAX_OVERLAY_CHARS]
        align = str(kwargs.get("text_align") or "center").strip().lower()
        if overlay and align not in TEXT_ALIGNS:
            return ToolResult(
                ok=False,
                output=(
                    f"[fail:image_edit] text_align must be one of "
                    f"{', '.join(TEXT_ALIGNS)}."
                ),
            )
        rotate = None
        if kwargs.get("rotate") is not None:
            raw_rot = kwargs.get("rotate")
            if isinstance(raw_rot, str):
                raw_rot = re.sub(
                    r"(?:\s*(?:\u00b0|deg(?:rees?)?))+$",
                    "",
                    raw_rot.strip(),
                    flags=re.IGNORECASE,
                ).strip()
            try:
                rotate = float(raw_rot)
            except (TypeError, ValueError):
                return ToolResult(
                    ok=False, output="[fail:image_edit] rotate must be a number of degrees."
                )
            if rotate != rotate:  # NaN
                return ToolResult(
                    ok=False, output="[fail:image_edit] rotate must be a number of degrees."
                )
            # Wrap into a sane range so 450 and 90 are the same ask.
            rotate = ((rotate + 180.0) % 360.0) - 180.0
            if abs(rotate) < 1e-6:
                rotate = None
        flip = str(kwargs.get("flip") or "").strip().lower()
        if flip:
            if flip in {"h", "mirror"}:
                flip = "horizontal"
            elif flip in {"v"}:
                flip = "vertical"
            if flip not in FLIP_MODES:
                return ToolResult(
                    ok=False,
                    output=(
                        f"[fail:image_edit] flip must be one of {', '.join(FLIP_MODES)}."
                    ),
                )
        else:
            flip = ""
        grayscale = bool(kwargs.get("grayscale"))
        invert = bool(kwargs.get("invert"))
        blur = None
        if kwargs.get("blur") is not None:
            try:
                blur = float(kwargs.get("blur"))
            except (TypeError, ValueError):
                return ToolResult(
                    ok=False, output="[fail:image_edit] blur must be a number."
                )
            if blur != blur or blur <= 0:
                blur = None
            else:
                blur = max(0.3, min(20.0, blur))
        crop = str(kwargs.get("crop") or "").strip().lower()
        if crop:
            if crop not in CROP_SIDES:
                return ToolResult(
                    ok=False,
                    output=(
                        f"[fail:image_edit] crop must be one of {', '.join(CROP_SIDES)}."
                    ),
                )
        else:
            crop = ""
        try:
            crop_box = _parse_crop_box(kwargs.get("crop_box"))
        except ValueError as exc:
            return ToolResult(ok=False, output=f"[fail:image_edit] {exc}")
        scale = None
        if kwargs.get("scale") is not None:
            try:
                scale = float(kwargs.get("scale"))
            except (TypeError, ValueError):
                return ToolResult(
                    ok=False, output="[fail:image_edit] scale must be a number."
                )
            if scale != scale:
                return ToolResult(
                    ok=False, output="[fail:image_edit] scale must be a number."
                )
            scale = max(_MIN_SCALE, min(_MAX_SCALE, scale))
            if abs(scale - 1.0) < 1e-6:
                scale = None
        pad = 0
        if kwargs.get("pad") is not None:
            try:
                pad = round(float(kwargs.get("pad")))
            except (TypeError, ValueError, OverflowError):
                return ToolResult(
                    ok=False, output="[fail:image_edit] pad must be a number of pixels."
                )
            pad = max(0, min(_MAX_PAD, pad))
        warmth = None
        if kwargs.get("warmth") is not None:
            try:
                warmth = float(kwargs.get("warmth"))
            except (TypeError, ValueError):
                return ToolResult(
                    ok=False, output="[fail:image_edit] warmth must be a number."
                )
            if warmth != warmth:
                return ToolResult(
                    ok=False, output="[fail:image_edit] warmth must be a number."
                )
            warmth = max(-1.0, min(1.0, warmth))
            if abs(warmth) < 1e-6:
                warmth = None
        # 1b marks. Parsed here, applied in _edit. Keep this block together.
        try:
            marks = _read_marks(kwargs)
        except ValueError as exc:
            return ToolResult(ok=False, output=f"[fail:image_edit] {exc}")
        # Learned edits. One block so a parallel arithmetic change can rebase.
        remove_background = _truthy(kwargs.get("remove_background"))
        upscale = None
        if kwargs.get("upscale") is not None and kwargs.get("upscale") != "":
            try:
                upscale = int(kwargs.get("upscale"))
            except (TypeError, ValueError):
                return ToolResult(
                    ok=False, output="[fail:image_edit] upscale must be 2 or 4."
                )
            if upscale not in (2, 4):
                return ToolResult(
                    ok=False, output="[fail:image_edit] upscale must be 2 or 4."
                )
        asked_fmt = str(kwargs.get("format") or "").strip().lower().lstrip(".")
        asked_fmt = _FORMAT_ALIASES.get(asked_fmt, asked_fmt)
        source_fmt = source.suffix.lower().lstrip(".")
        converting = bool(asked_fmt) and asked_fmt != _FORMAT_ALIASES.get(
            source_fmt, source_fmt
        )
        if remove_background:
            fmt_forced = "png"
        else:
            fmt_forced = ""
        if (
            size is None
            and not adjusting
            and not overlay
            and rotate is None
            and not flip
            and not grayscale
            and not invert
            and blur is None
            and not crop
            and crop_box is None
            and scale is None
            and not pad
            and warmth is None
            and not marks.active
            and not remove_background
            and upscale is None
            and not converting
        ):
            return ToolResult(
                ok=False,
                output=(
                    "[fail:image_edit] Nothing to change. Pass a size (width and "
                    "height, or preset=youtube_thumbnail), crop=, scale=2, pad=, "
                    "warmth=, an adjustment "
                    "(vibrance=1.3, contrast=1.1, brightness=1.1, sharpness=1.4), "
                    "rotate=, flip=horizontal, grayscale=true, blur=, "
                    "and/or text= to overlay glyphs. annotate=, scale_bar=, or "
                    "stretch=asinh also count. remove_background=true "
                    "cuts the background out. upscale=4 enlarges with a model. "
                    "format=webp (or png, jpg, tiff, bmp) converts the file."
                ),
            )

        fit = str(kwargs.get("fit") or "cover").strip().lower()
        if fit not in FIT_MODES:
            return ToolResult(
                ok=False,
                output=f"[fail:image_edit] fit must be one of {', '.join(FIT_MODES)}.",
            )
        if not fmt_forced:
            fmt = str(kwargs.get("format") or "png").strip().lower().lstrip(".")
        else:
            fmt = fmt_forced
        fmt = _FORMAT_ALIASES.get(fmt, fmt)
        if fmt not in OUTPUT_SUFFIX:
            return ToolResult(
                ok=False,
                output="[fail:image_edit] format must be png, jpg, webp, tiff or bmp.",
            )

        try:
            result = await asyncio.to_thread(
                self._edit,
                source,
                size,
                adjusting,
                fit,
                fmt,
                overlay,
                align,
                rotate,
                flip,
                grayscale,
                invert,
                blur,
                crop,
                crop_box,
                scale,
                pad,
                warmth,
                marks,
                remove_background=remove_background,
                upscale=upscale,
            )
        except ValueError as exc:
            return ToolResult(ok=False, output=f"[fail:image_edit] {exc}")
        except Exception as exc:
            return ToolResult(
                ok=False,
                output=f"[fail:image_edit] Could not edit {display_path(source)}: {exc}",
            )
        return result

    def _edit(
        self,
        source: Path,
        size: tuple[int, int] | None,
        factors: dict[str, float],
        fit: str,
        fmt: str,
        overlay: str = "",
        align: str = "center",
        rotate: float | None = None,
        flip: str = "",
        grayscale: bool = False,
        invert: bool = False,
        blur: float | None = None,
        crop: str = "",
        crop_box: tuple[int, int, int, int] | None = None,
        scale: float | None = None,
        pad: int = 0,
        warmth: float | None = None,
        marks: _Marks | None = None,
        *,
        remove_background: bool = False,
        upscale: int | None = None,
    ) -> ToolResult:
        from PIL import Image, ImageEnhance, ImageFilter, ImageOps

        enhancers = {
            "vibrance": ImageEnhance.Color,
            "contrast": ImageEnhance.Contrast,
            "brightness": ImageEnhance.Brightness,
            "sharpness": ImageEnhance.Sharpness,
        }

        with Image.open(source) as opened:
            original = opened.size
            frame = opened.convert("RGB" if fmt in {"jpg", "bmp"} else "RGBA")

        notes: list[str] = []
        cropped = False
        if rotate is not None:
            frame = frame.rotate(-rotate, expand=True, resample=Image.BICUBIC)
            notes.append(f"rotated {rotate:g}°")
        if flip == "horizontal":
            frame = ImageOps.mirror(frame)
            notes.append("flipped horizontal")
        elif flip == "vertical":
            frame = ImageOps.flip(frame)
            notes.append("flipped vertical")
        if crop_box is not None:
            frame = _apply_crop_box(frame, crop_box)
            notes.append(
                f"cropped {crop_box[0]},{crop_box[1]}–{crop_box[2]},{crop_box[3]}"
            )
        elif crop:
            frame = _crop_side(frame, crop)
            notes.append(f"cropped {crop}")
        if size is not None and size != frame.size:
            frame, cropped = _fit_to(frame, size, fit)
        elif size == original and rotate is None and not crop and crop_box is None:
            notes.append(f"already {original[0]}x{original[1]}")
        if scale is not None:
            scaled_w = max(1, round(frame.width * scale))
            scaled_h = max(1, round(frame.height * scale))
            _reject_huge(scaled_w, scaled_h)
            if (scaled_w, scaled_h) != frame.size:
                frame = frame.resize((scaled_w, scaled_h), Image.LANCZOS)
            notes.append(f"scaled {scale:g}×")
        if pad:
            padded_w = frame.width + 2 * pad
            padded_h = frame.height + 2 * pad
            _reject_huge(padded_w, padded_h)
            frame = ImageOps.expand(frame, border=pad, fill=_pad_colour(frame.mode))
            notes.append(f"padded {pad}px")

        for key in _ADJUSTMENTS:
            if key not in factors:
                continue
            frame = enhancers[key](frame.convert("RGB") if key == "sharpness" else frame)
            frame = frame.enhance(factors[key])
        if warmth is not None:
            frame = _apply_warmth(frame, warmth)
            notes.append("warmer" if warmth > 0 else "cooler")

        if grayscale:
            alpha = frame.getchannel("A") if frame.mode == "RGBA" else None
            frame = ImageOps.grayscale(frame).convert("RGB")
            if alpha is not None:
                frame = frame.convert("RGBA")
                frame.putalpha(alpha)
            notes.append("grayscale")
        if invert:
            if frame.mode == "RGBA":
                rgb = ImageOps.invert(frame.convert("RGB"))
                alpha = frame.getchannel("A")
                frame = rgb.convert("RGBA")
                frame.putalpha(alpha)
            else:
                frame = ImageOps.invert(frame.convert("RGB"))
            notes.append("inverted")
        if blur is not None:
            frame = frame.filter(ImageFilter.GaussianBlur(radius=blur))
            notes.append(f"blur {blur:g}")

        # Learned edits stay after the arithmetic ones, in this one block.
        cosmetic = False
        if remove_background or upscale:
            frame, learned, cosmetic = _apply_learned(
                frame,
                source,
                remove_background=remove_background,
                upscale=upscale,
            )
            notes.extend(learned)

        # 1b: remap values in place, then draw marks on top. No resample.
        if marks is not None and marks.stretch:
            before_px = frame.size
            frame = _apply_stretch(frame, marks.stretch)
            if frame.size != before_px:
                raise ValueError("stretch must keep the pixel size.")
            notes.append(f"{marks.stretch} stretch, same size")

        if overlay:
            frame = _draw_overlay_text(frame, overlay, align)

        if marks is not None and (marks.items or marks.bar_length):
            frame = _draw_marks(frame, marks)
            if marks.items:
                notes.append(f"{len(marks.items)} marks")
            if marks.bar_length:
                notes.append(f"scale bar {marks.bar_length}px")

        directory = ensure(self.output_dir())
        parts = [source.stem]
        if size is not None:
            parts.append(f"{frame.width}x{frame.height}")
        if crop or crop_box is not None:
            parts.append("crop")
        if scale is not None:
            parts.append(f"scale{int(scale)}" if float(scale).is_integer() else "scale")
        if pad:
            parts.append("pad")
        if rotate is not None:
            parts.append(f"rot{int(rotate)}" if float(rotate).is_integer() else "rot")
        if flip:
            parts.append("flip")
        if grayscale:
            parts.append("gray")
        if invert:
            parts.append("invert")
        if blur is not None:
            parts.append("blur")
        if warmth is not None:
            parts.append("warm")
        if "vibrance" in factors:
            parts.append("vibrant" if factors["vibrance"] > 1 else "muted")
        if overlay:
            parts.append("text")
        if marks is not None and marks.stretch:
            parts.append(marks.stretch)
        if marks is not None and marks.items:
            parts.append("annotate")
        if marks is not None and marks.bar_length:
            parts.append("bar")
        if remove_background:
            parts.append("nobg")
        if upscale:
            parts.append(f"x{upscale}")
        suffix = OUTPUT_SUFFIX[fmt]
        if fmt in {"jpg", "bmp"} and frame.mode != "RGB":
            frame = frame.convert("RGB")
        if suffix != source.suffix.lower() and not (
            fmt == "jpg" and source.suffix.lower() == ".jpeg"
        ):
            notes.append(f"converted to {fmt}")
        dest = _unique_dest(directory, "-".join(parts), suffix)
        save_args: dict[str, Any] = {}
        if fmt == "jpg":
            save_args = {"quality": 92, "optimize": True}
        elif fmt == "webp":
            save_args = {"quality": 92, "method": 6}
        elif fmt == "tiff":
            save_args = {"compression": "tiff_lzw"}
        frame.save(dest, **save_args)
        if cosmetic:
            from arelis.tools.image_upscale import mark_cosmetic

            mark_cosmetic(dest)

        changes: list[str] = []
        if size is not None:
            arrow = (
                f"{original[0]}x{original[1]} to {frame.width}x{frame.height}"
            )
            if cropped:
                arrow += " (centre-cropped to that shape)"
            elif fit == "contain" and original != (frame.width, frame.height):
                arrow += " (padded to that shape)"
            changes.append(arrow)
        for key in _ADJUSTMENTS:
            if key in factors:
                label = "vibrance" if key == "vibrance" else key
                changes.append(f"{label} {_percent(factors[key])}")
        if overlay:
            shown = overlay if len(overlay) <= 40 else overlay[:39] + "…"
            changes.append(f'{align} text "{shown}"')
        changes.extend(notes)

        rel = display_path(dest)
        return ToolResult(
            ok=True,
            output=f"Saved {rel}, {', '.join(changes)}.",
            data={
                "path": rel,
                "abs_path": str(dest),
                "source": display_path(source),
                "source_px": [original[0], original[1]],
                "result_px": [frame.width, frame.height],
                "cropped": cropped,
                "fit": fit,
                "adjustments": {k: round(v, 3) for k, v in factors.items()},
                "text": overlay,
                "text_align": align if overlay else "",
                "stretch": "" if marks is None else marks.stretch,
                "annotate": 0 if marks is None else len(marks.items),
                "scale_bar": (
                    "" if marks is None or not marks.bar_length else marks.bar_label
                ),
            },
        )
