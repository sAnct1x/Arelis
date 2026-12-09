"""Milestone 1: High-density global hazards (EMSC quakes, NASA FIRMS VIIRS fires, GDACS alerts).

Uses existing secrets.yaml `earth.firms_key` for real NASA FIRMS global thermal hotspots,
and zero-key EMSC + GDACS feeds, all routed through EarthHttpCache (SQLite + TTL).
"""

from __future__ import annotations

import csv
import io
import time

from arelis.earth.secrets import earth_secret
from arelis.earth.v2_feeds import EarthEntity, EarthHttpCache


def fetch_emsc_quakes(
    cache: EarthHttpCache,
    *,
    allow_network: bool = True,
) -> tuple[list[EarthEntity], str]:
    """Fetch recent M2.5+ earthquakes from EMSC SeismicPortal (fills Europe/Med/global gaps)."""
    url = "https://www.seismicportal.eu/fdsnws/event/1/query?limit=80&minmag=2.5&format=json"
    data, status = cache.get_json(
        "emsc_quakes",
        url,
        ttl_s=180.0,
        allow_network=allow_network,
    )
    out: list[EarthEntity] = []
    now = time.time()
    if isinstance(data, dict):
        for feat in data.get("features") or []:
            try:
                props = feat.get("properties") or {}
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                lon, lat = float(coords[0]), float(coords[1])
                depth = abs(float(coords[2])) if len(coords) > 2 and coords[2] is not None else 0.0
                mag = float(props.get("mag") or 0.0)
                region = str(props.get("flynn_region") or "Seismic Event").title()
                fid = str(feat.get("id") or props.get("unid") or len(out))
                out.append(
                    EarthEntity(
                        id=f"emsc:{fid}",
                        layer="quakes",
                        name=f"M{mag:.1f} · {region}",
                        lat=lat,
                        lon=lon,
                        alt_m=0.0,
                        magnitude=mag,
                        source="EMSC",
                        timestamp=now,
                        meta={"depth_km": round(depth, 1), "region": region},
                    )
                )
            except Exception:  # skip malformed hazard record
                continue
    return out, status


def fetch_firms_hotspots(
    cache: EarthHttpCache,
    *,
    allow_network: bool = True,
    max_fires: int = 160,
) -> tuple[list[EarthEntity], str]:
    """Fetch real global NASA FIRMS VIIRS active thermal fire hotspots (uses existing firms_key)."""
    key = earth_secret("firms_key", "ARELIS_FIRMS_KEY")
    if not key:
        return [], "no_key"

    # Check SQLite cache directly for CSV text (15-min TTL)
    cache_key = "firms:viirs_world_1d"
    now = time.time()
    ttl_s = 900.0
    csv_text: str | None = None
    status = "error"

    with cache._lock:
        row = cache._conn.execute(
            "SELECT fetched_unix, body FROM http_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
    if row is not None and (now - float(row[0])) < ttl_s:
        csv_text = row[1].decode("utf-8", errors="ignore")
        cache._record_budget("nasa_firms", hit_delta=1, status="cache")
        status = "cache"
    elif allow_network and cache._requests_today("nasa_firms") < 96:
        url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/VIIRS_SNPP_NRT/world/1"
        try:
            resp = cache._client.get(url, timeout=15.0)
            if (
                resp.status_code == 200
                and len(resp.content) > 80
                and b"latitude" in resp.content[:120]
            ):
                raw = resp.content
                csv_text = raw.decode("utf-8", errors="ignore")
                with cache._lock:
                    cache._conn.execute(
                        """
                        INSERT INTO http_cache (
                            cache_key, provider, url, etag, last_modified,
                            fetched_unix, ttl_s, body
                        )
                        VALUES (?, 'nasa_firms', 'firms_world', '', '', ?, ?, ?)
                        ON CONFLICT(cache_key) DO UPDATE SET
                            fetched_unix=excluded.fetched_unix, body=excluded.body
                        """,
                        (cache_key, now, ttl_s, raw),
                    )
                    cache._conn.commit()
                cache._record_budget("nasa_firms", req_delta=1, status="live")
                status = "live"
            else:
                cache._record_budget("nasa_firms", req_delta=1, status=f"http_{resp.status_code}")
                status = f"http_{resp.status_code}"
        except Exception as exc:
            cache._record_budget("nasa_firms", req_delta=1, status=f"err:{type(exc).__name__}")
            status = "error"
    elif row is not None:
        csv_text = row[1].decode("utf-8", errors="ignore")
        status = "stale_cache"

    if not csv_text:
        return [], status

    # Parse CSV and keep highest Fire Radiative Power (FRP) hotspots deduplicated to ~0.35° grid
    grid: dict[tuple[int, int], tuple[float, float, float, str]] = {}
    reader = csv.DictReader(io.StringIO(csv_text))
    for r in reader:
        try:
            lat = float(r["latitude"])
            lon = float(r["longitude"])
            frp = float(r.get("frp") or 0.0)
            if frp < 12.0:
                continue
            cell = (round(lat * 3.0), round(lon * 3.0))
            prev = grid.get(cell)
            if prev is None or frp > prev[2]:
                grid[cell] = (lat, lon, frp, str(r.get("acq_date") or ""))
        except Exception:  # skip malformed hazard record
            continue

    top = sorted(grid.values(), key=lambda x: -x[2])[:max_fires]
    out: list[EarthEntity] = []
    for idx, (lat, lon, frp, acq) in enumerate(top):
        out.append(
            EarthEntity(
                id=f"firms:{idx}:{lat:.2f},{lon:.2f}",
                layer="events",
                name=f"Wildfire Hotspot · {int(frp)} MW",
                lat=lat,
                lon=lon,
                alt_m=0.0,
                magnitude=min(8.0, 2.0 + frp / 45.0),
                source="NASA FIRMS VIIRS",
                timestamp=now,
                meta={"frp_mw": round(frp, 1), "date": acq},
            )
        )
    return out, status
