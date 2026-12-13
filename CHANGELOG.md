# Changelog

## Unreleased

Changes since `v0.3.4` (tracked for `0.3.5` under [docs/whats-new.md](docs/whats-new.md)):

- **Reality V2 (source checkout)**: Retired the legacy Chromium/CesiumJS globe and offscreen `QOpenGLWidget` Solar lab in favor of a native Qt Quick 3D (Direct3D 11) stack with a `256×128` `EarthSphereGeometry`, Z17 street-level zoom (`0.35 km`), `7×5` parallel tile stitching (Esri Satellite / Dark / Streets), anchored 3D buildings, debounced async search, DVR scrub auto-entry from live mode, and active-Earth CDN Watch allowances ([docs/earth.md](docs/earth.md)).
- **Launch splash & Quick 3D Avatar**: Added the 60 FPS Harmonic Astrolabe & Keplerian Orrery launch splash and cross-dissolve handoff, grounded lower-body idle stance (`Mixer.qml`), skeleton-locked rolling-smoke veil shaders, embodiment bridge, precomputed QQ3D pipeline cache (removing main-thread stalls), and frameless window top-border resize with bottom-right `WindowSizeGrip` ([docs/avatar.md](docs/avatar.md)).
- **Built-in image generation**: Added built-in `stable-diffusion.cpp` (Vulkan) + FLUX.2 klein 4B support with non-blocking GPU chat pause/resume and slot save/restore; kept ComfyUI as an optional Settings choice ([docs/image.md](docs/image.md)).
- **Code sandbox & file tools**: Added sandboxed Python execution via `run_script` (`python` cell) with OS-enforced single-process lockdown (Windows job objects, Linux seccomp-BPF, macOS `sandbox_init`), immediate Allow/Deny retry cards on blocked network or outside file writes, `doc_extract` support for Word/Excel/LaTeX/FITS/HDF5/NetCDF, and formula/chart-capable Excel workbooks via `openpyxl` ([docs/code-sandbox.md](docs/code-sandbox.md)).
- **Sentinel Overseer**: Added the native Qt Quick 3D Overseer window on its own render thread, pipeline caching, Interpreter/Interceptor AST checks, per-unit Recall/Retask, mission modes (`multi`, `arxiv`, `horizons`, `wikipedia`, `security_audit`), HTTP/1.1 snapshot keep-alive, and clarified warrant receipts ([docs/sentinels.md](docs/sentinels.md)).
- **Voice, memory, LLM, and desktop hardening**: Added optional `parakeet` TDT v3 STT, headset-only barge-in default, `1400 ms` Smart Turn end ceiling, `500 ms` `wake_silence` default, KV cache prefix preservation across multi-round turns and same-model rewarm, optional `agent.reasoning_effort` (omitted by default and when `think=False`), duplicate-fact consolidation (`MemoryStore.consolidate_duplicate_facts`) and Settings keyboard/screen-reader editing, Win11 Notepad per-character UTF-16 pacing and blank-tab opening, and idle timer/indexer guards ([docs/whats-new.md](docs/whats-new.md)).

Previous release notes live in [docs/releases/v0.3.4.md](docs/releases/v0.3.4.md) and [docs/whats-new.md](docs/whats-new.md).
