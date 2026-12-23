"""Compiled intent matchers and tabular/path helpers for intent_catalog."""

from __future__ import annotations

import re

# "Who are you" is identity, not a web lookup. Do not steal "who is this"
# (a fighter on TV, a photo) or "who won".
_IDENTITY_ASK = re.compile(
    r"(?i)^\s*(?:"
    r"who\s+are\s+you|"
    r"what\s+are\s+you|"
    r"what(?:'s|\s+is)\s+your\s+name|"
    r"what(?:'s|\s+is)\s+your\s+name\s+again|"
    r"introduce\s+yourself"
    r")[?!.\s]*$"
)

# The clock is already in the system prompt (now_line). These asks must not
# take the unmatched "what/who/when" web fallback, which fail-opens every
# tool schema and costs a 30s prefill for the time of day.
_LOCAL_CLOCK = re.compile(
    r"(?i)^\s*(?:"
    r"what\s+time\s+is\s+it(?:\s+(?:now|right\s+now|currently))?"
    r"|what(?:'s|\s+is)\s+the\s+time(?:\s+(?:now|right\s+now))?"
    r"|what(?:'s|\s+is)\s+(?:the\s+)?current\s+time"
    r"|tell\s+me\s+the\s+time"
    r"|what\s+day\s+is\s+it(?:\s+today)?"
    r"|what(?:'s|\s+is)\s+today'?s\s+date"
    r"|what\s+date\s+is\s+it"
    r"|what(?:'s|\s+is)\s+the\s+date(?:\s+today)?"
    r"|what\s+day\s+of\s+the\s+week(?:\s+is\s+it)?"
    r")[?!.\s]*$"
)

# The screen theme is already in the system prompt (theme_line). These asks
# must not take the unmatched "what" web fallback. A book's theme does not
# match: that still needs a search. "am I on" / "my theme" is the screen.
_THEME_ASK = re.compile(
    r"(?i)^\s*(?:"
    r"(?:what|which)\s+(?:theme|skin)\s+(?:am\s+i|are\s+(?:we|you))\s+(?:on|using)"
    r"(?:\s+right\s+now|\s+currently|\s+now)?"
    r"|what(?:'s|\s+is)\s+(?:my|our|your)\s+(?:current\s+|active\s+)?(?:theme|skin)"
    r"(?:\s+right\s+now|\s+currently|\s+now)?"
    r"|what(?:'s|\s+is)\s+the\s+(?:current|active)\s+(?:theme|skin)"
    r"(?:\s+right\s+now|\s+currently|\s+now)?"
    r")(?:\s+please)?[?!.\s]*$"
)

# --- matchers (moved verbatim from preflight / claims) ---

_SCI_TEMP = (
    r"(?<!room )(?<!room-)(?<!color )(?<!color-)(?<!body )(?<!body-)"
    r"(?<!critical )(?<!critical-)(?<!curie )(?<!curie-)"
    r"(?<!melting )(?<!melting-)(?<!boiling )(?<!boiling-)"
    r"(?<!ambient )(?<!ambient-)temperature"
)
_WEATHER_PRE = re.compile(
    rf"(?i)\b("
    rf"weather|forecast|{_SCI_TEMP}|how\s+hot|how\s+cold|"
    rf"is\s+it\s+(going\s+to\s+)?(rain|snow)|umbrella|"
    rf"degrees?\s+(outside|today)|humid"
    rf")\b"
)
_WEATHER_EXACT = (
    re.compile(
        rf"(?:what(?:'s|\s+is)|how(?:'s|\s+is)|check|tell\s+me).{{0,24}}"
        rf"(?:weather|{_SCI_TEMP}|forecast)\b",
        re.I | re.S,
    ),
    re.compile(
        rf"\b(?:weather|forecast|{_SCI_TEMP})\b.{{0,40}}"
        rf"(?:today|tonight|tomorrow|outside|now|near\s+me|\bin\s+\w+)",
        re.I | re.S,
    ),
    re.compile(
        r"\b(?:is\s+it|will\s+it)\s+(?:rain(?:ing)?|snow(?:ing)?|cold|hot|warm)\b",
        re.I,
    ),
    # Imperative forecast asks count, not only questions.
    re.compile(
        r"\b(?:get|fetch|look\s+up|pull|give\s+me)\b.{0,60}"
        r"\b(?:weather|forecast|temperature)s?\b",
        re.I | re.S,
    ),
    re.compile(
        r"\b(?:weather|forecast)\b.{0,48}\bfor\s+\w+",
        re.I | re.S,
    ),
)

_RECALL_PRE = re.compile(
    r"(?i)\b("
    r"what\s+did\s+i\s+(?:say|tell|ask)|"
    r"do\s+you\s+remember|"
    r"you\s+told\s+me|"
    r"from\s+(?:our|my)\s+(?:chat|conversation)"
    r")\b"
)

# Everything between the trigger phrase and the search terms. "what did I
# tell you about X" leaves a dangling "you" once the trigger is cut, and
# "about" / "the" are in every transcript, so neither narrows anything.
_RECALL_ADDRESSEE = re.compile(r"(?i)^\s*(?:you|me|us)\b\s*")
_RECALL_LEAD = re.compile(r"(?i)^\s*(?:about|regarding|concerning|on)\b\s*")
_RECALL_DETERMINER = re.compile(r"(?i)^\s*(?:the|a|an|my|our|that|this|some)\b\s*")
# When it was said is not what was said. Leaving "last night" in the query
# ranks every transcript that happens to contain those words.
_RECALL_WHEN = re.compile(
    r"(?i)\s*\b(?:"
    r"last\s+(?:night|week|month|year|time)|"
    r"yesterday|recently|earlier(?:\s+today)?|"
    r"this\s+(?:morning|afternoon|evening)|"
    r"the\s+other\s+(?:day|night)|"
    r"a\s+(?:while|few\s+days|couple\s+(?:of\s+)?days)\s+ago"
    r")\b\s*$"
)
# Spoken leftovers after "what did I say", not a topic. Searching them
# ranks garbage and derails the turn (agenda + recall on small talk).
_RECALL_MUSH = re.compile(
    r"(?i)\b(?:"
    r"said\s+something|"
    r"i\s+don'?t\s+remember|"
    r"i\s+forget|"
    r"how\s+i\s+don'?t|"
    r"what\s+are\s+you\s+doing|"
    r"what(?:'s|\s+is)\s+on\s+your"
    r")\b"
)

_INBOUND_SMS_PRE = re.compile(
    r"(?i)\b("
    r"did\s+\w+\s+text|"
    r"has\s+\w+\s+texted|"
    r"what\s+did\s+(?:they|\w+)\s+reply|"
    r"what\s+did\s+(?:they|\w+)\s+text|"
    r"text(?:ed)?\s+(?:me\s+)?back|"
    r"any\s+(?:texts?|sms|replies)\s+from|"
    r"did\s+(?:anyone|somebody)\s+text"
    r")\b"
)
_INBOUND_SMS_EXACT = (
    re.compile(r"\bdid\s+\w+\s+text(?:\s+me)?\b", re.I),
    re.compile(r"\b(?:any|new)\s+(?:texts?|sms)\s+from\b", re.I),
    re.compile(
        r"\bwhat\s+did\s+(?:\w+|they|he|she)\s+"
        r"(?:text|reply|say\s+back)\b",
        re.I,
    ),
    re.compile(r"\b(?:text(?:ed)?|sms)\s+(?:me\s+)?back\b", re.I),
    re.compile(
        r"\b(?:did\s+(?:anyone|somebody)|anyone)\s+text(?:\s+me)?\b",
        re.I,
    ),
)

_INBOX_PRE = re.compile(
    r"(?i)\b("
    r"(?:any|new)\s+(?:emails?|e-?mails?|emiles?|emil|mail|messages?)|"
    r"(?:any\s+)?new\s+(?:emails?|emiles?|emil)|"
    r"check\s+(?:my\s+|your\s+|the\s+)?(?:inbox|in\s+box|email|e-?mail|emiles?|emil|mail)|"
    r"what(?:'s|\s+is)\s+in\s+(?:my\s+|your\s+)?(?:inbox|in\s+box|mail)|"
    r"unread\s+(?:mail|email|e-?mail)|"
    r"(?:did\s+(?:i|you)|have\s+(?:i|you))\s+(?:get|got|received|check)(?:\s+any)?\s+(?:new\s+)?(?:mail|email|emiles?|emil)|"
    r"(?:emails?|emiles?)\s+today|"
    r"(?:delete|trash|archive|remove)\s+(?:the\s+|that\s+|this\s+)?(?:e-?mail|mail|message)|"
    r"in\s+box"
    r")\b"
)
_INBOX_EXACT = (
    re.compile(
        r"(?:what(?:'s|\s+is)|anything|any(?:thing)?\s+new).{0,24}"
        r"(?:in\s+)?(?:my\s+|your\s+)?(?:inbox|in\s+box|email|emiles?|emil|mail)\b",
        re.I | re.S,
    ),
    re.compile(
        r"\b(?:check|look\s+(?:at|in)|open|read)\s+(?:my\s+|your\s+|the\s+)?"
        r"(?:inbox|in\s+box|email|mail|emiles?|emil)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:did\s+i\s+get|have\s+i\s+(?:got|gotten)|any)\s+"
        r"(?:an?\s+)?(?:email|mail|emile|emil|message)\s+from\b",
        re.I,
    ),
    re.compile(r"\b(?:emails?|mail|emiles?)\s+from\b", re.I),
    re.compile(
        r"\b(?:delete|trash|archive|remove)\s+(?:the\s+|that\s+|this\s+)?"
        r"(?:e-?mail|mail|message)\b",
        re.I,
    ),
    re.compile(r"\bin\s+box\b", re.I),
    re.compile(
        r"(?i)\b(?:do\s+i\s+have|any|have\s+i\s+got)\s+"
        r"(?:any\s+)?unread\s+(?:mail|email|e-?mail|messages?)\b"
    ),
)

_DEEP_DIVE = re.compile(
    r"(?i)\b("
    r"investigate|"
    r"deep\s*-?\s*dive|"
    r"deeply\s+research|"
    r"deep\s+research|"
    r"write\s+a\s+report|"
    r"research\s+report|"
    r"research\s+prompt|"
    r"evidence[- ]based|"
    r"hype\s+vs\.?\s+reality|"
    r"comparative\s+table|"
    r"multi\s*-?\s*source|"
    r"thorough\s+research|"
    r"in\s*-?\s*depth\s+(?:research|look|analysis|report)|"
    r"cite\s+sources|"
    r"survey\s+the\b"
    r")\b"
)
_DEEP_DIVE_EXACT = (
    re.compile(r"\b(?:investigate|deep\s*-?\s*dive)\b", re.I),
    re.compile(r"\b(?:deeply\s+research|deep\s+research)\b", re.I),
    re.compile(r"\b(?:write\s+a\s+report|research\s+report|research\s+prompt)\b", re.I),
    re.compile(r"\b(?:evidence[- ]based|hype\s+vs\.?\s+reality|comparative\s+table)\b", re.I),
    re.compile(r"\b(?:multi\s*-?\s*source|thorough\s+research)\b", re.I),
    re.compile(r"\bin\s*-?\s*depth\s+(?:research|look|analysis|report)\b", re.I),
    re.compile(r"\b(?:cite\s+sources|survey\s+the)\b", re.I),
)

# Battery / device specs say "temperature" without asking for a forecast.
_WEATHER_SPEC_VETO = re.compile(
    r"(?i)\b("
    r"operating\s+temperature|"
    r"temperature\s+(?:range|window|limit|limits|stability|coefficient)|"
    r"room[- ]temperature|"
    r"(?:high|low|elevated|ambient)[- ]temperature|"
    r"cell\s+temperature|"
    r"junction\s+temperature|"
    r"melting\s+temperature|"
    r"at\s+temperature|"
    r"thermal\s+noise|"
    r"kelvin"
    r")\b|"
    r"\b\d+(?:\.\d+)?\s*K\b"
)

_DEADLINE_PACK = re.compile(
    r"(?i)\b("
    r"deadlines?|"
    r"what(?:'s|\s+is)\s+due|"
    r"what(?:'s|\s+is)\s+coming\s+up|"
    r"pack\s+my\s+week|"
    r"upcoming\s+deadlines?|"
    r"what(?:'s|\s+is)\s+on\s+(?:my\s+)?plate|"
    r"due\s+this\s+(?:week|month)|"
    r"what\s+do\s+i\s+owe"
    r")\b"
)

_ATTENTION = re.compile(
    r"(?i)\b("
    r"what\s+needs\s+(?:my\s+)?attention|"
    r"what(?:'s|\s+is)\s+(?:urgent|due\s+soon)|"
    r"anything\s+(?:urgent|overdue)|"
    r"what\s+should\s+i\s+(?:focus\s+on|prioritize)"
    r")\b"
)

_GOALS = re.compile(
    r"(?i)\b("
    r"(?:what(?:'s|\s+are)|show(?:\s+me)?|list)\s+"
    r"(?:my\s+)?(?:goals?|commitments?)|"
    r"(?:am\s+i\s+committed\s+to|what\s+am\s+i\s+(?:working\s+toward|"
    r"committed\s+to))|"
    r"(?:add|set|create)\s+(?:a\s+)?(?:goal|commitment)|"
    r"commit\s+to|"
    r"(?:delete|remove|drop|pause|resume|complete|finish)\s+"
    r"(?:that\s+|the\s+|this\s+|my\s+|both\s+(?:of\s+)?(?:those\s+|the\s+)?)?"
    r"(?:goals?|commitments?)|"
    r"(?:mark|set)\s+(?:that\s+|the\s+|my\s+)?(?:goal|commitment)\s+"
    r"(?:as\s+)?(?:done|complete|completed)|"
    r"mark\s+(?:it|that)\s+(?:as\s+)?(?:done|complete|completed)"
    r")\b"
)

_AGENDA_MENTION = re.compile(
    r"(?i)\b(calendar|agenda|meeting|appoint(?:ment)?|schedule an event)\b"
)
_BRIEFING_MENTION = re.compile(r"(?i)\b(briefing|morning summary|what'?s going on today)\b")
_TASK_MENTION = re.compile(
    r"(?i)\b("
    r"todo|to-?do|task list|checklist|"
    r"(?:list|show|add|create|mark|delete|remove)\s+"
    r"(?:a\s+|my\s+|the\s+|that\s+)?tasks?"
    r")\b"
)
_DOC_MENTION = re.compile(r"(?i)\b(document extract)\b")
_DOCS_SEARCH = re.compile(
    r"(?i)\b("
    r"search\s+my\s+(?:pdfs?|documents?|docs|word\s+docs?|markdown)|"
    r"find\s+in\s+my\s+(?:pdfs?|documents?|docs)|"
    r"search\s+(?:the\s+)?(?:local\s+)?(?:pdfs?|documents?)\s+for"
    r")\b"
)
_NOTES_PRE = re.compile(
    r"(?i)\b("
    r"search\s+my\s+notes|"
    r"list\s+(?:my\s+)?notes|"
    r"(?:add|write|keep)\s+(?:a\s+)?(?:note|journal\s+entry)|"
    r"journal\s+this"
    r")\b"
)
_REMIND_PRE = re.compile(
    r"(?i)\b("
    r"remind\s+me\s+in|"
    r"set\s+(?:a\s+)?timer|"
    r"timer\s+for|"
    r"ping\s+me\s+in|"
    r"nudge\s+me\s+in"
    r")\b"
)
_AGENDA_FREE = re.compile(
    r"(?i)\b("
    r"when\s+am\s+i\s+free|"
    r"am\s+i\s+free|"
    r"find\s+(?:me\s+)?(?:time|an?\s+hour|a\s+slot)|"
    r"free\s+slots?|"
    r"what(?:'s|\s+is)\s+my\s+availability|"
    r"any\s+open\s+time|"
    r"when\s+am\s+i\s+busy|"
    r"what(?:'s|\s+is)\s+blocking"
    r")\b"
)
_TRANSCRIBE_PRE = re.compile(
    r"(?i)\b("
    r"transcribe\s+(?:this|the|that|my)|"
    r"what(?:'s|\s+is)\s+(?:said|spoken)\s+in|"
    r"(?:audio|recording)\s+to\s+text"
    r")\b"
)
_SQL_PRE = re.compile(
    r"(?i)\b("
    r"sql\s+query|"
    r"select\s+.+\s+from\s+(?:memory|messages|tasks|data)|"
    r"query\s+memory\.db"
    r")\b"
)
_PDF_ASSEMBLE = re.compile(
    r"(?i)\b("
    r"merge\s+(?:these\s+|the\s+|my\s+)?pdfs?|"
    r"split\s+(?:this\s+|the\s+|my\s+)?pdf|"
    r"rotate\s+(?:this\s+|the\s+|my\s+)?pdf"
    r")\b"
)
_PATCH_PRE = re.compile(
    r"(?i)\b("
    r"apply\s+(?:this\s+|the\s+)?(?:diff|patch|unified\s+diff)|"
    r"patch\s+(?:this\s+|the\s+)?file"
    r")\b"
)
# A document ask rarely says "pdf". "analyze the document I gave you" and "what
# does this document say" both used to match nothing, so the ask arrived with no
# expected tool at all. The noun has to be asked *about*, a bare "document" also
# appears in "document this decision", which is not a read. The \b keeps
# "documentation" out, since a word character follows there.
#
# Also matches file paths with document extensions (.pdf, .docx, .pptx) and
# "read/extract the content/text of file.docx" phrasing to catch reworded asks
# that avoid "extract the text" (SMS intent false positive).
DOC_ASK = re.compile(
    r"(?i)\b(?:analys?[ez]e?|analyz|summari[sz]e|read|extract|"
    r"what(?:'s|\s+is)\s+in|what\s+does|go\s+through)\s+"
    r"(?:(?:this|the|that|my|those|these)\s+)?(?:documents?|pdfs?)\b"
    r"|"
    r"\b(?:read|extract|get|pull|show(?:\s+me)?)\s+"
    r"(?:(?:the|its)\s+)?(?:content|text)?\s*"
    r"(?:of|from|in)?\s*(?:\S+\.(?:pdf|docx|pptx)\b)"
    r"|"
    r"\b(?:read|open|check|look\s+at|show(?:\s+me)?)\s+"
    r"(?:(?:the|this|that)\s+)?(?:file\s+)?\S+\.(?:pdf|docx|pptx)\b"
)
_INBOX_MENTION = re.compile(r"(?i)\b(inbox|in\s+box|email|e-?mail|gmail|mail|emiles?|emil)\b")

# "There is a table in this ask." Preflight nudges toward the analyze tool on it,
# plan_nudge builds a plan from it, and the exactness gate refuses invented row
# counts because of it, three questions about one fact, so the fact lives here.
#
# All three carried their own copy. The two in preflight and plan_nudge were
# byte-identical; claims' differed by re.S, which is the only reason a
# "summarize\nthis table" spanning a newline was a table to one gate and not to
# the others. DOTALL is kept: it is the reading that treats a wrapped sentence
# the same as a flat one.
_TABULAR = (
    # A path-like token with a table extension.
    re.compile(r"[^\s\"']+\.(?:csv|xlsx|xls|tsv|tab|json)\b", re.I),
    # The format named outright.
    re.compile(r"\b(?:csv|xlsx|xls|tsv|spreadsheet|dataframe|excel)\b", re.I),
    # An action on tabular data without naming a format.
    re.compile(
        r"\b(?:summarize|analyze|describe)\b.{0,48}\b(?:data|table|sheet)\b",
        re.I | re.S,
    ),
)


def mentions_tabular_data(text: str) -> bool:
    """True when the ask names a table, a spreadsheet, or a file that holds one."""
    raw = text or ""
    if not raw.strip():
        return False
    return any(p.search(raw) for p in _TABULAR)


# "The file is at C:\\...\\books.xlsx" names a spreadsheet but is not a request to
# read one, it is the user fixing a path Arelis got wrong. Answering it by
# analysing the file is how a correction turns into an unasked-for tool call.
#
# This lived, verbatim, in all three modules that ask about tables. It travels
# with the matcher because it is not a separate fact: it is the exception to that
# one, and a copy that fell behind would let the correction be read as an ask.
_PATH_CORRECTION = re.compile(
    r"(?i)\b("
    r"(?:file|path|document)\s+(?:is\s+)?(?:located\s+)?at|"
    r"here(?:'s|\s+is)\s+the\s+(?:file|path)|"
    r"use\s+this\s+(?:file|path)|"
    r"correct\s+path"
    r")\b"
)


def corrects_a_path(text: str) -> bool:
    """True when the ask is fixing a file location rather than asking about it."""
    raw = text or ""
    return bool(raw.strip()) and bool(_PATH_CORRECTION.search(raw))
