"""History draft completion, arg locking, and notices for email_complete."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from arelis.contacts import Contact, load_contacts
from arelis.core.complete_protocol import (
    history_with_current,
    unfinished_call_notice,
)
from arelis.core.email_complete_parse import (
    parse_email_utterance,
    parse_subject_body_followup,
)
from arelis.core.email_complete_schedule import looks_like_scheduled_send
from arelis.core.email_complete_types import (
    _ASKED_FOR_FIELDS,
    _DEFAULT_TEST_BODY,
    _EMAIL_SEND_FOLLOWUP,
    _EMAIL_VERB,
    _IMAGE_ATTACH_CUE,
    _MEDIA_ATTACH_CUE,
    _PROCEED_ASK,
    _SEND_CONFIRM,
    EmailDraft,
    _clean_text,
    _extract_file_path,
    _looks_like_analyze_file_ask,
    _orig_attr,
    email_files_still_owed,
    email_remaining,
    looks_like_email_also_ask,
    named_addresses_in_text,
    repair_email_address,
    resolve_attach_path,
    resolve_email_address,
    strip_it_to_recipient,
    wanted_attach_suffixes,
)
from arelis.core.history_revival import last_draft_before_confirm
from arelis.history_view import history_pairs
from arelis.mail import valid_address


def _clone_draft(draft: EmailDraft, **overrides: Any) -> EmailDraft:
    return replace(draft, **overrides)


def _with_resolved(draft: EmailDraft, book: dict[str, Contact]) -> EmailDraft:
    names = draft.recipients or ((draft.to,) if draft.to.strip() else ())
    resolved: list[str] = []
    seen: set[str] = set()
    for name in names:
        addr = resolve_email_address(name, book)
        if addr and addr.lower() not in seen:
            seen.add(addr.lower())
            resolved.append(addr)
    primary = resolved[0] if resolved else resolve_email_address(draft.to, book)
    return _clone_draft(
        draft,
        resolved_to=primary,
        recipients=tuple(names),
        resolved_recipients=tuple(resolved),
    )


def _last_incomplete_email_draft(
    pairs: list[tuple[str, str]], book: dict[str, Contact]
) -> EmailDraft | None:
    """Most recent incomplete compose (has recipient) for aggressive revive."""
    for role, content in reversed(pairs):
        if role != "user":
            continue
        prior = parse_email_utterance(content)
        if prior and prior.to and not prior.complete:
            return _with_resolved(
                _clone_draft(prior, source="history"),
                book,
            )
    return None


def _last_email_draft_any(
    pairs: list[tuple[str, str]], book: dict[str, Contact]
) -> EmailDraft | None:
    """Most recent compose with a recipient (complete or not)."""
    for role, content in reversed(pairs):
        if role != "user":
            continue
        prior = parse_email_utterance(content)
        if prior and prior.to:
            filled = _with_attach_from_history(prior, None, content)
            return _with_resolved(filled, book)
    return None


def _last_complete_email_draft(
    pairs: list[tuple[str, str]], book: dict[str, Contact]
) -> EmailDraft | None:
    """Most recent complete compose in history (for 'send the email' revive).

    The shared walk is the fix for this module's worst defect. This pass used
    to `continue` past every user turn that was not mail, which
    meant a confirmation reached backwards without limit: "yes" five unrelated
    exchanges after a draft returned that draft, complete and sendable. SMS and
    agenda both stop at the turn where the user moved on. This did not.
    """
    revived = last_draft_before_confirm(
        pairs,
        parse=parse_email_utterance,
        accept=lambda draft: draft.complete,
        asked=lambda content: bool(
            _ASKED_FOR_FIELDS.search(content) or _PROCEED_ASK.search(content)
        ),
    )
    if revived is not None:
        return _with_resolved(_clone_draft(revived, source="history"), book)
    # Second pass: incomplete "email X about S" + later body line.
    pending: EmailDraft | None = None
    for role, content in pairs:
        if role != "user":
            continue
        prior = parse_email_utterance(content)
        if prior and prior.to and not prior.complete:
            pending = prior
            continue
        if pending is not None:
            follow = parse_subject_body_followup(content)
            if follow is not None:
                subject, body = follow
                return _with_resolved(
                    _clone_draft(
                        pending,
                        subject=subject or pending.subject,
                        body=body or pending.body,
                        source="history",
                    ),
                    book,
                )
            body = _clean_text(content)
            if body and not _EMAIL_VERB.match(content) and not _SEND_CONFIRM.match(content):
                return _with_resolved(
                    _clone_draft(
                        pending,
                        body=body,
                        source="history",
                    ),
                    book,
                )
    return None


def complete_email_draft(
    user_text: str,
    *,
    history: list[Any] | None = None,
    contacts: dict[str, Contact] | None = None,
) -> EmailDraft | None:
    """Best draft for this turn: current utterance, or fields merged from history."""
    book = (
        contacts
        if contacts is not None
        else _orig_attr("load_contacts", load_contacts)()
    )
    if looks_like_scheduled_send(user_text):
        return None
    if _looks_like_analyze_file_ask(user_text):
        return None
    current = parse_email_utterance(user_text)
    if current is not None:
        suffixes = wanted_attach_suffixes(user_text)
        if suffixes and not current.wanted_suffixes:
            current = _clone_draft(current, wanted_suffixes=suffixes)
        current = _with_attach_from_history(current, history, user_text)
    if looks_like_email_also_ask(user_text):
        pairs = history_with_current(history, user_text)
        prior = _last_complete_email_draft(pairs[:-1], book) or _last_email_draft_any(
            pairs[:-1], book
        )
        if prior is not None:
            names = list(prior.recipients or ((prior.to,) if prior.to else ()))
            for addr in named_addresses_in_text(user_text):
                if addr.lower() not in {n.lower() for n in names}:
                    names.append(addr)
            return _with_resolved(
                _clone_draft(
                    prior,
                    to=names[0] if names else prior.to,
                    recipients=tuple(names),
                    body=prior.body or _DEFAULT_TEST_BODY,
                    source="history",
                ),
                book,
            )
    if current and current.complete:
        return _with_resolved(current, book)

    pairs = history_with_current(history, user_text)

    # Path-only follow-up after a failed/missing attach: revive prior compose.
    path_only = _extract_file_path(user_text)
    if (
        path_only
        and current is None
        and not _EMAIL_VERB.search(user_text or "")
        and not _SEND_CONFIRM.match(user_text or "")
    ):
        pending_attach = _last_email_draft_any(pairs[:-1], book)
        if pending_attach is not None:
            resolved = resolve_attach_path(path_only) or path_only
            from pathlib import Path

            body = pending_attach.body.strip()
            if not body or body.lower().startswith("please see the attached file"):
                body = f"Please see the attached file ({Path(resolved).name})."
            return _with_resolved(
                _clone_draft(
                    pending_attach,
                    subject=pending_attach.subject or Path(resolved).name,
                    body=body,
                    source="history",
                    attach_path=resolved,
                ),
                book,
            )

    if current and not current.complete:
        # Keep looking for a body/subject only when this turn already has a
        # recipient; a following turn supplies the missing fields.
        return _with_resolved(current, book)

    # Case C: "send the email" / "yes" after a prior draft (R4). Prefer complete;
    # otherwise revive incomplete so preflight / force can finish the fields.
    if current is None and _SEND_CONFIRM.match(user_text or ""):
        revived = _last_complete_email_draft(pairs[:-1], book)
        if revived is not None and revived.complete:
            return revived
        incomplete = _last_incomplete_email_draft(pairs[:-1], book)
        if incomplete is not None:
            return incomplete

    # Case B: current text is NOT an email verb, treat as fields after a pending ask.
    if current is None and user_text.strip() and not _EMAIL_VERB.match(user_text):
        if _SEND_CONFIRM.match(user_text):
            # Already handled in Case C; avoid treating "yes" as a body line.
            return None
        from arelis.core.other_work import looks_like_other_work, looks_like_sent_compose

        if looks_like_other_work(user_text, history):
            return None
        follow = parse_subject_body_followup(user_text)
        if follow is not None:
            subject, body = follow
        else:
            body = _clean_text(user_text)
            subject = ""
            if len(body) < 2:
                return None
        pending: EmailDraft | None = None
        saw_ask = False
        for role, content in reversed(pairs[:-1]):
            if role == "assistant":
                if looks_like_sent_compose(content or ""):
                    return None
                if _ASKED_FOR_FIELDS.search(content or ""):
                    saw_ask = True
                continue
            if role == "user":
                prior = parse_email_utterance(content)
                if prior and prior.to and not prior.complete:
                    if saw_ask:
                        pending = prior
                    break
                if prior and prior.to and prior.complete:
                    if saw_ask:
                        pending = prior
                    break
                if saw_ask and not prior:
                    continue
        if pending is not None:
            merged_subject = subject or pending.subject
            merged_body = body or pending.body
            return _with_resolved(
                _clone_draft(
                    pending,
                    subject=merged_subject,
                    body=merged_body,
                    source="history",
                ),
                book,
            )
        # Previous user turn was "email X" incomplete, no assistant ask (stalled).
        for role, content in reversed(pairs[:-1]):
            if role != "user":
                if role == "assistant":
                    break
                continue
            prior = parse_email_utterance(content)
            if prior and prior.to and not prior.complete:
                return _with_resolved(
                    _clone_draft(
                        prior,
                        subject=subject or prior.subject,
                        body=body or prior.body,
                        source="history",
                    ),
                    book,
                )
            break

    if current:
        return _with_resolved(current, book)
    return None


def _with_attach_from_history(
    draft: EmailDraft,
    history: list[Any] | None,
    user_text: str,
) -> EmailDraft:
    """Fill attach_path from a named file, chat attachment, or (image-only) last gen."""
    if draft.attach_path.strip():
        resolved = resolve_attach_path(draft.attach_path) or draft.attach_path
        if resolved != draft.attach_path:
            from pathlib import Path

            body = draft.body.strip()
            if not body or body.lower().startswith("please see the attached file"):
                body = f"Please see the attached file ({Path(resolved).name})."
            return _clone_draft(draft, body=body, attach_path=resolved)
        return draft

    named = _extract_file_path(user_text)
    if named:
        resolved = resolve_attach_path(named) or named
        from pathlib import Path

        body = draft.body.strip()
        if not body or body.lower() == "please see the attached file.":
            body = f"Please see the attached file ({Path(resolved).name})."
        return _clone_draft(draft, body=body, attach_path=resolved)

    # Prefer a staged attachment path from this turn / recent history.
    att = _latest_attachment_path(history, user_text)
    if att:
        from pathlib import Path

        body = draft.body.strip()
        if not body or body.lower() == "please see the attached file.":
            body = f"Please see the attached file ({Path(att).name})."
        return _clone_draft(draft, body=body, attach_path=att)

    # Last written document for "email that" / "email the file".
    from arelis.core.document_refs import (
        latest_document_path,
        mentions_recent_document,
    )

    wants_doc = bool(_MEDIA_ATTACH_CUE.search(user_text or "")) or mentions_recent_document(
        user_text or ""
    )
    followup = bool(_EMAIL_SEND_FOLLOWUP.search(user_text or ""))
    if (wants_doc or followup) and not _IMAGE_ATTACH_CUE.search(user_text or ""):
        path = latest_document_path(history or []) or ""
        if path:
            from pathlib import Path

            body = draft.body.strip()
            if not body or body.lower() == "please see the attached file.":
                body = f"Please see the attached file ({Path(path).name})."
            return _clone_draft(draft, body=body, attach_path=path)

    # Generated-image fill only for explicit image/photo asks, never for
    # "document" / "file" / spreadsheet turns.
    if not _IMAGE_ATTACH_CUE.search(user_text or ""):
        return draft
    try:
        from arelis.core.image_refs import latest_generated_image_path
    except Exception:
        return draft
    path = latest_generated_image_path(history or []) or ""
    if not path:
        return draft
    from pathlib import Path

    body = draft.body.strip()
    if not body or body.lower() == "please see the attached file.":
        body = f"Please see the attached file ({Path(path).name})."
    return _clone_draft(draft, body=body, attach_path=path)


def _latest_attachment_path(
    history: list[Any] | None,
    user_text: str,
) -> str:
    """Best staged/source path from this turn or a recent Attachments block."""
    from arelis.attachments import parse_attachments_from_turn

    chunks: list[str] = [user_text or ""]
    for role, content in reversed(history_pairs(history or [])[-8:]):
        if role == "user":
            chunks.append(content)
    for chunk in chunks:
        rows = parse_attachments_from_turn(chunk)
        if not rows:
            continue
        row = rows[-1]
        source = str(row.get("source_path") or "").strip()
        staged = str(row.get("path") or "").strip()
        for candidate in (source, staged):
            resolved = resolve_attach_path(candidate)
            if resolved:
                return resolved
        if source:
            return source
        if staged:
            return staged
    return ""


def email_draft_from_inbox(data: dict[str, Any] | None) -> EmailDraft | None:
    """Fill the existing send draft from an inbox reply payload.

    Inbox reply returns {to, subject, body} and does not send. The complete
    path already reviews EmailDraft before send_email hits Allow, this is
    the hook, not a second draft type.
    """
    if not isinstance(data, dict):
        return None
    to = str(data.get("to") or "").strip()
    subject = str(data.get("subject") or "").strip()
    body = str(data.get("body") or "").strip()
    if not to or not body:
        return None
    return EmailDraft(to=to, subject=subject, body=body, source="inbox")


def fill_send_email_args(
    args: dict[str, Any],
    draft: EmailDraft | None,
    *,
    contacts: dict[str, Contact] | None = None,
    already_sent: set[str] | None = None,
) -> dict[str, Any]:
    """Fill to/subject/body/attach on a tool call from a known draft.

    When the draft is complete (subject+body), those fields are locked, the
    model cannot overwrite them with a different invent. Confirm cards therefore
    show the message that will actually send. For two named inboxes, `to` is
    the next address not already sent this turn.
    """
    out = dict(args)
    if out.get("to"):
        out["to"] = strip_it_to_recipient(str(out.get("to") or ""))
    if draft is None:
        return out
    remaining = email_remaining(draft, already_sent)
    next_to = remaining[0] if remaining else draft.tool_to
    if next_to and not valid_address(repair_email_address(next_to)):
        next_to = draft.tool_to or next_to
    model_to = repair_email_address(str(out.get("to") or "").strip())
    intended = {a.lower() for a in draft.all_tos}
    sent = {s.lower() for s in (already_sent or set())}
    if (
        model_to
        and valid_address(model_to)
        and model_to.lower() in intended
        and model_to.lower() not in sent
    ):
        next_to = model_to
    if next_to:
        out["to"] = next_to
    if draft.complete:
        out["subject"] = draft.tool_subject
        out["body"] = draft.tool_body
        if draft.all_attach_paths:
            out["attach"] = ", ".join(draft.all_attach_paths)
        return out
    if not str(out.get("subject") or "").strip() and draft.subject:
        out["subject"] = draft.subject
    if not str(out.get("body") or "").strip() and draft.tool_body:
        out["body"] = draft.tool_body
    if draft.all_attach_paths and not str(
        out.get("attach") or out.get("path") or ""
    ).strip():
        out["attach"] = ", ".join(draft.all_attach_paths)
    return out


def draft_send_email_args(
    draft: EmailDraft, *, already_sent: set[str] | None = None
) -> dict[str, Any]:
    """Concrete send_email kwargs from a complete draft (for inject)."""
    return fill_send_email_args({}, draft, already_sent=already_sent)


def email_preflight_nudge(draft: EmailDraft) -> str:
    """System nudge with concrete args (still requires Allow)."""
    if draft.unresolved_named_to:
        who = draft.to.strip()
        return (
            "Intent preflight: the user wants to email "
            f'"{who}" but there is no email address in contacts for that name. '
            "Ask once for the email address (do not invent one, do not silently "
            "mail the user instead). Do not claim the email was sent."
        )
    tos = ", ".join(draft.all_tos) or draft.tool_to or "(user)"
    to = draft.tool_to or "(user)"
    if email_files_still_owed(draft):
        kinds = ", ".join(s.lstrip(".") for s in draft.wanted_suffixes)
        return (
            "Intent preflight: write the asked files with document first "
            f"({kinds}), then call send_email once to {tos} with attach= "
            "those paths comma-separated (markdown and PDF on the same "
            "message). Do not send until both files exist. "
            "The confirm card is the Allow step."
        )
    if draft.complete:
        attach = ""
        if draft.all_attach_paths:
            attach = f' attach="{ ", ".join(draft.all_attach_paths) }"'
        if len(draft.all_tos) > 1:
            return (
                "Intent preflight: send an email to each address now. Call "
                f"send_email once per address in order ({tos}) with the same "
                f'subject="{draft.tool_subject[:120]}" '
                f'body="{draft.tool_body[:300]}"{attach}. '
                "Do not drop a named inbox. Each send needs its own Allow."
            )
        return (
            "Intent preflight: send an email now. Call send_email immediately with "
            f'to="{to}" subject="{draft.tool_subject[:120]}" '
            f'body="{draft.tool_body[:300]}"{attach}. '
            "Do not re-ask for the subject or body. Do not only talk about sending. "
            "Do not web_search for contacts when the address is already literal. "
            "The confirm card is the Allow step."
        )
    missing: list[str] = []
    if not draft.body.strip() and not draft.all_attach_paths:
        missing.append("body")
    need = " and ".join(missing) if missing else "body"
    who = draft.to.strip() or "the recipient"
    return (
        "Intent preflight: the user wants to email "
        f'"{who}" but the {need} is still missing. '
        f"Ask once for the {need} only, or call send_email when you have it. "
        "Do not invent the subject or body."
    )


def email_force_call_notice(
    draft: EmailDraft, *, already_sent: set[str] | None = None
) -> str:
    """User-role nudge when the model tried to finish without calling send_email."""
    remaining = email_remaining(draft, already_sent)
    to = remaining[0] if remaining else (draft.tool_to or "(user)")
    extra = ""
    if len(remaining) > 1:
        extra = f" Then repeat for: {', '.join(remaining[1:])}."
    attach = ""
    if draft.all_attach_paths:
        attach = f' attach="{ ", ".join(draft.all_attach_paths) }"'
    return unfinished_call_notice(
        "send_email",
        (
            f'Call it now with to="{to}" subject="{draft.tool_subject[:120]}" '
            f'body="{draft.tool_body[:300]}"{attach}'
        ),
        extra=extra,
        after=(
            "Do not web_search. Chatting is not sending. "
            "The confirm card will ask the user to Allow."
        ),
    )
