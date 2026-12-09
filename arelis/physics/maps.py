"""Public NASA / USGS albedo maps for approach/orbit. No invented crater noise.

A planet 'model' here is an IAU sphere with a cited equirectangular mosaic.
Landing-scale height is out of scope. A file that is not a real image is treated
as missing so a bad Photojournal HTML page cannot masquerade as Mars.
"""

from __future__ import annotations

import math
import stat
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import numpy as np
from PIL import Image

from arelis.paths import models_dir

_NASA3D = "https://raw.githubusercontent.com/nasa/NASA-3D-Resources/master/Images%20and%20Textures"
_MAX_EDGE = 2048
_EARTH_HI_EDGE = 8192
_MIN_W, _MIN_H = 256, 128
EARTH_HI_FILE = "earth_8192.jpg"
EARTH_HI_SOURCE = "NASA Visible Earth Blue Marble (land_shallow_topo_8192)"
EARTH_HI_KM = 5.0
EARTH_HI_URL = (
    "https://eoimages.gsfc.nasa.gov/images/imagerecords/57000/57752/land_shallow_topo_8192.tif"
)


def _n3d(folder: str) -> str:
    """NASA 3D Resources texture JPEG. Public domain US government work."""
    name = f"{folder}.jpg"
    return f"{_NASA3D}/{quote(folder)}/{quote(name)}"


# name: (filename, source, approx km/pixel at equator, url)
MAPS: dict[str, tuple[str, str, float, str]] = {
    "Earth": (
        "earth.jpg",
        "NASA Visible Earth Blue Marble (land_shallow_topo_2048)",
        20.0,
        "https://eoimages.gsfc.nasa.gov/images/imagerecords/57000/57752/land_shallow_topo_2048.jpg",
    ),
    "Moon": (
        "moon.jpg",
        "NASA SVS LRO color mosaic ~1k",
        11.0,
        "https://svs.gsfc.nasa.gov/vis/a000000/a004700/a004720/lroc_color_poles_1k.jpg",
    ),
    "Mercury": (
        "mercury.jpg",
        "NASA SVS MESSENGER MDIS global mosaic (enhanced color)",
        12.0,
        "https://svs.gsfc.nasa.gov/vis/a010000/a011100/a011197/Image1_rawpng.png",
    ),
    "Venus": (
        "venus.jpg",
        "NASA 3D Resources / Magellan radar, not optical",
        26.0,
        _n3d("Venus"),
    ),
    "Mars": (
        "mars.jpg",
        "NASA 3D Resources Viking mosaic processed at USGS",
        15.0,
        _n3d("Mars"),
    ),
    "Jupiter": (
        "jupiter.jpg",
        "NASA SVS Hubble WFC3 global map 2015 (cloud tops)",
        430.0,
        "https://svs.gsfc.nasa.gov/vis/a010000/a012000/a012021/"
        "Hubble_Jupiter_color_global_map_2015a_print.jpg",
    ),
    "Neptune": (
        "neptune.jpg",
        "NASA 3D Resources Voyager ISS cloud-top map",
        80.0,
        f"{_NASA3D}/{quote('Neptune')}/{quote('Neptune.tif')}",
    ),
    "Saturn": (
        "saturn.jpg",
        "NASA 3D Resources JPL planetary map (compiled cloud tops)",
        510.0,
        _n3d("Saturn"),
    ),
    "Uranus": (
        "uranus.jpg",
        "Voyager true-color: pale methane cyan, faint belts, not a mosaic",
        220.0,
        "",
    ),
    "Ceres": (
        "ceres.jpg",
        "Tholen C-type + p_v=0.09, large-scale albedo only (no Dawn mosaic)",
        0.9,
        "",
    ),
    "Vesta": (
        "vesta.jpg",
        "Tholen V-type + p_v=0.38, large-scale albedo only (no Dawn mosaic)",
        0.5,
        "",
    ),
    "Pallas": (
        "pallas.jpg",
        "Tholen B-type + p_v=0.16, large-scale albedo only",
        0.5,
        "",
    ),
    "Hygiea": (
        "hygiea.jpg",
        "Tholen C-type + p_v=0.07, large-scale albedo only",
        0.4,
        "",
    ),
    "Io": (
        "io.jpg",
        "NASA 3D Resources USGS/Voyager mosaic (polar gaps)",
        8.0,
        _n3d("Jupiter - Io (A)"),
    ),
    "Europa": (
        "europa.jpg",
        "NASA 3D Resources USGS/Voyager mosaic",
        7.0,
        _n3d("Jupiter - Europa"),
    ),
    "Ganymede": (
        "ganymede.jpg",
        "NASA 3D Resources USGS/Voyager mosaic",
        11.0,
        _n3d("Jupiter - Ganymede"),
    ),
    "Callisto": (
        "callisto.jpg",
        "NASA 3D Resources USGS/Voyager mosaic",
        10.0,
        _n3d("Jupiter - Callisto"),
    ),
    "Phobos": (
        "phobos.jpg",
        "NASA 3D Resources Phobos map",
        0.05,
        _n3d("Mars - Phobos"),
    ),
    "Deimos": (
        "deimos.jpg",
        "NASA 3D Resources Deimos map",
        0.03,
        _n3d("Mars - Deimos"),
    ),
    "Titan": (
        "titan.jpg",
        "NASA 3D Resources Titan (IR/radar composite, not optical)",
        22.0,
        _n3d("Saturn - Titan"),
    ),
    "Enceladus": (
        "enceladus.jpg",
        "NASA 3D Resources Cassini mosaic",
        1.1,
        _n3d("Saturn - Enceladus"),
    ),
    "Mimas": (
        "mimas.jpg",
        "NASA 3D Resources Cassini mosaic",
        0.9,
        _n3d("Saturn - Mimas"),
    ),
    "Tethys": (
        "tethys.jpg",
        "NASA 3D Resources Cassini mosaic",
        2.3,
        _n3d("Saturn - Tethys"),
    ),
    "Dione": (
        "dione.jpg",
        "NASA 3D Resources Cassini mosaic",
        2.5,
        _n3d("Saturn - Dione"),
    ),
    "Rhea": (
        "rhea.jpg",
        "NASA 3D Resources Cassini mosaic",
        3.3,
        _n3d("Saturn - Rhea"),
    ),
    "Iapetus": (
        "iapetus.jpg",
        "NASA 3D Resources Cassini mosaic",
        3.2,
        _n3d("Saturn - Iapetus"),
    ),
    "Triton": (
        "triton.jpg",
        "NASA 3D Resources Voyager mosaic",
        12.0,
        _n3d("Neptune - Triton"),
    ),
    "Miranda": (
        "miranda.jpg",
        "NASA 3D Resources Voyager mosaic",
        2.1,
        _n3d("Uranus - Miranda"),
    ),
    "Ariel": (
        "ariel.jpg",
        "NASA 3D Resources Voyager mosaic",
        5.0,
        _n3d("Uranus - Ariel"),
    ),
    "Umbriel": (
        "umbriel.jpg",
        "NASA 3D Resources Voyager mosaic",
        5.1,
        _n3d("Uranus - Umbriel"),
    ),
    "Titania": (
        "titania.jpg",
        "NASA 3D Resources Voyager mosaic",
        6.9,
        _n3d("Uranus - Titania"),
    ),
    "Oberon": (
        "oberon.jpg",
        "NASA 3D Resources Voyager mosaic",
        6.6,
        _n3d("Uranus - Oberon"),
    ),
}


@dataclass(frozen=True)
class MapInfo:
    body: str
    path: Path | None
    source: str
    km_per_px: float | None


def maps_dir() -> Path:
    return models_dir() / "astro" / "maps"


def write_surface_map(
    dest: Path,
    *,
    rgb: tuple[int, int, int],
    albedo: float,
    seed: int,
    belts: bool = False,
) -> None:
    """Large-scale albedo only. Not craters, not a spacecraft mosaic."""
    width, height = 1024, 512
    yy, xx = np.mgrid[0:height, 0:width]
    lon = xx / max(width, 1) * (2.0 * math.pi)
    lat = (0.5 - yy / max(height - 1, 1)) * math.pi
    if belts:
        # Ice giant, Voyager-level: faint zonal belts + polar haze. Longitude
        # sines pinch into a clover at the pole, and Uranus is seen pole-on.
        field = np.ones((height, width), dtype=np.float32)
        field += 0.035 * np.cos(lat * 4.0)
        field += 0.022 * np.sin(lat * 8.0 + seed * 0.1)
        pole = np.clip((np.abs(lat) - 0.72) / 0.85, 0.0, 1.0)
        field += 0.055 * pole * pole
        color = np.clip(np.array(rgb, dtype=np.float32) * field[..., None], 0, 255).astype(np.uint8)
    else:
        field = np.zeros((height, width), dtype=np.float32)
        for freq, amp, phase in (
            (2.0, 0.28, seed * 0.17),
            (5.0, 0.16, seed * 0.31),
            (9.0, 0.08, seed * 0.47),
        ):
            field += amp * np.sin(freq * lon + phase) * np.cos((freq * 0.45) * lat + phase)
        field = 0.62 + 0.38 * np.tanh(field)
        scale = max(float(albedo), 0.04) / 0.18
        color = np.clip(np.array(rgb, dtype=np.float32) * field[..., None] * scale, 0, 255).astype(
            np.uint8
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(color, mode="RGB").save(dest, "JPEG", quality=86)


_SURFACES: dict[str, tuple[tuple[int, int, int], float, int, bool]] = {
    "Uranus": ((168, 214, 220), 0.51, 7, True),
    "Ceres": ((150, 145, 138), 0.090, 1, False),
    "Vesta": ((196, 168, 132), 0.38, 4, False),
    "Pallas": ((164, 156, 142), 0.16, 2, False),
    "Hygiea": ((142, 138, 132), 0.072, 10, False),
}


def _belt_wrap_is_stale(path: Path) -> bool:
    """True if a belts map still has longitude sines pinched at the pole."""
    decoded = load_rgb(path)
    if decoded is None:
        return True
    width, height, buf = decoded
    arr = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 3)
    brightness = arr[0].astype(np.float32).mean(axis=1)
    return float(np.std(brightness)) > 6.0


def write_generated_maps() -> list[str]:
    saved: list[str] = []
    for body, (rgb, albedo, seed, belts) in _SURFACES.items():
        dest = map_path(body)
        if map_ready(dest) and not (belts and _belt_wrap_is_stale(dest)):
            continue
        write_surface_map(dest, rgb=rgb, albedo=albedo, seed=seed, belts=belts)
        saved.append(body)
    return saved


def map_path(body: str) -> Path:
    meta = MAPS.get(body)
    name = meta[0] if meta else f"{body.lower()}.jpg"
    return maps_dir() / name


def load_rgb(path: Path) -> tuple[int, int, bytes] | None:
    """RGB bytes for a decoded mosaic. None if the file is HTML, truncated, or tiny."""
    try:
        with Image.open(path) as image:
            image.load()
            rgb = fit_equirect(image.convert("RGB"))
            width, height = rgb.size
            if width < _MIN_W or height < _MIN_H:
                return None
            return width, height, rgb.tobytes()
    except (OSError, ValueError, SyntaxError):
        return None


def fit_equirect(rgb: Image.Image) -> Image.Image:
    """Center a non-wrap photo on a 2:1 canvas. Do not stretch a hemisphere around the globe."""
    width, height = rgb.size
    if width < 2 or height < 1:
        return rgb
    aspect = width / height
    if 1.8 <= aspect <= 2.2:
        return rgb
    dest_w = max(width, height * 2)
    dest_w = min(dest_w, _MAX_EDGE)
    dest_h = max(1, dest_w // 2)
    canvas = Image.new("RGB", (dest_w, dest_h), (6, 6, 7))
    scale = min(dest_w / width, dest_h / height)
    nw = max(1, round(width * scale))
    nh = max(1, round(height * scale))
    fitted = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas.paste(fitted, ((dest_w - nw) // 2, (dest_h - nh) // 2))
    return canvas


_READY: dict[tuple[str, int, int], bool] = {}


def forget_ready() -> None:
    """Drop validation verdicts after a fetch rewrites the cache directory."""
    _READY.clear()


def map_ready(path: Path) -> bool:
    """True if the file decodes as a wrap map.

    The decode verdict is kept per (path, mtime, size): describe() runs per body
    per frame, and a full mosaic decode there costs more than the whole frame.
    A rewritten file gets a new key, so a bad download still re-validates.
    """
    try:
        info = path.stat()
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if info.st_size < 1000:
        return False
    key = (str(path), info.st_mtime_ns, info.st_size)
    hit = _READY.get(key)
    if hit is None:
        hit = load_rgb(path) is not None
        if len(_READY) > 512:
            _READY.clear()
        _READY[key] = hit
    return hit


def describe(body: str) -> MapInfo:
    if body == "Earth":
        hi = maps_dir() / EARTH_HI_FILE
        if map_ready(hi):
            return MapInfo(body, hi, EARTH_HI_SOURCE, EARTH_HI_KM)
    meta = MAPS.get(body)
    path = map_path(body)
    exists = map_ready(path)
    if meta is None:
        return MapInfo(body, path if exists else None, "no public map catalogued", None)
    _fn, source, gsd, _url = meta
    if not exists:
        return MapInfo(body, None, source, gsd)
    return MapInfo(body, path, source, gsd)


def missing_maps() -> list[str]:
    return [name for name in MAPS if not map_ready(map_path(name))]


def _store_image(dest: Path, content: bytes, *, max_edge: int | None = None) -> str | None:
    """Write a JPEG mosaic. Returns an error string, or None on success."""
    edge = _MAX_EDGE if max_edge is None else max(int(max_edge), _MIN_W)
    if len(content) < 1000:
        return "too small"
    if content.lstrip()[:1] in (b"<", b"{") or content[:5] == b"<?xml":
        return "not an image"
    try:
        with Image.open(BytesIO(content)) as image:
            image.load()
            rgb = image.convert("RGB")
    except (OSError, ValueError, SyntaxError) as exc:
        return str(exc)
    rgb = fit_equirect(rgb)
    width, height = rgb.size
    if width < _MIN_W or height < _MIN_H:
        return f"{width}x{height} too small for a wrap map"
    if width > edge:
        height = max(1, round(height * edge / width))
        rgb = rgb.resize((edge, height), Image.Resampling.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    rgb.save(dest, "JPEG", quality=88)
    return None


def download_maps() -> tuple[list[str], list[str]]:
    """Fetch missing NASA/USGS mosaics and write cited taxonomy surfaces."""
    maps_dir().mkdir(parents=True, exist_ok=True)
    saved = write_generated_maps()
    errors: list[str] = []
    todo = [
        (body, meta[3])
        for body, meta in MAPS.items()
        if meta[3].startswith("http") and not map_ready(map_path(body))
    ]
    hi_dest = maps_dir() / EARTH_HI_FILE
    want_hi = not map_ready(hi_dest)
    if not todo and not want_hi:
        return saved, errors
    import httpx

    from arelis.guard.watch import EgressMutedError
    from arelis.tools.catalog import SITE_PAUSED

    headers = {"User-Agent": "Arelis/research (NASA public-domain albedo; personal lab)"}
    with httpx.Client(timeout=120.0, follow_redirects=True, headers=headers) as client:
        for body, url in todo:
            dest = map_path(body)
            try:
                response = client.get(url)
                if response.status_code >= 400:
                    alt = _n3d("Neptune") if body == "Neptune" and url != _n3d("Neptune") else ""
                    if alt:
                        response = client.get(alt)
                    if response.status_code >= 400:
                        errors.append(f"{body}: HTTP {response.status_code}")
                        continue
                err = _store_image(dest, response.content)
                if err and body == "Neptune" and url != _n3d("Neptune"):
                    response = client.get(_n3d("Neptune"))
                    if response.status_code < 400:
                        err = _store_image(dest, response.content)
                if err:
                    errors.append(f"{body}: {err}")
                    continue
                saved.append(body)
            except EgressMutedError:
                errors.append(SITE_PAUSED)
                break
            except httpx.HTTPError as exc:
                errors.append(f"{body}: {exc}")
        if want_hi and SITE_PAUSED not in errors:
            try:
                response = client.get(EARTH_HI_URL)
                if response.status_code >= 400:
                    errors.append(f"Earth-8192: HTTP {response.status_code}")
                else:
                    err = _store_image(hi_dest, response.content, max_edge=_EARTH_HI_EDGE)
                    if err:
                        errors.append(f"Earth-8192: {err}")
                    else:
                        saved.append("Earth-8192")
            except EgressMutedError:
                errors.append(SITE_PAUSED)
            except httpx.HTTPError as exc:
                errors.append(f"Earth-8192: {exc}")
    return saved, errors


# High-resolution Solar System Scope (CC-BY 4.0) & NASA extras for Reality v2 GPU shaders.
_SSS_BASE = "https://www.solarsystemscope.com/textures/download"
EXTRA_MAPS: dict[str, tuple[str, str]] = {
    "Sun": ("sun_2k.jpg", f"{_SSS_BASE}/2k_sun.jpg"),
    "Mercury": ("mercury_2k.jpg", f"{_SSS_BASE}/2k_mercury.jpg"),
    "Venus": ("venus_2k.jpg", f"{_SSS_BASE}/2k_venus_atmosphere.jpg"),
    "Earth": ("earth_day_2k.jpg", f"{_SSS_BASE}/2k_earth_daymap.jpg"),
    "Earth_night": ("earth_night_2k.jpg", f"{_SSS_BASE}/2k_earth_nightmap.jpg"),
    "Earth_clouds": ("earth_clouds_2k.jpg", f"{_SSS_BASE}/2k_earth_clouds.jpg"),
    "Moon": ("moon_2k.jpg", f"{_SSS_BASE}/2k_moon.jpg"),
    "Mars": ("mars_2k.jpg", f"{_SSS_BASE}/2k_mars.jpg"),
    "Jupiter": ("jupiter_2k.jpg", f"{_SSS_BASE}/2k_jupiter.jpg"),
    "Saturn": ("saturn_2k.jpg", f"{_SSS_BASE}/2k_saturn.jpg"),
    "Saturn_ring": ("saturn_ring_alpha.png", f"{_SSS_BASE}/2k_saturn_ring_alpha.png"),
    "Uranus": ("uranus_2k.jpg", f"{_SSS_BASE}/2k_uranus.jpg"),
    "Neptune": ("neptune_2k.jpg", f"{_SSS_BASE}/2k_neptune.jpg"),
    "Ceres": ("ceres_2k.jpg", f"{_SSS_BASE}/2k_ceres_fictional.jpg"),
    "Pluto": (
        "pluto_2k.jpg",
        "https://raw.githubusercontent.com/nasa/NASA-3D-Resources/master/Images%20and%20Textures/Pluto/Pluto.jpg",
    ),
    "MilkyWay": ("milky_way_2k.jpg", f"{_SSS_BASE}/2k_stars_milky_way.jpg"),
}


def extra_map_path(key: str) -> Path:
    meta = EXTRA_MAPS.get(key)
    filename = meta[0] if meta else f"{key.lower()}.jpg"
    return maps_dir() / filename


def ensure_fallback_texture(name: str) -> Path:
    """Create a clean procedural equirectangular texture on disk if real map is absent."""
    proc_dir = maps_dir() / "_procedural"
    proc_dir.mkdir(parents=True, exist_ok=True)
    ext = ".png" if name == "Saturn_ring" else ".jpg"
    out = proc_dir / f"{name.lower()}{ext}"
    if out.is_file() and out.stat().st_size > 1024:
        return out

    from arelis.physics.constants import BODY_VISUALS

    if name == "Saturn_ring":
        w, h = 512, 16
        arr = np.zeros((h, w, 4), dtype=np.uint8)
        u = np.linspace(0.0, 1.0, w)
        # C ring (0..0.28), B ring (0.28..0.68), Cassini gap (0.68..0.76), A ring (0.76..1.0)
        alpha = np.where(
            u < 0.26,
            0.22 + 0.12 * np.sin(u * 90.0),
            np.where(
                u < 0.68,
                0.78 + 0.14 * np.sin(u * 140.0),
                np.where(u < 0.76, 0.04, 0.62 + 0.12 * np.sin(u * 110.0)),
            ),
        )
        arr[:, :, 0] = np.clip(226 + 18 * np.sin(u * 75.0), 0, 255).astype(np.uint8)
        arr[:, :, 1] = np.clip(208 + 16 * np.sin(u * 75.0), 0, 255).astype(np.uint8)
        arr[:, :, 2] = np.clip(174 + 14 * np.sin(u * 75.0), 0, 255).astype(np.uint8)
        arr[:, :, 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        Image.fromarray(arr, mode="RGBA").save(out, "PNG")
        return out

    w, h = 512, 256
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    lat = (yy / h - 0.5) * math.pi
    lon = (xx / w) * 2.0 * math.pi

    if name == "MilkyWay":
        # Deep dark cosmos with subtle angled galactic dust glow
        band = np.exp(-(((lat - 0.35 * np.sin(lon - 1.2)) / 0.22) ** 2))
        grain = 0.5 + 0.5 * np.sin(lon * 7.0 + lat * 5.0) * np.cos(lon * 13.0 - lat * 9.0)
        r = np.clip(4 + 26 * band * (0.6 + 0.4 * grain), 0, 255)
        g = np.clip(5 + 28 * band * (0.6 + 0.4 * grain), 0, 255)
        b = np.clip(12 + 46 * band * (0.6 + 0.4 * grain), 0, 255)
        rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
        Image.fromarray(rgb, mode="RGB").save(out, "JPEG", quality=86)
        return out

    if name == "Earth_night":
        rgb = np.zeros((h, w, 3), dtype=np.uint8)
        Image.fromarray(rgb, mode="RGB").save(out, "JPEG", quality=80)
        return out

    if name == "Earth_clouds":
        wave = 0.5 + 0.5 * np.sin(lon * 4.0 + np.cos(lat * 6.0)) * np.cos(lat * 5.0 + lon * 2.0)
        c = np.clip((wave - 0.45) * 320.0, 0, 190).astype(np.uint8)
        rgb = np.stack([c, c, c], axis=-1)
        Image.fromarray(rgb, mode="RGB").save(out, "JPEG", quality=80)
        return out

    vis = BODY_VISUALS.get(name, {})
    hex_col = str(vis.get("color") or "#9ca3af").lstrip("#")
    base_r = int(hex_col[0:2], 16)
    base_g = int(hex_col[2:4], 16)
    base_b = int(hex_col[4:6], 16)

    if name in {"Jupiter", "Saturn", "Uranus", "Neptune"}:
        bands = (
            0.88 + 0.14 * np.sin(lat * 18.0) + 0.06 * np.sin(lat * 37.0 + 0.4 * np.sin(lon * 3.0))
        )
    elif name == "Sun":
        bands = 0.90 + 0.12 * np.sin(lon * 14.0) * np.cos(lat * 14.0)
    else:
        bands = (
            0.86
            + 0.12 * np.sin(lon * 5.0 + lat * 3.0) * np.cos(lon * 9.0 - lat * 7.0)
            + 0.06 * np.cos(lat * 11.0)
        )
    r = np.clip(base_r * bands, 0, 255)
    g = np.clip(base_g * bands, 0, 255)
    b = np.clip(base_b * bands, 0, 255)
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    Image.fromarray(rgb, mode="RGB").save(out, "JPEG", quality=86)
    return out


def best_texture_path(name: str) -> Path:
    """Return highest-res local texture path for ``name``, falling back cleanly."""
    ep = extra_map_path(name)
    if ep.is_file() and ep.stat().st_size > 2048:
        return ep
    mp = map_path(name)
    if mp.is_file() and mp.stat().st_size > 2048:
        return mp
    return ensure_fallback_texture(name)


def download_all_maps_parallel(
    on_progress=None,
    *,
    max_workers: int = 4,
) -> tuple[list[str], list[str]]:
    """Fetch missing high-res Reality v2 textures in parallel with atomic writes."""
    import os
    from concurrent.futures import ThreadPoolExecutor, as_completed

    import httpx

    maps_dir().mkdir(parents=True, exist_ok=True)
    todo = [
        (key, url, extra_map_path(key))
        for key, (_fn, url) in EXTRA_MAPS.items()
        if url.startswith("http")
        and not (extra_map_path(key).is_file() and extra_map_path(key).stat().st_size > 2048)
    ]
    if not todo:
        return [], []

    saved: list[str] = []
    errors: list[str] = []
    headers = {"User-Agent": "Arelis/0.3.5 (Reality solar textures; personal lab)"}

    def _fetch_one(item: tuple[str, str, Path]) -> tuple[str, str | None]:
        key, url, dest = item
        part = dest.with_suffix(dest.suffix + ".part")
        try:
            with httpx.Client(timeout=45.0, follow_redirects=True, headers=headers) as client:
                resp = client.get(url)
                if resp.status_code >= 400:
                    return key, f"HTTP {resp.status_code}"
                content = resp.content
                if len(content) < 2048 or content.lstrip()[:1] in (b"<", b"{"):
                    return key, "invalid image payload"
                if dest.suffix.lower() == ".png":
                    with Image.open(BytesIO(content)) as im:
                        im.load()
                        im.convert("RGBA").save(part, "PNG")
                else:
                    with Image.open(BytesIO(content)) as im:
                        im.load()
                        rgb = im.convert("RGB")
                        if rgb.width > _MAX_EDGE:
                            nh = max(1, round(rgb.height * _MAX_EDGE / rgb.width))
                            rgb = rgb.resize((_MAX_EDGE, nh), Image.Resampling.LANCZOS)
                        rgb.save(part, "JPEG", quality=88)
                os.replace(part, dest)
                return key, None
        except Exception as exc:
            try:
                if part.exists():
                    part.unlink()
            except OSError:
                pass
            return key, str(exc)

    done_n = 0
    total_n = len(todo)
    with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as pool:
        futs = [pool.submit(_fetch_one, item) for item in todo]
        for fut in as_completed(futs):
            key, err = fut.result()
            done_n += 1
            if err is None:
                saved.append(key)
            else:
                errors.append(f"{key}: {err}")
            if callable(on_progress):
                on_progress(f"Textures ({done_n}/{total_n}): {key}")
    return saved, errors
