"""Confirm-card body rendering for pending tool calls."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arelis.paths import display_path
from arelis.tools.safety import redact_secrets


def _tool_confirm(
    name: str,
    args: dict[str, Any],
    lookup: Callable[[str], Any] | None,
) -> str:
    """Card body from the tool, when it knows the file better than this table."""
    tool = (lookup or (lambda _n: None))(name)
    detail = getattr(tool, "confirm_detail", None)
    if not callable(detail):
        return ""
    try:
        return str(detail(args) or "").strip()
    except Exception:
        # A preview that throws must not take the Allow card down with it.
        return ""


def describe_call(
    name: str,
    args: dict[str, Any],
    *,
    lookup: Callable[[str], Any] | None = None,
    summarize: Callable[[str, dict[str, Any]], str] | None = None,
) -> str:
    """A fuller rendering of a pending call, for the confirm card.

    summarize_call is one line with every argument cut to 80 characters,
    which is right for a trace and wrong for an approval. An email is the
    case that breaks it: the recipient runs off the end and the body never
    appears at all, so there is nothing to actually approve.
    """
    if name == "send_email":
        from arelis.core.dash_filter import clean_dashes

        to = str(args.get("to") or "").strip() or "(you)"
        # Dash-clean and redact for the card only. Never write this back into
        # args: send_email.run already clean_dashes, and a redacted body would
        # go out as "[redacted]" after Allow.
        subject_raw = clean_dashes(str(args.get("subject") or "")).strip()
        body = clean_dashes(redact_secrets(str(args.get("body") or ""))).strip()
        subject = subject_raw or "(no subject)"
        attach = str(args.get("attach") or args.get("path") or "").strip()
        lines = [f"To:      {to}", f"Subject: {subject}"]
        if attach:
            lines.append(f"Attach:  {attach}")
        return "\n".join(lines) + f"\n\n{body}"
    if name == "send_sms":
        from arelis.core.dash_filter import clean_dashes
        from arelis.sms import format_sms_confirm

        to = str(args.get("to") or "").strip()
        # Card display only. prepare_body dash-cleans at send; redaction must
        # not rewrite the approved payload.
        body = clean_dashes(redact_secrets(str(args.get("body") or ""))).strip()
        # Prefer the tool's loader so tests (and any future alternate book)
        # match what send_sms will actually resolve.
        contacts = None
        sms_tool = (lookup or (lambda _n: None))(name)
        loader = getattr(sms_tool, "_load_contacts", None)
        if callable(loader):
            contacts = loader()
        return format_sms_confirm(to, body, contacts=contacts)
    if name == "contacts":
        action = str(args.get("action") or "").strip().lower() or "?"
        who = str(args.get("who") or args.get("id") or "").strip() or "(missing id)"
        if action == "remove":
            return f"Remove contact: {who}"
        lines = [f"Action:  {action}", f"Id/who:  {who}"]
        for label, key in (
            ("Name", "name"),
            ("Phone", "phone"),
            ("Aliases", "aliases"),
            ("Email", "email"),
        ):
            value = str(args.get(key) or "").strip()
            if value:
                lines.append(f"{label}:{' ' * (9 - len(label))}{value}")
        return "\n".join(lines)
    if name == "image":
        prompt = redact_secrets(str(args.get("prompt") or "")).strip() or "(no prompt)"
        return (
            "Make a picture on this PC. It uses the graphics card.\n\n"
            f"Prompt: {prompt}"
        )
    if name == "external_read":
        path = str(args.get("path") or "").strip() or "(path)"
        return (
            "Read-only access to a file outside the workspace roots "
            "for this session.\n\n"
            f"Path: {path}\n\n"
            "Arelis will not write or edit this path."
        )
    if name == "data_cell":
        raw_files = args.get("files") or []
        if isinstance(raw_files, str):
            names = [raw_files.strip()] if raw_files.strip() else []
        elif isinstance(raw_files, (list, tuple)):
            names = [str(item).strip() for item in raw_files if str(item).strip()]
        else:
            names = []
        shown = ", ".join(names) if names else "the named files"
        return (
            "Read data and save a chart or a table "
            "in the results folder.\n"
            f"Files: {shown}"
        )
    if name == "inbox":
        action = str(args.get("action") or "").strip().lower() or "list"
        if action == "delete":
            action = "trash"
        ids = str(args.get("id") or "").strip()
        folder = str(args.get("folder") or "").strip()
        lines = [f"Mailbox {action}"]
        if ids:
            lines.append(f"Id: {ids}")
        if folder:
            lines.append(f"Folder: {folder}")
        sender = str(args.get("sender") or "").strip()
        if sender:
            lines.append(f"From: {sender}")
        if action == "trash":
            lines.append("Goes to Trash (Gmail Bin), not gone forever.")
        return "\n".join(lines)
    if name == "document":
        tool = (lookup or (lambda _n: None))(name)
        preview = getattr(tool, "preview_path", None)
        dest = ""
        if callable(preview):
            try:
                dest = display_path(preview(args))
            except Exception:
                dest = ""
        title = str(args.get("title") or "").strip()
        fmt = str(args.get("format") or "").strip() or "file"
        lines = [
            f"Write a {fmt} you can open.",
            f"Lands in: {dest or 'the documents folder'}",
        ]
        if title:
            lines.append(f"Title: {title}")
        source = str(args.get("from_path") or "").strip()
        if source:
            lines.append(f"From: {source}")
        return "\n".join(lines)
    if name == "vision":
        path = str(args.get("path") or "").strip() or "(path)"
        question = str(args.get("question") or "").strip()
        lines = [
            "See local image (vision)",
            f"Path: {path}",
        ]
        if question:
            lines.append(f"Question: {question}")
        else:
            lines.append("Question: (default describe)")
        lines.append(
            "Unloads the chat model briefly, runs the VL model, then "
            "rewarms conversation. One still, seeing does not authorize "
            "sending or navigating."
        )
        return "\n".join(lines)
    if name == "browser":
        action = str(args.get("action") or "").strip().lower() or "?"
        which = str(args.get("browser") or "default").strip() or "default"
        lines = [
            f"Browser {action}",
            f"Browser: {which}",
        ]
        if args.get("private"):
            lines.append("Private: yes (Firefox)")
        for label, key in (
            ("URL", "url"),
            ("Target", "target"),
            ("Ref", "ref"),
            ("Text", "text"),
        ):
            value = str(args.get(key) or "").strip()
            if value:
                lines.append(f"{label}: {value}")
        if action == "open":
            lines.append("Shows this URL in Arelis Chrome (same tab, not a second copy).")
        if action == "scroll":
            lines.append("Scrolls the page or a snapshot ref into view.")
        if action == "press":
            lines.append("Presses a key in her Chrome (Enter, Escape, Tab, arrows).")
        if action == "select":
            lines.append("Picks a dropdown option (snapshot ref + option text).")
        if action == "wait":
            if any(
                str(args.get(key) or "").strip() for key in ("url", "text", "heading", "target")
            ):
                lines.append("Waits until the tab shows that URL or text (max 8s), then snapshots.")
            else:
                lines.append("Pauses briefly so the page can settle (max 8s).")
        if action == "click":
            lines.append(
                "Clicks immediately in her Chrome and returns a snapshot of "
                "the page. text= is the visible label; nth=1 is the first result."
            )
        if action == "type":
            lines.append(
                "Types into a non-secret field. into= is the field label "
                "(search, email). She does not type passwords."
            )
        if action == "back":
            lines.append("Goes back one page in her Chrome. The tab stays.")
        if action == "forward":
            lines.append("Goes forward one page in her Chrome.")
        if action == "reload":
            lines.append("Reloads the current tab.")
        if action == "find":
            lines.append("Lists visible controls matching the text. Does not click.")
        if action == "tabs":
            tab = str(args.get("tab") or "").strip().lower()
            if tab == "new":
                lines.append("Opens a new tab in her Chrome.")
            elif tab == "close":
                lines.append("Closes the current tab. The window stays.")
        if action == "navigate":
            lines.append(
                "Navigates a controlled browser tab. If the browser is open "
                "without debugging, may restart it with control."
            )
        if action == "relaunch":
            lines.append(
                "This will close and restart the browser with control enabled "
                "(session restore when supported)."
            )
            if str(args.get("url") or args.get("target") or "").strip():
                lines.append("Then open the URL/target above.")
        if action == "screenshot":
            lines.append(
                "Saves a PNG under outputs/images/. Describe it with vision "
                "in a follow-up call (not automatic)."
            )
            if args.get("full_page"):
                lines.append("Full page: yes")
        if action == "read":
            lines.append("Reads compact text of the tab she is on (not a web scrape).")
        if action == "maps":
            dest = str(args.get("destination") or args.get("url") or "").strip()
            if dest:
                lines.append(f"Destination: {dest}")
            lines.append(
                "Opens Google Maps directions in her Chrome and returns a phone link you can text."
            )
        if action == "search":
            query = str(args.get("query") or args.get("text") or "").strip()
            site = str(args.get("site") or "google").strip() or "google"
            if query:
                lines.append(f"Query: {query}")
            lines.append(f"Site: {site}")
            lines.append(
                "Opens search results in her Chrome. Add to cart is fine; "
                "stop before Checkout / Pay."
            )
        if action == "reserve":
            from arelis.browser.reserve import (
                normalize_date,
                normalize_reserve_site,
                normalize_time,
                party_cap_note,
                resolve_party,
                spoken_date,
                spoken_time,
            )

            place = str(
                args.get("place") or args.get("query") or args.get("destination") or ""
            ).strip()
            if place:
                lines.append(f"Place: {place}")
            lines.append(f"Party: {resolve_party(args.get('party'), args.get('covers'))}")
            raw_date = str(args.get("date") or "").strip()
            raw_time = str(args.get("time") or "").strip()
            day = normalize_date(raw_date) if raw_date else None
            clock = normalize_time(raw_time) if raw_time else None
            if day:
                said = spoken_date(day)
                if said:
                    lines.append(f"Date: {said}")
                else:
                    lines.append(
                        "I couldn't read the date, so pick it on the booking page."
                    )
            elif raw_date:
                lines.append(
                    "I couldn't read the date, so pick it on the booking page."
                )
            if clock:
                said_time = spoken_time(clock)
                if said_time:
                    lines.append(f"Time: {said_time}")
            elif raw_time:
                lines.append("I need a real time before that booking link can include one.")
            note = party_cap_note(args.get("party"), args.get("covers"))
            if note:
                lines.append(note)
            site_key = normalize_reserve_site(str(args.get("site") or "opentable"))
            site_name = {"opentable": "OpenTable", "resy": "Resy", "google": "Google"}[
                site_key
            ]
            lines.append(f"Opens {site_name}. You click Book when the page is ready.")
        return "\n".join(lines)
    if name == "desktop":
        action = str(args.get("action") or "").strip().lower() or "?"
        lines = [f"Desk {action}"]
        for label, key in (
            ("Target", "target"),
            ("Ref", "ref"),
            ("Text", "text"),
            ("Into", "into"),
            ("Key", "key"),
            ("Keys", "keys"),
        ):
            value = str(args.get(key) or "").strip()
            if value:
                lines.append(f"{label}: {value}")
        if action == "open":
            lines.append(
                "Opens or focuses that app on your Windows session. "
                "Not a shell. Raw .exe paths are refused."
            )
        if action == "type":
            lines.append("Types into the focused window. She does not type passwords.")
        if action == "click":
            lines.append("Clicks a named control, or x,y after screenshot then vision.")
        return "\n".join(lines)
    if name == "clipboard":
        if str(args.get("action") or "").strip().lower() == "write":
            text = str(args.get("text") or "")
            lines = ["Replace the clipboard contents"]
            if text:
                preview = " ".join(text.split())[:120]
                lines.append(f"Copy: {preview}")
            lines.append("Whatever is currently copied will be lost.")
            return "\n".join(lines)
        return (
            "Read system clipboard text\n"
            "May include passwords or private notes, only if you "
            "intend to share what is currently copied."
        )
    if name == "ocr":
        action = str(args.get("action") or "").strip().lower() or "text"
        if action == "screen":
            return (
                "Capture primary screen and OCR with local Tesseract (CPU)\n"
                "Saves a PNG under outputs/images/, then extracts text."
            )
        path = str(args.get("path") or "").strip() or "?"
        return (
            f"OCR local image (Tesseract CPU)\nPath: {path}\n"
            "One still, seeing does not authorize sending or navigating."
        )
    if name == "agenda":
        action = str(args.get("action") or "").strip().lower() or "?"
        provider = str(args.get("provider") or "").strip().lower() or "?"
        lines = [
            f"Calendar {action}",
            f"Provider: {provider}",
        ]
        if action == "sync" and provider == "ics":
            lines.append(
                "Download calendar.ics_url from secrets into the local "
                "ICS file (overwrites tools.briefing.calendar_path)."
            )
            return "\n".join(lines)
        for label, key in (
            ("Title", "summary"),
            ("Start", "start"),
            ("End", "end"),
            ("Keep", "keep"),
            ("Event id", "event_id"),
            ("Location", "location"),
        ):
            value = str(args.get(key) or "").strip()
            if value:
                lines.append(f"{label}: {value}")
        if args.get("all_day"):
            lines.append("All-day: yes")
        return "\n".join(lines)
    if name == "tasks":
        action = str(args.get("action") or "").strip().lower() or "?"
        if action == "remove":
            return f"Remove task #{args.get('id') or '?'}"
        if action == "done":
            return f"Mark task #{args.get('id') or '?'} done"
        if action == "reopen":
            return f"Reopen task #{args.get('id') or '?'}"
        if action == "attach":
            return f"Attach task #{args.get('id') or '?'} → goal #{args.get('goal_id') or '?'}"
        if action == "detach":
            return f"Detach task #{args.get('id') or '?'} from goal"
        lines = [f"Action:  {action}"]
        title = str(args.get("title") or "").strip()
        if title:
            lines.append(f"Title:   {title}")
        due = str(args.get("due") or "").strip()
        if due:
            lines.append(f"Due:     {due}")
        tid = args.get("id")
        if tid is not None and str(tid).strip() != "":
            lines.append(f"Id:      {tid}")
        gid = args.get("goal_id")
        if gid is not None and str(gid).strip() != "":
            lines.append(f"Goal:    #{gid}")
        return "\n".join(lines)
    if name == "goals":
        action = str(args.get("action") or "").strip().lower() or "?"
        verbs = {
            "remove": "Hard-remove goal",
            "done": "Mark goal done",
            "pause": "Pause goal",
            "resume": "Resume goal",
            "drop": "Drop goal (soft abandon)",
            "add": "Add goal",
            "update": "Update goal",
        }
        head = verbs.get(action, f"Goal {action}")
        lines = [head]
        tid = args.get("id")
        if tid is not None and str(tid).strip() != "":
            lines.append(f"Id:      {tid}")
        title = str(args.get("title") or "").strip()
        if title:
            lines.append(f"Title:   {title}")
        kind = str(args.get("kind") or "").strip()
        if kind:
            lines.append(f"Kind:    {kind}")
        horizon = str(args.get("horizon") or "").strip()
        if horizon:
            lines.append(f"Horizon: {horizon}")
        return "\n".join(lines)
    if name == "run_script":
        rendered = _tool_confirm(name, args, lookup)
        if rendered:
            return rendered
        path = str(args.get("path") or "").strip() or "(path)"
        extra = args.get("args")
        lines = [
            "Run this program",
            "This process runs as you. It can touch the rest of the disk.",
            f"Path: {path}",
        ]
        if extra:
            lines.append(f"Args: {extra}")
        return "\n".join(lines)
    if name == "run_task":
        rendered = _tool_confirm(name, args, lookup)
        if rendered:
            return rendered
        task = str(args.get("name") or "").strip() or "(name)"
        return (
            f"Run {task}\n"
            "This process runs as you. It can touch the rest of the disk."
        )
    if name == "workspace":
        rendered = _tool_confirm(name, args, lookup)
        if rendered:
            return rendered
        action = str(args.get("action") or "").strip().lower() or "?"
        path = str(args.get("path") or "").strip() or "(path)"
        lines = [f"Workspace {action}", f"Path: {path}"]
        if action in {"write", "edit"}:
            content = redact_secrets(
                str(args.get("content") or args.get("new") or args.get("new_text") or "")
            )
            if not content.strip():
                lines.append("Content: (empty)")
            else:
                preview = content if len(content) <= 1200 else content[:1199] + "…"
                lines.append("")
                lines.append(preview)
        return "\n".join(lines)
    if summarize is not None:
        return summarize(name, args)
    return f"{name}()"
