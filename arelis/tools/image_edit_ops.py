"""Pixel operations, presets, and font/text helpers for image_edit."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from arelis.tools.image_io import IMAGE_SUFFIXES

# The sizes people ask for by name. Anything else is width/height directly,
# which is why this stays short instead of trying to be a catalogue.
SIZE_PRESETS: dict[str, tuple[int, int]] = {
    "youtube_thumbnail": (1280, 720),
    "youtube_banner": (2048, 1152),
    "instagram_square": (1080, 1080),
    "instagram_story": (1080, 1920),
    "tiktok": (1080, 1920),
    "twitter_post": (1600, 900),
    "linkedin_post": (1200, 627),
    "wallpaper_1080p": (1920, 1080),
    "wallpaper_1440p": (2560, 1440),
    "phone_wallpaper": (1080, 1920),
    "icon": (1024, 1024),
}

FIT_MODES = ("cover", "contain", "stretch")
# Output formats and their file suffix. TIFF and BMP are read and written
# here only; vision keeps to the formats the VL model decodes.
OUTPUT_SUFFIX = {"png": ".png", "jpg": ".jpg", "webp": ".webp", "tiff": ".tif", "bmp": ".bmp"}
_FORMAT_ALIASES = {"jpeg": "jpg", "tif": "tiff"}
EDIT_SUFFIXES = IMAGE_SUFFIXES | {".tif", ".tiff", ".bmp"}
FLIP_MODES = ("horizontal", "vertical")
TEXT_ALIGNS = ("center", "top", "bottom")
CROP_SIDES = ("left", "right", "top", "bottom", "center")
_MAX_OVERLAY_CHARS = 80

# Enhancement factors: 1.0 is untouched. Clamped because a model that decides
# vibrance should be 40 produces a solid colour field, and a tool should not
# have a way to be asked for nonsense and comply.
_MIN_FACTOR = 0.1
_MAX_FACTOR = 3.0

# Scale is "make this twice as big", not a model. 4× on a 4K still is already
# past what this tool is for; 0.1× is a stamp.
_MIN_SCALE = 0.1
_MAX_SCALE = 4.0
_MAX_PAD = 512
_WARMTH_LIFT = 48

# One edge, and total pixels, past which this is no longer a thumbnail tweak.
_MAX_EDGE = 8192
_MAX_PIXELS = 40_000_000

_ADJUSTMENTS = ("vibrance", "contrast", "brightness", "sharpness")


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _apply_learned(
    frame: Any,
    source: Path,
    *,
    remove_background: bool,
    upscale: int | None,
) -> tuple[Any, list[str], bool]:
    """Cutout, then model upscale. Raises ValueError with a plain sentence."""
    from arelis.tools.image_models import ModelError

    notes: list[str] = []
    cosmetic = False
    try:
        if remove_background:
            from arelis.config import load_config
            from arelis.tools.image_matting import cutout
            from arelis.tools.image_models import matting_model_name, total_ram_bytes

            tools = load_config().get("tools") or {}
            setting = str((tools.get("image_edit") or {}).get("matting_model") or "auto")
            model = matting_model_name(setting, total_ram_bytes())
            frame = cutout(frame, model)
            notes.append("background removed")
        if upscale:
            from arelis.tools.image_upscale import source_is_science, upscale_image

            _reject_huge(frame.width * upscale, frame.height * upscale)
            frame = upscale_image(frame, upscale)
            notes.append(f"upscaled {upscale}x")
            if source_is_science(source):
                cosmetic = True
                notes.append("This is cosmetic only. It is not for measurement.")
    except ModelError as exc:
        raise ValueError(str(exc)) from None
    return frame, notes, cosmetic


def _clamp_factor(value: Any, name: str) -> float:
    try:
        factor = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}")
    if factor != factor:  # NaN
        raise ValueError(f"{name} must be a number, got {value!r}")
    return max(_MIN_FACTOR, min(_MAX_FACTOR, factor))


def _percent(factor: float) -> str:
    """1.3 -> '+30%', 0.8 -> '-20%'. How a person reads a change in strength."""
    delta = round((factor - 1.0) * 100)
    return f"{'+' if delta >= 0 else ''}{delta}%"


def _parse_crop_box(value: Any) -> tuple[int, int, int, int] | None:
    """Object or four numbers. Any of the four present means all four are required."""
    if value is None or value == "" or value == [] or value == {}:
        return None
    if isinstance(value, dict):
        keys = ("left", "top", "right", "bottom")
        present = [key for key in keys if value.get(key) is not None and value.get(key) != ""]
        if not present:
            return None
        if len(present) != 4:
            raise ValueError(
                "crop_box needs left, top, right, and bottom, a rectangle inside the image."
            )
        try:
            left, top, right, bottom = (int(value[key]) for key in keys)
        except (TypeError, ValueError):
            raise ValueError(
                "crop_box needs left, top, right, and bottom as pixel numbers."
            ) from None
    elif isinstance(value, (list, tuple)):
        if len(value) != 4:
            raise ValueError("crop_box needs four numbers: left, top, right, bottom.")
        try:
            left, top, right, bottom = (int(item) for item in value)
        except (TypeError, ValueError):
            raise ValueError(
                "crop_box needs four numbers: left, top, right, bottom."
            ) from None
    else:
        raise ValueError(
            "crop_box must be an object or four numbers: left, top, right, bottom."
        )
    if right <= left or bottom <= top or min(left, top) < 0:
        raise ValueError(
            "crop_box must be a valid rectangle inside the image "
            "(left < right, top < bottom)."
        )
    return left, top, right, bottom


def _reject_huge(width: int, height: int) -> None:
    if max(width, height) > _MAX_EDGE or (width * height) > _MAX_PIXELS:
        raise ValueError(
            f"{width}x{height} is larger than this tool will produce "
            f"(max edge {_MAX_EDGE}px)."
        )


def _unique_dest(directory: Path, stem: str, suffix: str) -> Path:
    candidate = directory / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    n = 2
    while True:
        alt = directory / f"{stem}-{n}{suffix}"
        if not alt.exists():
            return alt
        n += 1


def _fit_to(frame: Any, size: tuple[int, int], fit: str) -> tuple[Any, bool]:
    """Scale to the target, returning the frame and whether pixels were cut."""
    from PIL import Image

    target_w, target_h = size
    source_w, source_h = frame.size
    if fit == "stretch":
        return frame.resize((target_w, target_h), Image.LANCZOS), False

    source_ratio = source_w / source_h
    target_ratio = target_w / target_h
    same_shape = abs(source_ratio - target_ratio) < 1e-3

    if fit == "contain" and not same_shape:
        scale = min(target_w / source_w, target_h / source_h)
        scaled = frame.resize(
            (max(1, round(source_w * scale)), max(1, round(source_h * scale))),
            Image.LANCZOS,
        )
        canvas = Image.new(frame.mode, (target_w, target_h), _pad_colour(frame.mode))
        canvas.paste(scaled, ((target_w - scaled.width) // 2, (target_h - scaled.height) // 2))
        return canvas, False

    # cover, and contain when the shape already matches: fill the frame, then
    # take the middle. Centre is the only defensible default without knowing
    # what the subject is, and the reply says a crop happened so it can be
    # argued with.
    scale = max(target_w / source_w, target_h / source_h)
    scaled = frame.resize(
        (max(target_w, round(source_w * scale)), max(target_h, round(source_h * scale))),
        Image.LANCZOS,
    )
    left = (scaled.width - target_w) // 2
    top = (scaled.height - target_h) // 2
    out = scaled.crop((left, top, left + target_w, top + target_h))
    return out, not same_shape


def _pad_colour(mode: str) -> Any:
    return (0, 0, 0, 0) if mode == "RGBA" else (0, 0, 0)


def _crop_side(frame: Any, side: str) -> Any:
    """Keep the named half. center is the middle 50% on both axes."""
    width, height = frame.size
    keep_w = max(1, width // 2)
    keep_h = max(1, height // 2)
    if side == "left":
        return frame.crop((0, 0, keep_w, height))
    if side == "right":
        return frame.crop((width - keep_w, 0, width, height))
    if side == "top":
        return frame.crop((0, 0, width, keep_h))
    if side == "bottom":
        return frame.crop((0, height - keep_h, width, height))
    left = (width - keep_w) // 2
    top = (height - keep_h) // 2
    return frame.crop((left, top, left + keep_w, top + keep_h))


def _apply_crop_box(frame: Any, box: tuple[int, int, int, int]) -> Any:
    left, top, right, bottom = box
    width, height = frame.size
    if left < 0 or top < 0 or right > width or bottom > height or right <= left or bottom <= top:
        raise ValueError(
            f"crop_box {left},{top},{right},{bottom} is outside the image "
            f"({width}x{height})."
        )
    return frame.crop(box)


def _apply_warmth(frame: Any, warmth: float) -> Any:
    """More red and less blue when warm; the reverse when cool."""
    from PIL import Image

    lift = round(warmth * _WARMTH_LIFT)
    if lift == 0:
        return frame
    warmer = [max(0, min(255, i + lift)) for i in range(256)]
    cooler = [max(0, min(255, i - lift)) for i in range(256)]
    if frame.mode == "RGBA":
        red, green, blue, alpha = frame.split()
        return Image.merge(
            "RGBA", (red.point(warmer), green, blue.point(cooler), alpha)
        )
    red, green, blue = frame.convert("RGB").split()
    out = Image.merge("RGB", (red.point(warmer), green, blue.point(cooler)))
    return out


def overlay_font_paths() -> tuple[Path, ...]:
    """Desk face first (Zen Kaku Bold), then IBM Plex. Arial is a last resort."""
    bundled = Path(__file__).resolve().parents[1] / "ui" / "fonts"
    return (
        bundled / "ZenKakuGothicNew-Bold.ttf",
        bundled / "ZenKakuGothicNew-Regular.ttf",
        bundled / "IBMPlexSans-SemiBold.ttf",
        bundled / "IBMPlexSans-Regular.ttf",
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    )


def _load_overlay_font(size: int) -> Any:
    from PIL import ImageFont

    for path in overlay_font_paths():
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _ink(mode: str, rgb: tuple[int, int, int]) -> Any:
    return (*rgb, 255) if mode == "RGBA" else rgb


def _draw_overlay_text(frame: Any, text: str, align: str) -> Any:
    """Stamp paper glyphs with a room-dark stroke so they read on any background."""
    from PIL import ImageDraw

    draw = ImageDraw.Draw(frame)
    width, height = frame.size
    target_w = max(32, int(width * 0.55))
    lo, hi = 12, max(24, int(min(width, height) * 0.22))
    best = _load_overlay_font(hi)
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = _load_overlay_font(mid)
        bbox = draw.textbbox((0, 0), text, font=cand)
        if (bbox[2] - bbox[0]) <= target_w:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    bbox = draw.textbbox((0, 0), text, font=best)
    text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (width - text_w) // 2 - bbox[0]
    if align == "top":
        y = int(height * 0.12) - bbox[1]
    elif align == "bottom":
        y = int(height * 0.88) - text_h - bbox[1]
    else:
        y = (height - text_h) // 2 - bbox[1]
    size = int(getattr(best, "size", 24) or 24)
    stroke = max(2, size // 16)
    draw.text(
        (x, y),
        text,
        font=best,
        fill=_ink(frame.mode, (248, 241, 234)),
        stroke_width=stroke,
        stroke_fill=_ink(frame.mode, (16, 13, 11)),
    )
    return frame
