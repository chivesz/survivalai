"""Model and content-pack manifests: loading, hardware matching, size estimates."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .config import MANIFEST_DIR


def load_models(path: Path | None = None) -> dict:
    return yaml.safe_load((path or MANIFEST_DIR / "models.yaml").read_text())


def load_packs(path: Path | None = None) -> dict:
    return yaml.safe_load((path or MANIFEST_DIR / "packs.yaml").read_text())


@dataclass
class Hardware:
    backend: str            # nvidia | amd | cpu
    vram_gb: float = 0.0
    ram_gb: float = 0.0
    gpu_name: str = ""


@dataclass
class Option:
    model: dict
    tier: dict | None
    reason: str = ""
    flavors: list[str] = field(default_factory=list)

    @property
    def fits(self) -> bool:
        return self.tier is not None


def _slack(gb: float) -> float:
    """Machines report a bit less than the installed amount (firmware and
    kernel reservations): 32 GB shows as about 31.2, 8 GB as about 7.7."""
    return gb + max(0.5, gb * 0.04) if gb else 0.0


def _tier_matches(tier: dict, hw: Hardware) -> bool:
    tb = tier.get("backend", "any")
    hw = Hardware(hw.backend, _slack(hw.vram_gb), _slack(hw.ram_gb), hw.gpu_name)
    if hw.backend == "cpu":
        if tb != "cpu":
            return False
    else:
        if tb == "cpu":
            return False
        if tb not in ("any", hw.backend):
            return False
        if hw.vram_gb < float(tier.get("min_vram_gb", 0)):
            return False
    return hw.ram_gb >= float(tier.get("min_ram_gb", 0))


def match_tier(model: dict, hw: Hardware) -> dict | None:
    for tier in model.get("tiers", []):
        if _tier_matches(tier, hw):
            return tier
    return None


def options(models_doc: dict, hw: Hardware) -> list[Option]:
    """Every model with the tier it would run at, best model first.

    The manifest lists models best-first, so the first option that fits is the
    recommendation.
    """
    out = []
    for m in models_doc["models"]:
        tier = match_tier(m, hw)
        reason = ""
        if tier is None:
            if _slack(hw.ram_gb) < m.get("min_ram_gb", 0):
                reason = f"needs at least {m['min_ram_gb']} GB RAM"
            elif hw.backend == "cpu":
                reason = "too slow or too large without a GPU"
            else:
                reason = "not enough VRAM and RAM for this model"
        out.append(Option(model=m, tier=tier, reason=reason,
                          flavors=sorted(m.get("flavors", {}).keys())))
    return out


def recommended(models_doc: dict, hw: Hardware) -> Option | None:
    for opt in options(models_doc, hw):
        if opt.fits:
            return opt
    return None


def find_model(models_doc: dict, model_id: str) -> dict:
    for m in models_doc["models"]:
        if m["id"] == model_id:
            return m
    raise KeyError(f"unknown model id: {model_id}")


def preset_packs(packs_doc: dict, preset: str) -> list[str]:
    try:
        return list(packs_doc["presets"][preset]["packs"])
    except KeyError as e:
        raise KeyError(f"unknown preset: {preset}") from e


def packs_by_id(packs_doc: dict) -> dict[str, dict]:
    return {p["id"]: p for p in packs_doc["packs"]}


def estimate_disk_gb(packs_doc: dict, pack_ids: list[str], model_gb: float) -> dict:
    """Rough disk needs: downloads, extracted text, vector DB, model, and slack."""
    by_id = packs_by_id(packs_doc)
    dl = sum(by_id[p]["download_mb"] for p in pack_ids) / 1024
    text = sum(by_id[p]["text_mb"] for p in pack_ids) / 1024
    # pgvector stores, per ~700-character chunk, the text, its metadata, a
    # 768-dimension half-precision vector, an HNSW index entry and a full-text
    # index entry: about 7 KB per chunk, roughly 14x the extracted text on the
    # prototype. The build briefly holds a second copy of the rows before
    # cleaning up, which the 10% slack and the free-space check cover.
    vectors = text * 14
    images = 6  # container images (llama.cpp, Open WebUI, Kiwix, Caddy)
    total = dl + text + vectors + model_gb + images
    return {
        "downloads_gb": round(dl, 1),
        "text_gb": round(text, 2),
        "vector_db_gb": round(vectors, 1),
        "model_gb": round(model_gb, 1),
        "images_gb": images,
        "total_gb": round(total * 1.1, 1),  # 10% slack
    }
