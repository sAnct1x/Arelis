"""Reality plate host. ArelisWindow only toggles this behind the stage grant.

Offering the plate still goes through ``world_stage_allowed``, installer
trees and wheels must not show the chip, the View item, or the window.
Attach lives here so the main window does not build the plate itself.
Verb and tile handlers take ``window`` first so the integrator can drop
the ArelisWindow mirrors.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from arelis.spatial.grant import world_stage_allowed
from arelis.spatial.verbs import (
    PhysicsAct,
    classify_physics_act,
    is_time_verb,
    is_toy_verb,
    speech_body_names,
)

if TYPE_CHECKING:
    from arelis.spatial.scene import WorldScene
    from arelis.ui.world_window import WorldWindow

_PLATE_ONLY = (
    "The 3D view is only there when you're running from source. "
    "It is not in the installed app."
)

_DOCK_TILES = (
    "history",
    "notifications",
    "camera",
    "contacts",
    "calendar",
)


def world_available() -> bool:
    """The plate exists in this copy. Wraps ``world_stage_allowed``."""
    return world_stage_allowed()


def should_offer_world(room_id: str | None = None) -> bool:
    """Source-checkout stage. room_id is ignored; Reality is not a room."""
    del room_id
    return world_available()


def attach_world(scene: WorldScene, parent: Any = None) -> WorldWindow:
    """Build the floating plate. Hidden until the window toggles it."""
    from arelis.ui.world_window import WorldWindow

    window = WorldWindow(scene, parent)
    window.hide()
    return window


def show_world(
    window: WorldWindow,
    owner_geo: Any,
    *,
    page: str = "",
    placed: bool = False,
) -> bool:
    """Place (once), show, and open the chooser / solar / hands page."""
    if not placed:
        window.move(owner_geo.x() + 48, owner_geo.y() + 48)
        placed = True
    window.show()
    window.raise_()
    if page == "hands":
        window.enter_hands()
    elif page == "earth":
        window.enter_earth()
    else:
        window.enter_solar()
    return placed


def tool_may_show_solar(window: Any, payload: dict) -> bool:
    """A tool result may land on the solar page in two cases.

    The page is already the visible one, or this tile call's existing
    page field is solar. Result text is not a request. The result event
    does not carry the call, so TOOL_START stashes those fields.
    """
    plate = getattr(window, "world_window", None)
    solar = getattr(plate, "solar_v2", None) if plate is not None else None
    if plate is not None and solar is not None:
        try:
            hidden = plate.isHidden() or not solar.isVisible()
        except RuntimeError:
            hidden = True
        if not hidden:
            active = getattr(plate, "solar_active", None)
            if not callable(active) or bool(active()):
                return True
    if str(payload.get("tool") or "") != "tile":
        return False
    raw = payload.get("args")
    args = raw if isinstance(raw, dict) else None
    if args is None:
        stashed = getattr(window, "_solar_view_args", None)
        if isinstance(stashed, dict) and stashed.get("tool") == payload.get("tool"):
            stored = stashed.get("args")
            args = stored if isinstance(stored, dict) else None
    if not isinstance(args, dict):
        return False
    return str(args.get("page") or "").strip().lower() == "solar"


def hide_world(window: WorldWindow | None) -> None:
    """Put the plate away. Does not reset the sandbox scene."""
    if window is None:
        return
    window.hide()


def open_world(window) -> None:
    window.act_world.setChecked(True)
    toggle_world(window, True)


def toggle_world(window, checked: bool, page: str = "", *, force: bool = False) -> None:
    from arelis.ui.idle_host import note_engagement, sync_idle_mode
    from arelis.ui.theme import active_theme

    note_engagement(window)
    if not world_available():
        window.act_world.setChecked(False)
        if checked:
            window.thinking.append(_PLATE_ONLY, kind="status")
        return
    if checked:
        if not force and not should_offer_world():
            window.act_world.setChecked(False)
            window.thinking.append(_PLATE_ONLY, kind="status")
            return
        window._world_placed = show_world(
            window.world_window,
            window.frameGeometry(),
            page=page,
            placed=getattr(window, "_world_placed", False),
        )
        if active_theme() == "filament":
            window._filament_dress_tile(window.world_window, "reality")
            window._filament_place_near_title(window.world_window, "reality")
    else:
        if active_theme() == "filament":
            from arelis.ui.filament_tile import flush_tile_geom

            flush_tile_geom(window.world_window)
        hide_world(window.world_window)
    sync_idle_mode(window)


def hide_and_reset_world(window) -> None:
    """Reset the sandbox scene and hide the Reality plate."""
    window.world_scene.reset()
    if hasattr(window, "world_depth"):
        window.world_depth.reset()
    hide_world(getattr(window, "world_window", None))
    plate = getattr(window, "world_window", None)
    if plate is not None:
        plate.panel.refresh()
    if hasattr(window, "act_world"):
        window.act_world.setChecked(False)


_SPEECH_OPENS_PLATE = frozenset(
    {
        "lab",
        "goto_earth",
        "enter_earth",
        "leave_earth",
        "travel",
        "inspect_body",
        "reset_view",
        "overlay",
        "earth_layer",
        "earth_look",
        "ride_iss",
    }
)


def try_physics_verb(window, text: str) -> bool:
    """Closed lexicon. True when it must not start a turn."""
    act = classify_physics_act(text, names=speech_body_names())
    if not act:
        return False
    plate = getattr(window, "world_window", None)
    plate_up = bool(plate is not None and not plate.isHidden())
    if act.verb not in _SPEECH_OPENS_PLATE and not plate_up:
        return False
    # A failed lookup is the reply. "Done: goto_earth X." on a miss was a
    # success line for a flight that never left (issue 430).
    failed = apply_physics_act(window, act)
    _speak_closed(window, failed or _physics_closed_line(act))
    return True


def try_tile_speech(window, text: str) -> bool:
    """View-menu tiles and desk chrome. Reality already went through verbs."""
    from arelis.core.desk_guide import desk_guide_text, match_desk_guide
    from arelis.core.tile_complete import (
        match_desk_intent,
        match_tile_intent,
        world_page_for,
    )

    if match_desk_guide(text):
        _speak_closed(window, desk_guide_text())
        return True
    desk = match_desk_intent(text)
    if desk:
        return _apply_desk_speech(window, desk)
    hit = match_tile_intent(text)
    if not hit:
        return False
    action, name = hit
    if not name and action == "close":
        from arelis.ui.hands_desk import front_tile_key

        name = front_tile_key(window)
    if not name:
        return False
    page = world_page_for(text) if name == "world" else ""
    show = action == "open"
    apply_tile(window, name, show=show, page=page)
    if show:
        window._filament_front = name
    elif getattr(window, "_filament_front", "") == name:
        window._filament_front = ""
    verb = "Opened" if show else "Closed"
    _speak_closed(window, f"{verb} the {name} tile.")
    return True


def _apply_desk_speech(window, desk: tuple[str, str]) -> bool:
    kind, arg = desk
    if kind == "span":
        from arelis.ui.filament_desk import filament_set_span

        filament_set_span(window, int(arg))
        _speak_closed(window, f"Span {arg}.")
        return True
    return False


def _physics_closed_line(act: PhysicsAct) -> str:
    verb = str(getattr(act, "verb", "") or "")
    name = str(getattr(act, "name", "") or "")
    if verb == "enter":
        return "Entered Earth."
    if verb == "leave":
        return "Left Earth."
    if verb == "lab":
        return "Opened the solar lab." if getattr(act, "on", True) else "Closed the solar lab."
    if verb == "travel" and name:
        return f"Traveling to {name}."
    if name:
        return f"Done: {verb} {name}."
    return f"Done: {verb}."


def _speak_closed(window, text: str) -> None:
    """Write a closed-verb line so leftover chat from a prior turn is not reused."""
    chat = getattr(window, "chat", None)
    if chat is None or not text:
        return
    try:
        chat.begin_assistant()
        chat.finish_assistant(text)
    except Exception:
        pass


def apply_physics_verb(
    window,
    verb: str,
    *,
    name: str = "",
    flag: str = "",
    on: bool | None = None,
    page: str = "",
) -> None:
    apply_physics_act(
        window,
        PhysicsAct(verb=verb, name=name, flag=flag, on=on, page=page),
    )


def apply_physics_act(window, act: PhysicsAct) -> str | None:
    """Run the act. Returns the failure line when the place lookup failed."""
    from arelis.physics.runtime import get_system

    verb = act.verb
    if verb == "lab":
        apply_tile(window, "world", show=bool(act.on), page=act.page)
        return
    if verb == "overlay":
        apply_tile(window, "world", show=True, page="solar")
        system = get_system()
        if system is None:
            window.thinking.append("No solar system loaded", kind="status")
            return
        val = system.apply_overlay(act.flag, on=act.on)
        if val is None:
            window.thinking.append(f"unknown overlay {act.flag}", kind="status")
            return
        window.thinking.append(f"{act.flag}={val}", kind="status")
        touch_solar(window)
        return
    if verb == "travel":
        apply_tile(window, "world", show=True, page="solar")
        system = get_system()
        if system is None:
            window.thinking.append("No solar system loaded", kind="status")
            return
        name = (act.name or "").strip()
        if not name:
            name = str(system.lock or "")
        if not name:
            window.thinking.append(
                "Name a body, or inspect one first.", kind="status"
            )
            return
        if system.nbody.find(name) is None:
            window.thinking.append(f"No body named {name!r}", kind="status")
            return
        system.lock = name
        system.pending_inspect = name
        system.pending_travel = name
        window.thinking.append(f"flying to {name}", kind="status")
        touch_solar(window)
        return
    if verb == "inspect_body":
        apply_tile(window, "world", show=True, page="solar")
        system = get_system()
        if system is None:
            window.thinking.append("No solar system loaded", kind="status")
            return
        name = (act.name or "").strip()
        if not name or system.nbody.find(name) is None:
            window.thinking.append(f"No body named {name!r}", kind="status")
            return
        system.lock = name
        system.pending_inspect = name
        window.thinking.append(f"inspecting {name}", kind="status")
        touch_solar(window)
        return
    if verb == "reset_view":
        apply_tile(window, "world", show=True, page="solar")
        system = get_system()
        if system is None:
            window.thinking.append("No solar system loaded", kind="status")
            return
        system.pending_reset = True
        window.thinking.append("reset view", kind="status")
        touch_solar(window)
        return
    if verb == "enter_earth":
        apply_tile(window, "world", show=True, page="earth")
        window.thinking.append("Entered Earth Zone.", kind="status")
        return
    if verb == "leave_earth":
        plate = getattr(window, "world_window", None)
        if plate is not None and getattr(plate, "earth_active", lambda: False)():
            plate.enter_solar()
            window.thinking.append("Returned to Solar System.", kind="status")
            return
        window.thinking.append("already solar", kind="status")
        return
    if verb == "goto_earth":
        from arelis.earth.gazetteer import resolve_place

        query = (act.name or "").strip()
        hit = resolve_place(query)
        if hit is None:
            from arelis.earth.geocode import ExtractedPlace, cached_place, search_address

            hit = cached_place(query)
            if (
                hit is None
                and query
                and query.casefold() not in {"home", "here"}
            ):
                found = search_address(ExtractedPlace(query), limit=1, force=True)
                hit = found[0] if found else None
        if hit is None:
            if query.casefold() in {"home", "here"}:
                miss = "Set a home city in your profile first."
            else:
                miss = f"I don't know a place named {query!r}."
            window.thinking.append(miss, kind="status")
            return miss
        if not world_available():
            window.thinking.append(_PLATE_ONLY, kind="status")
            return _PLATE_ONLY
        toggle_world(window, True, page="earth", force=True)
        plate = getattr(window, "world_window", None)
        v2 = getattr(getattr(plate, "earth_v2", None), "controller", None)
        if v2 is not None:
            alt_km = 2500.0 if hit.kind in {"continent", "country"} else 40.0
            v2.flyTo(float(hit.lat), float(hit.lon), alt_km)
        window.thinking.append(f"flying to {hit.name}", kind="status")
        return
    if verb == "ride_iss":
        apply_tile(window, "world", show=True, page="earth")
        plate = getattr(window, "world_window", None)
        v2 = getattr(getattr(plate, "earth_v2", None), "controller", None)
        if v2 is not None:
            v2.flyToIss()
        window.thinking.append("tracking ISS", kind="status")
        return
    if verb == "earth_layer":
        apply_tile(window, "world", show=True, page="earth")
        plate = getattr(window, "world_window", None)
        v2 = getattr(getattr(plate, "earth_v2", None), "controller", None)
        key = (act.flag or "").strip().lower()
        on = act.on
        if v2 is not None and key in v2._layers:
            want = bool(on) if isinstance(on, bool) else (not v2._layers[key])
            if v2._layers[key] != want:
                v2.toggleLayer(key)
            window.thinking.append(f"{key}={'on' if want else 'off'}", kind="status")
        else:
            window.thinking.append(f"unknown layer {key}", kind="status")
        return
    if verb == "earth_look":
        apply_tile(window, "world", show=True, page="earth")
        alts_km = {
            "space": 14000.0,
            "approach": 800.0,
            "near": 80.0,
            "city": 18.0,
            "street": 2.5,
        }
        alt_km = alts_km.get((act.name or "").strip().lower())
        if alt_km is None:
            window.thinking.append("unknown look", kind="status")
            return
        plate = getattr(window, "world_window", None)
        v2 = getattr(getattr(plate, "earth_v2", None), "controller", None)
        if v2 is not None:
            v2.flyTo(float(v2.camLat), float(v2.camLon), alt_km)
        window.thinking.append(f"look {act.name} at {alt_km:.0f} km", kind="status")
        return
    if is_time_verb(verb):
        system = get_system()
        if system is None:
            window.thinking.append("No solar system loaded", kind="status")
            return
        if verb == "pause":
            system.paused = True
        elif verb == "resume":
            system.paused = False
        elif verb == "step":
            system.step_once()
        elif verb == "faster":
            system.set_rate(min(1.0e7, system.rate * 10.0))
        elif verb == "slower":
            system.set_rate(system.rate / 10.0)
        elif verb == "realtime":
            system.go_realtime()
        elif verb == "hour":
            system.set_rate(3_600.0)
        elif verb == "day":
            system.set_rate(86_400.0)
        elif verb == "year":
            system.set_rate(365.25 * 86_400.0)
        elif verb == "fly":
            system.enter_inspect()
        elif verb == "inspect":
            system.enter_inspect()
        window.thinking.append(
            f"{verb}  rate={system.rate:g}  t={system.t:.3e}s",
            kind="status",
        )
        touch_solar(window)
        return
    system = get_system()
    if system is not None and is_toy_verb(verb):
        if verb == "freeze":
            system.paused = True
            window.thinking.append("pause  (freeze is the sandbox word)", kind="status")
            return
        if verb == "unfreeze":
            system.paused = False
            window.thinking.append("resume  (unfreeze is the sandbox word)", kind="status")
            return
        window.thinking.append(
            "No discs in Reality. Spawn a particle, belt tracer, or L4 from "
            "the ⋯ menu. WASD flies the inspect camera. heavier/lighter would "
            "change a mass, that is solar impulse/add_planet with Allow.",
            kind="status",
        )
        return
    result = window.world_scene.apply_verb(verb)
    if hasattr(window, "world_window"):
        window.world_window.panel.refresh()
    if result:
        mass = result.get("mass")
        frozen = result.get("frozen")
        bits = [str(result.get("verb") or verb)]
        if isinstance(mass, (int, float)):
            bits.append(f"{mass:.2f}×")
        if frozen:
            bits.append("frozen")
        window.thinking.append(" ".join(bits), kind="status")
    else:
        window.thinking.append("Nothing is held", kind="status")


def touch_solar(window) -> None:
    if hasattr(window, "world_window") and window.world_window.solar_active():
        window.world_window.solar_v2.update()


def _dock_toggle(window, key: str):
    """View-menu dock: window_docks.toggle_* if present, else window._toggle_*."""
    docks = None
    try:
        from arelis.ui import window_docks as docks
    except ImportError:
        docks = None
    name = f"toggle_{key}"
    if docks is not None:
        fn = getattr(docks, name, None)
        if callable(fn):
            return lambda show, _fn=fn: _fn(window, show)
    return getattr(window, f"_{name}")


def apply_tile(window, name: str, *, show: bool, page: str = "") -> None:
    """Show or hide a View-menu tile from the tile tool."""
    from arelis.ui.theme import active_theme

    key = (name or "").strip().lower()
    mapping = {
        "history": window.act_history,
        "notifications": window.act_notifications,
        "camera": window.act_camera,
        "contacts": window.act_contacts,
        "calendar": window.act_calendar,
        "world": window.act_world,
    }
    if key == "chat":
        if active_theme() == "filament":
            window._filament_set_chat_open(show)
        return
    action = mapping.get(key)
    if action is None:
        return
    action.setChecked(show)
    if key == "world":
        toggle_world(window, show, page=page)
        return
    if key in _DOCK_TILES:
        _dock_toggle(window, key)(show)
        return


def on_world_window_closed(window) -> None:
    from arelis.ui.idle_host import sync_idle_mode

    window.act_world.setChecked(False)
    window._calendar_sync_timer.stop()
    window._calendar_sync_watchdog.stop()
    sync_idle_mode(window)


def bind_world(window) -> None:
    """Wire Reality chip and plate-closed onto this window."""
    window.conversation.world_requested.connect(lambda: open_world(window))
    window.world_window.closed.connect(lambda: on_world_window_closed(window))
