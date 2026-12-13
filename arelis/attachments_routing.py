"""Attachment kinds, image intent detection, tool routing, and turn parsing."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Plain text readable via workspace action=read (logs included — not "other").
_TEXT = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".log",
        ".out",
        ".err",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".env",
        ".jsonl",
        ".py",
        ".pyi",
    }
)
_DATA = frozenset({".json", ".csv", ".tsv", ".tab", ".xlsx", ".xls"})
_PDF = frozenset({".pdf"})
# Word, slides, LaTeX and science data: doc_extract reads them all.
_DOC = frozenset(
    {".docx", ".pptx", ".tex", ".fits", ".fit", ".fts", ".h5", ".hdf5", ".he5", ".nc", ".nc4"}
)
_IMAGE = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})

_UNSAFE = re.compile(r"[^\w.\- ()\[\]]+", re.UNICODE)

# Short affirmations that mean "do what you just offered" (attachment follow-ups).
_SHORT_AFFIRM = re.compile(
    r"(?i)^\s*("
    r"y(?:ea+|eah|ep|up|es)|"
    r"sure|ok(?:ay)?|please|"
    r"go\s+ahead|do\s+it|"
    r"sounds?\s+good|"
    r"line\s+by\s+line|"
    r"summarize\s+(?:it|that|them)|"
    r"yes\s+please|"
    r"please\s+do"
    r")\.?\s*$"
)

_ATTACH_LINE = re.compile(
    r"^\s*-\s+(?P<path>\S+)\s+\((?P<kind>[a-z]+)\)"
    r"(?:\s+source=(?P<source>.+?))?"
    r"(?:\s+→\s+.+)?"
    r"\s*$",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True)
class Attachment:
    """One staged file ready for USER_MESSAGE / tools."""

    id: str
    name: str
    path: str  # workspace-relative posix (under data/drops/…)
    source_path: str
    kind: str
    bytes: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StageResult:
    ok: list[Attachment]
    errors: list[str]


def detect_kind(path: Path | str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in _TEXT:
        return "text"
    if suffix in _DATA:
        return "data"
    if suffix in _PDF:
        return "pdf"
    if suffix in _DOC:
        return "doc"
    if suffix in _IMAGE:
        return "image"
    return "other"


# User asked to read glyphs in an image (not merely describe it).
# "add text in this image" is an overlay, not OCR — wants_image_edit wins first.
_IMAGE_TEXT_ASK = re.compile(
    r"(?i)\b("
    r"ocr|"
    r"extract\s+text|"
    r"read\s+(?:the\s+)?text|"
    r"what(?:'s|\s+is)\s+written|"
    r"transcribe|"
    r"text\s+in\s+(?:this\s+)?(?:image|photo|screenshot|png)"
    r")\b"
)

# User asked for the picture itself to come back changed, not described. Without
# this the routing block told her to call vision, which can only look, and she
# spent the turn hunting for a tool that would do it -- ending on the image
# generator, which produced a different picture at the requested size.
# Overlay phrasing ("add text right in the middle that says Arelis") used to
# parse as send_sms(to="right in the middle") because of the bare "text" verb.
# Pixel-exact work on a file that already exists. "Turn this into a watercolor"
# is generative restyle (image + path), not this — only named product sizes
# and arithmetic on pixels count here.
_IMAGE_EDIT_ASK = re.compile(
    r"(?i)\b("
    r"resize|resized|resizing|"
    r"re-?scale|scale\s+(?:it|this|that|the\s+image)|"
    r"crop|cropped|"
    r"rotate|rotated|upside[\s-]?down|"
    r"flip|flipped|mirror|"
    r"grayscale|greyscale|black[\s-]?and[\s-]?white|\bb\s*&\s*w\b|"
    r"blur|blurred|"
    r"invert|inverted|"
    r"vibrant|vibrance|saturate|saturation|"
    r"brighten|brighter|darken|darker|"
    r"contrast|sharpen|sharper|"
    r"thumbnail|"
    r"upscale|upscaled|upscaling|"
    r"enlarge|enlarged|"
    r"(?:make|blow)\s+(?:it|this|that)\s+(?:up|bigger|larger)|"
    r"scale\s*=\s*2|"
    r"(?:make|do|scale)\s+(?:it|this|that)\s+2x|"
    r"\b2x\s+(?:bigger|larger|please)\b|"
    r"twice\s+(?:as\s+)?(?:big|large)|"
    r"twice\s+the\s+size|"
    r"(?:make|convert|turn)\s+(?:it|this|that)\s+into\s+(?:an?\s+)?"
    r"(?:youtube\s+|instagram\s+|tiktok\s+)?"
    r"(?:thumbnail|banner|wallpaper|icon|avatar|story)|"
    r"aspect\s+ratio|"
    r"\d{2,5}\s*(?:x|\u00d7|by)\s*\d{2,5}|"
    r"edit\s+(?:the\s+|this\s+|that\s+)?(?:picture|image|photo|png)"
    r"(?:\s+you\s+just\s+(?:created|generated|made))?|"
    r"(?:add|put|overlay|write)\s+(?:the\s+)?"
    r"(?:text|caption|title|watermark)(?!\s+message)\s+"
    r"(?:right\s+)?"
    r"(?:in\s+the\s+(?:middle|center|centre)|on\s+(?:to\s+)?"
    r"(?:the\s+)?(?:image|picture|photo|png)|that\s+says|onto)|"
    r"(?:add|put)\s+(?:a\s+)?(?:caption|title|watermark)\s+on|"
    r"text\s+(?:right\s+)?in\s+the\s+(?:middle|center|centre)|"
    r"(?:convert|save|export)\b.{0,160}\b(?:to|as)\s+(?:a\s+)?(?:jpg|jpeg|png|webp|tiff?|bmp)|"
    r"\d{2,4}\s*(?:px|pixels?)\s+wide"
    r")\b"
)

# Generative change of an existing picture: needs Comfy img2img, not Pillow.
_IMAGE_RESTYLE_ASK = re.compile(
    r"(?i)\b("
    r"in\s+the\s+style\s+of|"
    r"restyle|re-?style|"
    r"re-?imagine|reimagine|"
    r"re-?draw|redraw|"
    r"img2img|"
    r"(?:watercolor|watercolour)\s+restyle|"
    r"(?:look|looks)\s+like\s+(?:an?\s+)?"
    r"(?:watercolor|watercolour|oil\s+painting|painting|sketch|"
    r"anime|cartoon|comic|photograph|photoreal|cinematic|illustration)|"
    r"make\s+(?:it|this|that|the\s+(?:picture|image|photo|png)"
    r"(?:\s+you\s+just\s+(?:created|generated|made))?)\s+look\s+like|"
    r"give\s+(?:it|this|that)\s+a\s+"
    r"(?:watercolor|watercolour|oil|anime|sketch|painted)\s+look|"
    r"(?:as|into)\s+a\s+(?:watercolor|watercolour|oil\s+painting|"
    r"painting|sketch|anime|cartoon|comic|photograph)|"
    r"(?:make|convert|turn)\s+(?:it|this|that)\s+into\s+(?:an?\s+)?"
    r"(?:watercolor|watercolour|oil(?:\s+painting)?|painting|sketch|"
    r"anime|cartoon|comic|photograph)"
    r")\b"
)

# Comfy surgical work on a file that already exists. Pixel crop/scale is
# image_edit — this is rembg, outpaint, or a generative region inpaint.
_IMAGE_SURGICAL_ASK = re.compile(
    r"(?i)\b("
    r"(?:remove|cut\s+out|erase|knock\s+out)\s+(?:the\s+)?background|"
    r"background\s+(?:remov(?:al|e)|cut.?out)|"
    r"outpaint|uncrop|"
    r"extend\s+(?:the\s+)?(?:canvas|image|picture|photo|png)|"
    r"(?:remove|change|replace|inpaint)\s+(?:the\s+)?"
    r"(?:left|right|top|bottom|center|centre)\s+"
    r"(?:of\s+(?:the\s+)?(?:picture|image|photo|png|shot)|"
    r"side|region|area|part|half)"
    r")\b"
)

# Batch generate. "another four" / "n=4" / "four versions".
_IMAGE_VARIATIONS_ASK = re.compile(
    r"(?i)\b("
    r"(?:four|4)\s+(?:versions?|variations?|variants?)|"
    r"another\s+(?:four|4)(?:\s+(?:versions?|variations?|variants?))?|"
    r"n\s*=\s*[1-4]"
    r")\b"
)

# Reproduce the last generate with the seed in its sidecar.
_IMAGE_SAME_SEED = re.compile(
    r"(?i)\b("
    r"same\s+seed|"
    r"reproduce(?:\s+that\s+(?:image|picture))?|"
    r"(?:do|make|generate|draw|render)\s+(?:it|that|this)\s+again|"
    r"again\s+with\s+(?:the\s+)?same\s+seed|"
    r"rerun\s+that\s+(?:image|picture)"
    r")\b"
)

# Pasted-photo identity, not camera Point-and-Ask and not "who are you".
_PERSON_IDENTIFY = re.compile(
    r"(?i)\b("
    r"who\s+is\s+(?:this|that|he|she|they)|"
    r"who(?:'s|\s+is)\s+(?:in|on)\s+(?:this|the)\s+(?:photo|picture|image)|"
    r"identify\s+(?:this|that)\s+(?:person|man|woman|people)|"
    r"name\s+(?:this|that)\s+(?:person|man|woman)"
    r")\b"
)

# "add text … that says Arelis, centered perfectly"
_OVERLAY_SAYS = re.compile(
    r"(?is)\b(?:add|put|overlay|write)\s+(?:the\s+)?"
    r"(?:text|caption|title|watermark)\b.{0,120}?"
    r"(?:that\s+)?(?:says|saying|reading)\s+"
    r"""['"]?(?P<text>.+?)['"]?"""
    r"(?=\s*,?\s*(?:centered|centred|perfectly|"
    r"(?:right\s+)?in\s+the\s+(?:middle|center|centre))|[.!]?\s*$)"
)
_OVERLAY_QUOTED = re.compile(
    r"(?i)\b(?:add|put|overlay|write)\s+(?:the\s+)?"
    r"(?:text\s+)?"
    r"""['"](?P<text>[^'"]+)['"]"""
)
_OVERLAY_TRAIL = re.compile(
    r"(?i)\s*,?\s*(?:centered|centred|perfectly|"
    r"(?:right\s+)?in\s+the\s+(?:middle|center|centre)).*$"
)


def wants_image_text(user_text: str = "") -> bool:
    """True when the user asked to read text *in* an image (OCR), not describe it."""
    raw = user_text or ""
    # Overlay ("add text in this image that says …") is image_edit, not OCR.
    if wants_image_edit(raw):
        return False
    return bool(_IMAGE_TEXT_ASK.search(raw))


def wants_image_restyle(user_text: str = "") -> bool:
    """True when the ask is a generative restyle of a picture that already exists."""
    return bool(_IMAGE_RESTYLE_ASK.search(user_text or ""))


def wants_image_surgical(user_text: str = "") -> bool:
    """True for rembg / outpaint / region inpaint, Comfy, not Pillow crop."""
    return bool(_IMAGE_SURGICAL_ASK.search(user_text or ""))


def wants_image_variations(user_text: str = "") -> bool:
    """True for four versions / variations / n=4, image with n, not a crop."""
    return bool(_IMAGE_VARIATIONS_ASK.search(user_text or ""))


def wants_same_seed(user_text: str = "") -> bool:
    """True when they want the last generate reproduced, not a new roll."""
    return bool(_IMAGE_SAME_SEED.search(user_text or ""))


def wants_image_edit(user_text: str = "") -> bool:
    """True when the ask is to change the picture: size, crop, overlay, or strength."""
    raw = user_text or ""
    if wants_image_restyle(raw) or wants_image_surgical(raw):
        return False
    from arelis.core.claims import detect_cas_ask

    if detect_cas_ask(raw):
        return False
    return bool(_IMAGE_EDIT_ASK.search(raw))


def wants_person_identify(user_text: str = "") -> bool:
    """True for a pasted-photo 'who is this?', not camera Point-and-Ask."""
    return bool(_PERSON_IDENTIFY.search(user_text or ""))


def overlay_text_from_ask(user_text: str = "") -> str:
    """Glyphs to stamp on a picture, or '' when the ask is not an overlay."""
    raw = (user_text or "").strip()
    if not raw:
        return ""
    for pat in (_OVERLAY_SAYS, _OVERLAY_QUOTED):
        hit = pat.search(raw)
        if not hit:
            continue
        text = (hit.group("text") or "").strip().strip("\"'")
        text = _OVERLAY_TRAIL.sub("", text).strip(" ,.")
        if text:
            return text[:80]
    return ""


# Drive, ./, ../, a real absolute path, or a bare filename. The lookbehind keeps
# a URL and the tail of outputs/images/demo.png from being captured as their own
# file. Those stay on path_from_text. A token is staged only when it is a real
# image on disk, not because the sentence used a see-verb.
_IMG_EXT = r"(?:png|jpe?g|webp|gif)"
_TYPED_IMAGE_TOKEN = re.compile(
    rf"(?i)(?<![A-Za-z0-9_./\\])(?:"
    rf"[A-Za-z]:[\\/][^\s\"'<>|]+?\.{_IMG_EXT}"
    rf"|\.{{1,2}}[\\/][^\s\"'<>|]+?\.{_IMG_EXT}"
    rf"|/(?!/)[^\s\"'<>|]+?\.{_IMG_EXT}"
    rf"|[A-Za-z0-9][^\s\"'<>|/\\]*\.{_IMG_EXT}"
    rf")(?!\.\w)"
)


def route_tool(kind: str, user_text: str = "") -> str:
    """Pick the tool for an attachment kind given the user's ask."""
    kind = (kind or "other").strip().lower()
    from arelis.core.email_complete import looks_like_compose_email

    if looks_like_compose_email(user_text):
        return "send_email"
    if kind == "image":
        # Overlay / resize beats OCR: "add text in this image" is not a read.
        # Restyle is Comfy img2img (image + path), not Pillow.
        if (
            wants_image_restyle(user_text)
            or wants_image_surgical(user_text)
            or wants_image_variations(user_text)
        ):
            return "image"
        if wants_image_edit(user_text):
            return "image_edit"
        if wants_image_text(user_text):
            return "ocr"
        return "vision"
    if kind in {"pdf", "doc"}:
        return "doc_extract"
    if kind == "data":
        return "analyze"
    if kind == "text":
        return "workspace read"
    return "(unsupported, say what you can)"


_ATTACH_KIND_LINE = re.compile(
    r"^\s*-\s+\S+\s+\((?P<kind>[a-z]+)\)",
    re.IGNORECASE | re.MULTILINE,
)


def attachment_kinds_from_turn(text: str) -> set[str]:
    """Parse kinds from an Attachments-for-this-turn block in the user message."""
    raw = text or ""
    if "Attachments for this turn" not in raw:
        return set()
    return {m.group("kind").lower() for m in _ATTACH_KIND_LINE.finditer(raw)}


def is_short_affirmation(text: str) -> bool:
    """True for bare yes/yea/ok-style replies that continue a prior offer."""
    return bool(_SHORT_AFFIRM.match((text or "").strip()))


def parse_attachments_from_turn(text: str) -> list[dict[str, Any]]:
    """Pull path/kind/source rows from an Attachments-for-this-turn block."""
    raw = text or ""
    if "Attachments for this turn" not in raw:
        return []
    rows: list[dict[str, Any]] = []
    for match in _ATTACH_LINE.finditer(raw):
        path = (match.group("path") or "").strip()
        if not path:
            continue
        source = (match.group("source") or "").strip()
        # Re-detect kind from path so a prior "other" .log becomes text after fixes.
        rows.append(
            {
                "path": path,
                "name": Path(path).name,
                "kind": detect_kind(path),
                "source_path": source,
            }
        )
    return rows


def split_attachments_turn(text: str) -> tuple[str, str]:
    """Split a user turn into (attachments_block, ask). Ask may be empty."""
    raw = text or ""
    marker = "Attachments for this turn"
    if marker not in raw:
        return "", raw.strip()
    start = raw.find(marker)
    # Block ends at the first blank line after the last attachment/rule line,
    # or at end of string.
    rest = raw[start:]
    parts = rest.split("\n\n", 1)
    block = parts[0].strip()
    ask = parts[1].strip() if len(parts) > 1 else ""
    return block, ask


NEW_SESSION_TITLE = "new chat"


def display_session_title(raw: str) -> str:
    """History / phone label. Blank threads read as ``new chat``, not untitled."""
    text = (raw or "").strip()
    if not text or text in {"(untitled)", "untitled"}:
        return NEW_SESSION_TITLE
    if text.startswith("Attachments for this turn") or "\nAttachments for this turn" in text:
        return session_title_from_turn(text) or NEW_SESSION_TITLE
    if text.startswith("Continue the prior request"):
        return session_title_from_turn(text) or NEW_SESSION_TITLE
    return text


def session_title_from_turn(content: str, *, max_len: int = 80) -> str:
    """Human session title from a user turn, never the attachments boilerplate.

    Attach turns are stored as ``Attachments for this turn…\\n\\n{ask}``. Using
    the first line raw made History look like a system prompt dump.
    """
    raw = (content or "").strip()
    if not raw:
        return ""
    _block, ask = split_attachments_turn(raw)
    text = ask.strip() if ask.strip() else raw
    # Affirmation continuations: prefer "Prior ask:" when present.
    prior = re.search(
        r"(?im)^Prior ask:\s*(.+)$",
        text,
    )
    if prior:
        text = prior.group(1).strip()
    if text.startswith("Attachments for this turn"):
        for line in text.splitlines()[1:]:
            line = line.strip()
            if not line.startswith("- "):
                continue
            path = line[2:].split(" (", 1)[0].strip()
            name = Path(path).name
            if name:
                return f"Attached {name}"[:max_len]
        return "Attached files"
    first = text.splitlines()[0].strip()
    if not first or first.startswith("Attachments for this turn"):
        return "Attached files"
    if first.startswith("Continue the prior request"):
        return "Attached files"
    return first[:max_len]
