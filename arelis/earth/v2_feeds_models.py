"""Data models, layer definitions, provider budgets, and built-in gazetteer for Earth Zone V2."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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
