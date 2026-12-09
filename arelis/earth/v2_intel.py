"""Earth Zone V2: global internet IXP hub catalog & persistent watch zones."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arelis.earth.v2_feeds import EarthEntity


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


# ---------------------------------------------------------------------------
# Public Internet Infrastructure Hubs
# ---------------------------------------------------------------------------

# Major global Internet Exchange Points (IXPs) & Submarine Cable Landing Hubs (real coords)
GLOBAL_INTERNET_HUBS: tuple[dict[str, Any], ...] = (
    {
        "id": "ix:ashburn",
        "name": "Equinix Ashburn (US-East IX)",
        "lat": 39.0438,
        "lon": -77.4874,
        "role": "Global Backbone Hub · 70% US Traffic",
    },
    {
        "id": "ix:nyc",
        "name": "60 Hudson St / NYIIX",
        "lat": 40.7178,
        "lon": -74.0089,
        "role": "Transatlantic Cable & IXP Hub",
    },
    {
        "id": "ix:london",
        "name": "LINX London (Telehouse Docklands)",
        "lat": 51.5117,
        "lon": -0.0028,
        "role": "Europe Core Internet Exchange",
    },
    {
        "id": "ix:frankfurt",
        "name": "DE-CIX Frankfurt",
        "lat": 50.1189,
        "lon": 8.7324,
        "role": "World's Largest IXP (>15 Tbps)",
    },
    {
        "id": "ix:amsterdam",
        "name": "AMS-IX Amsterdam",
        "lat": 52.3547,
        "lon": 4.9556,
        "role": "Tier-1 European Exchange",
    },
    {
        "id": "ix:tokyo",
        "name": "JPIX / Equinix TY2 Tokyo",
        "lat": 35.6228,
        "lon": 139.7495,
        "role": "Trans-Pacific Cable Hub",
    },
    {
        "id": "ix:singapore",
        "name": "Equinix SG1 / SGIX",
        "lat": 1.2981,
        "lon": 103.7876,
        "role": "SE Asia Submarine Cable Hub",
    },
    {
        "id": "ix:sydney",
        "name": "Equinix SY3 / IX Australia",
        "lat": -33.9175,
        "lon": 151.1965,
        "role": "Oceania Core IXP",
    },
    {
        "id": "ix:sao_paulo",
        "name": "IX.br São Paulo",
        "lat": -23.5505,
        "lon": -46.6333,
        "role": "Latin America Largest IXP",
    },
    {
        "id": "ix:marseille",
        "name": "Marseille Interxion MRS1",
        "lat": 43.3189,
        "lon": 5.3676,
        "role": "16+ Subsea Cables (Asia/Africa/EU)",
    },
    {
        "id": "ix:miami",
        "name": "NAP of the Americas (Miami)",
        "lat": 25.7825,
        "lon": -80.1930,
        "role": "Americas Subsea Cable Gateway",
    },
    {
        "id": "ix:silicon_valley",
        "name": "Equinix SV1 San Jose",
        "lat": 37.2414,
        "lon": -121.7830,
        "role": "West Coast Core Exchange",
    },
    {
        "id": "ix:mumbai",
        "name": "Mumbai Subsea Cable Landing",
        "lat": 19.0176,
        "lon": 72.8562,
        "role": "India-Europe-Asia Cable Hub",
    },
    {
        "id": "ix:cape_town",
        "name": "Teraco CT1 / NAPAfrica",
        "lat": -33.9498,
        "lon": 18.4932,
        "role": "Africa Subsea Gateway",
    },
    {
        "id": "ix:dubai",
        "name": "UAE-IX Dubai",
        "lat": 25.0928,
        "lon": 55.1585,
        "role": "Middle East Core Exchange",
    },
)


# ---------------------------------------------------------------------------
# Persistent Arelis Watch Zones (Geofence Security & Alerting)
# ---------------------------------------------------------------------------


@dataclass
class WatchZone:
    id: int
    name: str
    lat: float
    lon: float
    radius_km: float
    layers: tuple[str, ...]
    created_unix: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "lat": round(self.lat, 4),
            "lon": round(self.lon, 4),
            "radiusKm": round(self.radius_km, 1),
            "layers": list(self.layers),
            "createdUnix": self.created_unix,
        }


class EarthWatchZoneStore:
    """Persistent SQLite geofence watch zones with live alert evaluation."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS watch_zones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                radius_km REAL NOT NULL,
                layers_json TEXT NOT NULL,
                created_unix REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # fail-soft on sqlite close or corrupt layers JSON
                pass

    def add_zone(
        self,
        name: str,
        lat: float,
        lon: float,
        radius_km: float = 150.0,
        layers: tuple[str, ...] | list[str] = (
            "flights",
            "military",
            "quakes",
            "events",
            "vessels",
        ),
    ) -> WatchZone:
        now = time.time()
        clean_layers = tuple(str(x) for x in layers if str(x))
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO watch_zones "
                "(name, lat, lon, radius_km, layers_json, created_unix) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(name).strip() or "Watch Zone",
                    float(lat),
                    float(lon),
                    max(5.0, float(radius_km)),
                    json.dumps(clean_layers),
                    now,
                ),
            )
            self._conn.commit()
            zid = int(cur.lastrowid)
        return WatchZone(
            zid,
            str(name).strip() or "Watch Zone",
            float(lat),
            float(lon),
            max(5.0, float(radius_km)),
            clean_layers,
            now,
        )

    def remove_zone(self, zone_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM watch_zones WHERE id = ?", (int(zone_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def list_zones(self) -> list[WatchZone]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, lat, lon, radius_km, layers_json, created_unix "
                "FROM watch_zones ORDER BY id ASC"
            ).fetchall()
        out: list[WatchZone] = []
        for zid, name, lat, lon, rad, ljson, created in rows:
            try:
                layers = tuple(json.loads(ljson))
            except Exception:  # fail-soft on sqlite close or corrupt layers JSON
                layers = ("flights", "military", "quakes")
            out.append(
                WatchZone(
                    int(zid), str(name), float(lat), float(lon), float(rad), layers, float(created)
                )
            )
        return out

    def evaluate(self, entities: list[EarthEntity]) -> list[dict[str, Any]]:
        """Return active alert summaries for all watch zones."""
        zones = self.list_zones()
        alerts: list[dict[str, Any]] = []
        for z in zones:
            hits_by_layer: dict[str, int] = {}
            samples: list[str] = []
            for e in entities:
                if e.layer not in z.layers:
                    continue
                if _haversine_km(z.lat, z.lon, e.lat, e.lon) <= z.radius_km:
                    hits_by_layer[e.layer] = hits_by_layer.get(e.layer, 0) + 1
                    if len(samples) < 3:
                        samples.append(e.name)
            total = sum(hits_by_layer.values())
            if total > 0:
                breakdown = ", ".join(f"{cnt} {lid}" for lid, cnt in sorted(hits_by_layer.items()))
                alerts.append(
                    {
                        "zoneId": z.id,
                        "zoneName": z.name,
                        "count": total,
                        "summary": f"{z.name}: {breakdown}",
                        "samples": samples,
                    }
                )
        return alerts


def watch_zone_ring_points(
    lat_deg: float, lon_deg: float, radius_km: float, steps: int = 64
) -> list[tuple[float, float, float]]:
    """Compute great-circle ring points [(lat, lon, alt_m), ...] for a watch zone."""
    ang = radius_km / 6371.0
    lat1 = math.radians(lat_deg)
    lon1 = math.radians(lon_deg)
    pts: list[tuple[float, float, float]] = []
    for i in range(steps + 1):
        brng = (2.0 * math.pi * i) / steps
        sin_lat2 = math.sin(lat1) * math.cos(ang) + math.cos(lat1) * math.sin(ang) * math.cos(brng)
        lat2 = math.asin(max(-1.0, min(1.0, sin_lat2)))
        lon2 = lon1 + math.atan2(
            math.sin(brng) * math.sin(ang) * math.cos(lat1),
            math.cos(ang) - math.sin(lat1) * math.sin(lat2),
        )
        pts.append((math.degrees(lat2), ((math.degrees(lon2) + 540.0) % 360.0) - 180.0, 2500.0))
    return pts
