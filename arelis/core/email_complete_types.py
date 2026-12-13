"""Patterns, EmailDraft dataclass, and address/attachment/compose helpers for email_complete."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arelis.contacts import Contact, load_contacts
from arelis.core.complete_protocol import remaining_labels
from arelis.core.confirm_patterns import proceed_ask_pattern, send_confirm_pattern
from arelis.core.contact_match import find_contact
from arelis.mail import valid_address
from arelis.workspace import is_unsafe_windows_path


def _orig_attr(name: str, default: Any) -> Any:
    """Resolve monkeypatched attributes from arelis.core.email_complete when loaded."""
    mod = sys.modules.get("arelis.core.email_complete")
    return getattr(mod, name, default) if mod is not None else default


# Verb + recipient only. Subject/body are split in parse_email_utterance so
# a bare "re" alternative cannot steal letters from "Dinner" / "Thursday".
_EMAIL_SEND = re.compile(
    r"(?i)\b(?:"
    r"e-?mail|send\s+(?:an?\s+)?(?:e-?mail|mail)|compose\s+(?:an?\s+)?(?:e-?mail|mail)"
    r")\s+"
    r"(?:to\s+)?"
    r"(?P<to>(?:my\s+)?(?:[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}|"
    r"[A-Za-z][A-Za-z0-9_.\-]{0,40}"
    r"(?:\s+(?!that\b|saying\b|about\b|subject\b|re\b|body\b)"
    r"[A-Za-z][A-Za-z0-9_.\-]{0,40}){0,3}))"
    r"(?P<rest>.*)$"
)

# "email a file to addr" / "email that image to addr" / "email the attached file to addr"
_EMAIL_FILE_TO = re.compile(
    r"(?i)\b(?:e-?mail|send)\s+(?:(?:an?\s+|the\s+|this\s+|that\s+)?"
    r"(?:attached\s+)?"
    r"(?:file|pdf|document|attachment|it|image|photo|picture|png)\s+)?"
    r"(?:to\s+)?(?P<to>[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})"
)

# Image/photo only, never use this to attach a random generated PNG to an
# "email this document / xlsx" turn.
_IMAGE_ATTACH_CUE = re.compile(
    r"(?i)\b(?:that|the|this|an?)\s+(?:image|photo|picture|png)\b|"
    r"\b(?:e-?mail|send)\s+(?:that|the|this)\s+(?:image|photo|picture)\b"
)

_MEDIA_ATTACH_CUE = re.compile(
    r"(?i)\b(?:that|the|this|an?)\s+(?:image|photo|picture|png|file|attachment|document)\b|"
    r"\b(?:attach|attached|attachment)\b|"
    r"\b(?:e-?mail|send)\s+it\s+to\b|"
    r"\b(?:e-?mail|send)\s+(?:the\s+)?(?:attached\s+)?(?:file|document)\b|"
    r"\b(?:file|pdf|document)\b"
)

_WITH_SUBJECT = re.compile(
    r"(?i)\b(?:with\s+)?subject\s*[:=]?\s*(?P<subject>.+)$"
)
# "with the subject Lunch", "subject: Lunch", "with subject \"Lunch\"".
# "titled" only counts when it leads the remainder, so "about the movie
# titled Inception" stays an about-clause.
_NAMED_SUBJECT_MARK = re.compile(
    r"(?i)(?:\bwith\s+(?:the\s+)?subject\b|\bsubject\s*[:=])"
)
_TITLED_SUBJECT_LEAD = re.compile(r"(?i)^\s*titled\b")
_QUOTED_SUBJECT_TAIL = re.compile(
    r"(?is)^[\"'“”‘’](?P<subject>[^\"'“”‘’]+)[\"'“”‘’]\s*(?P<body>.*)$"
)
_PLAIN_SUBJECT_BODY = re.compile(
    r"(?is)^(?P<subject>.+?)\s+(?:"
    r"and\s+(?:the\s+)?body\s*[:=]?\s*|"
    r"body\s*[:=]\s*|"
    r"and\s+(?:just\s+|please\s+)?tell(?:ing)?\s+(?:him|her|them)\s+|"
    r"(?:just\s+|please\s+)?tell(?:ing)?\s+(?:him|her|them)\s+|"
    r"and\s+say(?:ing)?\s*|"
    r"saying\s+|"
    r",\s*"
    r")(?P<body>.*)$"
)
_NAMED_BODY_LEAD = re.compile(
    r"(?is)^(?:"
    r"(?:and\s+)?(?:the\s+)?body\s*[:=]\s*|"
    r"(?:and\s+)?(?:just\s+|please\s+)?tell(?:ing)?\s+(?:him|her|them)\s+|"
    r"(?:and\s+)?say(?:ing)?\s+|"
    r"that\s+"
    r")"
)
# The curly quotes are the point, not a typo: Windows autocorrect and phone
# keyboards produce them, and a user who typed a smart quote must still get their
# subject parsed. RUF001 flags them as ambiguous, which is exactly why they are
# listed explicitly alongside the straight forms.
_QUOTED_SUBJECT_BODY = re.compile(
    r"(?i)\b(?:with\s+)?subject\s*[:=]?\s*[\"'“”‘’](?P<subject>[^\"'“”‘’]+)[\"'“”‘’]"
    r"(?:\s*,)?(?:\s+and)?\s+body\s*[:=]?\s*[\"'“”‘’](?P<body>[^\"'“”‘’]+)[\"'“”‘’]"
)

_FILE_PATH = re.compile(
    r"(?P<path>"
    r'"[^"\n]+\.[A-Za-z0-9]{1,8}"|'
    r"'[^'\n]+\.[A-Za-z0-9]{1,8}'|"
    r"[A-Za-z]:\\[^\s\"']+|"
    r"/(?:[^\s\"']+/)*[^\s\"']+\.[A-Za-z0-9]{1,8}|"
    r"data/drops/[^\s\"']+|"
    r"(?:[\w.\- ()\[\]]+/)*[\w.\- ()\[\]]+\."
    r"(?:xlsx|xls|csv|tsv|tab|pdf|png|jpe?g|webp|gif|docx?|txt|md|zip)\b"
    r")"
)

# "email this document to …" / "email the attached file to …"
_COMPOSE_EMAIL_SHAPE = re.compile(
    r"(?i)\b("
    r"e-?mailed|e-?mails?|"
    r"send\s+(?:an?\s+)?(?:e-?mail|mail)|compose\s+(?:an?\s+)?(?:e-?mail|mail)"
    r")\b"
)

_MAILBOX_MUTATE = re.compile(
    r"(?i)\b(?:delete|trash|archive|remove)\s+"
    r"(?:the\s+|that\s+|this\s+)?"
    r"(?:e-?mail|mail|message)\b"
)

_EMAIL_SEND_FOLLOWUP = re.compile(
    r"(?i)\b("
    r"you have my e-?mail|"
    r"(?:use|failed to use)\s+the correct tool|"
    r"(?:e-?mail|send)\s+(?:it|the\s+(?:pdf|file|document)|that)\s+to|"
    r"e-?mail the pdf|"
    r"send the pdf"
    r")\b"
)


def looks_like_mailbox_mutate(text: str) -> bool:
    """True for delete/trash/archive that email, inbox, not send_email."""
    return bool(_MAILBOX_MUTATE.search(text or ""))


_ABOUT_SUBJECT = re.compile(
    r"(?i)^\s+(?:about|subject|\bre)\s*:?\s*(?P<rest>.+)$"
)
_BODY_ONLY = re.compile(
    r"(?i)^\s*(?::|that|saying|,)\s*(?P<body>.+)$"
)

_SUBJECT_BODY_LINE = re.compile(
    r"(?i)^(?:subject\s*[:=]\s*(?P<subject>.+?)\s+)?"
    r"(?:body\s*[:=]\s*(?P<body>.+))$"
)

_SKIP_TO = frozenset(
    {
        "him",
        "her",
        "them",
        "someone",
        "back",
        "again",
        "later",
        "the",
        "that",
        "this",
        "it",
        "image",
        "photo",
        "picture",
        "file",
        "pdf",
        "document",
        "attachment",
    }
)

# "email it to me" / model to="it to me", pronoun, not a recipient name.
_IT_TO_PREFIX = re.compile(r"(?i)^it(?:\s+to)?\s+(?P<who>.+)$")


def strip_it_to_recipient(raw: str) -> str:
    """'it to me' / 'it to ada@x.com' → the real recipient."""
    text = (raw or "").strip()
    match = _IT_TO_PREFIX.match(text)
    if match:
        return (match.group("who") or "").strip()
    return text


_SELF_TO = frozenset({"me", "myself"})

_ASKED_FOR_FIELDS = re.compile(
    r"(?i)\b("
    r"what\s+(should|do)\s+(i|you)\s+(say|write|send)|"
    r"what('s| is)\s+the\s+(subject|body|message)|"
    r"what\s+should\s+(the\s+)?(subject|body)|"
    r"who\s+(should|do)\s+i\s+(email|send\s+(?:it\s+)?to)|"
    r"what\s+do\s+you\s+want\s+(it|me)\s+to\s+say|"
    r"tell\s+me\s+what\s+to\s+(say|write)|"
    r"need\s+(a|the)\s+(subject|body)"
    r")\b"
)

# The assistant having offered to send. This module had no such pattern for a
# year, because it had nothing to use one in: its Case C revived a draft on any
# confirmation regardless of whether anything had been offered. Same verbs as
# SMS, both of these are sends, and "shall I send it" reads the same whether
# the thing being sent has a subject line.
_PROCEED_ASK = proceed_ask_pattern("send", "sending", r"confirm(?:ation)?")

_EMAIL_VERB = re.compile(
    r"(?i)(?:^|[\n.!?]\s*)(?:please\s+)?("
    r"e-?mailed|e-?mails?|send\s+(?:an?\s+)?(?:e-?mail|mail)|"
    r"compose\s+(?:an?\s+)?(?:e-?mail|mail)"
    r")\b"
)

# Revive a prior complete draft when the user just confirms send (R4 / S10).
#
# This is where the copy-drift showed: the trailing allowance here was
# `(?:\s+please)?`, so "yes, please", which confirms a text and a calendar
# event, confirmed nothing, and the user had to say it twice. Sharing the
# skeleton is what stops that being invisible.
_SEND_CONFIRM = send_confirm_pattern(
    r"send\s+(?:the\s+)?(?:e-?mail|mail|it|that)",
    r"send\s+it\s+(?:now|please)",
    r"please\s+send(?:\s+it)?",
    "发邮件",
    "发送邮件",
    "发吧",
    affirmations=(r"ship\s+it",),
)


@dataclass(frozen=True)
class EmailDraft:
    to: str
    subject: str
    body: str
    resolved_to: str = ""
    source: str = "current"
    attach_path: str = ""
    attach_paths: tuple[str, ...] = ()
    wanted_suffixes: tuple[str, ...] = ()
    recipients: tuple[str, ...] = ()
    resolved_recipients: tuple[str, ...] = ()

    @property
    def all_attach_paths(self) -> tuple[str, ...]:
        if self.attach_paths:
            return self.attach_paths
        if self.attach_path.strip():
            return (self.attach_path,)
        return ()

    @property
    def all_tos(self) -> tuple[str, ...]:
        if self.resolved_recipients:
            return self.resolved_recipients
        if self.recipients:
            return self.recipients
        if self.tool_to:
            return (self.tool_to,)
        return (self.to,) if self.to.strip() else ()

    @property
    def unresolved_named_to(self) -> bool:
        """True when a named recipient has no contacts email / literal address."""
        names = self.recipients or ((self.to,) if self.to.strip() else ())
        if not names:
            return False
        resolved = self.resolved_recipients or (
            (self.resolved_to,) if self.resolved_to else ()
        )
        resolved_l = {r.lower() for r in resolved if r}
        for raw in names:
            text = raw.strip()
            if not text or text.lower() in _SELF_TO:
                continue
            if valid_address(repair_email_address(text)):
                continue
            if text.lower() in resolved_l or (
                self.resolved_to and text.lower() == self.to.strip().lower()
            ):
                continue
            return True
        return False

    @property
    def complete(self) -> bool:
        """Ready to force/send: body set, recipient resolvable (or self).

        Subject may be empty, fill/force defaults it so a missing subject alone
        does not skip the Allow card on the first ask. An attachment alone with
        a short body is also enough.
        """
        if self.wanted_suffixes:
            have = {Path(p).suffix.lower() for p in self.all_attach_paths}
            if any(suf not in have for suf in self.wanted_suffixes):
                return False
        if not self.body.strip() and not self.all_attach_paths:
            return False
        if self.unresolved_named_to:
            return False
        return True

    @property
    def tool_to(self) -> str:
        """Preferred `to` arg for send_email (address when known; empty = self)."""
        if self.resolved_recipients:
            return self.resolved_recipients[0]
        if self.resolved_to:
            return self.resolved_to
        raw = self.to.strip()
        if not raw or raw.lower() in _SELF_TO:
            return _orig_attr("_self_email", _self_email)()
        raw = repair_email_address(raw)
        if valid_address(raw):
            return raw
        # Unresolved names must not reach send_email as a fake address.
        return ""

    @property
    def tool_subject(self) -> str:
        if self.subject.strip():
            return self.subject.strip()
        paths = self.all_attach_paths
        if len(paths) == 1:
            return Path(paths[0]).name or "A message from Arelis"
        if paths:
            return "Documents from Arelis"
        return "A message from Arelis"

    @property
    def tool_body(self) -> str:
        if self.body.strip():
            return self.body.strip()
        paths = self.all_attach_paths
        if paths:
            names = ", ".join(Path(p).name for p in paths)
            label = "files" if len(paths) > 1 else "file"
            return f"Please see the attached {label} ({names})."
        return ""


def _clean_to(raw: str) -> str:
    return (raw or "").strip().rstrip(".,!;:")


_BARE_MAIL_TLD = {
    "gmail": "gmail.com",
    "yahoo": "yahoo.com",
    "hotmail": "hotmail.com",
    "outlook": "outlook.com",
    "icloud": "icloud.com",
    "aol": "aol.com",
}
_BARE_MAIL = re.compile(
    r"(?i)\b(?P<user>[A-Za-z0-9._%+\-]+)@(?P<prov>"
    + "|".join(_BARE_MAIL_TLD)
    + r")\b(?!\.)"
)


def repair_email_address(raw: str) -> str:
    """Turn you@gmail into you@gmail.com. Leave complete addresses alone."""
    text = _clean_to(raw)
    if valid_address(text):
        return text
    hit = _BARE_MAIL.search(text) or _BARE_MAIL.search(raw or "")
    if not hit:
        return text
    fixed = f"{hit.group('user')}@{_BARE_MAIL_TLD[hit.group('prov').lower()]}"
    return fixed if valid_address(fixed) else text


_ADDR_IN_TEXT = re.compile(
    r"(?i)\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b"
)
_COMPOSE_INSTRUCTION = re.compile(
    r"(?i)^\s*(?:,|and|&)?\s*(?:"
    r"be\s+creative|"
    r"make\s+it\s+(?:fun|funny|witty|creative|a\s+test)|"
    r"let\s+(?:them|him|her)\s+know\s+it'?s\s+a\s+test|"
    r"(?:this\s+is\s+)?(?:just\s+)?a\s+test(?:\s*[.!]?\s*)$|"
    r"keep\s+it\s+(?:short|brief|fun|creative)"
    r")\b"
)
_NOT_A_BODY = re.compile(r"(?i)^\s*(?:as\s+well|too|also)\s*[?]?\s*$")
_EMAIL_ALSO_ASK = re.compile(
    r"(?i)\b("
    r"did\s+you\s+(?:also\s+)?(?:e-?mail|send)|"
    r"(?:e-?mail|send).{0,80}\bas\s+well|"
    r"as\s+well\s*[?]?\s*$"
    r")\b"
)
_DEFAULT_TEST_BODY = "This is a test from Arelis. Please ignore."


def named_addresses_in_text(text: str) -> list[str]:
    """Every usable mailbox in free text, including bare @gmail / @yahoo."""
    raw = text or ""
    seen: set[str] = set()
    out: list[str] = []
    for match in _ADDR_IN_TEXT.finditer(raw):
        addr = _clean_to(match.group(1))
        if valid_address(addr) and addr.lower() not in seen:
            seen.add(addr.lower())
            out.append(addr)
    for match in _BARE_MAIL.finditer(raw):
        fixed = repair_email_address(match.group(0))
        if valid_address(fixed) and fixed.lower() not in seen:
            seen.add(fixed.lower())
            out.append(fixed)
    return out


def named_address_in_text(text: str) -> str:
    """First usable mailbox in free text, including bare @gmail / @yahoo."""
    addrs = named_addresses_in_text(text)
    return addrs[0] if addrs else ""


def looks_like_email_also_ask(text: str) -> bool:
    """True for 'did you email X as well?', not a new compose body."""
    return bool(_EMAIL_ALSO_ASK.search(text or ""))


def email_remaining(draft: EmailDraft | None, already_sent: set[str] | None) -> list[str]:
    """Addresses still owed on a multi-recipient draft."""
    if draft is None:
        return []
    return remaining_labels(draft.all_tos, already_sent)


def wanted_attach_suffixes(text: str) -> tuple[str, ...]:
    """File suffixes they asked to write and mail (markdown + PDF, etc.)."""
    raw = text or ""
    if not looks_like_compose_email(raw) and not re.search(
        r"(?i)\be-?mailed\b", raw
    ):
        return ()
    found: list[str] = []
    if re.search(r"(?i)\bmarkdown\b|\.md\b", raw):
        found.append(".md")
    if re.search(r"(?i)\bpdf\b|\.pdf\b", raw):
        found.append(".pdf")
    return tuple(found)


def split_attach_args(raw: str) -> list[str]:
    """Split attach= 'a.md, b.pdf' / 'a.md and b.pdf' into paths."""
    text = (raw or "").strip()
    if not text:
        return []
    return [
        part.strip().strip('"').strip("'")
        for part in re.split(r"\s*(?:,|;|\n| and )\s*", text, flags=re.I)
        if part.strip()
    ]


def email_files_still_owed(draft: EmailDraft | None) -> bool:
    """True when they asked for formats that are not on the draft yet."""
    if draft is None or not draft.wanted_suffixes:
        return False
    have = {Path(p).suffix.lower() for p in draft.all_attach_paths}
    return any(suf not in have for suf in draft.wanted_suffixes)


def _clean_text(raw: str) -> str:
    text = (raw or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1].strip()
    return text


def _self_email() -> str:
    """The user's inbox for me/myself/empty, never Arelis's SMTP from-address."""
    from arelis.mail import owner_inbox

    return owner_inbox()


def resolve_email_address(to: str, contacts: dict[str, Contact] | None = None) -> str:
    """Map a spoken name or address to a usable send_email `to` value.

    The name lookup is `core.contact_match.find_contact`, shared with SMS. It
    used to be a hand-rolled version of the same three tiers with the two
    guards missing, and that cost the worst bug in this module: "Sam Brightly"
    for "Sam Brightley" skipped every exact test, degraded to the bare first
    name "sam", and matched the owner's own card. The mail went to the user's
    own inbox, and `complete` was satisfied because *an* address came back.

    A person with no email now returns "" rather than letting the search
    continue to whoever else answers to their first name. That is the point:
    `unresolved_named_to` then asks for the address, which is the honest
    answer and is already the copy the preflight nudge carries.
    """
    raw = _clean_to(to)
    if not raw or raw.lower() in _SELF_TO:
        return _orig_attr("_self_email", _self_email)()
    raw = repair_email_address(raw)
    if valid_address(raw):
        return raw
    book = contacts if contacts is not None else _orig_attr("load_contacts", load_contacts)()
    hit = find_contact(raw, book)
    return hit.email if hit is not None else ""


def _extract_file_path(text: str) -> str:
    m = _FILE_PATH.search(text or "")
    if not m:
        return ""
    path = (m.group("path") or "").strip()
    if len(path) >= 2 and path[0] == path[-1] and path[0] in {"'", '"'}:
        path = path[1:-1].strip()
    return path


def _looks_like_analyze_file_ask(text: str) -> bool:
    """Summarize/analyze a local table or JSON, not compose, unless they said email."""
    raw = text or ""
    if _EMAIL_VERB.search(raw):
        return False
    if not re.search(r"(?i)\b(summarize|analyse|analyze|describe)\b", raw):
        return False
    return bool(
        re.search(r"(?i)\b(csv|xlsx|tsv|spreadsheet|json|table)\b", raw)
    )


def looks_like_compose_email(text: str) -> bool:
    """True when the user is asking to send/compose mail (not analyze a table)."""
    raw = (text or "").strip()
    if not raw:
        return False
    if not _COMPOSE_EMAIL_SHAPE.search(raw):
        return False
    if _looks_like_analyze_file_ask(raw):
        return False
    # Inbox triage ("check my email") is not compose.
    if re.search(
        r"(?i)\b("
        r"check\s+(?:my\s+)?(?:e-?mail|mail|inbox)|"
        r"what(?:'s|\s+is)\s+in\s+my\s+(?:inbox|mail|e-?mail)|"
        r"summarize\s+(?:my\s+)?(?:inbox|mail|e-?mail)|"
        r"unread\s+(?:mail|e-?mail|messages?)"
        r")\b",
        raw,
    ) and not re.search(
        r"(?i)\b(?:send|compose|forward|reply\s+to)\b",
        raw,
    ):
        return False
    if valid_address_in_text(raw):
        return True
    if _MEDIA_ATTACH_CUE.search(raw) or _extract_file_path(raw):
        return True
    if re.search(r"(?i)\b(?:to\s+(?:my\s+)?\w+|about\b)", raw):
        return True
    return bool(_EMAIL_VERB.search(raw))


def valid_address_in_text(text: str) -> bool:
    m = re.search(
        r"(?i)\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b",
        text or "",
    )
    return bool(m and valid_address(m.group(1)))


def resolve_attach_path(raw: str, *, workspace: Any = None) -> str:
    """Resolve an attach string to an allowed existing file, or ''."""
    from arelis.paths import outputs_dir, state_dir, user_data_dir

    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        return ""
    if is_unsafe_windows_path(text):
        return ""
    if workspace is not None:
        try:
            hit = workspace.resolve_read(text)
            if hit.path.is_file():
                return str(hit.path)
        except (OSError, ValueError, PermissionError):
            pass

    root = user_data_dir()
    allowed: list[Path] = []
    name = Path(text).name
    if name:
        allowed.append(outputs_dir() / "documents" / name)
        allowed.append(outputs_dir() / "plots" / name)
        allowed.append(root / "data" / "drops" / name)
    cleaned = text.lstrip("/").replace("\\", "/")
    if cleaned.startswith("drops/"):
        cleaned = "data/" + cleaned
    if cleaned.startswith("data/drops/"):
        allowed.append(root / cleaned)
    for cand in allowed:
        if cand is None:
            continue
        try:
            resolved = cand.expanduser().resolve()
            if resolved.is_file() and _attach_under_allowed(resolved, root):
                return str(resolved)
        except OSError:
            continue

    # Bare filename: Downloads, then newest staged drop with that name.
    if name and ("/" not in text.replace("\\", "/").rstrip(name) or text == name):
        for folder in (Path.home() / "Downloads", state_dir() / "drops"):
            try:
                if not folder.exists():
                    continue
                if folder.name.lower() == "downloads":
                    hit = folder / name
                    if hit.is_file():
                        return str(hit.resolve())
                else:
                    matches = sorted(
                        folder.rglob(name),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                    for hit in matches:
                        if hit.is_file():
                            return str(hit.resolve())
            except OSError:
                continue
    return ""


def _attach_under_allowed(path: Path, data_root: Path) -> bool:
    from arelis.paths import outputs_dir, state_dir

    for folder in (
        outputs_dir() / "documents",
        outputs_dir() / "plots",
        data_root / "data" / "drops",
        state_dir() / "drops",
    ):
        try:
            path.relative_to(folder.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False
