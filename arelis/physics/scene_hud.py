"""HUD diagnostics, orbital elements, Lagrange points, and gravity helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from arelis.physics.constants import AU_M, BODY_BY_NAME, G_SI, GM_SUN, M_SUN
from arelis.physics.elements import hill_radius, osculating, sphere_of_influence
from arelis.physics.engine import NBody
from arelis.physics.lagrange import sun_planet_l_points
from arelis.physics.scene_models import BodyView

if TYPE_CHECKING:
    from arelis.physics.scene import SolarSystem


def compute_about(
    nbody: NBody, body: BodyView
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
        parent = nbody.find(parent_name)
        parent_spec = BODY_BY_NAME.get(parent_name)
        if parent is not None and parent_spec is not None:
            return (
                (body.x - parent.x, body.y - parent.y, body.z - parent.z),
                (body.vx - parent.vx, body.vy - parent.vy, body.vz - parent.vz),
                parent_spec.gm,
                parent_name,
                (parent.x, parent.y, parent.z),
            )
    sun = nbody.find("Sun")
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


def compute_heliocentric(
    nbody: NBody, body: BodyView
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return position and velocity relative to the Sun."""
    r, v, _mu, _name, _origin = compute_about(nbody, body)
    if _name != "Sun":
        sun = nbody.find("Sun")
        if sun is not None:
            return (
                (body.x - sun.x, body.y - sun.y, body.z - sun.z),
                (body.vx - sun.vx, body.vy - sun.vy, body.vz - sun.vz),
            )
    return (r, v)


def compute_sun_hud(future_gyr: float) -> dict[str, float | str]:
    """Compute solar evolutionary track fields for HUD payloads."""
    from arelis.physics.evolution import sample

    track = sample(future_gyr) if abs(future_gyr) > 1e-6 else None
    return {
        "future_gyr": future_gyr,
        "sun_phase": track.phase if track else "main sequence",
        "sun_r": track.r_sun if track else 1.0,
        "sun_cite": track.cite if track else "",
    }


def compute_hud_for_body(
    scene: SolarSystem, body: BodyView
) -> dict[str, float | str | bool | None]:
    """Kepler + vis-viva about the catalog parent (Sun if the body is a planet).

    Hill and SOI are this body's own radii about that parent, not capture
    walls. Circ/esc are two-body numbers at the current radius.
    """
    r, v, mu, about, _origin = compute_about(scene.nbody, body)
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
        "energy_residual": scene.energy_residual(),
        "counterfactual": scene.counterfactual,
        "integrator": scene.integrator_note,
        "paused": scene.paused,
        "rate": scene.rate,
        "wall_lock": scene.wall_lock,
        "t_s": scene.t,
        "epoch_tdb": scene.epoch_tdb,
        "epoch_jd": scene.epoch_jd,
        "ic_date": scene.ic_date,
        **compute_sun_hud(scene.future_gyr),
    }


def compute_lagrange_sun_planet(
    nbody: NBody, planet_name: str
) -> dict[str, tuple[float, float, float]]:
    """Return Sun-planet L1..L5 coordinates in the inertial frame."""
    planet = nbody.find(planet_name)
    sun = nbody.find("Sun")
    if planet is None or sun is None:
        return {}
    r = (planet.x - sun.x, planet.y - sun.y, planet.z - sun.z)
    v = (planet.vx - sun.vx, planet.vy - sun.vy, planet.vz - sun.vz)
    pts = sun_planet_l_points(r, M_SUN, planet.mass, v)
    return {name: (sun.x + xyz[0], sun.y + xyz[1], sun.z + xyz[2]) for name, xyz in pts.items()}


def compute_gravity_at(
    nbody: NBody, x: float, y: float, z: float
) -> tuple[float, float, float, float]:
    """Newtonian g from massive bodies at a point. m/s^2."""
    gx = gy = gz = 0.0
    for p in nbody.particles:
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
