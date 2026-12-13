# Earth Zone

Earth Zone is the planetary view inside **Reality** — a single native Qt Quick 3D (Direct3D 11) window alongside the Solar System. Click Earth in the Solar System (or click **Enter Earth Zone** / call `earth action=enter`) to transition directly into Earth Zone in the same window.

Reality only runs on a source checkout (`world_stage_allowed`) with `pip install -e ".[astro]"` installed; it is not bundled in the Windows installer.

## Architecture (Native Qt Quick 3D)

The legacy CesiumJS/Chromium child process and offscreen `QOpenGLWidget` Solar lab have been retired. Both Solar System and Earth Zone now run natively on Qt Quick 3D (Direct3D 11):

- **High-precision globe geometry:** `EarthSphereGeometry` (`arelis/ui/reality_geom.py`) tessellates a `256×128` indexed UV sphere (`R = 500`), cutting chord sagitta 64× vs. Qt's default 32-segment `#Sphere` so street-level imagery and extruded 3D buildings sit flush against the surface.
- **Street-level zoom & auto-tilt:** Smooth logarithmic camera zoom from orbital altitude down to `0.35 km` AGL (Z17), with automatic perspective pitch tilt (up to `42°` below `2.5 km`) so 3D buildings read naturally as you descend.
- **Widescreen tile stitching (`v2_tiles.py`):** Parallel `7×5` tile stitching with disk/memory LRU caching and a `z - 2` background underlay so zoomed-in tiles fill the viewport edge-to-edge without black gaps. Three switchable basemaps:
  - **Satellite** — Esri World Imagery (`server.arcgisonline.com`)
  - **Dark** — Dark Tactical Esri Canvas
  - **Streets** — Esri World Street Map
- **Day/night lighting:** Custom QML shader blends day imagery with night-side lighting cleanly without washing out close-in satellite detail.
- **Extruded 3D buildings (`v2_buildings.py`):** OSM Buildings vector footprints (`data.osmbuildings.org`) extruded cleanly on the GPU and anchored below the local sphere chord so buildings never float.
- **Debounced async search (`v2_feeds.py`):** Type a city, landmark, or full street address in the Earth Telemetry search bar; Nominatim results run off the UI thread, deduplicate by `(name, region)`, preserve street names on numbered addresses, pre-warm destination tiles, and fly smoothly to `2.5 km` (street addresses) or `12 km` (places).
- **Watch egress allowance (`arelis/guard/watch.py`):** While Earth Zone is active, the outbound Watch limiter raises the per-host burst ceiling specifically for the pinned tile/radar/building CDNs (`server.arcgisonline.com`, `tilecache.rainviewer.com`, `data.osmbuildings.org`) so rapid panning and zooming never trips a false egress mute.

## Live Telemetry Layers

Every layer is opt-in or toggleable from the Earth Telemetry panel. What appears on the globe is strictly what public operators publish — sparse regions stay honestly sparse rather than simulated.

| Layer | Source | Notes |
|---|---|---|
| **ISS & Satellites** | CelesTrak GP + live SGP4 propagation | Track ISS or orbit shell; propagated locally every tick |
| **Earthquakes** | USGS GeoJSON (`all_day`) | Magnitude-scaled markers |
| **Wildfires & Events** | NASA EONET | Active natural events |
| **Live Flights & Military ADS-B** | `adsb.lol` (`/v2/lat/...` and `/v2/mil`) | Public transponders only |
| **Public Cameras** | Regional DOT / TfL / public traffic feeds (`v2_cameras.py`) | Official published stills only; no unsecured IP cameras |
| **Maritime Vessels** | AISStream / Digitraffic / BarentsWatch (`v2_maritime.py`) | Keyed feeds read from gitignored `data/secrets.yaml` |
| **Internet & RF Infra** | Global IXPs, submarine cables, SatNOGS (`v2_internet.py`, `v2_intel.py`) | Core infrastructure hubs & ground stations |
| **Clouds & Weather Radar** | RainViewer radar tiles (`tilecache.rainviewer.com`) | Toggleable overlay |
| **Watch Zones & DVR** | `v2_intel.py`, `v2_dvr.py` | Custom geographic watch rings, timeline rewind/scrub (scrubbing from Live mode auto-enters the latest DVR session cleanly), and MP4 capture |

## Legal & Freshness Principles

- **Authorization is the line:** Public APIs, official operator JSON feeds, keyed feeds you configure in `data/secrets.yaml`, and sensors you personally own are in bounds. Unsecured camera aggregators, facial-recognition indexes, and VIN/license-plate dragnets are explicitly out of bounds.
- **Pinned egress:** Every external host Earth Zone can contact is pinned and enforced by `tests/test_egress.py`.
- **Freshness:** Pytest never hits the network. Live feeds cache locally and degrade gracefully on timeouts or rate limits without freezing the UI.

## Keyed Feeds (Optional)

Add any optional keys to your gitignored `data/secrets.yaml`:

| Key | Service |
|---|---|
| `earth.aisstream_key` | AISStream live maritime AIS |
| `earth.barentswatch_client_id` / `_secret` | BarentsWatch Nordic AIS |

## Files

| Path | Role |
|---|---|
| `arelis/assets/reality/earth/RealityEarthView.qml` | Native Qt Quick 3D Earth scene, camera controller, HUD, basemaps, and layers |
| `arelis/ui/reality_host.py` | `RealitySolarHost` and `RealityEarthHost` QQuickWidget hosts |
| `arelis/ui/reality_earth_bridge.py` | QML bridge for tiles, async search, live feeds, 3D buildings, watch zones, and DVR |
| `arelis/ui/reality_geom.py` | `EarthSphereGeometry` (`256×128`) and procedural 3D meshes |
| `arelis/earth/v2_tiles.py` | Parallel `7×5` Esri Satellite / Dark / Streets tile fetcher & stitcher (up to Z17) |
| `arelis/earth/v2_buildings.py` | OSM Buildings 3D extrusion geometry builder |
| `arelis/earth/v2_feeds.py` | Async Nominatim geocoder, CelesTrak SGP4, USGS, EONET, adsb.lol |
| `arelis/earth/v2_cameras.py` | Viewport public camera fetcher |
| `arelis/earth/v2_maritime.py` | Maritime vessel aggregation (`ais.py`, `barentswatch.py`) |
| `arelis/earth/v2_internet.py` | Submarine cables, IXPs, and SatNOGS ground stations |
| `arelis/earth/v2_intel.py` | Watch zone storage, ring geometry, and global internet hubs |
| `arelis/earth/v2_dvr.py` | Live telemetry DVR buffer and MP4 capture |
| `arelis/earth/frames.py` | ECEF / WGS84 / ENU coordinate transforms |
| `arelis/earth/secrets.py` | Secret lookup helper for keyed feeds |
| `arelis/tools/earth_tool.py` | Model-facing `earth` tool surface |
