# shellcheck shell=bash
# Install phases. Each runs once; re-running the installer skips finished ones.

APT_BASE=(ca-certificates curl git gnupg pciutils python3-venv python3-pip openssl iproute2 mokutil)
APT_DEPS=(docker.io docker-compose-v2 avahi-daemon avahi-utils libnss-mdns)

apt_install() {
  run env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$@"
}

# ================================================================ 1. preflight

phase_preflight() {
  detect_os
  if os_supported; then
    ok "$OS_PRETTY"
  elif [ "${FORCE_OS:-0}" = 1 ]; then
    warn "$OS_PRETTY is not supported (Ubuntu 22.04, 24.04 or 26.04 LTS); continuing because --force-os was given"
  else
    die "SurvivalAI v1 supports Ubuntu 22.04, 24.04 and 26.04 LTS. Found: ${OS_PRETTY:-unknown}. Use --force-os to try anyway."
  fi

  if [ "$DRY_RUN" != 1 ] && ! curl -fsS -o /dev/null --max-time 20 https://huggingface.co; then
    die "no internet connection (could not reach huggingface.co). The installer needs internet; the finished system runs offline."
  fi

  info "Installing base packages"
  run apt-get update -q
  apt_install "${APT_BASE[@]}"

  info "Setting up the Python environment"
  if [ ! -x "$SAI_VENV/bin/python" ]; then
    run python3 -m venv "$SAI_VENV"
  fi
  run "$SAI_VENV/bin/pip" install -q --upgrade pip
  run "$SAI_VENV/bin/pip" install -q -r "$SAI_REPO/scripts/requirements.txt"

  detect_hw
  log "  CPU: ${HW_CPU:-unknown} (${HW_THREADS} threads)"
  log "  RAM: ${HW_RAM_GB} GB"
  if [ "$HW_NVIDIA" = 1 ]; then
    log "  GPU: ${HW_GPU_NAME:-NVIDIA} $( [ "$HW_NVIDIA_DRIVER" = 1 ] && echo "(${HW_VRAM_GB} GB VRAM)" || echo "(driver not installed)")"
  elif [ "$HW_AMD" = 1 ]; then
    log "  GPU: ${HW_GPU_NAME:-AMD} (${HW_VRAM_GB} GB VRAM)"
  else
    log "  GPU: none detected (CPU-only)"
  fi
  awk -v r="$HW_RAM_GB" 'BEGIN { exit !(r < 7.5) }' && \
    warn "less than 8 GB of RAM. Only the smallest model will run, slowly."

  if [ "$HW_NVIDIA" = 1 ] && [ "$HW_NVIDIA_DRIVER" = 0 ]; then
    install_nvidia_driver
  fi
  if [ "$HW_AMD" = 1 ] && [ "$HW_AMD_KFD" = 0 ]; then
    warn "AMD GPU found but /dev/kfd is missing, so ROCm can't use it. The Vulkan backend may still work; you'll be offered it next."
  fi
}

install_nvidia_driver() {
  warn "NVIDIA GPU found but the driver isn't installed."
  if secure_boot_enabled; then
    warn "Secure Boot is on. The driver install will ask you to enroll a key (MOK) at the console on the next boot. Turning Secure Boot off in the BIOS avoids that."
  fi
  if ! confirm "Install the NVIDIA driver now? The machine reboots afterwards and the installer continues by itself." y; then
    warn "Skipping the driver. You can still pick CPU-only."
    return 0
  fi
  apt_install ubuntu-drivers-common
  run ubuntu-drivers install
  schedule_resume
  info "Rebooting to load the NVIDIA driver. The installer resumes automatically; follow it with: journalctl -fu survivalai-resume"
  log "You can also watch it in $SAI_LOG_DIR/install.log"
  if [ "$DRY_RUN" != 1 ]; then
    sleep 5
    systemctl reboot
    exit 0
  fi
}

# Resume after reboot: a one-shot unit re-runs the installer non-interactively
# with the answers already saved (none have been asked yet at this point, so
# the resumed run continues interactively on the console if one is attached).
schedule_resume() {
  [ "$DRY_RUN" = 1 ] && { log "[dry-run] would install survivalai-resume.service"; return 0; }
  cat >/etc/systemd/system/survivalai-resume.service <<EOF
[Unit]
Description=Resume the SurvivalAI installer after reboot
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash -c '$SAI_REPO/installer/survivalai-install --resume </dev/tty1 >/dev/tty1 2>&1'
ExecStartPost=/bin/systemctl disable survivalai-resume.service
StandardInput=tty
TTYPath=/dev/tty1
TTYReset=yes
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable survivalai-resume.service
}

# ================================================================ 2. hardware + model

phase_select_model() {
  detect_hw
  local pick def=1 i backend runtime=rocm
  local opts=("NVIDIA GPU" "AMD GPU" "CPU only")
  case "${OPT_BACKEND:-$HW_SUGGESTED}" in nvidia) def=1 ;; amd) def=2 ;; *) def=3 ;; esac
  log ""
  log "Detected: ${HW_GPU_NAME:-no GPU}, ${HW_VRAM_GB} GB VRAM, ${HW_RAM_GB} GB RAM"
  if [ -n "${OPT_BACKEND:-}" ]; then
    backend="$OPT_BACKEND"
  else
    choose pick "Which hardware should run the model?" "$def" "${opts[@]}"
    case "$pick" in 1) backend=nvidia ;; 2) backend=amd ;; *) backend=cpu ;; esac
  fi
  if [ "$backend" = nvidia ] && [ "$HW_NVIDIA_DRIVER" = 0 ]; then
    die "NVIDIA selected but the driver isn't working (nvidia-smi failed). Re-run after installing it, or choose CPU only."
  fi
  if [ "$backend" = amd ]; then
    local rdef=1; [ "$HW_AMD_KFD" = 1 ] || rdef=2
    if [ -n "${OPT_AMD_RUNTIME:-}" ]; then runtime="$OPT_AMD_RUNTIME"
    else
      choose pick "AMD runtime:" "$rdef" "ROCm (fastest on supported cards)" "Vulkan (works on more cards)"
      [ "$pick" = 1 ] && runtime=rocm || runtime=vulkan
    fi
  fi
  local vram="$HW_VRAM_GB"
  [ "$backend" = cpu ] && vram=0

  local json
  json="$(py options --backend "$backend" --vram "$vram" --ram "$HW_RAM_GB")"
  local n ids=() labels=() defm=""
  n="$(json_get "$json" 'len(d)')"
  for ((i = 0; i < n; i++)); do
    ids+=("$(json_get "$json" "d[$i]['id']")")
    labels+=("$(json_get "$json" "(lambda o: o['name'] + ' (~' + str(o['approx_gb']) + ' GB) - ' + o['family'] + ('  ' + o['tier']['speed'] if o['fits'] else '  [does not fit: ' + o['reason'] + ']') + ('  <- recommended' if o['recommended'] else ''))(d[$i])")")
    [ "$(json_get "$json" "d[$i]['recommended']")" = True ] && defm=$((i + 1))
  done
  [ -n "$defm" ] || { warn "no model fits this hardware comfortably; the smallest is preselected"; defm="$n"; }

  local mi model_id
  if [ -n "${OPT_MODEL:-}" ]; then
    model_id="$OPT_MODEL"
    mi=-1
    for ((i = 0; i < n; i++)); do [ "${ids[$i]}" = "$model_id" ] && mi=$i; done
    [ "$mi" -ge 0 ] || die "unknown model '$model_id' (choose from: ${ids[*]})"
  else
    choose pick "Which model?" "$defm" "${labels[@]}"
    mi=$((pick - 1)); model_id="${ids[$mi]}"
  fi
  if [ "$(json_get "$json" "d[$mi]['fits']")" != True ]; then
    warn "$(json_get "$json" "d[$mi]['name']") is not expected to run well here: $(json_get "$json" "d[$mi]['reason']")"
    confirm "Use it anyway?" n || die "cancelled; re-run the installer to choose again"
  fi

  # Tier settings: from the matching tier, or conservative values if forced.
  local ngl ncmoe ctx
  if [ "$(json_get "$json" "d[$mi]['fits']")" = True ]; then
    ngl="$(json_get "$json" "d[$mi]['tier']['ngl']")"
    ncmoe="$(json_get "$json" "d[$mi]['tier']['n_cpu_moe']")"
    ctx="$(json_get "$json" "d[$mi]['tier']['ctx']")"
  else
    ngl=$([ "$backend" = cpu ] && echo 0 || echo 99); ncmoe=99; ctx=8192
  fi

  local flavors flavor="stock" both=no
  flavors="$(json_get "$json" "' '.join(d[$mi]['flavors'])")"
  if [[ " $flavors " == *" uncensored "* ]] && [[ " $flavors " == *" stock "* ]]; then
    if [ -n "${OPT_FLAVOR:-}" ]; then flavor="$OPT_FLAVOR"
    else
      log ""
      log "Stock models keep the publisher's safety tuning and refuse some requests."
      log "Uncensored builds have refusals removed. They also make things up more readily"
      log "when the library has no answer, so check the cited source for anything risky."
      choose pick "Default model flavor:" 1 "Stock" "Uncensored"
      [ "$pick" = 1 ] && flavor=stock || flavor=uncensored
    fi
    if [ -n "${OPT_BOTH:-}" ]; then both="$OPT_BOTH"
    elif confirm "Also download the other flavor so you can switch in the model menu? (another ~$(json_get "$json" "d[$mi]['approx_gb']") GB)" n; then
      both=yes
    fi
  else
    flavor="${flavors%% *}"
    log "  $(json_get "$json" "d[$mi]['name']") is available as: $flavor"
  fi

  local gb
  gb="$(json_get "$json" "d[$mi]['approx_gb'] * (2 if '$both' == 'yes' else 1)")"
  cfg_set BACKEND "$backend"
  cfg_set AMD_RUNTIME "$runtime"
  cfg_set MODEL_ID "$model_id"
  cfg_set MODEL_FLAVOR "$flavor"
  cfg_set MODEL_BOTH_FLAVORS "$both"
  cfg_set MODEL_NGL "$ngl"
  cfg_set MODEL_N_CPU_MOE "$ncmoe"
  cfg_set MODEL_CTX "$ctx"
  cfg_set MODEL_GB "$gb"
  cfg_set HW_GPU_NAME "${HW_GPU_NAME:-}"
  ok "$model_id ($flavor) on $backend"
  if [ "$backend" = cpu ]; then
    warn "Without a GPU the database build is roughly 10x slower (the Standard library can take a day or more). Searches work while it runs."
  fi
}

# ================================================================ 3. content

phase_select_content() {
  local json n i pick ids=() labels=() packs="" defp=1 model_gb
  model_gb="$(cfg_get MODEL_GB 0)"
  json="$(py presets --model-gb "$model_gb")"
  n="$(json_get "$json" 'len(d["presets"])')"
  for ((i = 0; i < n; i++)); do
    ids+=("$(json_get "$json" "d['presets'][$i]['id']")")
    labels+=("$(json_get "$json" "(lambda p: p['name'] + ': ' + p['description'] + ' (download ' + str(p['estimate']['downloads_gb']) + ' GB, about ' + str(p['estimate']['total_gb']) + ' GB disk in total)')(d['presets'][$i])")")
    [ "${ids[$i]}" = "$(json_get "$json" 'd["default"]')" ] && defp=$((i + 1))
  done
  labels+=("Custom: choose packs one by one")

  if [ -n "${OPT_PACKS:-}" ]; then
    packs="$OPT_PACKS"
  elif [ -n "${OPT_PRESET:-}" ]; then
    packs="$(json_get "$json" "','.join(next(p['packs'] for p in d['presets'] if p['id'] == '$OPT_PRESET'))")"
  else
    log ""
    choose pick "Which library?" "$defp" "${labels[@]}"
    if [ "$pick" -le "$n" ]; then
      packs="$(json_get "$json" "','.join(d['presets'][$((pick - 1))]['packs'])")"
    else
      local np pid pname pmb plic
      np="$(json_get "$json" 'len(d["packs"])')"
      for ((i = 0; i < np; i++)); do
        pid="$(json_get "$json" "d['packs'][$i]['id']")"
        pname="$(json_get "$json" "d['packs'][$i]['name']")"
        pmb="$(json_get "$json" "d['packs'][$i]['download_mb']")"
        plic="$(json_get "$json" "d['packs'][$i]['license']")"
        if confirm "  $pname (${pmb} MB, $plic)" y; then packs="${packs:+$packs,}$pid"; fi
      done
    fi
  fi
  [ -n "$packs" ] || die "no content selected"

  local est total free
  est="$(py estimate --packs "$packs" --model-gb "$model_gb")"
  total="$(json_get "$est" 'd["total_gb"]')"
  free="$(free_gb_at "$SAI_DATA_DIR")"
  log "  Estimated disk use: ${total} GB (free at $SAI_DATA_DIR: ${free} GB)"
  if awk -v t="$total" -v f="$free" 'BEGIN { exit !(t > f) }'; then
    warn "not enough free disk space for this selection"
    confirm "Continue anyway?" n || die "choose fewer packs or free up space, then re-run"
  fi
  cfg_set PACKS "$packs"
  ok "library: ${packs//,/, }"
}

# ================================================================ 4. network

phase_select_network() {
  local host https auth email pw pw2
  while :; do
    host="${OPT_HOSTNAME:-}"
    [ -n "$host" ] || ask host "Base name for this machine on your network" "survivalai"
    host="$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')"
    if [[ "$host" =~ ^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$ ]]; then break; fi
    [ -n "${OPT_HOSTNAME:-}" ] && die "invalid hostname '$host'"
    warn "use letters, digits and hyphens only"
  done
  log "  Addresses will be ${host}.local, ${host}-chat.local, ${host}-llm.local and ${host}-wiki.local"

  if [ -n "${OPT_HTTPS:-}" ]; then https="$OPT_HTTPS"
  else
    log ""
    log "HTTPS encrypts traffic on your network using a private certificate authority."
    log "Each phone or PC has to trust its root certificate once (the installer shows how)."
    log "Plain HTTP needs no setup, but browsers mark it as not secure."
    if confirm "Use HTTPS?" y; then https=yes; else https=no; fi
  fi

  if [ -n "${OPT_AUTH:-}" ]; then auth="$OPT_AUTH"
  else
    log ""
    log "Open WebUI can require a login. Without one, anyone on your network can use the chat."
    if confirm "Require a login for the chat?" n; then auth=yes; else auth=no; fi
  fi
  if [ "$auth" = yes ]; then
    email="${OPT_ADMIN_EMAIL:-}"
    [ -n "$email" ] || ask email "Admin email (used only to sign in locally)" "admin@${host}.local"
    pw="${SURVIVALAI_ADMIN_PASSWORD:-}"
    while [ -z "$pw" ]; do
      ask_secret pw "Admin password"
      ask_secret pw2 "Repeat password"
      [ "$pw" = "$pw2" ] && [ ${#pw} -ge 8 ] && break
      warn "passwords must match and be at least 8 characters"; pw=""
    done
    cfg_set OWUI_ADMIN_EMAIL "$email"
    cfg_set OWUI_ADMIN_PASSWORD "$pw"
  else
    cfg_set OWUI_ADMIN_EMAIL ""
    cfg_set OWUI_ADMIN_PASSWORD ""
  fi
  [ -n "$(cfg_get OWUI_SECRET_KEY)" ] || cfg_set OWUI_SECRET_KEY "$(openssl rand -hex 32)"
  [ -n "$(cfg_get PG_PASSWORD)" ] || cfg_set PG_PASSWORD "$(openssl rand -hex 24)"
  cfg_set HOSTNAME_BASE "$host"
  cfg_set HTTPS "$https"
  cfg_set OWUI_AUTH "$auth"
  cfg_set TITLE "$(cfg_get TITLE SurvivalAI)"
  cfg_set DATA_DIR "$SAI_DATA_DIR"
  cfg_set LOG_DIR "$SAI_LOG_DIR"
  cfg_set STATE_DIR "$SAI_STATE_DIR"
  cfg_set OWUI_INTERNAL_URL "http://127.0.0.1:3000"
}

# ================================================================ 5. dependencies

phase_deps() {
  info "Installing Docker and mDNS"
  apt_install "${APT_DEPS[@]}"
  run systemctl enable --now docker avahi-daemon

  case "$(backend)" in
    nvidia) install_nvidia_container_toolkit ;;
    amd) log "  AMD: no host packages needed; the llama.cpp image carries the GPU libraries" ;;
  esac

  info "Installing the survivalai command and services"
  run ln -sf "$SAI_REPO/bin/survivalai" /usr/local/bin/survivalai
  local unit
  for unit in "$SAI_REPO"/systemd/*.service "$SAI_REPO"/systemd/*.timer; do
    [ -e "$unit" ] || continue
    run install -m 0644 "$unit" /etc/systemd/system/
  done
  run sed -i "s#@SAI_REPO@#$SAI_REPO#g" /etc/systemd/system/survivalai-stats.service /etc/systemd/system/survivalai-mdns.service
  run systemctl daemon-reload
}

install_nvidia_container_toolkit() {
  if command -v nvidia-ctk >/dev/null 2>&1; then
    ok "NVIDIA container toolkit already installed"
  else
    local kr=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
    run bash -c "curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o $kr"
    run bash -c "curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | sed 's#deb https://#deb [signed-by=$kr] https://#g' > /etc/apt/sources.list.d/nvidia-container-toolkit.list"
    run apt-get update -q
    apt_install nvidia-container-toolkit
  fi
  run nvidia-ctk runtime configure --runtime=docker
  run systemctl restart docker
}

# ================================================================ 6. downloads

phase_download() {
  run mkdir -p "$SAI_DATA_DIR"
  info "Finding the newest versions of the model and library"
  run py resolve
  info "Downloading (resumable; re-run the installer if it stops)"
  run py download
}

# ================================================================ 7. base services

phase_start_base() {
  local files
  if [ "$DRY_RUN" = 1 ]; then files='{}'; else files="$(py model-files)"; fi
  run py render --model-files "$files"
  run mkdir -p "$SAI_DATA_DIR/caddy/data" "$SAI_DATA_DIR/caddy/config" "$SAI_DATA_DIR/open-webui" \
    "$SAI_DATA_DIR/postgres"
  info "Downloading container images"
  sai_compose pull
  info "Starting Kiwix, Caddy, the database, the reranker and Open WebUI"
  restart_kiwix
  sai_compose up -d postgres reranker caddy open-webui
  run systemctl enable --now survivalai-stats.service survivalai-mdns.service
  info "Starting the embedding server ($( [ "$(backend)" = cpu ] && echo CPU || echo GPU ))"
  mode_build
  wait_http "http://127.0.0.1:3000/health" 600 "Open WebUI" || die "Open WebUI did not start; see: survivalai logs open-webui"
}

# ================================================================ 8. database

phase_build_db() {
  info "Cutting the library into searchable chunks (ZIM archives and PDFs)"
  run py extract
  restart_kiwix
  info "Loading the library into the database (progress also shows on the dashboard)"
  mode_build
  local rc=0
  if [ "$DRY_RUN" != 1 ]; then
    py build-db || rc=$?
    if [ "$rc" = 3 ]; then
      warn "some files failed; retrying them once"
      rc=0; py build-db || rc=$?
    fi
    if [ "$rc" = 3 ]; then
      warn "some files still failed. Run 'survivalai rebuild-db' later to retry them; continuing."
    elif [ "$rc" != 0 ]; then
      die "database build stopped (exit $rc). Re-run the installer to continue where it left off."
    fi
  fi
}

# ================================================================ 9. chat mode

phase_chat_mode() {
  info "Switching the GPU to the chat model"
  mode_chat
}

# ================================================================ 10. assistant + self-test

phase_assistant() {
  info "Creating the Survival Assistant"
  run py assistant
  info "Self-test: asking a question the library answers"
  if [ "$DRY_RUN" != 1 ] && ! py selftest; then
    warn "the self-test did not get an answer that cites the library."
    warn "Open the chat, pick Survival Assistant and ask a question. If answers don't show sources,"
    warn "open Workspace > Models > Survival Assistant and check that Survival Core and Survival"
    warn "Reference are attached and that Function Calling is set to Legacy. See docs/TROUBLESHOOTING.md."
  fi
  if [ "$DRY_RUN" != 1 ]; then
    info "Checking retrieval on a few test questions"
    py eval --quick --tag install || warn "retrieval scored low on the quick test; see 'survivalai eval'"
  fi
}

# ================================================================ 11. finish

phase_finish() {
  local u ip https host
  https="$(cfg_get HTTPS yes)"; host="$(cfg_get HOSTNAME_BASE survivalai)"
  ip="$(primary_ip)"
  u=$([ "$https" = yes ] && echo https || echo http)
  log ""
  log "${C_B}SurvivalAI is ready.${C_0}"
  log ""
  log "  Dashboard           $u://${host}.local"
  log "  Survival Assistant  $u://${host}-chat.local"
  log "  Library (Kiwix)     $u://${host}-wiki.local"
  log "  Model chat          $u://${host}-llm.local"
  log "  By IP address       http://${ip:-<this machine>}  (dashboard only)"
  log ""
  if [ "$https" = yes ]; then
    log "  HTTPS certificate: each device must trust the root certificate once."
    log "    Download it from  http://${ip:-${host}.local}/survivalai-root.crt"
    log "    On the server:    $SAI_DATA_DIR/caddy/data/caddy/pki/authorities/local/root.crt"
    log "    Steps for Windows, macOS, iPhone and Android: docs/CERTIFICATES.md"
    log ""
  fi
  log "  .local names need mDNS: built into macOS, iOS, Windows 10+, most Linux, and Android 12+."
  log ""
  log "  Config  /etc/survivalai/config.env"
  log "  Logs    $SAI_LOG_DIR/   (survivalai logs <service>)"
  log "  Data    $SAI_DATA_DIR/"
  log "  Help    survivalai help"
}
