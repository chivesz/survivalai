# shellcheck shell=bash
# Container control shared by the installer and the `survivalai` command.

SAI_RUN_DIR="${SAI_RUN_DIR:-$SAI_DATA_DIR/run}"

sai_compose() {
  local env_file="$SAI_RUN_DIR/.env" files="" f args=()
  if [ ! -f "$env_file" ]; then
    [ "$DRY_RUN" = 1 ] && { run docker compose -p survivalai "$@"; return 0; }
    die "missing $env_file; run the installer first"
  fi
  files="$(grep -E '^COMPOSE_FILE=' "$env_file" | cut -d= -f2-)"
  local IFS=':'
  for f in $files; do args+=(-f "$f"); done
  unset IFS
  run docker compose --env-file "$env_file" -p survivalai "${args[@]}" "$@"
}

backend() { cfg_get BACKEND cpu; }

wait_http() {
  # wait_http URL seconds label
  local url="$1" secs="${2:-300}" label="${3:-$1}" i
  [ "$DRY_RUN" = 1 ] && return 0
  for ((i = 0; i < secs; i += 3)); do
    curl -fsS -o /dev/null --max-time 5 "$url" && return 0
    sleep 3
  done
  warn "$label did not answer at $url after ${secs}s"
  return 1
}

# Build mode: chat model fully stopped (any request would auto-load it and take
# the GPU), embedding on the GPU.
mode_build() {
  sai_compose stop llama >/dev/null 2>&1 || true
  if [ "$(backend)" = cpu ]; then
    sai_compose stop embed-gpu >/dev/null 2>&1 || true
    sai_compose up -d embed
  else
    sai_compose stop embed >/dev/null 2>&1 || true
    sai_compose up -d embed-gpu
  fi
  wait_http "http://127.0.0.1:8081/health" 300 "embedding server" || true
  [ "$DRY_RUN" = 1 ] || printf 'build' >"$SAI_STATE_DIR/mode"
}

# Chat mode: embedding back on the CPU, chat model on the GPU.
mode_chat() {
  sai_compose stop embed-gpu >/dev/null 2>&1 || true
  sai_compose up -d embed reranker
  sai_compose up -d llama
  wait_http "http://127.0.0.1:8081/health" 300 "embedding server" || true
  wait_http "http://127.0.0.1:8080/health" 300 "llama.cpp" || true
  [ "$DRY_RUN" = 1 ] || printf 'chat' >"$SAI_STATE_DIR/mode"
  warm_up_model
}

# Load the default model now so the first question doesn't wait for it.
warm_up_model() {
  local name
  [ "$DRY_RUN" = 1 ] && return 0
  name="$(py model-names | F="$(cfg_get MODEL_FLAVOR stock)" "$SAI_VENV/bin/python" -c \
    'import json,sys,os; d=json.load(sys.stdin); print(d[os.environ["F"]])' 2>/dev/null)" || return 0
  [ -n "$name" ] || return 0
  log "Loading $name (the first load can take a few minutes)"
  curl -fsS -o /dev/null --max-time 900 http://127.0.0.1:8080/v1/chat/completions \
    -H 'Content-Type: application/json' \
    -d "$(printf '{"model":"%s","messages":[{"role":"user","content":"hi"}],"max_tokens":1}' "$name")" \
    || warn "the model did not answer the warm-up request; check: survivalai logs llama"
}

restart_kiwix() {
  if compgen -G "$SAI_DATA_DIR/zim/*.zim" >/dev/null; then
    sai_compose up -d --force-recreate kiwix
  fi
}
