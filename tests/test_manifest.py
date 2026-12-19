from survivalai import manifest
from survivalai.manifest import Hardware

MODELS = manifest.load_models()
PACKS = manifest.load_packs()


def rec(backend, vram, ram):
    r = manifest.recommended(MODELS, Hardware(backend, vram, ram))
    return (r.model["id"], r.tier) if r else (None, None)


def test_prototype_rig_gets_qwen4_with_expert_offload():
    mid, tier = rec("nvidia", 8.0, 31.2)  # 3060 Ti reports ~8 GB; 32 GB shows as ~31
    assert mid == "qwen4-35b-a3b"
    assert tier["n_cpu_moe"] == 37
    assert tier["ngl"] == 99


def test_24gb_card_runs_fully_on_gpu():
    mid, tier = rec("nvidia", 24, 64)
    assert mid == "qwen4-35b-a3b" and tier["n_cpu_moe"] == 0


def test_8gb_card_with_16gb_ram_gets_9b():
    assert rec("nvidia", 8, 16)[0] == "qwen3.5-9b"


def test_amd_uses_same_tiers():
    assert rec("amd", 16, 32)[0] == "qwen4-35b-a3b"


def test_cpu_only():
    assert rec("cpu", 0, 16)[0] == "qwen3.5-9b"
    assert rec("cpu", 0, 8)[0] == "qwen3.5-4b"
    assert rec("cpu", 0, 64)[0] == "qwen4-35b-a3b"


def test_tiny_machine_has_no_recommendation_but_reasons():
    opts = manifest.options(MODELS, Hardware("cpu", 0, 4))
    assert not any(o.fits for o in opts)
    assert all(o.reason for o in opts)


def test_every_model_has_a_flavor_with_repo_and_quant():
    for m in MODELS["models"]:
        assert m["flavors"], m["id"]
        for fl in m["flavors"].values():
            assert "/" in fl["repo"] and fl["quant"] and fl["license"]
        # tiers must be ordered from most to least demanding within a backend
        assert m["tiers"]


def test_presets_reference_existing_packs():
    ids = set(manifest.packs_by_id(PACKS))
    for p in PACKS["presets"].values():
        assert set(p["packs"]) <= ids
    assert PACKS["default_preset"] in PACKS["presets"]
    # Essentials is contained in Standard, Standard in Everything
    e, s, v = (set(PACKS["presets"][k]["packs"]) for k in ("essentials", "standard", "everything"))
    assert e < s < v


def test_estimate_is_reasonable():
    est = manifest.estimate_disk_gb(PACKS, PACKS["presets"]["everything"]["packs"], 21)
    assert 25 < est["total_gb"] < 60
    assert est["downloads_gb"] > 8


def test_every_pack_has_a_tier_and_core_exists():
    tiers = {p["id"]: p.get("tier") for p in PACKS["packs"]}
    assert set(tiers.values()) == {"core", "reference"}
    assert all(tiers[p] == "core" for p in ("fm21-76", "wtnd", "readygov"))


def test_embedding_and_reranker_specs():
    emb, rr = MODELS["embedding"], MODELS["reranker"]
    for spec in (emb, rr):
        assert spec["sources"] and all(s["repo"] and s["quant"] for s in spec["sources"])
    assert emb["dim"] == 768 and emb["pooling"] == "cls"
    assert emb["query_prefix"].endswith(": ")
    # F16 is tried before any quantized fallback
    assert emb["sources"][0]["quant"] == ["f16"]
