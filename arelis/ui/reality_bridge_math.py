"""Coordinate math, quaternions, orbit polylines, and background asset box for Reality Solar."""

from __future__ import annotations

import math
import threading
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QMatrix3x3, QQuaternion

from arelis.physics.elements import osculating

_CAM_SCENE_DIST = 60.0
_SPEED_C_M_S = 299_792_458.0

TEXTURE_BODY_NAMES: tuple[str, ...] = (
    "Sun",
    "Mercury",
    "Venus",
    "Earth",
    "Earth_night",
    "Earth_clouds",
    "Moon",
    "Mars",
    "Jupiter",
    "Saturn",
    "Saturn_ring",
    "Uranus",
    "Neptune",
    "Pluto",
    "Ceres",
    "Vesta",
    "MilkyWay",
)


class _AssetBox:
    """Thread-safe progress box polled on GUI thread; workers never touch Qt."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.note = ""
        self.de440s_just_ready = False
        self.textures_updated = False
        self.busy = False

    def set_note(self, msg: str) -> None:
        with self._lock:
            self.note = msg

    def mark_de440s(self) -> None:
        with self._lock:
            self.de440s_just_ready = True

    def mark_textures(self) -> None:
        with self._lock:
            self.textures_updated = True

    def set_busy(self, val: bool) -> None:
        with self._lock:
            self.busy = val

    def poll(self) -> tuple[str, bool, bool, bool]:
        with self._lock:
            d = self.de440s_just_ready
            t = self.textures_updated
            self.de440s_just_ready = False
            self.textures_updated = False
            return self.note, d, t, self.busy


def _hex_to_rgb_tuple(hex_col: str) -> tuple[float, float, float]:
    c = QColor(hex_col or "#a78bfa")
    return (c.redF(), c.greenF(), c.blueF())


def _file_url(path: Path) -> str:
    return QUrl.fromLocalFile(str(path.resolve())).toString()


def _compute_orbit_polyline(
    r_rel: tuple[float, float, float],
    v_rel: tuple[float, float, float],
    mu: float,
    parent_pos: tuple[float, float, float],
    focus_pos: tuple[float, float, float],
    scene_unit_m: float,
    *,
    samples: int = 112,
) -> list[tuple[float, float, float]] | None:
    el = osculating(r_rel, v_rel, mu)
    if el is None or el.e >= 0.995 or el.a <= 0.0:
        return None
    a = el.a
    e = el.e
    # Build perifocal basis P (eccentricity vector), W (angular momentum), Q = W x P
    rx, ry, rz = r_rel
    vx, vy, vz = v_rel
    rmag = math.sqrt(rx * rx + ry * ry + rz * rz)
    if rmag < 1.0:
        return None
    hx = ry * vz - rz * vy
    hy = rz * vx - rx * vz
    hz = rx * vy - ry * vx
    hmag = math.sqrt(hx * hx + hy * hy + hz * hz)
    if hmag < 1e-9:
        return None
    wx, wy, wz = hx / hmag, hy / hmag, hz / hmag

    if e > 1e-6:
        # e_vec = (v x h)/mu - r/|r|
        vhx = vy * hz - vz * hy
        vhy = vz * hx - vx * hz
        vhz = vx * hy - vy * hx
        ex = vhx / mu - rx / rmag
        ey = vhy / mu - ry / rmag
        ez = vhz / mu - rz / rmag
        emag = math.sqrt(ex * ex + ey * ey + ez * ez) or 1.0
        px, py, pz = ex / emag, ey / emag, ez / emag
    else:
        px, py, pz = rx / rmag, ry / rmag, rz / rmag

    qx = wy * pz - wz * py
    qy = wz * px - wx * pz
    qz = wx * py - wy * px

    # Current true anomaly nu0 so alpha gradient ends right at the planet's live position
    nu0 = math.atan2(
        rx * qx + ry * qy + rz * qz,
        rx * px + ry * py + rz * pz,
    )
    p_latus = a * (1.0 - e * e)
    fx, fy, fz = focus_pos
    ox, oy, oz = parent_pos
    inv = 1.0 / max(scene_unit_m, 1.0)
    pts: list[tuple[float, float, float]] = []
    for i in range(samples + 1):
        # Walk backwards from nu0 - 2*pi up to nu0 so tail fades cleanly into head
        nu = nu0 - 2.0 * math.pi * (1.0 - i / samples)
        rad = p_latus / max(1.0 + e * math.cos(nu), 1e-6)
        c, s = math.cos(nu), math.sin(nu)
        x_w = ox + rad * (c * px + s * qx)
        y_w = oy + rad * (c * py + s * qy)
        z_w = oz + rad * (c * pz + s * qz)
        # ECLIPJ2000 (x, y, z) -> QtQuick3D Y-up (x, z, -y)
        pts.append(((x_w - fx) * inv, (z_w - fz) * inv, -(y_w - fy) * inv))
    return pts


def _ecl_to_q3d(v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Convert ECLIPJ2000 (x, y, z) to QtQuick3D Y-up (x, z, -y)."""
    return (v[0], v[2], -v[1])


def _basis_to_quat(
    x_col: tuple[float, float, float],
    y_col: tuple[float, float, float],
    z_col: tuple[float, float, float],
) -> QQuaternion:
    """Build a right-handed QQuaternion from 3 orthonormal column vectors in Q3D world space."""
    m = QMatrix3x3(
        [
            x_col[0],
            y_col[0],
            z_col[0],
            x_col[1],
            y_col[1],
            z_col[1],
            x_col[2],
            y_col[2],
            z_col[2],
        ]
    )
    return QQuaternion.fromRotationMatrix(m).normalized()


def _body_frame_to_sphere_quat(
    frame: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    | None,
) -> tuple[float, float, float, float]:
    """Map ECLIPJ2000 body frame (prime_meridian, +90E, north_pole) to QtQuick3D #Sphere.

    In QtQuick3D #Sphere, +Y is North Pole, u=0.5 (Greenwich prime meridian) lies at +Z,
    and u=0.75 (+90 deg East) lies at +X.
    Check handedness: (+90E) x (+North) = +PrimeMeridian -> det = +1.
    """
    if frame is None:
        return (1.0, 0.0, 0.0, 0.0)
    xb, yb, zb = frame
    # World directions in QtQuick3D Y-up:
    # local +X -> +90E (yb)
    # local +Y -> North Pole (zb)
    # local +Z -> Prime Meridian 0 deg (xb)
    q = _basis_to_quat(_ecl_to_q3d(yb), _ecl_to_q3d(zb), _ecl_to_q3d(xb))
    return (float(q.scalar()), float(q.x()), float(q.y()), float(q.z()))


def _milky_way_quat() -> QQuaternion:
    """Exact J2000 Galactic-to-ECLIPJ2000 orientation for the Milky Way sky sphere."""
    from arelis.physics.attitude import equatorial_to_ecliptic

    # Galactic North Pole (RA=192.85948 deg, Dec=+27.12825 deg)
    ra_p, dec_p = math.radians(192.85948), math.radians(27.12825)
    gn_eq = (math.cos(dec_p) * math.cos(ra_p), math.cos(dec_p) * math.sin(ra_p), math.sin(dec_p))
    # Galactic Center (RA=266.4051 deg, Dec=-28.936175 deg)
    ra_c, dec_c = math.radians(266.4051), math.radians(-28.936175)
    gc_eq = (math.cos(dec_c) * math.cos(ra_c), math.cos(dec_c) * math.sin(ra_c), math.sin(dec_c))

    gn = _ecl_to_q3d(equatorial_to_ecliptic(*gn_eq))
    gc = _ecl_to_q3d(equatorial_to_ecliptic(*gc_eq))
    # Orthonormalize: +Y = Galactic North, +Z = Galactic Center, +X = +Y x +Z
    ex = gn[1] * gc[2] - gn[2] * gc[1]
    ey = gn[2] * gc[0] - gn[0] * gc[2]
    ez = gn[0] * gc[1] - gn[1] * gc[0]
    el = math.sqrt(ex * ex + ey * ey + ez * ez) or 1.0
    ex, ey, ez = ex / el, ey / el, ez / el
    czx = ey * gn[2] - ez * gn[1]
    czy = ez * gn[0] - ex * gn[2]
    czz = ex * gn[1] - ey * gn[0]
    return _basis_to_quat((ex, ey, ez), gn, (czx, czy, czz))
