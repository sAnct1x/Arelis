"""Force notices, local-store arg injection, and unsupported/lie reply guards for claims."""

from __future__ import annotations

import re
from typing import Any

_CALC_FORCE_NOTICE = (
    "Exactness: this question needs a precise numeric answer. "
    "Call calculator for one expression, or python for a short script "
    "(assignments, trig, kinematics). Do not invent the number from memory."
)

_CAS_FORCE_NOTICE = (
    "Exactness: this question needs a closed form from the CAS. "
    "Call the cas tool now (integrate, diff, simplify, solve, or dsolve). "
    "Do not recite an integral or ODE solution from memory."
)

_UNITS_FORCE_NOTICE = (
    "Exactness: this question needs a unit conversion or a published constant. "
    "Call the units tool now (action=convert or action=constant). "
    "Do not recite CODATA or convert by vibe."
)

_PLOT_FORCE_NOTICE = (
    "Exactness: this question needs a chart file from the plot tool. "
    "Call plot now (line, scatter, or residuals) with xs/ys numbers "
    "and out='name.png', or a CSV via path= plus x/y column names. "
    "path= is the table, not the picture. If you need numbers first, "
    "call python, then plot. Do not draw an ASCII chart or invent a trend. "
    "Allow still applies."
)

_DOCUMENT_FORCE_NOTICE = (
    "Exactness: this question asks for a file they can open. "
    "Call document now with format (pdf, docx, xlsx, csv, md, or txt), "
    "a title, and the full body. Do not paste the document into chat. "
    "Do not call doc_extract. Allow still applies."
)

_DIAGNOSTICS_FORCE_NOTICE = (
    "Exactness: this question asks you to run your own tests. "
    "Call diagnostics now. Do not invent pass/fail counts from memory."
)

_EVIDENCE_FORCE_NOTICE = (
    "Exactness: you are about to assert a contingent fact without a warrant "
    "from this turn's tools. Call the required tool now "
    "(weather, web_search+scrape, recall, inbox, inbound_sms, "
    "doc_extract, agenda, git_info, tasks, goals, analyze, vision, "
    "cas, units, plot, catalog, or document), "
    "or say you do not know. "
    "Do not guess."
)


_CATALOG_FORCE_NOTICE = (
    "Exactness: this question named a science catalog. "
    "Call catalog now (arxiv, horizons, apod, or ads). "
    "Do not invent a bibcode, an abstract, or an ephemeris. "
    "Do not scrape NASA or arXiv JavaScript."
)


def math_force_notice() -> str:
    return _CALC_FORCE_NOTICE


def cas_force_notice() -> str:
    return _CAS_FORCE_NOTICE


def units_force_notice() -> str:
    return _UNITS_FORCE_NOTICE


def plot_force_notice() -> str:
    return _PLOT_FORCE_NOTICE


def document_force_notice() -> str:
    return _DOCUMENT_FORCE_NOTICE


def diagnostics_force_notice() -> str:
    return _DIAGNOSTICS_FORCE_NOTICE


def catalog_force_notice() -> str:
    return _CATALOG_FORCE_NOTICE


def evidence_force_notice() -> str:
    return _EVIDENCE_FORCE_NOTICE


def weather_force_notice() -> str:
    """One-shot nudge when a weather ask never called weather."""
    return (
        "This turn asks about the weather/forecast/temperature. "
        "Call weather now. Pass place as they said it, or omit place for "
        "where they are. Do not web_search or scrape a forecast site. "
        "Do not invent a forecast."
    )


_TITLED = re.compile(r"(?i)(?:titled|called|named)\s+[\"']?(.+?)[\"']?\s*$")
_STORE_ID = re.compile(r"#(?P<id>\d+)")


def _last_store_id(text: str, *, kind: str) -> str:
    """Best id from this utterance (`#6` / `id 6`). kind is unused hint."""
    del kind
    match = _STORE_ID.search(text or "")
    if match:
        return match.group("id")
    bare = re.search(r"(?i)\bid\s*[#=]?\s*(\d+)\b", text or "")
    if bare:
        return bare.group(1)
    return ""


def last_store_ids_from_context(
    history: list[Any] | None = None,
    receipts: list[Any] | None = None,
) -> list[str]:
    """Goal/task ids from recent receipts or `#N` lines in chat."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        val = str(raw or "").strip()
        if val.startswith("id="):
            val = val[3:]
        if val.isdigit() and val not in seen:
            seen.add(val)
            found.append(val)

    for rec in reversed(receipts or []):
        if not isinstance(rec, dict):
            continue
        action = str(rec.get("action") or "")
        tool = str(rec.get("tool") or "")
        if tool not in {"goals", "tasks"} and not action.startswith(("goals.", "tasks.")):
            continue
        for item in rec.get("ids") or []:
            _add(str(item))
        if rec.get("id") is not None:
            _add(str(rec.get("id")))
        if found:
            return found
    for item in reversed(history or []):
        content = getattr(item, "content", None)
        if content is None and isinstance(item, dict):
            content = item.get("content")
        blob = str(content or "")
        hits = _STORE_ID.findall(blob)
        if hits:
            for hit in hits:
                _add(hit)
            if found:
                return found
    return found


def local_store_inject_args(
    tool: str,
    text: str,
    *,
    receipts: list[Any] | None = None,
    history: list[Any] | None = None,
) -> dict[str, str]:
    """Deterministic tasks/goals args when the 7B never called the tool."""
    raw = (text or "").strip()
    titled = ""
    match = _TITLED.search(raw)
    if match:
        titled = match.group(1).strip().rstrip(".! ")
    if tool == "tasks":
        if re.search(r"(?i)\b(?:add|create)\s+(?:a\s+)?(?:task|to-?do)\b", raw):
            return {"action": "add", "title": titled or "untitled"}
        if re.search(r"(?i)\b(?:delete|remove)\b", raw):
            nid = (
                _last_store_id(raw, kind="task")
                or (last_store_ids_from_context(history, receipts) or [""])[0]
            )
            if nid:
                return {"action": "remove", "id": nid}
        return {"action": "list"}
    if tool == "goals":
        if re.search(r"(?i)\b(?:add|set|create)\s+(?:a\s+)?(?:goal|commitment)\b", raw):
            return {"action": "add", "title": titled or "untitled"}
        if re.search(r"(?i)\b(?:delete|remove|drop)\b", raw):
            nid = (
                _last_store_id(raw, kind="goal")
                or (last_store_ids_from_context(history, receipts) or [""])[0]
            )
            if nid:
                return {"action": "remove", "id": nid}
        return {"action": "list"}
    if tool == "memory":
        if re.search(r"(?i)\bforget\b", raw):
            fact = re.sub(r"(?i)^.*?\bforget\s+(?:that\s+)?", "", raw).strip().rstrip(".!")
            return {"action": "forget", "fact": fact or raw}
        fact = re.sub(r"(?i)^.*?\bremember\s+(?:that\s+)?", "", raw).strip().rstrip(".!")
        return {"action": "remember", "fact": fact or raw}
    if tool == "contacts":
        who = contact_who_from_text(raw)
        return {"action": "get", "who": who or "wife"}
    return {"action": "list"}


def lock_memory_forget_args(args: dict[str, Any], text: str) -> dict[str, Any]:
    """Overwrite forget fact= from the user utterance. Ignore leftover key/value."""
    out = dict(args)
    locked = local_store_inject_args("memory", text)
    fact = str(locked.get("fact") or "").strip()
    if fact:
        out["action"] = "forget"
        out["fact"] = fact
        out.pop("key", None)
        out.pop("value", None)
    return out


# The possessive is optional and so is its apostrophe. Dictation does not type
# one, so "what is my wifes phone number" has to resolve the same as
# "my wife's" — before this the trailing s defeated the word boundary and the
# alias came back empty, which reads as "I don't know who your wife is".
_CONTACT_WHO = re.compile(
    r"(?i)\b(?:who\s+is\s+my\s+|my\s+)"
    r"(?P<who>wife|husband|mom|mother|dad|father|brother|sister|"
    r"daughter|son)(?:['\u2019]?s)?\b"
)


def contact_who_from_text(text: str) -> str:
    """Alias to look up from 'who is my wife' / 'my daughter' phrasing."""
    match = _CONTACT_WHO.search(text or "")
    if match:
        return (match.group("who") or "").strip().lower()
    return ""


_REFUSAL_MARKERS: tuple[str, ...] = (
    "i don't know",
    "i do not know",
    "cannot compute",
    "can't compute",
    "unable to calculate",
    "no evidence",
    "could not find",
    "don't have that",
    "do not have that",
    "not indexed",
    "search failed",
    "page failed",
    "was not sent",
    "not sent",
    "haven't sent",
    "have not sent",
)

# "I don't know X, but here's an invented claim…" is not a refusal.
_HEDGE_THEN_CLAIM = re.compile(
    r"(?:i don't know|i do not know|could not find|no evidence).{0,100}?\b(?:but|however)\b",
    re.I | re.S,
)


def answer_looks_like_refusal(text: str) -> bool:
    """True when the model already admitted it cannot answer (lead-biased)."""
    lowered = (text or "").strip().lower()
    if not lowered:
        return False
    if _HEDGE_THEN_CLAIM.search(lowered):
        return False
    head = lowered[:200]
    if not any(m in head for m in _REFUSAL_MARKERS):
        return False
    # Long answers that keep asserting after a short hedge are not refusals.
    if len(lowered) > 280 and re.search(r"\d", lowered[100:]):
        return False
    return True


# After a successful file read, models sometimes "ack" instead of answering
# ("Got it! I'll keep that in mind…"). That is not a summary.
_ACK_ONLY_MARKERS = (
    "keep that in mind",
    "i'll remember that",
    "i will remember that",
    "feel free to ask",
    "what can i help you with",
    "got it!",
    "noted —",
    "noted.",
)
_ACK_CONTENT_HINTS = (
    "readme",
    "summary",
    "according",
    "the file",
    "it says",
    "it describes",
    "in short",
    "this project",
)


def answer_looks_like_ack_only(text: str) -> bool:
    """True for short acknowledgment replies that dodge the asked question."""
    lowered = (text or "").strip().lower()
    if not lowered or len(lowered) > 320:
        return False
    if not any(m in lowered for m in _ACK_ONLY_MARKERS):
        return False
    return not any(h in lowered for h in _ACK_CONTENT_HINTS)


def file_answer_force_notice() -> str:
    """One-shot nudge after a file tool when the model only acknowledged."""
    return (
        "You already have file contents from a tool result. Answer the user's "
        "request from that tool result now in plain prose. Quote the function "
        "names, gates, and paths that appear in the file. Do not invent "
        "architecture that is not in the tool result. Do not call "
        "memory.remember unless they explicitly asked you to store a durable "
        "fact. Do not reply with only an acknowledgment."
    )


def unsupported_exactness_reply(
    missing: list[str],
    *,
    calc_failed: bool = False,
    calc_detail: str = "",
    cas_failed: bool = False,
    cas_detail: str = "",
    units_failed: bool = False,
    units_detail: str = "",
    plot_failed: bool = False,
    plot_detail: str = "",
    catalog_failed: bool = False,
    catalog_detail: str = "",
    document_failed: bool = False,
    document_detail: str = "",
    analyze_failed: bool = False,
    analyze_detail: str = "",
    vision_failed: bool = False,
    vision_detail: str = "",
) -> str:
    """Deterministic unknown when a force round still lacks warrants."""
    kinds = [k for k in missing if k]
    if "math" in kinds:
        if calc_failed:
            detail = (calc_detail or "").lower()
            if "division by zero" in detail:
                return (
                    "That's undefined — dividing by zero has no value. "
                    "The calculator reported division by zero."
                )
            return (
                "The calculator couldn't evaluate that. It only does "
                "arithmetic (and a few functions like sqrt, sin, log), "
                "not integrals or symbolic calculus."
            )
        return (
            "I don't know — this needs a calculator result and I don't have a "
            "reliable computed value for it."
        )
    if "symbolic" in kinds:
        if cas_failed:
            detail = (cas_detail or "").lower()
            if "closed form" in detail or "no closed" in detail or "unevaluated" in detail:
                return (
                    "The CAS did not produce a closed form this turn. "
                    "That is not a proof none exists, and I will not invent one."
                )
            if "timeout" in detail or "did not finish" in detail:
                return (
                    "The CAS did not finish. That is not a proof there is no "
                    "closed form, and I will not invent one."
                )
            return (
                "The CAS couldn't evaluate that. I will not recite a symbolic result from memory."
            )
        return (
            "I don't know — this needs a CAS result and I don't have a closed form from this turn."
        )
    if "units" in kinds:
        if units_failed:
            detail = (units_detail or "").lower()
            if "not a unit" in detail or "cmb" in detail:
                return (
                    "That is not a unit conversion — a frame change needs a "
                    "boost with published numbers, and I will not fake it."
                )
            return (
                "The units tool couldn't convert or look that up. I will not "
                "recite CODATA or invent a conversion."
            )
        return (
            "I don't know — this needs a units or constants result this turn, "
            "and I will not recite one from memory."
        )
    if "plot" in kinds:
        if plot_failed:
            return "The plot tool couldn't draw that. I will not fake a chart in text."
        return (
            "I don't know — this needs a plot file from this turn, and I "
            "will not draw one in ASCII."
        )
    if "document" in kinds:
        if document_failed:
            return "I couldn't write that file. I will not paste a fake document into chat."
        return (
            "I don't know — this needs a real file from this turn, and I "
            "will not pretend the chat is the document."
        )
    if "catalog" in kinds:
        if catalog_failed:
            return (
                "The catalog tool couldn't fetch that. I will not invent a paper or an ephemeris."
            )
        return (
            "I don't know — this needs an arXiv, Horizons, APOD, or ADS "
            "result this turn, and I will not invent one."
        )
    if "weather" in kinds:
        return "I don't know. I don't have a forecast for that, so I won't guess."
    if "web" in kinds:
        return (
            "I don't know — I don't have a retrieved page warrant for that "
            "claim, so I won't invent one."
        )
    if "recall" in kinds:
        return "I don't know — that isn't in what I can recall from our conversation right now."
    if "inbox" in kinds:
        return (
            "I don't know — I don't have an inbox reading for that, "
            "so I won't invent what mail arrived."
        )
    if "inbound_sms" in kinds:
        return (
            "I don't know — I don't have an inbound SMS reading for that, "
            "so I won't invent a reply."
        )
    if "doc" in kinds:
        return (
            "I don't know — I don't have a document extract for that PDF, "
            "so I won't invent a quote."
        )
    if "agenda" in kinds:
        return (
            "I don't know — I don't have a calendar reading for that, so I won't invent meetings."
        )
    if "git" in kinds:
        return (
            "I don't know — I don't have a git_info reading for that, "
            "so I won't invent branch or dirty state."
        )
    if "tasks" in kinds:
        return "I don't know — I don't have a tasks reading for that, so I won't invent to-dos."
    if "goals" in kinds:
        return (
            "I don't know — I don't have a goals reading for that, "
            "so I won't invent goals or commitments."
        )
    if "attention" in kinds:
        return (
            "I don't know — I haven't read your tasks, goals or calendar this "
            "turn, so I won't invent what is urgent."
        )
    if "analyze" in kinds:
        if analyze_failed:
            detail = (analyze_detail or "").lower()
            if "outside" in detail and "workspace" in detail:
                return (
                    "I couldn't read that file because it is outside the "
                    "workspace. Allow the path on the card, or add the folder "
                    "in Settings."
                )
            if (
                "not found" in detail
                or "filenotfound" in detail
                or "no such file" in detail
            ):
                return (
                    "I couldn't find that file. I will not invent row counts "
                    "or column stats."
                )
            return (
                "I couldn't read that table. I will not invent row counts "
                "or column stats."
            )
        return (
            "I don't know — I don't have an analyze reading for that table, "
            "so I won't invent row counts or column stats."
        )
    if "vision" in kinds:
        if vision_failed:
            detail = (vision_detail or "").lower()
            if "outside" in detail and "workspace" in detail:
                return (
                    "I couldn't read that image because it is outside the "
                    "workspace. Allow the path on the card, or add the folder "
                    "in Settings."
                )
            if (
                "not found" in detail
                or "filenotfound" in detail
                or "no such file" in detail
            ):
                return (
                    "I couldn't find that image. I will not invent what a "
                    "screenshot or photo shows."
                )
            return (
                "I couldn't look at that image. I will not invent what a "
                "screenshot or photo shows."
            )
        return (
            "I don't know — I don't have a vision reading for that image, "
            "so I won't invent what a screenshot or photo shows."
        )
    if "send_sms" in kinds or "send_email" in kinds:
        return unsupported_send_claim_reply()
    joined = ", ".join(kinds) if kinds else "evidence"
    return f"I don't know — I'm missing required {joined} and won't guess."


# The live miss was "is added to your calendar" after every create failed.
# Any "added" on that turn is the same lie. "add" without the -ed is not.
_CALENDAR_ADDED_CLAIM = re.compile(r"(?i)\badded\b")

_CALENDAR_ADD_LIE = "I could not add that, so it is not on your calendar."


# "on your Google calendar" / "added to Outlook" after a local save.
_CLOUD_SAVED_CLAIM = re.compile(
    r"(?i)\b(?:on|to|in)\s+(?:your\s+|the\s+|my\s+)?(?:google|outlook)\b"
)


def guard_local_calendar_destination(text: str, *, where: str) -> str:
    """A local save must not be described as Google or Outlook."""
    if (where or "").strip().lower() != "local":
        return text
    if not _CLOUD_SAVED_CLAIM.search(text or ""):
        return text
    return (
        "That is on your Arelis calendar. "
        "It was not saved to Google or Outlook."
    )


_IMAGE_READY_CLAIM = re.compile(r"(?i)\bimage ready:\s+\S+")
_IMAGE_READY_LIE = (
    "I have not made a picture this turn. Ask me again if you want one."
)


def guard_false_image_ready(text: str, *, produced: bool) -> str:
    """Drop an 'Image ready' path claim when no picture tool produced a file."""
    if produced:
        return text
    if not _IMAGE_READY_CLAIM.search(text or ""):
        return text
    return _IMAGE_READY_LIE


def guard_false_calendar_add(text: str, *, created: bool, failed: bool) -> str:
    """Replace a success claim when every calendar create this turn failed.

    A create that landed is allowed to say so. No create attempt is left
    alone. Only a turn that tried and missed is rewritten, so "is added"
    cannot follow a string of not-authorized failures.
    """
    if created or not failed:
        return text
    if not _CALENDAR_ADDED_CLAIM.search(text or ""):
        return text
    return _CALENDAR_ADD_LIE


def unsupported_send_claim_reply() -> str:
    """Deterministic rewrite when the answer claims send without a warrant."""
    return (
        "That message was not sent — I don't have a successful send confirmation "
        "this turn. If a confirm card is open, use Allow there; otherwise ask me "
        "to send again."
    )
