"""Source-inspect, recall query, and remaining IntentSpec definitions for intent_catalog."""

from __future__ import annotations

import re
from dataclasses import dataclass

from arelis.core.intent_catalog_patterns import (
    _AGENDA_FREE,
    _DOCS_SEARCH,
    _NOTES_PRE,
    _PATCH_PRE,
    _PDF_ASSEMBLE,
    _RECALL_ADDRESSEE,
    _RECALL_DETERMINER,
    _RECALL_LEAD,
    _RECALL_MUSH,
    _RECALL_PRE,
    _RECALL_WHEN,
    _REMIND_PRE,
    _SQL_PRE,
    _TRANSCRIBE_PRE,
)
from arelis.core.intent_catalog_types import IntentSpec

# Spoken inspect: how she works / where a feature lives / read her source.
# Not generic "how does X work" (pytest, physics, interference, sign-in).
# Write verbs (fix/edit/patch/change) are excluded, those are inspect_write.
# "your source" / "confirm gate" alone are not an ask, need a read/how verb.
_SOURCE_WRITE = re.compile(
    r"(?i)\b(?:fix|edit|patch|change)\b.{0,48}(?:"
    r"confirm(?:\s+gate|\s+writes?)?|"
    r"policy\.py|"
    r"(?:her|your|the|own)\s+source|"
    r"your\s+own\s+source|"
    r"tool_subset(?:\.py)?|"
    r"orchestrator(?:\.py)?|"
    r"drive(?:\.py|\s+strip)"
    r")\b"
)

# Shared with path / file / source asks. "email me docs/…" has no read verb.
_INSPECT_READ_VERB = (
    r"(?:read|show(?:\s+me)?|look\s+(?:at|through)|inspect|"
    r"what(?:'s|\s+is)\s+in|what\s+does|"
    r"where(?:'s|\s+is)|tell\s+me(?:\s+what)?|how\s+does|how\s+do\s+you|open)"
)

_INSPECT_CONFIRM = re.compile(
    r"(?i)(?:"
    r"how\s+do\s+you\s+confirm(?:\s+writes?)?|"
    r"how\s+does\s+(?:my\s+|the\s+|your\s+)?confirm(?:\s+gate)?\s+work|"
    + _INSPECT_READ_VERB
    + r"\b.{0,40}\bconfirm\s+(?:writes?|gate)\b"
    r")"
)
_INSPECT_DRIVE = re.compile(r"(?i)\bdrive\s+strip\b")
# Filename alone is not an inspect ask ("email me policy.py"). Same verb as paths.
_INSPECT_BARE_FILE_ASK = re.compile(
    r"(?i)" + _INSPECT_READ_VERB + r"\b.{0,80}\b(?:"
    r"policy\.py|"
    r"tool_subset(?:\.py)?|"
    r"orchestrator\.py|"
    r"drive\.py"
    r")\b"
)
_HOW_YOU_WORK_PATH = "docs/architecture.md"
_INSPECT_HOW_YOU_WORK = re.compile(
    r"(?i)(?:"
    r"how\s+do\s+you\s+work|"
    r"how\s+you\s+work|" + _INSPECT_READ_VERB + r"\b.{0,40}\b(?:your|her)\s+(?:own\s+)?source\b"
    r")"
)
_INSPECT_EXPLICIT_PATH = re.compile(r"(?i)\b((?:arelis|docs)[/\\][A-Za-z0-9_./\\-]+)")
# Path mention alone is not an inspect ask ("email me docs/…"). Need a read verb.
_INSPECT_PATH_ASK = re.compile(r"(?i)" + _INSPECT_READ_VERB + r"\b.{0,80}\b(?:arelis|docs)[/\\]")
# "look at the files" / "how accurate is the space sim", a crawl, not a named path.
_INSPECT_CODEBASE = re.compile(
    r"(?i)(?:"
    r"(?:look\s+(?:at|through)|read|show(?:\s+me)?|inspect|review|assess|dig\s+into)\s+"
    r"(?:the\s+)?(?:files?|code|source|workspace|folder|tree|checkout|sandbox)"
    r"|"
    r"investigate\b.{0,80}\b(?:files?|code|source|workspace|folder|checkout)"
    r"|"
    r"(?:accurate\s+assessment|how\s+accurate|glaring\s+holes|biggest\s+holes|"
    r"what(?:'s|\s+is)\s+missing)\b.{0,120}"
    r"(?:simulat|physics|code|source|files?)"
    r"|"
    r"(?:simulat|physics\s+code|n-?body).{0,80}"
    r"(?:how\s+accurate|holes?|missing|limitation)"
    r")"
)
_INSPECT_PHYSICS = re.compile(
    r"(?i)(?:"
    r"solar\s+system|"
    r"space\s+simulat|"
    r"(?:n-?body|orbital)\s|"
    r"physics\s+(?:engine|sim|code|room|files?)"
    r"|\breality\b.{0,40}\b(?:sim|engine|code|files?|accurac)"
    r"|\brebound\b"
    r"|\bias15\b"
    r")"
)
PHYSICS_INSPECT_PATH = "arelis/physics/engine.py"
PHYSICS_INSPECT_FANOUT = (
    "arelis/physics/engine.py",
    "arelis/physics/constants.py",
    "arelis/physics/horizons.py",
    "arelis/physics/scene.py",
)

_INSPECT_PATTERNS = (
    _INSPECT_CONFIRM,
    _INSPECT_DRIVE,
    _INSPECT_BARE_FILE_ASK,
    _INSPECT_HOW_YOU_WORK,
    _INSPECT_PATH_ASK,
    _INSPECT_CODEBASE,
)

_BARE_INSPECT_FILES = (
    ("policy.py", "arelis/tools/policy.py"),
    ("tool_subset.py", "arelis/core/tool_subset.py"),
    ("orchestrator.py", "arelis/core/orchestrator.py"),
    ("drive.py", "arelis/ui/panels/drive.py"),
)


def looks_like_source_write(text: str) -> bool:
    """True for fix/edit/patch her confirm gate / policy.py / source. Write + Allow."""
    raw = text or ""
    return bool(raw.strip()) and bool(_SOURCE_WRITE.search(raw))


def looks_like_recall_utterance(text: str) -> bool:
    """True when they ask what was said before, not when they ask her to store something.

    `_RECALL_PRE` requires "do you remember", so the imperative "remember that
    I climb on Tuesdays", a memory write, does not match here. A trigger
    with no topic ("what did I say", or STT mush after it) is also not recall.
    """
    raw = text or ""
    return bool(_RECALL_PRE.search(raw)) and bool(recall_query(raw))


def recall_query(text: str) -> str:
    """The search terms inside a recall question, or "" when there are none.

    Handing the recall tool the whole sentence searches for "what did i say
    about", which appears in no transcript and ranks nothing. The trigger
    phrase, the addressee, the article and the time reference all have to come
    off before what is left is worth searching for.

    An empty return is meaningful: "do you remember?" names nothing to look
    for, and recall refuses a blank query, so the caller must not inject.
    Spoken leftovers ("said something how i don't remember what are you
    doing tonight") are the same nothing, they are not a topic.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    match = _RECALL_PRE.search(raw)
    rest = raw[match.end() :] if match else raw
    rest = rest.strip().strip("?.!,;:").strip()
    rest = _RECALL_ADDRESSEE.sub("", rest, count=1)
    rest = _RECALL_LEAD.sub("", rest, count=1)
    rest = _RECALL_DETERMINER.sub("", rest, count=1)
    without_when = _RECALL_WHEN.sub("", rest, count=1)
    # "what did I say yesterday" has no noun, keep the time so recall
    # still has something to search. Strip it only when a topic remains.
    rest = without_when if without_when.strip() else rest
    query = re.sub(r"\s+", " ", rest).strip().strip("?.!,;:").strip()
    if not query or _RECALL_MUSH.search(query):
        return ""
    if len(query.split()) > 12:
        return ""
    return query


def looks_like_source_inspect(text: str) -> bool:
    """True when they ask how she works, or to read her source. Not generic how-does-X."""
    if looks_like_source_write(text):
        return False
    raw = text or ""
    if not raw.strip():
        return False
    # A PDF under docs/ is a document, not her source. "what does docs/x.pdf
    # say" must stay doc_extract (W4), not a workspace read of the package.
    if re.search(r"(?i)\.(pdf|docx?|xlsx?|pptx?|csv|tsv)\b", raw):
        return False
    return any(p.search(raw) for p in _INSPECT_PATTERNS)


def inspect_read_path(text: str) -> str | None:
    """Canonical workspace path, or None."""
    raw = text or ""
    if not raw.strip():
        return None
    explicit = _INSPECT_EXPLICIT_PATH.search(raw)
    if explicit:
        return explicit.group(1).replace("\\", "/")
    lowered = raw.lower()
    by_name = dict(_BARE_INSPECT_FILES)
    for name, path in _BARE_INSPECT_FILES:
        if name in lowered:
            return path
    if re.search(r"(?i)\btool_subset\b", raw):
        return by_name["tool_subset.py"]
    if _INSPECT_DRIVE.search(raw):
        return by_name["drive.py"]
    if _INSPECT_CONFIRM.search(raw):
        return by_name["policy.py"]
    if _INSPECT_PHYSICS.search(raw):
        return PHYSICS_INSPECT_PATH
    if _INSPECT_HOW_YOU_WORK.search(raw):
        return _HOW_YOU_WORK_PATH
    return None


def inspect_path_guide() -> str:
    """One path map for skill cards. Built from the same table as inspect_read_path."""
    by_name = dict(_BARE_INSPECT_FILES)
    return (
        f"confirm → {by_name['policy.py']}; "
        f"tool_subset → {by_name['tool_subset.py']}; "
        f"Drive strip → {by_name['drive.py']}; "
        f"solar / space sim → {PHYSICS_INSPECT_PATH} "
        f"(+ {', '.join(PHYSICS_INSPECT_FANOUT[1:])}); "
        f"how you work → {_HOW_YOU_WORK_PATH}; "
        "a named arelis/ or docs/ path → that path."
    )


_INSPECT_NUDGE = (
    "Intent preflight: they asked how she works or to read her source. "
    "Call workspace(action=read) on {path}. "
    "If several files are needed, list one folder then fanout-read; "
    "do not list the workspace root. "
    "Quote function names, gates, and paths from the tool result. "
    "Do not invent. Do not recall the package. Do not web_search. "
    "This is read-only. Writes still need Allow. "
    "Do not ask permission in chat."
)
_INSPECT_PHYSICS_NUDGE = (
    "Intent preflight: they asked to assess the solar-system sim from source. "
    "Do not list the workspace root. "
    "In one fanout, workspace(action=read) on " + ", ".join(PHYSICS_INSPECT_FANOUT) + ". "
    "Quote the integrator, GM/constant provenance, and IC source "
    "(Horizons VECTORS, bodies where they are now, not a homemade catalog). "
    "scene.py may truncate; horizons.py is the IC contract. "
    "Do not invent. Do not recall the package. Do not web_search. "
    "This is read-only. Writes still need Allow. "
    "Do not ask permission in chat."
)


def inspect_preflight_nudge(text: str) -> str:
    """Path-named inspect nudge. Preflight uses this; do not copy the template."""
    raw = text or ""
    if _INSPECT_PHYSICS.search(raw):
        return _INSPECT_PHYSICS_NUDGE
    path = inspect_read_path(raw) or "the arelis/ or docs/ path they named"
    return _INSPECT_NUDGE.format(path=path)


@dataclass(frozen=True)
class _InspectReadSpec(IntentSpec):
    """Inspect reads; write verbs never match (inspect_write wins)."""

    def matches(self, text: str) -> bool:
        return looks_like_source_inspect(text)


INSPECT_WRITE = IntentSpec(
    kind="inspect_write",
    patterns=(_SOURCE_WRITE,),
    expected_tools=("workspace",),
    nudge=(
        "Intent preflight: this is a write to her source. "
        "Call workspace with action=write or action=edit. "
        "Allow still applies. Do not silently edit. "
        "Do not ask permission in chat."
    ),
    schema_tools=frozenset({"workspace", "git_info"}),
    auto_hint=True,
)

INSPECT = _InspectReadSpec(
    kind="inspect",
    patterns=_INSPECT_PATTERNS,
    expected_tools=("workspace",),
    nudge=_INSPECT_NUDGE.format(path="the mapped path"),
    schema_tools=frozenset({"workspace", "git_info"}),
    auto_hint=True,
    research_extra=True,
)

RECALL_DOCS = IntentSpec(
    kind="recall_docs",
    patterns=(_DOCS_SEARCH,),
    expected_tools=("recall",),
    nudge=(
        "Intent preflight: this message asks to search local documents. "
        "Call recall(action=docs) with the query. Pass kind=pdf when they "
        "said PDFs, kind=docx for Word, kind=md for notes/markdown. "
        "A miss is a miss, do not invent excerpts."
    ),
    schema_tools=frozenset({"recall"}),
    exactness=(_DOCS_SEARCH,),
    auto_hint=True,
    research_extra=True,
)

NOTES = IntentSpec(
    kind="notes",
    patterns=(_NOTES_PRE,),
    expected_tools=("notes",),
    nudge=(
        "Intent preflight: this message is about desk notes. Call notes "
        "(add, list, search, or read). add is the same store as keep this. "
        "Do not use memory remember for a page they want to reopen."
    ),
    schema_tools=frozenset({"notes", "workspace"}),
    auto_hint=True,
)

REMIND = IntentSpec(
    kind="remind",
    patterns=(_REMIND_PRE,),
    expected_tools=("remind",),
    nudge=(
        "Intent preflight: this is an in-process timer, not a calendar "
        "event and not a Windows scheduled job. Call remind(action=in) "
        "with minutes/seconds and a message, or action=at with a local "
        "time. Max 7 days, later is schedule or agenda."
    ),
    schema_tools=frozenset({"remind"}),
    auto_hint=True,
)

AGENDA_FREE = IntentSpec(
    kind="agenda_free",
    patterns=(_AGENDA_FREE,),
    expected_tools=("agenda",),
    nudge=(
        "Intent preflight: this message asks when they are free. Call "
        "agenda(action=free) with date/day and optional duration_min. "
        "Cite real busy blocks. Do not invent an open slot."
    ),
    schema_tools=frozenset({"agenda"}),
    exactness=(_AGENDA_FREE,),
    auto_hint=True,
    research_extra=True,
)

TRANSCRIBE = IntentSpec(
    kind="transcribe",
    patterns=(_TRANSCRIBE_PRE,),
    expected_tools=("transcribe",),
    nudge=(
        "Intent preflight: this message asks to transcribe a local audio "
        "file. Call transcribe(action=file, path=…). Do not load Whisper "
        "yourself. Video is refused."
    ),
    schema_tools=frozenset({"transcribe", "workspace"}),
    auto_hint=True,
)

SQL = IntentSpec(
    kind="sql",
    patterns=(_SQL_PRE,),
    expected_tools=("sql",),
    nudge=(
        "Intent preflight: this message asks for SQL over local data. "
        "Call sql with a SELECT. Never INSERT/UPDATE/DELETE. "
        "memory.db when they did not name a CSV."
    ),
    schema_tools=frozenset({"sql", "analyze"}),
    auto_hint=True,
)

PDF_ASSEMBLE = IntentSpec(
    kind="pdf_assemble",
    patterns=(_PDF_ASSEMBLE,),
    expected_tools=("pdf",),
    nudge=(
        "Intent preflight: this message asks to merge, split, or rotate "
        "PDFs. Call pdf. Do not use document (that writes a new report) "
        "and do not use doc_extract (that reads text)."
    ),
    schema_tools=frozenset({"pdf"}),
    auto_hint=True,
)

PATCH = IntentSpec(
    kind="patch",
    patterns=(_PATCH_PRE,),
    expected_tools=("workspace",),
    nudge=(
        "Intent preflight: this message is a unified diff. Call "
        "workspace(action=patch) with the diff. Do not use edit "
        "(old/new replace) for a multi-hunk patch."
    ),
    schema_tools=frozenset({"workspace"}),
    auto_hint=True,
)
