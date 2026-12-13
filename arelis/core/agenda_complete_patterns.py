"""Regex patterns, draft dataclass, and utterance classifiers for agenda_complete."""

from __future__ import annotations

import re
from dataclasses import dataclass

from arelis.core.confirm_patterns import proceed_ask_pattern, send_confirm_pattern

_CREATE = re.compile(
    r"(?i)\b(?:"
    r"add\s+(?:to\s+)?(?:my\s+)?calendar|"
    r"add\s+(?:an?\s+)?(?:calendar\s+)?(?:event|meeting|appointment|reminder)|"
    r"create\s+(?:an?\s+)?(?:calendar\s+)?(?:event|meeting|appointment|reminder)|"
    r"schedule\s+(?:an?\s+)?(?:calendar\s+)?(?:event|meeting|appointment|reminder)|"
    r"put\s+(?:this\s+)?on\s+(?:my\s+)?calendar|"
    r"put\s+.+\s+on\s+(?:my\s+)?calendar|"
    r"add\s+.+\s+to\s+(?:my\s+)?calendar|"
    r"calendar\s+event\s+for|"
    r"set\s+(?:an?\s+)?(?:calendar\s+)?reminder|"
    # Whisper often hears "add an event for" as "at an event for".
    r"at\s+an?\s+event\s+for"
    r")\b"
)

_DELETE = re.compile(
    r"(?i)\b("
    r"(?:delete|remove|cancel|delight|delate)\s+"
    r"(?:that\s+|the\s+|this\s+|my\s+)?"
    r"(?:anniversary\s+)?"
    r"(?:[\w'+\-]+\s+){0,8}"
    r"(?:calendar\s+)?(?:event|meeting|appointment|reminder)s?|"
    r"delete\s+(?:two|three|\d+)\s+of\s+them|"
    r"delete\s+(?:the\s+)?(?:extra|duplicate)s?|"
    r"you created \d+ events"
    r")\b"
)
_GOOGLE_EVENT_ID = re.compile(r"\bgoogle:[A-Za-z0-9_\-.:]+")

_PUT_ON_CALENDAR = re.compile(
    r"(?i)\bput\s+"
    r"(?:['\"](?P<quoted>[^'\"]+)['\"]|(?P<plain>.+?))\s+"
    r"on\s+(?:my\s+)?calendar"
)
_ADD_TO_CALENDAR = re.compile(
    r"(?i)\badd\s+"
    r"(?:['\"](?P<quoted>[^'\"]+)['\"]|(?P<plain>.+?))\s+"
    r"to\s+(?:my\s+)?calendar"
)
# "called X" / "titled X" / "named X" / "about X"
# Stop at a period so "titled Foo. i want this event…" does not eat the rest.
_TITLE = re.compile(
    r"(?i)\b(?:called|titled|named|about)\s+"
    r"[\"']?(?P<title>[^\"'\n,.]{2,80})[\"']?"
)
_TITLE_WHEN = re.compile(
    r"(?i)\s+(?:(?:in\s+)?(?:a|one|two|three|four|\d+)\s+weeks?\s+from|"
    r"i\s+want\s+this\s+event)\b"
)
_WEEKDAY = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_DURATION = re.compile(
    r"(?i)\b(?:for|lasting|last(?:s|ing)?\s+for)\s+"
    r"(?:an?\s+|one\s+)?(?:1\s+)?hours?\b"
    r"|\bfor\s+1\s+hour\b"
)
_WORD_WEEKS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4}

# Reminder phrasing is the title when they did not use called/titled.
_REMINDER_TITLE = re.compile(
    r"(?i)\b(?:(?:to\s+be\s+(?:a\s+)?)?reminder\s+to|remind\s+me\s+to)\s+"
    r"(?P<title>[^.\n]{3,100})"
)

# Rough ISO, relative days, or "August 13th at 7am" / "on Aug 13 at 7:00 am"
_MONTH = (
    r"january|february|march|april|may|june|july|august|september|october|"
    r"november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
)
_WHEN = re.compile(
    r"(?i)\b(?:"
    r"(?P<iso>\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?)"
    r"|"
    r"(?:on\s+)?(?P<md>(?:"
    + _MONTH
    + r")\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?)"
    r"(?:\s+at\s+(?P<md_time>\d{1,2}(?::\d{2})?\s*(?:am|pm)?))?"
    r"|"
    r"(?P<rel>"
    r"(?:in\s+)?(?P<weeks>a|one|two|three|four|\d+)\s+weeks?\s+from\s+(?:today|now)"
    r"(?:\s+at\s+(?P<weeks_time>noon|midnight|\d{1,2}(?::\d{2})?\s*(?:am|pm)?))?"
    r"|"
    r"(?:today|tonight|tomorrow|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|next\s+\w+)"
    r"(?:\s+at\s+(?:noon|midnight|\d{1,2}(?::\d{2})?\s*(?:am|pm)?))?"
    r"|"
    r"at\s+(?:noon|midnight|\d{1,2}(?::\d{2})?\s*(?:am|pm))"
    r")"
    r")\b"
)

_MONTH_NUM = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

_PROVIDER = re.compile(r"(?i)\b(?:provider\s*=\s*|on\s+)(?P<p>google|outlook)\b")

# `_TITLE` runs to the first comma or period, and dictation supplies neither.
# So "called Dentist, tomorrow at 3pm" gave "Dentist" while the same sentence
# spoken gave "Dentist tomorrow at 3pm" — one event, named two ways depending
# on punctuation the user never said. These take the when-clause off the end.
#
# Split in two because a trailing day word is ambiguous and a trailing time is
# not. Nobody names an event "Dentist tomorrow", so today / tonight / tomorrow
# and a month-day always go. A weekday can genuinely be the name — "Taco
# Tuesday" — so it only goes when a clock follows it, and the clock is the
# thing that makes it a when rather than a name.
_MONTH_DAY_TAIL = r"(?:" + _MONTH + r")\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?"
_CLOCK_TAIL = (
    r"(?:noon|midnight|\d{1,2}(?::\d{2}\s*(?:am|pm)?|\s*(?:am|pm)))"
)
_TITLE_TAIL_TIME = re.compile(
    r"(?i)\s+(?:(?:on|for|this|next)\s+)?"
    r"(?:(?:today|tonight|tomorrow|"
    + _WEEKDAY
    + r"|"
    + _MONTH_DAY_TAIL
    + r"|\d{4}-\d{2}-\d{2})\s+)?"
    r"(?:at\s+)?" + _CLOCK_TAIL + r"\s*$"
)
_TITLE_TAIL_DAY = re.compile(
    r"(?i)\s+(?:(?:on|for)\s+)?"
    r"(?:today|tonight|tomorrow|" + _MONTH_DAY_TAIL + r"|\d{4}-\d{2}-\d{2})\s*$"
)
# Duration and provider are parsed out of the utterance separately, so leaving
# them on the title duplicates them: "Standup tomorrow at 9am for 1 hour".
_TITLE_TAIL_DURATION = re.compile(r"(?i)\s+(?:for|lasting)\s+(?:an?\s+|one\s+|1\s+)?hours?\s*$")
_TITLE_TAIL_PROVIDER = re.compile(r"(?i)\s+(?:on|in|to)\s+(?:google|outlook)(?:\s+calendar)?\s*$")
_TITLE_TAILS = (
    _TITLE_TAIL_PROVIDER,
    _TITLE_TAIL_DURATION,
    _TITLE_TAIL_TIME,
    _TITLE_TAIL_DAY,
)


def _strip_when_from_title(title: str) -> str:
    """Peel when-clauses off the end of a spoken title, never to nothing.

    A title that is *only* a when-clause is the user naming the event after
    the day ("add an event called Tomorrow"), and an empty summary is worse
    than a redundant one, it is the difference between a confirm card and a
    draft that cannot be created at all.
    """
    text = (title or "").strip()
    changed = True
    while changed and text:
        changed = False
        for pattern in _TITLE_TAILS:
            shorter = pattern.sub("", text).strip().rstrip(".,!;:")
            if shorter and shorter != text:
                text = shorter
                changed = True
    return text


_REL_AT = re.compile(
    r"(?i)^\s*(?P<day>today|tonight|tomorrow|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday|next\s+\w+)\s+at\s+(?P<time>.+?)\s*$"
)
_BARE_AT = re.compile(r"(?i)^\s*at\s+(?P<time>\d{1,2}(?::\d{2})?\s*(?:am|pm))\s*$")

_EXPLICIT_SMS_VERB = re.compile(
    r"(?i)^\s*(?:text|sms|txt|send\s+(?:a\s+)?(?:text|sms|message))\b"
)

_SPOKEN_HOURS = {
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
}


def normalize_calendar_speech(text: str) -> str:
    """Fold common calendar ASR splits ('to morrow', 'eleven a m')."""
    raw = (text or "").strip()
    if not raw:
        return raw
    raw = re.sub(r"(?i)\bto[\s-]+morrow\b", "tomorrow", raw)
    raw = re.sub(r"(?i)\bto[\s-]+night\b", "tonight", raw)
    raw = re.sub(r"(?i)\b([ap])(?:\s*\.?\s*|\s+)m\.?\b", r"\1m", raw)

    def _hour(match: re.Match[str]) -> str:
        word = (match.group("h") or "").lower()
        digit = match.group("d")
        ap = (match.group("ap") or "").lower()
        n = digit or _SPOKEN_HOURS.get(word) or word
        return f"{n}{ap}"

    return re.sub(
        r"(?i)\b(?:(?P<h>one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve)|(?P<d>\d{1,2}))\s+(?P<ap>am|pm)\b",
        _hour,
        raw,
    )


# "Proceed" belongs to this channel and not to the send channels: creating an
# event is the one of the three where the word is unambiguous.
_SEND_CONFIRM = send_confirm_pattern(
    r"please\s+(?:do|proceed|create)",
    r"proceed(?:\s+with\s+(?:creating|it))?",
    "创建",
    "建吧",
    "加到日历",
    affirmations=("please",),
)

_PROCEED_ASK = proceed_ask_pattern("(?:proceed|create)", "creating")


@dataclass(frozen=True)
class AgendaDraft:
    summary: str
    start: str
    end: str = ""
    provider: str = "local"
    description: str = ""
    source: str = "current"

    @property
    def complete(self) -> bool:
        return bool(self.summary.strip() and self.start.strip())


def looks_like_calendar_create(text: str) -> bool:
    """True when the utterance asks to add/create a calendar event (not SMS)."""
    raw = normalize_calendar_speech(text)
    if not raw:
        return False
    if _EXPLICIT_SMS_VERB.match(raw):
        return False
    if looks_like_calendar_delete(raw):
        return False
    return bool(_CREATE.search(raw))


def looks_like_calendar_delete(text: str) -> bool:
    """True when the utterance asks to delete/cancel a calendar event."""
    raw = normalize_calendar_speech(text)
    if not raw:
        return False
    return bool(_DELETE.search(raw)) or bool(_GOOGLE_EVENT_ID.search(raw))


_READ = re.compile(
    r"(?i)\b("
    r"what(?:'s|\s+is|\s+are)\s+on\s+(?:my\s+)?(?:calendar|agenda|schedule)|"
    r"(?:show|list|read|check|look\s+at)\s+(?:me\s+)?(?:my\s+)?"
    r"(?:calendar|agenda|events)|"
    r"(?:my\s+)?(?:calendar|agenda)\s+(?:for\s+)?"
    r"(?:today|tomorrow|this\s+week)|"
    r"meetings?\s+(?:today|tomorrow|this\s+week)|"
    r"calendar\s+today|"
    r"anything\s+on\s+(?:my\s+)?(?:calendar|agenda)|"
    r"(?:do\s+i\s+have|any)\s+(?:any\s+)?"
    r"(?:meetings?|events?|appointments?)\s+"
    r"(?:today|tomorrow|this\s+week|coming\s+up)|"
    r"upcoming\s+(?:events?|meetings?|appointments?)"
    r")\b"
)

_DUP_DELETE = re.compile(
    r"(?i)\b("
    r"delete\s+(?:two|three|\d+)\s+of\s+them|"
    r"delete\s+(?:the\s+)?(?:extra|duplicate)s?|"
    r"they\s+are\s+all\s+the\s+same|"
    r"you created \d+ events"
    r")\b"
)

_CREATED_LINE = re.compile(
    r"(?i)(?:Created|Already) on (?:google|outlook):\s*"
    r"(?P<title>.+?)\s+@"
)

_DELETE_TITLED = re.compile(
    r"(?i)\b(?:delete|delight|delate)\s+(?:the\s+)?(?P<title>.+?)\s+"
    r"(?:calendar\s+)?event\b"
)
# "delete that event" is a pronoun, not a title, and the difference is not
# cosmetic. The tool matches `summary` as a *substring* of every event's title
# and description, and this module sends keep=0 with it, so summary="that"
# resolves to every event with the word "that" anywhere in it and removes all
# of them. The ambiguity guard in `agenda._delete_resolved` only fires when
# `keep` is None, so it does not catch this either.
_DELETE_PRONOUN_TITLE = frozenset(
    {
        "a",
        "an",
        "it",
        "last",
        "my",
        "one",
        "that",
        "that last",
        "the",
        "the last",
        "the one",
        "this",
        "this one",
    }
)

# The day has to come off the utterance with the clock, not be assumed to be
# today. `agenda._delete_resolved` filters candidates on date *and* hour, so a
# dropped day is not a delete that fails — for anything recurring it is the
# wrong instance deleted, which is the one mistake on this path with no undo.
_DELETE_WHEN = re.compile(
    r"(?i)\b(?P<day>today|tonight|tomorrow|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday|next\s+\w+)\s+(?:at\s+)?"
    r"(?P<clock>\d{1,2}(?::\d{2})?\s*(?:am|pm))\b"
)

_CLOCK = re.compile(r"(?i)\b(?:the\s+)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)\b")

# Surface the Arelis calendar tile — not a list of events, not calendar.google.com.
_OPEN = re.compile(
    r"(?i)\b("
    r"(?:open|launch|pop\s+up)\s+"
    r"(?:(?:up|me|the|my|our)\s+)*"
    r"(?:google\s+)?"
    r"(?:calendar|agenda)"
    r"(?:\s+(?:tile|window|panel|app))?"
    r"|"
    r"(?:bring|pull)\s+up\s+"
    r"(?:(?:the|my|our)\s+)*"
    r"(?:google\s+)?"
    r"(?:calendar|agenda)"
    r"(?:\s+(?:tile|window|panel|app))?"
    r"|"
    r"(?:show|display)\s+"
    r"(?:me\s+)?"
    r"(?:(?:the|my|our)\s+)?"
    r"(?:google\s+)?"
    r"(?:calendar|agenda)"
    r"(?:\s+(?:tile|window|panel))?"
    r")\b"
)
_CALENDAR_WEBSITE = re.compile(
    r"(?i)("
    r"calendar\.google|"
    r"google\.com/calendar|"
    r"\bin\s+(?:the\s+|your\s+|my\s+)?browser\b|"
    r"\bin\s+(?:chrome|edge|firefox)\b|"
    r"\bwebsite\b|"
    r"\bweb\s*site\b"
    r")"
)
_OPEN_SCHEDULE_ASK = re.compile(
    r"(?i)\b("
    r"today|tomorrow|tonight|this\s+week|this\s+morning|this\s+afternoon|"
    r"what(?:'s|\s+is|\s+are)\s+on|"
    r"anything\s+on|"
    r"upcoming|"
    r"for\s+(?:today|tomorrow|this\s+week)|"
    r"events?|meetings?|appointments?"
    r")\b"
)
_CLOSE = re.compile(
    r"(?i)\b("
    r"(?:close|hide|dismiss|shut)\s+"
    r"(?:(?:the|my|our)\s+)*"
    r"(?:google\s+)?"
    r"(?:calendar|agenda)"
    r"(?:\s+(?:tile|window|panel|app))?"
    r"|"
    r"put\s+away\s+"
    r"(?:(?:the|my|our)\s+)*"
    r"(?:google\s+)?"
    r"(?:calendar|agenda)"
    r")\b"
)
_CLOSE_EVENT = re.compile(
    r"(?i)\b(?:close|hide|dismiss|shut)\s+"
    r"(?:(?:the|my|our)\s+)*"
    r"(?:google\s+)?"
    r"(?:calendar|agenda)\s+(?:event|meeting|appointment|reminder)\b"
)


def looks_like_calendar_open(text: str) -> bool:
    """True when they want the Arelis calendar tile shown, not a website."""
    raw = normalize_calendar_speech(text)
    if not raw:
        return False
    if looks_like_calendar_create(raw) or looks_like_calendar_delete(raw):
        return False
    if looks_like_calendar_close(raw):
        return False
    if _CALENDAR_WEBSITE.search(raw):
        return False
    if not _OPEN.search(raw):
        return False
    if _OPEN_SCHEDULE_ASK.search(raw):
        return False
    return True


def looks_like_calendar_close(text: str) -> bool:
    """True when they want the Arelis calendar tile hidden."""
    raw = normalize_calendar_speech(text)
    if not raw:
        return False
    if looks_like_calendar_create(raw):
        return False
    if _CLOSE_EVENT.search(raw):
        return False
    return bool(_CLOSE.search(raw))


def looks_like_calendar_read(text: str) -> bool:
    """True when they want events described, not created, deleted, or opened."""
    raw = normalize_calendar_speech(text)
    if not raw:
        return False
    if looks_like_calendar_create(raw) or looks_like_calendar_delete(raw):
        return False
    if looks_like_calendar_open(raw) or looks_like_calendar_close(raw):
        return False
    return bool(_READ.search(raw))


def agenda_read_action(text: str) -> str:
    """today / tomorrow / list (week) from the user's wording."""
    raw = (text or "").casefold()
    if re.search(r"\btomorrow\b", raw) and not re.search(r"\btoday\b", raw):
        return "tomorrow"
    if re.search(r"\b(?:today|tonight|this\s+morning|this\s+afternoon)\b", raw):
        return "today"
    return "list"


def looks_like_duplicate_delete(text: str) -> bool:
    return bool(_DUP_DELETE.search(text or ""))


def event_id_from_text(text: str) -> str:
    m = _GOOGLE_EVENT_ID.search(text or "")
    return m.group(0) if m else ""
