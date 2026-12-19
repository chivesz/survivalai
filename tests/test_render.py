from survivalai import render


def test_default_model_sorts_first(base_cfg):
    names = render.model_names(base_cfg)
    assert names["uncensored"] == "Qwen4-35B-A3B Default - Uncensored"
    assert names["stock"] == "Qwen4-35B-A3B Stock"
    assert sorted(names.values())[0] == names["uncensored"]
    base_cfg["MODEL_FLAVOR"] = "stock"
    names = render.model_names(base_cfg)
    assert sorted(names.values())[0] == names["stock"]


def test_models_ini(base_cfg, paths):
    files = {"uncensored": str(paths.models / "uncensored" / "a-00001-of-00002.gguf"),
             "stock": str(paths.models / "stock" / "b.gguf")}
    ini = render.models_ini(base_cfg, paths, files)
    first = ini.index("[Qwen4-35B-A3B Default - Uncensored]")
    second = ini.index("[Qwen4-35B-A3B Stock]")
    assert first < second
    assert "model = /models/uncensored/a-00001-of-00002.gguf" in ini
    assert "n-cpu-moe = 37" in ini
    assert "ctx-size = 65536" in ini
    assert "override-tensor = per_layer_token_embd=CPU" in ini


def test_models_ini_cpu_drops_gpu_only_keys(base_cfg, paths):
    base_cfg.update(BACKEND="cpu", MODEL_NGL="0", MODEL_N_CPU_MOE="0")
    ini = render.models_ini(base_cfg, paths, {"uncensored": str(paths.models / "u" / "x.gguf")})
    assert "n-cpu-moe" not in ini and "override-tensor" not in ini
    assert "n-gpu-layers = 0" in ini


def test_caddyfile_https(base_cfg):
    cf = render.caddyfile(base_cfg)
    for host in ("survivalai.local {", "survivalai-chat.local {", "survivalai-llm.local {",
                 "survivalai-wiki.local {"):
        assert host in cf
    assert cf.count("tls internal") == 4
    assert "auto_https off" not in cf
    assert "handle /survivalai-root.crt {" in cf
    assert "reverse_proxy 127.0.0.1:3000 {\n\t\tflush_interval -1" in cf


def test_caddyfile_http(base_cfg):
    base_cfg["HTTPS"] = "no"
    cf = render.caddyfile(base_cfg)
    assert "http://survivalai-chat.local {" in cf
    assert "tls internal" not in cf
    assert "auto_https off" in cf
    assert render.urls(base_cfg)["chat"] == "http://survivalai-chat.local"


def _env(cfg, paths):
    out = {}
    for line in render.compose_env(cfg, paths).splitlines():
        k, v = line.split("=", 1)
        out[k] = v[1:-1] if v.startswith('"') else v
    return out


def test_compose_env(base_cfg, paths):
    env = _env(base_cfg, paths)
    assert env["LLAMA_IMAGE"].endswith(":server-cuda")
    assert env["COMPOSE_FILE"].endswith("compose/nvidia.yml")
    assert env["WEBUI_URL"] == "https://survivalai-chat.local"
    assert env["WEBUI_AUTH"] == "False"
    base_cfg.update(BACKEND="amd", AMD_RUNTIME="vulkan")
    env = _env(base_cfg, paths)
    assert env["LLAMA_IMAGE"].endswith(":server-vulkan")
    assert env["COMPOSE_FILE"].endswith("compose/amd-vulkan.yml")
    base_cfg.update(BACKEND="cpu")
    env = _env(base_cfg, paths)
    assert ":" not in env["COMPOSE_FILE"].replace("/", "")  # single file
    assert env["LLAMA_IMAGE"] == "ghcr.io/ggml-org/llama.cpp:server"


def test_write_all(base_cfg, paths):
    out = render.write_all(base_cfg, paths, {"uncensored": str(paths.models / "u" / "x.gguf")})
    names = {p.name for p in out}
    assert names == {".env", "Caddyfile", "models.ini", "mdns-names"}
    assert (paths.run / "mdns-names").read_text().split() == [
        "survivalai.local", "survivalai-chat.local", "survivalai-llm.local", "survivalai-wiki.local"]


def test_compose_env_retrieval_stack(base_cfg, paths):
    base_cfg.update(PG_PASSWORD="abc123", RERANK_MODEL_PATH=str(paths.models / "reranker" / "r-f16.gguf"))
    raw = render.compose_env(base_cfg, paths)
    env = _env(base_cfg, paths)
    assert env["PG_PASSWORD"] == "abc123" and env["PG_IMAGE"].startswith("pgvector/pgvector:")
    assert env["PG_SHARED_BUFFERS"].endswith("MB")
    assert env["EMBED_DIM"] == "768" and env["EMBED_POOLING"] == "cls"
    assert env["RERANK_MODEL_FILE"] == "/models/reranker/r-f16.gguf"
    assert env["RAG_TOP_K"] == "12" and env["RAG_TOP_K_RERANKER"] == "6"
    assert env["CHUNK_SIZE"] == "1000"
    assert env["PORT_RERANK"] == "8082"
    # the prefix's trailing space survives Docker Compose's .env parsing
    assert 'EMBED_QUERY_PREFIX="Represent this sentence for searching relevant passages: "' in raw


def test_shared_buffers_bounds():
    assert render.shared_buffers_mb(4) == 512
    assert render.shared_buffers_mb(32) == 2048
    assert render.shared_buffers_mb(1) == 256
