"""Drive the Earth zone from Reality. Not a second product.

Enter/leave reparents knowledge, not the whole UI. Entities are ECEF.
The plate still paints ECLIPJ2000. dump writes a cited JSONL under
outputs/physics/earth. Enter turns Live on (distance-gated).
action=live off coasts the last published fix. Logging into a camera
you do not own is not a layer.
"""

from __future__ import annotations

from typing import Any

from arelis.earth.dump import dump_state
from arelis.earth.runtime import require_earth, stage_ok
from arelis.tools.base import ToolResult

WRITE_ACTIONS: frozenset[str] = frozenset()


class EarthTool:
    name = "earth"
    description = (
        "Earth zone inside Reality. "
        "enter opens an observer plate on Earth (every squawking plane, "
        "coastal ships when keyed, sats, UAV ADS-B, ISS, quakes, fires, radio, "
        "published camera pins). Individual cars are not a public feed. "
        "leave returns to solar. "
        "status reads the HUD. track/ride lock a contact id from status. "
        "layer toggles a named layer. search finds a label. dump writes a "
        "cited JSONL under outputs/physics/earth. enter turns Live on "
        "(distance-gated: space=sats, approach keeps sats and opens local "
        "planes, near adds boats, city=toggled layers in the look box); "
        "live=off coasts the last published fix. re-enter refetches. "
        "(every squawk + UAV), adsb.lol military, AISStream, Digitraffic AIS, "
        "BarentsWatch if keyed, CelesTrak TLE samples, Radio Browser, published "
        "camera catalogs worldwide (TfL, Caltrans, NYC, Singapore, Finland, "
        "Hong Kong, OSM), named roads when Streets is on, Open-Meteo, FIRMS if keyed, "
        "launches, EONET, OurAirports, NWS alerts, APRS, "
        "Sentinel-1 footprints, GFW SAR if keyed, national 511 catalogs, "
        "EMSC, METAR, SWPC aurora, SatNOGS, Space-Track if keyed, WAQI/OpenAQ if keyed. "
        "Owned RTSP/webcam look-from is live footage. Official publisher "
        "stills refresh on click. Stream URLs never stored. "
        "Owned face boxes stay local. Failures keep sim. "
        "VHF-deaf mid-ocean; a packet a keyed feed sent is still painted. "
        "We do not buy sat-AIS. Radar is not a hull name. Not a face index. "
        "Not logging into cameras you do not own. Closed verbs: enter Earth, "
        "leave Earth, take me to <place>. action=goto flies to a named "
        "continent, country, state, city, or home. Do not invent an ADS-B fix."
    )
    risk = "read"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "status",
                    "enter",
                    "leave",
                    "layer",
                    "track",
                    "ride",
                    "search",
                    "dump",
                    "live",
                    "coverage",
                    "goto",
                ],
                "description": "What to do",
            },
            "id": {"type": "string", "description": "Entity id for track/ride"},
            "layer": {"type": "string", "description": "Layer id for action=layer"},
            "on": {"type": "boolean", "description": "layer/live on or off"},
            "query": {"type": "string", "description": "search or goto text"},
        },
        "required": ["action"],
    }

    async def run(self, **kwargs: Any) -> ToolResult:
        raw_action = str(kwargs.get("action") or "").strip().lower()
        action = {
            "open": "enter",
            "show": "enter",
            "exit": "leave",
            "close": "leave",
            "info": "status",
            "state": "status",
            "fly": "goto",
            "flyto": "goto",
            "fly_to": "goto",
            "move": "goto",
            "layers": "layer",
            "find": "search",
        }.get(raw_action, raw_action)
        if action == "status":
            return self._status()
        if not stage_ok() and action not in {"status"}:
            return ToolResult(
                ok=False,
                output=(
                    "The Earth view is only there when you're running from source, "
                    "same as the solar system view."
                ),
                data={"fail_class": "fail:stage"},
            )
        earth = require_earth()
        try:
            from arelis.physics.telemetry import emit

            emit("earth_tool", action=action)
        except Exception:
            pass
        if action == "enter":
            note = earth.enter()
            try:
                from arelis.physics.runtime import get_system

                system = get_system()
            except Exception:
                system = None
            if system is not None:
                system.pending_inspect = "Earth"
                system.pending_enter_earth = True
            return ToolResult(
                ok=True,
                output=note + ". " + earth.status_line(),
                data={
                    "active": True,
                    "n": len(earth.store),
                    "counts": earth.store.counts(),
                    "live": earth.live,
                },
            )
        if action == "leave":
            path = None
            if earth.active:
                try:
                    path = dump_state(earth, trigger="leave")
                except OSError:
                    path = None
            note = earth.leave()
            try:
                from arelis.physics.runtime import get_system

                system = get_system()
            except Exception:
                system = None
            if system is not None:
                system.pending_enter_earth = False
            extra = f" Dumped {path}." if path is not None else ""
            return ToolResult(
                ok=True,
                output=note + extra,
                data={"active": False, "path": str(path) if path else None},
            )
        if action == "dump":
            if not earth.active:
                return ToolResult(
                    ok=False,
                    output="Not in Earth. enter first.",
                    data={"fail_class": "fail:empty"},
                )
            try:
                folder = dump_state(earth, trigger="dump")
            except OSError as exc:
                return ToolResult(
                    ok=False, output=str(exc), data={"fail_class": "fail:io"}
                )
            return ToolResult(
                ok=True,
                output=(
                    f"Dumped {len(earth.store)} entities to {folder}. "
                    "ECEF. Simulated layers labeled simulated. No GL still."
                ),
                data={"path": str(folder), "n": len(earth.store)},
            )
        if action == "layer":
            key = str(kwargs.get("layer") or "").strip().lower()
            on = kwargs.get("on")
            val = earth.set_layer(key, on if isinstance(on, bool) else None)
            if val is None:
                return ToolResult(
                    ok=False,
                    output=f"Unknown layer {key!r}.",
                    data={"fail_class": "fail:name", "layers": list(earth.layers)},
                )
            return ToolResult(
                ok=True,
                output=f"{key}={'on' if val else 'off'}",
                data={"layer": key, "on": val},
            )
        if action == "live":
            on = kwargs.get("on")
            earth.live = bool(on) if isinstance(on, bool) else (not earth.live)
            if earth.active and earth.live:
                earth._merge_live()
            mode = "live" if earth.live else "coasting"
            return ToolResult(
                ok=True,
                output=f"Earth feeds {mode}.",
                data={"live": earth.live},
            )
        if action == "track":
            eid = str(kwargs.get("id") or "").strip()
            hit = earth.track(eid)
            if hit is None:
                return ToolResult(
                    ok=False,
                    output=f"No entity {eid!r}.",
                    data={"fail_class": "fail:empty"},
                )
            return ToolResult(
                ok=True,
                output=f"Tracking {hit.label} ({hit.id}) {hit.freshness}.",
                data={"id": hit.id, "label": hit.label, "freshness": hit.freshness},
            )
        if action == "ride":
            eid = str(kwargs.get("id") or earth.track_id or "").strip()
            hit = earth.ride(eid)
            if hit is None:
                return ToolResult(
                    ok=False,
                    output="Name a contact id from status/search.",
                    data={"fail_class": "fail:empty"},
                )
            return ToolResult(
                ok=True,
                output=f"Riding {hit.label} ({hit.id}). Solar probes stay inspect-only.",
                data={"id": hit.id, "label": hit.label},
            )
        if action == "search":
            if not earth.active:
                return ToolResult(
                    ok=False,
                    output="Not in Earth. enter first.",
                    data={"fail_class": "fail:empty"},
                )
            q = str(kwargs.get("query") or kwargs.get("id") or "").strip()
            hits = earth.search(q)
            lines = [f"{e.label}  {e.id}  {e.layer}  {e.freshness}" for e in hits]
            return ToolResult(
                ok=True,
                output="\n".join(lines) if lines else f"No match for {q!r}.",
                data={"n": len(hits), "ids": [e.id for e in hits]},
            )
        if action == "goto":
            from arelis.earth.gazetteer import resolve_place
            from arelis.earth.geocode import ExtractedPlace, search_address

            place = ExtractedPlace(
                str(kwargs.get("query") or kwargs.get("id") or "")
            )
            q = place.text
            hit = resolve_place(place, earth) if q else None
            if hit is None and q.casefold() not in {"home", "here"}:
                found = search_address(place, limit=1, force=True)
                hit = found[0] if found else None
            if hit is None:
                if q.casefold() in {"home", "here"}:
                    return ToolResult(
                        ok=False,
                        output="Set a home city in your profile first.",
                        data={"fail_class": "fail:empty"},
                    )
                return ToolResult(
                    ok=False,
                    output=f"No place named {q!r} in the gazetteer.",
                    data={"fail_class": "fail:name"},
                )
            if abs(float(hit.lat)) < 1e-5 and abs(float(hit.lon)) < 1e-5:
                return ToolResult(
                    ok=False,
                    output=f"No place named {q!r}. Not a hop to 0, 0.",
                    data={"fail_class": "fail:name"},
                )
            if not earth.active:
                earth.enter()
            earth.request_goto(hit)
            try:
                from arelis.physics.runtime import get_system

                system = get_system()
            except Exception:
                system = None
            if system is not None and system.nbody.find("Earth") is not None:
                system.lock = "Earth"
                system.pending_inspect = "Earth"
                system.pending_enter_earth = True
            return ToolResult(
                ok=True,
                output=f"Flying to {hit.name}.",
                data={
                    "name": hit.name,
                    "kind": hit.kind,
                    "lat": hit.lat,
                    "lon": hit.lon,
                    "active": earth.active,
                },
            )
        if action == "coverage":
            notes = earth.coverage_notes() if earth.active else ["Not in Earth."]
            return ToolResult(
                ok=True,
                output="\n".join(notes),
                data={"notes": notes, "active": earth.active},
            )
        return ToolResult(
            ok=False,
            output=f"Unknown action {action!r}.",
            data={"fail_class": "fail:name"},
        )

    def _status(self) -> ToolResult:
        if not stage_ok():
            return ToolResult(
                ok=True,
                output=(
                    "The Earth view is only there when you're running from source."
                ),
                data={"stage": False, "active": False},
            )
        earth = require_earth()
        if not earth.active:
            return ToolResult(
                ok=True,
                output="Solar. Say enter Earth, or travel to Earth.",
                data={"active": False, "stage": True},
            )
        counts = earth.store.counts()
        bits = [earth.status_line()]
        bits.append(" ".join(f"{k}={v}" for k, v in counts.items() if v))
        if earth.track_id:
            hit = earth.get(earth.track_id)
            if hit is not None:
                bits.append(f"{hit.label} {hit.cite}")
        return ToolResult(
            ok=True,
            output="\n".join(bits),
            data={
                "active": True,
                "live": earth.live,
                "counts": counts,
                "track_id": earth.track_id,
                "ride_id": earth.ride_id,
                "n": len(earth.store),
            },
        )
