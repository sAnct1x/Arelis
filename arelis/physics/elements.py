"""Osculating Keplerian elements, Hill radius, sphere of influence."""

from __future__ import annotations

import math
from dataclasses import dataclass

from arelis.physics.constants import GM_SUN


@dataclass(frozen=True)
class Elements:
    a: float
    e: float
    i: float
    raan: float
    argp: float
    true_anomaly: float
    period_s: float


def vis_viva(r: float, a: float, mu: float) -> float:
    return math.sqrt(max(0.0, mu * (2.0 / r - 1.0 / a)))


def kepler_period(a: float, mu: float) -> float:
    return 2.0 * math.pi * math.sqrt(max(a, 0.0) ** 3 / mu)


def hill_radius(a: float, m: float, m_star: float) -> float:
    """Circular Hill radius a (m_p / 3 M_star)^(1/3)."""
    if m_star <= 0.0 or m <= 0.0 or a <= 0.0:
        return 0.0
    return a * (m / (3.0 * m_star)) ** (1.0 / 3.0)


ISO_G_FACTORS: tuple[float, ...] = (2.0, 4.0, 8.0)
BEAD_COUNT = 5


def newtonian_phi(mu: float, r: float) -> float:
    """Point-mass Φ = −μ/r. Newtonian. Not a GR potential."""
    return -float(mu) / max(float(r), 1.0)


BEAD_LAP_S = 8.0


def bead_true_anomalies(
    nu: float, n: int = BEAD_COUNT, *, phase: float = 0.0
) -> tuple[float, ...]:
    """Direction beads on an osculating ellipse. Half-step so none sits on the body.

    ``phase`` is a wall-clock chase along increasing true anomaly, a direction
    cue, not orbital motion. The planet still sits at ``nu``.
    """
    count = max(int(n), 1)
    step = 2.0 * math.pi / count
    base = float(nu) + 0.5 * step + float(phase)
    tau = 2.0 * math.pi
    return tuple((base + i * step) % tau for i in range(count))


def well_theta_count(n: int) -> int:
    return max(int(n), 4) * 2


def well_grid(
    mu: float,
    radius: float,
    *,
    extent: float | None = None,
    n: int = 28,
) -> list[tuple[float, float, float]]:
    """Polar ecliptic slice of Φ = −μ/r. Outline is a circle, not a square.

    Depth at the limb is 0.5 R so the dish is readable at inspect standoff.
    The shape follows 1/r. The vertical scale is for viewing, not GR.
    """
    r_body = max(float(radius), 1.0)
    span = float(extent) if extent is not None else 4.0 * r_body
    span = max(span, r_body * 1.05)
    mu = max(float(mu), 1.0)
    phi_limb = newtonian_phi(mu, r_body)
    phi_edge = newtonian_phi(mu, span)
    drop = phi_edge - phi_limb
    depth = 0.5 * r_body / max(drop, 1e-30)
    n_r = max(int(n), 4)
    n_th = well_theta_count(n_r)
    pts: list[tuple[float, float, float]] = []
    for ir in range(n_r + 1):
        rho = span * ir / n_r
        r = max(rho, r_body)
        z = (newtonian_phi(mu, r) - phi_edge) * depth
        for it in range(n_th):
            th = 2.0 * math.pi * it / n_th
            pts.append((rho * math.cos(th), rho * math.sin(th), z))
    return pts


def well_inner_ring(n: int) -> int:
    """Skip rings that sit on the photosphere. Default span is 4 R."""
    n_r = max(int(n), 4)
    return max(2, round(n_r * 0.28))


def well_line_indices(n: int) -> list[int]:
    """GL_LINES pairs: circular rings plus a few radial spokes outside the limb."""
    n_r = max(int(n), 4)
    n_th = well_theta_count(n_r)
    inner = well_inner_ring(n_r)
    idx: list[int] = []
    for ir in range(inner, n_r + 1):
        base = ir * n_th
        for it in range(n_th):
            idx.extend((base + it, base + (it + 1) % n_th))
    for it in range(0, n_th, 2):
        for ir in range(inner, n_r):
            idx.extend((ir * n_th + it, (ir + 1) * n_th + it))
    return idx


def sphere_of_influence(a: float, m: float, m_star: float) -> float:
    """Laplace SOI a (m / M_star)^(2/5)."""
    if m_star <= 0.0 or m <= 0.0 or a <= 0.0:
        return 0.0
    return a * (m / m_star) ** 0.4


def position_at_true_anomaly(el: Elements, nu: float) -> tuple[float, float, float]:
    """Inertial position on the osculating ellipse, same frame as the state."""
    p = el.a * (1.0 - el.e * el.e)
    r = p / (1.0 + el.e * math.cos(nu))
    cw = math.cos(el.argp + nu)
    sw = math.sin(el.argp + nu)
    c_om, s_om = math.cos(el.raan), math.sin(el.raan)
    ci, si = math.cos(el.i), math.sin(el.i)
    return (
        r * (c_om * cw - s_om * sw * ci),
        r * (s_om * cw + c_om * sw * ci),
        r * (sw * si),
    )


def osculating(
    r: tuple[float, float, float],
    v: tuple[float, float, float],
    mu: float = GM_SUN,
) -> Elements | None:
    """Heliocentric osculating elements. None if degenerate (escape, zero r)."""
    rx, ry, rz = r
    vx, vy, vz = v
    rmag = math.sqrt(rx * rx + ry * ry + rz * rz)
    v2 = vx * vx + vy * vy + vz * vz
    if rmag < 1.0 or mu <= 0.0:
        return None
    hx = ry * vz - rz * vy
    hy = rz * vx - rx * vz
    hz = rx * vy - ry * vx
    h = math.sqrt(hx * hx + hy * hy + hz * hz)
    if h < 1e-12:
        return None
    inc = math.acos(max(-1.0, min(1.0, hz / h)))
    n = math.sqrt(hx * hx + hy * hy)
    raan = math.atan2(hx, -hy) if n > 1e-12 else 0.0
    energy = v2 / 2.0 - mu / rmag
    if energy >= 0.0:
        return None
    a = -mu / (2.0 * energy)
    ex = (v2 - mu / rmag) * rx - (rx * vx + ry * vy + rz * vz) * vx
    ey = (v2 - mu / rmag) * ry - (rx * vx + ry * vy + rz * vz) * vy
    ez = (v2 - mu / rmag) * rz - (rx * vx + ry * vy + rz * vz) * vz
    ex /= mu
    ey /= mu
    ez /= mu
    e = math.sqrt(ex * ex + ey * ey + ez * ez)
    tau = 2.0 * math.pi
    if e > 1e-12:
        if n > 1e-12:
            cos_w = (-hy * ex + hx * ey) / n
            sin_w = (n / h) * ez - (hz / (n * h)) * (hx * ex + hy * ey)
            argp = math.atan2(sin_w, cos_w) % tau
        else:
            # Equatorial orbit (raan == 0): position_at_true_anomaly rotates by cos i = +-1.
            argp = (math.atan2(ey, ex) if hz >= 0.0 else math.atan2(-ey, ex)) % tau
        hxe_x = hy * ez - hz * ey
        hxe_y = hz * ex - hx * ez
        hxe_z = hx * ey - hy * ex
        sin_ta = (hxe_x * rx + hxe_y * ry + hxe_z * rz) / h
        cos_ta = ex * rx + ey * ry + ez * rz
        ta = math.atan2(sin_ta, cos_ta) % tau
    else:
        argp = 0.0
        if n > 1e-12:
            cos_u = (-hy * rx + hx * ry) / n
            sin_u = (n / h) * rz - (hz / (n * h)) * (hx * rx + hy * ry)
            ta = math.atan2(sin_u, cos_u) % tau
        else:
            ta = (math.atan2(ry, rx) if hz >= 0.0 else math.atan2(-ry, rx)) % tau
    return Elements(
        a=a,
        e=e,
        i=inc,
        raan=raan,
        argp=argp,
        true_anomaly=ta,
        period_s=kepler_period(a, mu),
    )
