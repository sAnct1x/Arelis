"""Milestone 2: Region-gated global public camera catalogs (zero global spam!).

Strictly checks camera (lat, lon) against regional bounding boxes and ONLY queries
the 1-2 matching public DOT / municipal camera feeds for that exact region,
cached in EarthHttpCache (SQLite, 6h TTL). Returns real live image URLs for
click-to-view inspection right inside the HUD.
"""

from __future__ import annotations

import math
import time
from typing import Any

from arelis.earth.secrets import earth_cars_key, earth_secret
from arelis.earth.v2_feeds import EarthEntity, EarthHttpCache


def _in_box(lat: float, lon: float, s: float, n: float, w: float, e: float) -> bool:
    return s <= lat <= n and w <= lon <= e


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


# Region-gated 511 / CARS camera catalogs: (host, label, (s, n, w, e), needs_key)
_CARS_REGIONS: tuple[tuple[str, str, tuple[float, float, float, float], bool], ...] = (
    ("511on.ca", "Ontario 511", (41.6, 56.9, -95.2, -74.3), False),
    ("511.alberta.ca", "Alberta 511", (49.0, 60.0, -120.0, -110.0), False),
    ("511.gov.mb.ca", "Manitoba 511", (49.0, 60.0, -102.0, -89.0), False),
    ("511.novascotia.ca", "Nova Scotia 511", (43.4, 47.1, -66.4, -59.7), False),
    ("hotline.gov.sk.ca", "Saskatchewan 511", (49.0, 60.0, -110.0, -101.3), False),
    ("fl511.com", "Florida 511", (24.4, 31.1, -87.7, -79.9), False),
    ("511ny.org", "New York 511", (40.4, 45.1, -79.8, -71.8), False),
    ("www.cotrip.org", "Colorado COtrip", (36.9, 41.1, -109.1, -102.0), False),
    ("511ia.org", "Iowa 511", (40.3, 43.6, -96.7, -90.1), False),
    ("511mn.org", "Minnesota 511", (43.4, 49.4, -97.3, -89.5), False),
    ("511ga.org", "Georgia 511", (30.3, 35.1, -85.7, -80.8), True),
    ("www.udottraffic.utah.gov", "Utah UDOT", (36.9, 42.1, -114.1, -109.0), True),
    ("az511.gov", "Arizona 511", (31.3, 37.1, -114.9, -109.0), True),
    ("www.nvroads.com", "Nevada 511", (35.0, 42.1, -120.1, -114.0), True),
    ("www.511la.org", "Louisiana 511", (28.9, 33.1, -94.1, -88.8), True),
    ("511.idaho.gov", "Idaho 511", (41.9, 49.1, -117.3, -111.0), True),
    ("511wi.gov", "Wisconsin 511", (42.4, 47.1, -92.9, -86.2), True),
    ("511pa.com", "Pennsylvania 511", (39.7, 42.3, -80.6, -74.6), True),
    ("511.alaska.gov", "Alaska 511", (51.0, 71.5, -170.0, -130.0), True),
)


def _extract_cars_image(cam: dict[str, Any]) -> str:
    views = cam.get("Views") or []
    if isinstance(views, list):
        for v in views:
            if isinstance(v, dict):
                u = str(v.get("Url") or v.get("ImageUrl") or "").strip()
                if u.startswith("http"):
                    return u
    for k in ("Url", "ImageUrl", "imageUrl"):
        u = str(cam.get(k) or "").strip()
        if u.startswith("http"):
            return u
    return ""


def fetch_global_viewport_cameras(
    cache: EarthHttpCache,
    lat: float,
    lon: float,
    alt_km: float,
    *,
    allow_network: bool = True,
) -> tuple[list[EarthEntity], str]:
    """Fetch ONLY the regional public camera catalogs covering (lat, lon)."""
    if alt_km > 850.0:
        return [], "zoom_in"

    now = time.time()
    out: list[EarthEntity] = []
    best_status = "none_in_view"

    # 1. NYC DOT TMC (live JPEGs)
    if _in_box(lat, lon, 40.45, 40.95, -74.30, -73.65):
        data, st = cache.get_json(
            "nyc_cameras",
            "https://webcams.nyctmc.org/api/cameras",
            ttl_s=6 * 3600.0,
            allow_network=allow_network,
        )
        if st in {"live", "cache", "304"}:
            best_status = st
        if isinstance(data, list):
            for cam in data:
                try:
                    if str(cam.get("isOnline") or "").lower() not in {"true", "1", ""}:
                        continue
                    cid = str(cam.get("id") or "")
                    img = str(
                        cam.get("imageUrl")
                        or (f"https://webcams.nyctmc.org/api/cameras/{cid}/image" if cid else "")
                    )
                    if not img:
                        continue
                    out.append(
                        EarthEntity(
                            id=f"cam:nyc:{cid}",
                            layer="cameras",
                            name=str(cam.get("name") or "NYC DOT Cam").strip(),
                            lat=float(cam["latitude"]),
                            lon=float(cam["longitude"]),
                            alt_m=15.0,
                            source="NYC DOT",
                            timestamp=now,
                            meta={
                                "area": str(cam.get("area") or "NYC"),
                                "image_url": img,
                                "refresh_s": 5,
                            },
                        )
                    )
                except Exception:  # skip malformed camera record
                    continue

    # 2. London TfL JamCams
    if _in_box(lat, lon, 51.25, 51.75, -0.55, 0.35):
        data, st = cache.get_json(
            "tfl_cameras",
            "https://api.tfl.gov.uk/Place/Type/JamCam",
            ttl_s=6 * 3600.0,
            allow_network=allow_network,
        )
        if st in {"live", "cache", "304"}:
            best_status = st
        if isinstance(data, list):
            for cam in data:
                try:
                    props = {
                        p.get("key"): p.get("value")
                        for p in (cam.get("additionalProperties") or [])
                        if isinstance(p, dict)
                    }
                    img = str(props.get("imageUrl") or "")
                    if not img:
                        continue
                    out.append(
                        EarthEntity(
                            id=f"cam:tfl:{cam.get('id')}",
                            layer="cameras",
                            name=str(cam.get("commonName") or "TfL JamCam").strip(),
                            lat=float(cam["lat"]),
                            lon=float(cam["lon"]),
                            alt_m=15.0,
                            source="London TfL",
                            timestamp=now,
                            meta={
                                "area": "London",
                                "image_url": img,
                                "video_url": str(props.get("videoUrl") or ""),
                                "refresh_s": 10,
                            },
                        )
                    )
                except Exception:  # skip malformed camera record
                    continue

    # 3. Singapore LTA
    if _in_box(lat, lon, 1.15, 1.50, 103.55, 104.10):
        data, st = cache.get_json(
            "sg_cameras",
            "https://api.data.gov.sg/v1/transport/traffic-images",
            ttl_s=120.0,
            allow_network=allow_network,
        )
        if st in {"live", "cache", "304"}:
            best_status = st
        if isinstance(data, dict):
            items = data.get("items") or []
            for cam in (items[0].get("cameras") if items else []) or []:
                try:
                    loc = cam.get("location") or {}
                    img = str(cam.get("image") or "")
                    if not img:
                        continue
                    cid = str(cam.get("camera_id") or len(out))
                    out.append(
                        EarthEntity(
                            id=f"cam:sg:{cid}",
                            layer="cameras",
                            name=f"SG LTA Cam {cid}",
                            lat=float(loc["latitude"]),
                            lon=float(loc["longitude"]),
                            alt_m=15.0,
                            source="Singapore LTA",
                            timestamp=now,
                            meta={"area": "Singapore", "image_url": img, "refresh_s": 20},
                        )
                    )
                except Exception:  # skip malformed camera record
                    continue

    # 4. California Caltrans (single matching district only!)
    if _in_box(lat, lon, 32.5, 42.0, -124.5, -114.0):
        district = (
            3
            if (lat >= 38.2 and lon >= -122.0)
            else (4 if lat >= 36.8 else (7 if lat >= 33.4 else 11))
        )
        url = f"https://cwwp2.dot.ca.gov/data/d{district}/cctv/cctvStatusD{district:02d}.json"
        data, st = cache.get_json(
            "caltrans_cameras",
            url,
            cache_key=f"caltrans:d{district}",
            ttl_s=3600.0,
            allow_network=allow_network,
        )
        if st in {"live", "cache", "304"}:
            best_status = st
        if isinstance(data, dict):
            for row in data.get("data") or []:
                try:
                    cctv = row.get("cctv") or {}
                    loc = cctv.get("location") or {}
                    img = str(
                        ((cctv.get("imageData") or {}).get("static") or {}).get("currentImageURL")
                        or ""
                    )
                    if not img:
                        continue
                    out.append(
                        EarthEntity(
                            id=f"cam:ca:{district}:{cctv.get('index') or len(out)}",
                            layer="cameras",
                            name=str(loc.get("locationName") or f"Caltrans D{district}").strip(),
                            lat=float(loc["latitude"]),
                            lon=float(loc["longitude"]),
                            alt_m=15.0,
                            source=f"Caltrans D{district}",
                            timestamp=now,
                            meta={
                                "route": str(loc.get("route") or ""),
                                "image_url": img,
                                "refresh_s": 10,
                            },
                        )
                    )
                except Exception:  # skip malformed camera record
                    continue

    # 5. Washington State WSDOT (uses existing wsdot_access_code)
    if _in_box(lat, lon, 45.5, 49.1, -124.8, -116.9):
        wkey = earth_secret("wsdot_access_code", "ARELIS_WSDOT_KEY")
        if wkey:
            url = f"https://www.wsdot.wa.gov/Traffic/api/HighwayCameras/HighwayCamerasREST.svc/GetCamerasAsJson?AccessCode={wkey}"
            data, st = cache.get_json(
                "wsdot_cameras",
                url,
                cache_key="wsdot:cams",
                ttl_s=6 * 3600.0,
                allow_network=allow_network,
            )
            if st in {"live", "cache", "304"}:
                best_status = st
            if isinstance(data, list):
                for cam in data:
                    try:
                        loc = cam.get("CameraLocation") or {}
                        img = str(cam.get("ImageURL") or "")
                        if not img:
                            continue
                        out.append(
                            EarthEntity(
                                id=f"cam:wa:{cam.get('CameraID') or len(out)}",
                                layer="cameras",
                                name=str(cam.get("Title") or "WSDOT Cam").strip(),
                                lat=float(loc["Latitude"]),
                                lon=float(loc["Longitude"]),
                                alt_m=15.0,
                                source="WSDOT",
                                timestamp=now,
                                meta={
                                    "road": str(loc.get("RoadName") or ""),
                                    "image_url": img,
                                    "refresh_s": 15,
                                },
                            )
                        )
                    except Exception:  # skip malformed camera record
                        continue

    # 6. Finland Digitraffic WeatherCam (no key, live road cams across Finland)
    if _in_box(lat, lon, 59.5, 70.5, 19.0, 32.0):
        data, st = cache.get_json(
            "fi_cameras",
            "https://tie.digitraffic.fi/api/weathercam/v1/stations",
            ttl_s=6 * 3600.0,
            allow_network=allow_network,
        )
        if st in {"live", "cache", "304"}:
            best_status = st
        if isinstance(data, dict):
            for feat in data.get("features") or []:
                try:
                    coords = (feat.get("geometry") or {}).get("coordinates") or []
                    props = feat.get("properties") or {}
                    sid = str(props.get("id") or "")
                    if len(coords) < 2 or not sid:
                        continue
                    img = f"https://weathercam.digitraffic.fi/{sid}01.jpg"
                    out.append(
                        EarthEntity(
                            id=f"cam:fi:{sid}",
                            layer="cameras",
                            name=str(props.get("name") or f"Finland Cam {sid}").replace("_", " "),
                            lat=float(coords[1]),
                            lon=float(coords[0]),
                            alt_m=15.0,
                            source="Finland Digitraffic",
                            timestamp=now,
                            meta={"area": "Finland", "image_url": img, "refresh_s": 30},
                        )
                    )
                except Exception:  # skip malformed camera record
                    continue

    # 7. Region-gated US & Canada 511 / CARS networks (only matching state/province!)
    for host, label, box, needs_key in _CARS_REGIONS:
        if not _in_box(lat, lon, *box):
            continue
        ckey = earth_cars_key(host)
        if needs_key and not ckey:
            continue
        url = f"https://{host}/api/v2/get/cameras?format=json" + (f"&key={ckey}" if ckey else "")
        data, st = cache.get_json(
            "cars_cameras",
            url,
            cache_key=f"cars:{host}",
            ttl_s=6 * 3600.0,
            allow_network=allow_network,
        )
        if st in {"live", "cache", "304"}:
            best_status = st
        if isinstance(data, list):
            for cam in data:
                try:
                    cla = float(cam["Latitude"])
                    clo = float(cam["Longitude"])
                    img = _extract_cars_image(cam)
                    if not img:
                        continue
                    out.append(
                        EarthEntity(
                            id=f"cam:{host}:{cam.get('Id') or len(out)}",
                            layer="cameras",
                            name=str(
                                cam.get("Location") or cam.get("RoadwayName") or label
                            ).strip(),
                            lat=cla,
                            lon=clo,
                            alt_m=15.0,
                            source=label,
                            timestamp=now,
                            meta={
                                "road": str(cam.get("RoadwayName") or ""),
                                "image_url": img,
                                "refresh_s": 15,
                            },
                        )
                    )
                except Exception:  # skip malformed camera record
                    continue

    if out:
        out.sort(key=lambda e: _haversine_km(lat, lon, e.lat, e.lon))
        out = out[:80]
    return out, best_status
