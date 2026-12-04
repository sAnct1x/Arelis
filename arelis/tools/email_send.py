from __future__ import annotations

from pathlib import Path
from typing import Any

from arelis.mail import MailAccount, Mailer, explain_smtp_error, valid_address
from arelis.tools.base import ToolResult


class SendEmailTool:
    """Send mail to anyone, once the user has approved this particular message.

    There is no recipient allowlist, deliberately. The boundary that keeps a
    scraped page or an injected email from mailing a stranger is capability,
    not configuration: this tool is only registered when a person is present to
    read the confirm card, and the scheduled job runner never registers it at
    all -- it mails the answer itself, to an address fixed when the job was
    created.
    """

    name = "send_email"
    description = (
        "Send an email. Use this when the user asks you to email something, "
        "to them or to anyone else. Leave `to` empty to send it to the user. "
        "Optional `attach` is one path or several comma-separated paths "
        "(markdown and PDF on the same send). "
        "The user sees and approves every message before it goes."
    )
    risk = "side_effect"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "to": {
                "type": "string",
                "description": "Recipient address. Omit to send to the user.",
            },
            "subject": {"type": "string", "description": "Subject line"},
            "body": {
                "type": "string",
                "description": "Message body. Markdown is fine and renders.",
            },
            "attach": {
                "type": "string",
                "description": (
                    "Optional path or comma-separated paths to attach "
                    "(PDF, markdown, image, …). One send can carry both files. "
                    "Only use paths the user named or that were Allowed for read."
                ),
            },
            "path": {
                "type": "string",
                "description": "Alias for attach.",
            },
        },
        "required": ["subject", "body"],
    }

    def __init__(
        self,
        account: MailAccount,
        mailer: Mailer,
        workspace: Any = None,
        contacts_loader: Any = None,
    ) -> None:
        self.account = account
        self.mailer = mailer
        self.workspace = workspace
        self._load_contacts = contacts_loader

    async def run(self, **kwargs: Any) -> ToolResult:
        from arelis.core.dash_filter import clean_dashes

        subject = clean_dashes(str(kwargs.get("subject") or "")).strip()
        body_raw = (
            kwargs.get("body")
            or kwargs.get("text")
            or kwargs.get("message")
            or kwargs.get("content")
            or ""
        )
        body = clean_dashes(str(body_raw)).strip()
        raw_attach = (
            kwargs.get("attach")
            if kwargs.get("attach") not in (None, "")
            else kwargs.get("path")
        )
        if raw_attach in (None, "") and kwargs.get("attachments") not in (None, ""):
            raw_attach = kwargs.get("attachments")
        if isinstance(raw_attach, (list, tuple)):
            attach_raw = ", ".join(str(p).strip() for p in raw_attach if str(p).strip())
        else:
            attach_raw = str(raw_attach or "").strip()
        if not body and not attach_raw:
            return ToolResult(
                ok=False,
                output="[fail:send_email] Missing body. Do not claim the email was sent.",
            )
        if not subject:
            subject = (
                Path(attach_raw).name if attach_raw else "A message from Arelis"
            )
        if not body and attach_raw:
            body = f"Please see the attached file ({Path(attach_raw).name})."

        from arelis.contacts import load_contacts, resolve_contact
        from arelis.core.email_complete import (
            _SELF_TO,
            repair_email_address,
            strip_it_to_recipient,
        )

        requested = repair_email_address(
            strip_it_to_recipient(str(kwargs.get("to") or ""))
        )
        if requested and requested.lower() not in _SELF_TO:
            if not valid_address(requested):
                loader = self._load_contacts or load_contacts
                contact = resolve_contact(requested, loader())
                if contact is not None:
                    addr = str(contact.email or "").strip()
                    if valid_address(addr):
                        to = addr
                    else:
                        label = contact.display_name or contact.alias
                        return ToolResult(
                            ok=False,
                            output=(
                                f"[fail:send_email] Contact {label!r} has no email "
                                "address saved. Ask the user for their email. "
                                "Do not claim the email was sent."
                            ),
                        )
                else:
                    to = requested
            else:
                to = requested
        else:
            to = self.account.recipient("")
        if not valid_address(to):
            return ToolResult(
                ok=False,
                output=(
                    f"[fail:send_email] {to!r} is not a usable email address. "
                    "Ask the user for the address rather than guessing one. "
                    "Do not claim the email was sent."
                ),
            )

        attachments: list[Path] = []
        if attach_raw:
            from arelis.core.email_complete import (
                resolve_attach_path,
                split_attach_args,
            )

            chunks = split_attach_args(attach_raw) or [attach_raw]
            for chunk in chunks:
                resolved = resolve_attach_path(chunk, workspace=self.workspace)
                if not resolved:
                    return ToolResult(
                        ok=False,
                        output=(
                            f"[fail:send_email] Attachment not allowed: {chunk}. "
                            "Use a workspace file, a staged drop, or a Downloads "
                            "basename. Do not claim the email was sent."
                        ),
                    )
                path = Path(resolved)
                if not path.is_file():
                    return ToolResult(
                        ok=False,
                        output=(
                            f"[fail:send_email] Attachment not found: {chunk}. "
                            "Ask for a workspace or Downloads file that exists "
                            "(or re-attach the file). Do not claim the email was sent."
                        ),
                    )
                attachments.append(path)

        try:
            message_id = await self.mailer.send_async(
                to=to,
                subject=subject,
                body=body,
                attachments=attachments or None,
            )
        except Exception as exc:
            return ToolResult(
                ok=False,
                output=(
                    f"[fail:send_email] {explain_smtp_error(exc)} "
                    "Do not claim the email was sent."
                ),
            )

        note = ""
        if attachments:
            names = ", ".join(p.name for p in attachments)
            label = "Attachments" if len(attachments) > 1 else "Attachment"
            note = f" {label}: {names}."
        return ToolResult(
            ok=True,
            output=f"Sent email to {to}.{note}",
            data={
                "to": to,
                "subject": subject,
                "message_id": message_id,
                "attach": ", ".join(str(p) for p in attachments),
                "attachments": [str(p) for p in attachments],
            },
        )
