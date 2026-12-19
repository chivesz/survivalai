# Testing

## Automated (runs in CI)

```
pip install -r scripts/requirements.txt pytest shellcheck-py
python -m pytest -q
shellcheck install.sh bin/survivalai update.sh uninstall.sh installer/*.sh installer/survivalai-install installer/lib/*.sh
```

The tests cover:

- Hardware-to-model matching, including the prototype rig (8 GB VRAM, 32 GB RAM gives Qwen4-35B-A3B with `n-cpu-moe 37`)
- Hugging Face file picking: split shards, Unsloth dynamic vs plain quants, mmproj exclusion
- Kiwix catalog parsing and the directory-listing fallback
- Chunking a real ZIM built in the test with libzim, and real PDFs built in the test: every chunk under the size limit, one heading line per chunk, and a port of Open WebUI's markdown splitter returning exactly the chunks written
- PDF headings (chapters, sections, page numbers, running headers) and skipped index and contents files
- Resumable, checksum-verified downloads against a local server that drops connections
- The database uploader against a fake Open WebUI: packs routed to the core and reference collections, index drop before and rebuild after (with a fake psql), both double-embedding modes, token expiry, resume after failures
- Survival Assistant and Survival Medic creation (Legacy function calling, temperature, attached collections), retrieval settings applied through the API, and the self-test
- The eval scorer and the test questions (all reference real packs)
- The dashboard's database card: store taken from the container, per-collection counts, indexing and unsupported states
- Embedding and reranker source fallback
- Generated `models.ini`, `Caddyfile` and compose settings for each backend
- Config round-trip between bash and Python, including passwords with quotes and `$`

## Installer dry run

```
sudo ./installer/survivalai-install --dry-run
```

Prints every system change instead of making it. Hardware can be simulated: put fake `nvidia-smi` and `lspci` scripts first in `PATH`, or set `SAI_SYS_DRM` to a fake `/sys/class/drm` tree for AMD, `SAI_PROC_MEMINFO` for RAM and `SAI_OS_RELEASE` for the OS.

## Needs real hardware

These depend on live services or software versions and have not been confirmed end to end yet. Work through them on a spare machine or VM, not a box in daily use.

| Item | What to check |
|---|---|
| Manifest sources | Every repo and ZIM name resolves: run `survivalai resolve` after the select steps. Especially `synthetic0x/Qwen4-35B-A3B-Heretic-GGUF` quant naming, the Qwen3.5 small repos, and the Low-Tech Magazine and Ready.gov ZIM names |
| Hesperian | The `en_wtnd_<year>_<part>.pdf` pattern still matches their files |
| llama.cpp router | `--models-preset` and `--models-max` flags, and the per-model keys in `models.ini` (`load-mode`, `lazy-mode`, `spec-type`) on the current image |
| Embedding | Which arctic-embed source resolves (the official repo's GGUF files may only be on a pull-request branch, in which case the Q8_0 fallback is used). Confirm `--pooling cls` gives the same vectors as the original model on a few sample texts |
| Reranker | Open WebUI's external reranker request and response match llama.cpp's `/v1/rerank` (checked against both sources); confirm live, and the time per question on a 6-core CPU |
| pgvector | Open WebUI starts with `PGVECTOR_USE_HALFVEC` and the HNSW index; index build time and memory on a full library (about 1.3 million chunks with Everything) |
| Retrieval quality | `survivalai eval --full` on Everything, compared with the prototype (Tier 1 settings: 25 of 27 retrieval hits) |
| Unprocessed add | Whether the installed Open WebUI accepts `process=false` uploads in a knowledge base (the uploader adapts either way; this just decides build time) |
| Survival Assistant | `function_calling: legacy` (confirmed in Open WebUI's source: attached knowledge is searched automatically only in legacy mode). Confirm citations show in the chat UI |
| Default model | `POST /api/v1/configs/models` sets the default |
| AMD | ROCm and Vulkan images with `/dev/kfd`, group IDs, and `HSA_OVERRIDE_GFX_VERSION` for consumer cards |
| NVIDIA driver resume | Driver install, reboot, and the resume unit continuing on tty1 |
| mDNS | Names resolve from Windows, macOS, iOS and Android |
| HTTPS | Root certificate download and trust on each platform |
| Tier numbers | `n-cpu-moe` and speeds for 12, 16 and 24 GB cards |

Record results and fixes in the issue tracker; update the manifests and this table as items are confirmed.
