# SurvivalAI

Turn a spare Ubuntu PC into an offline AI survival assistant with one command.

SurvivalAI installs a local chat model, a searchable library of survival, medical, repair and farming references, and a browser for the full illustrated pages. Once installed it runs with no internet connection.

```
curl -fsSL https://raw.githubusercontent.com/chivesz/survivalai/main/install.sh | sudo bash
```

> Status: early development. The installer has been dry-run tested and its components unit tested, but has not yet completed a full install on real hardware. See [docs/TESTING.md](docs/TESTING.md).

## What you get

| Address | What it is |
|---|---|
| `https://survivalai.local` | Dashboard: links, GPU/CPU/memory/disk stats, database progress |
| `https://survivalai-chat.local` | Survival Assistant (Open WebUI). Answers from the library and cites its sources |
| `https://survivalai-wiki.local` | The full library with images (Kiwix) |
| `https://survivalai-llm.local` | Plain chat with the model (llama.cpp) |

Every answer from the Survival Assistant links to the full page in Kiwix, because diagrams and photos are lost in the text the model reads.

## Requirements

- Ubuntu Server or Desktop 22.04, 24.04 or 26.04 LTS
- An NVIDIA GPU, an AMD GPU, or CPU only
- 8 GB RAM minimum; 32 GB for the largest model
- 15 to 60 GB of free disk, depending on the model and library
- Internet during the install only

The installer detects your hardware and recommends a model. Starting points:

| Hardware | Recommended model | Expected speed |
|---|---|---|
| 8 GB GPU, 32 GB RAM | Qwen4-35B-A3B, experts offloaded to RAM | 20 to 30 tok/s |
| 16 GB GPU, 32 GB RAM | Qwen4-35B-A3B, partly offloaded | 35 to 50 tok/s |
| 24 GB GPU | Qwen4-35B-A3B, fully on GPU | 60+ tok/s |
| 8 GB GPU, 16 GB RAM | Qwen3.5-9B | 40 to 60 tok/s |
| CPU only, 16 GB RAM | Qwen3.5-9B | 4 to 8 tok/s |
| CPU only, 8 GB RAM | Qwen3.5-4B | 8 to 15 tok/s |

Speeds are estimates except the 8 GB row, which was measured on the prototype (RTX 3060 Ti, 32 GB DDR4).

## What the installer asks

1. GPU type (NVIDIA, AMD or CPU only), preselected from what it detects
2. Model, with the recommendation for your hardware marked
3. Stock or uncensored model, where both exist, and whether to download the other too
4. Library: Essentials, Standard, Everything, or custom
5. Base name on your network (default `survivalai`)
6. HTTPS (private certificate authority) or plain HTTP
7. Whether the chat requires a login

Every question has a command-line flag for unattended installs:

```
curl -fsSL https://raw.githubusercontent.com/chivesz/survivalai/main/install.sh | sudo bash -s -- \
  --yes --backend nvidia --flavor stock --preset standard --https yes
```

Run `/opt/survivalai/installer/survivalai-install --help` for all options, or add `--dry-run` to see what would happen without changing anything.

## Library

| Pack | Source | Download | In presets |
|---|---|---|---|
| US Army FM 21-76 Survival Manual | Public domain | 36 MB | Essentials |
| Where There Is No Doctor | Hesperian (free, non-commercial) | 14 MB | Essentials |
| Ready.gov | Kiwix ZIM | 2.0 GB | Essentials |
| Appropedia | Kiwix ZIM | 555 MB | Essentials |
| Low-Tech Magazine | Kiwix ZIM | 668 MB | Standard |
| Gardening and Landscaping Q&A | Kiwix ZIM | 889 MB | Standard |
| Homebrewing Q&A | Kiwix ZIM | 35 MB | Standard |
| Motor Vehicle Mechanics Q&A | Kiwix ZIM | 325 MB | Standard |
| iFixit repair guides | Kiwix ZIM | 4.0 GB | Everything |

Everything is downloaded from the original publisher at install time. This project never rehosts content. ZIM archives are looked up in the Kiwix catalog so you always get the newest version. To add a source, edit [manifest/packs.yaml](manifest/packs.yaml).

## How the install works

1. Checks the OS, internet and hardware. Installs the NVIDIA driver if needed and resumes after the reboot.
2. Asks the questions above.
3. Installs Docker, Avahi (for `.local` names) and the NVIDIA container toolkit if needed.
4. Downloads the model from Hugging Face and the library from its publishers, resumable and checksum-verified.
5. Starts Kiwix, Caddy, Open WebUI and the dashboard. The chat model stays off so the GPU is free.
6. Builds the database on the GPU: extracts article text from the ZIMs and loads it into Open WebUI, with a progress bar in the terminal and on the dashboard.
7. Moves embedding to the CPU, starts the chat model on the GPU and creates the Survival Assistant.
8. Asks a test question and checks the answer cites the library.

Re-running the installer continues where it stopped. Logs are in `/var/log/survivalai/`.

## Day to day

```
survivalai status         # services, mode, model, database progress
survivalai urls           # addresses
sudo survivalai update    # code and container images (--library for newer content)
sudo survivalai rebuild-db
survivalai logs open-webui
sudo survivalai uninstall # optionally keeps the downloads
```

## Trusting the HTTPS certificate

With HTTPS on, each phone or PC must trust the SurvivalAI root certificate once. Download it from `http://<server-ip>/survivalai-root.crt`. Steps per device are in [docs/CERTIFICATES.md](docs/CERTIFICATES.md).

## Security

- All backend services listen on localhost only. Caddy is the single entry point on ports 80 and 443.
- Firewall configuration is out of scope. Anyone on your network can reach the dashboard and, unless you enable a login, the chat.
- Uncensored models answer almost anything and make things up more readily when the library has no answer. For water treatment, wild plants, medicine and anything else where a mistake hurts someone, check the cited page.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, ports, files, build and chat modes
- [docs/TESTING.md](docs/TESTING.md): what has been tested and what needs real hardware
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)
- [docs/CERTIFICATES.md](docs/CERTIFICATES.md)

## Disclaimer

SurvivalAI is provided as is, with no warranty of any kind, express or implied. The creator and contributors are not responsible or liable, in any way, shape or form, for how this software, its models or its library content are used, or for any outcome of that use. This includes, without limitation, injury, illness, death, property damage, data loss, legal consequences, or any decision made based on its output.

AI models can be wrong, incomplete or out of date, and can state made-up information with confidence. Nothing SurvivalAI produces is professional medical, legal, safety or other expert advice. You use it entirely at your own risk, and you are solely responsible for verifying any information before acting on it and for complying with the laws that apply to you.

By installing or using SurvivalAI you accept these terms. If you do not, do not install or use it.

## License

MIT for the code in this repository. Models and library content keep their own licenses, shown at install time.
