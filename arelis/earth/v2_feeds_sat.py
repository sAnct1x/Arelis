"""SGP4 satellite propagation and dead-reckoning coasting for Earth Zone V2."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from arelis.earth.frames import gmst_rad
from arelis.earth.v2_feeds_models import EARTH_RADIUS_KM, EARTH_RADIUS_M, EarthEntity


@dataclass
class _SatEntry:
    norad: int
    name: str
    is_iss: bool
    satrec: Any
    inclination_deg: float = 0.0
    period_min: float = 92.0


def _satrec_from_omm(omm: dict[str, Any]) -> _SatEntry | None:
    try:
        from sgp4 import omm as sgp4_omm
        from sgp4.api import Satrec

        sat = Satrec()
        sgp4_omm.initialize(sat, omm)
        norad = int(omm.get("NORAD_CAT_ID") or 0)
        name = str(omm.get("OBJECT_NAME") or f"SAT-{norad}").strip()
        is_iss = norad == 25544 or name.upper().startswith("ISS (ZARYA)")
        inc = float(omm.get("INCLINATION") or 0.0)
        mm = float(omm.get("MEAN_MOTION") or 15.5)
        period = 1440.0 / max(mm, 0.1)
        return _SatEntry(
            norad=norad,
            name=name,
            is_iss=is_iss,
            satrec=sat,
            inclination_deg=inc,
            period_min=period,
        )
    except Exception:  # fail-soft on external feed/cache I/O or malformed record
        return None


def _propagate_sat(entry: _SatEntry, unix_s: float) -> EarthEntity | None:
    try:
        from sgp4.api import jday

        dt = datetime.fromtimestamp(unix_s, tz=UTC)
        sec = dt.second + dt.microsecond * 1e-6
        jd, fr = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute, sec)
        err, r_km, v_km_s = entry.satrec.sgp4(jd, fr)
        if err != 0:
            return None
        # TEME -> ECEF via GMST
        theta = gmst_rad(jd + fr)
        ct, st = math.cos(theta), math.sin(theta)
        rx, ry, rz = r_km
        ex = rx * ct + ry * st
        ey = -rx * st + ry * ct
        ez = rz
        r_mag = math.sqrt(ex * ex + ey * ey + ez * ez)
        if r_mag < 100.0:
            return None
        lat = math.degrees(math.asin(max(-1.0, min(1.0, ez / r_mag))))
        lon = math.degrees(math.atan2(ey, ex))
        alt_m = max(0.0, (r_mag - EARTH_RADIUS_KM) * 1000.0)
        spd = math.sqrt(v_km_s[0] ** 2 + v_km_s[1] ** 2 + v_km_s[2] ** 2) * 1000.0

        # Estimate heading from +10s step
        jd2, fr2 = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute, sec + 10.0)
        err2, r2, _ = entry.satrec.sgp4(jd2, fr2)
        hdg = 0.0
        if err2 == 0:
            th2 = gmst_rad(jd2 + fr2)
            c2, s2 = math.cos(th2), math.sin(th2)
            ex2 = r2[0] * c2 + r2[1] * s2
            ey2 = -r2[0] * s2 + r2[1] * c2
            ez2 = r2[2]
            rm2 = math.sqrt(ex2 * ex2 + ey2 * ey2 + ez2 * ez2) or 1.0
            lat2 = math.degrees(math.asin(max(-1.0, min(1.0, ez2 / rm2))))
            lon2 = math.degrees(math.atan2(ey2, ex2))
            hdg = _bearing_deg(lat, lon, lat2, lon2)

        return EarthEntity(
            id=f"sat:{entry.norad}",
            layer="iss" if entry.is_iss else "satellites",
            name=entry.name,
            lat=lat,
            lon=lon,
            alt_m=alt_m,
            speed_mps=spd,
            heading_deg=hdg,
            source="CelesTrak SGP4",
            timestamp=unix_s,
            meta={
                "norad": entry.norad,
                "inclination_deg": round(entry.inclination_deg, 2),
                "period_min": round(entry.period_min, 1),
            },
        )
    except Exception:  # fail-soft on external feed/cache I/O or malformed record
        return None


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def coast_entity(entity: EarthEntity, now_unix: float) -> EarthEntity:
    """Dead-reckon moving flights, military & vessels smoothly between API polls."""
    if (
        entity.layer not in {"flights", "military", "vessels"}
        or entity.speed_mps <= 0.5
        or entity.timestamp <= 0.0
    ):
        return entity
    dt = max(0.0, min(90.0, now_unix - entity.timestamp))
    if dt <= 0.1:
        return entity
    dist_rad = (entity.speed_mps * dt) / EARTH_RADIUS_M
    brng = math.radians(entity.heading_deg)
    lat1 = math.radians(entity.lat)
    lon1 = math.radians(entity.lon)
    sin_lat2 = math.sin(lat1) * math.cos(dist_rad) + math.cos(lat1) * math.sin(dist_rad) * math.cos(
        brng
    )
    lat2 = math.asin(max(-1.0, min(1.0, sin_lat2)))
    lon2 = lon1 + math.atan2(
        math.sin(brng) * math.sin(dist_rad) * math.cos(lat1),
        math.cos(dist_rad) - math.sin(lat1) * math.sin(lat2),
    )
    lon_deg = ((math.degrees(lon2) + 540.0) % 360.0) - 180.0
    return EarthEntity(
        id=entity.id,
        layer=entity.layer,
        name=entity.name,
        lat=math.degrees(lat2),
        lon=lon_deg,
        alt_m=entity.alt_m,
        speed_mps=entity.speed_mps,
        heading_deg=entity.heading_deg,
        magnitude=entity.magnitude,
        source=entity.source,
        timestamp=entity.timestamp,
        meta=entity.meta,
    )
