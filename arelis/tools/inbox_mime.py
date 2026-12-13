"""MIME parsing, attachment safety, and IMAP protocol helpers for inbox."""

from __future__ import annotations

import imaplib
import re
from dataclasses import dataclass
from datetime import datetime
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from arelis.mail import reply_address
from arelis.tools.html_text import extract_text

_SNIPPET_CHARS = 160
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_UID_SPLIT = re.compile(r"[\s,;]+")
_MONTHS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
# Opening a file called NUL on Windows writes to a device rather than to disk,
# and this is a Windows-only product.
_WINDOWS_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{n}" for n in range(1, 10)}
    | {f"lpt{n}" for n in range(1, 10)}
)
_NAME_CHARS = 120

_INVISIBLE_MAIL = re.compile(
    r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f"
    r"\u034f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
)


@dataclass(frozen=True)
class Headers:
    uid: str
    sender: str
    subject: str
    date: str
    unread: bool


def _free_path(target: Path) -> Path:
    """`scan.pdf`, then `scan-2.pdf`. Two files with one name is data loss.

    Mail routinely carries several parts with the same declared name (phone
    cameras and scanners both do it), and overwriting one with the other while
    reporting success is the worst of the available outcomes.
    """
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    for n in range(2, 1000):
        candidate = target.with_name(f"{stem}-{n}{suffix}")
        if not candidate.exists():
            return candidate
    return target.with_name(f"{stem}-{uuid4().hex[:8]}{suffix}")


def _is_attachment(part: Message) -> bool:
    """One definition, used by both the namer and the downloader.

    These were two copies of the same condition for about ten minutes, which
    is how you end up listing a file you cannot fetch.
    """
    disposition = str(part.get("Content-Disposition") or "").lower()
    return bool(part.get_filename() or "attachment" in disposition)


def iter_attachments(message: Message) -> list[tuple[str, bytes]]:
    """(declared name, decoded bytes) per attached part.

    The name is exactly what the sender wrote, unsanitised, because the caller
    has to match it against what the user asked for. Run it through
    `safe_attachment_name` before it goes anywhere near the filesystem.
    """
    out: list[tuple[str, bytes]] = []
    for part in message.walk():
        if part.is_multipart() or not _is_attachment(part):
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        out.append((_decode(part.get_filename()) or "", bytes(payload)))
    return out


def safe_attachment_name(raw: str, *, fallback: str) -> str:
    """Turn a sender-supplied filename into a leaf name that cannot be a path.

    Every attachment name is a string chosen by whoever sent the mail, and it
    arrives before anyone has decided to trust them.
    `filename="../../../../.ssh/authorized_keys"` is a valid header, so this
    treats the value as hostile text and never as a location: directory parts
    dropped, separators and colons collapsed, leading dots stripped so nothing
    can come back as `..` or a hidden file, device names defused, length
    capped.
    """
    name = (raw or "").strip().replace("\\", "/")
    name = name.rsplit("/", 1)[-1]
    name = _UNSAFE_NAME.sub("_", name).strip("._")
    if not name:
        return fallback
    name = name[:_NAME_CHARS]
    if name.split(".")[0].lower() in _WINDOWS_DEVICES:
        name = f"file_{name}"
    return name or fallback


def extract_body(message: Message) -> tuple[str, list[str]]:
    """Plain text if the sender provided it, otherwise the HTML reduced to text."""
    text_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[str] = []

    for part in message.walk():
        if part.is_multipart():
            continue
        if _is_attachment(part):
            attachments.append(_decode(part.get_filename()) or "(unnamed)")
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            text = payload.decode(charset, errors="replace")
        except LookupError:
            # A charset Python does not know is common in spam and in very old
            # mail. Falling back beats dropping the message.
            text = payload.decode("utf-8", errors="replace")
        if part.get_content_type() == "text/plain":
            text_parts.append(text)
        elif part.get_content_type() == "text/html":
            html_parts.append(text)

    if text_parts:
        body = "\n".join(text_parts)
    elif html_parts:
        _, body = extract_text("\n".join(html_parts))
    else:
        body = ""
    return _clean_mail_body(body), attachments


def _clean_mail_body(text: str) -> str:
    """Drop format/invisible sludge (ZWSP, CGJ) and collapse empty-line runs."""
    raw = _INVISIBLE_MAIL.sub("", text or "")
    lines: list[str] = []
    blank = 0
    for line in raw.splitlines():
        clipped = line.rstrip()
        if not clipped.strip():
            blank += 1
            if blank <= 1:
                lines.append("")
            continue
        blank = 0
        lines.append(clipped)
    return "\n".join(lines).strip()


def _list_criteria(action: str, kwargs: dict[str, Any]) -> list[str]:
    """IMAP SEARCH terms for list/search/summarize.

    list and summarize default to unread-only so a 20k mailbox is not a
    firehose. Pass unread_only=false for the whole inbox. search stays
    opt-in for UNSEEN. summarize may also take sender/subject/text/since.
    """
    if action == "search":
        criteria = _build_criteria(kwargs)
        if bool(kwargs.get("unread_only")):
            criteria.append("UNSEEN")
        return criteria
    if action == "summarize":
        has_filter = any(
            str(kwargs.get(k) or "").strip()
            for k in ("sender", "subject", "text", "since")
        )
        if has_filter:
            criteria = _build_criteria(kwargs)
        else:
            criteria = ["ALL"]
        if "unread_only" in kwargs:
            unread_only = bool(kwargs.get("unread_only"))
        else:
            unread_only = True
        if unread_only and "UNSEEN" not in criteria:
            criteria = [*criteria, "UNSEEN"] if criteria != ["ALL"] else ["UNSEEN"]
        elif not unread_only and criteria == ["ALL"]:
            pass
        return criteria
    if "unread_only" in kwargs:
        unread_only = bool(kwargs.get("unread_only"))
    else:
        unread_only = True
    return ["UNSEEN"] if unread_only else ["ALL"]


def _build_criteria(kwargs: dict[str, Any]) -> list[str]:
    criteria: list[str] = []
    for key, field in (("sender", "FROM"), ("subject", "SUBJECT"), ("text", "TEXT")):
        value = str(kwargs.get(key) or "").strip()
        if value:
            criteria.extend([field, _quote(value)])
    since = _imap_date(str(kwargs.get("since") or "").strip())
    if since:
        criteria.extend(["SINCE", since])
    return criteria or ["ALL"]


def _mailbox_counts(conn: imaplib.IMAP4_SSL) -> tuple[int, int]:
    """(total messages, unread). Best effort; zeros if the server omits STATUS."""
    try:
        status, data = conn.status("INBOX", "(MESSAGES UNSEEN)")
    except (imaplib.IMAP4.error, OSError):
        return 0, 0
    if status != "OK" or not data:
        return 0, 0
    text = _as_text(data[0])
    messages = _status_int(text, "MESSAGES")
    unseen = _status_int(text, "UNSEEN")
    return messages, unseen


def _status_int(text: str, key: str) -> int:
    match = re.search(rf"{key}\s+(\d+)", text, flags=re.IGNORECASE)
    if not match:
        return 0
    try:
        return int(match.group(1))
    except ValueError:
        return 0


def _reply_to_address(message: Message) -> str:
    """Reply-To if the sender set one, otherwise the From address."""
    raw = _decode(message.get("Reply-To")) or _decode(message.get("From"))
    return reply_address(raw)


def _reply_subject(subject: str) -> str:
    text = (subject or "").strip() or "(no subject)"
    if text.lower().startswith("re:"):
        return text
    return f"Re: {text}"


def _quote_original(body: str) -> str:
    """Prefix each original line with `>` so a missing quote is obvious."""
    lines = (body or "").splitlines() or [""]
    return "\n".join(f"> {line}" if line else ">" for line in lines)


def _parse_uids(raw: str) -> list[str]:
    # List/search print "[44] subject". The model copies the brackets into id.
    parts = [p for p in _UID_SPLIT.split((raw or "").strip()) if p]
    out: list[str] = []
    for part in parts:
        digits = "".join(ch for ch in part if ch.isdigit())
        if digits:
            out.append(digits)
        if len(out) >= 20:
            break
    return out


def _list_mailboxes(conn: imaplib.IMAP4_SSL) -> list[tuple[str, frozenset[str]]]:
    try:
        status, data = conn.list()
    except (imaplib.IMAP4.error, OSError):
        return []
    if status != "OK" or not data:
        return []
    out: list[tuple[str, frozenset[str]]] = []
    for raw in data:
        parsed = _parse_mailbox_list_line(raw)
        if parsed is not None:
            out.append(parsed)
    return out


def _parse_mailbox_list_line(raw: Any) -> tuple[str, frozenset[str]] | None:
    text = _as_text(raw).strip()
    if not text.startswith("("):
        return None
    close = text.find(")")
    if close < 0:
        return None
    flags = frozenset(
        a.lstrip("\\").lower() for a in text[1:close].split() if a and a != "\\noselect"
    )
    rest = text[close + 1 :].strip()
    if rest.startswith('"'):
        end = rest.find('"', 1)
        rest = rest[end + 1 :].strip() if end >= 0 else rest
    name = rest.strip()
    if name.startswith('"') and name.endswith('"') and len(name) >= 2:
        name = name[1:-1]
    name = name.replace('\\"', '"')
    if not name:
        return None
    return name, flags


def _special_mailbox(conn: imaplib.IMAP4_SSL, kind: str) -> str:
    want = kind.lower()
    aliases = {
        "trash": frozenset({"trash"}),
        "all": frozenset({"all", "allmail"}),
        "archive": frozenset({"archive"}),
    }
    wanted = aliases.get(want, frozenset({want}))
    for name, flags in _list_mailboxes(conn):
        lowered = {f.replace("\\", "") for f in flags}
        if lowered & wanted:
            return name
        leaf = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if want == "trash" and leaf in {"trash", "bin"}:
            return name
        if want == "all" and leaf in {"all mail", "allmail"}:
            return name
    return ""


def _uid_store(conn: imaplib.IMAP4_SSL, uids: str, op: str, flags: str) -> None:
    status, data = conn.uid("STORE", uids, op, flags)
    if status != "OK":
        detail = _as_text(data[0] if data else status)
        raise imaplib.IMAP4.error(f"STORE failed: {detail}")


def _uid_expunge(conn: imaplib.IMAP4_SSL, uids: str) -> None:
    try:
        status, _ = conn.uid("EXPUNGE", uids)
        if status == "OK":
            return
    except (imaplib.IMAP4.error, TypeError, AttributeError):
        pass
    conn.expunge()


def _uid_move(conn: imaplib.IMAP4_SSL, uids: str, dest: str) -> None:
    quoted = _quote(dest)
    try:
        status, data = conn.uid("MOVE", uids, quoted)
    except (imaplib.IMAP4.error, TypeError, AttributeError):
        status, data = "NO", []
    if status == "OK":
        return
    status, data = conn.uid("COPY", uids, quoted)
    if status != "OK":
        detail = _as_text(data[0] if data else status)
        raise imaplib.IMAP4.error(f"Could not copy to {dest}: {detail}")
    _uid_store(conn, uids, "+FLAGS", r"(\Deleted)")
    _uid_expunge(conn, uids)


def _quote(value: str) -> str:
    """IMAP quoted string. Backslash and quote are the only specials."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _imap_date(value: str) -> str:
    """IMAP wants 06-Aug-2026, everyone else writes 2026-08-06."""
    match = _ISO_DATE.match(value)
    if not match:
        return ""
    year, month, day = (int(g) for g in match.groups())
    if not 1 <= month <= 12:
        return ""
    return f"{day:02d}-{_MONTHS[month - 1]}-{year}"


def _clamp(raw: Any, default: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(default, value))


def _decode(raw: Any) -> str:
    """Undo RFC 2047 header encoding, the =?utf-8?B?...?= form."""
    if not raw:
        return ""
    try:
        return str(make_header(decode_header(str(raw)))).strip()
    except (UnicodeDecodeError, LookupError, ValueError):
        return str(raw).strip()


def _format_date(raw: Any) -> str:
    if not raw:
        return "(no date)"
    try:
        parsed = parsedate_to_datetime(str(raw))
    except (TypeError, ValueError):
        return str(raw)
    if not isinstance(parsed, datetime):
        return str(raw)
    return parsed.strftime("%Y-%m-%d %H:%M")


def _as_text(raw: Any) -> str:
    if isinstance(raw, bytes | bytearray):
        return bytes(raw).decode("utf-8", errors="replace")
    return str(raw or "")


def _explain_imap_error(exc: Exception) -> str:
    text = str(exc)
    if "AUTHENTICATIONFAILED" in text.upper() or "Invalid credentials" in text:
        return (
            "Gmail rejected the login. It needs an app password rather than "
            "your normal password, and IMAP must be enabled in Gmail settings "
            "under Forwarding and POP/IMAP."
        )
    return f"Mailbox error: {text}"
