"""The llama.cpp chat models a stranger may actually pick.

Arelis runs Unsloth Qwen4 35B-A3B GGUF through llama.cpp. Two rows:
UD-IQ4_XS (the default, 2 shards totaling ~32.0 GB) and UD-IQ3_XXS
(smaller 2-shard fallback totaling ~28.7 GB). No Ollama name:tag list.
No Gemma. No DeepSeek. Vision stays on the same 35B weights via mmproj-BF16.
"""

from __future__ import annotations

from dataclasses import dataclass

from arelis.llm.llama_launch import MMPROJ_BYTES
from arelis.setup.hardware import HardwareSnapshot

EMBED_TAG = "nomic-embed-text"

HF_REPO = "unsloth/Qwen4-35B-A3B-GGUF"
Q4_FILENAME = "Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf"
Q4_SHARD2_FILENAME = "Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf"
Q3_FILENAME = "Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf"
Q3_SHARD2_FILENAME = "Qwen4-35B-A3B-UD-IQ3_XXS-00002-of-00002.gguf"
# Hugging Face commit 3260a77d6f04ad2a5b227b1915b6a1d148140fad:
# UD-IQ4_XS: 20516282464 + 11520258240 = 32036540704 bytes (~32.0 GB)
# UD-IQ3_XXS: 17214963808 + 11520258240 = 28735222048 bytes (~28.7 GB)
Q4_DOWNLOAD_GB = 32.0
Q3_DOWNLOAD_GB = 28.7
# GPU floor is the card we actually run with MoE/Engram offload, not the GGUF size.
# UD-IQ4_XS ships on a 12 GB card. UD-IQ3_XXS is the smaller-card fallback.
Q4_MIN_VRAM_GB = 12.0
Q3_MIN_VRAM_GB = 8.0
# Experts left on the CPU.
Q4_N_CPU_MOE = 32
Q3_N_CPU_MOE = 28
# Micro-batch.
Q4_UBATCH = 1024
Q3_UBATCH = 2048


@dataclass(frozen=True)
class CatalogModel:
    tag: str
    family: str
    title: str
    download_gb: float
    min_vram_gb: float
    summary: str
    hf_repo: str
    filename: str
    n_cpu_moe: int = Q4_N_CPU_MOE
    ubatch: int = Q4_UBATCH
    shards: tuple[str, ...] = ()


CATALOG: tuple[CatalogModel, ...] = (
    CatalogModel(
        "Qwen4-35B-A3B-UD-IQ4_XS",
        "Qwen",
        "Recommended",
        Q4_DOWNLOAD_GB,
        Q4_MIN_VRAM_GB,
        "The usual chat model (2 files). About 32.0 GB.",
        HF_REPO,
        Q4_FILENAME,
        Q4_N_CPU_MOE,
        Q4_UBATCH,
        (Q4_FILENAME, Q4_SHARD2_FILENAME),
    ),
    CatalogModel(
        "Qwen4-35B-A3B-UD-IQ3_XXS",
        "Qwen",
        "Smaller, for less memory",
        Q3_DOWNLOAD_GB,
        Q3_MIN_VRAM_GB,
        "The same chat model in smaller files (2 files). About 28.7 GB.",
        HF_REPO,
        Q3_FILENAME,
        Q3_N_CPU_MOE,
        Q3_UBATCH,
        (Q3_FILENAME, Q3_SHARD2_FILENAME),
    ),
)


def _row(token: str) -> CatalogModel:
    for item in CATALOG:
        if token in item.tag:
            return item
    raise RuntimeError(f"catalog is missing {token}")


def fits(model: CatalogModel, hardware: HardwareSnapshot) -> bool:
    """True when we will recommend this size without a slow-machine warning."""
    vram = hardware.vram_gb
    if vram is not None:
        return vram + 0.05 >= model.min_vram_gb
    ram = hardware.ram_gb
    if ram is None:
        return False
    # No card in sight: system RAM has to hold the GGUF plus Windows.
    return ram >= model.min_vram_gb + 10.0


def by_tag(tag: str) -> CatalogModel | None:
    """Row for a catalog tag or filename, or None."""
    want = (tag or "").strip()
    if not want:
        return None
    for item in CATALOG:
        if item.tag == want or item.filename == want:
            return item
    return None


def disk_needed_gb(model: CatalogModel) -> float:
    """Chat weights plus the picture file, with a little slack."""
    return model.download_gb + MMPROJ_BYTES / 1e9 + 1.0


def recommend(hardware: HardwareSnapshot) -> CatalogModel:
    """UD-IQ4_XS when the machine fits it, otherwise the UD-IQ3_XXS fallback."""
    q4 = _row("IQ4_XS")
    q3 = _row("IQ3_XXS")
    if fits(q4, hardware):
        return q4
    return q3


def why(model: CatalogModel, hardware: HardwareSnapshot) -> str:
    """Two or three sentences. No jargon a friend has to decode."""
    bits: list[str] = []
    bits.append(hardware.plain_card())
    bits.append(model.summary)
    if "IQ4_XS" in model.tag and (hardware.vram_gb or 0) >= Q4_MIN_VRAM_GB:
        bits.append(
            "This is the size we run every day on a similar 12 GB card. "
            "Tools, search, and files work without crowding the rest of Windows."
        )
    elif not fits(model, hardware):
        bits.append(
            "This is larger than what we saw on this PC. It may still run from "
            "system memory, but it will feel slow, and the machine may hitch."
        )
    elif model.tag == recommend(hardware).tag:
        bits.append("That is why this is the recommendation, not a guess from a chart.")
    bits.append(f"About {model.download_gb:.1f} GB to download, once, onto this PC.")
    return " ".join(bits)
