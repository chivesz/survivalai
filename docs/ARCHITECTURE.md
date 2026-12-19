# Architecture

## Components

| Service | Runs as | Port (localhost) | Purpose |
|---|---|---|---|
| `llama` | container, llama.cpp router mode | 8080 | Chat model. Loads one model at a time from `models.ini` |
| `embed-gpu` | container, llama.cpp | 8081 | Embedding server on the GPU, only while the database is built |
| `embed` | container, llama.cpp (CPU image) | 8081 | Embedding server on the CPU, for normal use |
| `reranker` | container, llama.cpp (CPU image) | 8082 | Scores retrieved passages against the question |
| `postgres` | container, Postgres with pgvector | none | Vector database: chunks, vectors, HNSW and full-text indexes |
| `open-webui` | container | 3000 | Chat UI, knowledge collections, Survival Assistant and Survival Medic |
| `kiwix` | container | 8090 | Serves the ZIM archives with images |
| `caddy` | container, host network | 80, 443 | Reverse proxy, `.local` names, private CA for HTTPS |
| `survivalai-stats` | systemd, Python | 8095 | Dashboard and `/api/stats` |
| `survivalai-mdns` | systemd, Avahi | n/a | Publishes the `.local` names |

Backends bind to 127.0.0.1 because Docker's port publishing bypasses the host firewall. Caddy runs with host networking and is the only thing listening on the LAN. Postgres publishes no port; Open WebUI reaches it over the compose network, and maintenance runs `psql` inside its container.

## Embedding

Embedding runs in its own llama.cpp server with snowflake-arctic-embed-m-v1.5 (768 dimensions, CLS pooling), and Open WebUI uses it as an OpenAI-compatible embedding engine at `http://embedder:8081/v1`. Both `embed-gpu` and `embed` carry the network alias `embedder`, so switching between them needs no Open WebUI reconfiguration. Questions get the model's query prefix ("Represent this sentence for searching relevant passages: "); documents get none.

`models.yaml` lists several GGUF sources for the embedder and reranker. The first one with a matching file wins: F16 is preferred, Q8_0 is the fallback.

This makes embedding identical on NVIDIA, AMD and CPU, and it means Open WebUI's CUDA image is never needed.

## Retrieval

What the model sees for each question decides answer quality more than the model does, so the library is prepared and searched in four deliberate steps.

1. **Context-prefixed chunks** (`extract.py`). Open WebUI keeps a heading only on the first chunk of a section, so most chunks would reach the model with no idea where they came from. The library is cut before upload instead: every chunk starts with its own line, such as `# Where There Is No Doctor > Ch. 10 > Bleeding (p. 4)`, and stays under 950 characters. Open WebUI's markdown splitter then keeps each chunk whole and its 1000-character splitter never cuts one. Small sections fold into one chunk, long ones continue with a short overlap, and ZIM chunks carry the article's Kiwix link. Translated articles are skipped (the embedder and reranker are English models, and foreign text lands near every query) and so are duplicate copies of a chunk within a pack; on the prototype these were about 45% of all chunks. PDFs are read with pdfminer.six; chapters and sections come from font size, weight and shape, and running headers and page numbers are dropped.
2. **Two collections.** Each pack has a `tier` in `packs.yaml`. Core (FM 21-76, Where There Is No Doctor, Ready.gov) and reference (everything else) are separate knowledge collections.
3. **Hybrid search, then reranking.** Open WebUI searches each collection by meaning (HNSW vector index) and by keywords (Postgres full-text index), takes the top 12, and the reranker keeps the best 6 of each, so a million iFixit chunks cannot crowd the manuals out of the candidates. Open WebUI writes 2 to 3 search queries per question and keeps the best 12 passages per collection across them, so the model reads up to 24. On the prototype this found a matching passage for all 27 answerable test questions; 6 per collection found 25 and was only about 20% faster, because writing the answer takes most of the time.
4. **Models.** Survival Assistant searches both collections; Survival Medic searches only the core. Both run at temperature 0.3 with Function Calling set to Legacy: in current Open WebUI, a model's attached knowledge is searched on every question only in Legacy mode.

Open WebUI reads its `RAG_*` environment variables only to seed settings it has not stored yet, so `assistant.py` also applies the retrieval settings through the API on every install and update.

`survivalai eval` scores retrieval on the 30 questions in `manifest/eval.yaml`; `--full` also scores the answers.

## Build mode and chat mode

A single consumer GPU can't hold the chat model and do fast embedding at the same time.

- Build mode: `llama` stopped (any request would auto-load a model and take the GPU), `embed-gpu` running.
- Chat mode: `embed-gpu` stopped, `embed` running on the CPU, `llama` running and warmed up.

`survivalai mode build|chat` switches. The installer uses build mode for the initial load and ends in chat mode. On CPU-only machines both modes use `embed`; build mode still stops `llama` to free the CPU.

## Model naming

llama.cpp's chat page selects the alphabetically first model until the user picks one, so the default flavor is named `<Model> Default - <Flavor>` and the other `<Model> <Flavor>`. "Default" always sorts first.

## Loading a large library

Open WebUI normally embeds a file when it's uploaded and again when it's added to a knowledge base, and keeps both copies. The uploader first tries uploading with `process=false` and adding directly. If that Open WebUI version rejects unprocessed files (current versions do), it switches to processing on upload and remembers the choice in `/var/lib/survivalai/upload_mode`.

Either way, `pg.py` handles the database side: before a load it drops the vector and full-text indexes, and after it deletes the per-file copies (`file-<id>` collections, which Open WebUI can rebuild from stored text), vacuums, and builds both indexes once with a quarter of RAM (at most 3 GB, which must stay below the container's 4 GB of shared memory) and parallel workers. Building an index once is far faster than updating it row by row.

## Files

| Path | Contents |
|---|---|
| `/opt/survivalai` | This repository and its Python virtualenv (`.venv`) |
| `/etc/survivalai/config.env` | Installer answers and settings (mode 600) |
| `/etc/survivalai/homepage.json` | Optional dashboard title and button overrides |
| `/srv/survivalai/models/` | GGUF files: `stock/`, `uncensored/`, `embedding/`, `reranker/` |
| `/srv/survivalai/zim/`, `pdf/` | Downloaded library |
| `/srv/survivalai/text/` | Chunk files, `<pack>-00001.md`, about 1.5 MB each |
| `/srv/survivalai/postgres/` | Vector database |
| `/srv/survivalai/open-webui/` | Open WebUI data: settings, chats, uploaded files |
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
| `extract.py` | ZIM and PDF to context-prefixed chunks, language filtering, Kiwix links |
| `owui.py` | Open WebUI client, re-signs in on 401 |
| `upload.py` | Resumable database build into the core and reference collections, byte-weighted progress |
| `pg.py` | Index drop and rebuild, duplicate cleanup, chunk counts (psql in the container) |
| `assistant.py` | Retrieval settings, Survival Assistant and Survival Medic, self-test |
| `evaluate.py` | `survivalai eval`: retrieval and answer scoring on the test questions |
| `render.py` | Compose `.env`, `models.ini`, `Caddyfile` |
| `stats.py` | Dashboard server |
