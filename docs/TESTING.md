# Testing

## Automated (runs in CI)

```
pip install -r scripts/requirements.txt pytest shellcheck-py
python -m pytest -q
shellcheck -x -P installer/lib:installer install.sh bin/survivalai update.sh uninstall.sh installer/*.sh installer/survivalai-install installer/lib/*.sh
```

The tests cover:

- Hardware-to-model matching, including the prototype rig (8 GB VRAM, 32 GB RAM gives Qwen4-35B-A3B with `n-cpu-moe 37`)
- Hugging Face file picking: split shards, Unsloth dynamic vs plain quants, mmproj exclusion
- Kiwix catalog parsing and the directory-listing fallback
- ZIM extraction against a real ZIM built in the test with libzim
- Resumable, checksum-verified downloads against a local server that drops connections
- The database uploader against a fake Open WebUI: both double-embedding modes, token expiry, resume after failures
- Survival Assistant creation and the self-test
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
| Embedding | bge-small through llama.cpp works as Open WebUI's `openai` embedding engine; compare retrieval quality against the prototype's built-in bge-small |
| Unprocessed add | Whether the installed Open WebUI accepts `process=false` uploads in a knowledge base (the uploader adapts either way; this just decides build time) |
| Survival Assistant | `function_calling: default` makes attached knowledge searched on every question. The prototype needed "Legacy" mode with Preload files on; confirm the API field names for the installed version |
| Default model | `POST /api/v1/configs/models` sets the default |
| AMD | ROCm and Vulkan images with `/dev/kfd`, group IDs, and `HSA_OVERRIDE_GFX_VERSION` for consumer cards |
| NVIDIA driver resume | Driver install, reboot, and the resume unit continuing on tty1 |
| mDNS | Names resolve from Windows, macOS, iOS and Android |
| HTTPS | Root certificate download and trust on each platform |
| Tier numbers | `n-cpu-moe` and speeds for 12, 16 and 24 GB cards |

Record results and fixes in the issue tracker; update the manifests and this table as items are confirmed.
