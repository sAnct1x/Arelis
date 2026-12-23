"""Browser regexes and primary IntentSpec definitions for intent_catalog."""

from __future__ import annotations

import re
from dataclasses import dataclass

from arelis.core.intent_catalog_patterns import (
    _AGENDA_MENTION,
    _ATTENTION,
    _BRIEFING_MENTION,
    _DEADLINE_PACK,
    _DEEP_DIVE,
    _DEEP_DIVE_EXACT,
    _DOC_MENTION,
    _GOALS,
    _INBOUND_SMS_EXACT,
    _INBOUND_SMS_PRE,
    _INBOX_EXACT,
    _INBOX_PRE,
    _RECALL_PRE,
    _TASK_MENTION,
    _WEATHER_EXACT,
    _WEATHER_PRE,
    DOC_ASK,
)
from arelis.core.intent_catalog_types import IntentSpec, _clause_not_negated

# --- driving the user's own Chrome ---
#
# Preflight and plan_nudge both read these, and both used to own a copy. The
# copies drifted, always in the same direction: preflight learned a phrase and
# plan_nudge did not. "Walk to the museum" was directions to the nudge and
# nothing to the plan; so were "book us a table", "table for 4", "describe the
# page" and "tell me what's on this tab".
#
# The result was worse than either alone. Both are system messages on the same
# turn, so the model was told to call browser(action=maps) and, in the next
# breath, handed a plan for a different tool, or no plan at all where every
# other intent has one. Two matchers that disagree do not degrade gracefully;
# they argue in the prompt.
BROWSER_MAPS = re.compile(
    r"(?i)\b("
    r"directions\s+to|"
    r"how\s+do\s+i\s+get\s+to|"
    r"(?:google\s+)?maps\s+to|"
    r"drive\s+to|"
    r"walk\s+to|"
    r"route\s+to|"
    r"(?:text|sms|send)\s+(?:me\s+)?(?:the\s+)?directions"
    r")\b"
)

BROWSER_MAPS_SEND = re.compile(r"(?i)\b(?:text|sms|send)\s+(?:me\s+)?(?:the\s+)?directions\b")

BROWSER_SEARCH = re.compile(
    r"(?i)\b("
    r"search\s+(?:on\s+|for\s+)?(?:youtube|yt)|"
    r"(?:youtube|yt)\s+search|"
    r"search\s+youtube|"
    r"look\s+(?:up|for)\s+.{0,48}\s+on\s+youtube|"
    r"find\s+.{0,48}\s+on\s+youtube|"
    r"search\s+google\s+for|"
    r"google\s+this\s+in\s+(?:the\s+)?(?:browser|chrome)|"
    r"search\s+for\s+.{0,80}\bvideos?\b|"
    r"search\s+(?:on\s+)?amazon|"
    r"look\s+(?:up|for)\s+.{0,48}\s+on\s+amazon|"
    r"(?:you[\s-]*tube|youtube|yt).{0,100}\bsearch|"
    r"\bsearch.{0,80}(?:you[\s-]*tube|youtube)\b|"
    r"do\s+(?:a|an|us|the)\s+search|"
    r"pull\s+up\s+.{0,48}playlist|"
    r"(?:open|find|show)\s+.{0,48}playlist"
    r")\b"
)

BROWSER_FIRST = re.compile(
    r"(?i)\b("
    r"(?:play|open|click|watch)\s+(?:the\s+)?"
    r"(?P<n>first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|[1-5])"
    r"(?:\s+(?:one|result|video|link|hit))?"
    r"|the\s+(?P<n2>first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|[1-5])"
    r"\s+(?:one|result|video|link|hit)"
    r")\b"
)

BROWSER_CART = re.compile(
    r"(?i)\b("
    r"add\s+(?:it\s+|that\s+|this\s+|them\s+)?to\s+(?:(?:the|my)\s+)?(?:cart|bag)|"
    r"put\s+(?:it\s+|that\s+|this\s+)?in\s+(?:(?:the|my)\s+)?(?:cart|bag)"
    r")\b"
)

# Table / venue reservation in her Chrome (not the agenda calendar).
BROWSER_RESERVE = re.compile(
    r"(?i)\b("
    r"reserve\s+a\s+table|"
    r"book\s+a\s+table|"
    r"book\s+us\s+a\s+table|"
    r"get\s+(?:us\s+)?a\s+table|"
    r"make\s+(?:a\s+|us\s+a\s+)?reservation|"
    r"reservation\s+(?:at|for)|"
    r"table\s+for\s+\d|"
    r"opentable|"
    r"\bresy\b"
    r")\b"
)

# Compact text of the tab she is already on (not scrape-the-web).
BROWSER_READ = re.compile(
    r"(?i)\b("
    r"read\s+(?:this|the|my)\s+(?:tab|page)|"
    r"what(?:'s|\s+is|s)\s+on\s+(?:this|the|my)\s+(?:tab|page)|"
    r"what\s+does\s+(?:this|the)\s+(?:tab|page)\s+say|"
    r"tell\s+me\s+what(?:'s|\s+is)\s+on\s+(?:this|the|my)\s+(?:tab|page)|"
    r"describe\s+(?:what(?:'s|\s+is)\s+on\s+)?(?:the\s+|this\s+)?(?:page|tab)"
    r")\b"
)

# Click Sign in / Log in on the tab she is already on, not a fake action, not a
# guessed accounts.google.com URL. These three were byte-identical in both files.
LOGIN_NOUN = r"(?:sign[\s-]?in|log[\s-]?in|login)"
BROWSER_CLICK_SIGNIN = re.compile(
    r"(?i)\b("
    r"(?:click|press|tap)\s+(?:on\s+)?(?:the\s+)?" + LOGIN_NOUN + r"|"
    r"(?:go|navigate|take\s+me|bring\s+me)\s+to\s+(?:the\s+)?" + LOGIN_NOUN + r"|"
    r"open\s+(?:the\s+)?" + LOGIN_NOUN + r"|"
    r"proceed\s+with\s+(?:sign(?:ing)?|log(?:ging)?)[\s-]?in|"
    r"sign\s+me\s+in|"
    r"log\s+me\s+in"
    r")\b"
)
HOWTO_SIGNIN = re.compile(r"(?i)\bhow\s+(?:do\s+i|to)\s+(?:sign|log)\s*in\b")
BARE_SIGNIN = re.compile(r"(?i)^\s*(?:please\s+)?(?:sign|log)\s*in\s*[.!?]*$")

WEATHER = IntentSpec(
    kind="weather",
    patterns=(_WEATHER_PRE,),
    expected_tools=("weather",),
    nudge=(
        "Intent preflight: this message asks about weather. "
        "Call weather now. Pass place as they said it. "
        "Omit place for where they are. Do not scrape. "
        "Do not ask permission in chat."
    ),
    schema_tools=frozenset({"weather", "user_location", "web_fetch"}),
    exactness=_WEATHER_EXACT,
    auto_hint=True,
)

RECALL = IntentSpec(
    kind="recall",
    patterns=(_RECALL_PRE,),
    expected_tools=("recall",),
    nudge=(
        "Intent preflight: this message asks about something from "
        "prior chat or memory. Call the recall tool now before "
        "claiming you do not know or inventing what was said. "
        "Do not ask permission in chat."
    ),
    schema_tools=frozenset({"recall", "memory"}),
    exactness=(_RECALL_PRE,),
    auto_hint=True,
)

INBOUND_SMS = IntentSpec(
    kind="inbound_sms",
    patterns=(_INBOUND_SMS_PRE,),
    expected_tools=("inbound_sms",),
    nudge=(
        "Intent preflight: this message asks about inbound texts "
        "or a reply. Call inbound_sms now. Do not invent a reply "
        "body, do not web_search for private messages, and do not "
        "ask permission in chat."
    ),
    full_surface=True,
    schema_tools=frozenset({"inbound_sms", "send_sms", "contacts"}),
    exactness=_INBOUND_SMS_EXACT,
    auto_hint=True,
)

SMS_SEND = IntentSpec(
    kind="sms_send",
    patterns=(),
    expected_tools=("send_sms",),
    nudge="",
    full_surface=True,
    schema_tools=frozenset({"send_sms", "inbound_sms", "contacts"}),
    surface_phrases=(
        "text ",
        "sms",
        "send a text",
    ),
)

COMPOSE_EMAIL = IntentSpec(
    kind="compose_email",
    patterns=(),
    expected_tools=("send_email",),
    nudge="",
    full_surface=True,
    schema_tools=frozenset({"inbox", "send_email"}),
    surface_phrases=(
        "send an email",
        "email ",
    ),
)

INBOX = IntentSpec(
    kind="inbox",
    patterns=(_INBOX_PRE,),
    expected_tools=("inbox",),
    nudge=(
        "Intent preflight: this message asks about inbox/mail "
        "arrival. Call inbox (list or summarize). Do not call "
        "send_email unless they clearly asked to compose or send. "
        "Do not ask permission in chat."
    ),
    schema_tools=frozenset({"inbox", "send_email"}),
    exactness=_INBOX_EXACT,
    research_extra=True,
)

RESEARCH = IntentSpec(
    kind="research",
    patterns=(_DEEP_DIVE,),
    expected_tools=("research_report",),
    nudge=(
        "Intent preflight: this message asks for a deep dive or "
        "multi-source report. Call research_report now with the "
        "user's question as query (add recency=day or week for "
        "news). Do not invent citations, and do not ask permission "
        "in chat."
    ),
    schema_tools=frozenset(
        {
            "research_report",
            "web_search",
            "scrape",
            "web_fetch",
            "calculator",
            "python",
            "cas",
            "units",
        }
    ),
    exactness=_DEEP_DIVE_EXACT,
    auto_hint=True,
)

DEADLINE = IntentSpec(
    kind="deadline_pack",
    patterns=(_DEADLINE_PACK,),
    expected_tools=("tasks", "agenda"),
    nudge=(
        "Intent preflight: this message asks about deadlines or "
        "what is due. Call tasks(action=list) for open items, then "
        "agenda(action=list or range) for upcoming events, then "
        "summarize conflicts and stale tasks. Mutates still need "
        "Allow, do not ask permission in chat."
    ),
    schema_tools=frozenset({"tasks", "agenda"}),
    auto_hint=True,
    research_extra=True,
)

# "What needs my attention" is still a fair question; the tool that answered it
# is gone. It only ever aggregated tasks, goals and the near calendar, so the ask
# now goes to those directly. Expecting tasks alone keeps the round count honest, 
# the nudge invites the calendar when the ask is really about the day.
ATTENTION = IntentSpec(
    kind="attention",
    patterns=(_ATTENTION,),
    expected_tools=("tasks",),
    nudge=(
        "Intent preflight: this message asks what is urgent or needs attention. "
        "Read it from the stores: call tasks for what is open and overdue, goals "
        "for active commitments, and agenda if the urgency is about today or "
        "tomorrow. Do not invent urgency. Do not ask permission in chat."
    ),
    schema_tools=frozenset({"tasks", "goals", "agenda"}),
    auto_hint=True,
)

GOALS = IntentSpec(
    kind="goals",
    patterns=(_GOALS,),
    expected_tools=("goals",),
    nudge=(
        "Intent preflight: this message asks about goals or "
        "commitments. Call goals now (list, add, pause/resume, "
        "done/complete, or drop with id). Completed goals leave the "
        "default active list, use status=done or status=all to see "
        "them again. Do not invent goals. Chores stay on tasks; "
        "identity prefs on memory. Allow still applies, do not ask "
        "permission in chat."
    ),
    schema_tools=frozenset({"goals"}),
    auto_hint=True,
)

AGENDA = IntentSpec(
    kind="agenda",
    patterns=(_AGENDA_MENTION,),
    expected_tools=("agenda",),
    nudge="",
    schema_tools=frozenset({"agenda"}),
    research_extra=True,
    surface_phrases=(
        "add to my calendar",
        "create an event",
        "calendar event",
        "create a calendar",
    ),
)

# "Morning summary" / "what's going on today" used to have one tool that stitched
# the day together. Without it the ask has to be assembled, so this widens the
# surface rather than naming a single call, and stays a schema hint, not an
# expected tool, because there is no longer one right answer to expect.
BRIEFING = IntentSpec(
    kind="briefing",
    patterns=(_BRIEFING_MENTION,),
    expected_tools=(),
    nudge="",
    schema_tools=frozenset({"agenda", "inbox", "tasks", "goals", "weather"}),
    research_extra=True,
)

TASKS = IntentSpec(
    kind="tasks",
    patterns=(_TASK_MENTION,),
    expected_tools=("tasks",),
    nudge=(
        "Intent preflight: this message asks about to-dos. Call tasks "
        "now (list, add, or remove). Do not invent tasks. Do not call "
        "weather or web_search. Allow still applies, do not ask "
        "permission in chat."
    ),
    schema_tools=frozenset({"tasks"}),
    auto_hint=True,
    research_extra=True,
)

DOCS = IntentSpec(
    kind="docs",
    patterns=(_DOC_MENTION, DOC_ASK),
    expected_tools=("doc_extract",),
    nudge="",
    schema_tools=frozenset({"doc_extract"}),
    research_extra=True,
)

_DOCUMENT_CREATE = (
    re.compile(
        r"(?i)\b(?:create|make|write|generate|export|draft)\s+"
        r"(?:(?:me\s+)?(?:a\s+|an\s+|the\s+)?)?"
        r"(?:pdf|docx|xlsx|csv|(?:excel\s+)?(?:spreadsheet|workbook)|excel\s+file|"
        r"word\s+doc(?:ument)?|markdown(?:\s+file)?|text\s+file)\b"
    ),
    re.compile(
        r"(?i)\b(?:save|export|download)\s+"
        r"(?:(?:it|this|that|them|the\s+\w+)\s+)?"
        r"(?:as|to)\s+(?:a\s+|an\s+)?"
        r"(?:pdf|docx|xlsx|csv|excel|word|markdown)\b"
    ),
    re.compile(
        r"(?i)\b(?:create|make|write|generate)\s+"
        r"(?:(?:me\s+)?(?:a\s+|an\s+)?)?"
        r"(?:\d+\s*[-\s]?\s*page\s+)?(?:pdf\s+)?report\b"
        r".{0,40}\b(?:pdf|docx|word)\b"
    ),
    # "Write the result as a PDF" / "Put the report in the file" never
    # said "write a pdf", so a sourced report was allowed to finish in chat.
    re.compile(
        r"(?i)\b(?:write|put|save|export)\b.{0,48}\bas\s+(?:a\s+|an\s+)?pdf\b"
    ),
    re.compile(
        r"(?i)\bput\s+the\s+(?:report|result)\s+in\s+the\s+file\b"
    ),
    # "Edit that workbook: add a sheet..." is a file they can open, not a
    # desktop drive of Excel.
    re.compile(
        r"(?i)\b(?:edit|update|change|modify)\s+"
        r"(?:(?:me\s+)?(?:a\s+|an\s+|the\s+|that\s+|this\s+|my\s+)?)?"
        r"(?:xlsx|excel|spreadsheet|workbook|(?:excel\s+)?sheet)\b"
    ),
    re.compile(r"(?i)\badd\s+a\s+sheet\b"),
)

DOCUMENT = IntentSpec(
    kind="document",
    patterns=_DOCUMENT_CREATE,
    expected_tools=("document",),
    nudge=(
        "Intent preflight: this message asks for a file they can open. "
        "Call document now with format (pdf, docx, xlsx, csv, md, or txt), "
        "a title, and the full body. To change an existing workbook, pass "
        "from_path; it writes a copy. Do not use desktop to drive Excel. "
        "Do not dump the document into chat. "
        "Do not call doc_extract, that reads an existing PDF. "
        "Allow still applies, do not ask permission in chat."
    ),
    schema_tools=frozenset({"document"}),
    auto_hint=True,
    research_extra=True,
)

_PLOT_MENTION = (
    re.compile(r"(?i)\bplot\s+(?:this|the|my|it)\b"),
    re.compile(r"(?i)\b(?:scatter|line)\s+plot\b"),
    re.compile(r"(?i)\bplot\s+residuals\b"),
    re.compile(r"(?i)\bfit\s+a\s+line\b"),
    re.compile(r"(?i)\b(?:line|bar|scatter|histogram)\s+chart\b"),
    re.compile(r"(?i)\b(?:histogram|bar\s+chart|subplots?)\b"),
    re.compile(r"(?i)\bchart\s+(?:this|the|my)\b"),
    re.compile(r"(?i)\bmake\s+a\s+(?:plot|chart|graph)\b"),
    # claims.py had this one and the catalog did not, so "show me a chart of
    # this" was a chart to the gate that refuses invented numbers and not a
    # chart to the nudge that would have sent the plot tool at it.
    re.compile(r"(?i)\bshow\s+me\s+a\s+(?:plot|chart|graph)\b"),
    # "gives me a graph of position over time" never said "make a plot".
    re.compile(r"(?i)\b(?:give|gives|draw|write)\s+(?:me\s+)?(?:a\s+)?(?:graph|plot|chart)\b"),
    re.compile(r"(?i)\b(?:a\s+)?graph\s+of\b"),
    re.compile(r"(?i)\b(?:position|height|trajectory)\s+over\s+time\b"),
    re.compile(r"(?i)\bplot\s+.{0,40}\b(?:csv|tsv|xlsx|spreadsheet|columns?)\b"),
    re.compile(r"(?i)\bplot\s+[a-zA-Z]\s*="),
)

PLOT = IntentSpec(
    kind="plot",
    patterns=_PLOT_MENTION,
    expected_tools=("plot",),
    nudge=(
        "Intent preflight: this message asks for a chart. Call plot now "
        "(line, scatter, histogram, bar, subplots, or residuals) with xs/ys "
        "numbers and out='name.png', "
        "or a CSV via path= plus x/y column names. path= is the table, not the PNG. "
        "If you need numbers first, call python, then plot. Allow applies. "
        "Do not draw an ASCII chart. Do not call image."
    ),
    schema_tools=frozenset({"plot", "analyze"}),
    auto_hint=True,
    research_extra=True,
)

_CATALOG_MENTION = (
    re.compile(r"(?i)\barxiv\b"),
    re.compile(r"(?i)\bpreprints?\b"),
    re.compile(r"(?i)\bjpl\s+horizons\b"),
    re.compile(r"(?i)\bephemeris\b"),
    re.compile(r"(?i)\bask\s+horizons\b"),
    re.compile(
        r"(?i)\bwhere is (?:mercury|venus|mars|jupiter|saturn|uranus|"
        r"neptune|pluto|the moon)\b.{0,24}\b(tonight|today|now)\b"
    ),
    re.compile(r"(?i)\b(apod|astronomy picture of the day)\b"),
    re.compile(r"(?i)\bnasa'?s? (?:photo|picture) of the day\b"),
    re.compile(r"(?i)\b(nasa\s+ads|adsabs|astrophysics data system)\b"),
    # Asking for a paper without naming the catalog. These four were only in
    # claims.py, so "find me a paper on X" was refused for having no warrant
    # while nothing had told the model to go and get one.
    re.compile(r"(?i)\bfind me a paper\b"),
    re.compile(r"(?i)\blook up a paper\b"),
    re.compile(r"(?i)\bpapers on\b"),
    re.compile(r"(?i)\bsearch arxiv\b"),
)

_SOLAR_BODY_NAMES = (
    r"mercury|venus|earth|mars|jupiter|saturn|uranus|neptune|pluto|"
    r"the\s+moon|moon|the\s+sun|sun|ceres|vesta|pallas|hygiea|"
    r"phobos|deimos|io|europa|ganymede|callisto|titan|enceladus|"
    r"mimas|tethys|dione|rhea|iapetus|triton"
)

_SOLAR_BODY_ASK = (
    re.compile(rf"(?i)\bhow big is (?:{_SOLAR_BODY_NAMES})\b"),
    re.compile(rf"(?i)\b(?:radius|diameter)\s+of (?:{_SOLAR_BODY_NAMES})\b"),
    re.compile(rf"(?i)\b(?:{_SOLAR_BODY_NAMES})\b.{{0,28}}\b(?:radius|diameter)\b"),
    re.compile(rf"(?i)\b(?:gravity|surface gravity)\s+on (?:{_SOLAR_BODY_NAMES})\b"),
    re.compile(rf"(?i)\b(?:{_SOLAR_BODY_NAMES})\b.{{0,20}}\bgravity\b"),
    re.compile(rf"(?i)\bhow massive is (?:{_SOLAR_BODY_NAMES})\b"),
    re.compile(rf"(?i)\bmass of (?:{_SOLAR_BODY_NAMES})\b"),
    re.compile(rf"(?i)\bwhere is (?:{_SOLAR_BODY_NAMES})\b"),
    re.compile(rf"(?i)\bhow far (?:away )?is (?:{_SOLAR_BODY_NAMES})\b"),
    re.compile(rf"(?i)\b(?:{_SOLAR_BODY_NAMES})\b.{{0,20}}\b(?:how far|how big)\b"),
)

SOLAR_BODY = IntentSpec(
    kind="solar",
    patterns=_SOLAR_BODY_ASK,
    expected_tools=("solar", "catalog", "units"),
    nudge=(
        "Intent preflight: a planet/moon fact. Reality's solar lab can "
        "answer it (solar action=body) from the live IAS15 state and the "
        "IAU/DE440 numbers the sim uses. catalog Horizons and units "
        "constants are also fine. Do not recite GM or radius from memory."
    ),
    schema_tools=frozenset({"solar", "catalog"}),
    auto_hint=True,
    research_extra=True,
)

_SOLAR_STATUS_ASK = (
    re.compile(r"(?i)\bsolar system status\b"),
    re.compile(r"(?i)\bdump the solar(?: system)?(?: state| status)?\b"),
    re.compile(r"(?i)\bsolar system state\b"),
)
_EARTH_STATUS_ASK = (
    re.compile(r"(?i)\bearth status\b"),
    re.compile(r"(?i)\bdump the earth(?: state| status)?\b"),
    re.compile(r"(?i)\bearth state\b"),
)

SOLAR_STATUS = IntentSpec(
    kind="solar_status",
    patterns=_SOLAR_STATUS_ASK,
    expected_tools=("solar",),
    nudge=(
        "Intent preflight: they asked for the solar lab HUD or a dump. "
        "Call solar with action=status (or dump if they said dump). "
        "Do not open the browser. Do not reuse a prior maps/drive turn."
    ),
    schema_tools=frozenset({"solar"}),
    auto_hint=True,
)

EARTH_STATUS = IntentSpec(
    kind="earth_status",
    patterns=_EARTH_STATUS_ASK,
    expected_tools=("earth",),
    nudge=(
        "Intent preflight: they asked for Earth-zone status or a dump. "
        "Call earth with action=status (or dump if they said dump). "
        "Do not call solar. Do not open the browser."
    ),
    schema_tools=frozenset({"earth"}),
    auto_hint=True,
)


def solar_status_action(text: str) -> str:
    return "dump" if re.search(r"(?i)\bdump\b", text or "") else "status"


def earth_status_action(text: str) -> str:
    return "dump" if re.search(r"(?i)\bdump\b", text or "") else "status"


def run_script_path(text: str) -> str:
    """Named .py in a run/execute ask, or empty."""
    match = _RUN_SCRIPT_FILE.search(text or "")
    return str(match.group("path") or "").strip() if match else ""


SCIENCE_CATALOG = IntentSpec(
    kind="catalog",
    patterns=_CATALOG_MENTION,
    expected_tools=("catalog",),
    nudge=(
        "Intent preflight: this message named a science catalog. Call catalog "
        "now (arxiv, horizons, apod, or ads). Do not invent a paper or "
        "ephemeris. Do not scrape NASA JavaScript."
    ),
    schema_tools=frozenset({"catalog"}),
    auto_hint=True,
    research_extra=True,
)

# Phrase-only. "run diagnostics on my car" and "don't run diagnostics" are not
# a request to execute this checkout's pytest tree.
# Nobody says "run diagnostics". This matched that phrase and nothing else, so
# "run the tests", "run pytest" and "do the tests pass?" armed no rule anywhere
# same class as the day-planning gap in `_TASKS_UTTERANCE`: written for the
# phrasing a developer types, not the one a person says.
#
# The trailing `(?!\s+on\b)` on both run-forms is doing real work: it keeps
# "run diagnostics on my car" and "run the tests on the staging server" out,
# because neither is a request to run *her* suite. A specifier word is only
# allowed after "the", "all", or "my", so "run the inbox tests" is still her
# suite (target=) and "run some tests" is not a free slot.
_DIAGNOSTICS_NAMED = re.compile(
    r"(?i)(?<!n't )(?<!not )(?<!never )\b(?:"
    r"(?:run|call|use|using)\s+(?:the\s+)?diagnostics(?:\s+tool)?|"
    r"(?:check|run)\s+(?:tests/test_\w+\.py)"
    r")"
)
_DIAGNOSTICS_SUITE = re.compile(
    r"(?i)(?<!n't )(?<!not )(?<!never )\b(?:"
    r"run\s+(?:(?:the|all|my)\s+(?:\w+\s+)?)?tests?\b(?!\s+on\b)|"
    r"run\s+(?:the\s+)?test\s+suite\b|"
    r"run\s+pytest\b|"
    r"do\s+(?:the\s+|all\s+(?:the\s+)?)?tests?\s+pass\b|"
    r"are\s+(?:the\s+|all\s+(?:the\s+)?)?tests?\s+passing\b|"
    r"is\s+the\s+(?:suite|build)\s+green\b"
    r")"
)

DIAGNOSTICS = IntentSpec(
    kind="diagnostics",
    patterns=(_DIAGNOSTICS_NAMED, _DIAGNOSTICS_SUITE),
    expected_tools=("diagnostics",),
    veto_negation=True,
    nudge=(
        "Intent preflight: they asked to run diagnostics. "
        "Call diagnostics now. Do not invent pass/fail counts from memory. "
        "Allow still applies, do not ask permission in chat."
    ),
    schema_tools=frozenset({"diagnostics"}),
    exactness=(_DIAGNOSTICS_NAMED, _DIAGNOSTICS_SUITE),
    auto_hint=True,
    research_extra=True,
)

# Phrase-only. "watch a movie" / "port wine" are not a house-watch ask.
_WATCH_ASK = re.compile(
    r"(?i)(?<!n't )(?<!not )"
    r"(?:\bare we (?:safe|protected|secure)\b|"
    r"\bhouse watch\b|"
    r"\bwatch status\b|"
    r"\bsecurity (?:watch|status|check)\b|"
    r"\b(?:open ports|ports open|listening ports?)\b|"
    r"\b(?:network\s+listeners?|bound\s+listeners?|inbound\s+(?:watch\s+)?traffic)\b|"
    r"\bmass api\b|"
    r"\b(?:api (?:budget|flood|quota)|being (?:hammered|scanned))\b|"
    r"\b(?:inbound lock|egress mute|auth(?:entication)? fail)\b)"
)

# Phrase-only. "run diagnostics" / "run the tests" / schedule "run now" stay out.
_RUN_SCRIPT_FILE = re.compile(
    r"(?i)(?<!n't )(?<!not )(?<!never )\b(?:run|execute)\s+"
    r"(?!diagnostics\b)(?!the\s+tests\b)(?!this\s+job\b)(?!the\s+job\b)(?!now\b)"
    r"(?:(?:the|that|my)\s+(?:script|program|file)\s+)?"
    r"(?P<path>[\w./\\-]+\.py)\b"
)
_RUN_SCRIPT_BARE = re.compile(
    r"(?i)(?<!n't )(?<!not )(?<!never )\b(?:run|execute)\s+"
    r"(?:the|that|my)\s+(?:script|program)\b"
    r"(?!\s+now\b)(?!\s+job\b)"
)
_RUN_IT_AGAIN = re.compile(r"(?i)(?<!n't )(?<!not )(?<!never )\brun\s+it\s+again\b")
# "run it with run_script" / "then run it" / "and run the file"
# Pattern for "run it" - will be combined with script context check in custom IntentSpec
_RUN_IT = re.compile(
    r"(?i)(?<!n't )(?<!not )(?<!never )"
    r"\b(?:then\s+|and\s+)?(?:run|execute)\s+it\b"
)
# Pattern to check if text has script context anywhere
_HAS_SCRIPT_CONTEXT = re.compile(
    r"(?i)\.py\b|run_script|\bscript\b"
)
# "call run_script on work/sq.py"
_CALL_RUN_SCRIPT = re.compile(
    r"(?i)\bcall\s+run_script\b"
)
# "Write and run Python that fetches https://..." or "appends a line to C:\..."
_SANDBOX_PYTHON_NET = re.compile(
    r"(?i)\b(?:write|run|execute)\b.{0,80}\bpython\b.{0,200}"
    r"\b(?:https?://|urllib|fetches?\b|http\s+status)\b"
)
_SANDBOX_PYTHON_FILE = re.compile(
    r"(?i)\b(?:write|run|execute)\b.{0,80}\bpython\b.{0,240}"
    r"\b(?:appends?\s+a\s+line|appends?\s+to)\b"
)
_SANDBOX_PYTHON_CODE = re.compile(
    r"(?i)\b(?:write|run|execute)\b.{0,50}\bpython\b.{0,140}"
    r"(?:\b(?:sandbox|openpyxl|astropy|h5py|hdf5|workbook|spreadsheet|work\s+folder)\b|(?-i:\bFITS\b))"
)


def _run_it_with_script_context(text: str) -> bool:
    """True when text matches 'run it' AND has script context (.py / script / run_script)."""
    raw = text or ""
    if not raw.strip():
        return False
    # Must match "run it" pattern
    if not _RUN_IT.search(raw):
        return False
    # AND must have script context somewhere in the text
    return bool(_HAS_SCRIPT_CONTEXT.search(raw))


@dataclass(frozen=True)
class _RunScriptSpec(IntentSpec):
    """RUN_SCRIPT with custom logic for _RUN_IT requiring script context."""

    def matches(self, text: str) -> bool:
        """Check all patterns; _RUN_IT additionally requires script context."""
        raw = text or ""
        if not raw.strip():
            return False
        
        # Check each pattern
        for pattern in self.patterns:
            if pattern is _RUN_IT:
                # Special handling: must also have script context
                if _run_it_with_script_context(raw):
                    hit = _RUN_IT.search(raw)
                    if hit and (not self.veto_negation or _clause_not_negated(raw, hit.start())):
                        return True
            else:
                # Normal pattern matching
                hit = pattern.search(raw)
                if hit and (not self.veto_negation or _clause_not_negated(raw, hit.start())):
                    return True
        return False


RUN_SCRIPT = _RunScriptSpec(
    kind="run_script",
    patterns=(
        _RUN_SCRIPT_FILE,
        _RUN_SCRIPT_BARE,
        _RUN_IT_AGAIN,
        _RUN_IT,
        _CALL_RUN_SCRIPT,
        _SANDBOX_PYTHON_NET,
        _SANDBOX_PYTHON_FILE,
        _SANDBOX_PYTHON_CODE,
    ),
    expected_tools=("run_script",),
    veto_negation=True,
    nudge=(
        "Intent preflight: they asked to run a program. "
        "Call run_script: path= for a .py they named, or code= for Python "
        "that needs the network or changes a file they named. Not a shell. "
        "Not diagnostics. Not schedule run_now. Not run_task. "
        "Not the python cell (it cannot use the network or change their files). "
        "A first sandbox run that needs those is refused; the same code again "
        "shows the card. Allow still applies, do not ask permission in chat."
    ),
    schema_tools=frozenset({"run_script"}),
    auto_hint=True,
)

WATCH = IntentSpec(
    kind="watch",
    patterns=(_WATCH_ASK,),
    expected_tools=("watch",),
    veto_negation=True,
    nudge=(
        "Intent preflight: they asked about the house watch (ports, inbound, "
        "outbound APIs). Call watch now. Report the snapshot. Do not invent a "
        "threat or claim the PC is fully secured."
    ),
    schema_tools=frozenset({"watch"}),
    auto_hint=True,
    research_extra=True,
)
