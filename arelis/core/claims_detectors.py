"""Exactness ask/claim detectors and ExactnessNeed resolution for claims."""

from __future__ import annotations

import re
from dataclasses import replace

from arelis.core.claims_patterns import (
    _AGENDA_PATTERNS,
    _ARITH_PAIR,
    _CAS_FORCE,
    _CLEAR_MATH_CUE,
    _CLOCK,
    _CMB_FRAME,
    _COMPACT_STAMP,
    _CONSTANT_CONCEPT,
    _CONSTANT_FORCE,
    _DATE_EVENT_ASK,
    _DEFINITIONAL_WEB,
    _DOC_PATTERNS,
    _DURATION_MATH_PATTERNS,
    _FILE_CONVERT,
    _FILE_TOKEN,
    _GIT_PATTERNS,
    _GOALS_PATTERNS,
    _ISO_DT,
    _MATH_PATTERNS,
    _NEWS_PATTERNS,
    _NOT_DIVISION_SLASH,
    _OUTLINE_ITEM,
    _PARITY_ASK,
    _PEDAGOGICAL_DERIVE,
    _PICTURE_SIZE,
    _PRICE_PATTERNS,
    _PROOF_ASK,
    _PROSE_YEAR,
    _QUANTITY_RANGE,
    _REPORT_FILE_ASK,
    _SEND_EMAIL_CLAIM,
    _SEND_SMS_CLAIM,
    _SEND_SUCCESS_CLAIM,
    _SPACED_TIMES,
    _SYMBOLIC_MATH,
    _TASKS_PATTERNS,
    _TEMP_SCALE,
    _UNIT_NAMES,
    _UNITS_FORCE,
    _VISION_PATTERNS,
    _YEAR_RANGE,
    ExactnessNeed,
    _operator_pair_cue,
)
from arelis.core.intent_catalog import (
    ATTENTION,
    DIAGNOSTICS,
    DOCUMENT,
    PLOT,
    SCIENCE_CATALOG,
    corrects_a_path,
    exactness_match,
    mentions_tabular_data,
)

_ANALYZE_COMPUTE_ASK = re.compile(
    r"(?i)\b(?:"
    r"analyze|analysis|sql|query|summarize|summary|describe|head|tail|"
    r"how\s+many|row\s+count|rows\s+in|total|sum|mean|average|avg|median|"
    r"std|standard\s+deviation|min|minimum|max|maximum|count|group\s+by|"
    r"aggregate|stats|statistics|correlat\w*|"
    r"find\s+(?:the\s+)?(?:top|bottom|highest|lowest|largest|smallest|total|mean|average|sum|max|min)"
    r")\b"
)


def detect_plot_ask(text: str) -> bool:
    """True when the ask wants a chart file, not a movie plot or a garden.

    The positives are the catalog's PLOT spec, so the gate refuses exactly the
    asks preflight told the model to use the plot tool for. The exclusions stay
    here: they are what this gate does not want, not what a plot ask is.
    """
    raw = text or ""
    if not raw.strip():
        return False
    if re.search(r"(?i)\b(plot\s+twist|movie\s+plot|plot\s+of\s+(?:land|the\s+film))\b", raw):
        return False
    return PLOT.matches(raw)


def detect_document_ask(text: str) -> bool:
    """True when they want a new file they can open, not a PDF read.

    Drift ran the other way here: the catalog also matched "write me a 3-page
    PDF report", which this gate did not, so that ask was nudged toward the
    document tool and then allowed to answer in chat instead.
    """
    raw = text or ""
    if not raw.strip():
        return False
    if detect_doc_ask(raw):
        return False
    return DOCUMENT.matches(raw)


_PAPER_QUERY = re.compile(
    r"(?i)(?:find me a paper|look up a paper|search arxiv|papers?)\s+"
    r"(?:on|about|for)\s+(.+)$"
)


def detect_catalog_ask(text: str) -> bool:
    """True when the ask named a science catalog, not a shopping catalog."""
    return SCIENCE_CATALOG.matches(text)


# "How do I run the tests?" wants the command, not a suite run. Python has no
# variable-length lookbehind, so this cannot live inside the catalog patterns,
# and adding an exclusion field to IntentSpec to serve one row is not worth it.
# It sits here rather than in the catalog on purpose: this function drives
# the force gate. A first-person future ("we are going to run the tests")
# is a session opener, not a request that she run the suite.
_DIAGNOSTICS_HOWTO = re.compile(
    r"(?i)\b(?:how\s+(?:do|can|would|should)\s+(?:i|you|we)|what\s+does)\b"
)
_DIAGNOSTICS_SPEAKER_FUTURE = re.compile(
    r"(?i)\b(?:we(?:['\u2019]re|\s+are)|i(?:['\u2019]m|\s+am))\s+"
    r"(?:going\s+to|gonna|about\s+to)\b"
)


def detect_diagnostics_ask(text: str) -> bool:
    """True when they want the suite run, not the command explained.

    Suite phrasing stays on the force gate so "run the tests" cannot invent
    a pass count. A how-to question and a first-person future opener do not.
    """
    raw = text or ""
    if _DIAGNOSTICS_HOWTO.search(raw) or _DIAGNOSTICS_SPEAKER_FUTURE.search(raw):
        return False
    return DIAGNOSTICS.matches(raw)


_HORIZONS_BODY = re.compile(
    r"(?i)\b(mercury|venus|earth|mars|jupiter|saturn|uranus|neptune|"
    r"pluto|moon|sun|ceres)\b"
)


def draft_catalog_args(text: str) -> dict[str, str]:
    """catalog action from the words — Horizons when they named it."""
    raw = " ".join((text or "").split()).strip()
    if re.search(r"(?i)\b(?:jpl\s+)?horizons\b|\bephemeris\b", raw):
        hit = _HORIZONS_BODY.search(raw)
        target = (hit.group(1) if hit else "Mars").title()
        if target == "Moon":
            target = "301"
        return {"action": "horizons", "target": target, "table": "vectors"}
    query = raw
    match = _PAPER_QUERY.search(raw)
    if match:
        query = match.group(1).strip(" ?.!")
    elif re.search(r"(?i)\barxiv\b", raw):
        query = re.sub(r"(?i)\b(?:search\s+)?arxiv(?:\s+for)?\b", " ", raw)
        query = " ".join(query.split()).strip(" ?.!") or raw
    return {"action": "arxiv", "query": query or raw}


def detect_cas_ask(text: str) -> bool:
    """True when a closed form needs the CAS, not the pocket calculator."""
    raw = text or ""
    if not raw.strip():
        return False
    return any(p.search(raw) for p in _CAS_FORCE)


def detect_units_ask(text: str) -> bool:
    """True for unit conversion or published-constant asks.

    File conversions, CMB-frame boosts, and teach-me constant talk are not Pint.
    """
    raw = text or ""
    if not raw.strip():
        return False
    if _CMB_FRAME.search(raw):
        return False
    if any(p.search(raw) for p in _CONSTANT_FORCE):
        if _CONSTANT_CONCEPT.search(raw):
            return any(p.search(raw) for p in _UNITS_FORCE)
        return True
    if _FILE_CONVERT.search(raw) and not re.search(rf"(?i)\b(?:{_UNIT_NAMES})\b", raw):
        return False
    return any(p.search(raw) for p in _UNITS_FORCE)


def detect_duration_math_ask(text: str) -> bool:
    """True for spoken year-length, years↔days, or age-in-planet-years asks."""
    raw = text or ""
    if not raw.strip():
        return False
    return any(p.search(raw) for p in _DURATION_MATH_PATTERNS)


def detect_math_ask(text: str) -> bool:
    lowered = (text or "").strip()
    if not lowered:
        return False
    if _PROOF_ASK.search(lowered):
        return False
    if _PARITY_ASK.search(lowered):
        return False
    if _SYMBOLIC_MATH.search(lowered):
        return False
    if detect_duration_math_ask(lowered):
        return True
    cleaned = _CLOCK.sub(" ", _ISO_DT.sub(" ", lowered))
    cleaned = _COMPACT_STAMP.sub(" ", cleaned)
    cleaned = _YEAR_RANGE.sub(" ", cleaned)
    cleaned = _QUANTITY_RANGE.sub(" ", cleaned)
    cleaned = _OUTLINE_ITEM.sub(" ", cleaned)
    cleaned = _FILE_TOKEN.sub(" ", cleaned)
    word_cue = _CLEAR_MATH_CUE.search(lowered) is not None
    pair_cue = _operator_pair_cue(lowered)
    # "what was 9/11" and "10/12/2025" lose the slash. "what is 3/4" keeps it,
    # because a digit/digit pair is the cue and the ask is not a date.
    if _DATE_EVENT_ASK.search(lowered) and not word_cue:
        cleaned = _NOT_DIVISION_SLASH.sub(" ", cleaned)
    elif not word_cue and not pair_cue:
        cleaned = _NOT_DIVISION_SLASH.sub(" ", cleaned)
    hits = [p for p in _MATH_PATTERNS if p.search(cleaned)]
    if not hits:
        return False
    if not word_cue and not pair_cue:
        without_years = _PROSE_YEAR.sub(" ", cleaned)
        if not any(p.search(without_years) for p in _MATH_PATTERNS):
            return False
    # When "N x N" is the only arithmetic shape present and the sentence is
    # plainly about the size of a picture, there is nothing to compute. Narrow on
    # purpose: "what is 17 x 19" still forces the calculator, because that has no
    # picture in it.
    if hits == [_SPACED_TIMES] and _PICTURE_SIZE.search(lowered):
        return False
    if hits == [_ARITH_PAIR] and (
        _YEAR_RANGE.search(lowered) or _QUANTITY_RANGE.search(lowered)
    ):
        return False
    return True


def detect_inbox_ask(text: str) -> bool:
    raw = text or ""
    if not raw.strip():
        return False
    # Definitional: "what is an inbox / what does inbox mean"
    if re.search(r"\bwhat\s+(?:is|does)\s+(?:an?\s+)?inbox\b", raw, re.I):
        return False
    from arelis.core.email_complete import looks_like_mailbox_mutate

    if looks_like_mailbox_mutate(raw):
        return True
    if exactness_match("inbox", raw):
        return True
    from arelis.core.intent_catalog import INBOX

    return INBOX.matches(raw)


def detect_inbound_sms_ask(text: str) -> bool:
    raw = text or ""
    if not raw.strip():
        return False
    if re.search(r"\bwhat\s+(?:is|does)\s+(?:an?\s+)?(?:text|sms)\b", raw, re.I):
        return False
    return exactness_match("inbound_sms", raw)


def detect_doc_ask(text: str) -> bool:
    """True for narrow PDF/quote-from-document ask-shapes."""
    raw = text or ""
    if not raw.strip():
        return False
    # Require article so "what does foo.pdf say" is not treated as definitional.
    if re.search(r"\bwhat\s+(?:is|does)\s+(?:a|an)\s+(?:pdf|document)\b", raw, re.I):
        return False
    return any(p.search(raw) for p in _DOC_PATTERNS)


def detect_agenda_ask(text: str) -> bool:
    """True for calendar/agenda ask-shapes that need an agenda warrant."""
    raw = text or ""
    if not raw.strip():
        return False
    if re.search(r"\bwhat\s+(?:is|does)\s+(?:an?\s+)?(?:calendar|agenda)\b", raw, re.I):
        return False
    return any(p.search(raw) for p in _AGENDA_PATTERNS)


def detect_git_ask(text: str) -> bool:
    """True for git status/diff/log ask-shapes that need a git_info warrant."""
    raw = text or ""
    if not raw.strip():
        return False
    if re.search(r"\bwhat\s+(?:is|does)\s+(?:a\s+)?git\b", raw, re.I):
        return False
    return any(p.search(raw) for p in _GIT_PATTERNS)


def detect_tasks_ask(text: str) -> bool:
    """True for to-do/checklist ask-shapes that need a tasks warrant."""
    raw = text or ""
    if not raw.strip():
        return False
    if re.search(r"\bwhat\s+(?:is|does)\s+(?:an?\s+)?(?:task|to-?do)\b", raw, re.I):
        return False
    return any(p.search(raw) for p in _TASKS_PATTERNS)


def detect_goals_ask(text: str) -> bool:
    """True for goals/commitments ask-shapes that need a goals warrant."""
    raw = text or ""
    if not raw.strip():
        return False
    if re.search(
        r"\bwhat\s+(?:is|does)\s+(?:an?\s+)?(?:goal|commitment)\b",
        raw,
        re.I,
    ):
        return False
    # Bare git "commit" without "to" / goal language — not a goals ask.
    if re.search(r"\bgit\b", raw, re.I) and not re.search(
        r"\b(?:goal|commitment|commit\s+to)\b", raw, re.I
    ):
        return False
    return any(p.search(raw) for p in _GOALS_PATTERNS)


def detect_analyze_ask(text: str) -> bool:
    """True for local table/CSV ask-shapes that need an analyze warrant."""
    raw = text or ""
    if not raw.strip():
        return False
    if re.search(
        r"\bwhat\s+(?:is|does)\s+(?:an?\s+)?"
        r"(?:csv|spreadsheet|dataframe|excel|tsv)\b",
        raw,
        re.I,
    ):
        return False
    # Emailing an xlsx/csv is compose, not analyze.
    from arelis.core.email_complete import looks_like_compose_email

    if looks_like_compose_email(raw):
        return False
    if corrects_a_path(raw):
        return False
    # Project config / task manifests (.json) are not tabular analyze requests.
    if re.search(
        r"(?i)\b(?:run_task|arelis-tasks\.json|package\.json|tsconfig\.json)\b",
        raw,
    ):
        return False
    return mentions_tabular_data(raw)


def detect_attention_ask(text: str) -> bool:
    """True for urgency ask-shapes that need an attention warrant."""
    return ATTENTION.matches(text)


def detect_vision_ask(text: str) -> bool:
    """True for describe/see-this-image ask-shapes that need a vision warrant."""
    raw = text or ""
    if not raw.strip():
        return False
    # Definitional "what is a screenshot?" — not a see-this ask.
    if re.search(
        r"\bwhat\s+(?:is|does)\s+(?:an?\s+)?"
        r"(?:image|screenshot|photo|diagram|vl|vision)\b",
        raw,
        re.I,
    ):
        return False
    from arelis.core.image_refs import mentions_camera_look
    from arelis.core.look import classify_look

    if mentions_camera_look(raw) or classify_look(raw):
        return True
    return any(p.search(raw) for p in _VISION_PATTERNS)


def detect_send_success_claim(text: str) -> bool:
    """True when the answer asserts an outbound SMS/email already went out."""
    return bool(_SEND_SUCCESS_CLAIM.search(text or ""))


# Answer-side: a years-to-days figure (or "about N Earth days" next to a year
# length) must appear in a calculator/units warrant. The 4307 days on a 11.86
# year Kepler result was 11.8*365, never a tool value.
_YEAR_THEN_DAYS_CLAIM = re.compile(
    r"(?i)(\d+(?:\.\d+)?)\s*years?\b[^.]{0,64}?"
    r"(?:"
    r"\(\s*(?:≈|~|=|about|roughly|approx(?:imately)?)?\s*"
    r"([0-9][0-9,]{1,}(?:\.\d+)?)\s*(?:earth\s+)?days?\s*\)"
    r"|"
    r"(?:≈|~|=|about|roughly|approx(?:imately)?)\s*"
    r"([0-9][0-9,]{1,}(?:\.\d+)?)\s*earth\s+days?\b"
    r")",
)


def duration_days_claim_missing_kinds(text: str, *, warrant_text: str) -> list[str]:
    """Which exactness kinds a years→days assertion still needs."""
    claimed: list[float] = []
    for match in _YEAR_THEN_DAYS_CLAIM.finditer(text or ""):
        raw_days = match.group(2) or match.group(3)
        days = float(raw_days.replace(",", ""))
        if days >= 10:
            claimed.append(days)
    if not claimed:
        return []
    warrants = [
        float(tok.replace(",", ""))
        for tok in re.findall(r"\d[\d,]*(?:\.\d+)?", warrant_text or "")
    ]
    for days in claimed:
        if not any(_duration_days_backed(days, value) for value in warrants):
            return ["math"]
    return []


def _duration_days_backed(claimed: float, warrant: float) -> bool:
    if abs(claimed - warrant) <= 0.6:
        return True
    scale = abs(warrant)
    return scale >= 1.0 and abs(claimed - warrant) / scale <= 0.002


def send_claim_missing_kinds(text: str, *, has_send_sms: bool, has_send_email: bool) -> list[str]:
    """Which send_* warrants a send-success claim still needs."""
    if not detect_send_success_claim(text):
        return []
    raw = text or ""
    sms_shaped = bool(_SEND_SMS_CLAIM.search(raw))
    email_shaped = bool(_SEND_EMAIL_CLAIM.search(raw))
    missing: list[str] = []
    if sms_shaped and not email_shaped:
        if not has_send_sms:
            missing.append("send_sms")
        return missing
    if email_shaped and not sms_shaped:
        if not has_send_email:
            missing.append("send_email")
        return missing
    # Generic "message was sent" — either outbound warrant is enough.
    if not (has_send_sms or has_send_email):
        missing.append("send_sms")
    return missing


def detect_exactness_need(text: str, *, data_cell: bool | None = None) -> ExactnessNeed:
    """What warrants this user turn requires before a final answer is honest."""
    kinds: list[str] = []
    needs_calc = detect_math_ask(text)
    needs_cas = detect_cas_ask(text)
    needs_units = detect_units_ask(text)
    needs_plot = detect_plot_ask(text)
    needs_catalog = detect_catalog_ask(text)
    needs_document = detect_document_ask(text)
    needs_diagnostics = detect_diagnostics_ask(text)
    needs_vision = detect_vision_ask(text)
    # Image-describe turns often include dimensioned filenames (1965x1106.png).
    # Prefer the vision warrant; never force calculator on those asks.
    if needs_vision and needs_calc:
        needs_calc = False
    # A chart of y=x^2/2 matches "2/2" as arithmetic. The PNG is the answer;
    # forcing calculator after plot already wrote the file stalls the turn.
    if needs_plot:
        needs_calc = False
    if needs_cas:
        needs_calc = False
        needs_units = False
    if needs_calc and needs_units:
        # "17% of 240 in a table" is arithmetic, not Pint — unless they
        # clearly named a physical unit conversion. A conversion keeps
        # the units warrant; demanding a calculator then refuses a good
        # units result ("3 kilometers in miles" became "I don't know").
        if any(p.search(text or "") for p in _UNITS_FORCE):
            needs_calc = False
        else:
            needs_units = False
    if needs_calc:
        kinds.append("math")
    if needs_cas:
        kinds.append("symbolic")
    if needs_units:
        kinds.append("units")
    if needs_plot:
        kinds.append("plot")
    if needs_catalog:
        kinds.append("catalog")
    if needs_document:
        kinds.append("document")
    if needs_diagnostics:
        kinds.append("diagnostics")
    needs_web = (
        any(p.search(text or "") for p in _NEWS_PATTERNS)
        or any(p.search(text or "") for p in _PRICE_PATTERNS)
        or exactness_match("research", text)
    )
    if needs_web and _DEFINITIONAL_WEB.search(text or ""):
        needs_web = False
    needs_weather = exactness_match("weather", text)
    if needs_weather and _TEMP_SCALE.search(text or ""):
        if not re.search(r"(?i)\b(today|tomorrow|tonight|outside|forecast|weather)\b", text or ""):
            needs_weather = False
    # A room data file that says temperature is not a forecast.
    if needs_weather and data_cell:
        from arelis.core.intent_catalog import data_cell_enabled, data_file_ask

        if data_cell_enabled() and data_file_ask(text or ""):
            needs_weather = False
    # A forecast ask is not a page warrant.
    if needs_web and needs_weather:
        needs_web = False
    # Inbox / calendar / chores are not news. "summarize the latest messages"
    # must not pick up a page warrant and then refuse after inbox already ran.
    needs_inbox = detect_inbox_ask(text)
    needs_agenda = detect_agenda_ask(text)
    needs_tasks = detect_tasks_ask(text)
    if needs_web and (needs_inbox or needs_agenda or needs_tasks):
        needs_web = False
    if needs_web:
        kinds.append("web")
    if needs_weather:
        kinds.append("weather")
    needs_recall = exactness_match("recall", text)
    if needs_recall:
        kinds.append("recall")
    if needs_inbox:
        kinds.append("inbox")
    needs_inbound = detect_inbound_sms_ask(text)
    if needs_inbound:
        kinds.append("inbound_sms")
    needs_doc = detect_doc_ask(text)
    if needs_doc:
        kinds.append("doc")
    if needs_agenda:
        kinds.append("agenda")
    needs_git = detect_git_ask(text)
    if needs_git:
        kinds.append("git")
    if needs_tasks:
        kinds.append("tasks")
    needs_goals = detect_goals_ask(text)
    if needs_goals:
        kinds.append("goals")
    needs_attention = detect_attention_ask(text)
    if needs_attention:
        kinds.append("attention")
    needs_analyze = detect_analyze_ask(text)
    if (
        needs_analyze
        and (needs_plot or needs_document)
        and not _ANALYZE_COMPUTE_ASK.search(text or "")
    ):
        needs_analyze = False
    if needs_analyze:
        kinds.append("analyze")
    if needs_vision:
        kinds.append("vision")
    return ExactnessNeed(
        needs_calculator=needs_calc,
        needs_web_evidence=needs_web,
        needs_weather=needs_weather,
        needs_recall=needs_recall,
        needs_inbox=needs_inbox,
        needs_inbound_sms=needs_inbound,
        needs_doc=needs_doc,
        needs_agenda=needs_agenda,
        needs_git=needs_git,
        needs_tasks=needs_tasks,
        needs_goals=needs_goals,
        needs_attention=needs_attention,
        needs_analyze=needs_analyze,
        needs_vision=needs_vision,
        needs_cas=needs_cas,
        needs_units=needs_units,
        needs_plot=needs_plot,
        needs_catalog=needs_catalog,
        needs_document=needs_document,
        needs_diagnostics=needs_diagnostics,
        kinds=tuple(kinds),
    )


def exactness_after_unresolved_weather(need: ExactnessNeed) -> ExactnessNeed:
    """Drop the calculator warrant after a place lookup came back not_found.

    Callers pass this only when the tool record says the lookup missed.
    The reply text is not read. Digits in the place are what tripped math.
    """
    if not need.needs_calculator and "math" not in need.kinds:
        return need
    kinds = tuple(kind for kind in need.kinds if kind != "math")
    return replace(need, needs_calculator=False, kinds=kinds)


def apply_research_web_need(
    need: ExactnessNeed, *, research_mode: bool, text: str = ""
) -> ExactnessNeed:
    """A research role adds a page warrant.

    A forecast, a derivation, and arithmetic do not take one.
    """
    if not research_mode or need.needs_web_evidence:
        return need
    if need.needs_weather or need.needs_cas or need.needs_calculator:
        return need
    # Sticky research after a report must not stamp a page warrant on
    # inbox / calendar / tasks. Those have their own tools.
    if (
        need.needs_inbox
        or need.needs_agenda
        or need.needs_tasks
        or need.needs_inbound_sms
        or need.needs_goals
    ):
        return need
    raw = text or ""
    if _PEDAGOGICAL_DERIVE.search(raw) and not _REPORT_FILE_ASK.search(raw):
        return need
    # The research chip is not a warrant. "ready?" has nothing to retrieve.
    from arelis.core.route_hints import research_chip_needs_a_page

    if not research_chip_needs_a_page(raw):
        return need
    kinds = list(need.kinds)
    if "web" not in kinds:
        kinds.append("web")
    return replace(need, needs_web_evidence=True, kinds=tuple(kinds))
