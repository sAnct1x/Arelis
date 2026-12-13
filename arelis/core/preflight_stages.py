"""Intent detection stages and vision/compose/schedule helpers for preflight."""

from __future__ import annotations

import re
from typing import Any

from arelis.attachments import (
    continue_prior_attachment_ask,
    is_short_affirmation,
    split_attachments_turn,
    wants_image_edit,
    wants_image_text,
)
from arelis.core.agenda_complete import (
    agenda_preflight_nudge,
    agenda_read_action,
    complete_agenda_draft,
    looks_like_calendar_close,
    looks_like_calendar_create,
    looks_like_calendar_delete,
    looks_like_calendar_open,
    looks_like_calendar_read,
)
from arelis.core.email_complete import looks_like_scheduled_send
from arelis.core.image_refs import (
    CAMERA_FRESH_S,
    latest_camera_image_file,
    latest_generated_image_path,
)
from arelis.core.intent_catalog import (
    AUTO_HINTS,
    BROWSER_CART,
    BROWSER_FIRST,
    BROWSER_MAPS,
    BROWSER_MAPS_SEND,
    BROWSER_READ,
    BROWSER_RESERVE,
    BROWSER_SEARCH,
    DOC_ASK,
    INBOX,
    IntentHint,
    corrects_a_path,
    first_unnegated,
    inspect_preflight_nudge,
    mentions_tabular_data,
)
from arelis.core.look import classify_look, look_preflight_nudge
from arelis.core.preflight_browser import (
    _BROWSER,
    _BROWSER_SCREENSHOT,
    looks_like_browser_click_signin,
    looks_like_desktop_ask,
    looks_like_desktop_look,
)
from arelis.core.sms_complete import (
    looks_like_image_gen,
    looks_like_workspace_write,
)
from arelis.core.tile_complete import match_tile_intent

_EMAIL_SEND_VERB = re.compile(
    r"(?i)^\s*(?:e-?mail|send\s+(?:an?\s+)?(?:e-?mail|mail)|"
    r"compose\s+(?:an?\s+)?(?:e-?mail|mail)|"
    r"send\s+(?:the\s+)?(?:e-?mail|mail|it))\b"
)

_GRAPH_ASK = re.compile(
    r"(?i)\b(?:show|make|draw|plot)\s+(?:me\s+)?(?:a\s+)?(?:graph|plot|chart)\b"
)


def _skip_compose_for_other_work(raw: str) -> bool:
    """True when this turn is plot/weather/files/catalog/tasks/math, not mail."""
    from arelis.core.other_work import looks_like_other_work

    return looks_like_other_work(raw) or bool(_GRAPH_ASK.search(raw or ""))


_EXPLICIT_SMS_VERB = re.compile(
    r"(?i)^\s*(?:text|sms|txt|send\s+(?:a\s+)?(?:text|sms|message))\b"
)

# See one local image (VL), not Comfy generate.
# "analyze" is in here because it is the word the user actually says for this,
# "analyze the picture I sent you", and it used to route nowhere. It is also the
# name of the table tool, so an image ask reached a pandas reader that answers
# "Unsupported file type: .png". The verb only counts next to an image noun, which
# leaves "analyze sales.csv" with the table tool where it belongs.
_VISION = re.compile(
    r"(?i)\b("
    r"(?:what(?:'s|\s+is)\s+in|describe|look\s+at|analys?[ez]e?|analyz)\s+"
    r"(?:(?:this|the|that|your|my)\s+)?"
    r"(?:image|screenshot|screen\s+shot|photo|photograph|diagram|picture|pic)|"
    r"(?:describe|look\s+at)\s+(?:(?:this|the|that)\s+)?"
    r"(?:image|picture|photo|puppy).{0,40}"
    r"(?:you\s+)?(?:just\s+)?(?:generated|made|created|drew|saved)|"
    r"(?:answer|solve|do)\s+(?:the\s+)?(?:question|problem)\s+"
    r"in\s+(?:this|the|that)\s+(?:photo|image|picture|screenshot)|"
    r"(?:question|problem)\s+in\s+(?:this|the|that)\s+"
    r"(?:photo|image|picture|screenshot)|"
    r"outputs[/\\]images[/\\]\S+\.(?:png|jpe?g|webp|gif)"
    r")\b"
)


def _turn_ask(raw: str) -> str:
    """User ask with the attachments boilerplate stripped, when present."""
    _block, ask = split_attachments_turn(raw or "")
    return (ask or raw or "").strip() or (raw or "")


_DATA_CELL_NUDGE = (
    "Intent preflight: this question is about a data file. "
    "Call data_cell, not weather, not analyze, not plot, not workspace. "
    'files= the file names. code calls read_table("name.csv") or '
    'read_fits("name.fits"). The argument is name, not path. '
    "read_fits returns header, shape, and columns. "
    'A chart is save_png(fig, "chart.png"). print the answer.'
)


def _detect_catalog_and_file_hints(
    raw: str, history: list[Any] | None, offered: bool
) -> list[IntentHint]:
    """Emit catalog auto-hints, inspect path nudges, analyze, and DOC_ASK."""
    hints: list[IntentHint] = []
    for item in AUTO_HINTS:
        if item.kind == "weather":
            from arelis.core.intent_catalog import weather_intent_matches

            if weather_intent_matches(raw, data_cell=offered):
                hints.append(item.to_hint())
            continue
        if item.kind == "recall":
            from arelis.core.intent_catalog import looks_like_recall_utterance

            if looks_like_recall_utterance(raw):
                hints.append(item.to_hint())
            continue
        if item.matches(raw):
            hints.append(item.to_hint())
    if any(h.kind == "research" for h in hints):
        hints = [h for h in hints if h.kind != "weather"]

    # Catalog owns the matcher and the nudge template. Stamp the mapped path.
    if any(h.kind == "inspect" for h in hints):
        named = inspect_preflight_nudge(raw)
        hints = [
            IntentHint(
                kind="inspect",
                expected_tools=("workspace",),
                nudge=named,
            )
            if h.kind == "inspect"
            else h
            for h in hints
            if h.kind != "research"
        ]

    if mentions_tabular_data(raw):
        from arelis.core.email_complete import looks_like_compose_email

        if not looks_like_compose_email(raw) and not corrects_a_path(raw):
            from arelis.core.document_refs import latest_document_path, resolve_drop_file

            table_path = latest_document_path(history) or resolve_drop_file(
                raw,
                suffixes={".csv", ".tsv", ".tab", ".xlsx", ".xls", ".json"},
            )
            path_bit = f" Use path={table_path}." if table_path else ""
            hints.append(
                IntentHint(
                    kind="analyze",
                    expected_tools=("analyze",),
                    nudge=(
                        "Intent preflight: this message refers to a local table "
                        "(csv/xlsx/tsv or a path-like file). Call the analyze tool "
                        "with the path (action=summary unless they asked for head "
                        "or describe)."
                        f"{path_bit} The shared drop tray is outputs/documents/. "
                        "Do not invent row counts or column stats, "
                        "and do not ask permission in chat."
                    ),
                )
            )

    # Only the narrow ask pattern forces doc_extract. The DOCS spec also matches a
    # bare mention of "pdf", which turns up in "email me the pdf" and "save it as
    # a pdf", neither is a request to read one, so that half stays a hint to the
    # subset rather than an expected call.
    if DOC_ASK.search(raw):
        hints.append(
            IntentHint(
                kind="docs",
                expected_tools=("doc_extract",),
                # The closing clause is not boilerplate. Written without it, this
                # nudge routed correctly and the 7B still answered in prose three
                # times out of three, it hedged about needing access instead of
                # calling. Every sibling nudge in this file ends the same way.
                nudge=(
                    "Intent preflight: this message asks about the contents of a "
                    "document. Call doc_extract now with the path. Do not call "
                    "analyze, that reads spreadsheets only, and do not quote the "
                    "document before the tool returns. Prefer the newest PDF in "
                    "outputs/documents/ that you wrote this session, not an older "
                    "file from another chat. Allow still applies, do "
                    "not ask permission in chat."
                ),
            )
        )
    return hints


def _detect_browser_and_desktop_hints(
    raw: str, history: list[Any] | None
) -> list[IntentHint]:
    """Emit desktop_look, browser_*, and desktop hints (mutually exclusive chain)."""
    hints: list[IntentHint] = []
    if looks_like_desktop_look(raw, history=history):
        from arelis.desktop.observe import look_needles

        needles = look_needles(raw)
        find_bit = f" find={needles[0]}." if needles else ""
        hints.append(
            IntentHint(
                kind="desktop_look",
                expected_tools=("desktop",),
                nudge=(
                    "Intent preflight: they want you to see something on a "
                    "monitor or window on this PC, a book, a problem, a "
                    "paragraph, not the webcam and not her Chrome. Call "
                    "desktop(action=screenshot, target=1|left|the window "
                    f"title).{find_bit} That grab already reads the text. "
                    "Answer from it. Call vision only for a diagram. Do not "
                    "invent the page. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif _BROWSER_SCREENSHOT.search(raw):
        hints.append(
            IntentHint(
                kind="browser_vision",
                expected_tools=("browser", "vision"),
                nudge=(
                    "Intent preflight: this message asks to see what is on the "
                    "open browser page. Call browser(action=screenshot) first, "
                    "then vision with the Saved path from that result. Do not "
                    "invent pixel contents. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif BROWSER_MAPS.search(raw):
        send = bool(BROWSER_MAPS_SEND.search(raw))
        hints.append(
            IntentHint(
                kind="browser_maps",
                expected_tools=("browser", "send_sms") if send else ("browser",),
                nudge=(
                    "Intent preflight: this message asks for directions. Call "
                    "browser(action=maps, destination=the place). That opens "
                    "Google Maps in her window and returns a phone link. "
                    + (
                        "They asked to text it, then send_sms to me/myself "
                        "with that phone link. "
                        if send
                        else "Only call send_sms if they asked to text the link. "
                    )
                    + "Do not scrape. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif BROWSER_RESERVE.search(raw):
        hints.append(
            IntentHint(
                kind="browser_reserve",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to book a table. Call "
                    "browser(action=reserve, place=the restaurant, date=YYYY-MM-DD, "
                    "time=7pm, party=2, site=opentable). That opens the search "
                    "with party/date/time in the URL. Do not scrape. Type remaining "
                    "non-secret fields after they pick a time. Never click Book / "
                    "Reserve / Confirm, that is their turn. Allow still applies, "
                    "do not ask permission in chat."
                ),
            )
        )
    elif BROWSER_SEARCH.search(raw) and not re.search(
        r"(?i)\bsearch\s+the\s+web\b", raw
    ):
        hints.append(
            IntentHint(
                kind="browser_search",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to search in her "
                    "browser. Call browser(action=search, query=…, site="
                    "youtube|google|amazon). That opens results in her window. "
                    "Do not scrape or web_search instead. Then click(nth=1) "
                    "if they asked to play/open the first result, or click "
                    "by text. Allow still applies, do not ask permission "
                    "in chat."
                ),
            )
        )
    elif BROWSER_CART.search(raw):
        hints.append(
            IntentHint(
                kind="browser_cart",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to add something to "
                    "a cart. Call browser(action=click, text='Add to cart'). "
                    "Do not click Checkout / Pay / Buy now, that is their "
                    "turn. Allow still applies, do not ask permission in chat."
                ),
            )
        )
    elif looks_like_browser_click_signin(raw):
        hints.append(
            IntentHint(
                kind="browser_click",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to open Sign in on "
                    "the tab she is already on. Call "
                    "browser(action=click, text='Sign in'), or snapshot then "
                    "click the header Sign in by ref, not the sidebar pitch. "
                    "Do not stop after snapshot to list refs. There is no "
                    "goto_sign_in or sign_in action, do not invent a URL or a "
                    "receipt. If they give a username or email, type it into a "
                    "non-secret field after snapshot. "
                    "Never type a password or OTP, that is their turn. Allow "
                    "still applies, do not ask permission in chat."
                ),
            )
        )
    elif BROWSER_FIRST.search(raw):
        from arelis.browser.snapshot import parse_ordinal

        hit = BROWSER_FIRST.search(raw)
        nth = 1
        if hit is not None:
            piece = (hit.group("n") or hit.group("n2") or "first").strip()
            nth = parse_ordinal(piece) or 1
        hints.append(
            IntentHint(
                kind="browser_click",
                expected_tools=("browser",),
                nudge=(
                    f"Intent preflight: they want result #{nth} on this tab. "
                    f"Call browser(action=click, nth={nth}). Do not invent a URL. "
                    "Allow still applies, do not ask permission in chat."
                ),
            )
        )
    elif BROWSER_READ.search(raw):
        hints.append(
            IntentHint(
                kind="browser_read",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks what is on the open "
                    "tab. Call browser(action=read) for compact text of that "
                    "page as it is now. Answer from that text, describe the "
                    "tab (title, Sign in, ads, sidebar); do not recap a previous "
                    "search list unless the read still shows those titles. Do "
                    "not scrape or web_fetch instead. Use screenshot + vision "
                    "only if they asked to see pixels. Allow still applies, "
                    "do not ask permission in chat."
                ),
            )
        )
    elif looks_like_desktop_ask(raw):
        also_browser = bool(first_unnegated(_BROWSER, raw)) and not looks_like_calendar_open(raw)
        hints.append(
            IntentHint(
                kind="desktop",
                expected_tools=("browser", "desktop") if also_browser else ("desktop",),
                nudge=(
                    "Intent preflight: this message asks to use an app on "
                    "the Windows session. Call desktop(action=open, "
                    "target=notepad), or the app they named, then type / "
                    "click / press. "
                    + (
                        "They also asked for the browser; use browser for the web "
                        "step and desktop for the native app. "
                        if also_browser
                        else "Do not call browser for a native app. "
                    )
                    + "Do not call run_script or a shell. Never start cmd or "
                    "PowerShell. Allow still applies, do not ask "
                    "permission in chat."
                ),
            )
        )
    elif first_unnegated(_BROWSER, raw) and not looks_like_calendar_open(raw):
        hints.append(
            IntentHint(
                kind="browser",
                expected_tools=("browser",),
                nudge=(
                    "Intent preflight: this message asks to open a site in "
                    "Arelis' Chrome. Call browser(action=open, url or "
                    "alias like youtube), that opens the URL in her window. "
                    "Use browser=firefox and private=true only if they "
                    "asked for Firefox private; otherwise leave browser=default. "
                    "Do not scrape instead of opening. Do not call relaunch "
                    "unless they need click/screenshot control. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )
    return hints


def _detect_media_and_inbox_hints(
    raw: str,
    ask_text: str,
    image_attached: bool,
    image_route: str,
    history: list[Any] | None,
    existing_hints: list[IntentHint],
) -> list[IntentHint]:
    """Emit vision, image_edit, image_gen, workspace_write, inbox, and attachment_continue."""
    hints: list[IntentHint] = []
    cam = latest_camera_image_file(max_age_s=CAMERA_FRESH_S)
    look = classify_look(raw, fresh_path=cam, history=history)
    if look:
        expected: tuple[str, ...]
        if look.path or cam:
            expected = (
                ("ocr", "vision")
                if look.act in {"read", "translate"}
                else ("vision",)
            )
        else:
            expected = (
                ("camera", "ocr", "vision")
                if look.act in {"read", "translate"}
                else ("camera", "vision")
            )
        hints.append(
            IntentHint(
                kind="vision",
                expected_tools=expected,
                nudge=look_preflight_nudge(look),
            )
        )
    elif _VISION.search(raw) and not _BROWSER_SCREENSHOT.search(raw):
        last_path = latest_generated_image_path(history)
        path_hint = (
            f" Use path={last_path}."
            if last_path
            else " Use the path from the prior image tool result or outputs/images/."
        )
        hints.append(
            IntentHint(
                kind="vision",
                expected_tools=("vision",),
                nudge=(
                    "Intent preflight: this message asks what is in a local "
                    "image/screenshot/diagram. Call vision with the path (and "
                    "optional question). Do not invent pixel contents."
                    f"{path_hint} Use image only to generate via ComfyUI. "
                    "Allow still applies, do not ask permission in chat."
                ),
            )
        )

    if image_attached and image_route == "vision" and not any(
        h.kind == "vision" for h in existing_hints + hints
    ):
        hints.append(
            IntentHint(
                kind="vision",
                expected_tools=("vision",),
                nudge=(
                    "Intent preflight: an image is attached and they asked "
                    "what is in it. Call vision with the staged path. Do not "
                    "send_sms. Do not invent pixel contents. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )

    if (
        wants_image_edit(ask_text)
        or image_route == "image_edit"
    ) and not wants_image_text(ask_text):
        hints.append(
            IntentHint(
                kind="image_edit",
                expected_tools=("image_edit",),
                nudge=(
                    "Intent preflight: this message asks to change an existing "
                    "picture (size, crop, strength, or a text overlay). Call "
                    "image_edit with the staged path or the latest "
                    "outputs/images/ file if they said 'the picture you just "
                    "created'. For 'add text … that says X' pass text=X, that "
                    "is not send_sms. Crop the left/right half or crop to the "
                    "center is crop=left/right/center. Pass width= (height "
                    "optional) to resize, and format=jpg/png/webp/tiff/bmp to "
                    "convert format. Upscale / make it bigger "
                    "/ 2x is scale=2. Do not call the calculator for a "
                    "resolution. Do not call image, that generates a new "
                    "picture from a prompt. Do not call vision. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )
    elif looks_like_image_gen(ask_text) and not _VISION.search(ask_text):
        hints.append(
            IntentHint(
                kind="image_gen",
                expected_tools=("image",),
                nudge=(
                    "Intent preflight: this message asks to generate or restyle "
                    "an image via ComfyUI. Call the image tool with a clear "
                    "prompt (include happier / less sad / cute if they asked). "
                    "For 'make this look like' / 'in the style of' pass path= "
                    "the existing file (or the latest outputs/images/ file) and "
                    "a style. Four versions / variations is n=4. Cut-out / "
                    "remove the background is remove_background=true + path. "
                    "Extend the canvas / outpaint / uncrop is outpaint=all + "
                    "path. Change the left/right/top/bottom/center of the "
                    "picture is mask_region= + path. Do not web_search for "
                    "stock photos. Do not claim you cannot generate images. "
                    "Do not invent a file path for a new picture. Allow still "
                    "applies, do not ask permission in chat."
                ),
            )
        )

    if (
        looks_like_workspace_write(raw)
        and not _EXPLICIT_SMS_VERB.match(raw)
        and not looks_like_desktop_ask(raw)
    ):
        hints.append(
            IntentHint(
                kind="workspace_write",
                expected_tools=("workspace",),
                nudge=(
                    "Intent preflight: this message asks to create or edit a "
                    "file under the workspace. Call workspace with "
                    "action=write or action=edit (path + content/old/new). "
                    "Do not use send_sms or contacts. Allow still applies, "
                    "do not ask permission in chat."
                ),
            )
        )

    if INBOX.matches(raw) and not _EMAIL_SEND_VERB.match(raw):
        hints.append(INBOX.to_hint())

    # Affirmation after an attachment turn, keep the model on the prior file ask.
    # Orchestrator may already have expanded "yea" into a Continue… block; match both.
    attachment_continue = (
        "Continue the prior request about these attachments" in raw
        or (
            is_short_affirmation(raw)
            and continue_prior_attachment_ask(raw, history=history) is not None
        )
    )
    if attachment_continue:
        hints.append(
            IntentHint(
                kind="attachment_continue",
                # Tool varies by kind (workspace/vision/doc_extract/analyze).
                expected_tools=(),
                nudge=(
                    "Intent preflight: the user affirmed a prior attachment "
                    "offer. Call the tool after → on each listed path and "
                    "complete that prior ask. Do not reset into a generic "
                    "greeting or ask what they meant."
                ),
            )
        )
    return hints


def _detect_calendar_tile_schedule_hints(
    raw: str, history: list[Any] | None
) -> list[IntentHint]:
    """Emit agenda_*, tile_*, and schedule hints."""
    hints: list[IntentHint] = []
    # Calendar create/reminder wins over nested "text my wife" SMS parses.
    if looks_like_calendar_create(raw):
        agenda_draft = complete_agenda_draft(raw, history=history)
        hints.append(
            IntentHint(
                kind="agenda_create",
                expected_tools=("agenda",),
                nudge=agenda_preflight_nudge(agenda_draft),
            )
        )
    elif looks_like_calendar_delete(raw):
        hints.append(
            IntentHint(
                kind="agenda_delete",
                expected_tools=("agenda",),
                nudge=(
                    "Intent preflight: delete/cancel a calendar event now. "
                    "Call agenda with action=delete and the event title "
                    "(and time if known). The tool resolves the id, do not "
                    "ask the user to paste a Google event id. To remove the "
                    "named event, pass keep=0. Only pass keep=1 when they "
                    "asked to delete extra copies of the same title+time. "
                    "Do not web_search. The confirm card is the Allow step."
                ),
            )
        )
        if looks_like_calendar_close(raw):
            hints.append(
                IntentHint(
                    kind="agenda_close",
                    expected_tools=("agenda",),
                    nudge=(
                        "Intent preflight: after deleting, hide the Arelis "
                        "calendar tile. Call agenda with action=close. Do not "
                        "call browser."
                    ),
                )
            )
    elif looks_like_calendar_close(raw):
        hints.append(
            IntentHint(
                kind="agenda_close",
                expected_tools=("agenda", "tile"),
                nudge=(
                    "Intent preflight: this message asks to hide the Arelis "
                    "calendar tile. Call agenda now with action=close. If "
                    "agenda is unavailable, call tile(action=close, "
                    "name=calendar). Do not delete events. Do not call browser."
                ),
            )
        )
    elif looks_like_calendar_open(raw):
        hints.append(
            IntentHint(
                kind="agenda_open",
                expected_tools=("agenda", "tile"),
                nudge=(
                    "Intent preflight: this message asks to open the Arelis "
                    "calendar tile. Call agenda now with action=open. If "
                    "agenda is unavailable, call tile(action=open, "
                    "name=calendar). Do not call browser with the calendar "
                    "alias unless they asked for calendar.google.com or to "
                    "open it in Chrome/the browser."
                ),
            )
        )
    elif looks_like_calendar_read(raw):
        action = agenda_read_action(raw)
        hints.append(
            IntentHint(
                kind="agenda_read",
                expected_tools=("agenda",),
                nudge=(
                    "Intent preflight: this message asks what is on the "
                    f"calendar. Call agenda now with action={action}. "
                    "Summarize the tool output (time, title, place, one-line "
                    "notes). Never invent meetings. Never ask for a Google "
                    "event id. Do not web_search."
                ),
            )
        )

    tile_hit = match_tile_intent(raw)
    if tile_hit is not None and tile_hit[1] != "calendar":
        action, name = tile_hit
        label = name or "the last tile"
        if action == "close":
            hints.append(
                IntentHint(
                    kind="tile_close",
                    expected_tools=("tile",),
                    nudge=(
                        "Intent preflight: hide an Arelis tile. Call tile "
                        f"with action=close and name={label}. Do not call "
                        "browser. Calendar events still use agenda."
                    ),
                )
            )
        else:
            hints.append(
                IntentHint(
                    kind="tile_open",
                    expected_tools=("tile",),
                    nudge=(
                        "Intent preflight: show an Arelis tile. Call tile "
                        f"with action=open and name={label}. Do not call "
                        "browser."
                    ),
                )
            )

    if looks_like_scheduled_send(raw):
        hints.append(
            IntentHint(
                kind="schedule",
                expected_tools=("schedule",),
                nudge=(
                    "Intent preflight: this message asks to run something later "
                    "or on a timer. Call schedule now: create_briefing for the "
                    "canned morning digest, or create with a stand-alone prompt "
                    "for any other recurring job. Do not send_email, send_sms, "
                    "or weather this turn, those run when the job fires. "
                    "Allow still applies, do not ask permission in chat."
                ),
            )
        )
    return hints
