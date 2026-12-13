"""Annotation marks, scale bars, and astronomical display stretches for image_edit."""

from __future__ import annotations

from typing import Any

from arelis.tools.image_edit_ops import _MAX_EDGE, _ink, _load_overlay_font

_MARK_KINDS = ("arrow", "box", "label")
_STRETCHES = ("linear", "asinh", "log", "zscale")
_MAX_MARKS = 40
_MAX_MARK_TEXT = 80


class _Marks:
    """Parsed annotate / scale_bar / stretch. Inactive when the caller sent none."""

    def __init__(
        self,
        items: tuple[dict[str, Any], ...],
        bar_length: int | None,
        bar_label: str,
        stretch: str,
    ) -> None:
        self.items = items
        self.bar_length = bar_length
        self.bar_label = bar_label
        self.stretch = stretch

    @property
    def active(self) -> bool:
        return bool(self.items or self.bar_length or self.stretch)


def _pixel(value: Any, name: str) -> int:
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError(f"{name} must be a pixel number.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a pixel number.") from None
    if number < 0:
        raise ValueError(f"{name} must be zero or more.")
    return number


def _first(item: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = item.get(key)
        if value is not None and value != "":
            return value
    return None


def _load_json(raw: str, what: str) -> Any:
    import json

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError(what) from None


def _is_unit_fraction(value: Any) -> bool:
    """A fraction of the image edge. Integers stay pixels, including 0 and 1."""
    if isinstance(value, bool) or isinstance(value, int) or value is None or value == "":
        return False
    if isinstance(value, float):
        return 0.0 < value <= 1.0
    text = str(value).strip()
    if "." not in text:
        return False
    try:
        number = float(text)
    except ValueError:
        return False
    return 0.0 < number <= 1.0


def _fraction_value(value: Any) -> float:
    if isinstance(value, float):
        return float(value)
    return float(str(value).strip())


def _zero_pixel(value: Any) -> bool:
    """Missing, or the integer origin. A fraction in (0, 1] is not the origin."""
    if value is None or value == "":
        return True
    if isinstance(value, bool) or _is_unit_fraction(value):
        return False
    if isinstance(value, (int, float)):
        return value == 0
    return str(value).strip() in {"0", "0.0", "+0"}


def _pair_from(value: Any) -> tuple[Any, Any] | None:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return value[0], value[1]
    if isinstance(value, dict):
        x = _first(value, "x", "left")
        y = _first(value, "y", "top")
        if x is None or y is None:
            return None
        return x, y
    if isinstance(value, str) and "," in value:
        parts = [part.strip() for part in value.split(",") if part.strip()]
        if len(parts) >= 2:
            return parts[0], parts[1]
    return None


def _alternate_point(item: dict[str, Any]) -> tuple[Any, Any] | None:
    x1 = item.get("x1")
    y1 = item.get("y1")
    if x1 not in (None, "") and y1 not in (None, "") and not (
        _zero_pixel(x1) and _zero_pixel(y1)
    ):
        return x1, y1
    for key in ("position", "xy", "point", "at", "loc", "coords", "box", "bbox"):
        pair = _pair_from(item.get(key))
        if pair is None or (_zero_pixel(pair[0]) and _zero_pixel(pair[1])):
            continue
        return pair
    return None


def _read_coord(value: Any, name: str) -> tuple[int, float | None]:
    if _is_unit_fraction(value):
        return 0, _fraction_value(value)
    return _pixel(value, name), None


def _placed(item: dict[str, Any], axis: str, span: int) -> int:
    frac = item.get(f"{axis}_frac")
    if frac is not None:
        px = round(float(frac) * span)
        if px < 0:
            return 0
        if px >= span:
            return span - 1
        return px
    return int(item[axis])


def _resolve_mark(item: dict[str, Any], width: int, height: int) -> dict[str, Any]:
    resolved = dict(item)
    resolved["x"] = _placed(item, "x", width)
    resolved["y"] = _placed(item, "y", height)
    if "x2" in item:
        resolved["x2"] = _placed(item, "x2", width)
        resolved["y2"] = _placed(item, "y2", height)
    return resolved


def _one_mark(item: Any, index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(f"annotate item {index} must be an object.")
    kind = str(item.get("kind") or item.get("type") or "").strip().lower()
    if kind not in _MARK_KINDS:
        raise ValueError(f"annotate item {index} kind must be arrow, box, or label.")
    raw_x = _first(item, "x", "left")
    raw_y = _first(item, "y", "top")
    if _zero_pixel(raw_x) and _zero_pixel(raw_y):
        alt = _alternate_point(item)
        if alt is not None:
            raw_x, raw_y = alt
    x, x_frac = _read_coord(raw_x, f"annotate item {index} x")
    y, y_frac = _read_coord(raw_y, f"annotate item {index} y")
    mark: dict[str, Any] = {
        "kind": kind,
        "x": x,
        "y": y,
        "x_frac": x_frac,
        "y_frac": y_frac,
    }
    if kind == "label":
        text = str(item.get("text") or "").replace("\n", " ").strip()
        if not text:
            raise ValueError(f"annotate item {index} needs text.")
        mark["text"] = text[:_MAX_MARK_TEXT]
        return mark
    x2, x2_frac = _read_coord(_first(item, "x2", "right"), f"annotate item {index} x2")
    y2, y2_frac = _read_coord(_first(item, "y2", "bottom"), f"annotate item {index} y2")
    mark["x2"] = x2
    mark["y2"] = y2
    mark["x2_frac"] = x2_frac
    mark["y2_frac"] = y2_frac
    fractions = (x_frac, y_frac, x2_frac, y2_frac)
    if kind == "box" and not any(frac is not None for frac in fractions):
        if x2 <= x or y2 <= y:
            raise ValueError(f"annotate item {index} box needs x < x2 and y < y2.")
    if kind == "arrow" and not any(frac is not None for frac in fractions):
        if x == x2 and y == y2:
            raise ValueError(f"annotate item {index} arrow needs two different points.")
    return mark


def _read_annotate(raw: Any) -> list[dict[str, Any]]:
    if raw is None or raw == "" or raw == []:
        return []
    if isinstance(raw, str):
        raw = _load_json(raw, "annotate must be a list of arrow, box, and label items.")
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise ValueError("annotate must be a list of arrow, box, and label items.")
    if len(raw) > _MAX_MARKS:
        raise ValueError(f"annotate takes at most {_MAX_MARKS} items.")
    return [_one_mark(item, index) for index, item in enumerate(raw, start=1)]


def _read_scale_bar(raw: Any) -> tuple[int | None, str]:
    if raw is None or raw == "" or raw == []:
        return None, ""
    if raw == {}:
        raise ValueError("scale_bar needs a length in pixels and a label.")
    if isinstance(raw, str):
        raw = _load_json(raw, "scale_bar needs a length in pixels and a label.")
    label = ""
    length_raw: Any = None
    if isinstance(raw, dict):
        length_raw = _first(raw, "length", "px")
        label = str(raw.get("label") or raw.get("text") or "").strip()
    elif isinstance(raw, (list, tuple)):
        if not raw:
            raise ValueError("scale_bar needs a length in pixels and a label.")
        length_raw = raw[0]
        if len(raw) > 1 and raw[1] is not None:
            label = str(raw[1]).strip()
    elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
        length_raw = raw
    else:
        raise ValueError("scale_bar needs a length in pixels and a label.")
    length = _pixel(length_raw, "scale_bar length")
    if length < 1:
        raise ValueError("scale_bar length must be at least 1 pixel.")
    if length > _MAX_EDGE:
        raise ValueError("scale_bar length is too long.")
    label = label.replace("\n", " ").strip()
    if not label:
        label = f"{length} px"
    return length, label[:_MAX_MARK_TEXT]


def _read_stretch(raw: Any) -> str:
    if raw is None or raw == "" or raw is False:
        return ""
    mode = str(raw).strip().lower()
    if mode in {"none", "off"}:
        return ""
    if mode not in _STRETCHES:
        raise ValueError("stretch must be linear, asinh, log, or zscale.")
    return mode


def _read_marks(kwargs: dict[str, Any]) -> _Marks:
    items = _read_annotate(kwargs.get("annotate"))
    length, label = _read_scale_bar(kwargs.get("scale_bar"))
    stretch = _read_stretch(kwargs.get("stretch"))
    return _Marks(tuple(items), length, label, stretch)


def _apply_stretch(frame: Any, mode: str) -> Any:
    """Pointwise display stretch. The array shape is the pixel grid, unchanged."""
    import numpy as np
    from PIL import Image

    try:
        from astropy.visualization import (
            AsinhStretch,
            ImageNormalize,
            LinearStretch,
            LogStretch,
            ZScaleInterval,
        )
    except ImportError:
        raise ValueError(
            "stretch needs astropy, which is not installed in this copy."
        ) from None

    alpha = frame.getchannel("A") if frame.mode == "RGBA" else None
    values = np.asarray(frame.convert("RGB"), dtype=np.float64)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return frame
    lo = float(finite.min())
    hi = float(finite.max())
    if hi <= lo:
        return frame

    if mode == "zscale":
        sample = values.mean(axis=-1)
        vmin, vmax = ZScaleInterval().get_limits(sample)
        if not np.isfinite(vmin) or not np.isfinite(vmax) or float(vmax) <= float(vmin):
            vmin, vmax = lo, hi
        norm = ImageNormalize(
            values, vmin=float(vmin), vmax=float(vmax), stretch=LinearStretch()
        )
    else:
        stretches = {
            "linear": LinearStretch(),
            "asinh": AsinhStretch(),
            "log": LogStretch(),
        }
        norm = ImageNormalize(values, vmin=lo, vmax=hi, stretch=stretches[mode])
    scaled = np.asarray(norm(values), dtype=np.float64)
    scaled = np.nan_to_num(scaled, nan=0.0, posinf=1.0, neginf=0.0)
    scaled = np.clip(np.rint(scaled * 255.0), 0, 255).astype(np.uint8)
    if scaled.shape != values.shape:
        raise ValueError("stretch must keep the pixel size.")
    out = Image.fromarray(scaled, mode="RGB")
    if alpha is not None:
        out = out.convert("RGBA")
        out.putalpha(alpha)
    return out


def _require_inside(width: int, height: int, x: int, y: int, name: str) -> None:
    if x >= width or y >= height:
        raise ValueError(f"{name} at {x},{y} is outside the {width}x{height} image.")


def _draw_arrow(draw: Any, item: dict[str, Any], mode: str, weight: int) -> None:
    import math

    x1, y1 = int(item["x"]), int(item["y"])
    x2, y2 = int(item["x2"]), int(item["y2"])
    ink = _ink(mode, (248, 241, 234))
    edge = _ink(mode, (16, 13, 11))
    draw.line((x1, y1, x2, y2), fill=edge, width=weight + 2)
    draw.line((x1, y1, x2, y2), fill=ink, width=weight)
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    head = max(8, weight * 4)
    px, py = -uy, ux
    tip = (x2, y2)
    left = (x2 - ux * head + px * head * 0.45, y2 - uy * head + py * head * 0.45)
    right = (x2 - ux * head - px * head * 0.45, y2 - uy * head - py * head * 0.45)
    draw.polygon((tip, left, right), fill=edge)
    inset = max(1, weight // 2)
    draw.polygon(
        (
            tip,
            (left[0] + ux * inset, left[1] + uy * inset),
            (right[0] + ux * inset, right[1] + uy * inset),
        ),
        fill=ink,
    )


def _draw_label(draw: Any, frame: Any, item: dict[str, Any]) -> None:
    text = str(item["text"])
    size = max(14, min(frame.size) // 18)
    font = _load_overlay_font(size)
    bbox = draw.textbbox((0, 0), text, font=font)
    x = int(item["x"]) - bbox[0]
    y = int(item["y"]) - bbox[1]
    stroke = max(2, size // 16)
    draw.text(
        (x, y),
        text,
        font=font,
        fill=_ink(frame.mode, (248, 241, 234)),
        stroke_width=stroke,
        stroke_fill=_ink(frame.mode, (16, 13, 11)),
    )


def _draw_scale_bar(draw: Any, frame: Any, length: int, label: str) -> None:
    width, height = frame.size
    margin = max(8, min(28, width // 16, height // 16))
    if length > width - 2 * margin:
        raise ValueError(
            f"scale bar of {length}px does not fit in a {width}px wide image."
        )
    bar_h = max(4, min(width, height) // 80)
    x0 = margin
    y0 = height - margin - bar_h
    edge = _ink(frame.mode, (16, 13, 11))
    ink = _ink(frame.mode, (248, 241, 234))
    draw.rectangle((x0 - 1, y0 - 1, x0 + length + 1, y0 + bar_h + 1), fill=edge)
    draw.rectangle((x0, y0, x0 + length, y0 + bar_h), fill=ink)
    size = max(12, min(width, height) // 22)
    font = _load_overlay_font(size)
    bbox = draw.textbbox((0, 0), label, font=font)
    text_h = bbox[3] - bbox[1]
    text_x = x0 - bbox[0]
    text_y = y0 - text_h - 4 - bbox[1]
    if text_y < 2:
        text_y = 2
    draw.text(
        (text_x, text_y),
        label,
        font=font,
        fill=ink,
        stroke_width=max(1, size // 16),
        stroke_fill=edge,
    )


def _draw_marks(frame: Any, marks: _Marks) -> Any:
    from PIL import ImageDraw

    width, height = frame.size
    draw = ImageDraw.Draw(frame)
    weight = max(2, min(width, height) // 120)
    for index, item in enumerate(marks.items, start=1):
        resolved = _resolve_mark(item, width, height)
        kind = resolved["kind"]
        name = f"annotate item {index}"
        _require_inside(width, height, int(resolved["x"]), int(resolved["y"]), name)
        if kind == "label":
            _draw_label(draw, frame, resolved)
            continue
        _require_inside(width, height, int(resolved["x2"]), int(resolved["y2"]), name)
        if kind == "box" and (
            int(resolved["x2"]) <= int(resolved["x"]) or int(resolved["y2"]) <= int(resolved["y"])
        ):
            raise ValueError(f"{name} box needs x < x2 and y < y2.")
        if kind == "arrow" and int(resolved["x"]) == int(resolved["x2"]) and int(
            resolved["y"]
        ) == int(resolved["y2"]):
            raise ValueError(f"{name} arrow needs two different points.")
        if kind == "box":
            draw.rectangle(
                (resolved["x"], resolved["y"], resolved["x2"], resolved["y2"]),
                outline=_ink(frame.mode, (16, 13, 11)),
                width=weight + 2,
            )
            draw.rectangle(
                (resolved["x"], resolved["y"], resolved["x2"], resolved["y2"]),
                outline=_ink(frame.mode, (248, 241, 234)),
                width=weight,
            )
            continue
        _draw_arrow(draw, resolved, frame.mode, weight)
    if marks.bar_length:
        _draw_scale_bar(draw, frame, marks.bar_length, marks.bar_label)
    if frame.size != (width, height):
        raise ValueError("marks must keep the pixel size.")
    return frame
