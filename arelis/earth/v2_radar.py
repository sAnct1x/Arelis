"""Milestone 1: RainViewer live global precipitation radar overlay (zero API key).

Fetches the latest worldwide precipitation radar timestamp from RainViewer's open API
(cached 5 min), stitches a 4x4 regional/global RGBA radar patch in background threads,
and delivers exact Web-Mercator bounds to earth_globe.frag for smooth storm rendering.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

from arelis.earth.v2_feeds import EarthHttpCache
from arelis.earth.v2_tiles import default_tiles_dir, lat_to_merc_y, lon_to_merc_x

RAINVIEWER_INDEX = "https://api.rainviewer.com/public/weather-maps.json"


@dataclass(frozen=True)
class RadarPatch:
    zoom: int
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    path: Path
    version: int
    frame_unix: int


class EarthRadarManager:
    """Streams & stitches live RainViewer worldwide precipitation radar RGBA patches."""

    def __init__(
        self,
        cache: EarthHttpCache,
        tiles_dir: Path | None = None,
        *,
        allow_network: bool = True,
        on_patch_ready: Callable[[RadarPatch], None] | None = None,
    ) -> None:
        self.cache = cache
        self.tiles_dir = (
            Path(tiles_dir) if tiles_dir is not None else default_tiles_dir()
        ) / "radar"
        self.tiles_dir.mkdir(parents=True, exist_ok=True)
        self.allow_network = allow_network
        self._on_patch_ready = on_patch_ready
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="earth-v2-radar")
        self._lock = threading.Lock()
        self._latest_key: tuple[int, int, int, int] | None = None
        self._inflight_key: tuple[int, int, int, int] | None = None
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
        try:
            self._client.close()
        except Exception:  # fail-soft on radar tile fetch or decode
            pass

    def request_radar(self, lat_deg: float, lon_deg: float, alt_km: float) -> bool:
        if self._closed or not self.allow_network:
            return False
        # RainViewer radar tiles are crisp at z=2 (global) up to z=6 (regional)
        if alt_km > 4000.0:
            z = 2
        elif alt_km > 1200.0:
            z = 3
        elif alt_km > 350.0:
            z = 4
        else:
            z = 5
        n = 1 << z
        cx = math.floor(lon_to_merc_x(lon_deg) * n) % n
        cy = max(0, min(n - 1, math.floor(lat_to_merc_y(lat_deg) * n)))
        bucket = int(time.time() // 300)  # refresh every 5 min
        key = (z, cx, cy, bucket)
        with self._lock:
            if key == self._latest_key or key == self._inflight_key:
                return False
            self._inflight_key = key
        self._pool.submit(self._build_radar, key)
        return True

    def _build_radar(self, key: tuple[int, int, int, int]) -> None:
        z, cx, cy, _ = key
        try:
            meta, _ = self.cache.get_json(
                "rainviewer",
                RAINVIEWER_INDEX,
                ttl_s=300.0,
                allow_network=self.allow_network,
            )
            if not isinstance(meta, dict):
                return
            host = str(meta.get("host") or "https://tilecache.rainviewer.com").rstrip("/")
            past = (meta.get("radar") or {}).get("past") or []
            if not past:
                return
            latest = past[-1]
            frame_path = str(latest.get("path") or "")
            frame_unix = int(latest.get("time") or time.time())
            if not frame_path:
                return

            n = 1 << z
            if z == 2:
                tx_start, tx_end = 0, n - 1
                ty_start, ty_end = 0, n - 1
            else:
                half = 1
                tx_start = max(0, cx - half)
                tx_end = min(n - 1, cx + half)
                ty_start = max(0, cy - half)
                ty_end = min(n - 1, cy + half)

            cols = tx_end - tx_start + 1
            rows = ty_end - ty_start + 1
            canvas = Image.new("RGBA", (cols * 256, rows * 256), (0, 0, 0, 0))
            got_any = False

            for r_i, ty in enumerate(range(ty_start, ty_end + 1)):
                for c_i, tx in enumerate(range(tx_start, tx_end + 1)):
                    if self._closed:
                        return
                    # Color scheme 2 (Universal Blue/Cyan/Amber), smooth=1, snow=1
                    url = f"{host}{frame_path}/256/{z}/{tx}/{ty}/2/1_1.png"
                    try:
                        resp = self._client.get(url)
                        if resp.status_code == 200 and len(resp.content) > 64:
                            with Image.open(BytesIO(resp.content)) as im:
                                canvas.paste(im.convert("RGBA"), (c_i * 256, r_i * 256))
                                got_any = True
                    except Exception:  # fail-soft on radar tile fetch or decode
                        continue

            if not got_any or self._closed:
                return

            with self._lock:
                self._version += 1
                ver = self._version
            out_path = self.tiles_dir / f"_radar_{ver % 4}.png"
            tmp_path = out_path.with_suffix(".tmp.png")
            canvas.save(tmp_path, format="PNG", compress_level=1)
            tmp_path.replace(out_path)

            patch = RadarPatch(
                zoom=z,
                x_min=tx_start / float(n),
                x_max=(tx_end + 1) / float(n),
                y_min=ty_start / float(n),
                y_max=(ty_end + 1) / float(n),
                path=out_path,
                version=ver,
                frame_unix=frame_unix,
            )
            with self._lock:
                self._latest_key = key
            if self._on_patch_ready is not None:
                self._on_patch_ready(patch)
        finally:
            with self._lock:
                if self._inflight_key == key:
                    self._inflight_key = None
