# Third-party notices

Arelis downloads optional model weights and runtime binaries on demand.
They are listed below along with bundled assets and core open-source
runtime components.

## Chat and embeddings

- **llama.cpp (`llama-server`)**: Local LLM inference server — MIT License
  (https://github.com/ggml-org/llama.cpp).
- **Qwen3.6-35B-A3B GGUF**: Default chat and vision model downloaded at
  first run (`unsloth/Qwen3.6-35B-A3B-GGUF`) — Apache License 2.0
  (https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF).
- **nomic-embed-text**: Local document and memory embeddings on CPU
  llama-server — Apache License 2.0.

## Built-in image generation and image utilities

- **stable-diffusion.cpp (`sd-cli`, Vulkan build)**: Default built-in
  Windows image generation binary (`leejet/stable-diffusion.cpp`) — MIT
  License (https://github.com/leejet/stable-diffusion.cpp).
- **FLUX.2 klein 4B GGUF**: Default image diffusion weights
  (`leejet/FLUX.2-klein-4B-GGUF`) — Apache License 2.0
  (https://huggingface.co/leejet/FLUX.2-klein-4B-GGUF).
- **Qwen3-4B text encoder GGUF**: Text encoder paired with FLUX.2 klein
  4B (`unsloth/Qwen3-4B-GGUF`) — Apache License 2.0
  (https://huggingface.co/unsloth/Qwen3-4B-GGUF).
- **FLUX.2 klein 4B VAE**: Autoencoder weights
  (`Comfy-Org/Flux-2-Klein-4B`) — Apache License 2.0
  (https://huggingface.co/Comfy-Org/Flux-2-Klein-4B).
- **rembg / ONNX segmentation models & Qualcomm AI Hub Real-ESRGAN**:
  Optional CPU background cutout (`danielgatis/rembg`, MIT License) and
  4x image upscaling running on **ONNX Runtime** (MIT License).

## Speech and voice

### NVIDIA Parakeet TDT 0.6B v3

The optional speech-to-text engine (`voice.stt.engine: parakeet`) uses
NVIDIA's Parakeet TDT 0.6B v3 model, converted to int8 ONNX by the
sherpa-onnx project.

- Weights: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- Model card: https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3
- Pack: `sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2` from
  https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models

Attribution: Parakeet TDT 0.6B v3 by NVIDIA, licensed under CC BY 4.0.

### sherpa-onnx

The CPU runtime that loads the Parakeet pack (and the optional streaming
Zipformer ear) is [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx),
licensed under [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0).

### Other voice engines

- **faster-whisper / Whisper**: Default local conversation, dictation, and
  wake fallback speech-to-text — MIT License.
- **Kokoro-82M (`kokoro-onnx`)**: Default CPU text-to-speech (`af_heart`)
  from `thewh1teagle/kokoro-onnx` — Apache License 2.0, paired with
  `espeakng-loader` / `phonemizer-fork` (GPL-3.0) and `misaki` (MIT).
- **Silero VAD** (`snakers4/silero-vad`): Voice activity detection —
  MIT License.
- **Pipecat Smart Turn v3** (`pipecat-ai/smart-turn-v3`): End-of-turn
  classifier — BSD-2-Clause License.
- **Optional fallback / custom extras**: `openWakeWord` (Apache License
  2.0) and `piper-tts` (MIT License).

## Diagrams, documents, and math rendering

- **mermaid-rs-renderer** (`1jehuang/mermaid-rs-renderer`): Optional
  on-demand diagram renderer — MIT License.
- **Typst** (`typst`) & **vl-convert-python**: Diagram and chart export —
  Apache License 2.0 / BSD-3-Clause.
- **ziamath**, **ziafont**, **latex2mathml**: Inline mathematical formula
  rendering — MIT License.
- **Science & document libraries**: `SymPy` (BSD-3-Clause), `Pint`
  (BSD-3-Clause), `Matplotlib` (PSF / BSD-compatible), `Astropy`
  (BSD-3-Clause), `h5py` (BSD-3-Clause), `emcee` (MIT), `corner`
  (BSD-2-Clause), `pypdf` / `pypdfium2`, `fpdf2`, `python-docx`,
  `openpyxl`.

## UI, browser, and bundled fonts

- **PySide6 / Qt 6 / Qt Quick 3D**: Desktop GUI, 3D avatar, Sentinel
  Overseer, and Reality V2 viewport — LGPL-3.0.
- **Playwright & Chromium**: Isolated assistant browser automation —
  Apache License 2.0 / BSD-style licenses.
- **Bundled fonts** (`arelis/ui/fonts/`, see
  [arelis/ui/fonts/README.md](arelis/ui/fonts/README.md)):
  - **Zen Kaku Gothic New** (SIL Open Font License 1.1)
  - **Space Mono** (SIL Open Font License 1.1)
  - **IBM Plex Sans / IBM Plex Mono** (SIL Open Font License 1.1)
  - **STIX Two Math** bundled via `ziamath` (SIL Open Font License 1.1)

## Reality (source checkout) and public telemetry feeds

- **Simulation & orbital math**: `REBOUND` (GPL-3.0, source checkout
  `[astro]` extra only), `sgp4` (MIT), `jplephem` (MIT) with NASA JPL
  DE440s ephemeris data, and `MediaPipe` (`[spatial]` extra, Apache
  License 2.0).
- **Public map & telemetry attributions**: Esri World Imagery / Dark
  Canvas / World Street Map, OpenStreetMap & OSM Buildings contributors
  (ODbL), Nominatim geocoding, CelesTrak orbital elements, USGS
  earthquake feeds, NASA EONET natural events, RainViewer weather radar,
  public ADS-B (`adsb.lol`), and regional public traffic camera feeds.

## Android companion (optional on-device model)

- **Gemma 4 E2B**: Optional post-pairing on-device fallback model (~2.6 GB
  user-initiated download on Android), governed by Google's Gemma Terms
  of Use.
