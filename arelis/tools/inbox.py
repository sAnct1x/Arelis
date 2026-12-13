"""IMAP mailbox: peek to read, Allow to change.

Looking does not mark mail read (readonly select + BODY.PEEK). `download`
saves attachments under outputs/mail/, the sender picks that filename, so
see `safe_attachment_name` before touching that path. Trash / archive / move /
flags need Allow, and unattended jobs do not get those actions. Delivered mail
cannot be rewritten.
"""

from __future__ import annotations

import asyncio
import email
import imaplib
import logging
import re
from email.message import Message
from typing import Any

from arelis.mail import MailAccount
from arelis.paths import display_path, outputs_dir
from arelis.tools.base import ToolResult
from arelis.tools.inbox_mime import (
    _INVISIBLE_MAIL,
    _ISO_DATE,
    _MONTHS,
    _NAME_CHARS,
    _SNIPPET_CHARS,
    _UID_SPLIT,
    _UNSAFE_NAME,
    _WINDOWS_DEVICES,
    Headers,
    _as_text,
    _build_criteria,
    _clamp,
    _clean_mail_body,
    _decode,
    _explain_imap_error,
    _format_date,
    _free_path,
    _imap_date,
    _is_attachment,
    _list_criteria,
    _list_mailboxes,
    _mailbox_counts,
    _parse_mailbox_list_line,
    _parse_uids,
    _quote,
    _quote_original,
    _reply_subject,
    _reply_to_address,
    _special_mailbox,
    _status_int,
    _uid_expunge,
    _uid_move,
    _uid_store,
    extract_body,
    iter_attachments,
    safe_attachment_name,
)
from arelis.tools.inbox_schema import (
    _ALL_ACTIONS,
    _FROM_IN_ASK,
    INBOX_PEEK_ACTIONS,
    INBOX_READ_ACTIONS,
    INBOX_WRITE_ACTIONS,
    _inbox_description,
    _inbox_schema,
    draft_inbox_mutate_args,
    fill_inbox_args,
    inbox_peek_was_empty,
)
from arelis.tools.safety import redact_secrets

log = logging.getLogger(__name__)


class InboxTool:
    name = "inbox"
    description = _inbox_description(mutate=True)
    risk = "read"
    parameters_schema: dict[str, Any] = _inbox_schema(mutate=True)

    def __init__(
        self,
        account: MailAccount,
        *,
        host: str = "imap.gmail.com",
        port: int = 993,
        timeout_s: float = 30.0,
        max_messages: int = 20,
        max_body_chars: int = 4000,
        max_attachment_bytes: int = 25 * 1024 * 1024,
        allow_mutate: bool = True,
    ) -> None:
        self.account = account
        self.host = host
        self.port = port
        self.timeout_s = timeout_s
        self.max_messages = max_messages
        self.max_body_chars = max_body_chars
        self.max_attachment_bytes = max_attachment_bytes
        self.allow_mutate = allow_mutate
        self.last_hits: list[dict[str, Any]] = []
        if not allow_mutate:
            self.description = _inbox_description(mutate=False)
            self.parameters_schema = _inbox_schema(mutate=False)

    async def run(self, **kwargs: Any) -> ToolResult:
        action = str(kwargs.get("action") or "list").strip().lower()
        if action == "unread":
            action = "list"
            if "unread" not in kwargs:
                kwargs = {**kwargs, "action": "list", "unread": True}
        else:
            read_aliases = {
                "find": "search",
                "open": "read",
                "get": "read",
                "show": "read",
                "summary": "summarize",
                "labels": "folders",
            }
            if action in read_aliases:
                action = read_aliases[action]
                kwargs = {**kwargs, "action": action}
        if action == "delete":
            action = "trash"
            kwargs = {**kwargs, "action": "trash"}
        allowed = _ALL_ACTIONS if self.allow_mutate else INBOX_READ_ACTIONS
        if action not in allowed:
            if action in INBOX_WRITE_ACTIONS:
                return ToolResult(
                    ok=False,
                    output="Jobs cannot change the mailbox. Ask in chat so Allow can run.",
                )
            extra = ""
            if action == "edit":
                extra = (
                    " Delivered mail cannot be edited. Trash it or send a new message."
                )
            verbs = ", ".join(sorted(allowed))
            return ToolResult(
                ok=False,
                output=f"Unknown action {action!r}. Use {verbs}.{extra}",
            )
        try:
            # imaplib is blocking and a slow mailbox would stall the bus, which
            # also carries stop and confirm traffic.
            return await asyncio.to_thread(self._run_sync, action, kwargs)
        except imaplib.IMAP4.error as exc:
            return ToolResult(ok=False, output=_explain_imap_error(exc))
        except OSError as exc:
            return ToolResult(ok=False, output=f"Could not reach the mail server: {exc}")

    # ------------------------------------------------------------- blocking

    def _run_sync(self, action: str, kwargs: dict[str, Any]) -> ToolResult:
        writable = action in INBOX_WRITE_ACTIONS
        with self._connect(writable=writable) as conn:
            if action == "read":
                return self._read(conn, str(kwargs.get("id") or "").strip())
            if action == "reply":
                return self._reply(conn, kwargs)
            if action == "download":
                return self._download(
                    conn,
                    str(kwargs.get("id") or "").strip(),
                    str(kwargs.get("name") or "").strip(),
                )
            if action == "folders":
                return self._folders(conn)
            if action == "create_folder":
                return self._create_folder(conn, str(kwargs.get("folder") or "").strip())
            if action in INBOX_WRITE_ACTIONS:
                return self._change(conn, action, kwargs)
            criteria = _list_criteria(action, kwargs)
            limit = _clamp(kwargs.get("limit"), self.max_messages)
            if action == "summarize":
                return self._summarize(conn, criteria, limit)
            return self._list(conn, criteria, limit, searching=action == "search")

    def _connect(self, *, writable: bool = False) -> imaplib.IMAP4_SSL:
        conn = imaplib.IMAP4_SSL(self.host, self.port, timeout=self.timeout_s)
        conn.login(self.account.address, self.account.password)
        # readonly so the act of looking does not set the \Seen flag. Without
        # it, asking "anything new?" would answer no the second time.
        conn.select("INBOX", readonly=not writable)
        return conn

    def _list(
        self,
        conn: imaplib.IMAP4_SSL,
        criteria: list[str],
        limit: int,
        *,
        searching: bool,
    ) -> ToolResult:
        status, data = conn.uid("SEARCH", None, *criteria)
        if status != "OK":
            return ToolResult(ok=False, output=f"Mailbox search failed: {status}")
        uids = (data[0] or b"").split()
        match_count = len(uids)
        total, unread = _mailbox_counts(conn)
        unread_only = "UNSEEN" in criteria
        scope = "unread" if unread_only else ("matching" if searching else "all")

        if not uids:
            where = "matching that" if searching else ("unread" if unread_only else "in the inbox")
            summary = f"No messages {where}."
            if total or unread:
                summary += f" Mailbox has {total} messages, {unread} unread."
            self.last_hits = []
            return ToolResult(
                ok=True,
                output=summary,
                data={
                    "messages": [],
                    "matched": 0,
                    "total": total,
                    "unread": unread,
                    "unread_only": unread_only,
                },
            )

        # Newest last in IMAP order, and newest is what anyone means by recent.
        chosen = [u.decode() for u in uids[-limit:]][::-1]
        rows = [self._headers(conn, uid) for uid in chosen]
        found = [r for r in rows if r is not None]
        self.last_hits = [
            {"id": r.uid, "from": r.sender, "subject": r.subject}
            for r in found
        ]

        lines: list[str] = []
        for item in found:
            flag = "unread" if item.unread else "read"
            lines.append(f"[{item.uid}] {item.subject}")
            lines.append(f"      from {item.sender}  ·  {item.date}  ·  {flag}")
        lines.append("")
        lines.append(
            f"Showing {len(found)} of {match_count} {scope} "
            f"(mailbox: {total} messages, {unread} unread)."
        )
        lines.append(
            "Open one with inbox(action='read', id='UID'), UID is the number "
            "shown in [brackets], without the brackets."
        )

        return ToolResult(
            ok=True,
            output="\n".join(lines),
            data={
                "messages": [
                    {
                        "id": r.uid,
                        "from": r.sender,
                        "subject": r.subject,
                        "date": r.date,
                        "unread": r.unread,
                    }
                    for r in found
                ],
                "matched": match_count,
                "total": total,
                "unread": unread,
                "unread_only": unread_only,
            },
        )

    def _headers(self, conn: imaplib.IMAP4_SSL, uid: str) -> Headers | None:
        status, data = conn.uid(
            "FETCH", uid, "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])"
        )
        if status != "OK" or not data:
            return None
        raw_flags = ""
        raw_header = b""
        for part in data:
            if isinstance(part, tuple) and len(part) >= 2:
                raw_flags += _as_text(part[0])
                raw_header += part[1] or b""
            elif isinstance(part, bytes | bytearray):
                raw_flags += _as_text(part)
        message = email.message_from_bytes(bytes(raw_header))
        return Headers(
            uid=uid,
            sender=_decode(message.get("From")) or "(unknown sender)",
            subject=_decode(message.get("Subject")) or "(no subject)",
            date=_format_date(message.get("Date")),
            unread="\\Seen" not in raw_flags,
        )

    def _read(self, conn: imaplib.IMAP4_SSL, uid: str) -> ToolResult:
        parsed = _parse_uids(uid)
        if not parsed:
            return ToolResult(
                ok=False,
                output="Missing or malformed id. Use the number from list or search.",
            )
        uid = parsed[0]
        status, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            return ToolResult(ok=False, output=f"No message with id {uid}.")
        message = email.message_from_bytes(data[0][1])
        body, attachments = extract_body(message)

        body = redact_secrets(body).strip()
        truncated = body[: self.max_body_chars]
        note = "" if len(body) <= self.max_body_chars else "\n\n[truncated]"

        header = [
            f"From:    {_decode(message.get('From'))}",
            f"To:      {_decode(message.get('To'))}",
            f"Date:    {_format_date(message.get('Date'))}",
            f"Subject: {_decode(message.get('Subject'))}",
        ]
        if attachments:
            header.append(f"Files:   {', '.join(attachments)} (not downloaded)")
        sender = _decode(message.get("From"))
        subject = _decode(message.get("Subject"))
        self.last_hits = [{"id": uid, "from": sender, "subject": subject}]
        return ToolResult(
            ok=True,
            output="\n".join(header) + "\n\n" + truncated + note,
            data={
                "id": uid,
                "from": sender,
                "subject": subject,
                "body": truncated,
                "attachments": attachments,
            },
        )

    def _reply(self, conn: imaplib.IMAP4_SSL, kwargs: dict[str, Any]) -> ToolResult:
        """Build a send_email-shaped draft from one peeked message. Does not send."""
        reply_text = str(kwargs.get("body") or "").strip()
        uid_raw = str(kwargs.get("id") or "").strip()
        if not reply_text:
            return ToolResult(
                ok=False,
                output="reply needs a body. Nothing was drafted.",
            )
        if not _parse_uids(uid_raw):
            return ToolResult(
                ok=False,
                output=(
                    "reply needs a message id from list or search. "
                    "Nothing was drafted."
                ),
            )
        fetched = self._fetch_message(conn, uid_raw)
        if isinstance(fetched, ToolResult):
            return ToolResult(
                ok=False,
                output=f"{fetched.output.rstrip('.')} Nothing was drafted.",
            )
        uid, message = fetched
        sender = _decode(message.get("From")) or "(unknown sender)"
        reply_to = _reply_to_address(message)
        if not reply_to:
            return ToolResult(
                ok=False,
                output=(
                    f"Message {uid} has no reply address. Nothing was drafted."
                ),
            )
        source_subject = _decode(message.get("Subject")) or "(no subject)"
        subject = _reply_subject(source_subject)
        original, _attachments = extract_body(message)
        original = redact_secrets(original).strip()
        date = _format_date(message.get("Date"))
        quoted = _quote_original(original)
        composed = (
            f"{reply_text}\n\n"
            f"On {date}, {sender} wrote:\n"
            f"{quoted}"
        )
        self.last_hits = [{"id": uid, "from": sender, "subject": source_subject}]
        payload = {
            "action": "reply",
            "id": uid,
            "to": reply_to,
            "subject": subject,
            "body": composed,
            "source_from": sender,
            "source_subject": source_subject,
            "sent": False,
        }
        from arelis.core.reliance.mail_reply import send_ready

        ready = send_ready(payload)
        return ToolResult(
            ok=True,
            output=(
                "Draft reply, not sent. Call send_email now with these fields. "
                "Do not ask in chat. The Allow card is the permission.\n\n"
                f"To:      {ready.to}\n"
                f"Subject: {ready.subject}\n\n"
                f"{ready.body}"
            ),
            data={
                **payload,
                "send": {
                    "to": ready.to,
                    "subject": ready.subject,
                    "body": ready.body,
                },
            },
        )

    def _fetch_message(
        self, conn: imaplib.IMAP4_SSL, uid_raw: str
    ) -> tuple[str, Message] | ToolResult:
        """Shared by read, download, and reply: one peeked message, or the refusal."""
        parsed = _parse_uids(uid_raw)
        if not parsed:
            return ToolResult(
                ok=False,
                output="Missing or malformed id. Use the number from list or search.",
            )
        uid = parsed[0]
        status, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            return ToolResult(ok=False, output=f"No message with id {uid}.")
        return uid, email.message_from_bytes(data[0][1])

    def _download(
        self, conn: imaplib.IMAP4_SSL, uid_raw: str, wanted: str
    ) -> ToolResult:
        """Save attachments under outputs/mail/<id>/.

        The filename comes from the sender, so it goes through
        `safe_attachment_name` before it touches the filesystem, see that
        function for why that is not paranoia.
        """
        fetched = self._fetch_message(conn, uid_raw)
        if isinstance(fetched, ToolResult):
            return fetched
        uid, message = fetched
        parts = iter_attachments(message)
        if not parts:
            subject = _decode(message.get("Subject")) or "(no subject)"
            return ToolResult(
                ok=False,
                output=f"Message {uid} ({subject}) has no attachments to download.",
            )
        if wanted:
            match = wanted.strip().lower()
            picked = [(n, b) for n, b in parts if n.strip().lower() == match]
            if not picked:
                names = ", ".join(n or "(unnamed)" for n, _ in parts) or "none"
                return ToolResult(
                    ok=False,
                    output=(
                        f"Message {uid} has no attachment called {wanted!r}. "
                        f"Attached: {names}."
                    ),
                )
            parts = picked
        # Checked before anything is written, so an oversized file cannot leave
        # a half-finished download behind.
        for name, blob in parts:
            if len(blob) > self.max_attachment_bytes:
                return ToolResult(
                    ok=False,
                    output=(
                        f"{name or '(unnamed)'} is too large to download "
                        f"({len(blob):,} bytes; the limit is "
                        f"{self.max_attachment_bytes:,}). Nothing was saved."
                    ),
                )
        dest_dir = outputs_dir() / "mail" / safe_attachment_name(
            uid, fallback="message"
        )
        dest_dir.mkdir(parents=True, exist_ok=True)
        saved: list[str] = []
        for index, (name, blob) in enumerate(parts, start=1):
            leaf = safe_attachment_name(name, fallback=f"attachment_{index}")
            target = _free_path(dest_dir / leaf)
            target.write_bytes(blob)
            saved.append(display_path(target))
        listing = "\n".join(f"  {p}" for p in saved)
        return ToolResult(
            ok=True,
            output=f"Saved {len(saved)} attachment(s) from message {uid}:\n{listing}",
            data={"id": uid, "saved": saved},
        )

    def _summarize(
        self,
        conn: imaplib.IMAP4_SSL,
        criteria: list[str],
        limit: int,
    ) -> ToolResult:
        """Triage recent mail: headers + short BODY.PEEK snippet, never \\Seen."""
        status, data = conn.uid("SEARCH", None, *criteria)
        if status != "OK":
            return ToolResult(ok=False, output=f"Mailbox search failed: {status}")
        uids = (data[0] or b"").split()
        match_count = len(uids)
        total, unread = _mailbox_counts(conn)
        unread_only = "UNSEEN" in criteria

        if not uids:
            where = "unread" if unread_only else "in the inbox"
            summary = f"No messages {where} to summarize."
            if total or unread:
                summary += f" Mailbox has {total} messages, {unread} unread."
            self.last_hits = []
            return ToolResult(
                ok=True,
                output=summary,
                data={
                    "messages": [],
                    "matched": 0,
                    "total": total,
                    "unread": unread,
                    "unread_only": unread_only,
                },
            )

        chosen = [u.decode() for u in uids[-limit:]][::-1]
        rows: list[dict[str, Any]] = []
        lines: list[str] = []
        for uid in chosen:
            headers = self._headers(conn, uid)
            if headers is None:
                continue
            snippet = self._peek_snippet(conn, uid)
            rows.append(
                {
                    "id": headers.uid,
                    "from": headers.sender,
                    "subject": headers.subject,
                    "date": headers.date,
                    "unread": headers.unread,
                    "snippet": snippet,
                }
            )
            flag = "unread" if headers.unread else "read"
            lines.append(f"[{headers.uid}] {headers.subject}")
            lines.append(f"      from {headers.sender}  ·  {headers.date}  ·  {flag}")
            if snippet:
                lines.append(f"      {snippet}")

        self.last_hits = [
            {"id": r["id"], "from": r["from"], "subject": r["subject"]} for r in rows
        ]
        lines.append("")
        scope = "unread" if unread_only else "matching"
        lines.append(
            f"Summarized {len(rows)} of {match_count} {scope} "
            f"(mailbox: {total} messages, {unread} unread)."
        )
        lines.append(
            "Peek-only (BODY.PEEK); nothing was marked read. "
            "Open one with inbox(action='read', id='UID'), UID is the number "
            "shown in [brackets], without the brackets."
        )
        return ToolResult(
            ok=True,
            output="\n".join(lines),
            data={
                "messages": rows,
                "matched": match_count,
                "total": total,
                "unread": unread,
                "unread_only": unread_only,
            },
        )

    def _peek_snippet(self, conn: imaplib.IMAP4_SSL, uid: str) -> str:
        """Short body preview via BODY.PEEK, never sets \\Seen."""
        status, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            return ""
        message = email.message_from_bytes(data[0][1])
        body, _attachments = extract_body(message)
        text = redact_secrets(body).strip()
        text = re.sub(r"\s+", " ", text)
        if len(text) <= _SNIPPET_CHARS:
            return text
        return text[: _SNIPPET_CHARS - 1] + "…"

    def _folders(self, conn: imaplib.IMAP4_SSL) -> ToolResult:
        boxes = _list_mailboxes(conn)
        if not boxes:
            return ToolResult(ok=False, output="Could not list folders.")
        lines = [f"{len(boxes)} folder(s):"]
        for name, flags in boxes:
            flag = f"  [{', '.join(sorted(flags))}]" if flags else ""
            lines.append(f"- {name}{flag}")
        return ToolResult(
            ok=True,
            output="\n".join(lines),
            data={"folders": [{"name": n, "flags": sorted(f)} for n, f in boxes]},
        )

    def _create_folder(self, conn: imaplib.IMAP4_SSL, name: str) -> ToolResult:
        folder = name.strip().strip('"')
        if not folder or len(folder) > 80:
            return ToolResult(
                ok=False,
                output="create_folder needs a short folder or label name.",
            )
        if any(ch in folder for ch in "\r\n"):
            return ToolResult(ok=False, output="Folder name cannot contain a newline.")
        status, data = conn.create(_quote(folder))
        if status != "OK":
            detail = _as_text(data[0] if data else status)
            return ToolResult(
                ok=False,
                output=f"Could not create {folder}: {detail}",
            )
        return ToolResult(
            ok=True,
            output=f"Created folder {folder}.",
            data={"folder": folder, "action": "create_folder"},
        )

    def _change(
        self, conn: imaplib.IMAP4_SSL, action: str, kwargs: dict[str, Any]
    ) -> ToolResult:
        uids = _parse_uids(str(kwargs.get("id") or ""))
        if not uids:
            return ToolResult(
                ok=False,
                output=(
                    "Missing id. List or search first, then pass the id "
                    "number (comma-separated is fine)."
                ),
            )
        uid_blob = ",".join(uids)
        labels = self._peek_labels(conn, uids)
        if action == "trash":
            dest = _special_mailbox(conn, "trash") or "[Gmail]/Trash"
            _uid_move(conn, uid_blob, dest)
            verb = f"Moved {len(uids)} message(s) to Trash"
        elif action == "archive":
            dest = _special_mailbox(conn, "all") or _special_mailbox(conn, "archive")
            if dest:
                _uid_move(conn, uid_blob, dest)
            else:
                _uid_store(conn, uid_blob, "+FLAGS", r"(\Deleted)")
                _uid_expunge(conn, uid_blob)
            verb = f"Archived {len(uids)} message(s) out of Inbox"
        elif action == "mark_read":
            _uid_store(conn, uid_blob, "+FLAGS", r"(\Seen)")
            verb = f"Marked {len(uids)} message(s) read"
        elif action == "mark_unread":
            _uid_store(conn, uid_blob, "-FLAGS", r"(\Seen)")
            verb = f"Marked {len(uids)} message(s) unread"
        elif action == "move":
            dest = str(kwargs.get("folder") or "").strip().strip('"')
            if not dest:
                return ToolResult(
                    ok=False,
                    output="move needs folder (a mailbox or Gmail label from folders).",
                )
            _uid_move(conn, uid_blob, dest)
            verb = f"Moved {len(uids)} message(s) to {dest}"
        else:
            return ToolResult(ok=False, output=f"Unknown action {action!r}.")
        named = "; ".join(labels) if labels else uid_blob
        return ToolResult(
            ok=True,
            output=f"{verb}: {named}.",
            data={"action": action, "ids": uids, "subjects": labels},
        )

    def _peek_labels(self, conn: imaplib.IMAP4_SSL, uids: list[str]) -> list[str]:
        out: list[str] = []
        for uid in uids[:20]:
            headers = self._headers(conn, uid)
            if headers is None:
                out.append(uid)
            else:
                out.append(f"{headers.subject} ({headers.sender})")
        return out


__all__ = [
    "INBOX_PEEK_ACTIONS",
    "INBOX_READ_ACTIONS",
    "INBOX_WRITE_ACTIONS",
    "_ALL_ACTIONS",
    "_FROM_IN_ASK",
    "_INVISIBLE_MAIL",
    "_ISO_DATE",
    "_MONTHS",
    "_NAME_CHARS",
    "_SNIPPET_CHARS",
    "_UID_SPLIT",
    "_UNSAFE_NAME",
    "_WINDOWS_DEVICES",
    "Headers",
    "InboxTool",
    "_as_text",
    "_build_criteria",
    "_clamp",
    "_clean_mail_body",
    "_decode",
    "_explain_imap_error",
    "_format_date",
    "_free_path",
    "_imap_date",
    "_inbox_description",
    "_inbox_schema",
    "_is_attachment",
    "_list_criteria",
    "_list_mailboxes",
    "_mailbox_counts",
    "_parse_mailbox_list_line",
    "_parse_uids",
    "_quote",
    "_quote_original",
    "_reply_subject",
    "_reply_to_address",
    "_special_mailbox",
    "_status_int",
    "_uid_expunge",
    "_uid_move",
    "_uid_store",
    "draft_inbox_mutate_args",
    "extract_body",
    "fill_inbox_args",
    "inbox_peek_was_empty",
    "iter_attachments",
    "safe_attachment_name",
]
