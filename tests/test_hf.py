import pytest

from survivalai import hf

ITEMS = [
    {"type": "directory", "path": "UD-Q4_K_M"},
    {"type": "file", "path": "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf",
     "size": 135, "lfs": {"oid": "bbb", "size": 9_000_000_000}},
    {"type": "file", "path": "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf",
     "size": 135, "lfs": {"oid": "aaa", "size": 11_000_000_000}},
    {"type": "file", "path": "Qwen4-35B-A3B-Q4_K_M.gguf", "size": 135,
     "lfs": {"oid": "ccc", "size": 20_000_000_000}},
    {"type": "file", "path": "Qwen4-35B-A3B-Q4_0.gguf", "size": 1, "lfs": {"oid": "ddd", "size": 1}},
    {"type": "file", "path": "mmproj-F16.gguf", "size": 1, "lfs": {"oid": "eee", "size": 1}},
    {"type": "file", "path": "README.md", "size": 10},
]


def test_prefers_first_pattern_and_orders_shards():
    files = hf.pick(ITEMS, "unsloth/x", ["UD-Q4_K_M", "Q4_K_M"])
    assert [f.name for f in files] == [
        "Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf",
        "Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf",
    ]
    assert files[0].sha256 == "aaa"
    assert files[0].size == 11_000_000_000
    assert files[0].url == ("https://huggingface.co/unsloth/x/resolve/main/"
                            "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf")


def test_plain_quant_does_not_match_unsloth_dynamic():
    files = hf.pick(ITEMS, "r", ["Q4_K_M"])
    assert [f.name for f in files] == ["Qwen4-35B-A3B-Q4_K_M.gguf"]


def test_mmproj_never_picked_and_missing_raises():
    with pytest.raises(LookupError):
        hf.pick(ITEMS, "r", ["F16"])


def test_case_insensitive_and_i1_prefix():
    items = [{"type": "file", "path": "Model.i1-Q4_K_M.gguf", "lfs": {"oid": "x", "size": 5}}]
    assert hf.pick(items, "r", ["i1-Q4_K_M"])[0].name == "Model.i1-Q4_K_M.gguf"
    assert hf.pick(items, "r", ["q4_k_m"])[0].name == "Model.i1-Q4_K_M.gguf"
