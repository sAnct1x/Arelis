"""Earth Zone V2: worldwide 3D extruded buildings via OSMBuildings Z15 GeoJSON tiles.

Fetches pre-indexed worldwide Z15 3D building tiles (footprints + real heights)
from data.osmbuildings.org in <500ms, caches permanently in EarthHttpCache (30-day TTL),
and extrudes walls + rooftops into a single float32 triangle buffer (Position3 + Normal3 + Color3)
for 60 FPS D3D11 rendering on the curved Earth sphere.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from arelis.earth.v2_feeds import EARTH_RADIUS_KM, EarthHttpCache
from arelis.earth.v2_tiles import lat_to_merc_y, lon_to_merc_x

GLOBE_RADIUS = 500.0
OSMBUILDINGS_TILE_FMT = "https://data.osmbuildings.org/0.2/59fcc2e8/tile/15/{x}/{y}.json"


def _lla_vec(lat_deg: float, lon_deg: float, alt_m: float) -> np.ndarray:
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    r = GLOBE_RADIUS * (1.0 + (alt_m / 1000.0) / EARTH_RADIUS_KM)
    cl = math.cos(lat)
    return np.array(
        [r * cl * math.sin(lon), r * math.sin(lat), r * cl * math.cos(lon)], dtype=np.float32
    )


def _parse_height_m(props: dict[str, Any]) -> float:
    for key in ("height", "building:height"):
        raw = props.get(key)
        if raw is not None:
            try:
                val = float(str(raw).strip().lower().replace("m", "").split()[0])
                if 2.0 <= val <= 900.0:
                    return val
            except Exception:  # malformed OSM building height/levels value
                pass
    lvls = props.get("levels") or props.get("building:levels")
    if lvls is not None:
        try:
            val = float(str(lvls).strip().split()[0]) * 3.6
            if 3.0 <= val <= 900.0:
                return val
        except Exception:  # malformed OSM building height/levels value
            pass
    return 14.0


def build_extruded_mesh(footprints: list[tuple[list[tuple[float, float]], float]]) -> np.ndarray:
    """Extrude [(ring_lat_lon, height_m), ...] into a single (N, 9) float32 triangle buffer.

    Vertex layout: px, py, pz, nx, ny, nz, r, g, b.
    """
    tris: list[np.ndarray] = []
    for ring, height_m in footprints:
        if len(ring) < 3:
            continue
        pts = ring[:-1] if (len(ring) > 3 and ring[0] == ring[-1]) else ring
        if len(pts) < 3:
            continue
        # Anchor base slightly below sphere chord (-15m) so buildings never float on curved mesh
        h_vis = max(18.0, height_m * 1.6)
        base_v = [_lla_vec(la, lo, -15.0) for la, lo in pts]
        top_v = [_lla_vec(la, lo, h_vis) for la, lo in pts]

        tall = min(1.0, height_m / 200.0)
        wall_col = np.array(
            [0.22 + 0.28 * tall, 0.38 + 0.42 * tall, 0.52 + 0.44 * tall], dtype=np.float32
        )
        roof_col = np.array(
            [0.32 + 0.30 * tall, 0.58 + 0.36 * tall, 0.78 + 0.22 * tall], dtype=np.float32
        )

        n_pts = len(pts)
        for i in range(n_pts):
            j = (i + 1) % n_pts
            b0, b1 = base_v[i], base_v[j]
            t0, t1 = top_v[i], top_v[j]
            norm = np.cross(b1 - b0, t0 - b0)
            nlen = float(np.linalg.norm(norm))
            if nlen < 1e-7:
                continue
            norm /= nlen
            for v in (b0, b1, t1, b0, t1, t0):
                tris.append(np.concatenate([v, norm, wall_col]))

        c_top = np.mean(top_v, axis=0)
        up = c_top / max(1e-6, float(np.linalg.norm(c_top)))
        for i in range(n_pts):
            j = (i + 1) % n_pts
            for v in (c_top, top_v[i], top_v[j]):
                tris.append(np.concatenate([v, up, roof_col]))

    if not tris:
        return np.zeros((0, 9), dtype=np.float32)
    return np.ascontiguousarray(np.vstack(tris), dtype=np.float32)


def fetch_city_buildings_mesh(
    cache: EarthHttpCache,
    lat: float,
    lon: float,
    *,
    allow_network: bool = True,
    max_buildings: int = 450,
) -> tuple[np.ndarray, int, str]:
    """Fetch & extrude worldwide 3D buildings around (lat, lon) via OSMBuildings Z15 tiles."""
    z = 15
    n = 1 << z
    cx = math.floor(lon_to_merc_x(lon) * n) % n
    cy = max(0, min(n - 1, math.floor(lat_to_merc_y(lat) * n)))

    footprints: list[tuple[list[tuple[float, float]], float]] = []
    last_status = "empty"

    # Fetch center tile + 4 cardinal neighbors for wide skyline coverage
    offsets = ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))
    for dx, dy in offsets:
        tx = (cx + dx) % n
        ty = max(0, min(n - 1, cy + dy))
        url = OSMBUILDINGS_TILE_FMT.format(x=tx, y=ty)
        data, status = cache.get_json(
            "osm_buildings",
            url,
            cache_key=f"osmbldg:15:{tx}:{ty}",
            ttl_s=30 * 86400.0,
            allow_network=allow_network,
        )
        if status in {"live", "cache", "304"}:
            last_status = status
        if not isinstance(data, dict):
            continue
        for feat in data.get("features") or []:
            geom = feat.get("geometry") or {}
            if geom.get("type") != "Polygon":
                continue
            coords = geom.get("coordinates") or []
            if not coords or len(coords[0]) < 3:
                continue
            ring = [(float(pt[1]), float(pt[0])) for pt in coords[0] if len(pt) >= 2]
            if len(ring) < 3:
                continue
            h = _parse_height_m(feat.get("properties") or {})
            footprints.append((ring, h))

    # Prioritize tallest iconic skyscrapers first so skylines look jaw-dropping!
    footprints.sort(key=lambda item: -item[1])
    footprints = footprints[:max_buildings]
    verts = build_extruded_mesh(footprints)
    return verts, len(footprints), last_status
