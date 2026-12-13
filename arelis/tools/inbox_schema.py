"""Schema, action constants, and argument-filling helpers for inbox."""

from __future__ import annotations

import re
from typing import Any

from arelis.tools.inbox_mime import _parse_uids

_FROM_IN_ASK = re.compile(r"(?i)\bfrom\s+([A-Za-z0-9._%+\-@]+)")

# download is a read *of the mailbox* — BODY.PEEK on a readonly select, same
# as read. It writes a local file, which policy.py gates as WRITE_LOCAL, but
# it changes nothing on the server, so an unattended job may call it.
INBOX_READ_ACTIONS = frozenset(
    {"list", "search", "read", "summarize", "folders", "download", "reply"}
)
# list / search / summarize. After an empty peek, a second call is the
# "is it still empty?" loop. read and folders are not that loop.
INBOX_PEEK_ACTIONS = frozenset({"list", "search", "summarize"})
INBOX_WRITE_ACTIONS = frozenset(
    {
        "trash",
        "delete",
        "archive",
        "mark_read",
        "mark_unread",
        "move",
        "create_folder",
    }
)
_ALL_ACTIONS = INBOX_READ_ACTIONS | INBOX_WRITE_ACTIONS


def _inbox_schema(*, mutate: bool) -> dict[str, Any]:
    actions = [
        "list",
        "search",
        "read",
        "summarize",
        "folders",
        "download",
        "reply",
    ]
    if mutate:
        actions.extend(
            [
                "trash",
                "delete",
                "archive",
                "mark_read",
                "mark_unread",
                "move",
                "create_folder",
            ]
        )
    return {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": actions,
                "description": (
                    "list / search / read / summarize (peek-only), folders, "
                    "download to save a message's attached files, "
                    "reply to build a quoted draft from a message id "
                    "(does not send, that is send_email + Allow), "
                    "or with Allow: trash, archive, mark_read, mark_unread, "
                    "move, create_folder. delete is trash (Gmail Bin)."
                ),
            },
            "id": {
                "type": "string",
                "description": (
                    "Message id from list or search, the digits only, not the "
                    "[brackets]. Required for read, download, reply, trash, "
                    "archive, mark_read, mark_unread, move. Comma-separated ok."
                ),
            },
            "body": {
                "type": "string",
                "description": (
                    "For reply: the text you want to send. Required. The "
                    "original is quoted under it. Nothing is sent until "
                    "send_email."
                ),
            },
            "name": {
                "type": "string",
                "description": (
                    "For download: one attachment's filename, exactly as read "
                    "or list reported it. Omit to save all of them."
                ),
            },
            "folder": {
                "type": "string",
                "description": "Mailbox or Gmail label, for move or create_folder",
            },
            "sender": {
                "type": "string",
                "description": "Filter by sender, for search or summarize",
            },
            "subject": {
                "type": "string",
                "description": "Filter by subject, for search or summarize",
            },
            "text": {
                "type": "string",
                "description": "Filter by body text, for search or summarize",
            },
            "since": {
                "type": "string",
                "description": "Only mail on or after this date, as YYYY-MM-DD",
            },
            "unread_only": {
                "type": "boolean",
                "description": (
                    "Only unread messages. For list and summarize this defaults "
                    "to true; set false to see all mail. For search it defaults "
                    "to false."
                ),
            },
            "limit": {"type": "integer", "description": "How many messages to return"},
        },
        "required": ["action"],
    }


def _inbox_description(*, mutate: bool) -> str:
    head = (
        "Read and organise the user's email. `list` shows recent unread "
        "messages by default (pass unread_only=false for everything), `search` "
        "finds them by sender, subject, or text, `read` opens one by its id, "
        "`summarize` returns a structured triage (subject/from/date/snippet) "
        "via BODY.PEEK only, and `folders` lists mailboxes/labels. Looking "
        "does not mark mail read. `download` saves a message's attached files "
        "under outputs/mail/ and returns their paths, use it before analyze, "
        "doc_extract, or vision on something that arrived by mail. "
        "`reply` peeks one message and returns {to, subject, body} with the "
        "original quoted, it does not send. Call send_email on that same turn "
        "with those fields. Do not ask in chat. The Allow card is the permission. "
        "Delivered mail cannot be edited, send a new message instead."
    )
    if not mutate:
        return (
            head
            + " This session cannot change the mailbox (jobs are read-only)."
        )
    return (
        head
        + " Changes need Allow: `trash` (delete is the same, Gmail Bin, not "
        "permanent), `archive` (leave Inbox), `mark_read` / `mark_unread`, "
        "`move` to a folder/label, `create_folder`. Call list or search first "
        "and pass the id number (digits only; comma-separated is fine). Never "
        "claim a change without a tool result this turn."
    )


def fill_inbox_args(
    args: dict[str, Any],
    *,
    user_text: str = "",
    last_hits: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fill trash/archive/mark/move ids from the last list or search."""
    out = dict(args)
    action = str(out.get("action") or "").strip().lower()
    if action == "delete":
        out["action"] = "trash"
        action = "trash"
    if action not in {
        "trash",
        "archive",
        "mark_read",
        "mark_unread",
        "move",
        "reply",
    }:
        return out
    raw_id = str(out.get("id") or "").strip()
    if raw_id:
        parsed = _parse_uids(raw_id)
        if parsed:
            out["id"] = ",".join(parsed)
        return out
    hits = list(last_hits or [])
    sender = str(out.get("sender") or "").strip()
    if not sender:
        match = _FROM_IN_ASK.search(user_text or "")
        if match:
            sender = match.group(1)
    if sender:
        needle = sender.lower()
        filtered = [
            h
            for h in hits
            if needle in str(h.get("from") or "").lower()
            or needle in str(h.get("sender") or "").lower()
        ]
        if filtered:
            hits = filtered
    ids = [str(h.get("id") or "").strip() for h in hits if str(h.get("id") or "").strip()]
    if ids:
        out["id"] = ",".join(ids[:20])
    return out


def inbox_peek_was_empty(data: object | None) -> bool:
    """True when list/search/summarize returned no rows."""
    if not isinstance(data, dict) or "messages" not in data:
        return False
    return not data.get("messages")


def draft_inbox_mutate_args(
    user_text: str,
    last_hits: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """trash when last_hits name the mail; otherwise search so the next fill can."""
    filled = fill_inbox_args(
        {"action": "trash"},
        user_text=user_text,
        last_hits=last_hits,
    )
    if str(filled.get("id") or "").strip():
        return filled
    match = _FROM_IN_ASK.search(user_text or "")
    sender = match.group(1) if match else ""
    if sender:
        return {"action": "search", "sender": sender}
    return {"action": "search", "text": " ".join((user_text or "").split())[:80]}
