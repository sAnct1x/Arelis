"""Deterministic intent hints, close the knowing-doing gap for clear cases.

Does **not** call tools or bypass confirm. It only injects a short system nudge
when the user's text already names who/what clearly enough that a 7B still
sometimes chats instead of calling the tool (session evidence + research on
small-model tool mismatch).
"""

from __future__ import annotations

from typing import Any

from arelis.attachments import (
    attachment_kinds_from_turn,
    route_tool,
    wants_image_edit,
)
from arelis.core.agenda_complete import (
    looks_like_calendar_close,
    looks_like_calendar_create,
    looks_like_calendar_delete,
    looks_like_calendar_open,
    looks_like_calendar_read,
)
from arelis.core.email_complete import (
    complete_email_draft,
    email_preflight_nudge,
    looks_like_mailbox_mutate,
    looks_like_schedule_manage,
    looks_like_scheduled_send,
)
from arelis.core.intent_catalog import GOALS, INBOX, IntentHint
from arelis.core.preflight_browser import (
    _BROWSER,
    _BROWSER_ALIASES,
    _BROWSER_REAL_ACTIONS,
    _BROWSER_SCREENSHOT,
    _DESK_INDEX,
    _DESK_LOOK,
    _DESK_LOOK_FOLLOWUP,
    _DESK_ORD,
    _DESK_SIDE,
    _DESK_TARGET,
    _DESKTOP,
    _DESKTOP_APPS,
    _INVENTED_SIGNIN_ACTIONS,
    _NAMED_FILE,
    _OPEN_ASK_MORE_WORK,
    _OPEN_ASK_WANTS_PAGE,
    _SIGNIN_EXACT,
    _SIGNIN_LOOSE,
    _SNAP_EL,
    _URL_TOKEN,
    _is_file_task,
    _message_role_and_text,
    _prior_desk_look,
    _prior_desktop_grant,
    declined_desk_look,
    draft_browser_args,
    draft_desktop_screenshot_args,
    draft_signin_click_args,
    login_check_hop_args,
    looks_like_browser_click_signin,
    looks_like_browser_open_ask,
    looks_like_desktop_ask,
    looks_like_desktop_look,
    rewrite_browser_action,
    rewrite_desktop_calls,
    signin_ref_from_snapshot,
    unasked_desktop_block,
    unasked_notes_write_block,
    user_asked_for_browser,
    user_asked_for_desktop,
)
from arelis.core.preflight_stages import (
    _DATA_CELL_NUDGE,
    _EMAIL_SEND_VERB,
    _EXPLICIT_SMS_VERB,
    _GRAPH_ASK,
    _VISION,
    _detect_browser_and_desktop_hints,
    _detect_calendar_tile_schedule_hints,
    _detect_catalog_and_file_hints,
    _detect_media_and_inbox_hints,
    _skip_compose_for_other_work,
    _turn_ask,
)
from arelis.core.sms_complete import (
    complete_sms_draft,
    looks_like_browser_or_url,
    looks_like_closing_chitchat,
    looks_like_contacts_followup,
    looks_like_contacts_utterance,
    looks_like_image_gen,
    looks_like_stale_sms_skip,
    looks_like_workspace_write,
    sms_preflight_nudge,
)
from arelis.core.tile_complete import match_tile_intent

__all__ = [
    "_BROWSER",
    "_BROWSER_ALIASES",
    "_BROWSER_REAL_ACTIONS",
    "_BROWSER_SCREENSHOT",
    "_DATA_CELL_NUDGE",
    "_DESKTOP",
    "_DESKTOP_APPS",
    "_DESK_INDEX",
    "_DESK_LOOK",
    "_DESK_LOOK_FOLLOWUP",
    "_DESK_ORD",
    "_DESK_SIDE",
    "_DESK_TARGET",
    "_EMAIL_SEND_VERB",
    "_EXPLICIT_SMS_VERB",
    "_GRAPH_ASK",
    "_INVENTED_SIGNIN_ACTIONS",
    "_NAMED_FILE",
    "_OPEN_ASK_MORE_WORK",
    "_OPEN_ASK_WANTS_PAGE",
    "_SIGNIN_EXACT",
    "_SIGNIN_LOOSE",
    "_SNAP_EL",
    "_URL_TOKEN",
    "_VISION",
    "IntentHint",
    "_is_file_task",
    "_message_role_and_text",
    "_prior_desk_look",
    "_prior_desktop_grant",
    "_skip_compose_for_other_work",
    "_turn_ask",
    "declined_desk_look",
    "detect_intents",
    "draft_browser_args",
    "draft_desktop_screenshot_args",
    "draft_signin_click_args",
    "login_check_hop_args",
    "looks_like_browser_click_signin",
    "looks_like_browser_open_ask",
    "looks_like_desktop_ask",
    "looks_like_desktop_look",
    "preflight_system_message",
    "rewrite_browser_action",
    "rewrite_desktop_calls",
    "signin_ref_from_snapshot",
    "unasked_desktop_block",
    "unasked_notes_write_block",
    "user_asked_for_browser",
    "user_asked_for_desktop",
]

_DETECT_CACHE: (
    tuple[str, int, int, tuple[str, ...], bool, tuple[IntentHint, ...]] | None
) = None


def detect_intents(
    text: str,
    *,
    history: list[Any] | None = None,
    folder_files: set[str] | None = None,
    offer_data_cell: bool | None = None,
) -> list[IntentHint]:
    """Return zero or more high-confidence intent hints for this user turn.

    ``offer_data_cell`` False leaves weather and analyze alone. None follows
    the config flag.
    """
    global _DETECT_CACHE
    from arelis.core.intent_catalog import (
        _EDIT_NOT_A_READ,
        data_cell_enabled,
        data_file_ask,
        live_workspace_filenames,
    )

    raw = (text or "").strip()
    if not raw:
        return []
    flag_on = data_cell_enabled()
    if offer_data_cell is None:
        offered = flag_on
    else:
        offered = bool(offer_data_cell) and flag_on
    hist = history or []
    names = {
        str(item).lower()
        for item in (folder_files if folder_files is not None else live_workspace_filenames())
        if str(item).strip()
    }
    name_key = tuple(sorted(names))
    cache_key = (
        raw,
        id(hist) if history is not None else 0,
        len(hist),
        name_key,
        offered,
    )
    cached = _DETECT_CACHE
    if (
        cached is not None
        and cached[0] == cache_key[0]
        and cached[1] == cache_key[1]
        and cached[2] == cache_key[2]
        and cached[3] == cache_key[3]
        and cached[4] == cache_key[4]
    ):
        return list(cached[5])

    hints = _detect_catalog_and_file_hints(raw, history, offered)
    hints.extend(_detect_browser_and_desktop_hints(raw, history))

    ask_text = _turn_ask(raw)
    image_attached = "image" in attachment_kinds_from_turn(raw)
    image_route = route_tool("image", ask_text) if image_attached else ""
    hints.extend(
        _detect_media_and_inbox_hints(
            raw, ask_text, image_attached, image_route, history, hints
        )
    )
    hints.extend(_detect_calendar_tile_schedule_hints(raw, history))

    # Goals / file-write / image-gen / calendar / browser / look turns win over
    # a stale pending SMS draft (and over "text …" buried inside a calendar reminder).
    skip_sms = (
        (
            looks_like_stale_sms_skip(raw, history)
            or bool(GOALS.matches(raw))
            or looks_like_workspace_write(raw)
            or looks_like_image_gen(raw)
            or wants_image_edit(ask_text)
            or looks_like_calendar_create(raw)
            or looks_like_calendar_delete(raw)
            or looks_like_calendar_close(raw)
            or looks_like_calendar_open(raw)
            or looks_like_calendar_read(raw)
            or looks_like_browser_or_url(raw)
            or looks_like_browser_click_signin(raw)
            or looks_like_scheduled_send(raw)
            or looks_like_schedule_manage(raw)
            or any(
                h.kind
                in {
                    "analyze",
                    "vision",
                    "image_edit",
                    "browser_click",
                    "inspect",
                    "inspect_write",
                }
                for h in hints
            )
            or (image_attached and not _EXPLICIT_SMS_VERB.match(raw))
        )
        and not _EXPLICIT_SMS_VERB.match(raw)
    )
    draft = None if skip_sms else complete_sms_draft(raw, history=history)
    if draft is not None:
        hints.append(
            IntentHint(
                kind="sms_send",
                expected_tools=("send_sms",),
                nudge=sms_preflight_nudge(draft),
            )
        )

    # Inbox / analyze / vision / calendar / image / schedule must not revive a compose.
    skip_email = looks_like_scheduled_send(raw) or looks_like_schedule_manage(raw) or (
        (
            bool(INBOX.matches(raw))
            or looks_like_mailbox_mutate(raw)
            or any(
                h.kind
                in {
                    "analyze",
                    "vision",
                    "image_edit",
                    "schedule",
                    "inspect",
                    "inspect_write",
                }
                for h in hints
            )
            or looks_like_image_gen(raw)
            or looks_like_calendar_create(raw)
            or looks_like_calendar_delete(raw)
            or looks_like_calendar_close(raw)
            or looks_like_calendar_open(raw)
            or looks_like_calendar_read(raw)
            or looks_like_browser_or_url(raw)
            or looks_like_browser_click_signin(raw)
            or looks_like_closing_chitchat(raw)
            or match_tile_intent(raw) is not None
            or _skip_compose_for_other_work(raw)
        )
        and not _EMAIL_SEND_VERB.search(raw)
    )
    email_draft = None if skip_email else complete_email_draft(raw, history=history)
    if email_draft is not None:
        hints.append(
            IntentHint(
                kind="compose_email",
                expected_tools=("send_email",),
                nudge=email_preflight_nudge(email_draft),
            )
        )

    if looks_like_scheduled_send(raw):
        hints = [
            h
            for h in hints
            if h.kind not in {"weather", "compose_email", "sms_send"}
        ]
        if not any(h.kind == "schedule" for h in hints):
            hints.append(
                IntentHint(
                    kind="schedule",
                    expected_tools=("schedule",),
                    nudge=(
                        "Intent preflight: this message asks to run something "
                        "later or on a timer. Call schedule now. Do not "
                        "send_email, send_sms, or weather this turn."
                    ),
                )
            )

    if looks_like_schedule_manage(raw):
        hints = [
            h
            for h in hints
            if h.kind not in {"weather", "compose_email", "sms_send"}
        ]
        if not any(h.kind == "schedule" for h in hints):
            hints.append(
                IntentHint(
                    kind="schedule",
                    expected_tools=("schedule",),
                    nudge=(
                        "Intent preflight: this message asks to list or change "
                        "a saved job. Call schedule (list or delete). Do not "
                        "weather, send_email, or send_sms this turn, a word "
                        "in a job name is not the ask."
                    ),
                )
            )

    if looks_like_contacts_utterance(raw) or looks_like_contacts_followup(
        raw, history
    ):
        hints.append(
            IntentHint(
                kind="contacts",
                expected_tools=("contacts",),
                nudge=(
                    "Intent preflight: look up the person in the contacts "
                    "book now. Call contacts with action=get and who= the "
                    "alias (wife, mom, …). Read the SMS phone line from the "
                    "tool. Do not invent a number or reuse another contact's "
                    "email. Do not offer to send a message unless they asked."
                ),
            )
        )

    if offered and data_file_ask(raw, names) and not _EDIT_NOT_A_READ.search(raw):
        from arelis.core.intent_catalog import data_file_names

        listed = data_file_names(names)
        nudge = _DATA_CELL_NUDGE
        if listed:
            nudge += " Data files: " + ", ".join(listed) + "."
        hints = [hint for hint in hints if hint.kind not in {"weather", "analyze"}]
        hints.append(
            IntentHint(
                kind="data_cell",
                expected_tools=("data_cell",),
                nudge=nudge,
            )
        )

    _DETECT_CACHE = (
        cache_key[0],
        cache_key[1],
        cache_key[2],
        name_key,
        offered,
        tuple(hints),
    )
    return hints


def preflight_system_message(
    text: str,
    *,
    history: list[Any] | None = None,
) -> str | None:
    """Single system block combining all nudges, or None if nothing matched."""
    hints = detect_intents(text, history=history)
    if not hints:
        return None
    return "\n".join(h.nudge for h in hints)
