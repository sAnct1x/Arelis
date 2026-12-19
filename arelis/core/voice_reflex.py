"""Zero-latency deterministic voice reflex router for simple desktop/media/window actions."""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from typing import Any

from arelis.core.events import Event, EventType
from arelis.desktop.aliases import DEFAULT_ALIASES, normalize_name
from arelis.desktop.apps import is_known_installed_app
from arelis.desktop.sanctuary import refuse_launch_target

_FILLER_PREFIX = re.compile(
    r"^(?:hey\s+)?(?:arelis\s*[,:]?\s*)?"
    r"(?:(?:please|can\s+you|could\s+you|would\s+you)\s+)*",
    re.IGNORECASE,
)
_TRAILING_PUNCT = re.compile(r"[.!?。！？]+$")
_COMPOUND_GUARD = re.compile(
    r"\b(?:and|then|into|type|write|search|click)\b",
    re.IGNORECASE,
)
_URL_LIKE = re.compile(r"(?i)(?:https?://|www\.|\.(?:com|org|net|io|dev|app|co)\b)")
_FILE_LIKE = re.compile(r"(?i)\.(?:py|txt|md|pdf|xlsx|csv|json|yaml|yml|docx|png|jpg)$")

_ARELIS_TILES = frozenset(
    {
        "history",
        "thinking",
        "days",
        "camera",
        "notify",
        "contacts",
        "chat",
        "reality",
        "solar",
        "earth",
        "settings",
        "inbox",
        "notes",
        "tasks",
        "goals",
        "workspace",
        "files",
        "memory",
    }
)
_NON_DESKTOP_OPEN = _ARELIS_TILES | frozenset(
    {
        "youtube",
        "gmail",
        "github",
        "reddit",
        "twitter",
        "x",
        "google",
        "calendar",
        "maps",
        "chrome",
        "edge",
        "firefox",
        "browser",
        "my browser",
        "your browser",
    }
)

_MEDIA_PLAY_PAUSE = re.compile(
    r"^(?:(?P<verb>pause|resume|play)\s+(?:(?:the|my)\s+)?(?:music|song|track|audio|media)"
    r"|play\s+pause)$",
    re.IGNORECASE,
)
_MEDIA_NEXT = re.compile(
    r"^(?:(?:next|skip)(?:\s+(?:the|this|a))?\s+(?:song|track|music)"
    r"|(?:next|skip)\s+track)$",
    re.IGNORECASE,
)
_MEDIA_PREV = re.compile(
    r"^(?:(?:previous|prev|last)(?:\s+(?:the|this))?\s+(?:song|track)"
    r"|go\s+back\s+a\s+track)$",
    re.IGNORECASE,
)
_VOL_MUTE = re.compile(
    r"^(?:un)?mute(?:\s+(?:the\s+)?(?:volume|sound|audio|pc|computer))?$",
    re.IGNORECASE,
)
_VOL_UP = re.compile(
    r"^(?:volume\s+up|turn\s+(?:the\s+)?volume\s+up|"
    r"turn\s+up\s+(?:the\s+)?volume|raise\s+(?:the\s+)?volume|louder)$",
    re.IGNORECASE,
)
_VOL_DOWN = re.compile(
    r"^(?:volume\s+down|turn\s+(?:the\s+)?volume\s+down|"
    r"turn\s+down\s+(?:the\s+)?volume|lower\s+(?:the\s+)?volume|quieter|softer)$",
    re.IGNORECASE,
)
_ARRANGE_THIS = re.compile(
    r"^(?P<mode>maximize|minimize|restore)(?:\s+(?:this|the|my)?\s*window)?$",
    re.IGNORECASE,
)
_ARRANGE_TARGET = re.compile(
    r"^(?P<mode>maximize|minimize|restore)\s+(?:(?:the|my)\s+)?"
    r"(?P<target>[A-Za-z0-9][A-Za-z0-9 .+-]{0,36})$",
    re.IGNORECASE,
)
_SNAP_THIS = re.compile(
    r"^snap\s+(?:(?:this|the|my)\s+window\s+)?(?P<side>left|right)$",
    re.IGNORECASE,
)
_SNAP_TARGET = re.compile(
    r"^snap\s+(?:(?P<side_pre>left|right)\s+(?:(?:the|my)\s+)?"
    r"(?P<target_post>[A-Za-z0-9][A-Za-z0-9 .+-]{0,36})"
    r"|(?:(?:the|my)\s+)?(?P<target_pre>[A-Za-z0-9][A-Za-z0-9 .+-]{0,36}?)\s+"
    r"(?P<side_post>left|right))$",
    re.IGNORECASE,
)
_FOCUS_TARGET = re.compile(
    r"^(?:switch\s+to|focus(?:\s+on)?|bring\s+up)\s+(?:(?:the|my)\s+)?"
    r"(?P<target>[A-Za-z0-9][A-Za-z0-9 .+-]{0,36})$",
    re.IGNORECASE,
)
_OPEN_APP = re.compile(
    r"^(?:open|launch|start)\s+(?:up\s+)?(?:(?:the|my)\s+)?"
    r"(?P<app>[A-Za-z0-9][A-Za-z0-9 .+-]{0,36})$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VoiceReflex:
    tool: str
    args: dict[str, Any]
    reply: str
    repeat: int = 1


def _strip_polite(text: str) -> str:
    clean = " ".join((text or "").strip().split())
    clean = _TRAILING_PUNCT.sub("", clean).strip()
    clean = _FILLER_PREFIX.sub("", clean).strip()
    clean = _TRAILING_PUNCT.sub("", clean).strip()
    return clean


def _valid_short_target(target: str) -> str | None:
    clean = " ".join((target or "").strip().split())
    if not clean or len(clean.split()) > 3:
        return None
    low = clean.lower()
    if low in _ARELIS_TILES or _URL_LIKE.search(clean) or _FILE_LIKE.search(clean):
        return None
    return clean


def match_voice_reflex(text: str) -> VoiceReflex | None:
    """Match an unambiguous single-step desktop/media/window voice command."""
    clean = _strip_polite(text)
    if not clean or _COMPOUND_GUARD.search(clean):
        return None

    m = _MEDIA_PLAY_PAUSE.match(clean)
    if m:
        verb = (m.group("verb") or "").lower()
        reply = (
            "Paused."
            if verb == "pause"
            else ("Playing." if verb in {"play", "resume"} else "Done.")
        )
        return VoiceReflex("desktop", {"action": "press", "key": "playpause"}, reply)
    if _MEDIA_NEXT.match(clean):
        return VoiceReflex("desktop", {"action": "press", "key": "nexttrack"}, "Skipped.")
    if _MEDIA_PREV.match(clean):
        return VoiceReflex("desktop", {"action": "press", "key": "prevtrack"}, "Previous track.")

    if _VOL_MUTE.match(clean):
        return VoiceReflex("desktop", {"action": "press", "key": "volumemute"}, "Toggled mute.")
    if _VOL_UP.match(clean):
        return VoiceReflex(
            "desktop", {"action": "press", "key": "volumeup"}, "Volume up.", repeat=3
        )
    if _VOL_DOWN.match(clean):
        return VoiceReflex(
            "desktop", {"action": "press", "key": "volumedown"}, "Volume down.", repeat=3
        )

    m = _ARRANGE_THIS.match(clean)
    if m:
        mode = m.group("mode").lower()
        past = {"maximize": "Maximized.", "minimize": "Minimized.", "restore": "Restored."}[mode]
        return VoiceReflex("desktop", {"action": mode}, past)

    m = _ARRANGE_TARGET.match(clean)
    if m:
        target = _valid_short_target(m.group("target"))
        if target is not None:
            mode = m.group("mode").lower()
            past = {"maximize": "Maximized", "minimize": "Minimized", "restore": "Restored"}[mode]
            return VoiceReflex("desktop", {"action": mode, "target": target}, f"{past} {target}.")

    m = _SNAP_THIS.match(clean)
    if m:
        side = m.group("side").lower()
        return VoiceReflex("desktop", {"action": f"snap_{side}"}, f"Snapped {side}.")

    m = _SNAP_TARGET.match(clean)
    if m:
        side = (m.group("side_pre") or m.group("side_post") or "").lower()
        raw_t = m.group("target_post") or m.group("target_pre") or ""
        target = _valid_short_target(raw_t)
        if side and target is not None:
            return VoiceReflex(
                "desktop",
                {"action": f"snap_{side}", "target": target},
                f"Snapped {target} {side}.",
            )

    m = _FOCUS_TARGET.match(clean)
    if m:
        target = _valid_short_target(m.group("target"))
        if target is not None:
            return VoiceReflex(
                "desktop",
                {"action": "focus", "target": target},
                f"Switched to {target}.",
            )

    m = _OPEN_APP.match(clean)
    if m:
        app = " ".join((m.group("app") or "").strip().split())
        low = normalize_name(app)
        if (
            app
            and len(app.split()) <= 3
            and low not in _NON_DESKTOP_OPEN
            and not _URL_LIKE.search(app)
            and not _FILE_LIKE.search(app)
            and refuse_launch_target(app) is None
        ):
            known_alias = low in DEFAULT_ALIASES and low != "files"
            if known_alias or is_known_installed_app(app):
                return VoiceReflex("desktop", {"action": "open", "target": app}, f"Opened {app}.")

    return None


async def try_voice_reflex(orchestrator: Any, text: str, *, source: str) -> bool:
    """Run an unambiguous voice desktop reflex without waking the LLM. True if handled."""
    if source != "voice":
        return False
    cfg = getattr(orchestrator, "config", None) or {}
    agent_cfg = cfg.get("agent") if isinstance(cfg, dict) else {}
    if isinstance(agent_cfg, dict) and not bool(agent_cfg.get("voice_reflex", True)):
        return False
    tools = getattr(orchestrator, "tools", None)
    if tools is None or tools.get("desktop") is None:
        return False
    reflex = match_voice_reflex(text)
    if reflex is None:
        return False
    cfg_dict = agent_cfg if isinstance(agent_cfg, dict) else {}
    if tools.needs_confirm(
        reflex.tool,
        reflex.args,
        confirm_writes=bool(cfg_dict.get("confirm_writes", True)),
        confirm_image=bool(cfg_dict.get("confirm_image", True)),
        confirm_send=bool(cfg_dict.get("confirm_send", True)),
        confirm_browser=bool(cfg_dict.get("confirm_browser", True)),
        confirm_desktop=bool(cfg_dict.get("confirm_desktop", True)),
        confirm_vision=bool(cfg_dict.get("confirm_vision", True)),
        confirm_run=bool(cfg_dict.get("confirm_run", True)),
        asked=True,
        ask_is_grant=bool(cfg_dict.get("ask_is_grant", True)),
    ):
        return False

    lock = getattr(orchestrator, "_turn_lock", None)
    ctx_mgr = lock if lock is not None else contextlib.nullcontext()
    async with ctx_mgr:
        from arelis.browser.hold import set_paused

        orchestrator._pause = False
        set_paused(False)
        desk = tools.get("desktop")
        if desk is not None and hasattr(desk, "reset_hands"):
            desk.reset_hands()
        await orchestrator.bus.publish(
            Event(EventType.TOOL_START, {"tool": reflex.tool, "args": dict(reflex.args)})
        )
        res = None
        for _ in range(max(1, reflex.repeat)):
            res = await tools.call(reflex.tool, **reflex.args)
            if not res.ok:
                break
        assert res is not None
        await orchestrator.bus.publish(
            Event(
                EventType.TOOL_RESULT,
                {
                    "tool": reflex.tool,
                    "ok": res.ok,
                    "output": res.output,
                    "data": dict(res.data or {}),
                },
            )
        )
        if res.ok:
            reply = reflex.reply
            if reflex.args.get("action") == "open" and res.output:
                first_line = res.output.splitlines()[0].strip()
                if first_line.startswith(("Opened ", "Focused ")):
                    reply = first_line
        else:
            first_line = (res.output or "").splitlines()[0].strip()
            reply = first_line or "I couldn't do that."
        memory = getattr(orchestrator, "memory", None)
        if memory is not None:
            memory.add("user", text)
            memory.add("assistant", reply, note="[tools used this turn: desktop]")
        await orchestrator._say(reply, status=False)
    return True
