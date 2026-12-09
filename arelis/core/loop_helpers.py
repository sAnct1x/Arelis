"""Turn helpers that lived under AgentLoop. Re-exported from agent_loop."""

from __future__ import annotations

import json
import re
from typing import Any

from arelis.core.claims import (
    answer_looks_like_refusal,
    duration_days_claim_missing_kinds,
    exactness_after_unresolved_weather,
    send_claim_missing_kinds,
    unsupported_exactness_reply,
    unsupported_send_claim_reply,
)
from arelis.core.evidence import EvidenceLedger
from arelis.core.tool_subset import is_deep_dive_ask
from arelis.llm.router import ModelRole

_EVIDENCE_KINDS = frozenset(
    {
        "web",
        "weather",
        "recall",
        "inbox",
        "inbound_sms",
        "doc",
        "agenda",
        "git",
        "tasks",
        "analyze",
    }
)


_PROJECT_CONTEXT_SKILLS = frozenset({"workspace", "analyze", "docs", "document", "science"})
_PROJECT_CONTEXT_TOOLS = frozenset(
    {"workspace", "analyze", "git_info", "doc_extract", "plot", "document"}
)


def _wants_project_context(
    *,
    role: str,
    skill_ids: list[str] | tuple[str, ...] | set[str],
    expected_tools: set[str],
) -> bool:
    """True when the active-project system line is relevant this turn.

    Always injecting it on conversation follow-ups is how a missing last
    turn gets replaced by a guess about the interferometer root.
    """
    if (role or "").strip().lower() == "research":
        return True
    if _PROJECT_CONTEXT_SKILLS & set(skill_ids):
        return True
    return bool(expected_tools & _PROJECT_CONTEXT_TOOLS)


def disconnected_integration_reply(
    *,
    expected: set[str],
    available: set[str],
    want_sms: bool = False,
    want_mail: bool = False,
    want_calendar: bool = False,
) -> str | None:
    """Chat line when they asked for mail/SMS/calendar that is not connected.

    Returns None when those tools are registered, or when the turn also needs
    some other registered tool. Mixed work stays with the model.
    """
    integration = {"send_sms", "inbound_sms", "send_email", "inbox", "agenda"}
    if set(expected) - integration:
        return None
    if want_sms or expected & {"send_sms", "inbound_sms"}:
        needed = set()
        if want_sms or "send_sms" in expected:
            needed.add("send_sms")
        if "inbound_sms" in expected:
            needed.add("inbound_sms")
        if needed and not (needed & available):
            return "I can't text until the phone is paired. Open Settings → Notify and scan the QR."
    if want_mail or expected & {"send_email", "inbox"}:
        needed = set()
        if want_mail or "send_email" in expected:
            needed.add("send_email")
        if "inbox" in expected:
            needed.add("inbox")
        if needed and not (needed & available):
            return "I can't send or read mail until an account is in Settings → Mail."
    if want_calendar or "agenda" in expected:
        if "agenda" not in available:
            return "I can't use the calendar until Google is connected. That's in Settings."
    return None


def turn_expects_tool_round(
    *,
    skill_ids: list[str] | tuple[str, ...] | set[str],
    preflight_kinds: list[str] | tuple[str, ...] | set[str],
    research_mode: bool,
    expected_tools: set[str],
    exact_need: Any,
    wants_fresh_page: bool,
    active_plan: Any | None,
) -> bool:
    """Whether this turn should hold paint and hint 'call a tool first'.

    Separate from sending schemas. The unmatched web floor must be passed as
    empty ``skill_ids`` (see ``plan_ids`` in the loop) so "who is this" is
    not treated as a scrape.
    """
    kinds = getattr(exact_need, "kinds", ()) or ()
    return bool(
        skill_ids
        or preflight_kinds
        or research_mode
        or expected_tools
        or kinds
        or wants_fresh_page
        or active_plan is not None
    )


def should_offer_tools(
    *,
    chat_fast_path: bool,
    skill_ids: list[str] | tuple[str, ...] | set[str],
    preflight_kinds: list[str] | tuple[str, ...] | set[str],
    research_mode: bool,
    expected_tools: set[str],
    exact_need: Any,
    wants_fresh_page: bool,
    active_plan: Any | None,
) -> bool:
    """Whether this turn should send the model server tool schemas.

    When ``chat_fast_path`` is on, pure social chat skips schemas. That used
    to help TTFT. After the full-prefix seed it does the opposite: the
    greeting overwrites the cache, and the next tool-bearing turn prefills
    ~18k tokens again. Shipped default is off. Any skill, preflight, plan,
    research mode, expected tool, or exactness warrant still re-arms tools
    when the flag is on.
    """
    if not chat_fast_path:
        return True
    return turn_expects_tool_round(
        skill_ids=skill_ids,
        preflight_kinds=preflight_kinds,
        research_mode=research_mode,
        expected_tools=expected_tools,
        exact_need=exact_need,
        wants_fresh_page=wants_fresh_page,
        active_plan=active_plan,
    )


_NEWS_FRESH_MARKERS = (
    "news",
    "latest",
    "headline",
    "article",
    "wsj",
    "what happened",
    "current events",
    "breaking",
)
_TODAY_NEWS = re.compile(
    r"(?i)\b(?:"
    r"(?:news|headlines?|happened|breaking|article).{0,24}today"
    r"|today.{0,24}(?:news|headlines?|happened|breaking)"
    r"|today'?s\s+(?:news|headlines?)"
    r")\b"
)


def wants_fresh_page_ask(text: str) -> bool:
    """True for a current-events ask, not every sentence that says 'today'."""
    raw = text or ""
    low = raw.lower()
    if any(marker in low for marker in _NEWS_FRESH_MARKERS):
        return True
    return bool(_TODAY_NEWS.search(raw))


def decide_mid_turn_escalate(
    *,
    role: str,
    text: str,
    round_i: int,
    expected: set[str],
    tools_used: set[str],
    already_escalated: bool,
    escalate_after_rounds: int = 2,
    enabled: bool = True,
) -> ModelRole | None:
    """Pure escalate decision (Wave 2). Returns target role or None."""
    if already_escalated or not enabled:
        return None
    if role != "fast":
        return None
    from arelis.core.agent_loop import _OUTBOUND_LOCK

    if _OUTBOUND_LOCK.search(text or ""):
        return None
    after = max(1, int(escalate_after_rounds))
    if round_i <= after:
        return None
    # IMPORTANT: never call is_research_mode("research", …) here — that forces
    # True because the role arg is hardcoded, so every turn after round 2 used
    # to escalate to 14B and pin ~10GB VRAM (agenda/calendar sessions).
    multi = bool(expected) or is_deep_dive_ask(text)
    if not multi:
        return None
    if (
        expected
        & {
            "analyze",
            "weather",
            "send_sms",
            "send_email",
            "agenda",
            "image",
            "vision",
        }
        and "research_report" not in expected
    ):
        return None
    if expected and (tools_used & expected):
        return None
    if not expected and tools_used:
        return None
    # Research-shaped asks win over bare "write" in FILE_ESCALATE (e.g. "write
    # a report" must escalate to research, not stay on a file-shaped miss).
    if "research_report" in expected or is_deep_dive_ask(text):
        return "research"
    if expected & {"web_search", "scrape", "web_fetch", "research_report"}:
        return "research"
    return None


_MEMORY_SAVE_SKIPPED = "The value was not saved because the save was skipped."
_SEND_SKIPPED = "The message was not sent because the send was skipped."
# A call with no action is not a verb. "I did not image path.png because
# the image was skipped" names a file and reads like a log line.
_PLAIN_SKIPPED = "Okay, I skipped that since you said no."
_DECLINED_FALLBACK_PHRASE = "run that step"
_SCRIPT_RUN_KIND = "run_script_error"

# Phrase after "I didn't". {name} is the file's base name, never a long path.
# A blank action matches any call of that tool when the specific action is absent.
_DECLINED_ACTION_PHRASE: dict[tuple[str, str], str] = {
    ("ocr", "text"): "read the text in {name}",
    ("ocr", "screen"): "read the text on the screen",
    ("vision", ""): "look at {name}",
    ("workspace", "write"): "save {name}",
    ("document", ""): "make the document",
    ("send_sms", ""): "send that text",
    ("send_email", ""): "send that email",
    ("memory", ""): "save that",
}


def declined_memory_unverified(
    declined_tools: set[str] | None,
    ledger: EvidenceLedger,
) -> list[str]:
    """memory_write is unverified when the confirm card skipped the save.

    A successful remember or forget this turn is the warrant. Reply text
    is not consulted.
    """
    if not declined_tools or "memory" not in declined_tools:
        return []
    if ledger.has_ok("memory_write"):
        return []
    return ["memory_write"]


def memory_save_skipped_line(unverified: list[str]) -> str:
    """Fixed line appended when the save itself was skipped."""
    if "memory_write" in unverified:
        return _MEMORY_SAVE_SKIPPED
    return ""


def declined_run_unverified(
    declined_tools: set[str] | None,
    ledger: EvidenceLedger,
) -> list[str]:
    """run_script is unverified when the card skipped it or the call errored.

    A successful run_script result is the warrant. A python result is not.
    Reply text is not consulted.
    """
    if ledger.has_ok("run_script_ok"):
        return []
    declined = bool(declined_tools and "run_script" in declined_tools)
    errored = any(item.kind == "run_script_error" and not item.ok for item in ledger.items)
    if not declined and not errored:
        return []
    return ["run_script"]


def _run_script_target(
    declined_tools: set[str] | None,
    declined_calls: list[tuple[str, dict[str, Any]]] | None,
    ledger: EvidenceLedger,
) -> str:
    """Path from the skipped card, else from the failed result."""
    if declined_tools and "run_script" in declined_tools:
        for tool, args in reversed(declined_calls or []):
            if tool != "run_script":
                continue
            path = str((args or {}).get("path") or "").strip()
            if path:
                return path
    for item in reversed(ledger.items):
        if item.kind != "run_script_error" or item.ok:
            continue
        source = (item.source or "").strip()
        if source and source != "run_script":
            return source
    return "the script"


def run_script_not_run_line(
    unverified: list[str],
    declined_tools: set[str] | None,
    declined_calls: list[tuple[str, dict[str, Any]]] | None,
    ledger: EvidenceLedger,
) -> str:
    """Fixed line naming the script that did not actually run."""
    if "run_script" not in unverified:
        return ""
    target = _run_script_target(declined_tools, declined_calls, ledger)
    if declined_tools and "run_script" in declined_tools:
        return f"{target} was not run because the run was skipped."
    for item in reversed(ledger.items):
        if item.kind == "run_script_error" and not item.ok:
            span = (item.span or "").lower()
            if "no network" in span or ("network" in span and "blocked" in span):
                return (
                    f"{target} was blocked because the sandbox has no network access"
                    " without approval."
                )
            if "outside" in span and "blocked" in span:
                return (
                    f"{target} was blocked because writing outside the work folder"
                    " requires approval."
                )
    return f"{target} was not run because the run failed."


def _python_result(ledger: EvidenceLedger) -> str:
    """Last successful python cell value, capped at 200 characters."""
    span = ""
    for item in ledger.items:
        if item.ok and item.source == "python" and item.kind == "calc":
            span = (item.span or "").strip()
    if not span or span == "(empty)":
        return ""
    return span[:200]


def run_script_state_finish(
    unverified: list[str],
    declined_tools: set[str] | None,
    declined_calls: list[tuple[str, dict[str, Any]]] | None,
    ledger: EvidenceLedger,
) -> str | None:
    """Replace the model reply when the script did not actually run.

    Order is the ledger, then the not-run line, then a python result
    labeled as the cell. Reply text is not consulted. None means the
    model reply still ships, which is also the memory-declined path.
    """
    if "run_script" not in unverified:
        return None
    lines: list[str] = []
    for item in ledger.items:
        if not item.ok:
            continue
        if item.kind == "file_write":
            path = (item.source or "").strip()
            if path:
                lines.append(f"Wrote {path}.")
        elif item.kind == "memory_write" and item.source == "remember":
            fact = (item.span or "").strip()
            if fact and fact != "(empty)":
                lines.append(f"Saved: {fact}.")
    not_run = run_script_not_run_line(unverified, declined_tools, declined_calls, ledger)
    if not_run:
        lines.append(not_run)
    python_result = _python_result(ledger)
    if python_result:
        lines.append(f"Calculated with python (not the script): {python_result}")
    text = "\n".join(lines).strip()
    return text or None


def _iter_declined_calls(
    declined_tools: set[str] | None,
    declined_calls: list[tuple[str, dict[str, Any]]] | None,
) -> list[tuple[str, dict[str, Any]]]:
    """Every skipped call, or the declined tool names when args were not kept."""
    rows: list[tuple[str, dict[str, Any]]] = []
    for tool, args in declined_calls or []:
        rows.append((str(tool or ""), args if isinstance(args, dict) else {}))
    if rows:
        return rows
    if declined_tools:
        return [(name, {}) for name in sorted(declined_tools)]
    return []


def _declined_base_name(raw: str) -> str:
    """Short workspace name, or the file's base name when the path is long."""
    text = (raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    leaf = text.rsplit("/", 1)[-1] or text
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return leaf
    if text.count("/") >= 2:
        return leaf
    return text


def _declined_phrase(tool: str, args: dict[str, Any]) -> str | None:
    """Plain words for one skipped call, or None when the tool is unknown."""
    action = str(args.get("action") or "").strip().lower()
    if tool == "ocr" and not action:
        action = "text"
    template = _DECLINED_ACTION_PHRASE.get((tool, action))
    if template is None:
        template = _DECLINED_ACTION_PHRASE.get((tool, ""))
    if template is None:
        return None
    name = _declined_base_name(str(args.get("path") or ""))
    if "{name}" in template and not name:
        if tool == "ocr":
            name = "the image"
        else:
            return None
    return template.format(name=name)


def _join_declined_phrases(phrases: list[str]) -> str:
    """One clause for several skips. Do not tack on 'too'."""
    if len(phrases) == 1:
        return phrases[0]
    if len(phrases) == 2:
        return f"{phrases[0]} or {phrases[1]}"
    return f"{', '.join(phrases[:-1])}, or {phrases[-1]}"


def _run_script_wanted(
    declined_tools: set[str] | None,
    ledger: EvidenceLedger | None,
    requested_tools: set[str] | None,
) -> bool:
    """True when a script run is still owed.

    A successful run_script result is kind run_script_ok. That run already
    happened, so it is not owed, even if the turn still lists the tool or
    a later run_script_error is in the same ledger. A failed result with
    no run_script_ok is still owed. No run at all is still owed when the
    tool was declined or requested. Reply text is not consulted.
    """
    if ledger is not None and ledger.has_ok("run_script_ok"):
        return False
    if declined_tools and "run_script" in declined_tools:
        return True
    if requested_tools and "run_script" in requested_tools:
        return True
    if ledger is None:
        return False
    return any(item.kind == _SCRIPT_RUN_KIND for item in ledger.items)


def _turn_requested_tools(loop: Any, ctx: Any | None = None) -> set[str]:
    """Tool names this turn already owes, from plan steps and tool state.

    Expected tools, tools that ran, and the active plan's steps. Preflight
    kinds are included when they are themselves tool names. No scan of the
    reply.
    """
    names: set[str] = set()
    for source in (
        getattr(loop, "_expected_tools", None),
        getattr(loop, "tools_used", None),
    ):
        if source:
            names.update(str(name) for name in source)
    plan = getattr(loop, "_active_plan", None)
    if plan is None and ctx is not None:
        plan = getattr(ctx, "active_plan", None)
    steps = getattr(plan, "steps", None) or ()
    names.update(str(step) for step in steps)
    if ctx is not None:
        for kind in getattr(ctx, "preflight_kinds", None) or ():
            names.add(str(kind))
    return names


def declined_finish_reply(
    declined_tools: set[str] | None,
    declined_calls: list[tuple[str, dict[str, Any]]] | None,
    ledger: EvidenceLedger | None = None,
    requested_tools: set[str] | None = None,
) -> str:
    """Name the skipped call in plain words, not the calculator refusal.

    A mapped tool/action becomes a human phrase. ocr text is "read the
    text in" the file's base name. vision is "look at" that short name.
    A workspace write is "save" plus that short name. A document write
    is "make the document". Send, email, and a memory save have their
    own phrases. Any declined call with no phrase still uses the
    fallback so it is named in the joined line.
    Several skipped calls join with or, not too. The clause "so I could
    not run it" is added only for a workspace write when run_script is
    still owed: declined, requested, or left a failed run in the ledger.
    A run_script_ok warrant means the run already happened, so the
    clause stays off, including when a later run in the same turn failed.
    """
    calls = _iter_declined_calls(declined_tools, declined_calls)
    phrases: list[str] = []
    saw_write = False
    for tool, args in calls:
        action = str(args.get("action") or "").strip()
        if tool == "workspace" and action.lower() == "write":
            saw_write = True
        phrase = _declined_phrase(tool, args)
        if phrase is None:
            phrase = _DECLINED_FALLBACK_PHRASE
        if phrase not in phrases:
            phrases.append(phrase)
    if phrases:
        sentence = f"I didn't {_join_declined_phrases(phrases)} because you said no."
    else:
        sentence = _PLAIN_SKIPPED
    wanted = _run_script_wanted(declined_tools, ledger, requested_tools)
    if saw_write and wanted:
        if sentence.endswith("."):
            sentence = sentence[:-1]
        sentence = f"{sentence}, so I could not run it."
    return sentence


def _exactness_finish_refuse(
    content: str,
    *,
    exact_need: Any,
    ledger: EvidenceLedger,
    numeric_gate: bool,
    evidence_gate: bool,
    send_path: bool = False,
    declined_tools: set[str] | None = None,
    declined_calls: list[tuple[str, dict[str, Any]]] | None = None,
    requested_tools: set[str] | None = None,
    messages: list[dict[str, Any]] | None = None,
) -> str | None:
    """Return a refusal when finishing would ship an unsupported exact claim."""
    # Side-effect honesty runs before refusal escape so hedge-then-claim
    # ("I don't know, but I sent…") cannot ship a fake send.
    if evidence_gate:
        send_missing = send_claim_missing_kinds(
            content,
            has_send_sms=ledger.has_ok("send_sms"),
            has_send_email=ledger.has_ok("send_email"),
        )
        if send_missing:
            return unsupported_send_claim_reply()
    if numeric_gate:
        warrant = " ".join(w.span for w in ledger.items if w.ok and w.kind in {"calc", "units"})
        if duration_days_claim_missing_kinds(content, warrant_text=warrant):
            return unsupported_exactness_reply(["math"])
    if answer_looks_like_refusal(content):
        return None
    # Compose/send turns must not die on "no retrieved page warrant" (R4 / S10).
    if send_path:
        return None
    if any(item.kind == "weather_not_found" for item in ledger.items):
        exact_need = exactness_after_unresolved_weather(exact_need)
    kinds = tuple(exact_need.kinds or ())
    if not kinds:
        return None
    missing = ledger.missing_kinds(kinds)
    if not numeric_gate:
        missing = [
            k
            for k in missing
            if k not in {"math", "symbolic", "units", "plot", "catalog", "document"}
        ]
    if not evidence_gate:
        missing = [k for k in missing if k not in _EVIDENCE_KINDS]
    # Pixels on this user line are the vision reading. #407 already encoded
    # them and told the model not to call vision. Requiring the tool anyway
    # ships the canned "no vision reading" line over a no-tool answer.
    if missing and "vision" in missing:
        from arelis.attachments import last_user_has_pixels

        if last_user_has_pixels(messages):
            missing = [k for k in missing if k != "vision"]
    if not missing:
        return None
    if "math" in missing:
        calc_fail = next(
            (w for w in ledger.items if w.kind == "calc" and not w.ok),
            None,
        )
        if calc_fail is not None:
            return unsupported_exactness_reply(
                missing, calc_failed=True, calc_detail=calc_fail.span
            )
        if declined_tools:
            return declined_finish_reply(
                declined_tools,
                declined_calls,
                ledger=ledger,
                requested_tools=requested_tools,
            )
    if "symbolic" in missing:
        cas_fail = next(
            (w for w in ledger.items if w.kind == "cas" and not w.ok),
            None,
        )
        if cas_fail is not None:
            return unsupported_exactness_reply(missing, cas_failed=True, cas_detail=cas_fail.span)
    if "plot" in missing:
        plot_fail = next(
            (w for w in ledger.items if w.kind == "plot" and not w.ok),
            None,
        )
        if plot_fail is not None:
            return unsupported_exactness_reply(
                missing, plot_failed=True, plot_detail=plot_fail.span
            )
    if "catalog" in missing:
        catalog_fail = next(
            (w for w in ledger.items if w.kind == "catalog" and not w.ok),
            None,
        )
        if catalog_fail is not None:
            return unsupported_exactness_reply(
                missing, catalog_failed=True, catalog_detail=catalog_fail.span
            )
    if "document" in missing:
        document_fail = next(
            (w for w in ledger.items if w.kind == "document" and not w.ok),
            None,
        )
        if document_fail is not None:
            return unsupported_exactness_reply(
                missing, document_failed=True, document_detail=document_fail.span
            )
    if "analyze" in missing:
        analyze_fail = next(
            (
                w
                for w in ledger.items
                if not w.ok and w.kind in {"analyze", "doc", "doc_fail", "file_read"}
            ),
            None,
        )
        if analyze_fail is not None:
            return unsupported_exactness_reply(
                missing, analyze_failed=True, analyze_detail=analyze_fail.span
            )
    if "vision" in missing:
        vision_fail = next(
            (w for w in ledger.items if w.kind == "vision" and not w.ok),
            None,
        )
        if vision_fail is not None:
            return unsupported_exactness_reply(
                missing, vision_failed=True, vision_detail=vision_fail.span
            )
    # A failed lookup stays inside the invented-forecast check.
    # The reply ships only when it is that failed result's own sentence.
    if "weather" in missing:
        reply = (content or "").strip()
        own_sentences = {
            str(item.span or "").strip()
            for item in ledger.items
            if item.kind == "weather" and not item.ok and str(item.span or "").strip()
        }
        if reply and reply in own_sentences:
            missing = [kind for kind in missing if kind != "weather"]
    # Missing math or units is not a canned "needs a calculator result" or
    # "needs a units result" retract. Failed calc copy still returned above.
    missing = [k for k in missing if k not in {"math", "units"}]
    if not missing:
        return None
    return unsupported_exactness_reply(missing)


def _answer_has_quote_span(text: str) -> bool:
    """True when the answer includes a non-empty quoted span (ASCII or curly)."""
    return bool(re.search(r'"[^"\n]{3,}"|“[^”\n]{3,}”', text or ""))


_EMPTY_REPLY_NOTICE = (
    "I thought through it and never wrote the answer, an empty reply, not a "
    "crash or an unload. Say continue, or ask a smaller piece."
)

CHART_FAILED_REPLY = "The chart did not get drawn. I will not fake one in text."

# Same shape as the chart stop: one fixed sentence, then the tool's own text.
CODE_KEPT_FAILING_REPLY = "The code kept failing with the same error, so I stopped: {error}"


def code_kept_failing_reply(error: str) -> str:
    """Stop line for a repeated cell error. The exception text is copied."""
    return CODE_KEPT_FAILING_REPLY.format(error=(error or "").strip())


_CHART_TOOLS = frozenset({"plot", "python", "calculator"})

# Plot stays owed across later python calls. This many model rounds may
# follow the refusal. A python call that returns no data ends sooner.
_PYTHON_PLOT_EXTRA_ROUNDS = 2


def chart_failed_reply(
    ledger: EvidenceLedger | None,
    *,
    python_owes_plot: bool = False,
) -> str | None:
    """A short honest line when a chart was owed and never drawn.

    A failed plot is the usual case. ``python_owes_plot`` is the python tool
    result's next_tool field, already read by the caller. This function does
    not look at the refusal sentence or the user text.
    """
    if ledger is None or ledger.has_ok("plot"):
        return None
    failed = any(item.kind == "plot" and not item.ok for item in ledger.items)
    if failed or python_owes_plot:
        return CHART_FAILED_REPLY
    return None


def python_result_returned_data(ok: bool, data: Any) -> bool:
    """True when a python tool result carried a cell result.

    ``ok`` and a ``result`` field are the tool result. The output text is not read.
    """
    if not ok or not isinstance(data, dict):
        return False
    return "result" in data


def python_plot_round_pending(
    *,
    next_tool: str,
    ledger: EvidenceLedger | None,
    plot_available: bool,
    extra_rounds: int,
    python_returned_data: bool = True,
) -> bool:
    """True when a python result still owes a plot round.

    ``next_tool`` is the field copied off the python tool result. The marker
    stays until plot is tried. Plot already tried, plot not offered, both
    extra rounds spent, or a later python call that returned no data, means no.
    """
    if next_tool != "plot":
        return False
    if ledger is None or ledger.has_ok("plot"):
        return False
    if any(item.source == "plot" for item in ledger.items):
        return False
    if not plot_available:
        return False
    if not python_returned_data:
        return False
    return extra_rounds < _PYTHON_PLOT_EXTRA_ROUNDS


def python_plot_stop_line(
    *,
    next_tool: str,
    ledger: EvidenceLedger | None,
    plot_available: bool,
    extra_rounds: int,
    python_returned_data: bool = True,
    idle_round: bool = False,
) -> str | None:
    """Chart line when the python marker must end the turn.

    None means there is no marker, the chart was drawn, or another round is
    still allowed. An idle round ends even when a round is still allowed,
    because that round made no call.
    """
    if next_tool != "plot":
        return None
    if not idle_round and python_plot_round_pending(
        next_tool=next_tool,
        ledger=ledger,
        plot_available=plot_available,
        extra_rounds=extra_rounds,
        python_returned_data=python_returned_data,
    ):
        return None
    return chart_failed_reply(ledger, python_owes_plot=True)


def chart_only_failure(ledger: EvidenceLedger | None, loop: Any) -> str | None:
    """The chart line, when this turn only tried to draw and did not."""
    reply = chart_failed_reply(ledger)
    if reply is None:
        return None
    names = set(getattr(loop, "tools_used", ()) or ())
    for line in getattr(loop, "_trace", ()) or ():
        head = str(line).split(None, 1)[0].strip()
        if head:
            names.add(head)
    if not names or not names <= _CHART_TOOLS:
        return None
    return reply


def round_limit_notice(
    rounds: int,
    *,
    last_fail_tool: str = "",
    last_fail_error: str = "",
) -> str:
    """User-facing text when the turn burns its model/tool step budget."""
    n = max(1, int(rounds or 1))
    text = f"I hit the tool-step limit ({n}/{n}) before finishing. Try a narrower ask."
    tool = str(last_fail_tool or "").strip()
    if not tool:
        return text
    err = str(last_fail_error or "").strip()
    if err:
        return (
            f"I hit the tool-step limit ({n}/{n}) before finishing. "
            f"Last failing tool: {tool}: {err} Try a narrower ask."
        )
    return (
        f"I hit the tool-step limit ({n}/{n}) before finishing. "
        f"Last failing tool: {tool}. Try a narrower ask."
    )


_ROUND_LIMIT_NOTICE = round_limit_notice(8)

# Sent when a model announces a call in prose rather than making one. Observed
# from qwen2.5:7b: "Let's start by reading the file:" then a fenced JSON object,
# then "Once I've read it I'll summarize". Nothing runs, and the JSON is what
# the user ends up reading.
#
# The wording is load-bearing and was arrived at by measurement. An earlier
# version offered "or answer directly from what you already know", and the model
# took that option and invented a summary of a file it had never opened, which
# is a worse failure than the one being corrected. Another phrasing left it
# asking which repository the README belonged to. So the notice now quotes the
# exact call back, gives no alternative, and names invention as the thing not to
# do.
_MALFORMED_CALL_NOTICE = (
    "You printed a tool call as text, so nothing ran and you have no result to "
    "work from. The call you meant was `{tool}` with arguments {args}. Make that "
    "exact call through the tool interface now. Do not print JSON, do not restate "
    "the plan, and do not answer from memory: you have not seen that content yet, "
    "so any summary of it would be invented."
)

# What the model is told when the user declines a call. The wording matters more
# than it looks. "Not available" and "you lack permission" both get repeated
# as if the tool were missing. Say they said no, and that this call was skipped.
# Do not offer another tool or a new question. The model takes that offer and
# leaves the ask: a declined image card ended on a web-search question, and a
# declined send was still "declined" on the next remember.
_SKIP_NOTICE = (
    "The user said no to this specific {tool} call, so it was skipped and not done. "
    "This is not a permissions error."
)


def _format_transcript(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for message in messages:
        role = str(message.get("role") or "?")
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = str(content)
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _parse_summary_response(text: str) -> tuple[str, list[str]]:
    """Pull SUMMARY and FACTS out of the model reply.

    Tolerates missing labels and a bare paragraph: a failed parse must still
    yield something injectable rather than discarding the whole compression.
    Proposed facts are filtered hard: 7B compress passes otherwise dump the
    whole transcript into the History review queue.
    """
    cleaned = text.strip()
    if not cleaned:
        return "", []

    summary = ""
    facts: list[str] = []
    section: str | None = None
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("SUMMARY:"):
            section = "summary"
            summary = line.split(":", 1)[1].strip()
            continue
        if upper.startswith("FACTS:"):
            section = "facts"
            remainder = line.split(":", 1)[1].strip()
            if remainder:
                _append_fact(facts, remainder)
            continue
        if section == "summary":
            summary = f"{summary} {line}".strip() if summary else line
        elif section == "facts":
            _append_fact(facts, line.lstrip("- ").strip())
        elif section is None:
            # Model ignored the form and wrote a paragraph. Use it as the summary.
            summary = f"{summary} {line}".strip() if summary else line

    from arelis.core.agent_loop import _MAX_PROPOSED_FACTS, _MAX_SUMMARY_CHARS

    if len(summary) > _MAX_SUMMARY_CHARS:
        summary = summary[: _MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    return summary, facts[:_MAX_PROPOSED_FACTS]


def _append_fact(facts: list[str], raw: str) -> None:
    text = raw.strip().lstrip("- ").strip()
    if not text or text.upper() == "NONE":
        return
    if not _looks_like_durable_fact(text):
        return
    if text not in facts:
        facts.append(text)


_TRANSIENT_FACT_MARKERS = (
    "asked",
    "discussed",
    "talked about",
    "mentioned that",
    "wants me to",
    "wants you to",
    "this turn",
    "this chat",
    "this conversation",
    "just said",
    "is working on",
    "is trying to",
    "looking at",
    "opened ",
    "wrote ",
    "read ",
    "searched ",
    "tool ",
    "confirm",
    # Draft / send / exactness refuse crumbs (U8).
    "email draft",
    "draft email",
    "draft reply",
    "subject:",
    "send_email",
    "send_sms",
    "text my ",
    "sms to",
    "don't know",
    "do not know",
    "no retrieved",
    "without a warrant",
    "exactness",
    "i don't have",
    "refuse",
)


def _tool_fail_fingerprint(name: str, args: dict[str, Any] | None) -> str:
    """Stable key for identical tool+args failures within a turn (K2)."""
    try:
        payload = json.dumps(args or {}, sort_keys=True, default=str)
    except TypeError:
        payload = repr(args)
    return f"{name}|{payload}"


def _looks_like_durable_fact(text: str) -> bool:
    """Reject transcript crumbs that 7B models label as FACTS."""
    cleaned = " ".join(text.split())
    if len(cleaned) < 8 or len(cleaned) > 200:
        return False
    lower = cleaned.lower()
    if lower in {"none", "n/a", "na", "nothing", "no facts"}:
        return False
    if cleaned.endswith("?"):
        return False
    if lower.startswith(("user:", "assistant:", "system:", "tool:")):
        return False
    if any(marker in lower for marker in _TRANSIENT_FACT_MARKERS):
        return False
    # Prefer statements about the person / standing projects, not chat meta.
    durable_hints = (
        "user ",
        "prefers",
        "prefer ",
        "works ",
        "is a ",
        "lives ",
        "studies",
        "climbs",
        "builds ",
        "owns ",
        "uses ",
        "always ",
        "never ",
        "allergic",
        "timezone",
        "located",
    )
    # Require a durable cue. Chatty compress models otherwise invent a fact
    # for every turn; History is a review queue, not a transcript dump.
    return any(hint in lower for hint in durable_hints)


def _append_sources(answer: str, sources: list[tuple[str, str]]) -> str:
    """Guarantee a Sources list whenever the web was actually used.

    The persona and tool policy both promise citations, but a prompt cannot
    enforce one. These entries come from tool results, so the list can only ever
    contain pages that really loaded at their post-redirect URL. If the model
    already wrote its own Sources section, leave it alone. Only http(s) URLs
    are kept so STATUS / notify copy can never appear as a citation (R6).
    """
    if not sources:
        return answer
    if "sources:" in answer.lower():
        return answer
    if answer_looks_like_refusal(answer):
        return answer
    clean: list[tuple[str, str]] = []
    for title, url in sources:
        u = (url or "").strip()
        t = (title or "").strip()
        if t.lower().startswith("inbound notify") or u.lower().startswith("inbound notify"):
            continue
        if not (u.startswith("http://") or u.startswith("https://")):
            continue
        clean.append((t, u))
    if not clean:
        return answer
    lines = ["", "**Sources:**"]
    for i, (title, url) in enumerate(clean, start=1):
        lines.append(f"{i}. {title} ({url})" if title else f"{i}. {url}")
    return answer + "\n" + "\n".join(lines)
