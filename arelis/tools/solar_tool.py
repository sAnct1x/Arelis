"""Instantiate and drive the solar-system laboratory. Reality."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arelis.guard.watch import EgressMutedError
from arelis.physics.constants import AU_M, BODIES, BODY_BY_NAME, G_SI, GM_SUN
from arelis.physics.engine import rebound_available
from arelis.physics.hohmann import hohmann
from arelis.physics.horizons import VectorState
from arelis.physics.ic_store import load_cached, save_cached
from arelis.physics.runtime import get_system, set_system
from arelis.physics.scene import SolarSystem
from arelis.spatial.grant import world_stage_allowed
from arelis.tools.base import ToolResult
from arelis.tools.catalog import SITE_PAUSED, CatalogTool, ephemeris_day

WRITE_ACTIONS = frozenset(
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


class SolarTool:
    name = "solar"
    description = (
        "True-scale solar-system laboratory in Reality. "
        "load fetches JPL Horizons VECTORS (SSB, ECLIPJ2000) and runs "
        "REBOUND IAS15. That is the only IC. status reads the HUD. "
        "lock opens the inspect tile; travel flies the camera "
        "(accel, cruise, slow) to an approach standoff, not a burn. "
        "There is no rideable craft; action=craft is inspect. "
        "impulse, add_probe, add_planet, tracer, l4, and epoch change the "
        "universe and need Allow. "
        "realtime locks IAS15 to UTC now (1 sim second per wall second). "
        "It is not a warp of 1× from midnight. "
        "dump writes a cited JSONL receipt under outputs/physics/solar. "
        "Leaving Reality does the same automatically. Not a screenshot. "
        "Belt tracers omitted. No GL still. "
        "Do not invent an ephemeris or Euler-step in prose. "
        "Belt tracers are unlabeled particles, not named asteroids. "
        "epoch scrubs a cited solar track; it is not a Gyr of IAS15."
    )
    risk = "read"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "status",
                    "load",
                    "pause",
                    "resume",
                    "step",
                    "rate",
                    "lock",
                    "impulse",
                    "add_probe",
                    "add_planet",
                    "hohmann",
                    "lagrange",
                    "toggle",
                    "fetch_maps",
                    "craft",
                    "inspect",
                    "realtime",
                    "tracer",
                    "l4",
                    "epoch",
                    "travel",
                    "dump",
                    "body",
                    "experiment",
                    "reset",
                ],
                "description": "What to do",
            },
            "date": {
                "type": "string",
                "description": "Horizons epoch YYYY-MM-DD for load",
            },
            "refresh": {
                "type": "boolean",
                "description": "Skip disk cache and fetch JPL Horizons again",
            },
            "tracers": {
                "type": "integer",
                "description": "Massless belt tracers on load (0-5000, default 800)",
            },
            "name": {
                "type": "string",
                "description": "Body name for lock, impulse, probe parent, or body",
            },
            "dvx": {"type": "number", "description": "Impulse Δvx m/s"},
            "dvy": {"type": "number", "description": "Impulse Δvy m/s"},
            "dvz": {"type": "number", "description": "Impulse Δvz m/s"},
            "r1_au": {"type": "number", "description": "Hohmann inner radius AU"},
            "r2_au": {"type": "number", "description": "Hohmann outer radius AU"},
            "rate": {"type": "number", "description": "Sim seconds per wall second"},
            "epoch_gyr": {
                "type": "number",
                "description": "Gyr from today on the cited solar track (0=now)",
            },
            "flag": {
                "type": "string",
                "enum": [
                    "osculating",
                    "trails",
                    "graphs",
                    "lagrange",
                    "gravity",
                    "magnetic",
                    "wind",
                    "grid",
                    "warp",
                ],
                "description": "toggle which HUD overlay",
            },
        },
        "required": ["action"],
    }

    def __init__(
        self,
        catalog: CatalogTool | None = None,
        on_progress: Callable[[str], None] | None = None,
    ) -> None:
        self._catalog = catalog or CatalogTool()
        self._on_progress = on_progress

    async def run(self, **kwargs: Any) -> ToolResult:
        raw_action = str(kwargs.get("action") or "").strip().lower()
        action = {
            "play": "resume",
            "start": "resume",
            "unpause": "resume",
            "stop": "pause",
            "info": "status",
            "state": "status",
            "speed": "rate",
            "focus": "lock",
            "follow": "lock",
        }.get(raw_action, raw_action)
        if action == "hohmann":
            return self._hohmann(kwargs)
        if action == "fetch_maps":
            return await self._fetch_maps()
        if action == "load":
            return await self._load(kwargs)
        if action == "body":
            name = str(
                kwargs.get("name") or kwargs.get("target") or kwargs.get("body") or ""
            )
            return self._body(name)
        if not world_stage_allowed() and action not in {"status", "body"}:
            return ToolResult(
                ok=False,
                output=(
                    "The solar system view is only there when you're running from source. "
                    "Chat and planet position lookups still work."
                ),
                data={"fail_class": "fail:stage"},
            )
        system = get_system()
        if action == "status":
            return self._status(system)
        if system is None:
            return ToolResult(
                ok=False,
                output="No solar system loaded. Call solar action=load in Reality.",
                data={"fail_class": "fail:empty"},
            )
        if action == "pause":
            system.paused = True
            return ToolResult(ok=True, output="Paused.", data={"paused": True})
        if action == "resume":
            system.paused = False
            return ToolResult(ok=True, output="Running.", data={"paused": False})
        if action == "step":
            system.step_once()
            return ToolResult(
                ok=True,
                output=f"Stepped. t={system.t:.3e} s.",
                data={"t": system.t},
            )
        if action == "rate":
            raw_rate = float(kwargs.get("rate") or 1.0)
            if raw_rate < 0.0:
                signed = system.set_signed_rate(raw_rate)
                return ToolResult(
                    ok=True,
                    output=f"Rewinding at {signed:g} sim-seconds per wall-second.",
                    data={"rate": signed, "signed_rate": signed},
                )
            system.set_rate(raw_rate)
            return ToolResult(
                ok=True,
                output=f"Rate {system.rate:g} sim-seconds per wall-second.",
                data={"rate": system.rate},
            )
        if action == "reset":
            system.reset_to_live()
            return ToolResult(
                ok=True,
                output="Reset to live UTC sky (JPL DE440s).",
                data={"mode": system.mode, "wall_lock": system.wall_lock},
            )
        if action == "experiment":
            preset = str(kwargs.get("name") or "rogue_star").strip().lower()
            try:
                res = system.run_experiment(preset)
            except ValueError as exc:
                return ToolResult(ok=False, output=str(exc), data={"fail_class": "fail:name"})
            return ToolResult(
                ok=True,
                output=f"{res['title']}: {res['summary']}",
                data=dict(res),
            )
        if action == "realtime":
            system.go_realtime()
            when = ""
            from arelis.physics.attitude import spin_jd
            from arelis.physics.clocks import TT_MINUS_UTC_S, jd_iso
            from arelis.physics.constants import DAY_S

            stamp = jd_iso(spin_jd(system.epoch_jd, system.t) - TT_MINUS_UTC_S / DAY_S)
            if stamp:
                when = f" Sim UTC {stamp}."
            if not system.wall_lock:
                reason = (
                    " This lab is counterfactual."
                    if system.counterfactual
                    else " Needs a Horizons epoch within 400 days of now."
                )
                return ToolResult(
                    ok=True,
                    output=f"1×, not locked to UTC now.{reason}{when}",
                    data={"rate": system.rate, "wall_lock": system.wall_lock, "t": system.t},
                )
            return ToolResult(
                ok=True,
                output=f"Realtime, IAS15 locked to UTC now.{when}",
                data={"rate": system.rate, "wall_lock": system.wall_lock, "t": system.t},
            )
        if action == "craft":
            system.enter_inspect()
            return ToolResult(
                ok=True,
                output=(
                    "Inspect camera. WASD/QE fly. Click a body for a tile. "
                    "Travel to warps. There is no rideable craft."
                ),
                data={"mode": "inspect", "lock": system.lock},
            )
        if action == "inspect":
            system.enter_inspect()
            return ToolResult(
                ok=True,
                output="Inspect camera. WASD flies. Click a body for a tile. Travel to warps.",
                data={"mode": "inspect", "lock": system.lock},
            )
        if action == "tracer":
            try:
                label = system.spawn_tracer()
            except RuntimeError as exc:
                return ToolResult(
                    ok=False, output=str(exc), data={"fail_class": "fail:name"}
                )
            return ToolResult(
                ok=True,
                output=(
                    f"Massless belt tracer {label!r}. Debiased a,e,i, Kirkwood gaps. "
                    "Not a named asteroid. Counterfactual IC."
                ),
                data={"name": label, "counterfactual": True},
            )
        if action == "l4":
            try:
                label = system.spawn_lagrange("L4")
            except RuntimeError as exc:
                return ToolResult(
                    ok=False, output=str(exc), data={"fail_class": "fail:name"}
                )
            return ToolResult(
                ok=True,
                output=(
                    f"Massless {label} at Sun-Earth CR3BP L4, co-rotating. "
                    "Not the N-body equilibrium. Counterfactual IC."
                ),
                data={"name": label, "counterfactual": True},
            )
        if action == "epoch":
            gyr = float(kwargs.get("epoch_gyr") or 0.0)
            system.set_future_gyr(gyr)
            from arelis.physics.evolution import sample

            track = sample(system.future_gyr)
            return ToolResult(
                ok=True,
                output=(
                    f"Deep time +{system.future_gyr:.2f} Gyr. {track.phase}. "
                    f"R={track.r_sun:.2f} R_sun M={track.m_sun:.2f} M_sun. {track.cite}"
                ),
                data={
                    "future_gyr": system.future_gyr,
                    "phase": track.phase,
                    "r_sun": track.r_sun,
                    "m_sun": track.m_sun,
                },
            )
        if action == "lock":
            name = str(kwargs.get("name") or "").strip()
            if system.nbody.find(name) is None:
                return ToolResult(
                    ok=False,
                    output=f"No body named {name!r}.",
                    data={"fail_class": "fail:name"},
                )
            system.lock = name
            system.pending_inspect = name
            return ToolResult(
                ok=True,
                output=f"Inspecting {name}. Camera did not move. Use travel to warp.",
                data={"lock": name, "inspect": name},
            )
        if action == "travel":
            name = str(kwargs.get("name") or "").strip()
            if system.nbody.find(name) is None:
                return ToolResult(
                    ok=False,
                    output=f"No body named {name!r}.",
                    data={"fail_class": "fail:name"},
                )
            system.lock = name
            system.pending_inspect = name
            system.pending_travel = name
            return ToolResult(
                ok=True,
                output=(
                    f"Flying the camera to {name}. Accel, cruise, slow. "
                    "Approach standoff, not an N-body burn."
                ),
                data={"travel": name},
            )
        if action == "impulse":
            return self._impulse(system, kwargs)
        if action == "add_probe":
            return self._probe(system, kwargs)
        if action == "add_planet":
            return self._planet(system, kwargs)
        if action == "lagrange":
            return self._lagrange(system)
        if action == "toggle":
            return self._toggle(system, str(kwargs.get("flag") or ""))
        if action == "dump":
            return self._dump(system)
        return ToolResult(
            ok=False,
            output="Unknown solar action.",
            data={"fail_class": "fail:action"},
        )

    def _hohmann(self, kwargs: dict[str, Any]) -> ToolResult:
        r1 = float(kwargs.get("r1_au") or 1.0) * AU_M
        r2 = float(kwargs.get("r2_au") or 1.523679) * AU_M
        burn = hohmann(r1, r2, GM_SUN)
        return ToolResult(
            ok=True,
            output=(
                f"Hohmann r1={burn.r1 / AU_M:.6f} AU → r2={burn.r2 / AU_M:.6f} AU. "
                f"Δv1={burn.dv1:.3f} m/s Δv2={burn.dv2:.3f} m/s "
                f"TOF={burn.tof_s / 86400.0:.3f} d. Vis-viva, circular coplanar, "
                f"μ=GM_sun. Not a flown trajectory."
            ),
            data={
                "dv1": burn.dv1,
                "dv2": burn.dv2,
                "tof_s": burn.tof_s,
                "a_t": burn.a_t,
            },
        )

    def _progress(self, msg: str) -> None:
        if self._on_progress is not None:
            self._on_progress(msg)

    def _state_from_result(self, data: dict[str, Any]) -> VectorState:
        return VectorState(
            float(data["x"]),
            float(data["y"]),
            float(data["z"]),
            float(data["vx"]),
            float(data["vy"]),
            float(data["vz"]),
            units="SI",
            epoch_jd=float(data["jd"]) if data.get("jd") else None,
        )

    async def _fetch_vectors(
        self, day_iso: str
    ) -> tuple[dict[str, VectorState], list[str]]:
        """Sun first, then planets, then the rest. Stop if the Sun fails."""
        states: dict[str, VectorState] = {}
        errors: list[str] = []
        queue = _vector_fetch_order()
        n = len(queue)
        for i, spec in enumerate(queue, 1):
            self._progress(f"JPL Horizons {spec.name}  {i}/{n}")
            try:
                result = await self._catalog.run(
                    action="horizons",
                    target=spec.horizons_id,
                    date=day_iso,
                    table="vectors",
                )
            except EgressMutedError:
                errors.append(f"{spec.name}: {SITE_PAUSED}")
                break
            if not result.ok:
                errors.append(f"{spec.name}: {result.output}")
                if spec.name == "Sun" or (result.data or {}).get("paused"):
                    break
                continue
            data = result.data or {}
            try:
                states[spec.name] = self._state_from_result(data)
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f"{spec.name}: {exc}")
                if spec.name == "Sun":
                    break
        return states, errors

    async def _fetch_maps(self) -> ToolResult:
        if not world_stage_allowed():
            return ToolResult(
                ok=False,
                output=(
                    "Planet map pictures are not in the installed app. "
                    "You only get them when you're running from source."
                ),
                data={"fail_class": "fail:stage"},
            )
        from arelis.physics.maps import MAPS, download_maps, missing_maps

        if not missing_maps():
            have = ", ".join(MAPS)
            return ToolResult(
                ok=True,
                output=(
                    f"Albedo already on disk: {have}. "
                    "Approach/orbit only, not landing DEM."
                ),
                data={"saved": [], "errors": []},
            )
        try:
            saved, errors = download_maps()
        except EgressMutedError:
            return _site_paused()
        if _mentions_pause(errors):
            return _site_paused(errors)
        if not saved:
            return ToolResult(
                ok=False,
                output="No maps saved. " + "; ".join(errors),
                data={"fail_class": "fail:http", "errors": errors},
            )
        return ToolResult(
            ok=True,
            output=(
                "Saved NASA public-domain albedo maps for "
                + ", ".join(saved)
                + " under models/astro/maps/. Approach/orbit only, not landing DEM."
                + ((" " + "; ".join(errors)) if errors else "")
            ),
            data={"saved": saved, "errors": errors},
        )

    async def _load(self, kwargs: dict[str, Any]) -> ToolResult:
        if not world_stage_allowed():
            return ToolResult(
                ok=False,
                output=(
                    "The solar system view is only there when you're running from source."
                ),
                data={"fail_class": "fail:stage"},
            )
        if not rebound_available():
            return ToolResult(
                ok=False,
                output=(
                    "The orbit library is not installed. "
                    "Install the astronomy extra, then try again."
                ),
                data={"fail_class": "fail:dep"},
            )
        day = str(kwargs.get("date") or "")
        try:
            day_iso = ephemeris_day(day).isoformat()
        except ValueError as exc:
            return ToolResult(
                ok=False,
                output=str(exc),
                data={"fail_class": "fail:parse"},
            )
        n_tr = kwargs.get("tracers")
        tracers = 800 if n_tr is None or n_tr == "" else int(n_tr)
        tracers = min(max(tracers, 0), 5_000)
        refresh = bool(kwargs.get("refresh"))
        cached = load_cached(day_iso)
        complete = cached is not None and all(b.name in cached for b in BODIES)
        states: dict[str, VectorState] = {}
        errors: list[str] = []
        from_cache = False
        if complete and cached is not None and not refresh:
            states = cached
            from_cache = True
            self._progress(f"JPL Horizons VECTORS from disk cache for {day_iso}")
        else:
            try:
                states, errors = await self._fetch_vectors(day_iso)
            except EgressMutedError:
                return _site_paused()
            if _mentions_pause(errors):
                return _site_paused(errors)
            if all(b.name in states for b in BODIES):
                save_cached(day_iso, states)
        if "Sun" not in states:
            return ToolResult(
                ok=False,
                output=_horizons_fail_output(errors),
                data={"fail_class": "fail:horizons", "errors": errors},
            )
        epoch = f"JPL Horizons VECTORS, {day_iso}"
        if from_cache:
            epoch += " (cached fetch)"
        try:
            system = SolarSystem.from_states(
                states,
                tracers=tracers,
                epoch_tdb=epoch,
                ic_date=day_iso,
            )
        except Exception as exc:
            return ToolResult(
                ok=False,
                output=str(exc),
                data={"fail_class": "fail:engine"},
            )
        live = get_system()
        if live is not None and live.counterfactual:
            return ToolResult(
                ok=True,
                output=(
                    "Horizons VECTORS are on disk. "
                    "The live system is counterfactual and was not replaced."
                ),
                data={
                    "cached": from_cache,
                    "date": day_iso,
                    "replaced": False,
                },
            )
        set_system(system)
        if not system.counterfactual:
            system.sync_to_now()
        missing = [b.name for b in BODIES if b.name not in states]
        note = ""
        if missing:
            shown = ", ".join(missing[:8])
            extra = ", …" if len(missing) > 8 else ""
            note = f" Missing VECTOR for {len(missing)}: {shown}{extra}."
        if from_cache:
            note += " Disk cache of the Horizons fetch for this UTC day."
        return ToolResult(
            ok=True,
            output=(
                f"Loaded {len(system.nbody.particles)} particles "
                f"({sum(1 for p in system.nbody.particles if p.massive)} massive, "
                f"{sum(1 for p in system.nbody.particles if p.tracer)} belt tracers). "
                f"Integrator {system.integrator_note}. "
                "True scale. After the first tick this is our N-body, not DE440."
                f"{note}"
            ),
            data={
                "n": len(system.nbody.particles),
                "tracers": tracers,
                "integrator": system.integrator_note,
                "cached": from_cache,
                "date": day_iso,
                "refresh": refresh,
            },
        )

    def _dump(self, system: SolarSystem) -> ToolResult:
        from arelis.physics.export import dump_state

        try:
            folder = dump_state(system, trigger="dump")
        except OSError as exc:
            return ToolResult(
                ok=False,
                output=str(exc),
                data={"fail_class": "fail:io"},
            )
        n = sum(
            1
            for p in system.nbody.particles
            if (not p.tracer) or p.name == system.lock
        )
        omitted = any(p.tracer for p in system.nbody.particles)
        digest = (system.ic_hash[:12] + "...") if system.ic_hash else "(none)"
        tracers = "Belt tracers omitted. " if omitted else ""
        return ToolResult(
            ok=True,
            output=(
                f"Dumped {n} bodies to {folder}. "
                f"ECLIPJ2000, t={system.t:.3e} s, ic_hash={digest}. "
                f"{tracers}No GL still in this bundle."
            ),
            data={
                "path": str(folder),
                "n": n,
                "ic_hash": system.ic_hash,
                "t": system.t,
                "tracers_omitted": omitted,
                "still": False,
            },
        )

    def _body(self, raw_name: str) -> ToolResult:
        """IAU/DE440 catalog plus live IAS15 when the lab is loaded."""
        from arelis.spatial.verbs import resolve_body, speech_body_names

        system = get_system()
        asked = (raw_name or "").strip()
        if not asked and system is not None:
            asked = str(system.lock or "")
        name = resolve_body(asked, speech_body_names()) if asked else None
        if not name:
            name = asked.title() if asked else ""
        spec = BODY_BY_NAME.get(name or "")
        live = None if system is None else system.nbody.find(name or "")
        if spec is None and live is None:
            return ToolResult(
                ok=False,
                output=(
                    f"No body named {asked or name!r} in the lab catalog. "
                    "catalog Horizons can still look it up."
                ),
                data={"fail_class": "fail:name", "name": asked},
            )
        radius = float(live.radius if live is not None else spec.radius)
        gm = float(spec.gm if spec is not None else (live.mass * G_SI if live else 0.0))
        g_surf = (gm / (radius * radius)) if radius > 0.0 and gm > 0.0 else None
        lines = [
            f"{name} from the Reality lab catalog "
            f"(IAU mean radius, DE440 / IAU 2015 GM)."
        ]
        lines.append(f"mean radius {radius / 1000.0:.1f} km")
        if gm:
            lines.append(f"GM {gm:.6e} m^3/s^2")
        if g_surf is not None:
            lines.append(f"surface g {g_surf:.3f} m/s^2 (GM / R^2)")
        from arelis.physics.fact_sheet import body_fact_lines

        lines.extend(body_fact_lines(name or ""))
        data: dict[str, Any] = {
            "name": name,
            "radius_m": radius,
            "gm": gm,
            "surface_g_m_s2": g_surf,
            "loaded": system is not None,
            "live": live is not None,
            "source": "lab",
        }
        if live is not None and system is not None:
            hud = system.hud_for_body(live)
            a_au = hud.get("a_au")
            if isinstance(a_au, (int, float)):
                lines.append(f"heliocentric a {float(a_au):.6f} AU (live IAS15)")
                data["a_au"] = float(a_au)
            period = hud.get("period_day")
            if isinstance(period, (int, float)):
                lines.append(f"period {float(period):.3f} days (osculating)")
                data["period_day"] = float(period)
            lines.append(
                f"integrator={hud.get('integrator')}  "
                f"t={hud.get('t_s')} s  counterfactual={hud.get('counterfactual')}"
            )
            data.update({k: hud[k] for k in ("e", "i_deg", "epoch_tdb") if k in hud})
        elif system is None:
            lines.append(
                "Lab not loaded, those are catalog figures, not a live position. "
                "Load Reality or call catalog Horizons for where it is this minute."
            )
        return ToolResult(ok=True, output="\n".join(lines), data=data)

    def _status(self, system: SolarSystem | None) -> ToolResult:
        if system is None:
            return ToolResult(
                ok=True,
                output="No solar system loaded.",
                data={"loaded": False, "stage": world_stage_allowed()},
            )
        hud = system.hud_for_lock()
        label = "tracer, not a named asteroid" if hud.get("tracer") else hud.get("kind")
        return ToolResult(
            ok=True,
            output=(
                f"{hud.get('name')} ({label}). t={hud.get('t_s'):.3e} s  "
                f"rate={hud.get('rate')}  residual E={hud.get('energy_residual'):.3e}  "
                f"integrator={hud.get('integrator')}  "
                f"counterfactual={hud.get('counterfactual')}."
            ),
            data=dict(hud),
        )

    def _impulse(self, system: SolarSystem, kwargs: dict[str, Any]) -> ToolResult:
        name = str(kwargs.get("name") or system.lock).strip()
        dv = (
            float(kwargs.get("dvx") or 0.0),
            float(kwargs.get("dvy") or 0.0),
            float(kwargs.get("dvz") or 0.0),
        )
        if not system.impulse(name, dv):
            return ToolResult(
                ok=False,
                output=f"Could not impulse {name!r}.",
                data={"fail_class": "fail:name"},
            )
        return ToolResult(
            ok=True,
            output=(
                f"Impulse on {name}: Δv={dv} m/s. Counterfactual. "
                "Energy and L books reset to the new universe."
            ),
            data={"name": name, "dv": dv, "counterfactual": True},
        )

    def _probe(self, system: SolarSystem, kwargs: dict[str, Any]) -> ToolResult:
        host_name = str(kwargs.get("name") or "").strip()
        if host_name:
            if system.nbody.find(host_name) is None:
                return ToolResult(
                    ok=False,
                    output=f"No body named {host_name!r}.",
                    data={"fail_class": "fail:name"},
                )
            system.lock = host_name
        label = system.spawn_probe()
        return ToolResult(
            ok=True,
            output=(
                f"Massless probe {label!r} on a circular injection around the lock. "
                "Counterfactual IC. Burns do not yank the planets."
            ),
            data={"name": label, "counterfactual": True},
        )

    def _planet(self, system: SolarSystem, kwargs: dict[str, Any]) -> ToolResult:
        a_au = float(kwargs.get("r1_au") or 2.5)
        name = str(kwargs.get("name") or "extra").strip() or "extra"
        label = system.add_planet(a_au * AU_M, name)
        system.lock = label
        return ToolResult(
            ok=True,
            output=(
                f"Added circular extra planet {label!r} at {a_au:g} AU, Earth mass. "
                "Counterfactual. Not a real body."
            ),
            data={"name": label, "a_au": a_au, "counterfactual": True},
        )

    def _lagrange(self, system: SolarSystem) -> ToolResult:
        earth = system.lagrange_sun_earth()
        jup = system.lagrange_sun_jupiter()
        bits = ["CR3BP circular approximation, not the N-body equilibrium."]
        for label, pts in (("Sun-Earth", earth), ("Sun-Jupiter", jup)):
            if not pts:
                continue
            bits.append(label + ": " + ", ".join(pts))
        return ToolResult(
            ok=True,
            output=" ".join(bits),
            data={"sun_earth": {k: list(v) for k, v in earth.items()}},
        )

    def _toggle(self, system: SolarSystem, flag: str) -> ToolResult:
        key = flag.strip().lower()
        if key in {"wind", "parker", "solarwind"}:
            key = "wind"
        val = system.apply_overlay(key)
        if val is None:
            return ToolResult(
                ok=False,
                output=(
                    "toggle flag: osculating, trails, graphs, lagrange, "
                    "gravity, magnetic, wind, grid, or warp."
                ),
                data={"fail_class": "fail:flag"},
            )
        return ToolResult(ok=True, output=f"{key}={val}.", data={key: val})


def _vector_fetch_order():
    sun = [b for b in BODIES if b.name == "Sun"]
    core = [
        b
        for b in BODIES
        if b.name != "Sun" and (b.kind == "planet" or b.name == "Moon")
    ]
    rest = [b for b in BODIES if b.name != "Sun" and b not in core]
    return sun + core + rest


def _mentions_pause(errors: list[str]) -> bool:
    return any(SITE_PAUSED in item for item in errors)


def _site_paused(errors: list[str] | None = None) -> ToolResult:
    data: dict[str, Any] = {"fail_class": "fail:http"}
    if errors:
        data["errors"] = errors
    return ToolResult(ok=False, output=SITE_PAUSED, data=data)


def _horizons_fail_output(errors: list[str]) -> str:
    blob = " ".join(errors)
    if any(code in blob for code in ("503", "429", "502", "504")):
        return (
            "JPL Horizons is busy. Using a Kepler bootstrap if the plate is empty. "
            "Nothing is invented as Horizons."
        )
    if errors:
        return "Horizons did not return a Sun VECTOR. " + errors[0]
    return "load needs a Sun VECTOR."
