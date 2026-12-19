"""One table for Allow, capability class, and batch rules.

OpenAI's 2026 Agents SDK treats approval as a per-call decision
(``needs_approval`` bool or callable) and a persisted interruption. Arelis
already pauses on the bus; this module is the missing table those pauses
read. ``ToolRegistry.needs_confirm`` and ``capability_class`` used to each
re-list the same write-actions. Adding a tool meant editing both and hoping
they stayed twins.

Risk on the Tool object still answers "what kind of thing is this." This
table answers "does *this* call pause, and how wide is the blast." They are
orthogonal on purpose: workspace is risk=read because list/read is the
common case; write/edit still pause.

Do not shrink the tool schema from here. Authorization (hide send unless
this utterance asked) lives in ``tool_subset``. Jobs omit tools with
``build_tool_registry(attended=False)``; they do not consult this table
to drop Comfy ``image``, that registration is pinned by tests.
"""

from __future__ import annotations

from typing import Any, Literal

from arelis.tools.policy_describe import _tool_confirm, describe_call

# read        no observable change, safe to auto-run
# write       changes files on disk, gated behind the confirm card
# side_effect calls out to another local service and produces artifacts
ToolRisk = Literal["read", "write", "side_effect"]

# Orthogonal to ToolRisk / confirm: risk drives the card; class names the scope.
CapabilityClass = Literal[
    "READ",
    "WRITE_LOCAL",
    "WRITE_LOCAL_ARTIFACT",
    "WRITE_EXTERNAL",
    "SIDE_EFFECT_LOCAL",
]

# Actions that turn a reader into a writer. The tool is registered as "read"
# because list/read is the common case; the gate looks at the action argument.
WORKSPACE_WRITE_ACTIONS = frozenset(
    {"write", "edit", "keep", "delete", "remove", "move", "rename", "copy", "patch", "apply"}
)
CONTACTS_WRITE_ACTIONS = frozenset({"add", "update", "remove"})
AGENDA_WRITE_ACTIONS = frozenset({"create", "update", "delete"})
TASKS_WRITE_ACTIONS = frozenset({"add", "update", "done", "reopen", "remove", "attach", "detach"})
GOALS_WRITE_ACTIONS = frozenset(
    {
        "add",
        "update",
        "pause",
        "resume",
        "done",
        "drop",
        "remove",
    }
)
MEMORY_WRITE_ACTIONS = frozenset({"remember", "forget", "prefer", "decide", "episode"})
SCHEDULE_WRITE_ACTIONS = frozenset({"create", "create_briefing", "update", "delete", "run_now"})
SOLAR_WRITE_ACTIONS = frozenset(
    {
        "impulse",
        "add_probe",
        "add_planet",
        "fetch_maps",
        "tracer",
        "l4",
        "epoch",
    }
)
# git_info is registered read because status/diff/log dominate. Staging and
# committing are the only writes it has, and the only ones it will get: they
# are additive and recoverable, which push/reset/clean/history-rewrite are not.
GIT_WRITE_ACTIONS = frozenset({"stage", "commit"})
NOTES_WRITE_ACTIONS = frozenset({"add", "append", "update", "delete"})
REMIND_WRITE_ACTIONS = frozenset({"in", "at", "cancel", "snooze", "update"})
PDF_WRITE_ACTIONS = frozenset({"merge", "split", "rotate", "reorder", "delete_pages"})

# web_fetch keys on `method`, not `action`, so it is handled by name below
# rather than through the action table. GET and HEAD read; everything else
# changes something on a server that is not ours, and cannot be undone from
# here. DELETE is on the send/delete floor, so it pauses on filament too.
WEB_FETCH_WRITE_METHODS = frozenset({"post", "put", "patch", "delete"})
WEB_FETCH_DELETE_METHODS = frozenset({"delete"})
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
# Saving an attachment writes a file, so it wants Allow, but it changes nothing
# on the server. Calling it WRITE_EXTERNAL would be wrong twice: nothing leaves
# the machine, and unattended jobs would be refused something safe for them.
INBOX_LOCAL_WRITE_ACTIONS = frozenset({"download"})

ACTION_WRITE_TABLES: dict[str, frozenset[str]] = {
    "workspace": WORKSPACE_WRITE_ACTIONS,
    "contacts": CONTACTS_WRITE_ACTIONS,
    "agenda": AGENDA_WRITE_ACTIONS,
    "tasks": TASKS_WRITE_ACTIONS,
    "goals": GOALS_WRITE_ACTIONS,
    "memory": MEMORY_WRITE_ACTIONS,
    "schedule": SCHEDULE_WRITE_ACTIONS,
    "solar": SOLAR_WRITE_ACTIONS,
    "inbox": INBOX_WRITE_ACTIONS,
    "git_info": GIT_WRITE_ACTIONS,
    "notes": NOTES_WRITE_ACTIONS,
    "remind": REMIND_WRITE_ACTIONS,
    "pdf": PDF_WRITE_ACTIONS,
}

# Approved one at a time, never covered by "allow all this turn".
# external_read is a session-grant confirm token (typed outside-root file),
# not a registered tool. The model never sees it; orchestrator_turns does.
NEVER_BATCH = frozenset({"send_email", "send_sms", "agenda", "external_read", "inbox"})

# Asked does not skip these — you still see the exact payload.
ALWAYS_PAUSE_TOOLS = frozenset(
    {"send_email", "send_sms", "run_script", "run_task", "external_read"}
)

_PERSIST_KEYS = {
    "writes": "confirm_writes",
    "image": "confirm_image",
    "browser": "confirm_browser",
    "desktop": "confirm_desktop",
    "vision": "confirm_vision",
}
_PERSIST_LABELS = {
    "writes": "don't ask again about files",
    "image": "don't ask again about pictures",
    "browser": "don't ask again about her window",
    "desktop": "don't ask again about the desk",
    "vision": "don't ask again about seeing",
}

ConfirmToggle = Literal["none", "send", "image", "browser", "desktop", "vision", "writes", "run"]


def _action(args: dict[str, Any] | None) -> str:
    return str((args or {}).get("action") or "").strip().lower()


def _inbox_action(args: dict[str, Any] | None) -> str:
    action = _action(args)
    return "trash" if action == "delete" else action


def _http_method(args: dict[str, Any] | None) -> str:
    return str((args or {}).get("method") or "get").strip().lower()


# Card mode (every theme except Filament): send and delete always pause.
# Filament asks out loud. Sends and deletes always pause there too.
# Other external writes (agenda create and update, inbox moves and marks)
# pause unless the user's own ask named the tool and ask_is_grant is on.
# Image, browser open, workspace writes, and desktop open stay free.
_CONFIRM_MODE = "card"

FLOOR_SEND_TOOLS = frozenset({"send_email", "send_sms"})

DELETE_ACTIONS = {
    "contacts": frozenset({"remove"}),
    "agenda": frozenset({"delete"}),
    "tasks": frozenset({"remove"}),
    "goals": frozenset({"drop", "remove"}),
    "memory": frozenset({"forget"}),
    "schedule": frozenset({"delete"}),
    "inbox": frozenset({"trash", "delete"}),
    "workspace": frozenset({"delete", "remove"}),
    "remind": frozenset({"cancel"}),
    "notes": frozenset({"delete"}),
}


def set_confirm_mode(mode: str) -> None:
    """card (every theme except Filament) or voice (filament, testing).

    Sends and deletes always pause in both modes. In voice, other external
    writes pause unless the user's own ask named the tool and ask_is_grant
    is on. Tests reset this via apply_theme.
    """
    global _CONFIRM_MODE
    _CONFIRM_MODE = "voice" if (mode or "").strip().lower() == "voice" else "card"


def confirm_mode() -> str:
    return _CONFIRM_MODE


def action_is_delete(name: str, args: dict[str, Any] | None) -> bool:
    """True when this call removes something that cannot be walked back easily."""
    tool = (name or "").strip()
    if tool == "web_fetch":
        return _http_method(args) in WEB_FETCH_DELETE_METHODS
    action = _inbox_action(args) if tool == "inbox" else _action(args)
    wanted = DELETE_ACTIONS.get(tool)
    return bool(wanted and action in wanted)


def floor_call(name: str, args: dict[str, Any] | None = None) -> bool:
    """True for outbound mail/texts and any delete. Card mode always pauses."""
    tool = (name or "").strip()
    if tool in FLOOR_SEND_TOOLS:
        return True
    return action_is_delete(name, args)


def _iter_step_args(args: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return [args] plus any dict sub-steps inside ``args['steps']``."""
    if not isinstance(args, dict):
        return []
    out: list[dict[str, Any]] = [args]
    steps = args.get("steps")
    if isinstance(steps, list):
        for item in steps:
            if isinstance(item, dict):
                out.append(item)
    return out


def _browser_is_pay(args: dict[str, Any] | None) -> bool:
    """Checkout / Pay / Buy, she stops. You click, or you say yes."""
    from arelis.browser.walls import pay_cta_label

    for step in _iter_step_args(args):
        if _action(step) not in {"click", "press", "type"}:
            continue
        label = str(step.get("text") or step.get("target") or step.get("url") or "")
        if pay_cta_label(label) is not None:
            return True
    return False


def _desktop_is_destructive(args: dict[str, Any] | None) -> bool:
    """Delete / Pay / UAC on the desk, she stops."""
    from arelis.desktop.walls import label_wall

    for step in _iter_step_args(args):
        if _action(step) not in {
            "click",
            "press",
            "type",
            "hotkey",
            "dblclick",
            "double_click",
            "right_click",
        }:
            continue
        label = str(
            step.get("text") or step.get("target") or step.get("key") or step.get("keys") or ""
        )
        hit = label_wall(label)
        if hit is not None and hit.kind in {"pay", "delete", "uac"}:
            return True
    return False


def action_is_destructive(name: str, args: dict[str, Any] | None) -> bool:
    """Pay, delete, forget. Writes, sends, and opening a page are not this."""
    if action_is_delete(name, args):
        return True
    tool = (name or "").strip()
    if tool == "browser" and _browser_is_pay(args):
        return True
    return tool == "desktop" and _desktop_is_destructive(args)


def always_pause(name: str, args: dict[str, Any] | None = None) -> bool:
    """True when the ask is not enough, send, pay, delete, run, outside read."""
    tool = (name or "").strip()
    if tool == "run_task" and _action(args) == "list":
        return False
    if tool in ALWAYS_PAUSE_TOOLS:
        return True
    if tool == "browser" and any(_action(step) == "upload" for step in _iter_step_args(args)):
        return True
    if tool == "image_edit" and _image_download_pause(args):
        return True
    if tool == "image" and _sdcpp_download_pause(args):
        return True
    return action_is_destructive(name, args)


def _image_download_pause(args: dict[str, Any] | None) -> bool:
    """A missing model over 50 MB is not covered by the ask alone."""
    from arelis.tools.image_models import download_needs_allow

    return download_needs_allow(args)


def _download_allow_required(name: str, args: dict[str, Any] | None) -> bool:
    """True when a first-use model download needs its own Allow card."""
    tool = (name or "").strip()
    if tool == "image_edit":
        return _image_download_pause(args)
    if tool == "image":
        return _sdcpp_download_pause(args)
    return False


def _sdcpp_download_pause(args: dict[str, Any] | None) -> bool:
    """First-use klein 4B download is not covered by the ask alone."""
    from arelis.config import load_config
    from arelis.tools.sdcpp import download_needs_allow, resolve_backend

    del args
    config = load_config()
    image = (config.get("tools") or {}).get("image") or {}
    if resolve_backend(str((image or {}).get("backend") or "sdcpp")) != "sdcpp":
        return False
    return download_needs_allow(config)


def persist_ok(name: str, args: dict[str, Any] | None = None) -> bool:
    """True when the card may offer don't-ask-again for this class."""
    if always_pause(name, args):
        return False
    toggle = confirm_toggle(name, args)
    return toggle in _PERSIST_KEYS


def persist_label(name: str, args: dict[str, Any] | None = None) -> str:
    """Checkbox copy for don't-ask-again, or empty when persist is hidden."""
    if not persist_ok(name, args):
        return ""
    return _PERSIST_LABELS.get(confirm_toggle(name, args), "")


def persist_confirm_off(
    loop: Any,
    name: str,
    args: dict[str, Any] | None = None,
) -> str:
    """Flip that class's Settings toggle off for this process and on disk.

    Returns the agent key written, or "" when this call cannot persist.
    """
    if not persist_ok(name, args):
        return ""
    key = _PERSIST_KEYS.get(confirm_toggle(name, args), "")
    if not key:
        return ""
    if hasattr(loop, key):
        setattr(loop, key, False)
    cfg = getattr(loop, "config", None)
    if isinstance(cfg, dict):
        cfg.setdefault("agent", {})[key] = False
    try:
        from arelis.config import merge_local_config

        merge_local_config({"agent": {key: False}})
    except OSError:
        pass
    return key


def action_is_write(name: str, args: dict[str, Any] | None) -> bool:
    """True when this call's action is in that tool's write set."""
    tool = (name or "").strip()
    action = _action(args)
    if tool == "web_fetch":
        return _http_method(args) in WEB_FETCH_WRITE_METHODS
    writes = ACTION_WRITE_TABLES.get(tool)
    if writes is None:
        return False
    if tool == "inbox":
        return _inbox_action(args) in (writes | INBOX_LOCAL_WRITE_ACTIONS)
    if tool == "agenda" and action == "sync":
        provider = str((args or {}).get("provider") or "").strip().lower()
        return provider == "ics"
    return action in writes


def confirm_toggle(
    name: str,
    args: dict[str, Any] | None = None,
    *,
    risk: ToolRisk | None = None,
) -> ConfirmToggle:
    """Which Settings toggle this call answers to, or none."""
    tool = (name or "").strip()
    if tool in {"send_email", "send_sms"}:
        return "send"
    if tool in {"image", "image_edit"}:
        return "image"
    if tool == "browser":
        return "browser"
    if tool == "desktop":
        return "desktop"
    if tool == "vision":
        return "vision"
    if tool == "camera":
        # Same gate as looking at a still. The webcam is not the free half.
        return "vision"
    if tool == "ocr":
        return "vision"
    if tool == "earth":
        return "none"
    if tool == "sentinel_emp":
        # Stopping the swarm never waits on a card. Undo stays Christopher's.
        return "none"
    if tool == "run_script":
        return "run"
    if tool == "run_task":
        return "none" if _action(args) == "list" else "run"
    if tool == "research_report":
        return "writes"
    if tool == "external_read":
        return "writes"
    if tool == "clipboard":
        return "writes"
    if tool == "web_fetch":
        # A GET is a read and stays one. Anything else answers to the same
        # toggle as a file write, because it is the same promise: nothing
        # changes without you seeing what changes.
        return "writes" if action_is_write(tool, args) else "none"
    if tool in {
        "workspace",
        "contacts",
        "agenda",
        "tasks",
        "goals",
        "solar",
        "schedule",
        "inbox",
        "git_info",
        "notes",
        "remind",
        "pdf",
    }:
        return "writes" if action_is_write(tool, args) else "none"
    if risk == "side_effect":
        return "image"
    if risk == "write":
        return "writes"
    return "none"


def evaluate_confirm(
    name: str,
    args: dict[str, Any] | None = None,
    *,
    risk: ToolRisk | None = None,
    confirm_writes: bool = True,
    confirm_image: bool = True,
    confirm_send: bool = True,
    confirm_browser: bool = True,
    confirm_desktop: bool = True,
    confirm_vision: bool = True,
    confirm_run: bool = True,
    asked: bool = False,
    ask_is_grant: bool = True,
) -> bool:
    """Decide whether this call must go through the confirm card.

    Argument-dependent, not just risk-dependent. An unknown tool (no risk)
    and a read action both return False. The loop rejects unknown names
    before it reaches here.

    A first-use picture download over 50 MB always pauses, including
    when confirm_image is off: that toggle is for making a picture,
    not for fetching several gigabytes. The download check runs before
    the toggle so the Allow card cannot be skipped.

    Voice mode (filament) pauses on sends and deletes, and on other
    external writes unless the user's own ask named the tool and
    ask_is_grant is on. Destructive calls still pause so she can ask
    out loud. Running a project program pauses on voice too. Image,
    browser open, workspace writes, and desktop open stay free.

    Card mode (every theme except Filament): send and delete always pause,
    ignoring confirm_send, confirm_writes, ask_is_grant, asked, and
    allow_writes_this_turn. The typed ask is the grant for other local
    work unless ``ask_is_grant`` is off. Pay and ``run_script`` still pause
    when asked.
    """
    if _download_allow_required(name, args):
        return True
    if _CONFIRM_MODE == "voice":
        if (name or "").strip() == "run_script":
            return True
        if (name or "").strip() == "run_task" and _action(args) != "list":
            return True
        if floor_call(name, args):
            return True
        if evaluate_capability(name, args) != "WRITE_EXTERNAL":
            return action_is_destructive(name, args)
    if floor_call(name, args):
        return True
    toggle = confirm_toggle(name, args, risk=risk)
    if toggle == "send":
        gated = confirm_send
    elif toggle == "image":
        gated = confirm_image
    elif toggle == "browser":
        gated = confirm_browser
    elif toggle == "desktop":
        gated = confirm_desktop
    elif toggle == "vision":
        gated = confirm_vision
    elif toggle == "run":
        gated = confirm_run
    elif toggle == "writes":
        gated = confirm_writes
    else:
        gated = False
    if not gated:
        return False
    if asked and ask_is_grant and not always_pause(name, args):
        return False
    return True


def evaluate_capability(name: str, args: dict[str, Any] | None = None) -> CapabilityClass:
    """Blast-radius class for a concrete tool call (argument-aware)."""
    tool = (name or "").strip()
    action = _action(args)
    if tool in {"send_email", "send_sms"}:
        return "WRITE_EXTERNAL"
    if tool == "web_fetch":
        return "WRITE_EXTERNAL" if action_is_write(tool, args) else "READ"
    if tool == "inbox":
        if _inbox_action(args) in INBOX_LOCAL_WRITE_ACTIONS:
            return "WRITE_LOCAL"
        return "WRITE_EXTERNAL" if action_is_write(tool, args) else "READ"
    if tool == "agenda":
        if action in AGENDA_WRITE_ACTIONS:
            return "WRITE_EXTERNAL"
        if action == "sync" and str((args or {}).get("provider") or "").strip().lower() == "ics":
            return "WRITE_LOCAL"
        return "READ"
    if tool == "research_report":
        return "WRITE_LOCAL_ARTIFACT"
    if tool in {
        "image",
        "image_edit",
        "browser",
        "desktop",
        "vision",
        "camera",
        "clipboard",
        "ocr",
    }:
        return "SIDE_EFFECT_LOCAL"
    if tool in {
        "workspace",
        "contacts",
        "tasks",
        "goals",
        "memory",
        "solar",
        "schedule",
        "git_info",
        "notes",
        "remind",
    }:
        return "WRITE_LOCAL" if action_is_write(tool, args) else "READ"
    if tool == "earth":
        return "READ"
    if tool == "run_script":
        return "SIDE_EFFECT_LOCAL"
    if tool == "run_task":
        return "READ" if action == "list" else "SIDE_EFFECT_LOCAL"
    if tool == "data_cell":
        return "WRITE_LOCAL"
    if tool == "document":
        return "WRITE_LOCAL_ARTIFACT"
    if tool == "pdf":
        return "READ" if action == "info" else "WRITE_LOCAL_ARTIFACT"
    return "READ"


def batch_ok(name: str, args: dict[str, Any] | None = None) -> bool:
    """False when this tool must never ride along with 'rest of this ask'."""
    if (name or "").strip() in NEVER_BATCH:
        return False
    return not always_pause(name, args)


def confirm_toggles_for_call(
    name: str,
    *,
    confirm_writes: bool,
    confirm_image: bool,
    confirm_send: bool,
    confirm_browser: bool,
    confirm_vision: bool,
    allow_writes_this_turn: bool,
    confirm_run: bool = True,
    confirm_desktop: bool = True,
) -> dict[str, bool]:
    """Turn-scoped toggles. 'Rest of this ask' does not cover mail/SMS/agenda."""
    return {
        "confirm_writes": confirm_writes and (not allow_writes_this_turn or name == "agenda"),
        "confirm_image": confirm_image and not allow_writes_this_turn,
        "confirm_send": confirm_send,
        "confirm_browser": confirm_browser and not allow_writes_this_turn,
        "confirm_desktop": confirm_desktop and not allow_writes_this_turn,
        "confirm_vision": confirm_vision and not allow_writes_this_turn,
        "confirm_run": confirm_run,
    }


__all__ = [
    "ACTION_WRITE_TABLES",
    "AGENDA_WRITE_ACTIONS",
    "ALWAYS_PAUSE_TOOLS",
    "CONTACTS_WRITE_ACTIONS",
    "DELETE_ACTIONS",
    "FLOOR_SEND_TOOLS",
    "GIT_WRITE_ACTIONS",
    "GOALS_WRITE_ACTIONS",
    "INBOX_LOCAL_WRITE_ACTIONS",
    "INBOX_WRITE_ACTIONS",
    "MEMORY_WRITE_ACTIONS",
    "NEVER_BATCH",
    "NOTES_WRITE_ACTIONS",
    "PDF_WRITE_ACTIONS",
    "REMIND_WRITE_ACTIONS",
    "SCHEDULE_WRITE_ACTIONS",
    "SOLAR_WRITE_ACTIONS",
    "TASKS_WRITE_ACTIONS",
    "WEB_FETCH_DELETE_METHODS",
    "WEB_FETCH_WRITE_METHODS",
    "WORKSPACE_WRITE_ACTIONS",
    "CapabilityClass",
    "ConfirmToggle",
    "ToolRisk",
    "_tool_confirm",
    "action_is_delete",
    "action_is_destructive",
    "action_is_write",
    "always_pause",
    "batch_ok",
    "confirm_mode",
    "confirm_toggle",
    "confirm_toggles_for_call",
    "describe_call",
    "evaluate_capability",
    "evaluate_confirm",
    "floor_call",
    "persist_confirm_off",
    "persist_label",
    "persist_ok",
    "set_confirm_mode",
]
