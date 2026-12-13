"""Skill cards for research, deadlines, notes, timers, data, diagrams, and watch/sentinel."""

from __future__ import annotations

from arelis.core.skills_types import SkillCard

CARDS_EXTRA: dict[str, SkillCard] = {
    "research": SkillCard(
        id="research",
        hints=(
            "investigate",
            "deep dive",
            "deep-dive",
            "deeply research",
            "deep research",
            "write a report",
            "research report",
            "multi-source",
            "thorough research",
            "in depth",
            "in-depth",
            "cite sources",
            "literature",
            "survey the",
        ),
        requires_tool="research_report",
        body="""
### Deep research
- For investigations, deep dives, multi-source reports, or research-role asks,
  call research_report with a short searchable query (the material, the math,
  the phenomenon) — not the whole paragraph, and not a product SKU unless
  that SKU is the subject. It searches, scrapes several distinct URLs
  (default eight), and writes Question / Findings / Uncertainties / Sources
  under outputs/research — do not invent that procedure by hand. A follow-up
  scrape of a URL the report missed is fine; the same URL twice is a loop.
- Pass recency=day or recency=week when the ask is news or current events.
- Ordinary "look this up" one-pagers can stay on web_search → scrape. Prefer
  research_report when they want thoroughness or a written report.
- Answer from the report's Findings and Sources. Never invent citations that
  are not in the tool result. Mark single-source answers clearly.
- Do not invent material grades, hysteresis percents, or formulas that were
  not in a page you opened. A paper about a different device (deformable
  mirror, FSM) is not a spec for their mount — say what the paper is about.
- Do not end with a menu of code you could write. Write the answer.
""".strip(),
    ),
    "deadline": SkillCard(
        id="deadline",
        hints=(
            "deadline",
            "deadlines",
            "what's due",
            "what is due",
            "pack my week",
            "upcoming deadlines",
            "coming up",
            "on my plate",
            "due this week",
            "what do i owe",
            "owe",
            "what's she owe",
            "whats she owe",
            "what does she owe",
            "what do they owe",
            "on her plate",
        ),
        requires_tool="tasks",
        body="""
### Deadlines and the week pack
- When the user asks what is due, for deadlines, or to pack their week, call
  tasks(action=list) for open items, then agenda(action=list or range) for
  upcoming events. Summarize conflicts and stale open tasks from those
  results — do not invent due dates or meetings.
- Mutates (tasks add/done, agenda create/update/delete) still open Allow;
  chatting is not permission.
""".strip(),
    ),
    "notes": SkillCard(
        id="notes",
        hints=(
            "desk note",
            "desk notes",
            "add a note",
            "take a note",
            "save a note",
            "my notes",
            "search my notes",
            "read my note",
            "list my notes",
            "jot down",
            "jot this down",
            "note to self",
        ),
        negative_hints=(
            "release notes",
            "patch notes",
            "musical note",
            "music note",
            "footnote",
            "foot note",
        ),
        requires_tool="notes",
        body="""
### Desk notes
- Use notes for short desk notes (the same folder as "keep this").
- Actions: add, append, update, delete, list, search, read. Always pass text=
  for add/append/update, and id/path for read/append/update/delete.
""".strip(),
    ),
    "remind": SkillCard(
        id="remind",
        hints=(
            "remind me",
            "set a reminder",
            "set a timer",
            "timer for",
            "ping me in",
            "alert me in",
            "cancel reminder",
            "cancel the reminder",
            "list reminders",
            "my reminders",
            "in 5 minutes",
            "in 10 minutes",
            "in 15 minutes",
            "in 30 minutes",
            "in an hour",
        ),
        negative_hints=(
            "every day",
            "every morning",
            "every week",
            "recurring",
            "cron",
            "daily briefing",
        ),
        requires_tool="remind",
        body="""
### In-process reminders and timers
- Use remind for one-shot reminders and timers up to 7 days: action=in with
  minutes= and message=, action=at with a local time or clock string, snooze,
  update, list, or cancel.
- Recurring or daily jobs belong to schedule, not remind.
""".strip(),
    ),
    "pdf": SkillCard(
        id="pdf",
        hints=(
            "merge pdf",
            "merge these pdf",
            "combine pdf",
            "split pdf",
            "split this pdf",
            "rotate pdf",
            "rotate pages",
            "pdf pages",
            "assemble pdf",
        ),
        negative_hints=(
            "read this pdf",
            "what does this pdf",
            "extract from the pdf",
            "create a pdf",
            "export as pdf",
            "export to pdf",
            "save as pdf",
        ),
        requires_tool="pdf",
        body="""
### Local PDF assembly
- Use pdf for inspecting (info) or structural PDF edits (merge, split, rotate,
  reorder, delete_pages); mutating actions write a new file and do not fill forms.
- Reading text from a PDF is doc_extract; writing prose to a new PDF is
  document.
""".strip(),
    ),
    "sql": SkillCard(
        id="sql",
        hints=(
            "sql",
            "sqlite",
            "select from",
            "sql query",
            "run a query",
            "query the database",
            "memory.db",
            "duckdb",
            "group by",
        ),
        negative_hints=(
            "insert into",
            "drop table",
            "create table",
        ),
        requires_tool="sql",
        body="""
### Read-only SQL queries
- Use sql for read-only SELECT queries against memory.db or a workspace CSV
  file. Never run INSERT, UPDATE, DELETE, DROP, or DDL statements.
""".strip(),
    ),
    "transcribe": SkillCard(
        id="transcribe",
        hints=(
            "transcribe",
            "transcription",
            "audio file",
            "voice memo",
            "voice note",
            "recording",
            ".wav",
            ".mp3",
            ".m4a",
            ".ogg",
            ".flac",
        ),
        requires_tool="transcribe",
        body="""
### Audio transcription
- Use transcribe with action=file and path= for local audio recordings. It
  never loads Whisper mid-turn.
""".strip(),
    ),
    "data_cell": SkillCard(
        id="data_cell",
        hints=(
            "data cell",
            "data_cell",
            "fits file",
            ".fits",
            "read_fits",
            "read_table",
            "light curve",
            "lightcurve",
            "photometry",
            "catalog table",
        ),
        requires_tool="data_cell",
        body="""
### Tabular and FITS data cells
- Use data_cell to run Python analysis over local CSV, TSV, or FITS files via
  read_table("name") or read_fits("name"), and save_png(fig, "chart.png") to
  display plots. Print the numeric result directly.
""".strip(),
    ),
    "diagram": SkillCard(
        id="diagram",
        hints=(
            "diagram",
            "flowchart",
            "sequence diagram",
            "mermaid",
            "vegalite",
            "vega-lite",
            "typst",
            "svg diagram",
            "architecture diagram",
            "state diagram",
            "er diagram",
            "class diagram",
            "draw a diagram",
        ),
        negative_hints=(
            "photorealistic",
            "photograph",
            "portrait",
            "painting",
            "watercolor",
            "oil painting",
        ),
        requires_tool="diagram",
        body="""
### Structured diagrams
- Use diagram with kind=mermaid|vegalite|typst|svg, source=text, and an
  optional out= filename. Use image for illustrations and plot for data charts.
""".strip(),
    ),
    "run_task": SkillCard(
        id="run_task",
        hints=(
            "run_task",
            "project tasks",
            "list project tasks",
            "npm script",
            "package.json script",
            "arelis-tasks",
            "run task",
            "run the build",
            "run lint",
            "run the linter",
            "run ruff",
        ),
        negative_hints=(
            "run diagnostics",
            "my tasks",
            "todo",
            "to-do",
            "add a task",
            "task list",
            "mark done",
        ),
        requires_tool="run_task",
        body="""
### Declared project tasks
- Use run_task with action=list to inspect declared project commands
  (pytest, package.json scripts, arelis-tasks.json) and action=run with
  name= to execute one. Not an arbitrary shell.
""".strip(),
    ),
    "contacts": SkillCard(
        id="contacts",
        hints=(
            "contact",
            "contacts",
            "address book",
            "phone book",
            "phone number for",
            "email address for",
            "add contact",
            "save contact",
            "update contact",
            "remove contact",
        ),
        requires_tool="contacts",
        body="""
### Contacts directory
- Use contacts with action=list|get|add|update|remove to inspect or manage
  the local address book. Do not block send_sms on a contacts lookup when a
  number or clear nickname was already provided.
""".strip(),
    ),
    "watch": SkillCard(
        id="watch",
        hints=(
            "house watch",
            "are we safe",
            "ports open",
            "open ports",
            "bound ports",
            "listeners",
            "rate limit",
            "rate limits",
            "lockouts",
            "bad token",
            "outbound api",
            "api volume",
            "egress",
            "being hammered",
            "watch snapshot",
        ),
        requires_tool="watch",
        body="""
### House watch
- Use watch to inspect bound ingest/IPC listeners, inbound rate limits and
  bad-token lockouts, outbound API volume, and Earth/web egress state.
- It is not antivirus and does not scan the whole PC.
""".strip(),
    ),
    "sentinel": SkillCard(
        id="sentinel",
        hints=(
            "sentinel",
            "sentinels",
            "sentinel swarm",
            "sentinel status",
            "sentinel logs",
            "sentinel units",
            "caste",
            "castes",
            "harvester",
            "warden",
            "sanitizer",
            "tripwire",
            "cryptarch",
            "interceptor",
            "emp halt",
            "sentinel emp",
            "retask",
            "deploy swarm",
            "recall swarm",
        ),
        requires_tool="sentinel_status",
        body="""
### Sentinel swarm telemetry and control
- Read-only queries: sentinel_status (running/EMP/caste counts), sentinel_list
  (filterable units), sentinel_logs (event log, newest first), and
  sentinel_castes (caste capabilities).
- Write controls: sentinel_command (deploy/stop/recall/retask/mission, max 50)
  and sentinel_emp (emergency stop all, no undo).
""".strip(),
    ),
}
