# Architecture

## Components

| Service | Runs as | Port (localhost) | Purpose |
|---|---|---|---|
| `llama` | container, llama.cpp router mode | 8080 | Chat model. Loads one model at a time from `models.ini` |
| `embed-gpu` | container, llama.cpp | 8081 | Embedding server on the GPU, only while the database is built |
| `embed` | container, llama.cpp (CPU image) | 8081 | Embedding server on the CPU, for normal use |
| `open-webui` | container | 3000 | Chat UI, knowledge base (Chroma), Survival Assistant |
| `kiwix` | container | 8090 | Serves the ZIM archives with images |
| `caddy` | container, host network | 80, 443 | Reverse proxy, `.local` names, private CA for HTTPS |
| `survivalai-stats` | systemd, Python | 8095 | Dashboard and `/api/stats` |
| `survivalai-mdns` | systemd, Avahi | n/a | Publishes the `.local` names |

Backends bind to 127.0.0.1 because Docker's port publishing bypasses the host firewall. Caddy runs with host networking and is the only thing listening on the LAN.

## Embedding

Embedding runs in its own llama.cpp server with bge-small-en-v1.5, and Open WebUI uses it as an OpenAI-compatible embedding engine at `http://embedder:8081/v1`. Both `embed-gpu` and `embed` carry the network alias `embedder`, so switching between them needs no Open WebUI reconfiguration.

This makes embedding identical on NVIDIA, AMD and CPU, and it means Open WebUI's CUDA image is never needed.

## Build mode and chat mode

A single consumer GPU can't hold the chat model and do fast embedding at the same time.

- Build mode: `llama` stopped (any request would auto-load a model and take the GPU), `embed-gpu` running.
- Chat mode: `embed-gpu` stopped, `embed` running on the CPU, `llama` running and warmed up.

`survivalai mode build|chat` switches. The installer uses build mode for the initial load and ends in chat mode. On CPU-only machines both modes use `embed`; build mode still stops `llama` to free the CPU.

## Model naming

llama.cpp's chat page selects the alphabetically first model until the user picks one, so the default flavor is named `<Model> Default - <Flavor>` and the other `<Model> <Flavor>`. "Default" always sorts first.

## Avoiding double embedding

Open WebUI normally embeds a file when it's uploaded and again when it's added to a knowledge base. The uploader first tries uploading with `process=false` and adding directly. If that Open WebUI version rejects unprocessed files, it switches to processing on upload and remembers the choice in `/var/lib/survivalai/upload_mode`.

## Files

| Path | Contents |
|---|---|
| `/opt/survivalai` | This repository and its Python virtualenv (`.venv`) |
| `/etc/survivalai/config.env` | Installer answers and settings (mode 600) |
| `/etc/survivalai/homepage.json` | Optional dashboard title and button overrides |
| `/srv/survivalai/models/` | GGUF files: `stock/`, `uncensored/`, `embedding/` |
| `/srv/survivalai/zim/`, `pdf/` | Downloaded library |
| `/srv/survivalai/text/` | Extracted article text, about 100 articles per file |
| `/srv/survivalai/open-webui/` | Open WebUI data, including the vector database |
| `/srv/survivalai/caddy/` | Caddy data, including the private CA |
| `/srv/survivalai/run/` | Generated: compose `.env`, `Caddyfile`, `models.ini`, `mdns-names` |
| `/var/lib/survivalai/` | Step markers, resolved downloads, upload log, progress |
| `/var/log/survivalai/` | Install and update logs |

Generated files are rebuilt from config with `sudo survivalai render`.

## Manifests

`manifest/models.yaml` lists models with Hugging Face repos and quant patterns, never file names. At install time the Hugging Face tree API supplies file names, split shards, sizes and SHA-256 checksums.

`manifest/packs.yaml` lists content. ZIMs are found by name in the Kiwix OPDS catalog, then by catalog search, then by the download.kiwix.org directory listing. Checksums come from the `.sha256` file next to each ZIM.

## Python package

`scripts/survivalai/` holds everything that isn't plain system setup:

| Module | Role |
|---|---|
| `manifest.py` | Load manifests, match hardware to tiers, disk estimates |
| `hf.py`, `kiwix.py` | Resolve model files and ZIM versions |
| `download.py` | Resumable downloads with checksum verification |
| `extract.py` | ZIM to text bundles, language filtering, Kiwix links |
| `owui.py` | Open WebUI client, re-signs in on 401 |
| `upload.py` | Resumable database build with byte-weighted progress |
| `assistant.py` | Survival Assistant model and self-test |
| `render.py` | Compose `.env`, `models.ini`, `Caddyfile` |
| `stats.py` | Dashboard server |
