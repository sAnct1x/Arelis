"""Regex patterns and ExactnessNeed dataclass for claims."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Clear arithmetic / percentage / "what is X of Y" — must use calculator.
# Bare "x" as multiply needs spaces (filenames like beam-1965x1106.png are NOT math).
# "17 x 19" / "3 x 4". Spaces are required so an unspaced image dimension
# (1965x1106) never matches — which was the whole guard, and it does not hold:
# "1280 x 720 pixels" is how a person writes a size. See _PICTURE_SIZE.
_SPACED_TIMES = re.compile(
    r"\b(?:\d+(?:\.\d+)?)\s+x\s+(?:\d+(?:\.\d+)?)\b",
    re.I,
)

# Words that make a pair of numbers a shape rather than a multiplication. A
# resolution is not a sum, and forcing the calculator onto one ends where it did
# in practice: calculator(expression="1280, 720"), which is not an expression,
# followed by a refusal for a request that had nothing to calculate.
_PICTURE_SIZE = re.compile(
    r"(?i)\b("
    r"px|pixels?|"
    r"thumbnail|resolution|dimensions?|aspect\s+ratio|"
    r"resize|resized|resizing|crop|cropped|"
    r"wallpaper|banner|canvas|"
    r"image|images|photo|photos|picture|pictures|screenshot"
    r")\b"
)

# ISO datetimes and clock faces are not subtraction. `2026-09-06T15:00:00`
# used to match `_ARITH_PAIR` as `2026-09`, then a successful agenda create
# was overwritten with "this needs a calculator result".
_ISO_DT = re.compile(r"\b(?:\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2})?)?")
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
# YYYYMMDD-HHMMSS job/episode ids are not subtraction. Live 2026-09-21:
# forgetting "e2e episode 20260810-011327-7c7369" forced calculator, then
# refused the turn with "this needs a calculator result".
_COMPACT_STAMP = re.compile(r"\b\d{8}-\d{6}(?:-[0-9a-fA-F]+)?\b")

# "1960-2026" is a span, not subtraction. "what is 17-3" still matches
# the what-is pattern below and stays math.
_ARITH_PAIR = re.compile(
    r"\b(?:\d+(?:\.\d+)?)\s*"
    r"(?:\+|plus|-|minus|times|\*|\u00d7|/|divided\s+by)\s*"
    r"(?:\d+(?:\.\d+)?)\b",
    re.I,
)
_YEAR_RANGE = re.compile(r"\b(?:1\d{3}|20\d{2})\s*[-–—]\s*(?:1\d{3}|20\d{2})\b")
# "2-3 hours" / "1-2 days" is a span in a story. Live 2026-09-21: a rant
# about Grok 4.6 that mentioned those ranges was refused with
# "this needs a calculator result".
# A numbered outline is not an operand. Live 2026-09-26: "what is
# speculation …\n5. Sources" on a JWST report ask refused the turn
# with the calculator sentence. The what-is window is DOTALL, so the
# section number counted.
_OUTLINE_ITEM = re.compile(r"(?m)^\s*\d{1,2}\.\s+")
# A file name or path ("m31.png", "C:\\pics\\m31.png", "run2/m31.fits").
# Its digits name the file; they are not numbers to compute.
_FILE_TOKEN = re.compile(
    r"(?i)[\w:\\/.~-]*[\w-]\.(?:png|jpe?g|gif|webp|bmp|tiff?|fits?|csv|tsv|tab|"
    r"json|xlsx?|pdf|docx?|txt|md|py|log|ya?ml)\b"
)
_QUANTITY_RANGE = re.compile(
    r"(?i)\b\d+(?:\.\d+)?\s*[-–—]\s*\d+(?:\.\d+)?\s+"
    r"(?:hours?|hrs?|days?|weeks?|months?|years?|"
    r"mins?|minutes?|secs?|seconds?|"
    r"times?|turns?|rounds?|steps?|"
    r"pages?|files?|tests?)\b"
)
_PEDAGOGICAL_DERIVE = re.compile(r"(?i)\bderiv(?:e|ation|ing)\b")
_REPORT_FILE_ASK = re.compile(
    r"(?i)\b(research\s+report|write\s+a\s+report|multi-?source|pdf|docx)\b"
)

_MATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:what\s+is|what's|calculate|compute|how\s+much\s+is|"
        r"how\s+much\s+does)\b.{0,80}?"
        r"(?:\d|percent|%)",
        re.I | re.S,
    ),
    re.compile(r"\b\d+(?:\.\d+)?\s*%\s+of\s+\d+", re.I),
    _ARITH_PAIR,
    _SPACED_TIMES,
    re.compile(
        r"\b(?:square\s+root|sqrt|factorial|mod(?:ulo)?)\b.{0,30}\d",
        re.I | re.S,
    ),
    re.compile(r"(?i)\bhalf\s+of\s+\d"),
    re.compile(r"(?i)\bto\s+the\s+power\s+of\s+\d"),
    re.compile(r"(?i)\b(?:how\s+many\s+)?days?\s+in\s+\d+(?:\.\d+)?\s+weeks?\b"),
)

# A slash in a date, an event, or "24/7" is not division unless the ask
# clearly wants a number ("as a decimal", "divided by", or digit-op-digit).
# A bare year in a title ("the plot of 1984") is not an operand either.
# A year inside "1500 + 2000" or "square root of 1600" is.
_CLEAR_MATH_CUE = re.compile(
    r"(?i)(?:%|\*|\^|\btimes\b|\bplus\b|\bminus\b|\bdivided\s+by\b|"
    r"\bas\s+a\s+(?:decimal|fraction|percent)\b)"
)
# Digit, operator, digit. The letter x and the times sign both count.
_OPERATOR_PAIR_CUE = re.compile(
    r"(?i)\d+(?:\.\d+)?\s*[+x×*/-]\s*\d+(?:\.\d+)?"
)
_SQUARE_ROOT_OF = re.compile(r"(?i)\b(?:square\s+root|sqrt)\b(?:\s+of)?\s+\d")
# Skip a month/day slash only when the ask is about a date or an event.
_DATE_EVENT_ASK = re.compile(
    r"(?i)(?:"
    r"\bwhat\s+was\b"
    r"|\bhappened\b"
    r"|\b24/7\b"
    r"|(?<![\d/.])(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/(?:\d{2}|\d{4})(?![\d/])"
    r")"
)


def _operator_pair_cue(text: str) -> bool:
    """True when a number is clearly an operand, not a year in a sentence."""
    if _OPERATOR_PAIR_CUE.search(text):
        return True
    if _SQUARE_ROOT_OF.search(text):
        return True
    return False


_NOT_DIVISION_SLASH = re.compile(
    r"(?<![\d/.])(?:"
    r"(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])(?:/(?:\d{2}|\d{4}))?"
    r"|24/7"
    r")(?![\d/])"
)
_PROSE_YEAR = re.compile(r"\b(?:1[0-9]{3}|20[0-9]{2})\b")

# Spoken duration / orbital period / age-in-planet-years. Bare "how many days
# until Friday" is a calendar wait, not this. A year at N AU or "11.86 years
# in days" is arithmetic the calculator (or units) has to do.
_PLANET_WORD = (
    r"mercury|venus|mars|jupiter|saturn|uranus|neptune|pluto|"
    r"planet"
)
_DURATION_MATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"(?i)\b(?:how\s+long|how\s+many\s+(?:earth\s+)?days|"
        rf"year\s+(?:feel|last))\b.{{0,120}}\b(?:year|orbit)\b.{{0,80}}"
        rf"\b(?:\bau\b|astronomical\s+units?|{_PLANET_WORD})\b"
    ),
    re.compile(
        rf"(?i)\b(?:a\s+)?(?:year|orbit(?:al)?\s+period)\s+"
        rf"(?:on|at|for)\b.{{0,60}}\b(?:\bau\b|astronomical\s+units?|{_PLANET_WORD})\b"
    ),
    re.compile(
        r"(?i)\b(?:how\s+many|how\s+long)\b.{0,48}\b(?:earth\s+)?days?\b"
        r".{0,24}\b(?:is|in|are)\b.{0,24}(?<![\d.])\d+(?:\.\d+)?\s*years?\b"
    ),
    re.compile(
        r"(?i)(?<![\d.])\d+(?:\.\d+)?\s*years?\b\s*(?:in|to|into|as)\s+"
        r"(?:earth\s+)?days?\b"
    ),
    re.compile(
        r"(?i)\b(?:earth\s+)?days?\s+is\s+(?<![\d.])\d+(?:\.\d+)?\s*years?\b"
    ),
    re.compile(
        rf"(?i)\b(?:how\s+old|age|old\s+am\s+i)\b.{{0,80}}"
        rf"\b(?:{_PLANET_WORD})\s+years?\b"
    ),
    re.compile(
        rf"(?i)\bborn\b.{{0,80}}\b(?:{_PLANET_WORD})\s+years?\b"
    ),
)

# Integrals / derivatives are not calculator arithmetic — do not force calc.
_SYMBOLIC_MATH = re.compile(
    r"(?i)\b("
    r"integral|integrate|antiderivative|"
    r"derivative|differentiate|differentiating|"
    r"d/dx|partial\s+derivative|"
    r"limit\s+as|symbolic|"
    r"\bode\b|differential\s+equation|"
    r"closed\s+form|"
    r"factor|expand"
    r")\b"
)

# Force the CAS — tighter than _SYMBOLIC_MATH so "integrate this with Outlook"
# does not open a SymPy round.
_CAS_FORCE = (
    re.compile(r"(?i)\bintegral\s+of\b"),
    re.compile(r"(?i)\bdouble\s+integral\b"),
    re.compile(r"(?i)\bantiderivative\b"),
    re.compile(r"(?i)\bwhat(?:'s|\s+is)\s+the\s+integral\b"),
    re.compile(r"(?i)\bintegrate\s+[a-zA-Z](?:\s|\*\*|\^|\(|$)"),
    re.compile(r"(?i)\bderivative\s+of\b"),
    re.compile(r"(?i)\bdifferentiate\b"),
    re.compile(r"(?i)\bd/dx\b"),
    re.compile(r"(?i)\bpartial\s+derivative\b"),
    re.compile(r"(?i)\b(solve\s+(this\s+|the\s+)?(ode|differential\s+equation))\b"),
    re.compile(r"(?i)\bsimplify\s+(?:this|the)\s+(?:expression|equation|algebra)\b"),
    re.compile(r"(?i)\bclosed\s+form\b"),
    re.compile(r"(?i)\bcheck\s+the\s+algebra\b"),
    re.compile(r"(?i)\bsymbolic\s+(?:algebra|integral|derivative)\b"),
    re.compile(r"(?i)\bfactor\s+[a-zA-Z(]"),
    re.compile(r"(?i)\bexpand\s+[a-zA-Z(]"),
    re.compile(r"(?i)\bsimplify\s+[a-zA-Z(]"),
    re.compile(r"(?i)\b(?:arcsin|arccos|arctan|asin|acos|atan)\b"),
)

_UNIT_NAMES = (
    r"meters?|metres?|kilometers?|kilometres?|km|miles?|mi|kg|kilograms?|"
    r"feet|foot|inches|inch|pounds?|lbs?|kelvin|celsius|fahrenheit|"
    r"eV|joules?|watts?|newtons?|parsecs?|\bau\b|nm|μm|um|"
    r"solar\s+masses?"
)
_FILE_CONVERT = re.compile(r"(?i)\b(file|pdf|docx?|xlsx|csv|mp3|png|jpe?g|video|audio|txt)\b")
_UNITS_FORCE = (
    re.compile(
        rf"(?i)\bconvert\b.{{0,48}}\bto\s+(?:{_UNIT_NAMES})\b",
    ),
    # "convert 60 mi/hr to m/s" — abbreviations the name list does not cover.
    re.compile(r"(?i)\bconvert\b.{0,48}\d"),
    # A number going into a unit — not "measured in joules" / "temperature in kelvin".
    re.compile(
        rf"(?i)\b\d+(?:\.\d+)?(?:\s*[a-zA-Zµμ/%]+)?\s+"
        rf"(?:in|into|to)\s+(?:{_UNIT_NAMES})\b",
    ),
    # Temperature conversions with "degrees": "90 degrees Fahrenheit in Celsius"
    re.compile(
        r"(?i)\b\d+(?:\.\d+)?\s+degrees?\s+(?:fahrenheit|celsius|kelvin|f|c|k)\b.{0,20}\b(?:in|into|to)\s+"
        r"(?:degrees?\s+)?(?:fahrenheit|celsius|kelvin|f|c|k)\b",
    ),
    re.compile(r"(?i)\b\d+(?:\.\d+)?\s*(?:ft|feet)\s+\d+(?:\.\d+)?\s*(?:in|inches)\b"),
    re.compile(rf"(?i)\bhow\s+many\s+(?:{_UNIT_NAMES})\b"),
    # "how many centuries is 300 years" is a conversion. "how many centuries
    # ago" is not, so the years have to be in the same ask.
    re.compile(r"(?i)\bhow\s+many\s+centur(?:y|ies)\b.{0,48}\byears?\b"),
    re.compile(
        r"(?i)\blight\s+years?\b.{0,40}\b(?:in|into|to)\s+"
        r"(?:km|kilometers?|kilometres?)\b"
    ),
)
_CONSTANT_CONCEPT = re.compile(
    r"(?i)\b("
    r"explain|conceptually|as\s+a\s+concept|"
    r"used\s+for|used\s+to|"
    r"why\s+is|why\s+does|"
    r"tell\s+me\s+about|"
    r"what\s+does\b.{0,48}\bmean|"
    r"what\s+is\s+(?:a|an)\s+"
    r")\b"
)
_CMB_FRAME = re.compile(r"(?i)\b(cmb\s+frame|rest\s+frame|comoving)\b")
_CONSTANT_FORCE = (
    re.compile(r"(?i)\bgravitational\s+constant\b"),
    re.compile(r"(?i)\bnewtonian\s+constant\b"),
    re.compile(r"(?i)\bspeed\s+of\s+light\b"),
    re.compile(r"(?i)\bplanck(?:'s)?\s+constant\b"),
    re.compile(r"(?i)\bstefan[- ]boltzmann\b"),
    re.compile(r"(?i)\bavogadro(?:'s)?\s+(?:number|constant)\b"),
    re.compile(r"(?i)\bboltzmann\s+constant\b"),
    re.compile(r"(?i)\bhubble\s+constant\b"),
    re.compile(r"(?i)\bastronomical\s+unit\b"),
    re.compile(r"(?i)\bsolar\s+mass\b"),
    re.compile(r"(?i)\bsolar\s+radius\b"),
    re.compile(r"(?i)\bwhat(?:'s|\s+is)\s+(?:the\s+)?(?:value\s+of\s+)?G\b"),
    re.compile(r"(?i)\bCODATA\b"),
)

# High-precision contingent asks that need a tool warrant this turn.
# Bare "news" / "article" / "according to" / "what did X say" are how people
# talk about scripture, Kant, and constitutional articles.
_NEWS_OUTLET = (
    r"(?:wsj|wall\s+street\s+journal|nytimes|new\s+york\s+times|"
    r"reuters|bbc|bloomberg|associated\s+press|"
    r"the\s+guardian|cnn|npr|financial\s+times)"
)
_NEWS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:breaking\s+news|latest\s+(?:news|headlines?)|"
        r"news\s+(?:today|tonight|this\s+(?:week|morning)))\b",
        re.I,
    ),
    re.compile(r"\b(?:latest\s+(?:on|about)|headlines?\s+(?:on|about|from))\b", re.I),
    re.compile(rf"\b(?:according\s+to|what\s+did)\s+(?:the\s+)?{_NEWS_OUTLET}\b", re.I),
    re.compile(rf"\b{_NEWS_OUTLET}\b", re.I),
    re.compile(
        r"\bwhat\s+did\s+\w+\s+say\b.{0,48}\b"
        r"(?:today|yesterday|this\s+week|recently|in\s+(?:an\s+)?interview)\b",
        re.I,
    ),
)
_PRICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:stock\s+price|share\s+price|trading\s+at)\b", re.I),
)
_DEFINITIONAL_WEB = re.compile(
    r"(?i)\bwhat\s+is\s+(?:a|an)\s+"
    r"(?:news\s+)?(?:headline|article|research\s+report)\b"
)
_TEMP_SCALE = re.compile(r"(?i)\btemperature\s+in\s+(?:kelvin|celsius|fahrenheit|rankine)\b")
_PROOF_ASK = re.compile(r"(?i)\bproof\b")
_PARITY_ASK = re.compile(r"(?i)\beven,\s*odd(?:,\s*or\s*neither)?\b|\b(?:even|odd)\s+function\b")
# PDF / local-doc quote asks — narrow; avoid "what is a PDF?" definitional hits.
_DOC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bwhat\s+does\s+(?:this|the|my|\S+\.pdf)\s+"
        r"(?:pdf|document|file|contract|quote)\s+say\b",
        re.I,
    ),
    re.compile(
        r"\bwhat\s+does\s+\S+\.pdf\s+say\b",
        re.I,
    ),
    re.compile(
        r"\b(?:quote|extract|read|pull)\s+(?:from|out\s+of)\s+"
        r"(?:the\s+|this\s+|my\s+)?(?:pdf|document)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:pdf|document)\s+say\s+about\b",
        re.I,
    ),
)
# Calendar / agenda asks — prefer agenda tool warrant (not briefing invent).
_AGENDA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bwhat(?:'s|\s+is)\s+on\s+(?:my\s+)?"
        r"(?:calendar|agenda)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:anything|any(?:thing)?)\s+on\s+(?:my\s+)?"
        r"(?:calendar|agenda)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:meetings?|events?)\s+"
        r"(?:today|tomorrow|this\s+(?:week|morning|afternoon))\b",
        re.I,
    ),
    re.compile(
        r"\b(?:check|look\s+at|show(?:\s+me)?)\s+(?:my\s+)?"
        r"(?:calendar|agenda)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:open|pull\s+up|bring\s+up|show)\s+"
        r"(?:(?:me\s+)?(?:the\s+|my\s+)?)?(?:google\s+)?"
        r"(?:calendar|agenda)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:close|hide|dismiss|put\s+away)\s+"
        r"(?:(?:the\s+|my\s+)?)?(?:google\s+)?"
        r"(?:calendar|agenda)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:create|add|schedule|set)\s+(?:an?\s+)?"
        r"(?:calendar\s+)?(?:event|meeting|appointment|reminder)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:add\s+to\s+(?:my\s+)?calendar|calendar\s+event|"
        r"put\s+(?:this\s+)?on\s+(?:my\s+)?calendar|"
        r"at\s+an?\s+event\s+for)\b",
        re.I,
    ),
)
# Git status/diff/log asks — need git_info warrant (not inventing branch state).
_GIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:what(?:'s|\s+is)|show(?:\s+me)?|check|get)\s+"
        r"(?:the\s+)?git\s+(?:status|diff|log)\b",
        re.I,
    ),
    re.compile(
        r"\bgit\s+(?:status|diff|log)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:working\s+tree|uncommitted|dirty\s+(?:tree|repo|state)|"
        r"current\s+branch)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:branch|repo|repository)\s+(?:status|state|clean|dirty)\b",
        re.I,
    ),
)
# Local to-do / checklist asks — need tasks warrant.
_TASKS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:what(?:'s|\s+are)|show(?:\s+me)?|list|check)\s+"
        r"(?:my\s+)?(?:open\s+)?(?:tasks?|to-?dos?|checklist)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:tasks?|to-?dos?)\s+(?:do\s+i\s+have|open|left|remaining)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:add|create)\s+(?:a\s+)?(?:task|to-?do)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:mark|complete|finish|done)\s+(?:the\s+|my\s+)?"
        r"(?:task|to-?do)\b",
        re.I,
    ),
    re.compile(
        r"\bwhat(?:'s|\s+is)\s+on\s+(?:my\s+)?(?:todo|to-do|task)\s+list\b",
        re.I,
    ),
)
# Durable goals/commitments — need goals warrant (not inventing outcomes).
# Avoid bare "commit" (git) and definitional "what is a goal?".
_GOALS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:what(?:'s|\s+are)|show(?:\s+me)?|list)\s+"
        r"(?:my\s+)?(?:goals?|commitments?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:am\s+i\s+committed\s+to|what\s+am\s+i\s+(?:working\s+toward|"
        r"committed\s+to))\b",
        re.I,
    ),
    re.compile(
        r"\b(?:add|set|create)\s+(?:a\s+)?(?:goal|commitment)\b",
        re.I,
    ),
    re.compile(
        r"\bcommit\s+to\b",
        re.I,
    ),
    re.compile(
        r"\b(?:drop|pause|resume)\s+(?:that\s+|the\s+|my\s+)?"
        r"(?:goal|commitment)\b",
        re.I,
    ),
)
# Local table / CSV asks — need analyze warrant (not inventing stats).
# Answer-side: claimed send success (finish-path honesty, not ask detection).
# Soft paraphrases ("I've sent it", "it's on its way") must still refuse without
# a send_* warrant — otherwise 7B narrates success past Allow / SMTP failure.
_SEND_SUCCESS_CLAIM = re.compile(
    r"(?i)\b(?:"
    r"i\s+(?:just\s+|have\s+|ve\s+)?(?:texted|emailed)\b|"
    r"i(?:'|\u2019)?ve\s+(?:just\s+)?(?:texted|emailed|sent)\b|"
    r"i\s+(?:just\s+|have\s+)?sent\s+(?:the\s+|your\s+|it\s+|that\s+)?"
    r"(?:text|sms|message|email|mail|it|that)?\b|"
    r"(?:the\s+)?(?:text|sms|email|mail|message)\s+(?:has\s+been\s+|was\s+)?sent\b|"
    r"(?:the\s+)?(?:text|sms|email|mail|message)\s+went\s+(?:out|through)\b|"
    r"successfully\s+sent\s+(?:the\s+)?(?:text|sms|email|mail|message)\b|"
    r"i\s+(?:have\s+)?already\s+sent\s+(?:the\s+)?(?:text|sms|message|email|mail|it)\b|"
    r"(?:it(?:'|\u2019)?s|that(?:'|\u2019)?s)\s+on\s+(?:its|the)\s+way\b|"
    r"(?:done|all\s+set)[\u2014\-\u2013,.\s]+(?:i\s+)?(?:sent|emailed|texted)\b|"
    r"(?:brian|they|he|she)\s+(?:has|have|got)\s+(?:it|the\s+(?:email|text|message))\b|"
    r"(?:email|text|sms|message)\s+(?:is|was)\s+(?:out|delivered|on\s+(?:its|the)\s+way)\b|"
    # Narrated success without a tool warrant (7B soft paraphrases).
    r"(?:i\s+)?(?:went\s+ahead\s+and\s+)?(?:sent|emailed|texted)\s+(?:it|that|them|him|her)\b|"
    r"(?:your\s+)?(?:email|text|message)\s+(?:should\s+be|is)\s+(?:in\s+their\s+inbox|sent)\b"
    r")"
)
_SEND_SMS_CLAIM = re.compile(
    r"(?i)\b(?:texted|sms|text\s+(?:has\s+been\s+|was\s+)?sent|"
    r"sent\s+(?:the\s+)?(?:text|sms)|"
    r"(?:text|sms)\s+(?:is|was)\s+(?:out|delivered|on\s+(?:its|the)\s+way))\b"
)
_SEND_EMAIL_CLAIM = re.compile(
    r"(?i)\b(?:emailed|email\s+(?:has\s+been\s+|was\s+)?sent|"
    r"sent\s+(?:the\s+)?(?:email|mail)|"
    r"(?:email|mail)\s+(?:is|was)\s+(?:out|delivered|on\s+(?:its|the)\s+way))\b"
)


# Visual ask-shapes — need a vision warrant (not inventing screenshot contents).
_VISION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:what(?:'s|\s+is)\s+in|describe|look\s+at|see)\s+"
        r"(?:(?:this|the|that|your)\s+)?"
        r"(?:image|screenshot|photo|diagram|picture)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:image|screenshot|photo|diagram)\b.{0,40}"
        r"(?:show|contain|depict|look\s+like)\b",
        re.I | re.S,
    ),
    re.compile(
        r"\b(?:outputs[/\\]images[/\\]|outputs/images/)\S+\.(?:png|jpe?g|webp|gif)\b",
        re.I,
    ),
    re.compile(
        r"(?i)\b(?:describe|look\s+at)\s+(?:(?:this|the|that)\s+)?"
        r"(?:image|picture|photo|puppy).{0,40}"
        r"(?:you\s+)?(?:just\s+)?(?:generated|made|created|drew|saved)\b",
    ),
    re.compile(
        r"(?i)\b(?:answer|solve|do)\s+(?:the\s+)?(?:question|problem)\s+"
        r"in\s+(?:this|the|that)\s+(?:photo|image|picture|screenshot)\b",
    ),
    re.compile(
        r"(?i)\b(?:question|problem)\s+in\s+(?:this|the|that)\s+"
        r"(?:photo|image|picture|screenshot)\b",
    ),
)


@dataclass(frozen=True)
class ExactnessNeed:
    needs_calculator: bool
    needs_web_evidence: bool
    needs_weather: bool
    needs_recall: bool
    needs_inbox: bool = False
    needs_inbound_sms: bool = False
    needs_doc: bool = False
    needs_agenda: bool = False
    needs_git: bool = False
    needs_tasks: bool = False
    needs_goals: bool = False
    needs_attention: bool = False
    needs_analyze: bool = False
    needs_vision: bool = False
    needs_cas: bool = False
    needs_units: bool = False
    needs_plot: bool = False
    needs_catalog: bool = False
    needs_document: bool = False
    needs_diagnostics: bool = False
    kinds: tuple[str, ...] = ()
