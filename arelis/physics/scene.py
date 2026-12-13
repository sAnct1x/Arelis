"""Live solar-system scene.

Pause, warp rate, HUD books, and the counterfactual flag live here.
IAS15 integrates the particles. The camera is not a particle: there is
no rideable craft. Overlay booleans (gravity / magnetic / wind / grid) used to
sit on that vehicle; they stay on OverlayFlags.

Massless probes and Lagrange markers are sketches. They do not clip on
stop-spheres. The fly camera refuses to enter a stop-sphere on Travel to.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from arelis.physics.belt import generate_tracers
from arelis.physics.clocks import (
    RATE_DAY,
    RATE_HOUR,
    SYNC_LOAD_S,
    SYNC_REALTIME_S,
    clamp_rate,
    clamp_signed_rate,
    tdb_jd_now,
)
from arelis.physics.constants import BODIES, DAY_S, mass_kg
from arelis.physics.engine import NBody, Particle
from arelis.physics.horizons import VectorState
from arelis.physics.scene_hud import (
    compute_about,
    compute_gravity_at,
    compute_heliocentric,
    compute_hud_for_body,
    compute_lagrange_sun_planet,
    compute_sun_hud,
)
from arelis.physics.scene_models import (
    TRAIL_MAX,
    BodyView,
    OverlayFlags,
    clone_particles,
    particle_to_view,
)
from arelis.physics.scene_sandbox import (
    add_planet,
    apply_orbital_dv,
    circular_state,
    co_rotate_velocity,
    host_for_spawn,
    run_experiment,
    set_body_mass_scale,
    set_future_gyr,
    spawn_lagrange,
    spawn_probe,
    spawn_sandbox_body,
    spawn_tracer,
    unique_body_name,
)

__all__ = ["TRAIL_MAX", "BodyView", "OverlayFlags", "SolarSystem"]


@dataclass
class SolarSystem:
    nbody: NBody
    paused: bool = True
    rate: float = RATE_HOUR  # 1 hour per wall-second until they pick a warp.
    signed_rate: float = 1.0  # signed warp for Reality v2 (negative = rewind).
    mode: str = "sandbox"  # "ephemeris" (DE440s live/scrub) or "sandbox" (REBOUND IAS15).
    ephem_t: float = 0.0  # seconds offset from epoch_jd when mode == "ephemeris".
    wall_lock: bool = False  # rate=1 and clock tracks UTC now, not a warp.
    counterfactual: bool = False
    active_experiment: str = ""
    mass_scales: dict[str, float] = field(default_factory=dict)
    lock: str = "Sun"  # spawn host / spoken HUD. Click inspect is RealitySolarBridge.selectedBody.
    show_osculating: bool = True
    show_trails: bool = False
    show_graphs: bool = False
    show_lagrange: bool = False
    epoch_tdb: str = ""
    epoch_jd: float = 0.0
    ic_date: str = ""
    ic_hash: str = ""
    energy0: float = 0.0
    l0: tuple[float, float, float] = (0.0, 0.0, 0.0)
    energy_hist: deque[tuple[float, float]] = field(default_factory=deque)
    trails: dict[str, deque[tuple[float, float, float]]] = field(default_factory=dict)
    integrator_note: str = "IAS15"
    overlay: OverlayFlags = field(default_factory=OverlayFlags)
    last_warp: float = RATE_HOUR  # remembered by \\ so realtime can restore it
    future_gyr: float = 0.0
    # Horizons (or load) state at t=0, after move_to_com. Realtime restores this
    # so a year-scale warp does not have to integrate backwards to UTC now.
    _epoch_particles: list[Particle] = field(default_factory=list, repr=False)
    # Spoken solar lock/travel: the Qt panel consumes these on the next frame.
    pending_inspect: str | None = None
    pending_travel: str | None = None
    pending_enter_earth: bool = False
    pending_reset: bool = False
    _present: list[tuple[str, float, float, float, float, float, float, float, float]] | None = (
        field(default=None, repr=False)
    )

    @classmethod
    def from_states(
        cls,
        states: dict[str, VectorState],
        *,
        tracers: int = 0,
        tracer_seed: int = 20260824,
        integrator: str = "IAS15",
        epoch_tdb: str = "",
        epoch_jd: float = 0.0,
        ic_date: str = "",
    ) -> SolarSystem:
        particles: list[Particle] = []
        for spec in BODIES:
            st = states.get(spec.name)
            if st is None:
                continue
            particles.append(
                Particle(
                    name=spec.name,
                    mass=mass_kg(spec),
                    radius=spec.radius,
                    x=st.x,
                    y=st.y,
                    z=st.z,
                    vx=st.vx,
                    vy=st.vy,
                    vz=st.vz,
                    massive=True,
                    tracer=False,
                    kind=spec.kind,
                    parent=spec.parent,
                )
            )
        if not particles:
            raise ValueError("solar system needs at least one body state.")
        if tracers:
            for tr in generate_tracers(tracers, seed=tracer_seed):
                particles.append(
                    Particle(
                        name=tr.label,
                        mass=0.0,
                        radius=1_000.0,
                        x=tr.x,
                        y=tr.y,
                        z=tr.z,
                        vx=tr.vx,
                        vy=tr.vy,
                        vz=tr.vz,
                        massive=False,
                        tracer=True,
                        kind="tracer",
                    )
                )
        nbody = NBody.from_particles(particles, integrator=integrator)
        jd = epoch_jd
        if not jd:
            for st in states.values():
                if st.epoch_jd:
                    jd = float(st.epoch_jd)
                    break
        from arelis.physics.ic_store import vectors_hash

        scene = cls(
            nbody=nbody,
            epoch_tdb=epoch_tdb,
            epoch_jd=jd,
            ic_date=ic_date,
            ic_hash=vectors_hash(states, ic_date),
            integrator_note=nbody.integrator,
        )
        scene.energy0 = nbody.energy()
        scene.l0 = nbody.angular_momentum()
        scene._snapshot_epoch()
        return scene

    @classmethod
    def live_now(
        cls,
        *,
        bsp_path=None,
        integrator: str = "IAS15",
    ) -> SolarSystem:
        """Build a live UTC SolarSystem powered by DE440s (instant fallback if offline)."""
        from arelis.physics.ephem import eval_ephemeris

        now_jd = tdb_jd_now()
        states, src = eval_ephemeris(now_jd, bsp_path=bsp_path)
        scene = cls.from_states(
            states,
            tracers=0,
            integrator=integrator,
            epoch_tdb=src,
            epoch_jd=now_jd,
            ic_date="live",
        )
        scene.mode = "ephemeris"
        scene.paused = False
        scene.wall_lock = True
        scene.rate = 1.0
        scene.signed_rate = 1.0
        scene.ephem_t = 0.0
        scene.counterfactual = False
        scene.show_trails = False
        return scene

    @property
    def t(self) -> float:
        if self.mode == "ephemeris":
            return self.ephem_t
        return self.nbody.t

    def current_jd(self) -> float:
        """Current simulation TDB Julian Day."""
        return float(self.epoch_jd) + self.t / DAY_S

    def _apply_ephemeris_states(self, jd_tdb: float) -> None:
        from arelis.physics.ephem import clamp_ephem_jd, eval_ephemeris

        jd = clamp_ephem_jd(jd_tdb)
        states, src = eval_ephemeris(jd)
        self.epoch_tdb = src
        for p in self.nbody.particles:
            st = states.get(p.name)
            if st is None:
                continue
            p.x, p.y, p.z = st.x, st.y, st.z
            p.vx, p.vy, p.vz = st.vx, st.vy, st.vz
        self.ephem_t = (jd - self.epoch_jd) * DAY_S

    def enter_sandbox(self) -> None:
        """Freeze current ephemeris positions into live REBOUND IAS15 N-body."""
        if self.mode == "sandbox":
            return
        cur_jd = self.current_jd()
        copies = clone_particles(self.nbody.particles)
        self.nbody = NBody.from_particles(copies, integrator=self.nbody.integrator)
        self.epoch_jd = cur_jd
        self.ephem_t = 0.0
        self.mode = "sandbox"
        self.wall_lock = False
        self.energy0 = self.nbody.energy()
        self.l0 = self.nbody.angular_momentum()
        self.trails.clear()
        self.show_trails = True

    def tick(self, wall_dt: float) -> None:
        """Advance live ephemeris or REBOUND IAS15 (forward or backward)."""
        if self.paused or wall_dt <= 0.0:
            return
        if self.mode == "ephemeris":
            if self.wall_lock:
                self._apply_ephemeris_states(tdb_jd_now())
            else:
                target_jd = self.current_jd() + (wall_dt * self.signed_rate) / DAY_S
                self._apply_ephemeris_states(target_jd)
            if self.show_trails:
                self._sample()
            return
        if self.wall_lock:
            self.sync_to_now(limit_s=SYNC_REALTIME_S)
            if self.show_graphs or self.show_trails:
                self._sample()
            return
        use_rate = self.signed_rate if self.signed_rate != 1.0 or self.rate == 1.0 else self.rate
        sim_dt = wall_dt * use_rate
        self._advance(sim_dt)
        if self.show_graphs or self.show_trails:
            self._sample()

    def step_once(self, dt: float | None = None) -> None:
        span = float(dt) if dt is not None else max(abs(self.signed_rate), self.rate, 1.0)
        if self.mode == "ephemeris":
            self.wall_lock = False
            self._apply_ephemeris_states(self.current_jd() + span / DAY_S)
            if self.show_trails:
                self._sample()
            return
        self._advance(span)
        self._sample()

    def _advance(self, sim_dt: float) -> None:
        if abs(sim_dt) < 1e-12:
            return
        # Cap each single IAS15 jump to 30 days of sim time per GUI tick so high warps stay smooth.
        max_step = 30.0 * DAY_S
        clamped = max(-max_step, min(max_step, float(sim_dt)))
        self.nbody.integrate_to(self.nbody.t + clamped)

    def _sample(self) -> None:
        e = self.nbody.energy()
        self.energy_hist.append((self.t, e))
        while len(self.energy_hist) > 400:
            self.energy_hist.popleft()
        if not self.show_trails:
            return
        for p in self.nbody.particles:
            if p.tracer:
                continue
            trail = self.trails.setdefault(p.name, deque(maxlen=TRAIL_MAX))
            trail.append((p.x, p.y, p.z))

    def energy_residual(self) -> float:
        e = self.nbody.energy()
        if abs(self.energy0) < 1e-30:
            return 0.0
        return abs(e - self.energy0) / abs(self.energy0)

    def views(self) -> list[BodyView]:
        return [particle_to_view(p) for p in self.nbody.particles]

    def locked(self) -> BodyView | None:
        hit = self.nbody.find(self.lock)
        return None if hit is None else particle_to_view(hit)

    def about(
        self, body: BodyView
    ) -> tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        float,
        str,
        tuple[float, float, float],
    ]:
        """Relative state, μ, parent name, parent world position."""
        return compute_about(self.nbody, body)

    def heliocentric(
        self, body: BodyView
    ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        return compute_heliocentric(self.nbody, body)

    def _sun_hud(self) -> dict[str, float | str]:
        return compute_sun_hud(self.future_gyr)

    def hud_for_lock(self) -> dict[str, float | str | bool | None]:
        body = self.locked()
        if body is None:
            return {}
        return self.hud_for_body(body)

    def hud_for_name(self, name: str) -> dict[str, float | str | bool | None]:
        prev = self.lock
        self.lock = name
        try:
            return self.hud_for_lock()
        finally:
            self.lock = prev

    def ic_caption(self) -> str:
        """One HUD phrase. Do not call a circular catalog a Horizons IC."""
        if self.counterfactual:
            return "COUNTERFACTUAL"
        if self.epoch_tdb:
            return self.epoch_tdb
        return "unspecified IC, not Horizons"

    def is_placeholder_ic(self) -> bool:
        """Kepler bootstrap or a clock that cannot lock to UTC now."""
        if self.counterfactual:
            return True
        if "not Horizons" in str(self.epoch_tdb or ""):
            return True
        return self.epoch_jd <= 1.0e6

    def hud_for_body(self, body: BodyView) -> dict[str, float | str | bool | None]:
        """Kepler + vis-viva about the catalog parent (Sun if the body is a planet)."""
        return compute_hud_for_body(self, body)

    def lagrange_sun_earth(self) -> dict[str, tuple[float, float, float]]:
        return compute_lagrange_sun_planet(self.nbody, "Earth")

    def lagrange_sun_jupiter(self) -> dict[str, tuple[float, float, float]]:
        return compute_lagrange_sun_planet(self.nbody, "Jupiter")

    def impulse(self, name: str, dv: tuple[float, float, float]) -> bool:
        if self.mode == "ephemeris":
            self.enter_sandbox()
        ok = self.nbody.apply_impulse(name, dv)
        if ok:
            self.counterfactual = True
            self.energy0 = self.nbody.energy()
            self.l0 = self.nbody.angular_momentum()
        return ok

    def prograde_impulse(self, name: str, mag_m_s: float) -> bool:
        """Δv along the inertial velocity. Massive bodies only."""
        body = self.nbody.find(name)
        if body is None or not body.massive:
            return False
        speed = math.hypot(body.vx, body.vy, body.vz)
        if speed < 1e-12:
            return False
        scale = float(mag_m_s) / speed
        return self.impulse(name, (body.vx * scale, body.vy * scale, body.vz * scale))

    def add_probe(
        self,
        name: str,
        x: float,
        y: float,
        z: float,
        vx: float,
        vy: float,
        vz: float,
    ) -> None:
        self.nbody.add_particle(
            Particle(
                name=name,
                mass=0.0,
                radius=5.0,
                x=x,
                y=y,
                z=z,
                vx=vx,
                vy=vy,
                vz=vz,
                massive=False,
                tracer=False,
                kind="probe",
            )
        )
        self.counterfactual = True

    def _unique(self, stem: str) -> str:
        return unique_body_name(self.nbody, stem)

    def _host_for_spawn(self) -> Particle:
        return host_for_spawn(self.nbody, self.lock)

    def _circular_state(
        self, host: Particle
    ) -> tuple[float, float, float, float, float, float, float, float, float]:
        return circular_state(self.nbody, host)

    def _co_rotate(
        self, sun: Particle, earth: Particle, px: float, py: float, pz: float
    ) -> tuple[float, float, float]:
        return co_rotate_velocity(sun, earth, px, py, pz)

    def spawn_probe(self) -> str:
        """Massless circular probe around the lock. Not in the Horizons IC."""
        return spawn_probe(self)

    def spawn_tracer(self) -> str:
        """One debiased belt tracer, heliocentric about the live Sun."""
        return spawn_tracer(self)

    def spawn_lagrange(self, which: str = "L4") -> str:
        """Massless particle at Sun-Earth CR3BP L-point. Not the N-body equilibrium."""
        return spawn_lagrange(self, which)

    def add_planet(self, a_m: float, name: str = "extra") -> str:
        return add_planet(self, a_m, name)

    def _snapshot_epoch(self) -> None:
        """Copy barycentric state at t=0. Live particles are mutated by IAS15."""
        self._epoch_particles = clone_particles(self.nbody.particles)

    def restore_epoch(self) -> bool:
        """Put every body back at the Horizons IC. New IAS15 so warp dt is gone."""
        if not self._epoch_particles:
            return False
        copies = clone_particles(self._epoch_particles)
        self.nbody = NBody.from_particles(copies, integrator=self.nbody.integrator)
        self.trails.clear()
        self._present = None
        return True

    def set_rate(self, rate: float) -> float:
        r = clamp_rate(rate)
        if abs(r - 1.0) < 1e-9:
            return self.go_realtime()
        if self.rate > 1.0 + 1e-9:
            self.last_warp = self.rate
        self.wall_lock = False
        self.rate = r
        self.signed_rate = r
        return self.rate

    def set_signed_rate(self, rate: float) -> float:
        """Set signed warp rate (negative = rewind). Exits wall_lock."""
        r = clamp_signed_rate(rate)
        self.wall_lock = False
        self.signed_rate = r
        self.rate = abs(r)
        if abs(r) > 1.0 + 1e-9:
            self.last_warp = abs(r)
        return r

    def jump_to_jd(self, jd_tdb: float) -> float:
        """Jump instantaneously to any TDB Julian Day (switches back to ephemeris if needed)."""
        from arelis.physics.ephem import clamp_ephem_jd

        jd = clamp_ephem_jd(jd_tdb)
        self.wall_lock = False
        if self.mode != "ephemeris":
            self.reset_to_live()
            self.wall_lock = False
        self._apply_ephemeris_states(jd)
        self.trails.clear()
        return jd

    def reset_to_live(self) -> None:
        """Restore the real live UTC Solar System from DE440s and drop sandbox edits."""
        from arelis.physics.ephem import eval_ephemeris

        now_jd = tdb_jd_now()
        states, src = eval_ephemeris(now_jd)
        particles: list[Particle] = []
        for spec in BODIES:
            st = states.get(spec.name)
            if st is None:
                continue
            particles.append(
                Particle(
                    name=spec.name,
                    mass=mass_kg(spec),
                    radius=spec.radius,
                    x=st.x,
                    y=st.y,
                    z=st.z,
                    vx=st.vx,
                    vy=st.vy,
                    vz=st.vz,
                    massive=True,
                    tracer=False,
                    kind=spec.kind,
                    parent=spec.parent,
                )
            )
        self.nbody = NBody.from_particles(particles, integrator=self.nbody.integrator)
        self.epoch_jd = now_jd
        self.epoch_tdb = src
        self.ephem_t = 0.0
        self.mode = "ephemeris"
        self.counterfactual = False
        self.active_experiment = ""
        self.mass_scales.clear()
        self.paused = False
        self.wall_lock = True
        self.rate = 1.0
        self.signed_rate = 1.0
        self.future_gyr = 0.0
        self.show_trails = False
        self.trails.clear()
        self.energy0 = self.nbody.energy()
        self.l0 = self.nbody.angular_momentum()
        self._snapshot_epoch()

    def set_body_mass_scale(self, name: str, factor: float) -> bool:
        """Scale a body's mass relative to its catalog mass in live REBOUND IAS15."""
        return set_body_mass_scale(self, name, factor)

    def apply_orbital_dv(
        self,
        name: str,
        *,
        prograde: float = 0.0,
        radial: float = 0.0,
        normal: float = 0.0,
    ) -> bool:
        """Apply delta-v in the body's live RTN orbital frame around its parent."""
        return apply_orbital_dv(self, name, prograde=prograde, radial=radial, normal=normal)

    def spawn_sandbox_body(
        self,
        preset: str,
        *,
        anchor: str = "Earth",
        name: str = "",
    ) -> str:
        """Spawn an intuitive physical body into live REBOUND IAS15."""
        return spawn_sandbox_body(self, preset, anchor=anchor, name=name)

    def run_experiment(self, preset_id: str) -> dict[str, str | float]:
        """Reset to live DE440s sky, enter IAS15 sandbox, and stage a curated experiment."""
        return run_experiment(self, preset_id)

    def go_realtime(self, *, now_jd: float | None = None) -> float:
        """1× locked to UTC now. Warp is discarded: restore the IC, then IAS15
        from that instant to this second. Placeholder Kepler and counterfactual
        labs cannot lock, they are not the real solar system."""
        if self.rate > 1.0 + 1e-9:
            self.last_warp = self.rate
        self.rate = 1.0
        self.paused = False
        if self.counterfactual or self.epoch_jd <= 1.0e6:
            self.wall_lock = False
            return self.rate
        now = float(now_jd if now_jd is not None else tdb_jd_now())
        target = (now - self.epoch_jd) * DAY_S
        if abs(target) > SYNC_REALTIME_S:
            self.wall_lock = False
            return self.rate
        self.restore_epoch()
        self.sync_to_now(now_jd=now, limit_s=SYNC_REALTIME_S)
        self.wall_lock = abs(self.t - target) <= 1.0
        return self.rate

    def sync_to_now(
        self,
        *,
        now_jd: float | None = None,
        limit_s: float | None = None,
    ) -> float:
        """Integrate so epoch_jd + t matches TDB now. No-op if the IC is stale."""
        if self.counterfactual or self.epoch_jd <= 1.0e6:
            return self.t
        target = (float(now_jd if now_jd is not None else tdb_jd_now()) - self.epoch_jd) * DAY_S
        cap = SYNC_LOAD_S if limit_s is None else float(limit_s)
        if abs(target - self.t) < 0.05:
            return self.t
        if math.isfinite(cap) and abs(target - self.t) > cap:
            return self.t
        self.nbody.integrate_to(target)
        return self.t

    def toggle_warp(self) -> float:
        if abs(self.rate - 1.0) < 1e-9:
            self.wall_lock = False
            self.rate = clamp_rate(self.last_warp or RATE_DAY)
        else:
            self.go_realtime()
        return self.rate

    def apply_overlay(self, flag: str, *, on: bool | None = None) -> bool | float | None:
        """Set or toggle a sketch flag. Same fields as H and the ⋯ tray. None if unknown."""
        key = (flag or "").strip().lower()
        if key in {"wind", "parker", "solarwind"}:
            key = "wind"
        if key == "warp":
            if on is None:
                return self.toggle_warp()
            realtime = abs(self.rate - 1.0) < 1e-9
            if on and realtime:
                return self.toggle_warp()
            if (not on) and (not realtime):
                return self.toggle_warp()
            return self.rate
        bool_self = {
            "osculating": "show_osculating",
            "trails": "show_trails",
            "graphs": "show_graphs",
            "lagrange": "show_lagrange",
        }
        bool_overlay = {
            "gravity": "show_gravity",
            "magnetic": "show_magnetic",
            "wind": "show_wind",
            "grid": "show_grid",
        }
        if key in bool_self:
            attr = bool_self[key]
            val = bool(on) if on is not None else (not bool(getattr(self, attr)))
            setattr(self, attr, val)
            return val
        if key in bool_overlay:
            attr = bool_overlay[key]
            val = bool(on) if on is not None else (not bool(getattr(self.overlay, attr)))
            setattr(self.overlay, attr, val)
            return val
        return None

    def _capture_present(self) -> None:
        rows = []
        for p in self.nbody.particles:
            rows.append((p.name, p.x, p.y, p.z, p.vx, p.vy, p.vz, p.mass, p.radius))
        self._present = rows

    def _restore_present(self) -> None:
        if not self._present:
            return
        for name, x, y, z, vx, vy, vz, mass, radius in self._present:
            self.nbody.write_state(name, x, y, z, vx, vy, vz)
            self.nbody.write_mass_radius(name, mass, radius)

    def set_future_gyr(self, gyr: float) -> float:
        """Scrub a cited solar track. Does not integrate 5 Gyr of IAS15."""
        return set_future_gyr(self, gyr)

    def enter_inspect(self) -> None:
        """Spoken solar action=craft / inspect. No-op: the camera is inspect-only."""
        return

    def gravity_at(self, x: float, y: float, z: float) -> tuple[float, float, float, float]:
        """Newtonian g from massive bodies at a point. m/s^2."""
        return compute_gravity_at(self.nbody, x, y, z)
