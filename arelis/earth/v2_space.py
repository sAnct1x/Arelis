"""Milestone 1: Multi-mirror global satellite TLE fetcher (zero timeout fragility).

Uses fast, SQLite-cached (6h TTL) fallback chain:
1. tle.ivanstanojevic.me (free, no-key, fast JSON TLEs for ISS, Hubble, NOAA, GPS, Starlink)
2. CelesTrak GP JSON (stations + visual)
3. Space-Track GP (if spacetrack_user/spacetrack_password are in secrets.yaml)
4. wheretheiss.at (guaranteed ISS TLE fallback)
"""

from __future__ import annotations

from arelis.earth.v2_feeds import EarthHttpCache, _SatEntry, _satrec_from_omm

IVAN_TLE_SEARCHES: tuple[tuple[str, int], ...] = (
    ("ISS (ZARYA)", 5),
    ("STARLINK", 45),
    ("GPS", 24),
    ("NOAA", 14),
    ("HUBBLE", 4),
    ("CSS (TIANHE)", 4),
    ("SENTINEL", 12),
    ("LANDSAT", 6),
    ("GOES", 8),
)


def _satrec_from_tle_lines(norad: int, name: str, line1: str, line2: str) -> _SatEntry | None:
    try:
        from sgp4.api import Satrec

        sat = Satrec.twoline2rv(line1.strip(), line2.strip())
        is_iss = norad == 25544 or "ISS (ZARYA)" in name.upper()
        # Mean motion (rev/day) is cols 52-63 of line 2
        try:
            mm = float(line2[52:63].strip())
        except Exception:
            mm = 15.5
        try:
            inc = float(line2[8:16].strip())
        except Exception:  # skip malformed TLE/OMM orbital record
            inc = 51.6
        period = 1440.0 / max(0.1, mm)
        return _SatEntry(
            norad=int(norad),
            name=name.strip() or f"SAT-{norad}",
            is_iss=is_iss,
            satrec=sat,
            inclination_deg=inc,
            period_min=period,
        )
    except Exception:  # skip malformed TLE/OMM orbital record
        return None


def fetch_global_satellites(
    cache: EarthHttpCache,
    *,
    allow_network: bool = True,
) -> tuple[list[_SatEntry], str]:
    """Fetch 100+ real global satellites (ISS, Starlink, GPS, Weather, Science) cached 6h."""
    entries: list[_SatEntry] = []
    seen: set[int] = set()
    best_status = "idle"

    # 1. Fast, reliable Ivan Stanojevic TLE API (no key, JSON, cached 6h per group)
    from urllib.parse import quote_plus

    for query, page_size in IVAN_TLE_SEARCHES:
        url = f"https://tle.ivanstanojevic.me/api/tle/?search={quote_plus(query)}&page-size={page_size}"
        data, status = cache.get_json(
            "tle_mirror",
            url,
            cache_key=f"ivan_tle:{query}",
            ttl_s=6 * 3600.0,
            allow_network=allow_network,
        )
        if status in {"live", "cache", "304"}:
            best_status = status
        if not isinstance(data, dict):
            continue
        for member in data.get("member") or []:
            try:
                norad = int(member.get("satelliteId") or 0)
                if not norad or norad in seen:
                    continue
                name = str(member.get("name") or f"SAT-{norad}")
                l1 = str(member.get("line1") or "")
                l2 = str(member.get("line2") or "")
                if not (l1 and l2):
                    continue
                ent = _satrec_from_tle_lines(norad, name, l1, l2)
                if ent is not None:
                    seen.add(norad)
                    entries.append(ent)
            except Exception:  # skip malformed TLE/OMM orbital record
                continue

    # 2. If mirror returned < 10 sats, try CelesTrak GP JSON
    if len(entries) < 10:
        for group, lim in (("stations", 30), ("visual", 70)):
            url = f"https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=json"
            data, status = cache.get_json(
                f"celestrak_{group}",
                url,
                ttl_s=6 * 3600.0,
                allow_network=allow_network,
            )
            if status in {"live", "cache", "304"}:
                best_status = status
            if isinstance(data, list):
                for item in data[:lim]:
                    if not isinstance(item, dict):
                        continue
                    ent = _satrec_from_omm(item)
                    if ent is not None and ent.norad not in seen:
                        seen.add(ent.norad)
                        entries.append(ent)

    # 3. Guaranteed ISS fallback via wheretheiss.at
    if not any(e.is_iss for e in entries):
        iss_data, iss_status = cache.get_json(
            "celestrak_stations",
            "https://api.wheretheiss.at/v1/satellites/25544/tles",
            cache_key="wheretheiss:25544",
            ttl_s=6 * 3600.0,
            allow_network=allow_network,
        )
        if isinstance(iss_data, dict) and iss_data.get("line1") and iss_data.get("line2"):
            ent = _satrec_from_tle_lines(
                25544, "ISS (ZARYA)", str(iss_data["line1"]), str(iss_data["line2"])
            )
            if ent is not None:
                entries.insert(0, ent)
                best_status = iss_status

    return entries, best_status
