"""Earth Zone V2: persistent SQLite HTTP cache, API budget guard, and lean live feeds.

Design principles:
- Zero Chromium, zero 511/DOT spam, zero fake filler mixed into live telemetry.
- Every network call goes through EarthHttpCache (SQLite + ETag/Last-Modified + TTL
  + per-provider daily budget + minimum cooldown).
- Satellites (ISS + bright/active GP TLEs) are cached 6 hours on disk and propagated
  at 60 FPS locally via SGP4 at any timestamp (live UTC or DVR scrubbed time).
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from arelis.earth.frames import gmst_rad

# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

EARTH_RADIUS_KM = 6371.0
EARTH_RADIUS_M = 6_371_000.0

LAYER_SPECS: tuple[dict[str, Any], ...] = (
    {"id": "iss", "label": "ISS", "color": "#5CE1E6", "default": True, "source": "CelesTrak SGP4"},
    {
        "id": "satellites",
        "label": "Satellites",
        "color": "#89B4FA",
        "default": True,
        "source": "CelesTrak SGP4",
    },
    {
        "id": "quakes",
        "label": "Earthquakes",
        "color": "#FF6B6B",
        "default": True,
        "source": "USGS GeoJSON",
    },
    {
        "id": "events",
        "label": "Wildfires & Events",
        "color": "#FF9F43",
        "default": True,
        "source": "NASA EONET",
    },
    {
        "id": "flights",
        "label": "Live Flights",
        "color": "#F9E2AF",
        "default": False,
        "source": "adsb.lol",
    },
    {
        "id": "military",
        "label": "Military ADS-B",
        "color": "#F38BA8",
        "default": False,
        "source": "adsb.lol /mil",
    },
    {
        "id": "cameras",
        "label": "Public Cameras",
        "color": "#A6E3A1",
        "default": False,
        "source": "DOT / TfL / Live",
    },
    {
        "id": "vessels",
        "label": "Maritime Vessels",
        "color": "#74C7EC",
        "default": False,
        "source": "Open AIS",
    },
    {
        "id": "internet",
        "label": "Internet & RF Infra",
        "color": "#CBA6F7",
        "default": False,
        "source": "IXPs / SatNOGS",
    },
    {
        "id": "weather",
        "label": "Weather",
        "color": "#94E2D5",
        "default": False,
        "source": "Open-Meteo",
    },
)

LAYER_COLOR: dict[str, str] = {s["id"]: s["color"] for s in LAYER_SPECS}

# Per-provider daily request limits and minimum TTLs (seconds)
PROVIDER_POLICY: dict[str, tuple[int, float]] = {
    "celestrak_stations": (24, 6 * 3600.0),
    "celestrak_visual": (24, 6 * 3600.0),
    "usgs_quakes": (480, 180.0),
    "nasa_eonet": (144, 600.0),
    "adsb_local": (1500, 25.0),
    "adsb_mil": (1200, 45.0),
    "open_meteo": (300, 600.0),
    "nominatim": (200, 30 * 86400.0),
    "nyc_cameras": (60, 6 * 3600.0),
    "tfl_cameras": (60, 6 * 3600.0),
    "sg_cameras": (240, 120.0),
    "caltrans_cameras": (60, 3600.0),
    "wsdot_cameras": (60, 6 * 3600.0),
    "fi_cameras": (60, 6 * 3600.0),
    "cars_cameras": (120, 6 * 3600.0),
    "ais_digitraffic": (480, 90.0),
    "ais_global": (480, 90.0),
    "satnogs": (24, 24 * 3600.0),
    "subsea_cables": (12, 30 * 86400.0),
    "osm_buildings": (180, 30 * 86400.0),
    "tle_mirror": (120, 6 * 3600.0),
    "emsc_quakes": (480, 180.0),
    "nasa_firms": (96, 900.0),
    "rainviewer": (288, 300.0),
}

# Built-in instant gazetteer (zero network latency for common fly-tos)
EARTH_PLACES: tuple[dict[str, Any], ...] = (
    {"name": "New York", "region": "USA", "lat": 40.7128, "lon": -74.0060, "alt_km": 45.0},
    {"name": "San Francisco", "region": "USA", "lat": 37.7749, "lon": -122.4194, "alt_km": 40.0},
    {"name": "Los Angeles", "region": "USA", "lat": 34.0522, "lon": -118.2437, "alt_km": 50.0},
    {"name": "Chicago", "region": "USA", "lat": 41.8781, "lon": -87.6298, "alt_km": 45.0},
    {"name": "Miami", "region": "USA", "lat": 25.7617, "lon": -80.1918, "alt_km": 40.0},
    {"name": "Washington DC", "region": "USA", "lat": 38.9072, "lon": -77.0369, "alt_km": 35.0},
    {"name": "Seattle", "region": "USA", "lat": 47.6062, "lon": -122.3321, "alt_km": 45.0},
    {
        "name": "Kennedy Space Center",
        "region": "Florida, USA",
        "lat": 28.5729,
        "lon": -80.6490,
        "alt_km": 25.0,
    },
    {
        "name": "Starbase Boca Chica",
        "region": "Texas, USA",
        "lat": 25.9972,
        "lon": -97.1561,
        "alt_km": 18.0,
    },
    {"name": "London", "region": "UK", "lat": 51.5074, "lon": -0.1278, "alt_km": 45.0},
    {"name": "Paris", "region": "France", "lat": 48.8566, "lon": 2.3522, "alt_km": 40.0},
    {"name": "Berlin", "region": "Germany", "lat": 52.5200, "lon": 13.4050, "alt_km": 45.0},
    {"name": "Rome", "region": "Italy", "lat": 41.9028, "lon": 12.4964, "alt_km": 40.0},
    {"name": "Tokyo", "region": "Japan", "lat": 35.6762, "lon": 139.6503, "alt_km": 50.0},
    {"name": "Seoul", "region": "South Korea", "lat": 37.5665, "lon": 126.9780, "alt_km": 45.0},
    {"name": "Singapore", "region": "Singapore", "lat": 1.3521, "lon": 103.8198, "alt_km": 30.0},
    {"name": "Sydney", "region": "Australia", "lat": -33.8688, "lon": 151.2093, "alt_km": 45.0},
    {"name": "Dubai", "region": "UAE", "lat": 25.2048, "lon": 55.2708, "alt_km": 40.0},
    {"name": "Cairo", "region": "Egypt", "lat": 30.0444, "lon": 31.2357, "alt_km": 45.0},
    {
        "name": "Rio de Janeiro",
        "region": "Brazil",
        "lat": -22.9068,
        "lon": -43.1729,
        "alt_km": 45.0,
    },
    {"name": "Toronto", "region": "Canada", "lat": 43.6532, "lon": -79.3832, "alt_km": 45.0},
    {"name": "Mexico City", "region": "Mexico", "lat": 19.4326, "lon": -99.1332, "alt_km": 45.0},
    {"name": "Mumbai", "region": "India", "lat": 19.0760, "lon": 72.8777, "alt_km": 45.0},
    {"name": "Beijing", "region": "China", "lat": 39.9042, "lon": 116.4074, "alt_km": 55.0},
    {
        "name": "Cape Town",
        "region": "South Africa",
        "lat": -33.9249,
        "lon": 18.4241,
        "alt_km": 45.0,
    },
    {"name": "Reykjavik", "region": "Iceland", "lat": 64.1466, "lon": -21.9426, "alt_km": 60.0},
    {"name": "Honolulu", "region": "Hawaii, USA", "lat": 21.3069, "lon": -157.8583, "alt_km": 45.0},
    {
        "name": "Mount Everest",
        "region": "Nepal / Tibet",
        "lat": 27.9881,
        "lon": 86.9250,
        "alt_km": 35.0,
    },
    {
        "name": "Grand Canyon",
        "region": "Arizona, USA",
        "lat": 36.1069,
        "lon": -112.1129,
        "alt_km": 55.0,
    },
)


@dataclass
class EarthEntity:
    """Compact real-time Earth telemetry entity."""

    id: str
    layer: str
    name: str
    lat: float
    lon: float
    alt_m: float = 0.0
    speed_mps: float = 0.0
    heading_deg: float = 0.0
    magnitude: float = 0.0
    source: str = ""
    timestamp: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_compact(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "layer": self.layer,
            "name": self.name,
            "lat": round(self.lat, 5),
            "lon": round(self.lon, 5),
            "alt_m": round(self.alt_m, 1),
            "spd": round(self.speed_mps, 1),
            "hdg": round(self.heading_deg, 1),
            "mag": round(self.magnitude, 2),
            "src": self.source,
            "ts": round(self.timestamp, 1),
            "meta": self.meta,
        }

    @classmethod
    def from_compact(cls, d: dict[str, Any]) -> EarthEntity:
        return cls(
            id=str(d["id"]),
            layer=str(d["layer"]),
            name=str(d.get("name") or d["id"]),
            lat=float(d["lat"]),
            lon=float(d["lon"]),
            alt_m=float(d.get("alt_m") or 0.0),
            speed_mps=float(d.get("spd") or 0.0),
            heading_deg=float(d.get("hdg") or 0.0),
            magnitude=float(d.get("mag") or 0.0),
            source=str(d.get("src") or ""),
            timestamp=float(d.get("ts") or 0.0),
            meta=dict(d.get("meta") or {}),
        )


def default_cache_path() -> Path:
    from arelis.paths import user_data_dir

    p = user_data_dir() / "reality" / "earth_cache.sqlite"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _user_agent() -> str:
    try:
        from arelis import __source_url__, __version__

        return f"Arelis/{__version__} (+{__source_url__})"
    except Exception:  # fail-soft on external feed/cache I/O or malformed record
        return "Arelis/0.3 (+https://github.com/arelis)"


# ---------------------------------------------------------------------------
# Persistent SQLite HTTP Cache + Rate-Limit / Quota Guard
# ---------------------------------------------------------------------------


class EarthHttpCache:
    """Thread-safe SQLite HTTP cache with ETag/TTL & daily per-provider budget."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_cache_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS http_cache (
                cache_key TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                url TEXT NOT NULL,
                etag TEXT DEFAULT '',
                last_modified TEXT DEFAULT '',
                fetched_unix REAL NOT NULL,
                ttl_s REAL NOT NULL,
                body BLOB NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_budget (
                provider TEXT NOT NULL,
                day TEXT NOT NULL,
                requests INTEGER NOT NULL DEFAULT 0,
                cache_hits INTEGER NOT NULL DEFAULT 0,
                last_status TEXT NOT NULL DEFAULT '',
                last_unix REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (provider, day)
            )
            """
        )
        self._conn.commit()
        self._client = httpx.Client(
            timeout=httpx.Timeout(10.0, connect=5.0),
            follow_redirects=True,
            headers={"User-Agent": _user_agent()},
        )

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:  # fail-soft on external feed/cache I/O or malformed record
            pass
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # fail-soft on external feed/cache I/O or malformed record
                pass

    def _today(self) -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    def _record_budget(
        self,
        provider: str,
        *,
        req_delta: int = 0,
        hit_delta: int = 0,
        status: str = "",
    ) -> None:
        day = self._today()
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO api_budget (provider, day, requests, cache_hits, last_status, last_unix)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, day) DO UPDATE SET
                    requests = requests + excluded.requests,
                    cache_hits = cache_hits + excluded.cache_hits,
                    last_status = CASE
                        WHEN excluded.last_status != '' THEN excluded.last_status
                        ELSE api_budget.last_status END,
                    last_unix = excluded.last_unix
                """,
                (provider, day, req_delta, hit_delta, status, now),
            )
            self._conn.commit()

    def _requests_today(self, provider: str) -> int:
        day = self._today()
        with self._lock:
            row = self._conn.execute(
                "SELECT requests FROM api_budget WHERE provider = ? AND day = ?",
                (provider, day),
            ).fetchone()
        return int(row[0]) if row else 0

    def get_json(
        self,
        provider: str,
        url: str,
        *,
        cache_key: str | None = None,
        ttl_s: float | None = None,
        allow_network: bool = True,
    ) -> tuple[Any | None, str]:
        """Return (parsed_json_or_none, status_tag).

        Status tags: 'cache', '304', 'live', 'budget_capped', 'stale_cache', 'error'.
        """
        key = cache_key or f"{provider}:{url}"
        max_daily, default_ttl = PROVIDER_POLICY.get(provider, (300, 300.0))
        eff_ttl = float(ttl_s if ttl_s is not None else default_ttl)
        now = time.time()

        with self._lock:
            row = self._conn.execute(
                "SELECT etag, last_modified, fetched_unix, body "
                "FROM http_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()

        cached_etag = ""
        cached_lm = ""
        cached_body: bytes | None = None
        if row is not None:
            cached_etag, cached_lm, fetched_unix, cached_body = row
            if (now - float(fetched_unix)) < eff_ttl:
                self._record_budget(provider, hit_delta=1, status="cache")
                try:
                    return json.loads(cached_body.decode("utf-8")), "cache"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    cached_body = None

        if not allow_network:
            if cached_body is not None:
                self._record_budget(provider, hit_delta=1, status="stale_cache")
                return json.loads(cached_body.decode("utf-8")), "stale_cache"
            return None, "offline"

        # Enforce daily request budget
        if self._requests_today(provider) >= max_daily:
            self._record_budget(provider, hit_delta=1 if cached_body else 0, status="budget_capped")
            if cached_body is not None:
                try:
                    return json.loads(cached_body.decode("utf-8")), "budget_capped"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    return None, "budget_capped"
            return None, "budget_capped"

        headers: dict[str, str] = {}
        if cached_etag:
            headers["If-None-Match"] = cached_etag
        if cached_lm:
            headers["If-Modified-Since"] = cached_lm

        try:
            resp = self._client.get(url, headers=headers)
        except Exception as exc:
            self._record_budget(provider, req_delta=1, status=f"err:{type(exc).__name__}")
            if cached_body is not None:
                try:
                    return json.loads(cached_body.decode("utf-8")), "stale_cache"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    pass
            return None, "error"

        if resp.status_code == 304 and cached_body is not None:
            with self._lock:
                self._conn.execute(
                    "UPDATE http_cache SET fetched_unix = ?, ttl_s = ? WHERE cache_key = ?",
                    (now, eff_ttl, key),
                )
                self._conn.commit()
            self._record_budget(provider, req_delta=1, hit_delta=1, status="304")
            try:
                return json.loads(cached_body.decode("utf-8")), "304"
            except Exception:  # fail-soft on external feed/cache I/O or malformed record
                return None, "error"

        if resp.status_code != 200:
            self._record_budget(provider, req_delta=1, status=f"http_{resp.status_code}")
            if cached_body is not None:
                try:
                    return json.loads(cached_body.decode("utf-8")), "stale_cache"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    pass
            return None, f"http_{resp.status_code}"

        raw = resp.content
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:  # fail-soft on external feed/cache I/O or malformed record
            self._record_budget(provider, req_delta=1, status="bad_json")
            return None, "bad_json"

        etag = resp.headers.get("ETag") or ""
        lm = resp.headers.get("Last-Modified") or ""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO http_cache
                    (cache_key, provider, url, etag, last_modified, fetched_unix, ttl_s, body)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    etag = excluded.etag,
                    last_modified = excluded.last_modified,
                    fetched_unix = excluded.fetched_unix,
                    ttl_s = excluded.ttl_s,
                    body = excluded.body
                """,
                (key, provider, url, etag, lm, now, eff_ttl, raw),
            )
            self._conn.commit()
        self._record_budget(provider, req_delta=1, status="live")
        return parsed, "live"

    def budget_summary(self) -> dict[str, Any]:
        day = self._today()
        with self._lock:
            rows = self._conn.execute(
                "SELECT provider, requests, cache_hits, last_status, last_unix "
                "FROM api_budget WHERE day = ?",
                (day,),
            ).fetchall()
            cache_entries = int(self._conn.execute("SELECT COUNT(*) FROM http_cache").fetchone()[0])
        total_req = 0
        total_hits = 0
        providers: list[dict[str, Any]] = []
        for prov, reqs, hits, status, last_u in rows:
            total_req += int(reqs)
            total_hits += int(hits)
            cap, ttl = PROVIDER_POLICY.get(prov, (300, 300.0))
            providers.append(
                {
                    "provider": prov,
                    "requests": int(reqs),
                    "limit": cap,
                    "cacheHits": int(hits),
                    "status": str(status),
                    "ttlSec": int(ttl),
                    "lastUnix": float(last_u),
                }
            )
        total_ops = total_req + total_hits
        hit_pct = round(100.0 * total_hits / total_ops) if total_ops > 0 else 100
        return {
            "requestsToday": total_req,
            "cacheHits": total_hits,
            "hitPct": hit_pct,
            "cacheEntries": cache_entries,
            "providers": providers,
        }


# ---------------------------------------------------------------------------
# SGP4 Satellite Propagator (zero-network 60 FPS propagation)
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Lean Live Feed Manager
# ---------------------------------------------------------------------------


class EarthFeedManager:
    """Manages lean, cached, viewport-aware real-time Earth feeds."""

    CELESTRAK_STATIONS = "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=json"
    CELESTRAK_VISUAL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=visual&FORMAT=json"
    WHERETHEISS_TLE = "https://api.wheretheiss.at/v1/satellites/25544/tles"
    USGS_QUAKES = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson"
    NASA_EONET = "https://eonet.gsfc.nasa.gov/api/v3/events?status=open&limit=100"
    ADSB_MIL = "https://api.adsb.lol/v2/mil"
    ADSB_LOCAL_FMT = "https://api.adsb.lol/v2/lat/{lat:.2f}/lon/{lon:.2f}/dist/{dist}"
    OPEN_METEO_FMT = (
        "https://api.open-meteo.com/v1/forecast?latitude={lat:.2f}&longitude={lon:.2f}"
        "&current=temperature_2m,wind_speed_10m,wind_direction_10m,weather_code"
    )
    NOMINATIM_FMT = "https://nominatim.openstreetmap.org/search?q={q}&format=json&limit=5"

    def __init__(self, cache: EarthHttpCache | None = None, *, allow_network: bool = True) -> None:
        self.cache = cache or EarthHttpCache()
        self.allow_network = allow_network
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="earth-v2-feed")
        self._lock = threading.Lock()
        self._inflight: set[str] = set()
        self._sats: list[_SatEntry] = []
        self._layer_entities: dict[str, list[EarthEntity]] = {s["id"]: [] for s in LAYER_SPECS}
        self._layer_status: dict[str, str] = {s["id"]: "idle" for s in LAYER_SPECS}
        self._last_poll: dict[str, float] = {}
        self._closed = False

    def close(self) -> None:
        self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)
        self.cache.close()

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            statuses = dict(self._layer_status)
            counts = {k: len(v) for k, v in self._layer_entities.items()}
            counts["iss"] = sum(1 for s in self._sats if s.is_iss)
            counts["satellites"] = sum(1 for s in self._sats if not s.is_iss)
        summary = self.cache.budget_summary()
        summary["layerStatus"] = statuses
        summary["layerCounts"] = counts
        return summary

    def request_refresh(
        self,
        enabled_layers: dict[str, bool],
        *,
        center_lat: float,
        center_lon: float,
        alt_km: float,
        force: bool = False,
    ) -> None:
        """Non-blocking refresh of due enabled layers."""
        if self._closed:
            return
        now = time.time()
        jobs: list[tuple[str, Any]] = []

        if enabled_layers.get("iss") or enabled_layers.get("satellites"):
            if (
                force
                or (not self._sats and "celestrak" not in self._inflight)
                or (now - self._last_poll.get("celestrak", 0.0) > 1800.0)
            ):
                jobs.append(("celestrak", self._fetch_satellites))

        if enabled_layers.get("quakes"):
            if force or (now - self._last_poll.get("quakes", 0.0) > 180.0):
                jobs.append(("quakes", self._fetch_quakes))

        if enabled_layers.get("events"):
            if force or (now - self._last_poll.get("events", 0.0) > 600.0):
                jobs.append(("events", self._fetch_events))

        if enabled_layers.get("flights"):
            if alt_km < 6000.0:
                rlat = round(center_lat)
                rlon = round(center_lon)
                dist = 250 if alt_km > 800.0 else 150
                key = f"flights:{rlat}:{rlon}"
                if force or (now - self._last_poll.get(key, 0.0) > 25.0):
                    jobs.append(
                        (
                            "flights",
                            lambda la=rlat, lo=rlon, d=dist, k=key: self._fetch_flights(
                                la, lo, d, k
                            ),
                        )
                    )
            else:
                if force or (now - self._last_poll.get("flights:global", 0.0) > 60.0):
                    jobs.append(("flights", self._fetch_global_flights))

        if enabled_layers.get("military"):
            if force or (now - self._last_poll.get("military", 0.0) > 45.0):
                jobs.append(("military", self._fetch_military))

        if enabled_layers.get("cameras") and alt_km <= 850.0:
            rlat = round(center_lat, 1)
            rlon = round(center_lon, 1)
            key = f"cameras:{rlat}:{rlon}"
            if force or (now - self._last_poll.get(key, 0.0) > 60.0):
                jobs.append(
                    (
                        "cameras",
                        lambda la=center_lat, lo=center_lon, ak=alt_km, k=key: self._fetch_cameras(
                            la, lo, ak, k
                        ),
                    )
                )

        if enabled_layers.get("vessels"):
            bbox = None
            if alt_km < 2500.0:
                span = 8.0 if alt_km > 600.0 else 3.0
                bbox = (
                    max(-85.0, center_lat - span),
                    min(85.0, center_lat + span),
                    center_lon - span,
                    center_lon + span,
                )
            vkey = (
                "vessels:world"
                if bbox is None
                else f"vessels:{round(center_lat / 3)}:{round(center_lon / 3)}"
            )
            if force or (now - self._last_poll.get(vkey, 0.0) > 90.0):
                jobs.append(("vessels", lambda b=bbox, k=vkey: self._fetch_vessels(b, k)))

        if enabled_layers.get("internet"):
            ikey = (
                f"internet:{round(center_lat, 1)}:{round(center_lon, 1)}"
                if alt_km <= 250.0
                else "internet:global"
            )
            if force or (now - self._last_poll.get(ikey, 0.0) > 600.0):
                jobs.append(
                    (
                        "internet",
                        lambda la=center_lat, lo=center_lon, ak=alt_km, k=ikey: (
                            self._fetch_internet(la, lo, ak, k)
                        ),
                    )
                )

        if enabled_layers.get("weather"):
            rlat = round(center_lat * 2.0) / 2.0
            rlon = round(center_lon * 2.0) / 2.0
            key = f"weather:{rlat}:{rlon}"
            if force or (now - self._last_poll.get(key, 0.0) > 600.0):
                jobs.append(
                    ("weather", lambda la=rlat, lo=rlon, k=key: self._fetch_weather(la, lo, k))
                )

        for tag, fn in jobs:
            with self._lock:
                if tag in self._inflight:
                    continue
                self._inflight.add(tag)
            self._pool.submit(self._run_job, tag, fn)

    def _run_job(self, tag: str, fn: Any) -> None:
        try:
            fn()
        finally:
            with self._lock:
                self._inflight.discard(tag)

    def _fetch_satellites(self) -> None:
        from arelis.earth.v2_space import fetch_global_satellites

        self._last_poll["celestrak"] = time.time()
        entries, tag = fetch_global_satellites(self.cache, allow_network=self.allow_network)
        with self._lock:
            if entries:
                self._sats = entries
            self._layer_status["iss"] = tag
            self._layer_status["satellites"] = tag

    def _fetch_quakes(self) -> None:
        self._last_poll["quakes"] = time.time()
        data, status = self.cache.get_json(
            "usgs_quakes",
            self.USGS_QUAKES,
            allow_network=self.allow_network,
        )
        out: list[EarthEntity] = []
        if isinstance(data, dict):
            for feat in (data.get("features") or [])[:150]:
                try:
                    props = feat.get("properties") or {}
                    coords = (feat.get("geometry") or {}).get("coordinates") or []
                    if len(coords) < 2:
                        continue
                    lon, lat = float(coords[0]), float(coords[1])
                    depth_km = (
                        float(coords[2]) if len(coords) > 2 and coords[2] is not None else 0.0
                    )
                    mag = float(props.get("mag") or 0.0)
                    if mag < 1.5:
                        continue
                    place = str(props.get("place") or "Earthquake")
                    ts = float(props.get("time") or 0.0) / 1000.0
                    out.append(
                        EarthEntity(
                            id=f"usgs:{feat.get('id') or len(out)}",
                            layer="quakes",
                            name=f"M{mag:.1f} · {place}",
                            lat=lat,
                            lon=lon,
                            alt_m=0.0,
                            magnitude=mag,
                            source="USGS",
                            timestamp=ts,
                            meta={"depth_km": round(depth_km, 1), "place": place},
                        )
                    )
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    continue
        # Merge EMSC Europe/Med/global seismic feed (deduplicated against USGS)
        try:
            from arelis.earth.v2_hazards import fetch_emsc_quakes

            emsc_list, _ = fetch_emsc_quakes(self.cache, allow_network=self.allow_network)
            seen_cells = {(round(e.lat * 4), round(e.lon * 4)) for e in out}
            for eq in emsc_list:
                cell = (round(eq.lat * 4), round(eq.lon * 4))
                if cell not in seen_cells:
                    seen_cells.add(cell)
                    out.append(eq)
        except Exception:  # fail-soft on external feed/cache I/O or malformed record
            pass
        with self._lock:
            if out or status in {"live", "cache", "304"}:
                self._layer_entities["quakes"] = out
            self._layer_status["quakes"] = status

    def _fetch_events(self) -> None:
        self._last_poll["events"] = time.time()
        data, status = self.cache.get_json(
            "nasa_eonet",
            self.NASA_EONET,
            allow_network=self.allow_network,
        )
        out: list[EarthEntity] = []
        if isinstance(data, dict):
            for ev in (data.get("events") or [])[:100]:
                try:
                    geoms = ev.get("geometry") or []
                    if not geoms:
                        continue
                    latest = geoms[-1]
                    coords = latest.get("coordinates") or []
                    if len(coords) < 2 or not isinstance(coords[0], (int, float)):
                        continue
                    lon, lat = float(coords[0]), float(coords[1])
                    cats = [str(c.get("title") or "") for c in (ev.get("categories") or [])]
                    cat = cats[0] if cats else "Natural Event"
                    out.append(
                        EarthEntity(
                            id=f"eonet:{ev.get('id') or len(out)}",
                            layer="events",
                            name=str(ev.get("title") or cat),
                            lat=lat,
                            lon=lon,
                            alt_m=0.0,
                            source="NASA EONET",
                            timestamp=time.time(),
                            meta={"category": cat, "date": str(latest.get("date") or "")},
                        )
                    )
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    continue
        # Merge NASA FIRMS VIIRS global thermal wildfire hotspots if firms_key is configured
        try:
            from arelis.earth.v2_hazards import fetch_firms_hotspots

            firms_list, f_stat = fetch_firms_hotspots(self.cache, allow_network=self.allow_network)
            if firms_list:
                out.extend(firms_list)
                if f_stat in {"live", "cache"}:
                    status = f_stat
        except Exception:  # fail-soft on external feed/cache I/O or malformed record
            pass
        with self._lock:
            if out or status in {"live", "cache", "304"}:
                self._layer_entities["events"] = out
            self._layer_status["events"] = status

    def _fetch_flights(self, rlat: float, rlon: float, dist_nm: int, poll_key: str) -> None:
        self._last_poll[poll_key] = time.time()
        url = self.ADSB_LOCAL_FMT.format(lat=rlat, lon=rlon, dist=dist_nm)
        data, status = self.cache.get_json(
            "adsb_local",
            url,
            cache_key=f"adsb_local:{rlat}:{rlon}:{dist_nm}",
            allow_network=self.allow_network,
        )
        out = self._parse_adsb_list(data, layer="flights", source="adsb.lol", limit=180)
        with self._lock:
            if out or status in {"live", "cache", "304"}:
                self._layer_entities["flights"] = out
            self._layer_status["flights"] = status

    def _fetch_military(self) -> None:
        self._last_poll["military"] = time.time()
        data, status = self.cache.get_json(
            "adsb_mil",
            self.ADSB_MIL,
            allow_network=self.allow_network,
        )
        out = self._parse_adsb_list(data, layer="military", source="adsb.lol /mil", limit=120)
        with self._lock:
            if out or status in {"live", "cache", "304"}:
                self._layer_entities["military"] = out
            self._layer_status["military"] = status

    def _fetch_global_flights(self) -> None:
        self._last_poll["flights:global"] = time.time()
        hubs = ((40.7, -74.0), (51.5, -0.1), (35.7, 139.7), (25.2, 55.3), (34.0, -118.2))
        out: list[EarthEntity] = []
        best = "idle"
        for la, lo in hubs:
            url = self.ADSB_LOCAL_FMT.format(lat=la, lon=lo, dist=250)
            data, st = self.cache.get_json(
                "adsb_local",
                url,
                cache_key=f"adsb_global:{la}:{lo}",
                ttl_s=60.0,
                allow_network=self.allow_network,
            )
            if st in {"live", "cache", "304"}:
                best = st
            out.extend(self._parse_adsb_list(data, layer="flights", source="adsb.lol", limit=36))
        with self._lock:
            if out:
                self._layer_entities["flights"] = out
            self._layer_status["flights"] = best

    def _fetch_cameras(self, lat: float, lon: float, alt_km: float, poll_key: str) -> None:
        from arelis.earth.v2_cameras import fetch_global_viewport_cameras

        self._last_poll[poll_key] = time.time()
        out, status = fetch_global_viewport_cameras(
            self.cache, lat, lon, alt_km, allow_network=self.allow_network
        )
        with self._lock:
            if out or status in {"live", "cache", "304", "none_in_view"}:
                self._layer_entities["cameras"] = out
            self._layer_status["cameras"] = status

    def _fetch_vessels(self, bbox: tuple[float, float, float, float] | None, poll_key: str) -> None:
        from arelis.earth.v2_maritime import fetch_global_vessels

        self._last_poll[poll_key] = time.time()
        out, status = fetch_global_vessels(self.cache, bbox=bbox, allow_network=self.allow_network)
        with self._lock:
            if out or status in {"live", "cache", "304"}:
                self._layer_entities["vessels"] = out
            self._layer_status["vessels"] = status

    def _fetch_internet(self, lat: float, lon: float, alt_km: float, poll_key: str) -> None:
        from arelis.earth.v2_internet import (
            fetch_global_internet_layer,
            fetch_submarine_cable_polylines,
        )

        self._last_poll[poll_key] = time.time()
        out, status = fetch_global_internet_layer(
            self.cache, lat, lon, alt_km, allow_network=self.allow_network
        )
        cables = fetch_submarine_cable_polylines(self.cache, allow_network=self.allow_network)
        with self._lock:
            if out:
                self._layer_entities["internet"] = out
            if cables:
                self._subsea_cables = cables
            self._layer_status["internet"] = status

    def subsea_cable_polylines(self) -> list[list[tuple[float, float, float]]]:
        with self._lock:
            return list(getattr(self, "_subsea_cables", []))

    @staticmethod
    def _parse_adsb_list(data: Any, *, layer: str, source: str, limit: int) -> list[EarthEntity]:
        if not isinstance(data, dict):
            return []
        ac_list = data.get("ac") or []
        now = time.time()
        out: list[EarthEntity] = []
        for ac in ac_list:
            if len(out) >= limit:
                break
            try:
                lat = ac.get("lat")
                lon = ac.get("lon")
                if lat is None or lon is None:
                    continue
                hex_id = str(ac.get("hex") or "").strip().lower()
                callsign = str(ac.get("flight") or hex_id or "AIRCRAFT").strip()
                alt_ft = ac.get("alt_baro")
                if isinstance(alt_ft, str):
                    alt_ft = 0.0
                alt_m = float(alt_ft or 0.0) * 0.3048
                gs_kt = float(ac.get("gs") or 0.0)
                hdg = float(ac.get("track") or 0.0)
                ac_type = str(ac.get("t") or "")
                reg = str(ac.get("r") or "")
                out.append(
                    EarthEntity(
                        id=f"{layer}:{hex_id or callsign}",
                        layer=layer,
                        name=callsign,
                        lat=float(lat),
                        lon=float(lon),
                        alt_m=max(0.0, alt_m),
                        speed_mps=gs_kt * 0.514444,
                        heading_deg=hdg,
                        source=source,
                        timestamp=now,
                        meta={
                            "icao": hex_id,
                            "type": ac_type,
                            "reg": reg,
                            "alt_ft": int(alt_ft or 0),
                        },
                    )
                )
            except Exception:  # fail-soft on external feed/cache I/O or malformed record
                continue
        return out

    def _fetch_weather(self, rlat: float, rlon: float, poll_key: str) -> None:
        self._last_poll[poll_key] = time.time()
        url = self.OPEN_METEO_FMT.format(lat=rlat, lon=rlon)
        data, status = self.cache.get_json(
            "open_meteo",
            url,
            cache_key=f"open_meteo:{rlat}:{rlon}",
            allow_network=self.allow_network,
        )
        out: list[EarthEntity] = []
        if isinstance(data, dict) and isinstance(data.get("current"), dict):
            cur = data["current"]
            temp = cur.get("temperature_2m")
            wind = cur.get("wind_speed_10m")
            wdir = cur.get("wind_direction_10m") or 0.0
            label = f"{temp}°C · {wind} km/h" if temp is not None else "Weather"
            out.append(
                EarthEntity(
                    id=f"wx:{rlat:.1f},{rlon:.1f}",
                    layer="weather",
                    name=label,
                    lat=rlat,
                    lon=rlon,
                    alt_m=0.0,
                    speed_mps=float(wind or 0.0) / 3.6,
                    heading_deg=float(wdir),
                    source="Open-Meteo",
                    timestamp=time.time(),
                    meta={"temp_c": temp, "wind_kmh": wind, "wmo": cur.get("weather_code")},
                )
            )
        with self._lock:
            if out:
                self._layer_entities["weather"] = out
            self._layer_status["weather"] = status

    def current_entities(self, enabled_layers: dict[str, bool], unix_s: float) -> list[EarthEntity]:
        """Return all active real entities at unix_s (SGP4 propagated + flight coasted)."""
        out: list[EarthEntity] = []
        with self._lock:
            sats = list(self._sats)
            layer_copy = {k: list(v) for k, v in self._layer_entities.items()}

        want_iss = bool(enabled_layers.get("iss"))
        want_sat = bool(enabled_layers.get("satellites"))
        if want_iss or want_sat:
            for s in sats:
                if s.is_iss and not want_iss:
                    continue
                if (not s.is_iss) and not want_sat:
                    continue
                ent = _propagate_sat(s, unix_s)
                if ent is not None:
                    out.append(ent)

        for layer_id, items in layer_copy.items():
            if layer_id in {"iss", "satellites"} or not enabled_layers.get(layer_id):
                continue
            for item in items:
                out.append(coast_entity(item, unix_s))
        return out

    def satellite_orbit_points(
        self, entity_id: str, unix_s: float, steps: int = 96
    ) -> list[tuple[float, float, float]]:
        """Return one full orbital track [(lat, lon, alt_m), ...] for a tracked satellite."""
        if not entity_id.startswith("sat:"):
            return []
        try:
            norad = int(entity_id.split(":", 1)[1])
        except ValueError:
            return []
        with self._lock:
            match = next((s for s in self._sats if s.norad == norad), None)
        if match is None:
            return []
        period_s = max(600.0, min(86400.0, match.period_min * 60.0))
        half = period_s * 0.5
        pts: list[tuple[float, float, float]] = []
        for i in range(steps + 1):
            t = unix_s - half + (period_s * i / steps)
            ent = _propagate_sat(match, t)
            if ent is not None:
                pts.append((ent.lat, ent.lon, ent.alt_m))
        return pts

    def search_places(self, query: str) -> list[dict[str, Any]]:
        """Instant local gazetteer match, with cached Nominatim fallback."""
        q = (query or "").strip().lower()
        if not q:
            return list(EARTH_PLACES[:10])
        hits = [p for p in EARTH_PLACES if q in p["name"].lower() or q in p["region"].lower()]
        if hits:
            return hits[:8]
        # Allow direct "lat, lon" input
        if "," in q:
            parts = [p.strip() for p in q.split(",", 1)]
            try:
                lat, lon = float(parts[0]), float(parts[1])
                if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                    return [
                        {
                            "name": f"{lat:.3f}, {lon:.3f}",
                            "region": "Coordinates",
                            "lat": lat,
                            "lon": lon,
                            "alt_km": 60.0,
                        }
                    ]
            except ValueError:
                pass
        # Cached Nominatim lookup
        from urllib.parse import quote_plus

        url = self.NOMINATIM_FMT.format(q=quote_plus(q))
        data, _ = self.cache.get_json(
            "nominatim", url, cache_key=f"nom:{q}", allow_network=self.allow_network
        )
        if isinstance(data, list):
            out: list[dict[str, Any]] = []
            seen_names: set[str] = set()
            for row in data[:10]:
                try:
                    raw_disp = str(row.get("display_name") or q)
                    parts = [p.strip() for p in raw_disp.split(",") if p.strip()]
                    if len(parts) >= 2 and parts[0].isdigit():
                        name = f"{parts[0]} {parts[1]}"
                        region = ", ".join(parts[2:4]).strip()
                    else:
                        name = parts[0] if parts else q
                        region = ", ".join(parts[1:3]).strip()
                    dkey = f"{name.lower()}|{region.lower()}"
                    if dkey in seen_names:
                        continue
                    seen_names.add(dkey)
                    out.append(
                        {
                            "name": name[:34],
                            "region": region,
                            "lat": float(row["lat"]),
                            "lon": float(row["lon"]),
                            "alt_km": 2.5 if (parts and parts[0].isdigit()) else 12.0,
                        }
                    )
                    if len(out) >= 5:
                        break
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    continue
            return out
        return []
