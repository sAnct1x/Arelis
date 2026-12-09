"""Earth Zone V2: disk-cached multi-zoom slippy tile manager & regional patch compositor.

Streams standard XYZ tiles (Satellite, Dark Tactical, Streets) in background threads,
caches every tile permanently on disk, and stitches a 5x5 regional high-res patch
for zero-distortion Web-Mercator projection inside the Qt Quick 3D Earth shader.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageOps

TILE_STYLES: dict[str, dict[str, str]] = {
    "satellite": {
        "label": "Satellite",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "credit": "Esri World Imagery",
    },
    "dark": {
        "label": "Dark Tactical",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        "credit": "Esri Dark Tactical",
    },
    "streets": {
        "label": "Streets",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        "credit": "Esri World Street Map",
    },
}

MAX_MERC_LAT = 85.05112878


def default_tiles_dir() -> Path:
    from arelis.paths import user_data_dir

    p = user_data_dir() / "reality" / "tiles"
    p.mkdir(parents=True, exist_ok=True)
    return p


def lat_to_merc_y(lat_deg: float) -> float:
    """Convert latitude [-85.05, +85.05] to normalized Web-Mercator Y in [0, 1] (0 = North)."""
    lat = max(-MAX_MERC_LAT, min(MAX_MERC_LAT, float(lat_deg)))
    rad = math.radians(lat)
    return (1.0 - math.log(math.tan(rad) + 1.0 / math.cos(rad)) / math.pi) * 0.5


def lon_to_merc_x(lon_deg: float) -> float:
    """Convert longitude [-180, +180] to normalized Web-Mercator X in [0, 1]."""
    return (float(lon_deg) + 180.0) / 360.0


def altitude_to_zoom(alt_km: float, style: str) -> int:
    """Choose a crisp Web-Mercator zoom level for the current camera altitude."""
    if alt_km > 4500.0:
        return 0 if style == "satellite" else 3
    if alt_km > 2200.0:
        return 4
    if alt_km > 1100.0:
        return 5
    if alt_km > 550.0:
        return 6
    if alt_km > 260.0:
        return 7
    if alt_km > 120.0:
        return 8
    if alt_km > 55.0:
        return 9
    if alt_km > 25.0:
        return 10
    if alt_km > 12.0:
        return 11
    if alt_km > 6.0:
        return 12
    if alt_km > 3.0:
        return 13
    if alt_km > 1.5:
        return 14
    if alt_km > 0.75:
        return 15
    if alt_km > 0.42:
        return 16
    return 17


@dataclass(frozen=True)
class TilePatch:
    style: str
    zoom: int
    x_min: float  # normalized mercator x [0..1]
    x_max: float
    y_min: float  # normalized mercator y [0..1] (north)
    y_max: float  # (south)
    path: Path
    version: int
    cached_tiles: int
    fetched_tiles: int
    is_backdrop: bool = False


class EarthTileManager:
    """Disk-cached async XYZ tile fetcher & 5x5 regional patch stitcher."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        allow_network: bool = True,
        on_patch_ready: Callable[[TilePatch], None] | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else default_tiles_dir()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.allow_network = allow_network
        self._on_patch_ready = on_patch_ready
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="earth-v2-tiles")
        self._tile_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="earth-v2-http")
        self._lock = threading.Lock()
        self._latest_key: tuple[str, int, int, int] | None = None
        self._inflight_key: tuple[str, int, int, int] | None = None
        self._latest_bg_key: tuple[str, int, int, int] | None = None
        self._inflight_bg_key: tuple[str, int, int, int] | None = None
        self._version = 0
        self._closed = False
        self._client = httpx.Client(
            timeout=httpx.Timeout(8.0, connect=4.0),
            follow_redirects=True,
            headers={"User-Agent": "Arelis/0.3 (+https://github.com/arelis)"},
        )

    def close(self) -> None:
        self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._tile_pool.shutdown(wait=False, cancel_futures=True)
        try:
            self._client.close()
        except Exception:  # fail-soft on tile cache/network decode
            pass

    def request_patch(self, style: str, lat_deg: float, lon_deg: float, alt_km: float) -> bool:
        """Queue a regional 5x5 tile stitch if view moved to a new tile cell or zoom."""
        if self._closed:
            return False
        style_key = style if style in TILE_STYLES else "satellite"
        z = altitude_to_zoom(alt_km, style_key)
        if z <= 0:
            return False
        queued = False
        # Seamless two-ring LOD: wide backdrop ring (z-2) fills the whole 16:9 viewport cleanly
        if z >= 5:
            z_bg = max(3, z - 2)
            n_bg = 1 << z_bg
            cx_bg = math.floor(lon_to_merc_x(lon_deg) * n_bg) % n_bg
            cy_bg = max(0, min(n_bg - 1, math.floor(lat_to_merc_y(lat_deg) * n_bg)))
            bg_key = (style_key, z_bg, cx_bg, cy_bg)
            with self._lock:
                if bg_key != self._latest_bg_key and bg_key != self._inflight_bg_key:
                    self._inflight_bg_key = bg_key
                    self._pool.submit(self._build_patch, bg_key, True)
                    queued = True
        n = 1 << z
        cx = math.floor(lon_to_merc_x(lon_deg) * n) % n
        cy = max(0, min(n - 1, math.floor(lat_to_merc_y(lat_deg) * n)))
        key = (style_key, z, cx, cy)
        with self._lock:
            if key == self._latest_key or key == self._inflight_key:
                return queued
            self._inflight_key = key
        self._pool.submit(self._build_patch, key, False)
        return True

    def _tile_path(self, style: str, z: int, x: int, y: int) -> Path:
        folder = "dark_v2" if style == "dark" else ("streets_v2" if style == "streets" else style)
        return self.cache_dir / folder / str(z) / str(x) / f"{y}.img"

    @staticmethod
    def _style_transform(style: str, im: Image.Image) -> Image.Image:
        rgb = im.convert("RGB")
        if style != "dark":
            return rgb
        # Convert crisp street cartography into high-contrast dark tactical obsidian/cyan
        inv = ImageOps.invert(rgb)
        r, g, b = inv.split()
        r = r.point(lambda v: int(v * 0.72))
        g = g.point(lambda v: int(v * 0.86))
        b = b.point(lambda v: min(255, int(v * 1.04) + 10))
        return Image.merge("RGB", (r, g, b))

    def _fallback_from_parent(self, style: str, z: int, x: int, y: int) -> Image.Image | None:
        """Upscale a cached parent tile so a failed HTTP tile never leaves a black hole."""
        for dz in (1, 2, 3):
            pz = z - dz
            if pz < 2:
                break
            px, py = x >> dz, y >> dz
            p = self._tile_path(style, pz, px, py)
            if p.exists() and p.stat().st_size > 128:
                try:
                    with Image.open(p) as pim:
                        pim_rgb = self._style_transform(style, pim)
                        scale = 1 << dz
                        sub_w = pim_rgb.width / scale
                        sub_h = pim_rgb.height / scale
                        ox = (x - (px << dz)) * sub_w
                        oy = (y - (py << dz)) * sub_h
                        crop = pim_rgb.crop((ox, oy, ox + sub_w, oy + sub_h))
                        return crop.resize((256, 256), Image.Resampling.BILINEAR)
                except Exception:  # fail-soft on parent tile fallback decode
                    continue
        return None

    def _get_tile_image(
        self, style: str, z: int, x: int, y: int
    ) -> tuple[Image.Image | None, bool]:
        """Return (PIL Image, was_cache_hit)."""
        p = self._tile_path(style, z, x, y)
        if p.exists() and p.stat().st_size > 128:
            try:
                with Image.open(p) as im:
                    return self._style_transform(style, im), True
            except Exception:  # fail-soft on tile cache/network decode
                pass
        if not self.allow_network or self._closed:
            return self._fallback_from_parent(style, z, x, y), True
        url = TILE_STYLES[style]["url"].format(z=z, x=x, y=y)
        try:
            resp = self._client.get(url)
            if resp.status_code != 200 or len(resp.content) < 128:
                return self._fallback_from_parent(style, z, x, y), False
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(resp.content)
            tmp.replace(p)
            with Image.open(BytesIO(resp.content)) as im:
                return self._style_transform(style, im), False
        except Exception:  # fail-soft on tile cache/network decode
            return self._fallback_from_parent(style, z, x, y), False

    def _build_patch(self, key: tuple[str, int, int, int], is_backdrop: bool = False) -> None:
        style, z, cx, cy = key
        n = 1 << z
        # Widescreen 7x5 coverage (half_x=3, half_y=2) so 16:9 viewports stay filled edge-to-edge
        half_x = 3 if z >= 4 else min(2, n // 2)
        half_y = 2 if z >= 4 else min(2, n // 2)
        tx_start = cx - half_x
        tx_end = cx + half_x
        ty_start = max(0, cy - half_y)
        ty_end = min(n - 1, cy + half_y)

        # Avoid antimeridian wrap complications in shader UV by clamping x to [0, n-1]
        if tx_start < 0:
            tx_end = min(n - 1, tx_end - tx_start)
            tx_start = 0
        elif tx_end >= n:
            tx_start = max(0, tx_start - (tx_end - (n - 1)))
            tx_end = n - 1

        cols = tx_end - tx_start + 1
        rows = ty_end - ty_start + 1
        canvas = Image.new("RGB", (cols * 256, rows * 256), (12, 18, 28))

        coords = [
            (row_idx, col_idx, tx, ty)
            for row_idx, ty in enumerate(range(ty_start, ty_end + 1))
            for col_idx, tx in enumerate(range(tx_start, tx_end + 1))
        ]
        futs = [
            (row_idx, col_idx, self._tile_pool.submit(self._get_tile_image, style, z, tx, ty))
            for row_idx, col_idx, tx, ty in coords
        ]

        cached = 0
        fetched = 0
        got_any = False
        for row_idx, col_idx, fut in futs:
            if self._closed:
                return
            try:
                im, was_hit = fut.result(timeout=10.0)
            except Exception:  # fail-soft on parallel tile future
                im, was_hit = None, False
            if im is not None:
                if im.size != (256, 256):
                    im = im.resize((256, 256), Image.Resampling.BILINEAR)
                canvas.paste(im, (col_idx * 256, row_idx * 256))
                got_any = True
                if was_hit:
                    cached += 1
                else:
                    fetched += 1

        if not got_any or self._closed:
            with self._lock:
                if is_backdrop and self._inflight_bg_key == key:
                    self._inflight_bg_key = None
                elif (not is_backdrop) and self._inflight_key == key:
                    self._inflight_key = None
            return

        with self._lock:
            self._version += 1
            ver = self._version
        # Alternate filenames so QtQuick3D Texture always reloads cleanly
        prefix = "_bg_patch" if is_backdrop else "_patch"
        out_path = self.cache_dir / f"{prefix}_{ver % 4}.png"
        tmp_path = out_path.with_suffix(".tmp.png")
        canvas.save(tmp_path, format="PNG", compress_level=1)
        tmp_path.replace(out_path)

        patch = TilePatch(
            style=style,
            zoom=z,
            x_min=tx_start / float(n),
            x_max=(tx_end + 1) / float(n),
            y_min=ty_start / float(n),
            y_max=(ty_end + 1) / float(n),
            path=out_path,
            version=ver,
            cached_tiles=cached,
            fetched_tiles=fetched,
            is_backdrop=is_backdrop,
        )
        with self._lock:
            if is_backdrop:
                self._latest_bg_key = key
                if self._inflight_bg_key == key:
                    self._inflight_bg_key = None
            else:
                self._latest_key = key
                if self._inflight_key == key:
                    self._inflight_key = None
        if self._on_patch_ready is not None:
            try:
                self._on_patch_ready(patch)
            except Exception:  # fail-soft on tile cache/network decode
                pass
