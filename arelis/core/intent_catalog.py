"""Single source of truth for high-confidence user intents.

Preflight, tool-schema subsetting, and exactness finish gates used to each
carry their own copy of "this is weather / SMS / email". A new phrase had to
be taught in several files or a send tool would get hidden. Specs here own
the matchers; callers decide whether to nudge, shrink schemas, or refuse.

Draft reconstruction (complete_sms_draft, etc.) stays in those modules,
this catalog does not send, confirm, or skip Allow.
"""

from __future__ import annotations

import re
from pathlib import Path

from arelis.core.intent_catalog_inspect import (
    _BARE_INSPECT_FILES,
    _HOW_YOU_WORK_PATH,
    _INSPECT_BARE_FILE_ASK,
    _INSPECT_CODEBASE,
    _INSPECT_CONFIRM,
    _INSPECT_DRIVE,
    _INSPECT_EXPLICIT_PATH,
    _INSPECT_HOW_YOU_WORK,
    _INSPECT_NUDGE,
    _INSPECT_PATH_ASK,
    _INSPECT_PATTERNS,
    _INSPECT_PHYSICS,
    _INSPECT_PHYSICS_NUDGE,
    _INSPECT_READ_VERB,
    _SOURCE_WRITE,
    AGENDA_FREE,
    INSPECT,
    INSPECT_WRITE,
    NOTES,
    PATCH,
    PDF_ASSEMBLE,
    PHYSICS_INSPECT_FANOUT,
    PHYSICS_INSPECT_PATH,
    RECALL_DOCS,
    REMIND,
    SQL,
    TRANSCRIBE,
    _InspectReadSpec,
    inspect_path_guide,
    inspect_preflight_nudge,
    inspect_read_path,
    looks_like_recall_utterance,
    looks_like_source_inspect,
    looks_like_source_write,
    recall_query,
)
from arelis.core.intent_catalog_patterns import (
    _AGENDA_FREE,
    _AGENDA_MENTION,
    _ATTENTION,
    _BRIEFING_MENTION,
    _DEADLINE_PACK,
    _DEEP_DIVE,
    _DEEP_DIVE_EXACT,
    _DOC_MENTION,
    _DOCS_SEARCH,
    _GOALS,
    _IDENTITY_ASK,
    _INBOUND_SMS_EXACT,
    _INBOUND_SMS_PRE,
    _INBOX_EXACT,
    _INBOX_MENTION,
    _INBOX_PRE,
    _LOCAL_CLOCK,
    _NOTES_PRE,
    _PATCH_PRE,
    _PATH_CORRECTION,
    _PDF_ASSEMBLE,
    _RECALL_ADDRESSEE,
    _RECALL_DETERMINER,
    _RECALL_LEAD,
    _RECALL_MUSH,
    _RECALL_PRE,
    _RECALL_WHEN,
    _REMIND_PRE,
    _SQL_PRE,
    _TABULAR,
    _TASK_MENTION,
    _THEME_ASK,
    _TRANSCRIBE_PRE,
    _WEATHER_EXACT,
    _WEATHER_PRE,
    _WEATHER_SPEC_VETO,
    DOC_ASK,
    corrects_a_path,
    mentions_tabular_data,
)
from arelis.core.intent_catalog_specs import (
    _CALL_RUN_SCRIPT,
    _CATALOG_MENTION,
    _DIAGNOSTICS_NAMED,
    _DIAGNOSTICS_SUITE,
    _DOCUMENT_CREATE,
    _EARTH_STATUS_ASK,
    _HAS_SCRIPT_CONTEXT,
    _PLOT_MENTION,
    _RUN_IT,
    _RUN_IT_AGAIN,
    _RUN_SCRIPT_BARE,
    _RUN_SCRIPT_FILE,
    _SANDBOX_PYTHON_CODE,
    _SANDBOX_PYTHON_FILE,
    _SANDBOX_PYTHON_NET,
    _SOLAR_BODY_ASK,
    _SOLAR_BODY_NAMES,
    _SOLAR_STATUS_ASK,
    _WATCH_ASK,
    AGENDA,
    ATTENTION,
    BARE_SIGNIN,
    BRIEFING,
    BROWSER_CART,
    BROWSER_CLICK_SIGNIN,
    BROWSER_FIRST,
    BROWSER_MAPS,
    BROWSER_MAPS_SEND,
    BROWSER_READ,
    BROWSER_RESERVE,
    BROWSER_SEARCH,
    COMPOSE_EMAIL,
    DEADLINE,
    DIAGNOSTICS,
    DOCS,
    DOCUMENT,
    EARTH_STATUS,
    GOALS,
    HOWTO_SIGNIN,
    INBOUND_SMS,
    INBOX,
    LOGIN_NOUN,
    PLOT,
    RECALL,
    RESEARCH,
    RUN_SCRIPT,
    SCIENCE_CATALOG,
    SMS_SEND,
    SOLAR_BODY,
    SOLAR_STATUS,
    TASKS,
    WATCH,
    WEATHER,
    _run_it_with_script_context,
    _RunScriptSpec,
    earth_status_action,
    run_script_path,
    solar_status_action,
)
from arelis.core.intent_catalog_types import (
    _CLAUSE_NEGATION,
    IntentHint,
    IntentSpec,
    _clause_not_negated,
    first_unnegated,
)

CATALOG: tuple[IntentSpec, ...] = (
    WEATHER,
    RECALL,
    RECALL_DOCS,
    NOTES,
    REMIND,
    AGENDA_FREE,
    TRANSCRIBE,
    SQL,
    PDF_ASSEMBLE,
    PATCH,
    INBOUND_SMS,
    SMS_SEND,
    COMPOSE_EMAIL,
    INBOX,
    RESEARCH,
    DEADLINE,
    ATTENTION,
    GOALS,
    AGENDA,
    BRIEFING,
    TASKS,
    DOCUMENT,
    DOCS,
    PLOT,
    SOLAR_BODY,
    SOLAR_STATUS,
    EARTH_STATUS,
    SCIENCE_CATALOG,
    DIAGNOSTICS,
    RUN_SCRIPT,
    WATCH,
    INSPECT_WRITE,
    INSPECT,
)

BY_KIND: dict[str, IntentSpec] = {s.kind: s for s in CATALOG}

AUTO_HINTS: tuple[IntentSpec, ...] = tuple(s for s in CATALOG if s.auto_hint)

FULL_SURFACE_KINDS = frozenset(s.kind for s in CATALOG if s.full_surface)

FULL_SURFACE_PHRASES: tuple[str, ...] = tuple(
    phrase for s in CATALOG for phrase in s.surface_phrases
)


def spec(kind: str) -> IntentSpec:
    found = BY_KIND.get(kind)
    if found is None:
        raise KeyError(kind)
    return found


def exactness_match(kind: str, text: str) -> bool:
    """True when the narrower exactness patterns for *kind* match."""
    if kind == "recall":
        return looks_like_recall_utterance(text)
    item = BY_KIND.get(kind)
    if item is None or not item.exactness:
        return False
    raw = text or ""
    return any(p.search(raw) for p in item.exactness)


# Their saved place, not "what city has the tallest tower".
_PROFILE_PLACE = re.compile(
    r"(?i)(?:"
    r"\bwhere\s+am\s+i\b|"
    r"\bwhere\s+do\s+you\s+think\s+i\s+am\b|"
    r"\bmy\s+(?:profile\s+)?location\b|"
    r"\bwhat\s+city\s+(?:am\s+i|is\s+my)\b|"
    r"\bwhat\s+timezone\s+(?:am\s+i|is\s+my)\b"
    r")"
)


def profile_place_ask(text: str) -> bool:
    """True when they ask about their own saved place."""
    return bool(_PROFILE_PLACE.search(text or ""))


_NAMED_DATA_FILE = re.compile(
    r"(?i)\b([\w.-]+\.(?:csv|tsv|tab|json|xlsx|xls|fits|fit))\b"
)
_DATA_SUFFIXES = {".csv", ".tsv", ".tab", ".json", ".xlsx", ".xls", ".fits", ".fit"}
_ONE_DATA_FILE = re.compile(r"(?i)\b(?:my data|my file|this file|that file|the table)\b")
# Config stamps, active-project stamp, folder mtime, folder path, names. A new
# file changes the folder mtime, so the next turn relists the top of that
# folder only.
_FOLDER_NAME_CACHE: tuple[int, int, int, int, str, frozenset[str]] | None = None


def live_workspace_filenames() -> set[str]:
    """File names at the top of the active workspace folder, or an empty set.

    Same folder data_cell reads. A fresh WorkspaceRoots is not the in-memory
    one, so this reads the saved active project off disk. The list is cached
    on the config and active-project mtimes and the folder mtime. Never raises.
    """
    global _FOLDER_NAME_CACHE
    try:
        from arelis.config import DEFAULT_CONFIG_PATH, LOCAL_CONFIG_PATH
        from arelis.workspace import _ACTIVE_PROJECT_FILE

        stamps = tuple(
            path.stat().st_mtime_ns if path.is_file() else 0
            for path in (DEFAULT_CONFIG_PATH, LOCAL_CONFIG_PATH, _ACTIVE_PROJECT_FILE)
        )
    except Exception:
        # No stamps: there is no folder to read, so this is not a file ask.
        return set()
    cached = _FOLDER_NAME_CACHE
    if cached is not None and cached[:3] == stamps:
        folder_stamp = _folder_mtime(cached[4])
        if folder_stamp == cached[3]:
            return set(cached[5])
        names = _list_folder_files(cached[4])
        _FOLDER_NAME_CACHE = (*stamps, folder_stamp, cached[4], names)
        return set(names)
    folder = _active_folder()
    names = _list_folder_files(folder)
    _FOLDER_NAME_CACHE = (*stamps, _folder_mtime(folder), folder, names)
    return set(names)


def _active_folder() -> str:
    try:
        from arelis.config import load_config
        from arelis.workspace import WorkspaceRoots

        config = load_config()
        workspace = config.get("_workspace") or WorkspaceRoots.from_config(config)
        path = workspace.active_root().path
        return str(path) if path.is_dir() else ""
    except Exception:
        # A bad config has no folder, and weather stays weather.
        return ""


def _folder_mtime(folder: str) -> int:
    if not folder:
        return 0
    try:
        path = Path(folder)
        return path.stat().st_mtime_ns if path.is_dir() else 0
    except Exception:
        # A missing folder is the same as an empty one.
        return 0


def _list_folder_files(folder: str) -> frozenset[str]:
    """Top of the folder only. Never walks, never raises."""
    if not folder:
        return frozenset()
    try:
        return frozenset(
            child.name
            for child in Path(folder).iterdir()
            if not child.name.startswith(".") and child.is_file()
        )
    except Exception:
        # A folder that vanishes mid-scan must not take the turn down.
        return frozenset()


# A stem this short, or this common, does not identify a file. The ask has
# to name it with its extension, or use a one-file phrase.
_GENERIC_STEMS = frozenset(
    {
        "data",
        "file",
        "test",
        "notes",
        "report",
        "output",
        "results",
        "table",
        "list",
        "log",
        "temp",
        "sample",
        "example",
        "weather",
        "temperature",
        "readme",
        "index",
        "config",
        "main",
        "new",
        "old",
        "final",
    }
)
_CELL_FLAG: tuple[int, int, bool] | None = None
_EDIT_NOT_A_READ = re.compile(
    r"(?i)\b(?:rename|edit|modify|update|patch|overwrite|append|delete|remove|save|change)\b"
    r"|\bin the editor\b|\bwrite a script\b"
    r"|\badd\s+(?:a\s+|new\s+)?(?:column|row|formula|field|sheet)s?\b"
)


def _stem_phrase(filename: str) -> str:
    stem = Path(filename).stem.lower()
    return re.sub(r"[-_]+", " ", stem).strip()


def _phrase_in(text: str, phrase: str) -> bool:
    if len(phrase) < 4 or phrase in _GENERIC_STEMS:
        return False
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None


def _folder_names(folder_files: set[str] | None) -> set[str]:
    return {
        str(item).lower()
        for item in (folder_files if folder_files is not None else live_workspace_filenames())
        if str(item).strip()
    }


def _data_names(names: set[str]) -> list[str]:
    return [name for name in names if Path(name).suffix.lower() in _DATA_SUFFIXES]


def data_cell_enabled() -> bool:
    """True when the config still offers the tool. Cached on the yaml mtimes.

    load_config re-reads both files, so this calls it only when one changes.
    A process that has not built a registry yet still follows the flag.
    """
    global _CELL_FLAG
    try:
        from arelis.config import DEFAULT_CONFIG_PATH, LOCAL_CONFIG_PATH

        default_stamp = (
            DEFAULT_CONFIG_PATH.stat().st_mtime_ns if DEFAULT_CONFIG_PATH.is_file() else 0
        )
        local_stamp = LOCAL_CONFIG_PATH.stat().st_mtime_ns if LOCAL_CONFIG_PATH.is_file() else 0
    except Exception:
        # If the stamp cannot be read, leave the tool on.
        return True
    cached = _CELL_FLAG
    if cached is not None and cached[0] == default_stamp and cached[1] == local_stamp:
        return cached[2]
    try:
        from arelis.config import load_config

        tools = load_config().get("tools") or {}
        enabled = bool((tools.get("data_cell") or {}).get("enabled", True))
    except Exception:
        # A bad config leaves the tool on, which is the default.
        enabled = True
    _CELL_FLAG = (default_stamp, local_stamp, enabled)
    return enabled


def data_file_names(folder_files: set[str] | None = None, *, limit: int = 10) -> list[str]:
    """Data file names in the workspace folder, up to ten, names only."""
    return sorted(_data_names(_folder_names(folder_files)))[:limit]


def data_file_explicit(text: str, folder_files: set[str] | None = None) -> bool:
    """True when the ask names a workspace data file, or says fits and one is there.

    A stem or a one-file phrase is not enough for a hard reject.
    """
    names = _folder_names(folder_files)
    if not names:
        return False
    raw = text or ""
    mentioned = [hit.group(1).lower() for hit in _NAMED_DATA_FILE.finditer(raw)]
    if mentioned:
        return any(name in names for name in mentioned)
    has_fits = any(name.endswith((".fits", ".fit")) for name in names)
    return bool(re.search(r"\bfits\b", raw, re.I) and has_fits)


def data_file_ask(text: str, folder_files: set[str] | None = None) -> bool:
    """True when the ask is about a data file that is actually in the workspace folder.

    Only csv, tsv, json, Excel, and FITS count. A .py or .md in the folder
    does not. A named csv that is not in the folder does not match. A word
    or a two-word phrase that matches a data-file stem does ("readings"
    matches readings.csv, "weather log" matches weather_log.csv). Generic
    stems such as weather, data, or test do not. "my data", "my file",
    "this file", "that file", or "the table" match only when the folder has
    exactly one data file. The word "fits" matches when the folder has a
    FITS file.
    """
    names = _folder_names(folder_files)
    if not names:
        return False
    raw = text or ""
    if data_file_explicit(raw, names):
        return True
    folded = re.sub(r"[-_]+", " ", raw.lower())
    for name in _data_names(names):
        if _phrase_in(folded, _stem_phrase(name)):
            return True
    data_files = _data_names(names)
    if len(data_files) == 1 and _ONE_DATA_FILE.search(raw):
        return True
    return False


def data_cell_should_reject(
    name: str,
    args: dict | None,
    text: str,
    tool_names: set[str],
) -> bool:
    """Hard-reject a wander only when the tool is on and the file is named.

    A stem match stays a soft hint. A rename, an editor open, or writing a
    script is not blocked. Workspace is rejected only for read or list.
    """
    if "data_cell" not in tool_names or not data_cell_enabled():
        return False
    if _EDIT_NOT_A_READ.search(text or ""):
        return False
    if not data_file_explicit(text):
        return False
    if name in {"analyze", "weather", "plot", "python", "vision", "recall"}:
        return True
    if name != "workspace":
        return False
    action = str((args or {}).get("action") or "").strip().lower()
    return action in {"read", "list"}


def should_inject_saved_place(
    text: str, tool_names: set[str], tools_used: set[str]
) -> bool:
    """Call user_location before the model on a saved-place ask.

    A forecast ask is not this. Weather resolves its own place, and hiding
    the planet and the browser only applies when they asked where they are.
    """
    if "user_location" not in tool_names or "user_location" in tools_used:
        return False
    if weather_intent_matches(text):
        return False
    return profile_place_ask(text)


def weather_intent_matches(text: str, *, data_cell: bool | None = None) -> bool:
    """True for a forecast ask, not a device spec or a file in the workspace folder.

    ``data_cell`` is whether this turn can call the tool. None follows the
    config flag. A job that did not register it passes False so a forecast
    stays a forecast.
    """
    raw = text or ""
    offered = data_cell_enabled() if data_cell is None else data_cell
    if offered and data_file_ask(raw):
        return False
    if exactness_match("weather", raw):
        return True
    if not WEATHER.matches(raw):
        return False
    return not _WEATHER_SPEC_VETO.search(raw)


def research_extras_for_text(text: str) -> set[str]:
    """Tools to add onto the research allowlist for this text."""
    extra: set[str] = set()
    for item in CATALOG:
        if item.research_extra and item.matches(text):
            extra |= set(item.schema_tools)
    if _INBOX_MENTION.search(text or ""):
        extra.update({"inbox", "send_email"})
    return extra


def must_keep_full_surface_text(text: str) -> bool:
    """Phrase-level full-surface (does not inspect drafts).

    SMS ``text `` is a substring of OCR/PDF asks ("read the text in …").
    Those vetoes live on the sms skill card; they do not hide a real send.
    """
    lowered = (text or "").lower()
    from arelis.core.skills import sms_negative_hit

    if sms_negative_hit(lowered):
        skip = set(SMS_SEND.surface_phrases)
        return any(w in lowered for w in FULL_SURFACE_PHRASES if w not in skip)
    return any(w in lowered for w in FULL_SURFACE_PHRASES)


def looks_like_local_clock_ask(text: str) -> bool:
    """True when now_line already answers, local time/date, not a meeting."""
    return bool(_LOCAL_CLOCK.match((text or "").strip()))


def looks_like_theme_ask(text: str) -> bool:
    """True when they are asking which screen theme is on, not a book's theme."""
    return bool(_THEME_ASK.match((text or "").strip()))


def looks_like_identity_ask(text: str) -> bool:
    """True when they are asking who Arelis is, not who is on screen."""
    return bool(_IDENTITY_ASK.match((text or "").strip()))


def is_tiny_prompt_ask(text: str) -> bool:
    """Clock, hello, thanks, identity, or the screen theme. No web fallback.

    Unmatched real work still fail-opens. A place ("what time is it in Tokyo")
    does not match: that still needs a tool. "Who is this" is not identity.
    "What's the theme of Hamlet" is not the screen.
    """
    from arelis.core.utterance_guards import (
        looks_like_closing_chitchat,
        looks_like_greeting,
    )

    raw = (text or "").strip()
    if not raw:
        return False
    return (
        looks_like_local_clock_ask(raw)
        or looks_like_greeting(raw)
        or looks_like_closing_chitchat(raw)
        or looks_like_identity_ask(raw)
        or looks_like_theme_ask(raw)
    )


__all__ = [
    "AGENDA",
    "AGENDA_FREE",
    "ATTENTION",
    "AUTO_HINTS",
    "BARE_SIGNIN",
    "BRIEFING",
    "BROWSER_CART",
    "BROWSER_CLICK_SIGNIN",
    "BROWSER_FIRST",
    "BROWSER_MAPS",
    "BROWSER_MAPS_SEND",
    "BROWSER_READ",
    "BROWSER_RESERVE",
    "BROWSER_SEARCH",
    "BY_KIND",
    "CATALOG",
    "COMPOSE_EMAIL",
    "DEADLINE",
    "DIAGNOSTICS",
    "DOCS",
    "DOCUMENT",
    "DOC_ASK",
    "EARTH_STATUS",
    "FULL_SURFACE_KINDS",
    "FULL_SURFACE_PHRASES",
    "GOALS",
    "HOWTO_SIGNIN",
    "INBOUND_SMS",
    "INBOX",
    "INSPECT",
    "INSPECT_WRITE",
    "LOGIN_NOUN",
    "NOTES",
    "PATCH",
    "PDF_ASSEMBLE",
    "PHYSICS_INSPECT_FANOUT",
    "PHYSICS_INSPECT_PATH",
    "PLOT",
    "RECALL",
    "RECALL_DOCS",
    "REMIND",
    "RESEARCH",
    "RUN_SCRIPT",
    "SCIENCE_CATALOG",
    "SMS_SEND",
    "SOLAR_BODY",
    "SOLAR_STATUS",
    "SQL",
    "TASKS",
    "TRANSCRIBE",
    "WATCH",
    "WEATHER",
    "_AGENDA_FREE",
    "_AGENDA_MENTION",
    "_ATTENTION",
    "_BARE_INSPECT_FILES",
    "_BRIEFING_MENTION",
    "_CALL_RUN_SCRIPT",
    "_CATALOG_MENTION",
    "_CELL_FLAG",
    "_CLAUSE_NEGATION",
    "_DEADLINE_PACK",
    "_DEEP_DIVE",
    "_DEEP_DIVE_EXACT",
    "_DIAGNOSTICS_NAMED",
    "_DIAGNOSTICS_SUITE",
    "_DOCS_SEARCH",
    "_DOCUMENT_CREATE",
    "_DOC_MENTION",
    "_EARTH_STATUS_ASK",
    "_EDIT_NOT_A_READ",
    "_FOLDER_NAME_CACHE",
    "_GENERIC_STEMS",
    "_GOALS",
    "_HAS_SCRIPT_CONTEXT",
    "_HOW_YOU_WORK_PATH",
    "_IDENTITY_ASK",
    "_INBOUND_SMS_EXACT",
    "_INBOUND_SMS_PRE",
    "_INBOX_EXACT",
    "_INBOX_MENTION",
    "_INBOX_PRE",
    "_INSPECT_BARE_FILE_ASK",
    "_INSPECT_CODEBASE",
    "_INSPECT_CONFIRM",
    "_INSPECT_DRIVE",
    "_INSPECT_EXPLICIT_PATH",
    "_INSPECT_HOW_YOU_WORK",
    "_INSPECT_NUDGE",
    "_INSPECT_PATH_ASK",
    "_INSPECT_PATTERNS",
    "_INSPECT_PHYSICS",
    "_INSPECT_PHYSICS_NUDGE",
    "_INSPECT_READ_VERB",
    "_LOCAL_CLOCK",
    "_NAMED_DATA_FILE",
    "_NOTES_PRE",
    "_ONE_DATA_FILE",
    "_PATCH_PRE",
    "_PATH_CORRECTION",
    "_PDF_ASSEMBLE",
    "_PLOT_MENTION",
    "_PROFILE_PLACE",
    "_RECALL_ADDRESSEE",
    "_RECALL_DETERMINER",
    "_RECALL_LEAD",
    "_RECALL_MUSH",
    "_RECALL_PRE",
    "_RECALL_WHEN",
    "_REMIND_PRE",
    "_RUN_IT",
    "_RUN_IT_AGAIN",
    "_RUN_SCRIPT_BARE",
    "_RUN_SCRIPT_FILE",
    "_SANDBOX_PYTHON_CODE",
    "_SANDBOX_PYTHON_FILE",
    "_SANDBOX_PYTHON_NET",
    "_SOLAR_BODY_ASK",
    "_SOLAR_BODY_NAMES",
    "_SOLAR_STATUS_ASK",
    "_SOURCE_WRITE",
    "_SQL_PRE",
    "_TABULAR",
    "_TASK_MENTION",
    "_THEME_ASK",
    "_TRANSCRIBE_PRE",
    "_WATCH_ASK",
    "_WEATHER_EXACT",
    "_WEATHER_PRE",
    "_WEATHER_SPEC_VETO",
    "IntentHint",
    "IntentSpec",
    "_InspectReadSpec",
    "_RunScriptSpec",
    "_active_folder",
    "_clause_not_negated",
    "_data_names",
    "_folder_mtime",
    "_folder_names",
    "_list_folder_files",
    "_phrase_in",
    "_run_it_with_script_context",
    "_stem_phrase",
    "corrects_a_path",
    "data_cell_enabled",
    "data_cell_should_reject",
    "data_file_ask",
    "data_file_explicit",
    "data_file_names",
    "earth_status_action",
    "exactness_match",
    "first_unnegated",
    "inspect_path_guide",
    "inspect_preflight_nudge",
    "inspect_read_path",
    "is_tiny_prompt_ask",
    "live_workspace_filenames",
    "looks_like_identity_ask",
    "looks_like_local_clock_ask",
    "looks_like_recall_utterance",
    "looks_like_source_inspect",
    "looks_like_source_write",
    "looks_like_theme_ask",
    "mentions_tabular_data",
    "must_keep_full_surface_text",
    "profile_place_ask",
    "recall_query",
    "research_extras_for_text",
    "run_script_path",
    "should_inject_saved_place",
    "solar_status_action",
    "spec",
    "weather_intent_matches",
]
