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
| `https://survivalai-chat.local` | Survival Assistant and Survival Medic (Open WebUI). Answer from the library and cite their sources |
| `https://survivalai-wiki.local` | The full library with images (Kiwix) |
| `https://survivalai-llm.local` | Plain chat with the model (llama.cpp) |

Every answer links to the full page in Kiwix, because diagrams and photos are lost in the text the model reads. Survival Medic searches only the core manuals (FM 21-76, Where There Is No Doctor, Ready.gov), for medical, first aid, water and emergency questions.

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

| Pack | Source | Download | Tier | In presets |
|---|---|---|---|---|
| US Army FM 21-76 Survival Manual | Public domain | 36 MB | Core | Essentials |
| Where There Is No Doctor | Hesperian (free, non-commercial) | 14 MB | Core | Essentials |
| Ready.gov | Kiwix ZIM | 2.0 GB | Core | Essentials |
| Appropedia | Kiwix ZIM | 555 MB | Reference | Essentials |
| Low-Tech Magazine | Kiwix ZIM | 668 MB | Reference | Standard |
| Gardening and Landscaping Q&A | Kiwix ZIM | 889 MB | Reference | Standard |
| Homebrewing Q&A | Kiwix ZIM | 35 MB | Reference | Standard |
| Motor Vehicle Mechanics Q&A | Kiwix ZIM | 325 MB | Reference | Standard |
| iFixit repair guides | Kiwix ZIM | 4.0 GB | Reference | Everything |

Everything is downloaded from the original publisher at install time. This project never rehosts content. ZIM archives are looked up in the Kiwix catalog so you always get the newest version. To add a source, edit [manifest/packs.yaml](manifest/packs.yaml) and give it a tier.

Core and reference are separate collections, and every question gets the best passages from each, so the large reference packs never crowd the manuals out of an answer. Each passage reaches the model with its source and section, for example `Where There Is No Doctor > Ch. 10 > Bleeding (p. 4)`. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#retrieval).

## How the install works

1. Checks the OS, internet and hardware. Installs the NVIDIA driver if needed and resumes after the reboot.
2. Asks the questions above.
3. Installs Docker, Avahi (for `.local` names) and the NVIDIA container toolkit if needed.
4. Downloads the model from Hugging Face and the library from its publishers, resumable and checksum-verified.
5. Starts Kiwix, Caddy, the database (Postgres with pgvector), the reranker, Open WebUI and the dashboard. The chat model stays off so the GPU is free.
6. Builds the database on the GPU: cuts the ZIMs and PDFs into chunks that each name their source and section, loads them into Open WebUI with a progress bar in the terminal and on the dashboard, then builds the search indexes.
7. Moves embedding to the CPU, starts the chat model on the GPU, applies the search settings and creates Survival Assistant and Survival Medic.
8. Asks a test question, checks the answer cites the library, and scores retrieval on a few test questions.

Re-running the installer continues where it stopped. Logs are in `/var/log/survivalai/`.

## Day to day

```
survivalai status         # services, mode, model, database progress
survivalai urls           # addresses
sudo survivalai update    # code and container images (--library for newer content)
sudo survivalai rebuild-db
survivalai eval           # how well search finds the right passages (--full scores answers too)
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

This section supplements, and does not replace or modify, the warranty disclaimer and limitation of liability in the [LICENSE](LICENSE). If the two conflict, the LICENSE controls. In this section, "Project Parties" means the author, copyright holders, contributors and maintainers of SurvivalAI, and anyone acting on their behalf. "SurvivalAI" means the code, installer, scripts, configuration and documentation in this repository, together with any models, software and content it downloads, installs, runs or displays.

1. No warranty. TO THE MAXIMUM EXTENT PERMITTED BY APPLICABLE LAW, SURVIVALAI IS PROVIDED "AS IS" AND "AS AVAILABLE", WITHOUT WARRANTY OF ANY KIND, EXPRESS, IMPLIED OR STATUTORY, INCLUDING WITHOUT LIMITATION ANY WARRANTY OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, TITLE, NON-INFRINGEMENT, ACCURACY, COMPLETENESS, RELIABILITY, SAFETY, AVAILABILITY OR UNINTERRUPTED OPERATION. THE PROJECT PARTIES DO NOT WARRANT THAT ANY INFORMATION OR OUTPUT FROM SURVIVALAI IS CORRECT, CURRENT, COMPLETE OR SAFE TO ACT ON.

2. Limitation of liability. TO THE MAXIMUM EXTENT PERMITTED BY APPLICABLE LAW, IN NO EVENT SHALL ANY PROJECT PARTY BE LIABLE TO YOU OR TO ANY THIRD PARTY FOR ANY CLAIM, LOSS OR DAMAGES OF ANY KIND, WHETHER DIRECT, INDIRECT, INCIDENTAL, SPECIAL, CONSEQUENTIAL, EXEMPLARY OR PUNITIVE, INCLUDING WITHOUT LIMITATION PERSONAL INJURY, ILLNESS, DEATH, PROPERTY DAMAGE, LOSS OF DATA, LOSS OF PROFITS, HARDWARE DAMAGE, SECURITY INCIDENTS, FINES OR LEGAL CONSEQUENCES, ARISING OUT OF OR RELATING TO THE INSTALLATION, USE, MISUSE OR INABILITY TO USE SURVIVALAI, OR ANY ACTION TAKEN OR NOT TAKEN IN RELIANCE ON ITS OUTPUT, WHETHER IN CONTRACT, TORT (INCLUDING NEGLIGENCE), STRICT LIABILITY, PRODUCT LIABILITY OR ANY OTHER THEORY, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGES.

3. Not professional advice. SurvivalAI is an informational tool only. Nothing it produces is medical, legal, safety, engineering, agricultural, nutritional or other professional advice, and it is not a substitute for a qualified professional. Do not use it to diagnose or treat any condition. In an emergency, contact emergency services if they are available to you.

4. AI output. AI models can produce information that is wrong, incomplete, outdated, dangerous or entirely made up, and can present it with confidence. Citations may be inaccurate or may not support the answer given. Models offered as "uncensored" have fewer safeguards and may produce harmful or inaccurate content more readily. You are solely responsible for independently verifying any information before relying on it, particularly regarding water, food, wild plants, medicine, first aid, fire, electricity, chemicals, tools, weapons and anything else where an error could cause harm.

5. Third-party models and content. Models, reference libraries and software installed by SurvivalAI are created and published by third parties. The Project Parties did not author them, do not control them, do not endorse them and make no representation about their accuracy, legality or suitability. Each remains subject to its own license and terms, which you are responsible for reviewing and following.

6. Assumption of risk. You install, configure and use SurvivalAI entirely at your own risk, including the risk of injury, death, damage to property or hardware, and loss of data. You are solely responsible for how you use it and its output, for securing any system and network you run it on, and for any consequences of your use or of use by anyone you give access to.

7. Lawful use. You are solely responsible for complying with all laws and regulations that apply to you. The Project Parties do not endorse, encourage or condone any unlawful, harmful or dangerous use of SurvivalAI and are not responsible for any such use by anyone.

8. Contributions. Contributions to this project are provided by their contributors under the same license and on the same "as is" basis, and each contributor receives the same protections described in this section.

9. Severability. If any part of this section is held unenforceable in any jurisdiction, it shall be enforced to the maximum extent permitted, and the rest of this section shall remain in full effect. Some jurisdictions do not allow the exclusion of certain warranties or the limitation of certain damages, so some of the above may not apply to you.

## License

MIT for the code in this repository. Models and library content keep their own licenses, shown at install time.
