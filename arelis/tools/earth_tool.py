"""Drive Reality Earth Zone V2 (native Qt Quick 3D globe).

Controls live OSINT/telemetry layers (flights, military, satellites, ISS,
maritime vessels, quakes, hazards, weather radar, live cameras, 3D buildings,
submarine cables & IXPs), basemaps, DVR telemetry recording/rewind, MP4
capture, persistent Watch Zones, and place navigation.
"""

from __future__ import annotations

from typing import Any

from arelis.spatial.grant import world_stage_allowed
from arelis.tools.base import ToolResult

WRITE_ACTIONS: frozenset[str] = frozenset()


class EarthTool:
    name = "earth"
    description = (
        "Earth Zone V2 in Reality (Qt Quick 3D globe): live flights, military, "
        "satellites, ISS, vessels, quakes, hazards, radar, cameras, 3D buildings, "
        "cables/IXPs, DVR record/rewind, MP4 capture, Watch Zones, basemaps. "
        "Do not invent telemetry."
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
                    "search",
                    "goto",
                    "record",
                    "rewind",
                    "watch",
                    "basemap",
                ],
            },
            "id": {"type": "string"},
            "on": {"type": "boolean"},
            "query": {"type": "string"},
        },
        "required": ["action"],
    }

    @staticmethod
    def _v2():
        try:
            from arelis.ui.reality_earth_bridge import get_active_earth_v2

            return get_active_earth_v2()
        except Exception:
            return None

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
            "ride": "track",
        }.get(raw_action, raw_action)

        if not world_stage_allowed():
            return ToolResult(
                ok=action == "status",
                output=(
                    "The Earth view is only there when you're running from source, "
                    "same as the solar system view."
                ),
                data={"stage": False, "active": False, "fail_class": "fail:stage"},
            )

        v2 = self._v2()
        if action == "status":
            if v2 is None:
                return ToolResult(
                    ok=True,
                    output="Earth Zone V2 is not open yet. Open Reality → Earth Zone first.",
                    data={"active": False, "stage": True},
                )
            return self._status_v2(v2)

        if v2 is None:
            return ToolResult(
                ok=False,
                output="Earth Zone V2 is not open yet. Open Reality → Earth Zone first.",
                data={"fail_class": "fail:inactive"},
            )

        try:
            from arelis.physics.telemetry import emit

            emit("earth_tool", action=action)
        except Exception:
            pass

        if action == "enter":
            v2.start()
            return self._status_v2(v2)

        if action == "leave":
            v2.stop()
            return ToolResult(
                ok=True,
                output="Left Earth Zone V2.",
                data={"active": False, "v2": True},
            )

        if action == "layer":
            key = (
                str(kwargs.get("layer") or kwargs.get("query") or kwargs.get("id") or "")
                .strip()
                .lower()
            )
            if key in {"buildings", "radar"}:
                return self._run_v2_command(v2, key, kwargs)
            on = kwargs.get("on")
            if key not in v2._layers:
                return ToolResult(
                    ok=False,
                    output=f"Unknown layer {key!r}.",
                    data={"fail_class": "fail:name", "layers": sorted(v2._layers)},
                )
            want = bool(on) if isinstance(on, bool) else (not v2._layers[key])
            if v2._layers[key] != want:
                v2.toggleLayer(key)
            return ToolResult(
                ok=True,
                output=f"{key}={'on' if want else 'off'}",
                data={"layer": key, "on": want, "v2": True},
            )

        if action == "track":
            eid = str(kwargs.get("id") or "").strip()
            if eid.lower() in {"iss", "norad:25544"}:
                v2.flyToIss()
                return ToolResult(
                    ok=True,
                    output="Tracking and flying to the ISS.",
                    data={"id": "iss", "label": "ISS", "v2": True},
                )
            ent = v2._latest_entities.get(eid)
            if ent is None:
                return ToolResult(
                    ok=False,
                    output=f"No live entity {eid!r}.",
                    data={"fail_class": "fail:empty"},
                )
            v2.selectEntity(eid)
            v2.flyTo(ent.lat, ent.lon, 2200.0 if ent.layer == "iss" else 35.0)
            return ToolResult(
                ok=True,
                output=f"Tracking {ent.name} ({ent.id}) via {ent.source}.",
                data={"id": ent.id, "label": ent.name, "layer": ent.layer, "v2": True},
            )

        if action == "search":
            q = str(kwargs.get("query") or kwargs.get("id") or "").strip()
            ql = q.lower()
            hits = [
                e
                for e in v2._latest_entities.values()
                if not ql or ql in e.name.lower() or ql in e.layer.lower() or ql in e.id.lower()
            ][:20]
            lines = [
                f"{e.name}  {e.id}  [{e.layer}]  {e.lat:.3f},{e.lon:.3f}  ({e.source})"
                for e in hits
            ]
            return ToolResult(
                ok=True,
                output="\n".join(lines) if lines else f"No live Earth V2 match for {q!r}.",
                data={"n": len(hits), "ids": [e.id for e in hits], "v2": True},
            )

        if action == "goto":
            q_raw = str(kwargs.get("query") or kwargs.get("id") or "").strip()
            if not q_raw:
                return ToolResult(
                    ok=False,
                    output="Provide a place name or 'ISS' for goto.",
                    data={"fail_class": "fail:empty"},
                )
            if q_raw.lower() == "iss":
                v2.flyToIss()
                return ToolResult(
                    ok=True,
                    output="Tracking and flying to the ISS.",
                    data={"name": "ISS", "v2": True},
                )
            matches = v2._feeds.search_places(q_raw)
            if matches:
                top = matches[0]
                v2.flyTo(float(top["lat"]), float(top["lon"]), float(top.get("alt_km") or 40.0))
                return ToolResult(
                    ok=True,
                    output=(
                        f"Flying Earth Zone to {top['name']} "
                        f"({top['lat']:.3f}°, {top['lon']:.3f}°)."
                    ),
                    data={"name": top["name"], "lat": top["lat"], "lon": top["lon"], "v2": True},
                )
            from arelis.earth.gazetteer import resolve_place
            from arelis.earth.geocode import ExtractedPlace, search_address

            place = ExtractedPlace(q_raw)
            hit = resolve_place(place)
            if hit is None and place.text.casefold() not in {"home", "here"}:
                found = search_address(place, limit=1, force=True)
                hit = found[0] if found else None
            if hit is None:
                if place.text.casefold() in {"home", "here"}:
                    return ToolResult(
                        ok=False,
                        output="Set a home city in your profile first.",
                        data={"fail_class": "fail:empty"},
                    )
                return ToolResult(
                    ok=False,
                    output=f"No place named {place.text!r} found.",
                    data={"fail_class": "fail:name"},
                )
            alt_km = 2500.0 if hit.kind in {"continent", "country"} else 40.0
            v2.flyTo(float(hit.lat), float(hit.lon), alt_km)
            return ToolResult(
                ok=True,
                output=f"Flying Earth Zone to {hit.name} ({hit.lat:.3f}°, {hit.lon:.3f}°).",
                data={"name": hit.name, "lat": hit.lat, "lon": hit.lon, "v2": True},
            )

        if action in {"record", "rewind", "watch", "basemap", "buildings", "radar"}:
            return self._run_v2_command(v2, action, kwargs)

        return ToolResult(
            ok=False,
            output=f"Unknown action {action!r}.",
            data={"fail_class": "fail:name"},
        )

    def _status_v2(self, v2: Any) -> ToolResult:
        counts = {row["id"]: row["count"] for row in v2.layersModel if row.get("enabled")}
        alerts = [a["summary"] for a in v2.watchAlerts]
        lines = [
            f"Earth Zone V2 ({v2.mode.upper()}) · {v2.utcText} · {v2.basemap} · {v2.fps} FPS",
            f"Camera: {v2.camLat:.2f}°, {v2.camLon:.2f}° @ {int(v2.camAltKm)} km · {v2.tileInfo}",
            f"API: {v2.apiSummary} · 3D Buildings: {v2.buildingCount} "
            f"· DVR sessions: {len(v2.dvrSessions)}",
            "Active layers: " + ", ".join(f"{k}={v}" for k, v in counts.items()),
        ]
        if alerts:
            lines.append("Watch Alerts: " + " | ".join(alerts))
        return ToolResult(
            ok=True,
            output="\n".join(lines),
            data={
                "active": True,
                "v2": True,
                "mode": v2.mode,
                "basemap": v2.basemap,
                "counts": counts,
                "api_summary": v2.apiSummary,
                "watch_alerts": v2.watchAlerts,
                "dvr_recording": v2.dvrRecording,
                "mp4_recording": v2.mp4Recording,
            },
        )

    def _run_v2_command(self, v2: Any, action: str, kwargs: dict[str, Any]) -> ToolResult:
        if action == "record":
            kind = str(kwargs.get("kind") or kwargs.get("query") or "dvr").strip().lower()
            on = kwargs.get("on")
            if kind == "mp4":
                want = bool(on) if isinstance(on, bool) else (not v2.mp4Recording)
                if v2.mp4Recording != want:
                    v2.toggleMp4Record()
                return ToolResult(
                    ok=True,
                    output=(
                        f"MP4 capture {'started' if v2.mp4Recording else 'stopped'}: "
                        f"{v2.lastMp4Path}"
                    ),
                    data={"kind": "mp4", "recording": v2.mp4Recording, "path": v2.lastMp4Path},
                )
            want = bool(on) if isinstance(on, bool) else (not v2.dvrRecording)
            if v2.dvrRecording != want:
                v2.toggleDvrRecord()
            return ToolResult(
                ok=True,
                output=(
                    f"DVR telemetry recording {'started' if v2.dvrRecording else 'stopped'} "
                    f"({len(v2.dvrSessions)} sessions)."
                ),
                data={"kind": "dvr", "recording": v2.dvrRecording, "sessions": len(v2.dvrSessions)},
            )
        if action == "rewind":
            on = kwargs.get("on")
            if on is False:
                v2.returnToLive()
                return ToolResult(
                    ok=True, output="Returned Earth Zone to LIVE NOW.", data={"mode": "live"}
                )
            rate_val = kwargs.get("rate")
            if rate_val is None:
                rate_val = kwargs.get("value")
            rate = float(rate_val if rate_val is not None else -5.0)
            v2.setDvrRate(rate)
            return ToolResult(
                ok=True,
                output=f"Earth DVR playback set to {v2.dvrRateLabel} ({v2.mode}).",
                data={"mode": v2.mode, "rate": v2.dvrRate},
            )
        if action == "watch":
            on = kwargs.get("on")
            q = str(kwargs.get("query") or "").strip()
            rad = float(kwargs.get("radius_km") or kwargs.get("value") or 50.0)
            if on is False and kwargs.get("id"):
                v2.removeWatchZone(int(kwargs["id"]))
                return ToolResult(
                    ok=True,
                    output=f"Removed watch zone {kwargs['id']}.",
                    data={"zones": v2.watchZones},
                )
            if q:
                matches = v2._feeds.search_places(q)
                if matches:
                    top = matches[0]
                    v2.addWatchZone(top["name"], float(top["lat"]), float(top["lon"]), rad)
                    return ToolResult(
                        ok=True,
                        output=f"Added {int(rad)} km Watch Zone over {top['name']}.",
                        data={"zones": v2.watchZones, "alerts": v2.watchAlerts},
                    )
            v2.addWatchZoneHere()
            return ToolResult(
                ok=True,
                output=f"Added Watch Zone at current view ({len(v2.watchZones)} active).",
                data={"zones": v2.watchZones, "alerts": v2.watchAlerts},
            )
        if action == "basemap":
            style = str(kwargs.get("query") or "satellite").strip().lower()
            v2.setBasemap(style)
            return ToolResult(
                ok=True,
                output=f"Earth basemap switched to {v2.basemap}.",
                data={"basemap": v2.basemap},
            )
        if action == "buildings":
            on = kwargs.get("on")
            want = bool(on) if isinstance(on, bool) else (not v2.showBuildings)
            if v2.showBuildings != want:
                v2.toggleBuildings()
            return ToolResult(
                ok=True,
                output=f"3D buildings {'on' if v2.showBuildings else 'off'}.",
                data={"buildings": v2.showBuildings},
            )
        if action == "radar":
            on = kwargs.get("on")
            want = bool(on) if isinstance(on, bool) else (not v2.showRadar)
            if v2.showRadar != want:
                v2.toggleRadar()
            return ToolResult(
                ok=True,
                output=f"Weather radar {'on' if v2.showRadar else 'off'}.",
                data={"radar": v2.showRadar},
            )
        return ToolResult(
            ok=False, output=f"Unknown V2 action {action!r}.", data={"fail_class": "fail:name"}
        )
