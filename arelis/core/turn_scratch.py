"""The state one model/tool round rebinds, as one object.

``run_round`` fills a ``RoundScratch`` from the ``TurnContext``, then
``apply_no_call_path`` and ``dispatch_calls`` coordinate on it while the
step table in ``no_call_finish`` reads and writes fields on it by name.

It exists because those fields are *rebound*, not just mutated: a nudge
that takes the tool schemas away assigns a new ``chat_tools`` list, and
a redirect assigns a narrowed ``available`` set. Plain locals meant every
coordinator had to unpack ~40 names on entry and copy them back in a
``finally`` so an early return or a raised ``_StoppedError`` still handed
them to the next stage. Writing through one object is that contract.

``slots=True`` is load-bearing rather than a size tweak. The scratch was a
``SimpleNamespace``, so a misspelled attribute assignment was a new attribute and a
silently dropped write, on this object it raises.

This is a separate module because ``turn_round`` imports ``turn_dispatch``,
so the shared type cannot live in either one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from arelis.core.claims import ExactnessNeed
from arelis.core.evidence import EvidenceLedger
from arelis.core.turn_context import TurnContext


@dataclass(slots=True, kw_only=True)
class RoundScratch:
    """One round's rebindable state. Mutable on purpose.

    ``role`` and ``model`` are deliberately absent. The SimpleNamespace
    carried both and no step ever read either: they were unpacked and
    copied back 39 lines later and that was their whole life. ``run_round``
    keeps them as locals, which is where they are actually used.
    """

    text: str
    agent_cfg: dict[str, Any]

    # The tool surface. ``tool_names`` is the same object as
    # ``ctx.tool_names`` — callers clear/update it in place — while
    # ``available`` / ``visible`` get replaced outright by a redirect.
    available_all: set[str]
    available: set[str]
    visible: set[str]
    tool_names: set[str]
    offer_tools: bool
    chat_tools: list[dict[str, Any]]

    # Warrants and the gates that read them.
    sources: list[tuple[str, str]]
    ledger: EvidenceLedger
    exact_need: ExactnessNeed
    numeric_gate: bool
    evidence_gate: bool
    research_dual: bool
    research_min_sources: int
    research_mode: bool

    # Per-turn budgets and duplicate-call keys.
    fail_counts: dict[str, int]
    skip_counts: dict[str, int]
    web_search_ok: set[str]
    page_ok: set[str]
    sms_sent: set[str]
    agenda_created: set[str]
    weather_ok_places: set[str]
    weather_days_retried: set[str]

    # Intent carried in from preflight.
    messages: list[dict[str, Any]]
    preflight_kinds: list[str]
    wants_fresh_page: bool
    active_room: Any
    sms_preinject: dict[str, Any] | None
    sms_draft: Any
    email_draft: Any
    agenda_draft: Any

    # What this round produced.
    content: str
    streamed: str
    calls: list[tuple[str, dict[str, Any]]]
    tool_calls: list[dict[str, Any]]
    round_ms: int
    # Set from the parser's from_text flag. Native tool_calls leave it
    # false. dispatch_calls retracts only when this is true.
    calls_from_text: bool = False
    # Same one-shot as sms_preinject. Defaulted so a scratch built by a
    # caller that lists fields by name still constructs; run_round passes it.
    weather_preinject: dict[str, Any] | None = None
    agenda_preinject: dict[str, Any] | None = None
    # Open or a today/tomorrow/list read returned ok this turn. Create,
    # delete, and close do not set it. Defaulted like the one-shots above.
    agenda_open_read_ok: bool = False
    # Same one-shot as the drafts above. A successful calculator call sets
    # calculator_ok. Units and the CAS do not.
    calculator_preinject: dict[str, Any] | None = None
    calculator_ok: bool = False
    # Same one-shot. A successful units call sets units_ok.
    units_preinject: dict[str, Any] | None = None
    units_ok: bool = False
    # Same one-shot as sms_preinject. Defaulted so a scratch built by a
    # caller that lists fields by name still constructs; run_round passes it.
    email_preinject: dict[str, Any] | None = None
    # Same one-shot. A successful browser call sets browser_ok. A sign-in
    # line that has not clicked yet does not: try_browser_signin still
    # needs a later round.
    browser_preinject: dict[str, Any] | None = None
    browser_ok: bool = False
    # Same one-shot. A successful tile call sets tile_ok. Calendar stays
    # on agenda when that tool is registered, so this stays unset.
    tile_preinject: dict[str, Any] | None = None
    tile_ok: bool = False
    # Same one-shot. A successful workspace read sets inspect_ok.
    # A write or an edit does not.
    workspace_preinject: dict[str, Any] | None = None
    inspect_ok: bool = False
    # Same one-shot. A successful run_script call sets run_script_ok.
    # A match with no named .py stays unset.
    run_script_preinject: dict[str, Any] | None = None
    run_script_ok: bool = False


FIELD_NAMES: tuple[str, ...] = tuple(RoundScratch.__dataclass_fields__)


def strip_tool_schemas(ctx: TurnContext, r: RoundScratch) -> None:
    """Stop another call without changing the schema list.

    Every caller is a "you already ran the tool, now write the chat line"
    nudge. tool_names is cleared so a repeat is rejected. The schema list
    stays, because taking it away changes the front of the next request.
    """
    r.offer_tools = False
    ctx.offer_tools = False
    ctx.plain_only = True
    ctx.tool_names.clear()
    r.tool_names = ctx.tool_names


# A tool the user asks for by verb rather than by name. "remember that result as my
# weekly distance" never says "memory".
_OWED_TOOL_VERBS: dict[str, re.Pattern[str]] = {
    "memory": re.compile(r"\bremember\s+(?:that|this|it|the|my)\b"),
}

# "remind me, what does a light year measure?" asks to be told a fact again.
# The word is the tool's name, but the ask is a question, not a timer.
_NOT_A_TOOL_MENTION: dict[str, re.Pattern[str]] = {
    "remind": re.compile(
        r"\bremind\s+me\b[\s,:;-]*(?:what|who|how|why|where|which|whether|if|of|about)\b"
    ),
    # "total units, Harvester count" counts sentinel units. Only that counting
    # sense is dropped: a number or count word before, or army words after.
    "units": re.compile(
        r"\b(?:\d+|total|how\s+many|number\s+of)\s+units\b"
        r"|\bunits\s+(?:are|were|remain|left|deployed|in\s+the\s+swarm)\b"
    ),
}

# A conversion ask keeps the word as a tool mention even beside a count.
_STILL_A_TOOL_MENTION: dict[str, re.Pattern[str]] = {
    "units": re.compile(r"\bconver(?:t|sion)|\bdo\s+units\b|\bunits\s*:"),
}


def staged_file_rows(rows: Any) -> tuple[tuple[str, str], ...]:
    """(kind, name) for files staged this turn. Ignores anything else."""
    if not rows:
        return ()
    out: list[tuple[str, str]] = []
    for item in rows:
        kind = ""
        name = ""
        if isinstance(item, tuple):
            if item:
                kind = str(item[0] or "").strip().lower()
            if len(item) > 1:
                name = str(item[1] or "").strip()
        elif isinstance(item, dict):
            kind = str(item.get("kind") or "").strip().lower()
            name = str(item.get("name") or "").strip()
            if not name:
                raw = str(item.get("path") or "").strip()
                name = raw.replace("\\", "/").rsplit("/", 1)[-1]
        else:
            continue
        if kind or name:
            out.append((kind, name))
    return tuple(out)


def text_the_user_typed(ctx: TurnContext) -> str:
    """The ask they typed, without attachment rules or continuation lines.

    Those lines are added to ``ctx.text`` so the model can see the staged
    path. They are not the user naming a tool. ``typed_text`` is that ask,
    kept beside the injected lines. None means nothing was injected and
    ``ctx.text`` is the ask.
    """
    typed = ctx.typed_text
    if typed is None:
        return ctx.text or ""
    return typed


def _strip_paths_for_tool_mentions(text: str) -> str:
    """Remove file paths and hyphenated filenames before whole-word tool matching."""
    cleaned = text or ""
    cleaned = re.sub(r"[A-Za-z]:[\\/][^\n\"'<>|]*?\.[A-Za-z][A-Za-z0-9]{0,7}\b", " ", cleaned)
    cleaned = re.sub(r"[A-Za-z]:[\\/][^\s\"'<>|]+", " ", cleaned)
    cleaned = re.sub(r"(?:^|(?<=\s))/(?:[^\s\"'<>|]+/)+[^\s\"'<>|]+", " ", cleaned)
    cleaned = re.sub(r"(?<![A-Za-z0-9_])[\w.-]+[/\\][\w./\\-]+", " ", cleaned)
    cleaned = re.sub(r"\b[\w-]+-[\w-]+\.[A-Za-z][A-Za-z0-9]{0,7}\b", " ", cleaned)
    return cleaned


def named_tools_owed(loop: Any, ctx: TurnContext) -> list[str]:
    """Tools the user named in the ask that have not run yet this turn.

    ``exact_need.kinds`` only knows the exactness tools (units, calculator,
    weather, ...). "convert with units, then calculator, then remember it" owes
    ``memory`` and ``document`` chains that no kind covers, so the first success
    stripped the tool array and the rest of the chain never ran. A tool is owed
    when its name is a whole word in the text they typed, it is on this turn's
    menu, and it has not succeeded. Attachment rules, continuation
    instructions, and staged filenames are not part of that text. A staged
    picture makes the word image mean that file, so the look owed is vision.
    ``max_rounds`` still bounds a model that will not call it.
    """
    text = text_the_user_typed(ctx).lower()
    cleaned = _strip_paths_for_tool_mentions(text)
    # "this image" beside a staged picture names that file. The image tool
    # generates a new one. The look at the file they staged is vision.
    picture = _staged_picture_mention(ctx, text)
    owed: list[str] = []
    for name in sorted(ctx.available_all):
        if name in loop.tools_used:
            continue
        if name == "python":
            if "run_script" in loop.tools_used:
                continue
            if "run_script" in ctx.available_all:
                from arelis.core.intent_catalog import RUN_SCRIPT

                if RUN_SCRIPT.matches(text_the_user_typed(ctx)):
                    continue
        if picture and name == "image":
            continue
        spoken = name.replace("_", " ")
        pattern = _OWED_TOOL_VERBS.get(name)
        not_tool = _NOT_A_TOOL_MENTION.get(name)
        kept = _STILL_A_TOOL_MENTION.get(name)
        if kept is not None and kept.search(cleaned):
            not_tool = None
        said = not_tool.sub(" ", cleaned) if not_tool is not None else cleaned
        if (
            re.search(rf"\b{re.escape(spoken)}\b", said)
            or ("_" in name and re.search(rf"\b{re.escape(name)}\b", said))
            or (pattern is not None and pattern.search(said))
        ):
            owed.append(name)
    if (
        picture
        and "vision" in ctx.available_all
        and "vision" not in loop.tools_used
        and "vision" not in owed
    ):
        owed.append("vision")
        owed.sort()
    return owed


def _staged_picture_mention(ctx: TurnContext, text: str) -> bool:
    """True when the word image refers to a picture staged this turn.

    The staged rows are the paperclip (or a typed path copied the same way).
    A negated "do not call image" is not a request to look.
    """
    staged = getattr(ctx, "staged_files", ()) or ()
    if not any(str(kind) == "image" for kind, _name in staged):
        return False
    if not re.search(r"\bimage\b", text or ""):
        return False
    return "image" not in negated_tool_mentions(text, ["image"])


_NEGATION_BEFORE_TOOL = re.compile(
    r"(?:"
    r"(?:\b(?:do\s+not|don't|dont|never|not)\s+(?:use|call)\b)"
    r"|(?:\bwithout(?:\s+using)?\b)"
    r"|(?:\bno\b)"
    r")"
    r"(?:\s+\w+){0,5}\s*$"
)


def _tool_mention_starts(text: str, name: str) -> list[int]:
    """Start offsets of whole-word tool mentions (same rules as named_tools_owed)."""
    spoken = name.replace("_", " ")
    starts: list[int] = []
    for m in re.finditer(rf"\b{re.escape(spoken)}\b", text):
        starts.append(m.start())
    if "_" in name:
        for m in re.finditer(rf"\b{re.escape(name)}\b", text):
            starts.append(m.start())
    pattern = _OWED_TOOL_VERBS.get(name)
    if pattern is not None:
        for m in pattern.finditer(text):
            starts.append(m.start())
    return sorted(set(starts))


def _mention_negated(text: str, start: int, *, window: int = 48) -> bool:
    prefix = text[max(0, start - window) : start]
    return _NEGATION_BEFORE_TOOL.search(prefix) is not None


def negated_tool_mentions(prompt: str, names: list[str]) -> set[str]:
    """Names whose every whole-word mention in ``prompt`` is preceded by negation.

    Conservative: if any mention of a name is positive (not in a short negation
    window), that name is not returned. Empty mentions are ignored.
    """
    text = (prompt or "").lower()
    out: set[str] = set()
    for name in names:
        starts = _tool_mention_starts(text, name)
        if not starts:
            continue
        if all(_mention_negated(text, s) for s in starts):
            out.add(name)
    return out


_READ_FILE_BACK = re.compile(
    r"(?i)(?:"
    r"\bread\b.{0,80}\b(?:back|contents)\b"
    r"|\bshow\s+me\s+(?:its|the)\s+contents\b"
    r"|\bread\s+\S+\.[A-Za-z0-9]{1,8}\b"
    r")"
)


def read_back_still_owed(text: str, trace: object) -> bool:
    """True when they asked to read a file and no workspace read has succeeded."""
    if not _READ_FILE_BACK.search(text or ""):
        return False
    rows = trace if isinstance(trace, (list, tuple)) else ()
    for line in rows:
        row = str(line).strip()
        if re.match(r"(?i)workspace\s+read\b", row) and "(failed)" not in row.lower():
            return False
    return True


def closing_tool_names(
    text: str,
    trace: object,
    *,
    have_document: bool,
    have_workspace: bool,
) -> set[str]:
    """Tools still offered when the turn is wrapping up.

    A document is the usual last step. A file they asked to read back is
    the other one, so a slow chain can still quote the file.
    """
    keep: set[str] = set()
    if have_document:
        keep.add("document")
    if have_workspace and read_back_still_owed(text, trace):
        keep.add("workspace")
    return keep


def closing_call_ok(name: str, args: object, text: str, trace: object) -> bool:
    """True for a wrap-up call that is a document, or the owed file read."""
    if name == "document":
        return True
    if name != "workspace" or not read_back_still_owed(text, trace):
        return False
    action = ""
    if isinstance(args, dict):
        action = str(args.get("action") or "").strip().lower()
    return action == "read"


def _mutation_step_still_owed(text: str, trace: object) -> bool:
    """True when a multi-step prompt still owes a file-edit, doc-save, note, or memory step."""
    raw = (text or "").strip()
    if not raw:
        return False
    used_tools: set[str] = set()
    used_ws_write = False
    for row in trace or ():
        name = ""
        action = ""
        if isinstance(row, dict):
            name = str(row.get("tool") or row.get("name") or "")
            args = row.get("args") or {}
            if isinstance(args, dict):
                action = str(args.get("action") or "").strip().lower()
        elif isinstance(row, (tuple, list)) and row:
            name = str(row[0] or "")
        if name:
            used_tools.add(name)
        if name == "workspace" and action in {
            "write",
            "edit",
            "patch",
            "replace",
            "append",
            "create",
        }:
            used_ws_write = True
    if (
        re.search(r"(?i)\b(?:edit|patch|modify|update|replace)\s+\S+\.\w+\b", raw)
        and "workspace" in used_tools
        and not used_ws_write
    ):
        return True
    if (
        re.search(
            r"(?i)\b(?:save|write|create|export)\b.{0,48}\b(?:markdown|pdf|docx|text\s+doc(?:ument)?|document|brief|summary\s+titled|report)\b",
            raw,
        )
        and "document" not in used_tools
    ):
        return True
    if re.search(r"(?i)\b(?:add|save|create)\s+(?:a\s+)?note\b", raw) and "notes" not in used_tools:
        return True
    if (
        re.search(r"(?i)\b(?:remember|store\s+in\s+memory|save\s+to\s+memory)\b", raw)
        and "memory" not in used_tools
    ):
        return True
    return False


def close_tools_after_progress(
    *,
    missing_kinds: set[str],
    owed: list[str],
    text: str,
    trace: object,
) -> bool:
    """True when a finished step may take the tool menu away.

    A script that already ran used to do that even when the person still
    asked to read the file back, and the next reply said the read was
    unavailable.
    """
    if missing_kinds or owed:
        return False
    if read_back_still_owed(text, trace):
        return False
    if _mutation_step_still_owed(text, trace):
        return False
    return True


def _same_step_alternative(text: str, pending: str, done: set[str]) -> bool:
    """True when `pending` is only an or-choice beside a tool that already ran.

    "solar or Earth" is one question. A later "then" keeps the next name owed.
    """
    raw = text or ""
    if re.search(r"(?i)\bthen\b", raw):
        return False
    low = raw.lower()
    spoken = pending.replace("_", " ")
    if not re.search(rf"\b{re.escape(spoken)}\b", low):
        return False
    for name in done:
        other = str(name).replace("_", " ")
        if other == spoken:
            continue
        pair = (
            rf"\b{re.escape(other)}\b.{{0,40}}\bor\b.{{0,40}}\b{re.escape(spoken)}\b"
            rf"|\b{re.escape(spoken)}\b.{{0,40}}\bor\b.{{0,40}}\b{re.escape(other)}\b"
        )
        if re.search(pair, low):
            return True
    return False


def uncovered_named_steps(loop: Any, ctx: TurnContext) -> list[str]:
    """Named tools still open, ignoring an or-choice the receipt already covered."""
    done = set(getattr(loop, "tools_used", ()) or ())
    typed = text_the_user_typed(ctx)
    return [
        name
        for name in named_tools_owed(loop, ctx)
        if not _same_step_alternative(typed, name, done)
    ]


def chain_unfinished(loop: Any, ctx: TurnContext) -> bool:
    """True when the ask still has a step this receipt does not cover.

    A second named tool, a missing exactness kind, or a file they asked to
    read back means the turn is not ready to stop on the last receipt.
    """
    if uncovered_named_steps(loop, ctx):
        return True
    need = getattr(ctx, "exact_need", None)
    ledger = getattr(ctx, "ledger", None)
    kinds = getattr(need, "kinds", ()) if need is not None else ()
    if ledger is not None and kinds and ledger.missing_kinds(tuple(kinds)):
        return True
    return read_back_still_owed(ctx.text, getattr(loop, "_trace", ()))


def named_tools_owed_runnable(
    loop: Any, ctx: TurnContext, fail_counts: dict[str, int]
) -> list[str]:
    """``named_tools_owed`` minus tools that already failed twice this turn.

    Same fingerprint rule as confirm/execute: after two identical failures the
    tool is not runnable again, so it must not block finishing the turn.
    """
    out: list[str] = []
    for name in named_tools_owed(loop, ctx):
        prefix = f"{name}|"
        if any(count >= 2 and fp.startswith(prefix) for fp, count in fail_counts.items()):
            continue
        out.append(name)
    return out
