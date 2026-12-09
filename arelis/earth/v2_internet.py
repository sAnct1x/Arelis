"""Milestone 4: Global Internet Backbone — 3D TeleGeography Submarine Cables, IXPs & SatNOGS RF.

- TeleGeography Submarine Cable Map (no key, cached 30 days in SQLite): real subsea fiber-optic
  cable polylines across every ocean, rendered in a single GPU draw call.
- Global Tier-1 IXPs + live online SatNOGS RF ground stations.
"""

from __future__ import annotations

import time
from typing import Any

from arelis.earth.v2_feeds import EarthEntity, EarthHttpCache
from arelis.earth.v2_intel import GLOBAL_INTERNET_HUBS

SUBMARINE_CABLES_URL = "https://www.submarinecablemap.com/api/v3/cable/cable-geo.json"


def fetch_submarine_cable_polylines(
    cache: EarthHttpCache,
    *,
    allow_network: bool = True,
    max_lines: int = 180,
) -> list[list[tuple[float, float, float]]]:
    """Return major intercontinental subsea fiber-optic cable polylines [(lat, lon, alt_m), ...]."""
    data, _ = cache.get_json(
        "subsea_cables",
        SUBMARINE_CABLES_URL,
        cache_key="telegeography:cables_v3",
        ttl_s=30 * 86400.0,
        allow_network=allow_network,
    )
    if not isinstance(data, dict):
        return []
    lines: list[list[tuple[float, float, float]]] = []
    for feat in data.get("features") or []:
        if len(lines) >= max_lines:
            break
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords_list: list[Any] = []
        if gtype == "LineString":
            coords_list = [geom.get("coordinates") or []]
        elif gtype == "MultiLineString":
            coords_list = geom.get("coordinates") or []
        for raw_line in coords_list:
            if len(lines) >= max_lines:
                break
            if not isinstance(raw_line, list) or len(raw_line) < 4:
                continue
            # Decimate dense vertex chains cleanly to keep GPU polyline count snappy
            step = max(1, len(raw_line) // 24)
            pts: list[tuple[float, float, float]] = []
            for pt in raw_line[::step]:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    pts.append((float(pt[1]), float(pt[0]), 600.0))
            last = raw_line[-1]
            if isinstance(last, (list, tuple)) and len(last) >= 2:
                pts.append((float(last[1]), float(last[0]), 600.0))
            if len(pts) >= 2:
                lines.append(pts)
    return lines


def fetch_global_internet_layer(
    cache: EarthHttpCache,
    lat: float,
    lon: float,
    alt_km: float,
    *,
    allow_network: bool = True,
) -> tuple[list[EarthEntity], str]:
    """Combined global internet layer: Tier-1 IXPs + SatNOGS RF ground stations."""
    del lat, lon, alt_km
    now = time.time()
    out: list[EarthEntity] = [
        EarthEntity(
            id=h["id"],
            layer="internet",
            name=h["name"],
            lat=float(h["lat"]),
            lon=float(h["lon"]),
            alt_m=0.0,
            source="Global IXP / Subsea",
            timestamp=now,
            meta={"role": h["role"]},
        )
        for h in GLOBAL_INTERNET_HUBS
    ]
    best_status = "live"

    # SatNOGS live online RF stations (cached 24h)
    sat_data, sat_st = cache.get_json(
        "satnogs",
        "https://network.satnogs.org/api/stations/?status=2&format=json",
        ttl_s=24 * 3600.0,
        allow_network=allow_network,
    )
    if sat_st in {"live", "cache", "304"}:
        best_status = sat_st
    if isinstance(sat_data, list):
        for st in sat_data[:60]:
            try:
                out.append(
                    EarthEntity(
                        id=f"rf:satnogs:{st.get('id') or len(out)}",
                        layer="internet",
                        name=f"RF · {st.get('name') or 'Station'}",
                        lat=float(st["lat"]),
                        lon=float(st["lng"]),
                        alt_m=float(st.get("altitude") or 0.0),
                        source="SatNOGS RF",
                        timestamp=now,
                        meta={
                            "qth": str(st.get("qthlocator") or ""),
                            "obs": st.get("observations"),
                        },
                    )
                )
            except Exception:  # skip malformed internet/cable record
                continue

    return out, best_status
