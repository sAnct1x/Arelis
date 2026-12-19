"""OCR word-box fallback for clicking visible text in Electron / custom-painted windows."""

from __future__ import annotations

import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from arelis.hidden_proc import hidden_run
from arelis.tools.ocr import _tesseract_exe, tesseract_available

_CLEAN_TOKEN = re.compile(r"^[\W_]+|[\W_]+$")


@dataclass(frozen=True)
class OcrBox:
    text: str
    x: float
    y: float
    w: float
    h: float
    conf: float
    line_key: tuple[int, int, int]


def _clean_word(text: str) -> str:
    return _CLEAN_TOKEN.sub("", (text or "").strip()).lower()


def parse_tsv_boxes(tsv: str) -> list[OcrBox]:
    """Parse Tesseract TSV output into level-5 word bounding boxes."""
    boxes: list[OcrBox] = []
    for i, line in enumerate((tsv or "").splitlines()):
        if i == 0 and line.lower().startswith("level"):
            continue
        cols = line.split("\t")
        if len(cols) < 12:
            continue
        try:
            level = int(float(cols[0]))
            block = int(float(cols[2]))
            par = int(float(cols[3]))
            line_num = int(float(cols[4]))
            left = float(cols[6])
            top = float(cols[7])
            width = float(cols[8])
            height = float(cols[9])
            conf = float(cols[10])
        except ValueError:
            continue
        if level != 5 or conf < 0 or width <= 0 or height <= 0:
            continue
        word = cols[11].strip()
        if not word:
            continue
        boxes.append(
            OcrBox(
                text=word,
                x=left,
                y=top,
                w=width,
                h=height,
                conf=conf,
                line_key=(block, par, line_num),
            )
        )
    return boxes


def _span_rect(span: list[OcrBox]) -> tuple[float, float, str]:
    x1 = min(b.x for b in span)
    y1 = min(b.y for b in span)
    x2 = max(b.x + b.w for b in span)
    y2 = max(b.y + b.h for b in span)
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0, " ".join(b.text for b in span)


def match_ocr_phrase(
    boxes: list[OcrBox],
    query: str,
    *,
    nth: int = 0,
) -> tuple[float, float, str] | None:
    """Match a single word or contiguous same-line phrase; returns ``(cx, cy, label)``."""
    raw = " ".join((query or "").strip().split())
    if not raw or not boxes:
        return None
    q_tokens = [_clean_word(tok) for tok in raw.split() if _clean_word(tok)]
    if not q_tokens:
        q_tokens = [raw.lower()]

    lines: dict[tuple[int, int, int], list[OcrBox]] = {}
    for box in boxes:
        lines.setdefault(box.line_key, []).append(box)

    exact_hits: list[tuple[float, float, str]] = []
    sub_hits: list[tuple[float, float, str]] = []
    n_tok = len(q_tokens)
    needle_flat = " ".join(q_tokens)

    for line_boxes in lines.values():
        ordered = sorted(line_boxes, key=lambda b: b.x)
        cleaned = [_clean_word(b.text) or b.text.lower() for b in ordered]
        if n_tok == 1:
            want = q_tokens[0]
            for box, cw in zip(ordered, cleaned, strict=True):
                if cw == want:
                    exact_hits.append(_span_rect([box]))
                elif len(want) >= 3 and want in cw:
                    sub_hits.append(_span_rect([box]))
        else:
            for start in range(0, len(ordered) - n_tok + 1):
                window = ordered[start : start + n_tok]
                win_clean = cleaned[start : start + n_tok]
                if win_clean == q_tokens:
                    exact_hits.append(_span_rect(window))
                elif needle_flat in " ".join(win_clean):
                    sub_hits.append(_span_rect(window))

    hits = exact_hits or sub_hits
    if not hits:
        return None
    if nth > 0:
        return hits[nth - 1] if nth <= len(hits) else None
    return hits[0]


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return ``(left, top, right, bottom)`` for ``hwnd``, or None."""
    if sys.platform != "win32" or not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
        return None
    left, top, right, bottom = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def _run_tsv(path: Path, *, psm: str = "11") -> str:
    exe = _tesseract_exe()
    if not exe or not path.is_file():
        return ""
    try:
        proc = hidden_run(
            [exe, str(path), "stdout", "-l", "eng", "--psm", psm, "tsv"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except Exception:
        # OCR subprocess failed or timed out; fall through to the normal wall path.
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout or ""


def _preprocess_for_ocr(path: Path) -> tuple[Path, int, int] | None:
    """Invert dark-mode screenshots, boost contrast, and upscale 2x for Tesseract."""
    try:
        from PIL import Image, ImageOps, ImageStat

        with Image.open(path) as im:
            gray = im.convert("L")
            if ImageStat.Stat(gray).mean[0] < 128.0:
                gray = ImageOps.invert(gray)
            gray = ImageOps.autocontrast(gray)
            w, h = gray.size
            if w <= 0 or h <= 0:
                return None
            up = gray.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
            handle = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
            tmp = Path(handle.name)
            handle.close()
            up.save(tmp)
            return tmp, w * 2, h * 2
    except Exception:
        # Preprocessing failed on malformed image; keep original path result.
        return None


def _call_tsv(path: Path, psm: str | None = None) -> str:
    if psm is None:
        return _run_tsv(path)
    try:
        return _run_tsv(path, psm=psm)
    except TypeError:
        return _run_tsv(path)


def find_text_in_image(
    path: Path,
    rect: tuple[int, int, int, int],
    query: str,
    *,
    nth: int = 0,
) -> tuple[float, float, str] | None:
    """Run Tesseract TSV on ``path`` and map the matched phrase to ``rect`` coordinates."""
    if not tesseract_available() or not path.is_file():
        return None
    left, top, right, bottom = rect
    win_w = right - left
    win_h = bottom - top
    if win_w <= 0 or win_h <= 0:
        return None
    try:
        from PIL import Image

        with Image.open(path) as im:
            img_w, img_h = im.size
    except Exception:
        # Corrupt or unreadable screenshot; fall through to the normal wall path.
        return None
    if img_w <= 0 or img_h <= 0:
        return None
    hit = match_ocr_phrase(parse_tsv_boxes(_call_tsv(path)), query, nth=nth)
    map_w, map_h = img_w, img_h
    if hit is None:
        proc = _preprocess_for_ocr(path)
        if proc is not None:
            proc_path, proc_w, proc_h = proc
            try:
                for psm in ("11", "6"):
                    boxes = parse_tsv_boxes(_call_tsv(proc_path, psm=psm))
                    hit = match_ocr_phrase(boxes, query, nth=nth)
                    if hit is not None:
                        map_w, map_h = proc_w, proc_h
                        break
            finally:
                proc_path.unlink(missing_ok=True)
    if hit is None:
        return None
    cx, cy, label = hit
    screen_x = left + cx * (win_w / map_w)
    screen_y = top + cy * (win_h / map_h)
    return screen_x, screen_y, label


def find_text_in_window(
    hwnd: int,
    query: str,
    *,
    nth: int = 0,
) -> tuple[float, float, str] | None:
    """Capture ``hwnd`` and locate ``query`` via local Tesseract TSV."""
    if sys.platform != "win32" or not hwnd or not (query or "").strip():
        return None
    if not tesseract_available():
        return None
    rect = window_rect(hwnd)
    if rect is None:
        return None
    from arelis.desktop.pixels import grab_window

    handle = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    tmp = Path(handle.name)
    handle.close()
    try:
        grab_window(hwnd, dest=tmp)
        return find_text_in_image(tmp, rect, query, nth=nth)
    except Exception:
        # Window grab unavailable (e.g. headless or protected); fall through cleanly.
        return None
    finally:
        tmp.unlink(missing_ok=True)
