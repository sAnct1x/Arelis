"""NASA JPL DE440s ephemeris + instant J2000 analytical orbital fallback.

DE440s (1550-2650 UTC, ~32 MB SPK) evaluates barycentric Solar System positions
and velocities in ICRF equatorial km / km/day via ``jplephem``, converted to SI
(m, m/s) in the J2000 ecliptic frame (ECLIPJ2000).

When de440s.bsp is not on disk yet (first launch download or offline),
Standish (JPL) J2000 analytical elements evaluate in <1 ms so Reality never
blocks the UI thread or falls back to circular toy positions.
"""

from __future__ import annotations

import logging
import math
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from arelis.paths import models_dir
from arelis.physics.constants import AU_M, BODIES, BODY_BY_NAME, DAY_S, GM_SUN
from arelis.physics.horizons import VectorState

log = logging.getLogger(__name__)

DE440S_FILENAME = "de440s.bsp"
DE440S_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de440s.bsp"
DE440S_MIN_JD = 2_287_184.5  # ~1550-01-01
DE440S_MAX_JD = 2_688_976.5  # ~2650-01-01

# IAU 2006 / J2000 mean obliquity of the ecliptic (23 deg 26' 21.448")
_OBLIQUITY_J2000_RAD = math.radians(23.43929111111111)
_COS_EPS = math.cos(_OBLIQUITY_J2000_RAD)
_SIN_EPS = math.sin(_OBLIQUITY_J2000_RAD)

_SPK_LOCK = threading.Lock()
_SPK_CACHE: tuple[Path, Any] | None = None
_DL_LOCK = threading.Lock()


def de440s_path() -> Path:
    return models_dir() / "astro" / "ephem" / DE440S_FILENAME


def de440s_ready() -> bool:
    p = de440s_path()
    return p.is_file() and p.stat().st_size > 10_000_000


def clamp_ephem_jd(jd_tdb: float) -> float:
    return min(DE440S_MAX_JD, max(DE440S_MIN_JD, float(jd_tdb)))


def ensure_de440s(
    on_progress: Callable[[str], None] | None = None,
    *,
    timeout_s: float = 120.0,
) -> Path | None:
    """Download de440s.bsp atomically if absent. Safe to call off the GUI thread."""
    target = de440s_path()
    if de440s_ready():
        return target
    if not _DL_LOCK.acquire(blocking=False):
        # Another thread is already downloading; wait briefly or return when ready.
        with _DL_LOCK:
            return target if de440s_ready() else None
    try:
        if de440s_ready():
            return target
        import httpx

        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".bsp.part")
        if on_progress is not None:
            on_progress("Downloading NASA JPL DE440s ephemeris…")
        last_pct = -5
        with httpx.Client(
            timeout=httpx.Timeout(timeout_s, connect=15.0),
            follow_redirects=True,
        ) as client:
            with client.stream("GET", DE440S_URL) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                with open(part, "wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=131_072):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        done += len(chunk)
                        if on_progress is not None:
                            if total > 0:
                                pct = int(done * 100 / total)
                                if pct >= last_pct + 5 or done >= total:
                                    last_pct = pct
                                    mb_d = done / (1024 * 1024)
                                    mb_t = total / (1024 * 1024)
                                    on_progress(f"JPL DE440s — {mb_d:.1f} / {mb_t:.1f} MB ({pct}%)")
                            else:
                                mb_d = done / (1024 * 1024)
                                on_progress(f"JPL DE440s — {mb_d:.1f} MB")
        if not part.is_file() or part.stat().st_size < 10_000_000:
            raise OSError("Downloaded de440s.bsp is unexpectedly small")
        os.replace(part, target)
        if on_progress is not None:
            on_progress("JPL DE440s ready")
        return target
    except Exception as exc:
        log.warning("DE440s download failed: %s", exc)
        part = target.with_suffix(".bsp.part")
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        if on_progress is not None:
            on_progress("DE440s offline — using J2000 elements")
        return None
    finally:
        _DL_LOCK.release()


def _open_spk(path: Path) -> Any:
    global _SPK_CACHE
    resolved = path.resolve()
    with _SPK_LOCK:
        if _SPK_CACHE is not None and _SPK_CACHE[0] == resolved:
            return _SPK_CACHE[1]
        from jplephem.spk import SPK

        kernel = SPK.open(str(resolved))
        _SPK_CACHE = (resolved, kernel)
        return kernel


def icrf_to_eclipj2000(
    x: float,
    y: float,
    z: float,
    vx: float,
    vy: float,
    vz: float,
) -> tuple[float, float, float, float, float, float]:
    """Rotate ICRF equatorial (J2000) to J2000 ecliptic (ECLIPJ2000)."""
    ye = _COS_EPS * y + _SIN_EPS * z
    ze = -_SIN_EPS * y + _COS_EPS * z
    vye = _COS_EPS * vy + _SIN_EPS * vz
    vze = -_SIN_EPS * vy + _COS_EPS * vz
    return (x, ye, ze, vx, vye, vze)


def _solve_kepler_e(mean_anom: float, ecc: float) -> float:
    m = math.remainder(mean_anom, 2.0 * math.pi)
    e = m + ecc * math.sin(m) if ecc < 0.8 else math.pi
    for _ in range(12):
        f = e - ecc * math.sin(e) - m
        fp = 1.0 - ecc * math.cos(e)
        de = -f / max(fp, 1e-12)
        e += de
        if abs(de) < 1e-12:
            break
    return e


def _elements_to_state(
    a_m: float,
    e: float,
    inc_deg: float,
    node_deg: float,
    lon_peri_or_arg_deg: float,
    mean_anom_or_lon_deg: float,
    mu: float,
    jd_tdb: float,
    *,
    is_mean_lon: bool = True,
    n_rad_s: float | None = None,
) -> tuple[float, float, float, float, float, float]:
    """Keplerian elements in ECLIPJ2000 to Cartesian state (m, m/s)."""
    a = max(float(a_m), 1.0)
    inc = math.radians(inc_deg)
    omega_node = math.radians(node_deg)
    if is_mean_lon:
        varpi = math.radians(lon_peri_or_arg_deg)
        arg_peri = varpi - omega_node
        m_anom = math.radians(mean_anom_or_lon_deg) - varpi
    else:
        arg_peri = math.radians(lon_peri_or_arg_deg)
        m_anom = math.radians(mean_anom_or_lon_deg)
    if n_rad_s is None:
        n_rad_s = math.sqrt(mu / (a * a * a))
    e_anom = _solve_kepler_e(m_anom, e)
    cos_e = math.cos(e_anom)
    sin_e = math.sin(e_anom)
    root = math.sqrt(max(0.0, 1.0 - e * e))
    x_orb = a * (cos_e - e)
    y_orb = a * root * sin_e
    r_mag = a * (1.0 - e * cos_e)
    factor = (n_rad_s * a * a) / max(r_mag, 1.0)
    vx_orb = -factor * sin_e
    vy_orb = factor * root * cos_e

    c_o = math.cos(omega_node)
    s_o = math.sin(omega_node)
    c_w = math.cos(arg_peri)
    s_w = math.sin(arg_peri)
    c_i = math.cos(inc)
    s_i = math.sin(inc)

    px = c_o * c_w - s_o * s_w * c_i
    py = s_o * c_w + c_o * s_w * c_i
    pz = s_w * s_i
    qx = -c_o * s_w - s_o * c_w * c_i
    qy = -s_o * s_w + c_o * c_w * c_i
    qz = c_w * s_i

    return (
        px * x_orb + qx * y_orb,
        py * x_orb + qy * y_orb,
        pz * x_orb + qz * y_orb,
        px * vx_orb + qx * vy_orb,
        py * vx_orb + qy * vy_orb,
        pz * vx_orb + qz * vy_orb,
    )


# Standish (JPL) J2000 ecliptic Keplerian elements + century rates (Table 1 / Table 2a)
# Format: (a0_au, da, e0, de, I0_deg, dI, L0_deg, dL, wbar0_deg, dwbar, Om0_deg, dOm)
_PLANET_J2000: dict[str, tuple[float, ...]] = {
    "Mercury": (
        0.38709927,
        0.00000037,
        0.20563593,
        0.00001906,
        7.00497902,
        -0.00594749,
        252.25032350,
        149472.67411175,
        77.45779628,
        0.16047689,
        48.33076593,
        -0.12534081,
    ),
    "Venus": (
        0.72333566,
        0.00000390,
        0.00677672,
        -0.00004107,
        3.39467605,
        -0.00078890,
        181.97909950,
        58517.81538729,
        131.60246718,
        0.00268329,
        76.67984255,
        -0.27769418,
    ),
    "Earth": (
        1.00000261,
        0.00000562,
        0.01671123,
        -0.00004392,
        -0.00001531,
        -0.01294668,
        100.46457166,
        35999.37244981,
        102.93768193,
        0.32327364,
        0.0,
        0.0,
    ),
    "Mars": (
        1.52371034,
        0.00001847,
        0.09339410,
        0.00007882,
        1.84969142,
        -0.00813131,
        -4.55343205,
        19140.30268499,
        -23.94362959,
        0.44441088,
        49.55953891,
        -0.29257343,
    ),
    "Jupiter": (
        5.20288700,
        -0.00011607,
        0.04838624,
        -0.00013253,
        1.30439695,
        -0.00183714,
        34.39644051,
        3034.74612775,
        14.72847983,
        0.21252668,
        100.47390909,
        0.20469106,
    ),
    "Saturn": (
        9.53667594,
        -0.00125060,
        0.05386179,
        -0.00050991,
        2.48599187,
        0.00193609,
        49.95424423,
        1222.49362201,
        92.59887831,
        -0.41897216,
        113.66242448,
        -0.28867794,
    ),
    "Uranus": (
        19.18916464,
        -0.00196176,
        0.04725744,
        -0.00004397,
        0.77263783,
        -0.00242939,
        313.23810451,
        428.48202785,
        170.95427630,
        0.40805281,
        74.01692503,
        0.04240589,
    ),
    "Neptune": (
        30.06992276,
        0.00026291,
        0.00859048,
        0.00005105,
        1.77004347,
        0.00035372,
        -55.12002969,
        218.45945325,
        44.96476227,
        -0.32241464,
        131.78422574,
        -0.00508664,
    ),
    "Pluto": (
        39.48211675,
        -0.00031596,
        0.24882730,
        0.00005170,
        17.14001206,
        0.00004818,
        238.92903833,
        145.20780515,
        224.06891629,
        -0.04062942,
        110.30393684,
        -0.01183482,
    ),
}

# Dwarf planets / major main-belt asteroids J2000 ecliptic Keplerian elements
# (a_au, e, i_deg, node_deg, arg_peri_deg, mean_anom_J2000_deg, period_days)
_MINOR_J2000: dict[str, tuple[float, float, float, float, float, float, float]] = {
    "Ceres": (2.7675059, 0.0758228, 10.59339, 80.30553, 73.59769, 95.98918, 1681.63),
    "Vesta": (2.361793, 0.088740, 7.14043, 103.85137, 151.19853, 20.86384, 1325.75),
    "Pallas": (2.77304, 0.23099, 34.837, 173.080, 310.049, 248.995, 1686.57),
    "Hygiea": (3.1394, 0.1146, 3.831, 283.20, 312.32, 189.20, 2031.8),
}

# Catalog satellites: parent equatorial J2000 elements -> Earth/parent state
# (a_m, e, i_deg, node_deg, arg_peri_deg, M0_deg, period_days)
_MOON_J2000: dict[str, tuple[float, float, float, float, float, float, float]] = {
    "Moon": (384_399_000.0, 0.0549, 5.145, 125.08, 318.15, 135.27, 27.321661),
    "Phobos": (9_376_000.0, 0.0151, 1.093, 207.8, 150.1, 90.0, 0.31891023),
    "Deimos": (23_463_000.0, 0.00033, 0.93, 79.4, 260.7, 210.0, 1.26244),
    "Io": (421_800_000.0, 0.0041, 0.050, 43.977, 84.129, 342.021, 1.769137786),
    "Europa": (671_100_000.0, 0.009, 0.470, 219.106, 88.970, 171.016, 3.551181),
    "Ganymede": (1_070_400_000.0, 0.0013, 0.20, 63.552, 192.417, 317.540, 7.15455296),
    "Callisto": (1_882_700_000.0, 0.0074, 0.192, 298.848, 52.643, 181.408, 16.6890184),
    "Mimas": (185_539_000.0, 0.0196, 1.574, 173.0, 332.5, 14.0, 0.942421959),
    "Enceladus": (237_948_000.0, 0.0047, 0.019, 342.0, 182.0, 199.0, 1.370218),
    "Tethys": (294_619_000.0, 0.0001, 1.12, 259.8, 45.2, 8.9, 1.887802),
    "Dione": (377_396_000.0, 0.0022, 0.019, 128.0, 284.0, 170.0, 2.736915),
    "Rhea": (527_108_000.0, 0.001258, 0.345, 351.0, 241.0, 290.0, 4.518212),
    "Titan": (1_221_870_000.0, 0.0288, 0.3485, 28.06, 180.53, 163.31, 15.945),
    "Iapetus": (3_560_820_000.0, 0.0286, 15.47, 81.1, 271.6, 200.0, 79.3215),
    "Miranda": (129_390_000.0, 0.0013, 4.232, 326.4, 68.3, 311.0, 1.413479),
    "Ariel": (191_020_000.0, 0.0012, 0.260, 22.4, 115.3, 156.0, 2.520379),
    "Umbriel": (266_000_000.0, 0.0039, 0.128, 33.5, 84.7, 12.0, 4.144177),
    "Titania": (435_910_000.0, 0.0011, 0.340, 99.8, 284.4, 24.0, 8.705872),
    "Oberon": (583_520_000.0, 0.0014, 0.058, 279.8, 104.4, 283.0, 13.463239),
    "Triton": (354_759_000.0, 0.000016, 156.885, 177.6, 220.4, 20.0, 5.876854),
}


def _analytical_planets(jd_tdb: float) -> dict[str, VectorState]:
    """Standish J2000 analytical planet + Moon vectors in heliocentric ECLIPJ2000."""
    T = (float(jd_tdb) - 2_451_545.0) / 36525.0
    out: dict[str, VectorState] = {
        "Sun": VectorState(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, units="SI", epoch_jd=jd_tdb)
    }
    for name, row in _PLANET_J2000.items():
        a0, da, e0, de, i0, di, l0, dl, w0, dw, om0, dom = row
        a_au = a0 + da * T
        e = max(0.0, e0 + de * T)
        inc = i0 + di * T
        L = l0 + dl * T
        varpi = w0 + dw * T
        om = om0 + dom * T
        x, y, z, vx, vy, vz = _elements_to_state(
            a_au * AU_M,
            e,
            inc,
            om,
            varpi,
            L,
            GM_SUN,
            jd_tdb,
            is_mean_lon=True,
        )
        out[name] = VectorState(x, y, z, vx, vy, vz, units="SI", epoch_jd=jd_tdb)
    return out


def _eval_minor_and_moons(states: dict[str, VectorState], jd_tdb: float) -> None:
    """Populate minor planets and catalog moons relative to their live parent state."""
    dt_days = float(jd_tdb) - 2_451_545.0
    sun = states.get("Sun")
    sx = sun.x if sun else 0.0
    sy = sun.y if sun else 0.0
    sz = sun.z if sun else 0.0
    svx = sun.vx if sun else 0.0
    svy = sun.vy if sun else 0.0
    svz = sun.vz if sun else 0.0

    for name, (a_au, e, inc, node, arg_p, m0, per_d) in _MINOR_J2000.items():
        if name in states:
            continue
        m_deg = m0 + (360.0 / per_d) * dt_days
        n_rad_s = (2.0 * math.pi) / (per_d * DAY_S)
        x, y, z, vx, vy, vz = _elements_to_state(
            a_au * AU_M,
            e,
            inc,
            node,
            arg_p,
            m_deg,
            GM_SUN,
            jd_tdb,
            is_mean_lon=False,
            n_rad_s=n_rad_s,
        )
        states[name] = VectorState(
            sx + x,
            sy + y,
            sz + z,
            svx + vx,
            svy + vy,
            svz + vz,
            units="SI",
            epoch_jd=jd_tdb,
        )

    from arelis.physics.attitude import body_frame_ecliptic

    for name, (a_m, e, inc, node, arg_p, m0, per_d) in _MOON_J2000.items():
        if name in states:
            continue
        spec = BODY_BY_NAME.get(name)
        if spec is None or spec.parent is None:
            continue
        parent = states.get(spec.parent)
        pspec = BODY_BY_NAME.get(spec.parent)
        if parent is None or pspec is None:
            continue
        m_deg = m0 + (360.0 / per_d) * dt_days
        n_rad_s = (2.0 * math.pi) / (per_d * DAY_S)
        x, y, z, vx, vy, vz = _elements_to_state(
            a_m,
            e,
            inc,
            node,
            arg_p,
            m_deg,
            pspec.gm + spec.gm,
            jd_tdb,
            is_mean_lon=False,
            n_rad_s=n_rad_s,
        )
        # Rotate planetary moons into their parent's real IAU equatorial plane
        # (ring plane for Saturn, 97.8 deg for Uranus).
        if spec.parent != "Earth":
            frame = body_frame_ecliptic(spec.parent, jd_tdb)
            if frame is not None:
                _fx, _fy, pole = frame
                # Build stable equatorial plane basis (e1, e2, pole) without spin phase
                px, py, pz = pole
                rx, ry, rz = (0.0, 0.0, 1.0) if abs(pz) < 0.9 else (1.0, 0.0, 0.0)
                e1x = ry * pz - rz * py
                e1y = rz * px - rx * pz
                e1z = rx * py - ry * px
                e1l = math.sqrt(e1x * e1x + e1y * e1y + e1z * e1z) or 1.0
                e1x, e1y, e1z = e1x / e1l, e1y / e1l, e1z / e1l
                e2x = py * e1z - pz * e1y
                e2y = pz * e1x - px * e1z
                e2z = px * e1y - py * e1x
                x, y, z = (
                    x * e1x + y * e2x + z * px,
                    x * e1y + y * e2y + z * py,
                    x * e1z + y * e2z + z * pz,
                )
                vx, vy, vz = (
                    vx * e1x + vy * e2x + vz * px,
                    vx * e1y + vy * e2y + vz * py,
                    vx * e1z + vy * e2z + vz * pz,
                )
        states[name] = VectorState(
            parent.x + x,
            parent.y + y,
            parent.z + z,
            parent.vx + vx,
            parent.vy + vy,
            parent.vz + vz,
            units="SI",
            epoch_jd=jd_tdb,
        )


def _eval_de440s_raw(kernel: Any, jd_tdb: float) -> dict[str, VectorState]:
    """Evaluate Sun, 8 planets, Earth Moon, and Pluto in SSB ECLIPJ2000 SI."""
    pairs = {(seg.center, seg.target): seg for seg in kernel.segments}

    def compute(center: int, target: int):
        pos_km, vel_kmd = kernel[center, target].compute_and_differentiate(jd_tdb)
        return pos_km, vel_kmd

    def get_ssb(bary_id: int, body_id: int | None = None):
        p0, v0 = compute(0, bary_id)
        if body_id is not None and (bary_id, body_id) in pairs:
            dp, dv = compute(bary_id, body_id)
            p0 = p0 + dp
            v0 = v0 + dv
        scale_v = 1_000.0 / DAY_S
        ex, ey, ez, evx, evy, evz = icrf_to_eclipj2000(
            float(p0[0]) * 1_000.0,
            float(p0[1]) * 1_000.0,
            float(p0[2]) * 1_000.0,
            float(v0[0]) * scale_v,
            float(v0[1]) * scale_v,
            float(v0[2]) * scale_v,
        )
        return VectorState(ex, ey, ez, evx, evy, evz, units="SI", epoch_jd=jd_tdb)

    states: dict[str, VectorState] = {
        "Sun": get_ssb(10),
        "Mercury": get_ssb(1, 199),
        "Venus": get_ssb(2, 299),
        "Earth": get_ssb(3, 399),
        "Moon": get_ssb(3, 301),
        "Mars": get_ssb(4, 499),
        "Jupiter": get_ssb(5, 599),
        "Saturn": get_ssb(6, 699),
        "Uranus": get_ssb(7, 799),
        "Neptune": get_ssb(8, 899),
        "Pluto": get_ssb(9, 999),
    }
    _eval_minor_and_moons(states, jd_tdb)
    return states


def eval_ephemeris(
    jd_tdb: float,
    *,
    bsp_path: Path | None = None,
) -> tuple[dict[str, VectorState], str]:
    """Evaluate all BODIES at ``jd_tdb``.

    Uses JPL DE440s SPK when present on disk (sub-arcsecond accuracy 1550-2650);
    otherwise returns Standish J2000 analytical states in <1 ms so startup never blocks.
    """
    jd = clamp_ephem_jd(jd_tdb)
    path = bsp_path or de440s_path()
    if path.is_file() and path.stat().st_size > 10_000_000:
        try:
            kernel = _open_spk(path)
            states = _eval_de440s_raw(kernel, jd)
            # Ensure every catalog body is filled.
            for spec in BODIES:
                if spec.name not in states:
                    log.debug("Body %s missing from ephemeris", spec.name)
            return states, "JPL DE440s"
        except Exception as exc:
            log.warning("DE440s evaluation error, falling back to J2000: %s", exc)

    states = _analytical_planets(jd)
    _eval_minor_and_moons(states, jd)
    return states, "J2000 analytical (DE440s loading)"
