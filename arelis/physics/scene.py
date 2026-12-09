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
    RATE_MONTH,
    RATE_WEEK,
    SYNC_LOAD_S,
    SYNC_REALTIME_S,
    clamp_rate,
    clamp_signed_rate,
    tdb_jd_now,
)
from arelis.physics.collision import stop_radius_m
from arelis.physics.constants import (
    AU_M,
    BODIES,
    BODY_BY_NAME,
    DAY_S,
    G_SI,
    GM_SUN,
    M_SUN,
    mass_kg,
)
from arelis.physics.elements import hill_radius, osculating, sphere_of_influence
from arelis.physics.engine import NBody, Particle
from arelis.physics.horizons import VectorState
from arelis.physics.lagrange import sun_planet_l_points

TRAIL_MAX = 240


@dataclass
class BodyView:
    name: str
    kind: str
    tracer: bool
    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    radius: float
    mass: float
    parent: str | None


@dataclass
class OverlayFlags:
    """Sketch overlays. Not a spacecraft. Spoken solar toggle flags match these."""

    show_gravity: bool = False
    show_magnetic: bool = False
    show_wind: bool = False
    show_grid: bool = False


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
        copies = [
            Particle(
                name=p.name,
                mass=p.mass,
                radius=p.radius,
                x=p.x,
                y=p.y,
                z=p.z,
                vx=p.vx,
                vy=p.vy,
                vz=p.vz,
                massive=p.massive,
                tracer=p.tracer,
                kind=p.kind,
                parent=p.parent,
            )
            for p in self.nbody.particles
        ]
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
        out: list[BodyView] = []
        for p in self.nbody.particles:
            out.append(
                BodyView(
                    name=p.name,
                    kind=p.kind,
                    tracer=p.tracer,
                    x=p.x,
                    y=p.y,
                    z=p.z,
                    vx=p.vx,
                    vy=p.vy,
                    vz=p.vz,
                    radius=p.radius,
                    mass=p.mass,
                    parent=p.parent,
                )
            )
        return out

    def locked(self) -> BodyView | None:
        hit = self.nbody.find(self.lock)
        if hit is None:
            return None
        return BodyView(
            name=hit.name,
            kind=hit.kind,
            tracer=hit.tracer,
            x=hit.x,
            y=hit.y,
            z=hit.z,
            vx=hit.vx,
            vy=hit.vy,
            vz=hit.vz,
            radius=hit.radius,
            mass=hit.mass,
            parent=hit.parent,
        )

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
        spec = BODY_BY_NAME.get(body.name)
        parent_name = spec.parent if spec else None
        if parent_name:
            parent = self.nbody.find(parent_name)
            parent_spec = BODY_BY_NAME.get(parent_name)
            if parent is not None and parent_spec is not None:
                return (
                    (body.x - parent.x, body.y - parent.y, body.z - parent.z),
                    (body.vx - parent.vx, body.vy - parent.vy, body.vz - parent.vz),
                    parent_spec.gm,
                    parent_name,
                    (parent.x, parent.y, parent.z),
                )
        sun = self.nbody.find("Sun")
        if sun is None:
            return (
                (body.x, body.y, body.z),
                (body.vx, body.vy, body.vz),
                GM_SUN,
                "Sun",
                (0.0, 0.0, 0.0),
            )
        return (
            (body.x - sun.x, body.y - sun.y, body.z - sun.z),
            (body.vx - sun.vx, body.vy - sun.vy, body.vz - sun.vz),
            GM_SUN,
            "Sun",
            (sun.x, sun.y, sun.z),
        )

    def heliocentric(
        self, body: BodyView
    ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        r, v, _mu, _name, _origin = self.about(body)
        if _name != "Sun":
            sun = self.nbody.find("Sun")
            if sun is not None:
                return (
                    (body.x - sun.x, body.y - sun.y, body.z - sun.z),
                    (body.vx - sun.vx, body.vy - sun.vy, body.vz - sun.vz),
                )
        return (r, v)

    def _sun_hud(self) -> dict[str, float | str]:
        from arelis.physics.evolution import sample

        track = sample(self.future_gyr) if abs(self.future_gyr) > 1e-6 else None
        return {
            "future_gyr": self.future_gyr,
            "sun_phase": track.phase if track else "main sequence",
            "sun_r": track.r_sun if track else 1.0,
            "sun_cite": track.cite if track else "",
        }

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
        """Kepler + vis-viva about the catalog parent (Sun if the body is a planet).

        Hill and SOI are this body's own radii about that parent, not capture
        walls. Circ/esc are two-body numbers at the current radius.
        """
        r, v, mu, about, _origin = self.about(body)
        el = osculating(r, v, mu)
        a = float(el.a) if el else 0.0
        parent_mass = mu / G_SI if mu > 0.0 else M_SUN
        hill = hill_radius(a, body.mass, parent_mass) if body.mass > 0.0 else 0.0
        soi = sphere_of_influence(a, body.mass, parent_mass) if body.mass > 0.0 else 0.0
        spec = BODY_BY_NAME.get(body.name)
        rx, ry, rz = r
        vx, vy, vz = v
        rmag = (rx * rx + ry * ry + rz * rz) ** 0.5
        v2 = vx * vx + vy * vy + vz * vz
        circ = esc = eps = None
        bound: bool | None = None
        if rmag > 1.0 and mu > 0.0:
            circ = (mu / rmag) ** 0.5
            esc = (2.0 * mu / rmag) ** 0.5
            eps = 0.5 * v2 - mu / rmag
            bound = eps < 0.0
        return {
            "name": body.name,
            "tracer": body.tracer,
            "kind": body.kind,
            "about": about,
            "a_au": a / AU_M if el else None,
            "e": el.e if el else None,
            "i_deg": (el.i * 180.0 / 3.141592653589793) if el else None,
            "period_day": (el.period_s / 86400.0) if el else None,
            "hill_m": hill,
            "soi_m": soi,
            "v_circ_m_s": circ,
            "v_esc_m_s": esc,
            "specific_energy": eps,
            "bound": bound,
            "radius_m": body.radius,
            "gm": spec.gm if spec else body.mass * G_SI,
            "horizons_id": spec.horizons_id if spec else "",
            "parent": body.parent,
            "energy_residual": self.energy_residual(),
            "counterfactual": self.counterfactual,
            "integrator": self.integrator_note,
            "paused": self.paused,
            "rate": self.rate,
            "wall_lock": self.wall_lock,
            "t_s": self.t,
            "epoch_tdb": self.epoch_tdb,
            "epoch_jd": self.epoch_jd,
            "ic_date": self.ic_date,
            **self._sun_hud(),
        }

    def lagrange_sun_earth(self) -> dict[str, tuple[float, float, float]]:
        earth = self.nbody.find("Earth")
        sun = self.nbody.find("Sun")
        if earth is None or sun is None:
            return {}
        r = (earth.x - sun.x, earth.y - sun.y, earth.z - sun.z)
        v = (earth.vx - sun.vx, earth.vy - sun.vy, earth.vz - sun.vz)
        pts = sun_planet_l_points(r, M_SUN, earth.mass, v)
        return {name: (sun.x + xyz[0], sun.y + xyz[1], sun.z + xyz[2]) for name, xyz in pts.items()}

    def lagrange_sun_jupiter(self) -> dict[str, tuple[float, float, float]]:
        jup = self.nbody.find("Jupiter")
        sun = self.nbody.find("Sun")
        if jup is None or sun is None:
            return {}
        r = (jup.x - sun.x, jup.y - sun.y, jup.z - sun.z)
        v = (jup.vx - sun.vx, jup.vy - sun.vy, jup.vz - sun.vz)
        pts = sun_planet_l_points(r, M_SUN, jup.mass, v)
        return {name: (sun.x + xyz[0], sun.y + xyz[1], sun.z + xyz[2]) for name, xyz in pts.items()}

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
        base = (stem or "body").strip() or "body"
        label = base
        n = 2
        while self.nbody.find(label) is not None:
            label = f"{base}-{n}"
            n += 1
        return label

    def _host_for_spawn(self) -> Particle:
        # A Sun lock is the overview, not a request to skim the photosphere.
        if self.lock == "Sun":
            host = self.nbody.find("Earth") or self.nbody.find("Sun")
        else:
            host = self.nbody.find(self.lock)
            if host is None or not host.massive:
                host = self.nbody.find("Earth") or self.nbody.find("Sun")
        if host is None:
            raise RuntimeError("no host to spawn around")
        return host

    def _circular_state(
        self, host: Particle
    ) -> tuple[float, float, float, float, float, float, float, float, float]:
        """Inertial circular injection around host, plus the tangent unit."""
        sun = self.nbody.find("Sun")
        r_stop, _cite = stop_radius_m(host.name)
        if host.name == "Sun":
            dist = host.radius * 4.0
        elif host.name == "Earth":
            dist = r_stop + 300_000.0
        else:
            dist = r_stop + max(50_000.0, host.radius * 0.08)
        if sun is not None and host.name != "Sun":
            dx, dy, dz = host.x - sun.x, host.y - sun.y, host.z - sun.z
            hvx = host.vx - sun.vx
            hvy = host.vy - sun.vy
            hvz = host.vz - sun.vz
        else:
            dx, dy, dz = 1.0, 0.0, 0.0
            hvx, hvy, hvz = 0.0, 0.0, 1.0
        rl = (dx * dx + dy * dy + dz * dz) ** 0.5 or 1.0
        ux, uy, uz = dx / rl, dy / rl, dz / rl
        nx = dy * hvz - dz * hvy
        ny = dz * hvx - dx * hvz
        nz = dx * hvy - dy * hvx
        nl = (nx * nx + ny * ny + nz * nz) ** 0.5
        if nl < 1e-12:
            nx, ny, nz, nl = 0.0, 0.0, 1.0, 1.0
        nx, ny, nz = nx / nl, ny / nl, nz / nl
        tx = ny * uz - nz * uy
        ty = nz * ux - nx * uz
        tz = nx * uy - ny * ux
        tl = (tx * tx + ty * ty + tz * tz) ** 0.5
        if tl < 1e-12:
            tx, ty, tz, tl = -uy, ux, 0.0, 1.0
        tx, ty, tz = tx / tl, ty / tl, tz / tl
        spec = BODY_BY_NAME.get(host.name)
        mu = spec.gm if spec else GM_SUN
        v_c = (mu / dist) ** 0.5
        return (
            host.x + ux * dist,
            host.y + uy * dist,
            host.z + uz * dist,
            host.vx + tx * v_c,
            host.vy + ty * v_c,
            host.vz + tz * v_c,
            tx,
            ty,
            tz,
        )

    def _co_rotate(
        self, sun: Particle, earth: Particle, px: float, py: float, pz: float
    ) -> tuple[float, float, float]:
        """Inertial velocity so a point turns with the Sun-Earth line."""
        rx, ry, rz = earth.x - sun.x, earth.y - sun.y, earth.z - sun.z
        vx, vy, vz = earth.vx - sun.vx, earth.vy - sun.vy, earth.vz - sun.vz
        r2 = rx * rx + ry * ry + rz * rz
        if r2 < 1.0:
            return (sun.vx, sun.vy, sun.vz)
        ox = (ry * vz - rz * vy) / r2
        oy = (rz * vx - rx * vz) / r2
        oz = (rx * vy - ry * vx) / r2
        lx, ly, lz = px - sun.x, py - sun.y, pz - sun.z
        return (
            sun.vx + oy * lz - oz * ly,
            sun.vy + oz * lx - ox * lz,
            sun.vz + ox * ly - oy * lx,
        )

    def spawn_probe(self) -> str:
        """Massless circular probe around the lock. Not in the Horizons IC."""
        host = self._host_for_spawn()
        x, y, z, vx, vy, vz, _tx, _ty, _tz = self._circular_state(host)
        label = self._unique("probe")
        self.add_probe(label, x, y, z, vx, vy, vz)
        self.lock = label
        return label

    def spawn_tracer(self) -> str:
        """One debiased belt tracer, heliocentric about the live Sun."""
        sun = self.nbody.find("Sun")
        if sun is None:
            raise RuntimeError("need the Sun")
        seed = 20260824 + len(self.nbody.particles) + int(self.t * 1e3)
        tr = generate_tracers(1, seed=seed)[0]
        label = self._unique("belt particle")
        self.nbody.add_particle(
            Particle(
                name=label,
                mass=0.0,
                radius=1_000.0,
                x=sun.x + tr.x,
                y=sun.y + tr.y,
                z=sun.z + tr.z,
                vx=sun.vx + tr.vx,
                vy=sun.vy + tr.vy,
                vz=sun.vz + tr.vz,
                massive=False,
                tracer=True,
                kind="tracer",
            )
        )
        self.counterfactual = True
        self.lock = label
        return label

    def spawn_lagrange(self, which: str = "L4") -> str:
        """Massless particle at Sun-Earth CR3BP L-point. Not the N-body equilibrium."""
        pts = self.lagrange_sun_earth()
        key = which.strip().upper() or "L4"
        if key not in pts:
            raise RuntimeError("need Sun and Earth for a Lagrange spawn")
        sun = self.nbody.find("Sun")
        earth = self.nbody.find("Earth")
        if sun is None or earth is None:
            raise RuntimeError("need Sun and Earth")
        px, py, pz = pts[key]
        vx, vy, vz = self._co_rotate(sun, earth, px, py, pz)
        label = self._unique(f"SE-{key}")
        self.nbody.add_particle(
            Particle(
                name=label,
                mass=0.0,
                radius=5.0,
                x=px,
                y=py,
                z=pz,
                vx=vx,
                vy=vy,
                vz=vz,
                massive=False,
                tracer=False,
                kind="lagrange",
            )
        )
        self.counterfactual = True
        self.show_lagrange = True
        self.lock = label
        return label

    def add_planet(self, a_m: float, name: str = "extra") -> str:
        sun = self.nbody.find("Sun")
        if sun is None:
            raise RuntimeError("need the Sun")
        stem = (name or "extra").strip() or "extra"
        label = stem
        n = 2
        while self.nbody.find(label) is not None:
            label = f"{stem}-{n}"
            n += 1
        a = max(float(a_m), 1.0e9)
        v = (GM_SUN / a) ** 0.5
        earth = BODY_BY_NAME["Earth"]
        self.nbody.add_particle(
            Particle(
                name=label,
                mass=mass_kg(earth),
                radius=earth.radius,
                x=sun.x + a,
                y=sun.y,
                z=sun.z,
                vx=sun.vx,
                vy=sun.vy + v,
                vz=sun.vz,
                massive=True,
                tracer=False,
                kind="planet",
            )
        )
        self.counterfactual = True
        self.energy0 = self.nbody.energy()
        self.l0 = self.nbody.angular_momentum()
        return label

    def _snapshot_epoch(self) -> None:
        """Copy barycentric state at t=0. Live particles are mutated by IAS15."""
        self._epoch_particles = [
            Particle(
                name=p.name,
                mass=p.mass,
                radius=p.radius,
                x=p.x,
                y=p.y,
                z=p.z,
                vx=p.vx,
                vy=p.vy,
                vz=p.vz,
                massive=p.massive,
                tracer=p.tracer,
                kind=p.kind,
                parent=p.parent,
            )
            for p in self.nbody.particles
        ]

    def restore_epoch(self) -> bool:
        """Put every body back at the Horizons IC. New IAS15 so warp dt is gone."""
        if not self._epoch_particles:
            return False
        copies = [
            Particle(
                name=p.name,
                mass=p.mass,
                radius=p.radius,
                x=p.x,
                y=p.y,
                z=p.z,
                vx=p.vx,
                vy=p.vy,
                vz=p.vz,
                massive=p.massive,
                tracer=p.tracer,
                kind=p.kind,
                parent=p.parent,
            )
            for p in self._epoch_particles
        ]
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
        self.enter_sandbox()
        body = self.nbody.find(name)
        if body is None or not body.massive:
            return False
        spec = BODY_BY_NAME.get(name)
        base_mass = mass_kg(spec) if spec is not None else body.mass
        clamped = max(0.001, min(1000.0, float(factor)))
        ok = self.nbody.write_mass_radius(name, base_mass * clamped, body.radius)
        if ok:
            self.mass_scales[name] = clamped
            self.counterfactual = True
            self.energy0 = self.nbody.energy()
            self.l0 = self.nbody.angular_momentum()
        return ok

    def apply_orbital_dv(
        self,
        name: str,
        *,
        prograde: float = 0.0,
        radial: float = 0.0,
        normal: float = 0.0,
    ) -> bool:
        """Apply delta-v in the body's live RTN orbital frame around its parent."""
        self.enter_sandbox()
        body = self.nbody.find(name)
        if body is None:
            return False
        view = BodyView(
            name=body.name,
            kind=body.kind,
            tracer=body.tracer,
            x=body.x,
            y=body.y,
            z=body.z,
            vx=body.vx,
            vy=body.vy,
            vz=body.vz,
            radius=body.radius,
            mass=body.mass,
            parent=body.parent,
        )
        r_vec, v_vec, _mu, _about, _orig = self.about(view)
        rmag = math.sqrt(r_vec[0] ** 2 + r_vec[1] ** 2 + r_vec[2] ** 2)
        vmag = math.sqrt(v_vec[0] ** 2 + v_vec[1] ** 2 + v_vec[2] ** 2)
        if rmag < 1.0 or vmag < 1e-9:
            return False
        rx, ry, rz = r_vec[0] / rmag, r_vec[1] / rmag, r_vec[2] / rmag
        tx, ty, tz = v_vec[0] / vmag, v_vec[1] / vmag, v_vec[2] / vmag
        nx = ry * tz - rz * ty
        ny = rz * tx - rx * tz
        nz = rx * ty - ry * tx
        nmag = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nmag < 1e-12:
            nx, ny, nz = 0.0, 0.0, 1.0
        else:
            nx, ny, nz = nx / nmag, ny / nmag, nz / nmag
        dv = (
            tx * prograde + rx * radial + nx * normal,
            ty * prograde + ry * radial + ny * normal,
            tz * prograde + rz * radial + nz * normal,
        )
        ok = self.nbody.apply_delta_v(name, dv, massive_only=False)
        if ok:
            self.counterfactual = True
            self.energy0 = self.nbody.energy()
            self.l0 = self.nbody.angular_momentum()
        return ok

    def spawn_sandbox_body(
        self,
        preset: str,
        *,
        anchor: str = "Earth",
        name: str = "",
    ) -> str:
        """Spawn an intuitive physical body into live REBOUND IAS15."""
        self.enter_sandbox()
        sun = self.nbody.find("Sun")
        if sun is None:
            raise RuntimeError("need the Sun")
        key = (preset or "asteroid").strip().lower()
        earth_spec = BODY_BY_NAME["Earth"]
        jup_spec = BODY_BY_NAME["Jupiter"]
        if key == "rogue_star":
            label = self._unique(name or "Rogue Star")
            r0 = 18.0 * AU_M
            self.nbody.add_particle(
                Particle(
                    name=label,
                    mass=0.5 * M_SUN,
                    radius=4.5e8,
                    x=sun.x - r0,
                    y=sun.y + 8.5 * AU_M,
                    z=sun.z + 1.5 * AU_M,
                    vx=sun.vx + 28_000.0,
                    vy=sun.vy - 9_500.0,
                    vz=sun.vz - 2_000.0,
                    massive=True,
                    kind="star",
                )
            )
        elif key == "hot_jupiter":
            label = self._unique(name or "Hot Jupiter")
            a = 0.25 * AU_M
            v = math.sqrt(GM_SUN / a)
            self.nbody.add_particle(
                Particle(
                    name=label,
                    mass=mass_kg(jup_spec),
                    radius=jup_spec.radius * 1.15,
                    x=sun.x + a,
                    y=sun.y,
                    z=sun.z,
                    vx=sun.vx,
                    vy=sun.vy + v,
                    vz=sun.vz,
                    massive=True,
                    kind="planet",
                )
            )
        elif key == "earth_twin":
            label = self._unique(name or "Counter-Earth")
            earth = self.nbody.find("Earth")
            if earth is not None:
                rx, ry, rz = earth.x - sun.x, earth.y - sun.y, earth.z - sun.z
                vx, vy, vz = earth.vx - sun.vx, earth.vy - sun.vy, earth.vz - sun.vz
                self.nbody.add_particle(
                    Particle(
                        name=label,
                        mass=mass_kg(earth_spec),
                        radius=earth_spec.radius,
                        x=sun.x - rx,
                        y=sun.y - ry,
                        z=sun.z - rz,
                        vx=sun.vx - vx,
                        vy=sun.vy - vy,
                        vz=sun.vz - vz,
                        massive=True,
                        kind="planet",
                    )
                )
            else:
                a = AU_M
                v = math.sqrt(GM_SUN / a)
                self.nbody.add_particle(
                    Particle(
                        name=label,
                        mass=mass_kg(earth_spec),
                        radius=earth_spec.radius,
                        x=sun.x - a,
                        y=sun.y,
                        z=sun.z,
                        vx=sun.vx,
                        vy=sun.vy - v,
                        vz=sun.vz,
                        massive=True,
                        kind="planet",
                    )
                )
        elif key == "comet":
            label = self._unique(name or "Halley-Class Comet")
            # Perihelion 0.58 AU, aphelion ~22 AU (e ~ 0.948)
            q = 0.58 * AU_M
            a = 11.3 * AU_M
            v_q = math.sqrt(GM_SUN * (2.0 / q - 1.0 / a))
            self.nbody.add_particle(
                Particle(
                    name=label,
                    mass=2.2e14,
                    radius=15_000.0,
                    x=sun.x + 2.6 * AU_M,
                    y=sun.y + 1.8 * AU_M,
                    z=sun.z + 0.6 * AU_M,
                    vx=sun.vx - v_q * 0.48,
                    vy=sun.vy - v_q * 0.12,
                    vz=sun.vz - v_q * 0.08,
                    massive=False,
                    kind="comet",
                )
            )
        elif key == "probe":
            host = self.nbody.find(anchor) or self.nbody.find("Earth") or sun
            x, y, z, vx, vy, vz, _tx, _ty, _tz = self._circular_state(host)
            label = self._unique(name or "Explorer Probe")
            self.add_probe(label, x, y, z, vx, vy, vz)
        else:
            label = self._unique(name or "Near-Earth Asteroid")
            a = 1.22 * AU_M
            v = math.sqrt(GM_SUN / a) * 0.92
            self.nbody.add_particle(
                Particle(
                    name=label,
                    mass=5.0e13,
                    radius=80_000.0,
                    x=sun.x + a * 0.85,
                    y=sun.y + a * 0.52,
                    z=sun.z + 0.05 * AU_M,
                    vx=sun.vx - v * 0.52,
                    vy=sun.vy + v * 0.85,
                    vz=sun.vz - 500.0,
                    massive=False,
                    kind="asteroid",
                )
            )
        self.counterfactual = True
        self.show_trails = True
        self.energy0 = self.nbody.energy()
        self.l0 = self.nbody.angular_momentum()
        return label

    def run_experiment(self, preset_id: str) -> dict[str, str | float]:
        """Reset to live DE440s sky, enter IAS15 sandbox, and stage a curated experiment."""
        key = (preset_id or "").strip().lower()
        self.reset_to_live()
        self.enter_sandbox()
        self.active_experiment = key
        self.show_trails = True
        self.paused = False

        if key == "rogue_star":
            name = self.spawn_sandbox_body("rogue_star", name="Rogue Star")
            self.set_signed_rate(RATE_MONTH)
            return {
                "id": key,
                "title": "Rogue Star Flyby",
                "focus": "Sun",
                "spawned": name,
                "summary": "0.5 M☉ star passing through the outer system at 28 km/s.",
            }
        if key == "double_sun":
            self.set_body_mass_scale("Sun", 2.0)
            self.set_signed_rate(RATE_WEEK)
            return {
                "id": key,
                "title": "Double Sun Mass (2× M☉)",
                "focus": "Sun",
                "spawned": "",
                "summary": (
                    "Solar mass doubled instantly — every planet dives into a tighter ellipse."
                ),
            }
        if key == "binary_sun":
            sun = self.nbody.find("Sun")
            assert sun is not None
            a = 4.2 * AU_M
            m2 = 0.6 * M_SUN
            v = math.sqrt(G_SI * (sun.mass + m2) / a)
            label = self._unique("Companion Star")
            self.nbody.add_particle(
                Particle(
                    name=label,
                    mass=m2,
                    radius=4.8e8,
                    x=sun.x + a,
                    y=sun.y,
                    z=sun.z,
                    vx=sun.vx,
                    vy=sun.vy + v,
                    vz=sun.vz,
                    massive=True,
                    kind="star",
                )
            )
            self.counterfactual = True
            self.set_signed_rate(RATE_WEEK)
            return {
                "id": key,
                "title": "Binary Sun System",
                "focus": "Sun",
                "spawned": label,
                "summary": "0.6 M☉ companion star injected at 4.2 AU.",
            }
        if key == "hohmann_mars":
            earth = self.nbody.find("Earth")
            sun = self.nbody.find("Sun")
            mars = self.nbody.find("Mars")
            assert earth is not None and sun is not None and mars is not None
            r1 = math.dist((earth.x, earth.y, earth.z), (sun.x, sun.y, sun.z))
            r2 = math.dist((mars.x, mars.y, mars.z), (sun.x, sun.y, sun.z))
            a_t = 0.5 * (r1 + r2)
            v_circ = math.sqrt(GM_SUN / r1)
            v_trans = math.sqrt(GM_SUN * (2.0 / r1 - 1.0 / a_t))
            dv_needed = v_trans - v_circ
            rx, ry, rz = earth.x - sun.x, earth.y - sun.y, earth.z - sun.z
            vx, vy, vz = earth.vx - sun.vx, earth.vy - sun.vy, earth.vz - sun.vz
            vmag = math.sqrt(vx * vx + vy * vy + vz * vz) or 1.0
            rmag = math.sqrt(rx * rx + ry * ry + rz * rz) or 1.0
            tx, ty, tz = vx / vmag, vy / vmag, vz / vmag
            ux, uy, uz = rx / rmag, ry / rmag, rz / rmag
            label = self._unique("Mars Transfer Craft")
            offset = earth.radius * 8.0
            self.add_probe(
                label,
                earth.x + ux * offset,
                earth.y + uy * offset,
                earth.z + uz * offset,
                earth.vx + tx * dv_needed,
                earth.vy + ty * dv_needed,
                earth.vz + tz * dv_needed,
            )
            self.set_signed_rate(RATE_DAY * 3.0)
            return {
                "id": key,
                "title": "Earth → Mars Hohmann Transfer",
                "focus": label,
                "spawned": label,
                "summary": (
                    f"Prograde burn +{dv_needed / 1000.0:.2f} km/s from Earth toward Mars orbit."
                ),
            }
        if key == "jupiter_migration":
            jup = self.nbody.find("Jupiter")
            sun = self.nbody.find("Sun")
            if jup is not None and sun is not None:
                v_j = math.hypot(jup.vx - sun.vx, jup.vy - sun.vy, jup.vz - sun.vz)
                self.apply_orbital_dv("Jupiter", prograde=-0.25 * v_j)
            self.set_signed_rate(RATE_WEEK * 2.0)
            return {
                "id": key,
                "title": "Jupiter Inward Migration",
                "focus": "Sun",
                "spawned": "",
                "summary": (
                    "Jupiter slowed by 25% — diving inward and perturbing the inner planets."
                ),
            }
        raise ValueError(f"Unknown experiment preset: {preset_id!r}")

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
        from arelis.physics.evolution import clamp_gyr, sample

        t = clamp_gyr(gyr)
        if self._present is None:
            self._capture_present()
        self._restore_present()
        self.future_gyr = t
        if abs(t) < 1e-6:
            self.energy0 = self.nbody.energy()
            self.l0 = self.nbody.angular_momentum()
            return 0.0
        track = sample(t)
        sun = self.nbody.find("Sun")
        if sun is None:
            return t
        m0 = sun.mass
        r0 = sun.radius
        self.nbody.write_mass_radius("Sun", m0 * track.m_sun, r0 * track.r_sun)
        sun = self.nbody.find("Sun")
        if sun is None:
            return t
        scale_r = 1.0 / max(track.m_sun, 1e-6)
        scale_v = track.m_sun
        present = {row[0]: row for row in (self._present or [])}
        moons: list[str] = []
        for p in list(self.nbody.particles):
            if p.name == "Sun":
                continue
            spec = BODY_BY_NAME.get(p.name)
            if spec is not None and spec.parent:
                moons.append(p.name)
                continue
            dx, dy, dz = p.x - sun.x, p.y - sun.y, p.z - sun.z
            dvx, dvy, dvz = p.vx - sun.vx, p.vy - sun.vy, p.vz - sun.vz
            self.nbody.write_state(
                p.name,
                sun.x + dx * scale_r,
                sun.y + dy * scale_r,
                sun.z + dz * scale_r,
                sun.vx + dvx * scale_v,
                sun.vy + dvy * scale_v,
                sun.vz + dvz * scale_v,
            )
        for name in moons:
            spec = BODY_BY_NAME[name]
            parent = self.nbody.find(spec.parent or "")
            snap_p = present.get(name)
            snap_parent = present.get(spec.parent or "")
            if parent is None or snap_p is None or snap_parent is None:
                continue
            self.nbody.write_state(
                name,
                parent.x + (snap_p[1] - snap_parent[1]),
                parent.y + (snap_p[2] - snap_parent[2]),
                parent.z + (snap_p[3] - snap_parent[3]),
                parent.vx + (snap_p[4] - snap_parent[4]),
                parent.vy + (snap_p[5] - snap_parent[5]),
                parent.vz + (snap_p[6] - snap_parent[6]),
            )
        self.counterfactual = True
        self.energy0 = self.nbody.energy()
        self.l0 = self.nbody.angular_momentum()
        return t

    def enter_inspect(self) -> None:
        """Spoken solar action=craft / inspect. No-op: the camera is inspect-only."""
        return

    def gravity_at(self, x: float, y: float, z: float) -> tuple[float, float, float, float]:
        """Newtonian g from massive bodies at a point. m/s^2."""
        gx = gy = gz = 0.0
        for p in self.nbody.particles:
            if not p.massive or p.mass <= 0.0:
                continue
            dx, dy, dz = p.x - x, p.y - y, p.z - z
            r2 = dx * dx + dy * dy + dz * dz
            r = r2**0.5
            if r < 1.0:
                continue
            a = G_SI * p.mass / r2
            gx += a * dx / r
            gy += a * dy / r
            gz += a * dz / r
        g = (gx * gx + gy * gy + gz * gz) ** 0.5
        return gx, gy, gz, g
