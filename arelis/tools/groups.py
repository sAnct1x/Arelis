"""Tool groups for on-demand loading when agent.tool_loading is enabled.

load_tools.py and tool_surface.py import CORE, GROUPS, and MENU under that
flag (default remains off). Core stays in the always-loaded set. Every other
tool sits in exactly one group. Menu phrases and keywords are plain lowercase
text a later menu can show and match; ``match_groups`` consumes ``KEYWORDS``
to pre-load matching groups cleanly in tail mode. Insertion order of GROUPS
is the menu order.
"""

from __future__ import annotations

import re

CORE: tuple[str, ...] = (
    "recall",
    "memory",
    "web_search",
    "web_fetch",
    "scrape",
    "calculator",
    "units",
    "weather",
    "user_location",
    "notes",
    "remind",
    "clipboard",
    "python",
    "diagnostics",
    "tile",
)

GROUPS: dict[str, tuple[str, ...]] = {
    "images": ("image", "image_edit", "vision", "camera", "ocr", "diagram"),
    "comms": ("send_sms", "inbound_sms", "send_email", "inbox", "contacts"),
    "calendar": ("agenda", "schedule", "tasks", "goals"),
    "astro": ("solar", "earth", "catalog", "cas", "plot", "data_cell"),
    "files": (
        "workspace",
        "document",
        "pdf",
        "doc_extract",
        "analyze",
        "sql",
        "transcribe",
    ),
    "code": ("git_info", "run_script", "run_task"),
    "research": ("research_report", "browser"),
    "pc_home": ("desktop", "watch"),
    "sentinel": (
        "sentinel_status",
        "sentinel_list",
        "sentinel_logs",
        "sentinel_castes",
        "sentinel_command",
        "sentinel_emp",
    ),
}

MENU: dict[str, str] = {
    "images": "images (draw, edit, look, camera, read text, diagrams)",
    "comms": "comms (text, email, inbox, contacts)",
    "calendar": "calendar (agenda, schedule, tasks, goals)",
    "astro": "astro (solar, earth, catalogs, algebra, plots, data)",
    "files": "files (workspace, documents, pdf, extract, tables, audio)",
    "code": "code (git, scripts, project tasks)",
    "research": "research (reports, browser)",
    "pc_home": "pc and home (desktop, watch)",
    "sentinel": "sentinel (swarm status, units, logs, castes)",
}

KEYWORDS: dict[str, tuple[str, ...]] = {
    "images": (
        "image",
        "images",
        "picture",
        "pictures",
        "pic",
        "photo",
        "photos",
        "draw",
        "drawing",
        "edit",
        "vision",
        "look",
        "look at",
        "camera",
        "webcam",
        "ocr",
        "read text",
        "diagram",
        "diagrams",
        "diagramme",
        "screenshot",
        "mermaid",
        "flowchart",
        "svg",
        "typst",
    ),
    "comms": (
        "sms",
        "text",
        "text message",
        "texts",
        "send a text",
        "email",
        "e mail",
        "mail",
        "gmail",
        "inbox",
        "contact",
        "contacts",
        "address book",
        "phone book",
        "message",
    ),
    "calendar": (
        "calendar",
        "calender",
        "calandar",
        "agenda",
        "schedule",
        "appointment",
        "meeting",
        "todo",
        "to do",
        "to do list",
        "goal",
        "goals",
        "task",
        "tasks",
    ),
    "astro": (
        "astro",
        "astronomy",
        "solar",
        "sun",
        "planet",
        "planets",
        "earth",
        "quake",
        "earthquake",
        "catalog",
        "catalogue",
        "cas",
        "algebra",
        "equation",
        "plot",
        "chart",
        "graph",
        "data cell",
        "fits",
        "horizons",
        "arxiv",
        "apod",
        "derivative",
        "integral",
        "satellite",
    ),
    "files": (
        "file",
        "files",
        "workspace",
        "folder",
        "document",
        "doc",
        "pdf",
        "extract",
        "analyze",
        "analyse",
        "sql",
        "database",
        "spreadsheet",
        "csv",
        "xlsx",
        "docx",
        "sqlite",
        "transcribe",
        "transcription",
        "audio",
        "whisper",
        "wav",
        "mp3",
    ),
    "code": (
        "git",
        "commit",
        "repo",
        "repository",
        "script",
        "run script",
        "run a script",
        "run task",
        "project tasks",
        "code",
        "pytest",
        "ruff",
        "diff",
        "branch",
    ),
    "research": (
        "research",
        "report",
        "research report",
        "browser",
        "browse",
        "web browser",
        "chrome",
    ),
    "pc_home": (
        "desktop",
        "computer",
        "pc",
        "watch",
        "window",
        "house watch",
        "open ports",
        "rate limit",
        "lockouts",
        "egress",
        "screen",
    ),
    "sentinel": (
        "sentinel",
        "sentinels",
        "swarm",
        "caste",
        "castes",
        "emp",
        "harvester",
        "warden",
        "sanitizer",
        "tripwire",
        "cryptarch",
        "interceptor",
    ),
}

_BY_TOOL: dict[str, str] = {name: "core" for name in CORE}
for _group, _names in GROUPS.items():
    for _name in _names:
        _BY_TOOL[_name] = _group


def group_of(tool_name: str) -> str | None:
    """Return "core", a group name, or None when the tool is not in the table."""
    return _BY_TOOL.get(tool_name)


def tools_in(group: str) -> tuple[str, ...]:
    """Tools in one group. "core" is the always-loaded set."""
    if group == "core":
        return CORE
    return GROUPS[group]


def _compile_keyword_patterns() -> dict[str, re.Pattern[str]]:
    patterns: dict[str, re.Pattern[str]] = {}
    for group in GROUPS:
        parts: list[str] = []
        for phrase in KEYWORDS[group]:
            escaped = re.escape(phrase)
            if " " in phrase:
                parts.append(rf"(?<!\w){escaped}(?!\w)")
            else:
                parts.append(rf"\b{escaped}\b")
        patterns[group] = re.compile("|".join(parts))
    return patterns


_KEYWORD_PATTERNS: dict[str, re.Pattern[str]] = _compile_keyword_patterns()


def match_groups(text: str) -> list[str]:
    """Return group names matching ``KEYWORDS`` in ``GROUPS`` order."""
    lowered = (text or "").lower()
    if not lowered.strip():
        return []
    return [
        group
        for group in GROUPS
        if _KEYWORD_PATTERNS[group].search(lowered) is not None
    ]
