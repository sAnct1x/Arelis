"""Settings apply and chrome prefs. Window methods stay as delegates."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt

from arelis.config import _parse_workspace_roots, deep_merge, merge_local_config
from arelis.paths import outputs_dir
from arelis.ui.layout_store import clamp_away_rest_min, save_ui_prefs
from arelis.ui.settings_dialog import SettingsDialog
from arelis.ui.voice_host import commit_voice_directions
from arelis.ui.window_resize import enable_win32_resize_frame
from arelis.workspace import RootEntry


def apply_workspace_roots(
    window,
    roots: list[dict[str, object]],
    *,
    preferred_active: str | None = None,
) -> None:
    """Persist named roots to config.local.yaml and hot-refresh the sandbox."""
    if not roots:
        window.thinking.append("Keep at least one workspace root.", kind="status")
        return
    try:
        named = _parse_workspace_roots(roots)
    except Exception as exc:
        window.thinking.append(f"Workspace roots rejected: {exc}", kind="status")
        return
    merge_local_config({"workspace": {"roots": named}})
    entries = [
        RootEntry(
            name=str(item["name"]),
            path=Path(str(item["path"])).resolve(),
            read_only=bool(item.get("read_only", False)),
        )
        for item in named
    ]
    want = preferred_active or window.workspace_roots.active
    try:
        window.workspace_roots.replace_roots(entries, preferred_active=want)
    except Exception as exc:
        window.thinking.append(f"Workspace roots update failed: {exc}", kind="status")
        return
    window.config.setdefault("workspace", {})
    window.config["workspace"]["named_roots"] = named
    window.config["workspace"]["roots"] = [entry["path"] for entry in named]
    window.config["_workspace"] = window.workspace_roots
    window.thinking.append(
        f"Workspace roots updated ({len(entries)}): "
        + ", ".join(window.workspace_roots.names()),
        kind="status",
    )


def apply_session_language(window, raw: Any) -> str:
    """Store the session language and make the live window follow it."""
    from arelis.i18n import apply_language
    from arelis.talk_language import normalize

    code = normalize(raw)
    window.config.setdefault("ui", {})["language"] = code
    merge_local_config({"ui": {"language": code}})
    apply_language(window, code)
    voice = getattr(window, "voice", None)
    stt = getattr(voice, "stt", None) if voice is not None else None
    loaded = str(getattr(stt, "_sherpa_lang", "") or "")
    if (
        voice is not None
        and getattr(window, "_live_stt_active", False)
        and loaded != code
    ):
        window._live_stt_active = bool(voice.start_live_stt())
    return code


def apply_settings(window, values: dict[str, Any]) -> None:
    voice_patch = values.get("voice") or {}
    presence_patch = values.get("presence") or {}
    ui_prefs = values.get("ui_prefs") or {}

    deep_merge(window.config.setdefault("voice", {}), {
        k: v
        for k, v in voice_patch.items()
        if k not in {"stt", "tts", "enabled", "_voice_restart_confirmed"}
    })
    if presence_patch:
        deep_merge(window.config.setdefault("presence", {}), presence_patch)
        if "close_to_tray" in presence_patch:
            window._close_to_tray = bool(presence_patch["close_to_tray"])

    merge_local_config(
        {
            "voice": {
                "input_device": str(voice_patch.get("input_device") or ""),
                "output_device": str(voice_patch.get("output_device") or ""),
                "output_volume": float(voice_patch.get("output_volume", 1.0)),
            },
            "presence": {
                "close_to_tray": bool(presence_patch.get("close_to_tray", True)),
            },
        }
    )

    ui_patch = values.get("ui") or {}
    if ui_patch.get("language"):
        apply_session_language(window, ui_patch.get("language"))
    if "scale" in ui_patch:
        from arelis.ui.scale import clamp_scale, scale_from_config

        new_scale = clamp_scale(ui_patch.get("scale"))
        old_scale = scale_from_config(window.config)
        window.config.setdefault("ui", {})["scale"] = new_scale
        merge_local_config({"ui": {"scale": new_scale}})
        if abs(new_scale - old_scale) > 0.001:
            window.thinking.append(
                "Restart Arelis to apply interface scale.",
                kind="status",
            )
    if "expand_thinking" in ui_patch:
        expand = bool(ui_patch["expand_thinking"])
        window.config.setdefault("ui", {})["expand_thinking"] = expand
        merge_local_config({"ui": {"expand_thinking": expand}})
        window.chat.set_expand_thinking_default(expand)
    if "sanctuary_smoke" in ui_patch:
        smoke = bool(ui_patch["sanctuary_smoke"])
        window.config.setdefault("ui", {})["sanctuary_smoke"] = smoke
        merge_local_config({"ui": {"sanctuary_smoke": smoke}})
        surface = getattr(window, "_quick_surface", None)
        set_fluid = getattr(surface, "set_fluid_enabled", None)
        if callable(set_fluid):
            from arelis.ui.persona_face.aether_fluid_fields import fluid_smoke_enabled

            set_fluid(fluid_smoke_enabled(window.config))
    notify_patch = ui_patch.get("notifications") or {}
    if notify_patch:
        deep_merge(
            window.config.setdefault("ui", {}).setdefault("notifications", {}),
            notify_patch,
        )
        merge_local_config({"ui": {"notifications": notify_patch}})
        window.notify_center.set_config(window.config)
        from arelis.ui.notify_host import sync_notify_surface

        sync_notify_surface(window)

    vision_before = str((window.config.get("models") or {}).get("vision") or "")

    agent_patch = values.get("agent") or {}
    if agent_patch:
        deep_merge(window.config.setdefault("agent", {}), agent_patch)
        merge_local_config({"agent": dict(agent_patch)})
        orch = getattr(window, "orchestrator", None)
        loop = getattr(orch, "_agent_loop", None) if orch is not None else None
        if loop is not None:
            for key in (
                "confirm_writes",
                "confirm_image",
                "confirm_send",
                "confirm_browser",
                "confirm_desktop",
                "confirm_vision",
                "confirm_run",
                "ask_is_grant",
            ):
                if key in agent_patch:
                    setattr(loop, key, bool(agent_patch[key]))
        window._schedule_readiness_probe()

    headroom = (values.get("llamacpp") or {}).get("avatar_headroom")
    lc_cfg = window.config.setdefault("llamacpp", {})
    if headroom is not None and bool(headroom) != (lc_cfg.get("avatar_headroom") is not False):
        # Read by llama_server_args the next time Arelis starts llama-server.
        lc_cfg["avatar_headroom"] = bool(headroom)
        merge_local_config({"llamacpp": {"avatar_headroom": bool(headroom)}})

    models_patch = values.get("models") or {}
    if models_patch:
        clean = {
            key: str(models_patch.get(key) or "").strip()
            for key in ("fast", "research", "vision")
            if str(models_patch.get(key) or "").strip()
        }
        if clean:
            deep_merge(window.config.setdefault("models", {}), clean)
            merge_local_config({"models": dict(clean)})
            router = getattr(window, "router", None)
            live = getattr(router, "models", None)
            if isinstance(live, dict):
                live.update(clean)
            probe = getattr(window, "_schedule_readiness_probe", None)
            if callable(probe):
                probe()

    workspace_patch = values.get("workspace") or {}
    if "roots" in workspace_patch:
        apply_workspace_roots(window, list(workspace_patch.get("roots") or []))

    if window.voice_controller is not None and "input_device" in voice_patch:
        window.voice_controller.set_input_device(str(voice_patch.get("input_device") or ""))
    if window.voice_controller is not None and "output_device" in voice_patch:
        window.voice_controller.set_output_device(str(voice_patch.get("output_device") or ""))
    if window.speech_player is not None:
        if "output_device" in voice_patch:
            window.speech_player.set_output_device(str(voice_patch.get("output_device") or ""))
        if "output_volume" in voice_patch:
            try:
                window.speech_player.set_volume(float(voice_patch["output_volume"]))
            except (TypeError, ValueError):
                pass

    if "always_on_top" in ui_prefs:
        apply_always_on_top(window, bool(ui_prefs["always_on_top"]))
    if "chat_font_scale" in ui_prefs:
        apply_chat_font_scale(window, float(ui_prefs["chat_font_scale"]))
    if "away_rest" in ui_prefs or "away_rest_min" in ui_prefs:
        if "away_rest" in ui_prefs:
            window._away_rest = bool(ui_prefs["away_rest"])
        if "away_rest_min" in ui_prefs:
            window._away_rest_min = clamp_away_rest_min(ui_prefs["away_rest_min"])
        save_ui_prefs(
            away_rest=window._away_rest,
            away_rest_min=window._away_rest_min,
        )
        if not window._away_rest and window._away_resting:
            from arelis.ui.idle_host import wake_from_away_rest

            wake_from_away_rest(window)
        else:
            from arelis.ui.idle_host import arm_away_rest_timer

            arm_away_rest_timer(window)

    def _ask_voice_restart(plan) -> bool:
        from arelis.ui.dialog import confirm

        return confirm(
            window,
            plan.heading,
            plan.message,
            confirm_text=plan.confirm_text,
            cancel_text=plan.cancel_text,
        )

    commit_voice_directions(
        window, voice_patch, confirm_restart=_ask_voice_restart
    )
    mail_patch = values.get("mail") or {}
    if mail_patch.get("address") or mail_patch.get("app_password"):
        from arelis.mail import save_account

        save_account(
            address=str(mail_patch.get("address") or ""),
            app_password=str(mail_patch.get("app_password") or ""),
        )

    backend_changed = False
    tools_patch = values.get("tools") or {}
    image_patch = tools_patch.get("image") or {}
    if "backend" in image_patch:
        from arelis.tools.sdcpp import resolve_backend

        backend = resolve_backend(str(image_patch.get("backend") or "sdcpp"))
        image_cfg = window.config.setdefault("tools", {}).setdefault("image", {})
        if str(image_cfg.get("backend") or "sdcpp") != backend:
            backend_changed = True
        image_cfg["backend"] = backend
        merge_local_config({"tools": {"image": {"backend": backend}}})

    vision_after = str((window.config.get("models") or {}).get("vision") or "")
    mail_set = bool(mail_patch.get("address") or mail_patch.get("app_password"))
    if mail_set or vision_after != vision_before or backend_changed:
        from arelis.core.tool_surface import refresh_session_tools

        refresh_session_tools(window, recheck_vl=vision_after != vision_before)


def apply_window_theme(window, theme_id: str, *, persist: bool = True) -> str:
    """Install a room palette and restyle the open window. No restart.

    The whole switch is one batch: no repaint until it is done, and her stage
    takes one region from the settled layout instead of one per chrome step.
    """
    from arelis.ui.phase_trace import PhaseTrace

    trace = PhaseTrace(f"theme to={theme_id}")
    stage = getattr(window, "persona_stage", None)
    batch = stage is not None and hasattr(stage, "begin_batch")
    window.setUpdatesEnabled(False)
    if batch:
        stage.begin_batch()
    try:
        return _apply_window_theme(window, theme_id, persist=persist, trace=trace)
    finally:
        if batch:
            stage.end_batch()
        window.setUpdatesEnabled(True)
        trace.mark("settle")
        trace.finish_after_repaint()


def _apply_window_theme(window, theme_id: str, *, persist: bool, trace=None) -> str:
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QComboBox, QDockWidget, QWidget

    from arelis.ui.dock_surface import apply_dock_surface
    from arelis.ui.glass import GlassFrame, Hairline
    from arelis.ui.theme import (
        PLATE,
        apply_theme,
        install_stylesheet,
        polish_combo_popup,
    )

    resolved = apply_theme(theme_id)
    window.config.setdefault("ui", {})["theme"] = resolved
    if persist:
        merge_local_config({"ui": {"theme": resolved}})

    install_stylesheet(window)
    # The Sentinels window is top-level, so the restyle above does not reach it.
    sentinels = getattr(window, "sentinel_window", None)
    if sentinels is not None:
        sentinels.apply_theme()
    if trace is not None:
        trace.mark("stylesheet")

    pal = window.palette()
    pal.setColor(window.backgroundRole(), QColor(*PLATE["seal"]))
    window.setPalette(pal)
    for frame in window.findChildren(GlassFrame):
        frame.update()
    for line in window.findChildren(Hairline):
        line.update()
    for dock in window.findChildren(QDockWidget):
        apply_dock_surface(dock)
    for combo in window.findChildren(QComboBox):
        polish_combo_popup(combo, compact=combo.count() <= 2)
    if trace is not None:
        trace.mark("surfaces")

    for child in window.findChildren(QWidget):
        refresh = getattr(child, "refresh_theme_icons", None)
        if callable(refresh):
            refresh()
    conversation = getattr(window, "conversation", None)
    if conversation is not None and hasattr(conversation, "refresh_theme_icons"):
        conversation.refresh_theme_icons()
    chat = getattr(window, "chat", None)
    if chat is not None:
        empty = getattr(chat, "empty", None)
        if empty is not None:
            empty.update()
            orbit = getattr(empty, "orbit", None)
            if orbit is not None:
                orbit.update()
        refresh_wash = getattr(chat, "refresh_bubble_wash", None)
        if callable(refresh_wash):
            refresh_wash()
    if trace is not None:
        # Includes her webview retint (setTint) through refresh_theme_icons.
        trace.mark("icons_webview")
    from arelis.ui.persona_stage import seat_persona

    seat_persona(window)
    window._sync_panel_margins()
    sync = getattr(window, "_sync_filament_face", None)
    if callable(sync):
        if trace is not None:
            trace.mark("seat")
        # Leaving Filament marks its own steps on this trace (leave_*), so
        # the Atria line says which one the tile relayout cost sits in.
        window._theme_trace = trace
        try:
            sync()
        finally:
            window._theme_trace = None
    if getattr(window, "_overseer_chat_suspend", None) is not None:
        from arelis.ui.sentinel_presence import suspend_chat_for_overseer

        suspend_chat_for_overseer(window)
    window.update()
    if trace is not None:
        trace.mark("layout")
    return resolved


def toggle_fullscreen(window) -> None:
    if window.isFullScreen():
        window.showNormal()
    else:
        window.showFullScreen()
    window._sync_chrome_state()
    window._apply_round_mask()


def toggle_always_on_top(window, checked: bool) -> None:
    apply_always_on_top(window, checked)


def apply_always_on_top(window, on: bool, *, persist: bool = True) -> None:
    window._always_on_top = bool(on)
    flags = window.windowFlags()
    if window._always_on_top:
        flags |= Qt.WindowType.WindowStaysOnTopHint
    else:
        flags &= ~Qt.WindowType.WindowStaysOnTopHint
    visible = window.isVisible()
    window.setWindowFlags(flags)
    if visible:
        window.show()  # showEvent re-applies WS_THICKFRAME for edge resize
    else:
        enable_win32_resize_frame(window)
    if hasattr(window, "act_always_on_top"):
        window.act_always_on_top.blockSignals(True)
        window.act_always_on_top.setChecked(window._always_on_top)
        window.act_always_on_top.blockSignals(False)
    if persist:
        save_ui_prefs(always_on_top=window._always_on_top)


def nudge_chat_font(window, delta: float) -> None:
    apply_chat_font_scale(window, window._chat_font_scale + delta)


def apply_chat_font_scale(window, scale: float, *, persist: bool = True) -> None:
    window._chat_font_scale = max(0.75, min(1.75, float(scale)))
    window.chat.set_text_scale(window._chat_font_scale)
    body = max(10, min(24, round(14 * window._chat_font_scale)))
    window.conversation.input.setStyleSheet(f"font-size: {body}px;")
    if persist:
        save_ui_prefs(chat_font_scale=window._chat_font_scale)


def _list_live_models(window) -> list[str]:
    """Synchronously probe the local model server for loaded model names."""
    import httpx

    from arelis.llm.llamacpp import model_names_from_props

    router = getattr(window, "router", None)
    provider = getattr(router, "provider", None)
    base_url = getattr(provider, "base_url", None)
    if not base_url:
        cfg = getattr(window, "config", None) or {}
        llama = cfg.get("llamacpp") if isinstance(cfg, dict) else None
        base_url = (llama or {}).get("base_url") if isinstance(llama, dict) else None
    url = str(base_url or "http://127.0.0.1:8080").rstrip("/")
    names: list[str] = []
    seen: set[str] = set()
    with httpx.Client(base_url=url, timeout=1.5) as client:
        resp = client.get("/v1/models")
        resp.raise_for_status()
        data = resp.json().get("data") or []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    tag = str(item["id"]).strip()
                    if tag and tag not in seen:
                        seen.add(tag)
                        names.append(tag)
        try:
            props_resp = client.get("/props")
            if props_resp.status_code < 400:
                for tag in model_names_from_props(props_resp.json()):
                    if tag not in seen:
                        seen.add(tag)
                        names.append(tag)
        except (httpx.HTTPError, ValueError):
            pass
    return names


def open_settings(window, tab: str = "") -> None:
    active_facts: list[dict[str, object]] = []
    if window.store is not None:
        active_facts = window.store.list_facts(status="active", limit=50)
    listen_live = False
    speak_live = False
    if window.voice is not None:
        listen_live = bool(window.voice.stt_enabled)
        speak_live = bool(window.voice.tts_enabled)
    dlg = SettingsDialog(
        window.config,
        always_on_top=window._always_on_top,
        chat_font_scale=window._chat_font_scale,
        away_rest=window._away_rest,
        away_rest_min=window._away_rest_min,
        active_facts=active_facts,
        parent=window,
        on_test_mic=lambda: settings_test_mic(window),
        on_test_speak=lambda: settings_test_speak(window),
        on_reset_layout=window._reset_layout,
        initial_tab=tab,
        listen_live=listen_live,
        speak_live=speak_live,
        list_models=lambda: _list_live_models(window),
    )
    dlg.applied.connect(lambda values: apply_settings(window, values))

    def _on_memory_fact(fact_ids: object, status: str) -> None:
        from arelis.ui.history_host import on_fact_decided

        on_fact_decided(window, fact_ids, status)
        if window.store is not None:
            dlg.set_active_facts(window.store.list_facts(status="active", limit=50))

    def _on_memory_edit(fact_id: int, text: str) -> None:
        if window.store is None:
            return
        if not window.store.edit_fact(int(fact_id), text):
            return
        window.thinking.append("fact updated", kind="status")
        dlg.set_active_facts(window.store.list_facts(status="active", limit=50))

    dlg.fact_decided.connect(_on_memory_fact)
    dlg.fact_edited.connect(_on_memory_edit)
    dlg.exec()


def settings_test_mic(window) -> str:
    if window.voice_controller is not None:
        problem = window.voice_controller.problem()
        if problem:
            return problem
        name = window.voice_controller.device_name() or "microphone"
        return f"Using {name}."
    from arelis.ui.audio import MicRecorder

    voice = window.config.get("voice") or {}
    mic = MicRecorder(
        sample_rate=int((voice.get("stt") or {}).get("sample_rate", 16000)),
        device_hint=str(voice.get("input_device") or ""),
        parent=window,
    )
    problem = mic.problem()
    if problem:
        return problem
    return f"Using {mic.device_name() or 'microphone'}."


def settings_test_speak(window) -> None:
    async def _speak() -> None:
        if window.voice is None or not window.voice.tts_enabled:
            raise RuntimeError("Speech is disabled.")
        out = outputs_dir() / "voice" / "settings_test.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        from arelis.talk_language import session_code

        lang = session_code(window.config)
        line = "这是阿瑞丽丝的语音测试。" if lang == "zh" else "Arelis settings test."
        path = await window.voice.tts.synthesize(line, out, language=lang)
        if window.speech_player is None:
            raise RuntimeError("No playback device.")
        window.speech_player.enqueue(path, utterance=0)

    fut = asyncio.run_coroutine_threadsafe(_speak(), window.loop)

    def _done(f) -> None:
        try:
            f.result()
        except Exception as exc:
            window.thinking.append(f"Speak test failed: {exc}", kind="status")

    fut.add_done_callback(_done)


def bind_settings(window) -> None:
    window.title_bar.settings_requested.connect(lambda: open_settings(window))
    window.readiness_strip.settings_requested.connect(
        lambda tab="": open_settings(window, tab)
    )

