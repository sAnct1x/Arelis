"""Earth Zone V2: persistent SQLite HTTP cache, API budget guard, and lean live feeds.

Design principles:
- Zero Chromium, zero 511/DOT spam, zero fake filler mixed into live telemetry.
- Every network call goes through EarthHttpCache (SQLite + ETag/Last-Modified + TTL
  + per-provider daily budget + minimum cooldown).
- Satellites (ISS + bright/active GP TLEs) are cached 6 hours on disk and propagated
  at 60 FPS locally via SGP4 at any timestamp (live UTC or DVR scrubbed time).
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from arelis.earth.v2_feeds_cache import EarthHttpCache
from arelis.earth.v2_feeds_models import (
    EARTH_PLACES,
    EARTH_RADIUS_KM,
    EARTH_RADIUS_M,
    LAYER_COLOR,
    LAYER_SPECS,
    PROVIDER_POLICY,
    EarthEntity,
    _user_agent,
    default_cache_path,
)
from arelis.earth.v2_feeds_sat import (
    _bearing_deg,
    _propagate_sat,
    _SatEntry,
    _satrec_from_omm,
    coast_entity,
)

__all__ = [
    "EARTH_PLACES",
    "EARTH_RADIUS_KM",
    "EARTH_RADIUS_M",
    "LAYER_COLOR",
    "LAYER_SPECS",
    "PROVIDER_POLICY",
    "EarthEntity",
    "EarthFeedManager",
    "EarthHttpCache",
    "_SatEntry",
    "_bearing_deg",
    "_propagate_sat",
    "_satrec_from_omm",
    "_user_agent",
    "coast_entity",
    "default_cache_path",
]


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
            cam_lat = round(center_lat, 1)
            cam_lon = round(center_lon, 1)
            key = f"cameras:{cam_lat}:{cam_lon}"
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
            wx_lat = round(center_lat * 2.0) / 2.0
            wx_lon = round(center_lon * 2.0) / 2.0
            key = f"weather:{wx_lat}:{wx_lon}"
            if force or (now - self._last_poll.get(key, 0.0) > 600.0):
                jobs.append(
                    ("weather", lambda la=wx_lat, lo=wx_lon, k=key: self._fetch_weather(la, lo, k))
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
