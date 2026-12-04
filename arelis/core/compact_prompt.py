"""Short, byte-stable prompt pieces. Essays stay in skill cards for humans.

The model server sees this module, not the card bodies. The tool JSON array still
lists every tool every turn (prefix cache). Descriptions and param
essays do not.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# Typed slash + idle chip. Same string both places so the chip opens the list.
TOOLS_SLASH = "/tools"

# One line per tool. Names + enums in the schema do the rest.
_SHORT_DESC: dict[str, str] = {
    "agenda": "local calendar",
    "analyze": "CSV / table. action=query + where/group_by/agg/on to answer a data question; never add up rows from head yourself",
    "browser": "her Chrome. no passwords/OTP. stop captcha|Pay. click text|ref|nth",
    "calculator": "exact arithmetic. takes '15% of 84', '30% off 59.99', '$4.50+$2'. not unit conversion (units), not equations (cas)",
    "camera": "webcam. inspect only",
    # Verbs stay in the action enum, including dsolve. This line only keeps
    # the parameters that enum does not explain. The old verb list was cut
    # so document, workspace, research_report, and web_search can say when
    # to use each one without growing the schema.
    "cas": "symbolic math. n= order, at= point, dir= vector",
    "catalog": (
        "arxiv, horizons, apod"
    ),
    "clipboard": "OS clipboard. action=read (default) | write with text=",
    "contacts": "local address book",
    "data_cell": "run Python on a data file (CSV, FITS)",
    "diagnostics": "local pytest / doctor. not a web search",
    "diagram": "Draw a diagram from text",
    "desktop": "your Windows session. look=screenshot (grabs+reads). no shell. no raw exe. stop Pay|delete|UAC",
    "doc_extract": "read PDF/scans, docx, xlsx, tex, FITS, HDF5, NetCDF",
    "document": "write a new file. not workspace. not to read a pdf",
    "earth": "Reality look / bands. not a web search",
    "git_info": "git. stash is list only. no push/reset/checkout",
    "goals": "long-lived goals",
    "image": "generate an image. confirm first",
    "image_edit": "edit a local image or overlay text. confirm first",
    "inbound_sms": "recent inbound texts. do not invent replies",
    "inbox": "Gmail list/search/trash/archive. action=download saves attachments. never claim delete without a tool",
    "memory": "durable facts / prefs. action=list to read them back",
    "ocr": "read text in an image",
    "notes": "desk notes. same folder as keep this",
    "pdf": "local PDFs. writes a new file. no form fill",
    "plot": "chart PNG. expr=sin(x)+xmin/xmax; or path=CSV table, not the picture",
    "python": (
        "short numerics (numpy). plt.savefig('name.png') shows in chat"
    ),
    "recall": "search memory. action=docs (+ kind) for local files. miss is a miss",
    "remind": "in-process timer. action=in minutes= + message; at=local time. max 7 days",
    "research_report": "first choice for a sourced multi-source report. searches and scrapes",
    "run_script": "sandbox or project .py",
    "run_task": "Run a program the project already named",
    "schedule": "local jobs. move a time with update, not delete+create",
    "sql": "read-only SELECT on memory.db or a workspace CSV. never INSERT/UPDATE/DELETE",
    "scrape": "readable page text. prefer for news/docs",
    "sentinel_castes": "caste capabilities",
    "sentinel_command": "count max 50. stop: unit_id or caste",
    "sentinel_emp": "emergency stop all. no undo",
    "sentinel_list": "units, filterable",
    "sentinel_logs": "event log, newest first",
    "sentinel_status": "EMP stop, caste counts",
    "send_email": "send mail. confirm card. never invent sent",
    # Prescriptive on purpose. The first attempt at this line said "do not
    # look up contacts first", and she stopped calling contacts — and stopped
    # calling send_sms too, answering in prose instead. A bare prohibition
    # tells her what not to do and leaves nowhere to go; wrong tool is
    # recoverable by a redirect, no tool means the text never sends.
    "send_sms": "text via the user's phone. confirm card. to= a nickname (wife, mom, me) or a number they gave, body= their words. contacts optional; never invent a number",
    "solar": "Reality sim. live lab is one source",
    "tasks": "short list. fix a typo with update, not remove+add",
    "tile": "View menu panels",
    "transcribe": "local audio file. never loads Whisper mid-turn",
    "units": "unit convert",
    "user_location": "user's saved place",
    "vision": "describe a local image",
    "watch": "house doors snapshot. not antivirus",
    "weather": "forecast. defaults to the user's own place, omit place for home, never look up their location first. place=city name, not coords",
    "web_fetch": "http(s) APIs / JSON. not pages. method=POST|PUT|PATCH|DELETE + headers/body for a real API; non-GET asks first",
    "web_search": "quick lookup. sourced report is research_report",
    # Action names stay in the enum. patch= and writes confirm do not.
    "workspace": "plain files in the code workspace, not a formatted document. patch=unified diff. writes confirm",
}


# Shipped every turn. Telegraph. Keywords tests lock are intentional.
COMPACT_TOOL_POLICY = """
tools: call; don't invent results. Never ask \"Would you like me to proceed / fetch / scrape / search / check?\" when the ask is clear. Multi-part: keep calling until done. Fallback: {\"tool\":\"<name>\",\"args\":{}} or {\"final\":\"<answer>\"}.
confirm: writes/sends = card, not a chat ask. Never claim a side effect unless a tool this turn succeeded. Confirmation without a tool is a lie.
browser: her Chrome; no password/OTP; stop captcha|Pay; click text|ref|nth. no goto_sign_in.
desktop: your Windows session; look=screenshot (grabs+reads); no shell; no raw exe; no password; stop Pay|delete|UAC.
web: web_search first; never guess a url; never answer from a snippet alone; never pass the title as url (copy the URL: value); Prefer scrape for pages; web_fetch for apis. After scrape, talk; do not paste the page.
weather: call weather; not search; not scrape; place=their words or omit; two cities = two calls.
location: user_location; do not web-guess. not before weather, weather resolves its own place.
sms: call send_sms immediately when to+body are known (nickname or any number they typed); do not re-ask for the body. contacts are hints, not a gate. inbound_sms sees everyone.
email: inbox list/search/trash/archive; send_email to send; never claim you deleted mail.
workspace: workspace read/write/list; inspect source with workspace; writes confirm. Code assess: list one folder then fanout-read; do not list the repo root. Same list/read this turn is a loop, open a new path or answer. Outside roots: stop; do not list parents; Allow the path or open Settings and add a folder there.
attach: image→vision|ocr; pdf→doc_extract; csv→analyze; table/FITS→data_cell; text→workspace. never invent file contents. never ask them to paste a PDF. ink pdf→one vision paths= (not 17 calls, not ocr).
memory: recall before claiming you do not know; remember/forget via the memory tool. \"what do you remember/know about me\" = memory action=list, not recall.
goals: goals. tasks: tasks. analyze: analyze. sql: sql. doc_extract: doc_extract. document: document. pdf: pdf. calculator: call calculator; do not compute the number yourself. diagnostics: diagnostics. cas: cas. clipboard: clipboard. ocr: ocr.
agenda: agenda (events; free=open slots). tile: tile (thinking|history|chat|…; filament chat = name=chat). schedule: schedule. remind: remind (in/at, not schedule). notes: notes.
image: image. image_edit: image_edit. vision: vision. transcribe: transcribe. research_report: research_report.
solar: solar. earth: earth. catalog: rise, set, how high, or is it up is horizons table=local, target=the body name, then repeat those sentences. Never send two numbers as the target. how far, closest, or farthest is horizons, target=body name, omit date and query, then repeat the tool sentences and do not add a closest or farthest. plot: plot (histogram|bar|line; xs/ys + out=png; path=CSV). units: units. python: python (numerics; savefig shows in chat; no network, no writing their files). run_script: code= in the sandbox or a project .py; asks before network or writing their files; not a shell; not diagnostics; not schedule run_now. watch: watch. git_info: git_info. camera: camera.
data_cell: a data file. code calls read_table("name") or read_fits("name"), argument name not path. save_png(fig, "chart.png") for a chart. print the answer. not weather.
diagram: diagram (mermaid|vegalite|typst|svg; source=text; not image/plot). run_task: run_task (list|run declared project tasks; not shell).
sentinel: sentinel_status (swarm state), sentinel_list (units), sentinel_logs (events), sentinel_castes (capabilities), sentinel_command (deploy/stop/recall/retask/mission), sentinel_emp (emergency stop all; no undo).
hands: one gesture, a pinch. still pinch clicks; a moving pinch grabs empty glass, the edge, or the title; two pinches resize a Reality shape or a tile; an open hand scrolls. instant voice: open/close history|thinking|days|camera|notify|contacts|chat|reality, span 1|2|3, close this. if they ask how hands or voice control works, explain that. do not invent a fist.
""".strip()


def compact_tool_policy() -> str:
    """The policy the model server sees. Skill cards stay in skills.py for hints."""
    return COMPACT_TOOL_POLICY


def format_tool_catalog(tools: Sequence[Mapping[str, Any]] | None = None) -> str:
    """Name + one line for the glass. Not the schema essays the model server used to see.

    Starts from ``_SHORT_DESC`` so a name that exists (cas, remind) cannot
    fall off a partial registry dump. Extra registry names still land.
    """
    rows: dict[str, str] = {
        name: skinny_description(name, desc) for name, desc in _SHORT_DESC.items()
    }
    for item in tools or ():
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        rows[name] = skinny_description(name, str(item.get("description") or ""))
    lines = ["What she can do. Ask by name.", ""]
    for name in sorted(rows, key=str.lower):
        lines.append(f"`{name}`: {rows[name]}")
    return "\n".join(lines)


def skinny_description(name: str, fallback: str = "") -> str:
    short = _SHORT_DESC.get((name or "").strip())
    if short:
        return short
    raw = (fallback or "").strip().replace("\n", " ")
    if not raw:
        return (name or "tool").strip() or "tool"
    cut = raw.split(". ", 1)[0].strip()
    if len(cut) > 140:
        cut = cut[:137].rstrip() + "…"
    return cut


def skinny_parameters(
    schema: dict[str, Any] | None,
    *,
    tool_name: str = "",
    param_hints: bool = False,
) -> dict[str, Any]:
    """Keep types, enums, required, property names. Drop description essays.

    A property that was only an essay becomes ``{}`` after the strip, which
    is worse than omitting it, the model sees a named hole with no type.
    Drop those. Give the field a type in the source schema if it should stay.

    When param_hints is True and tool_name is in the allowlist, keep specific
    parameter descriptions that help the model use the correct arguments.
    """
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}

    # Strip all descriptions first
    stripped = _strip_descriptions(schema)
    props = stripped.get("properties") if isinstance(stripped, dict) else None

    if isinstance(props, dict):
        # Filter out empty properties
        filtered = {
            key: value for key, value in props.items() if value != {}
        }

        from arelis.core.native_tool_calling import NATIVE_NOTES_ONLY_TEXT, NATIVE_PARAM_HINTS

        # The short hints go out in every mode. Stripping them in the default
        # (non-native) mode left the model no word on the fields that matter (#290).
        for (tn, pn), desc in NATIVE_PARAM_HINTS.items():
            if tn == tool_name and pn in filtered:
                filtered[pn]["description"] = desc

        if param_hints and tool_name:
            # For notes tool in native mode, only expose 'text' parameter (not aliases)
            if tool_name == "notes" and NATIVE_NOTES_ONLY_TEXT:
                # Remove content and body aliases, keep only text
                filtered = {
                    key: value for key, value in filtered.items()
                    if key not in ("content", "body")
                }

        stripped["properties"] = filtered
    # An empty required list says nothing; it only costs tokens every turn.
    if isinstance(stripped, dict) and stripped.get("required") == []:
        del stripped["required"]
    return stripped


def skinny_tool(
    name: str,
    description: str,
    parameters_schema: dict[str, Any] | None,
    *,
    param_hints: bool = False,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": skinny_description(name, description),
            "parameters": skinny_parameters(
                parameters_schema,
                tool_name=name,
                param_hints=param_hints,
            ),
        },
    }


def _strip_descriptions(node: Any) -> Any:
    """Strip descriptions recursively."""
    if isinstance(node, dict):
        return {
            key: _strip_descriptions(value)
            for key, value in node.items()
            if key != "description" or isinstance(value, dict)
        }
    if isinstance(node, list):
        return [_strip_descriptions(item) for item in node]
    return node
