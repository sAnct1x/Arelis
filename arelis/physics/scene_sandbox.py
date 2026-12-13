"""Sandbox spawning, orbital impulses, experiments, and solar-track scrubbing."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from arelis.physics.belt import generate_tracers
from arelis.physics.clocks import RATE_DAY, RATE_MONTH, RATE_WEEK
from arelis.physics.collision import stop_radius_m
from arelis.physics.constants import AU_M, BODY_BY_NAME, G_SI, GM_SUN, M_SUN, mass_kg
from arelis.physics.engine import NBody, Particle
from arelis.physics.scene_hud import compute_about
from arelis.physics.scene_models import particle_to_view

if TYPE_CHECKING:
    from arelis.physics.scene import SolarSystem


def unique_body_name(nbody: NBody, stem: str) -> str:
    """Return a unique particle name derived from stem."""
    base = (stem or "body").strip() or "body"
    label = base
    n = 2
    while nbody.find(label) is not None:
        label = f"{base}-{n}"
        n += 1
    return label


def host_for_spawn(nbody: NBody, lock: str) -> Particle:
    # A Sun lock is the overview, not a request to skim the photosphere.
    if lock == "Sun":
        host = nbody.find("Earth") or nbody.find("Sun")
    else:
        host = nbody.find(lock)
        if host is None or not host.massive:
            host = nbody.find("Earth") or nbody.find("Sun")
    if host is None:
        raise RuntimeError("no host to spawn around")
    return host


def circular_state(
    nbody: NBody, host: Particle
) -> tuple[float, float, float, float, float, float, float, float, float]:
    """Inertial circular injection around host, plus the tangent unit."""
    sun = nbody.find("Sun")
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


def co_rotate_velocity(
    sun: Particle, earth: Particle, px: float, py: float, pz: float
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


def spawn_probe(scene: SolarSystem) -> str:
    """Massless circular probe around the lock. Not in the Horizons IC."""
    host = host_for_spawn(scene.nbody, scene.lock)
    x, y, z, vx, vy, vz, _tx, _ty, _tz = circular_state(scene.nbody, host)
    label = unique_body_name(scene.nbody, "probe")
    scene.add_probe(label, x, y, z, vx, vy, vz)
    scene.lock = label
    return label


def spawn_tracer(scene: SolarSystem) -> str:
    """One debiased belt tracer, heliocentric about the live Sun."""
    sun = scene.nbody.find("Sun")
    if sun is None:
        raise RuntimeError("need the Sun")
    seed = 20260824 + len(scene.nbody.particles) + int(scene.t * 1e3)
    tr = generate_tracers(1, seed=seed)[0]
    label = unique_body_name(scene.nbody, "belt particle")
    scene.nbody.add_particle(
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
    scene.counterfactual = True
    scene.lock = label
    return label


def spawn_lagrange(scene: SolarSystem, which: str = "L4") -> str:
    """Massless particle at Sun-Earth CR3BP L-point. Not the N-body equilibrium."""
    pts = scene.lagrange_sun_earth()
    key = which.strip().upper() or "L4"
    if key not in pts:
        raise RuntimeError("need Sun and Earth for a Lagrange spawn")
    sun = scene.nbody.find("Sun")
    earth = scene.nbody.find("Earth")
    if sun is None or earth is None:
        raise RuntimeError("need Sun and Earth")
    px, py, pz = pts[key]
    vx, vy, vz = co_rotate_velocity(sun, earth, px, py, pz)
    label = unique_body_name(scene.nbody, f"SE-{key}")
    scene.nbody.add_particle(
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
    scene.counterfactual = True
    scene.show_lagrange = True
    scene.lock = label
    return label


def add_planet(scene: SolarSystem, a_m: float, name: str = "extra") -> str:
    """Add an Earth-mass planet on a circular heliocentric orbit of radius a_m."""
    sun = scene.nbody.find("Sun")
    if sun is None:
        raise RuntimeError("need the Sun")
    label = unique_body_name(scene.nbody, (name or "extra").strip() or "extra")
    a = max(float(a_m), 1.0e9)
    v = (GM_SUN / a) ** 0.5
    earth = BODY_BY_NAME["Earth"]
    scene.nbody.add_particle(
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
    scene.counterfactual = True
    scene.energy0 = scene.nbody.energy()
    scene.l0 = scene.nbody.angular_momentum()
    return label


def set_body_mass_scale(scene: SolarSystem, name: str, factor: float) -> bool:
    """Scale a body's mass relative to its catalog mass in live REBOUND IAS15."""
    scene.enter_sandbox()
    body = scene.nbody.find(name)
    if body is None or not body.massive:
        return False
    spec = BODY_BY_NAME.get(name)
    base_mass = mass_kg(spec) if spec is not None else body.mass
    clamped = max(0.001, min(1000.0, float(factor)))
    ok = scene.nbody.write_mass_radius(name, base_mass * clamped, body.radius)
    if ok:
        scene.mass_scales[name] = clamped
        scene.counterfactual = True
        scene.energy0 = scene.nbody.energy()
        scene.l0 = scene.nbody.angular_momentum()
    return ok


def apply_orbital_dv(
    scene: SolarSystem,
    name: str,
    *,
    prograde: float = 0.0,
    radial: float = 0.0,
    normal: float = 0.0,
) -> bool:
    """Apply delta-v in the body's live RTN orbital frame around its parent."""
    scene.enter_sandbox()
    body = scene.nbody.find(name)
    if body is None:
        return False
    r_vec, v_vec, _mu, _about, _orig = compute_about(scene.nbody, particle_to_view(body))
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
    ok = scene.nbody.apply_delta_v(name, dv, massive_only=False)
    if ok:
        scene.counterfactual = True
        scene.energy0 = scene.nbody.energy()
        scene.l0 = scene.nbody.angular_momentum()
    return ok


def spawn_sandbox_body(
    scene: SolarSystem,
    preset: str,
    *,
    anchor: str = "Earth",
    name: str = "",
) -> str:
    """Spawn an intuitive physical body into live REBOUND IAS15."""
    scene.enter_sandbox()
    sun = scene.nbody.find("Sun")
    if sun is None:
        raise RuntimeError("need the Sun")
    key = (preset or "asteroid").strip().lower()
    earth_spec = BODY_BY_NAME["Earth"]
    jup_spec = BODY_BY_NAME["Jupiter"]
    if key == "rogue_star":
        label = unique_body_name(scene.nbody, name or "Rogue Star")
        r0 = 18.0 * AU_M
        scene.nbody.add_particle(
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
        label = unique_body_name(scene.nbody, name or "Hot Jupiter")
        a = 0.25 * AU_M
        v = math.sqrt(GM_SUN / a)
        scene.nbody.add_particle(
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
        label = unique_body_name(scene.nbody, name or "Counter-Earth")
        earth = scene.nbody.find("Earth")
        if earth is not None:
            rx, ry, rz = earth.x - sun.x, earth.y - sun.y, earth.z - sun.z
            vx, vy, vz = earth.vx - sun.vx, earth.vy - sun.vy, earth.vz - sun.vz
            scene.nbody.add_particle(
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
            scene.nbody.add_particle(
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
        label = unique_body_name(scene.nbody, name or "Halley-Class Comet")
        # Perihelion 0.58 AU, aphelion ~22 AU (e ~ 0.948)
        q = 0.58 * AU_M
        a = 11.3 * AU_M
        v_q = math.sqrt(GM_SUN * (2.0 / q - 1.0 / a))
        scene.nbody.add_particle(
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
        host = scene.nbody.find(anchor) or scene.nbody.find("Earth") or sun
        x, y, z, vx, vy, vz, _tx, _ty, _tz = circular_state(scene.nbody, host)
        label = unique_body_name(scene.nbody, name or "Explorer Probe")
        scene.add_probe(label, x, y, z, vx, vy, vz)
    else:
        label = unique_body_name(scene.nbody, name or "Near-Earth Asteroid")
        a = 1.22 * AU_M
        v = math.sqrt(GM_SUN / a) * 0.92
        scene.nbody.add_particle(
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
    scene.counterfactual = True
    scene.show_trails = True
    scene.energy0 = scene.nbody.energy()
    scene.l0 = scene.nbody.angular_momentum()
    return label


def run_experiment(scene: SolarSystem, preset_id: str) -> dict[str, str | float]:
    """Reset to live DE440s sky, enter IAS15 sandbox, and stage a curated experiment."""
    key = (preset_id or "").strip().lower()
    scene.reset_to_live()
    scene.enter_sandbox()
    scene.active_experiment = key
    scene.show_trails = True
    scene.paused = False

    if key == "rogue_star":
        name = spawn_sandbox_body(scene, "rogue_star", name="Rogue Star")
        scene.set_signed_rate(RATE_MONTH)
        return {
            "id": key,
            "title": "Rogue Star Flyby",
            "focus": "Sun",
            "spawned": name,
            "summary": "0.5 M☉ star passing through the outer system at 28 km/s.",
        }
    if key == "double_sun":
        set_body_mass_scale(scene, "Sun", 2.0)
        scene.set_signed_rate(RATE_WEEK)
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
        sun = scene.nbody.find("Sun")
        assert sun is not None
        a = 4.2 * AU_M
        m2 = 0.6 * M_SUN
        v = math.sqrt(G_SI * (sun.mass + m2) / a)
        label = unique_body_name(scene.nbody, "Companion Star")
        scene.nbody.add_particle(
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
        scene.counterfactual = True
        scene.set_signed_rate(RATE_WEEK)
        return {
            "id": key,
            "title": "Binary Sun System",
            "focus": "Sun",
            "spawned": label,
            "summary": "0.6 M☉ companion star injected at 4.2 AU.",
        }
    if key == "hohmann_mars":
        earth = scene.nbody.find("Earth")
        sun = scene.nbody.find("Sun")
        mars = scene.nbody.find("Mars")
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
        label = unique_body_name(scene.nbody, "Mars Transfer Craft")
        offset = earth.radius * 8.0
        scene.add_probe(
            label,
            earth.x + ux * offset,
            earth.y + uy * offset,
            earth.z + uz * offset,
            earth.vx + tx * dv_needed,
            earth.vy + ty * dv_needed,
            earth.vz + tz * dv_needed,
        )
        scene.set_signed_rate(RATE_DAY * 3.0)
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
        jup = scene.nbody.find("Jupiter")
        sun = scene.nbody.find("Sun")
        if jup is not None and sun is not None:
            v_j = math.hypot(jup.vx - sun.vx, jup.vy - sun.vy, jup.vz - sun.vz)
            apply_orbital_dv(scene, "Jupiter", prograde=-0.25 * v_j)
        scene.set_signed_rate(RATE_WEEK * 2.0)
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


def set_future_gyr(scene: SolarSystem, gyr: float) -> float:
    """Scrub a cited solar track. Does not integrate 5 Gyr of IAS15."""
    from arelis.physics.evolution import clamp_gyr, sample

    t = clamp_gyr(gyr)
    if scene._present is None:
        scene._capture_present()
    scene._restore_present()
    scene.future_gyr = t
    if abs(t) < 1e-6:
        scene.energy0 = scene.nbody.energy()
        scene.l0 = scene.nbody.angular_momentum()
        return 0.0
    track = sample(t)
    sun = scene.nbody.find("Sun")
    if sun is None:
        return t
    m0 = sun.mass
    r0 = sun.radius
    scene.nbody.write_mass_radius("Sun", m0 * track.m_sun, r0 * track.r_sun)
    sun = scene.nbody.find("Sun")
    if sun is None:
        return t
    scale_r = 1.0 / max(track.m_sun, 1e-6)
    scale_v = track.m_sun
    present = {row[0]: row for row in (scene._present or [])}
    moons: list[str] = []
    for p in list(scene.nbody.particles):
        if p.name == "Sun":
            continue
        spec = BODY_BY_NAME.get(p.name)
        if spec is not None and spec.parent:
            moons.append(p.name)
            continue
        dx, dy, dz = p.x - sun.x, p.y - sun.y, p.z - sun.z
        dvx, dvy, dvz = p.vx - sun.vx, p.vy - sun.vy, p.vz - sun.vz
        scene.nbody.write_state(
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
        parent = scene.nbody.find(spec.parent or "")
        snap_p = present.get(name)
        snap_parent = present.get(spec.parent or "")
        if parent is None or snap_p is None or snap_parent is None:
            continue
        scene.nbody.write_state(
            name,
            parent.x + (snap_p[1] - snap_parent[1]),
            parent.y + (snap_p[2] - snap_parent[2]),
            parent.z + (snap_p[3] - snap_parent[3]),
            parent.vx + (snap_p[4] - snap_parent[4]),
            parent.vy + (snap_p[5] - snap_parent[5]),
            parent.vz + (snap_p[6] - snap_parent[6]),
        )
    scene.counterfactual = True
    scene.energy0 = scene.nbody.energy()
    scene.l0 = scene.nbody.angular_momentum()
    return t
