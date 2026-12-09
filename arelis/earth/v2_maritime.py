"""Milestone 3: True global live maritime AIS (AISStream WebSocket + BarentsWatch + Digitraffic).

Reuses the zero-dependency TLS WebSocket client in arelis.earth.ais (using existing
secrets.yaml `aisstream_key` and `barentswatch` credentials), persists snapshots in
EarthHttpCache (90s TTL) so panning never re-opens sockets unnecessarily, and converts
into compact EarthEntity ships with speed/heading for smooth coasting.
"""

from __future__ import annotations

import json
import math
import time

from arelis.earth.frames import ecef_to_geodetic
from arelis.earth.v2_feeds import EarthEntity, EarthHttpCache


def fetch_global_vessels(
    cache: EarthHttpCache,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    allow_network: bool = True,
) -> tuple[list[EarthEntity], str]:
    """Fetch real global live ships via AISStream + BarentsWatch + Digitraffic, cached 90s."""
    now = time.time()
    ttl_s = 90.0
    if bbox is not None:
        s, n, w, e = bbox
        cache_key = (
            f"ais_global:{round(s / 4) * 4}:{round(n / 4) * 4}"
            f":{round(w / 4) * 4}:{round(e / 4) * 4}"
        )
    else:
        cache_key = "ais_global:world"

    # Check SQLite cache first
    with cache._lock:
        row = cache._conn.execute(
            "SELECT fetched_unix, body FROM http_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
    if row is not None and (now - float(row[0])) < ttl_s:
        try:
            items = [EarthEntity.from_compact(d) for d in json.loads(row[1].decode("utf-8"))]
            cache._record_budget("ais_global", hit_delta=1, status="cache")
            return items, "cache"
        except Exception:  # fail-soft on optional AIS feed or malformed vessel row
            pass

    if not allow_network:
        return [], "offline"

    out: list[EarthEntity] = []
    status = "error"
    try:
        from arelis.earth.ais import fetch_ais

        raw = fetch_ais(bbox=bbox)
        if isinstance(raw, list):
            for ent in raw[:300]:
                try:
                    lat, lon, _ = ecef_to_geodetic(ent.x, ent.y, ent.z)
                    vx, vy, vz = ent.vx, ent.vy, ent.vz
                    spd = math.sqrt(vx * vx + vy * vy + vz * vz)
                    meta = dict(ent.meta or {})
                    hdg = float(meta.get("cog") or meta.get("heading") or 0.0)
                    src = (
                        "AISStream"
                        if str(ent.id).startswith("ais:")
                        else ("BarentsWatch" if "bw" in str(ent.id) else "Digitraffic AIS")
                    )
                    out.append(
                        EarthEntity(
                            id=str(ent.id),
                            layer="vessels",
                            name=str(ent.label or ent.id),
                            lat=lat,
                            lon=lon,
                            alt_m=0.0,
                            speed_mps=spd,
                            heading_deg=hdg,
                            source=src,
                            timestamp=now,
                            meta={
                                k: v
                                for k, v in meta.items()
                                if k in {"mmsi", "sog_kt", "ship_type", "dest"}
                            },
                        )
                    )
                except Exception:  # fail-soft on optional AIS feed or malformed vessel row
                    continue
            status = "live"
            cache._record_budget("ais_global", req_delta=1, status="live")
    except Exception as exc:
        cache._record_budget("ais_global", req_delta=1, status=f"err:{type(exc).__name__}")
        status = "error"

    if out:
        payload = json.dumps([e.to_compact() for e in out], separators=(",", ":")).encode("utf-8")
        with cache._lock:
            cache._conn.execute(
                """
                INSERT INTO http_cache (
                    cache_key, provider, url, etag, last_modified, fetched_unix, ttl_s, body
                )
                VALUES (?, 'ais_global', 'aisstream+digitraffic', '', '', ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    fetched_unix=excluded.fetched_unix, body=excluded.body
                """,
                (cache_key, now, ttl_s, payload),
            )
            cache._conn.commit()
    return out, status
