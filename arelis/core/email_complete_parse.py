"""Utterance and subject/body follow-up parsing for email_complete."""

from __future__ import annotations

import re

from arelis.core.email_complete_schedule import looks_like_scheduled_send
from arelis.core.email_complete_types import (
    _ABOUT_SUBJECT,
    _BODY_ONLY,
    _COMPOSE_INSTRUCTION,
    _DEFAULT_TEST_BODY,
    _EMAIL_FILE_TO,
    _EMAIL_SEND,
    _EMAIL_SEND_FOLLOWUP,
    _EMAIL_VERB,
    _MEDIA_ATTACH_CUE,
    _NAMED_BODY_LEAD,
    _NAMED_SUBJECT_MARK,
    _NOT_A_BODY,
    _PLAIN_SUBJECT_BODY,
    _QUOTED_SUBJECT_BODY,
    _QUOTED_SUBJECT_TAIL,
    _SELF_TO,
    _SKIP_TO,
    _SUBJECT_BODY_LINE,
    _TITLED_SUBJECT_LEAD,
    _WITH_SUBJECT,
    EmailDraft,
    _clean_text,
    _clean_to,
    _extract_file_path,
    named_address_in_text,
    named_addresses_in_text,
    strip_it_to_recipient,
)
from arelis.core.intent_catalog import first_unnegated
from arelis.mail import valid_address


def _clean_subject(raw: str) -> str:
    return _clean_text(raw).strip().rstrip(".,!;:").strip()


def _clean_named_body(raw: str) -> str:
    """Drop the instruction wrapper. Keep the words that belong in the mail."""
    text = (raw or "").strip().strip(",")
    for _ in range(3):
        nxt = _NAMED_BODY_LEAD.sub("", text, count=1).strip()
        if nxt == text:
            break
        text = nxt
    return _clean_text(text).strip()


def _split_named_subject(fragment: str) -> tuple[str, str] | None:
    """Pull a named subject out of a compose remainder. None when unnamed.

    The default subject stays the caller's job. This only fires when they
    actually named one: with the subject X, subject: X, titled X, or a
    quoted with subject "X". Everything after that name is the body.
    """
    raw = fragment or ""
    mark = _NAMED_SUBJECT_MARK.search(raw)
    titled = _TITLED_SUBJECT_LEAD.match(raw)
    if mark is None and titled is None:
        return None
    if mark is not None and (titled is None or mark.start() < titled.start()):
        end = mark.end()
    elif titled is not None:
        end = titled.end()
    else:
        return None
    tail = raw[end:].strip()
    if not tail:
        return None
    quoted = _QUOTED_SUBJECT_TAIL.match(tail)
    if quoted:
        subject = _clean_subject(quoted.group("subject") or "")
        body = _clean_named_body(quoted.group("body") or "")
        if not subject:
            return None
        return subject, body
    split = _PLAIN_SUBJECT_BODY.match(tail)
    if split:
        subject = _clean_subject(split.group("subject") or "")
        body = _clean_named_body(split.group("body") or "")
        if subject:
            return subject, body
    subject = _clean_subject(tail)
    if not subject:
        return None
    return subject, ""


def _rest_after_addresses(raw: str, addrs: list[str]) -> str:
    if not addrs:
        return ""
    last = addrs[-1]
    idx = raw.lower().rfind(last.lower())
    if idx < 0:
        return ""
    return raw[idx + len(last) :]


def _normalize_compose_body(body: str) -> str:
    text = _clean_text(body)
    if _NOT_A_BODY.match(text):
        return ""
    if _looks_like_compose_instruction(text):
        return _DEFAULT_TEST_BODY
    return text


def _looks_like_compose_instruction(text: str) -> bool:
    raw = (text or "").strip(" ,.;")
    if not raw:
        return False
    return bool(_COMPOSE_INSTRUCTION.match(raw))


def parse_email_utterance(text: str) -> EmailDraft | None:
    """Parse a single user utterance into an email draft (maybe incomplete)."""
    raw = (text or "").strip()
    if not raw:
        return None
    if looks_like_scheduled_send(raw):
        return None
    attach = _extract_file_path(raw)

    # Prefer literal "email … to user@host" when a file/path/media cue is present,
    # otherwise fall through to the normal compose parser.
    # A send verb after "don't" / "no need to" / "why did you" in the same
    # clause is a decline or a complaint, never a draft.
    file_to = first_unnegated(_EMAIL_FILE_TO, raw)
    if file_to and valid_address(file_to.group("to") or ""):
        has_file_cue = bool(attach) or bool(_MEDIA_ATTACH_CUE.search(raw))
        if has_file_cue:
            to_addr = _clean_to(file_to.group("to") or "")
            body = ""
            subject = ""
            named_pair = _split_named_subject(raw)
            if named_pair:
                subject, named_body = named_pair
                if named_body:
                    body = named_body
            if attach and not body:
                from pathlib import Path

                body = f"Please see the attached file ({Path(attach).name})."
            elif _MEDIA_ATTACH_CUE.search(raw) and not body:
                body = "Please see the attached file."
            return EmailDraft(
                to=to_addr,
                subject=subject,
                body=body,
                source="current",
                attach_path=attach,
            )

    match = first_unnegated(_EMAIL_SEND, raw)
    if not match and (_EMAIL_SEND.search(raw) or _EMAIL_FILE_TO.search(raw)):
        # Only declined verbs: do not fall back to a named address either.
        return None
    to = ""
    if not match:
        named_addr = named_address_in_text(raw)
        if named_addr and (
            _EMAIL_VERB.search(raw)
            or _EMAIL_SEND_FOLLOWUP.search(raw)
            or _MEDIA_ATTACH_CUE.search(raw)
        ):
            to = named_addr
        else:
            return None
    else:
        to = _clean_to(match.group("to") or "")
    addrs = named_addresses_in_text(raw)
    named_addr = addrs[0] if addrs else ""
    if named_addr:
        to = named_addr
    to = strip_it_to_recipient(to)
    first = to.split()[0].lower() if to else ""
    if not to or first in _SKIP_TO:
        # "Email that image to addr…" without a media match above, recover the
        # literal address so we do not invent a name-shaped recipient.
        addr_m = re.search(
            r"(?i)\b(?P<to>[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b",
            raw,
        )
        if addr_m and valid_address(addr_m.group("to") or "") and _EMAIL_VERB.search(
            raw
        ):
            to_addr = _clean_to(addr_m.group("to") or "")
            subject = ""
            body = ""
            quoted_early = _QUOTED_SUBJECT_BODY.search(raw)
            if quoted_early:
                return EmailDraft(
                    to=to_addr,
                    subject=_clean_text(quoted_early.group("subject") or ""),
                    body=_clean_text(quoted_early.group("body") or ""),
                    source="current",
                    attach_path=attach,
                )
            named_pair = _split_named_subject(raw)
            if named_pair:
                subject, body = named_pair
            else:
                after = raw[addr_m.end() :]
                body_only = _BODY_ONLY.match(after)
                if body_only:
                    body = _clean_text(body_only.group("body") or "")
            if attach and not body:
                from pathlib import Path

                body = f"Please see the attached file ({Path(attach).name})."
            elif _MEDIA_ATTACH_CUE.search(raw) and not body:
                body = "Please see the attached file."
            return EmailDraft(
                to=to_addr,
                subject=subject,
                body=body,
                source="current",
                attach_path=attach,
            )
        return None
    # "email a file …", "a" / "file" must not become the recipient.
    if first in {"a", "an", "the", "file", "pdf", "document", "attachment"}:
        return None
    if first in _SELF_TO and not named_addr:
        to = "me"
    rest = (match.group("rest") if match else "") or ""
    if addrs:
        after_last = _rest_after_addresses(raw, addrs)
        if after_last.strip():
            rest = after_last
    elif not rest and named_addr:
        after_split = raw.split(named_addr, 1)
        rest = after_split[1] if len(after_split) > 1 else ""
    subject = ""
    body = ""
    explicit_body = False
    quoted = _QUOTED_SUBJECT_BODY.search(raw)
    if quoted:
        subject = _clean_text(quoted.group("subject") or "")
        body = _clean_text(quoted.group("body") or "")
        if attach and not body:
            from pathlib import Path

            body = f"Please see the attached file ({Path(attach).name})."
        recips = tuple(addrs) if addrs else ((to,) if to else ())
        return EmailDraft(
            to=to,
            subject=subject,
            body=body,
            source="current",
            attach_path=attach,
            recipients=recips,
        )
    # "subject: test, body: hello", must not treat "body:" as subject colon.
    inline = re.match(
        r"(?i)^\s*subject\s*[:=]\s*(?P<subject>.+?)\s*,?\s+"
        r"body\s*[:=]\s*(?P<body>.+)$",
        rest,
    )
    if inline:
        subject = _clean_text(inline.group("subject") or "")
        body = _clean_text(inline.group("body") or "")
        explicit_body = True
    else:
        named_pair = _split_named_subject(rest)
        if named_pair:
            subject, body = named_pair
            if body:
                explicit_body = True
        else:
            about = _ABOUT_SUBJECT.match(rest)
            if about:
                payload = (about.group("rest") or "").strip()
                explicit_body = True
                # "about Dinner plans: See you at 7" → subject / body on first colon.
                if ":" in payload and not re.search(r"(?i)\bbody\s*[:=]", payload):
                    left, right = payload.split(":", 1)
                    subject = _clean_text(left)
                    body = _clean_text(right)
                else:
                    # "email Sarah about the trip this weekend", no colon used to
                    # leave body empty so force never fired until a second ask.
                    # Use the about-clause as body; short subject from the lead.
                    body = _clean_text(payload)
                    words = body.split()
                    subject = " ".join(words[:6]) if words else "Message"
                    if len(words) > 6:
                        subject = subject.rstrip(",.;:") + "…"
            else:
                with_subj = _WITH_SUBJECT.match(rest)
                if with_subj:
                    subject = _clean_text(with_subj.group("subject") or "")
                else:
                    body_only = _BODY_ONLY.match(rest)
                    if body_only:
                        body = _clean_text(body_only.group("body") or "")
                        if re.match(r"(?i)^\s*(?:that|saying)\b", rest):
                            explicit_body = True
                    elif rest.strip():
                        # Trailing text without a clear marker, treat as body when short.
                        # Drop a trailing path from the body when we already captured it.
                        body = _clean_text(rest)
                        if attach and attach in body:
                            body = body.replace(attach, "").strip(" \t\"'")
    if attach and not body:
        from pathlib import Path

        body = f"Please see the attached file ({Path(attach).name})."
    if not explicit_body:
        body = _normalize_compose_body(body)
    recips = tuple(addrs) if addrs else ((to,) if to else ())
    return EmailDraft(
        to=to,
        subject=subject,
        body=body,
        source="current",
        attach_path=attach,
        recipients=recips,
    )


def parse_subject_body_followup(text: str) -> tuple[str, str] | None:
    """Parse 'subject: X body: Y' style follow-ups (subject optional)."""
    raw = (text or "").strip()
    if not raw:
        return None
    match = _SUBJECT_BODY_LINE.match(raw)
    if not match:
        return None
    body = _clean_text(match.group("body") or "")
    if not body:
        return None
    subject = _clean_text(match.group("subject") or "")
    return subject, body
