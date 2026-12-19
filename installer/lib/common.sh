# shellcheck shell=bash
# Shared helpers for the SurvivalAI installer: logging, prompts, config, state.

SAI_CONFIG="${SAI_CONFIG:-/etc/survivalai/config.env}"
SAI_LOG_DIR="${SAI_LOG_DIR:-/var/log/survivalai}"
SAI_STATE_DIR="${SAI_STATE_DIR:-/var/lib/survivalai}"
SAI_DATA_DIR="${SAI_DATA_DIR:-/srv/survivalai}"
SAI_VENV="${SAI_VENV:-${SAI_REPO}/.venv}"
DRY_RUN="${DRY_RUN:-0}"
ASSUME_YES="${ASSUME_YES:-0}"

if [ -t 1 ]; then
  C_B=$'\e[1m'; C_DIM=$'\e[2m'; C_G=$'\e[32m'; C_Y=$'\e[33m'; C_R=$'\e[31m'; C_0=$'\e[0m'
else
  C_B=""; C_DIM=""; C_G=""; C_Y=""; C_R=""; C_0=""
fi

ts() { date '+%Y-%m-%d %H:%M:%S'; }

log()  { printf '%s\n' "$*"; }
info() { printf '%s==>%s %s\n' "$C_B" "$C_0" "$*"; }
ok()   { printf '%s  ok%s %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%swarning:%s %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%serror:%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

# Mirror all output into the install log, keeping the terminal interactive.
start_logging() {
  mkdir -p "$SAI_LOG_DIR"
  SAI_INSTALL_LOG="$SAI_LOG_DIR/install.log"
  printf '\n===== install run %s =====\n' "$(ts)" >>"$SAI_INSTALL_LOG"
  exec > >(tee -a "$SAI_INSTALL_LOG") 2>&1
}

# Run a command that changes the system. Printed and skipped in dry-run mode.
run() {
  if [ "$DRY_RUN" = 1 ]; then
    printf '%s[dry-run]%s %s\n' "$C_DIM" "$C_0" "$*"
    return 0
  fi
  "$@"
}

# ---------------------------------------------------------------- prompts
# All prompts read from the terminal, not stdin, so `curl ... | sudo bash`
# still works. In non-interactive mode the default is taken.

_tty_available() { [ "$ASSUME_YES" != 1 ] && [ -r /dev/tty ] && { : </dev/tty; } 2>/dev/null; }

# Print to the terminal when there is one (so menus show even when stdout is
# captured), otherwise to stdout.
say() {
  if { : >/dev/tty; } 2>/dev/null; then printf '%s\n' "$*" >/dev/tty; else printf '%s\n' "$*"; fi
}

# ask VAR "Question" "default"
ask() {
  local __var="$1" __q="$2" __def="${3:-}" __ans=""
  if _tty_available; then
    if [ -n "$__def" ]; then
      printf '%s [%s]: ' "$__q" "$__def" >/dev/tty
    else
      printf '%s: ' "$__q" >/dev/tty
    fi
    IFS= read -r __ans </dev/tty || true
  fi
  [ -z "$__ans" ] && __ans="$__def"
  printf -v "$__var" '%s' "$__ans"
}

# ask_secret VAR "Question"  (no echo; never logged)
ask_secret() {
  local __var="$1" __q="$2" __ans=""
  if _tty_available; then
    printf '%s: ' "$__q" >/dev/tty
    IFS= read -rs __ans </dev/tty || true
    printf '\n' >/dev/tty
  fi
  printf -v "$__var" '%s' "$__ans"
}

# confirm "Question" [default y|n]  -> returns 0 for yes
confirm() {
  local q="$1" def="${2:-y}" ans
  [ "$ASSUME_YES" = 1 ] && { [ "$def" = y ]; return; }
  ask ans "$q (y/n)" "$def"
  case "$ans" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

# choose VAR "Question" default option1 option2 ...  (numbered menu)
choose() {
  local __var="$1" __q="$2" __def="$3"; shift 3
  local i=1 opt __pick
  say "$__q"
  for opt in "$@"; do
    say "  $i) $opt"
    i=$((i + 1))
  done
  while :; do
    ask __pick "Choose 1-$#" "$__def"
    if [[ "$__pick" =~ ^[0-9]+$ ]] && [ "$__pick" -ge 1 ] && [ "$__pick" -le $# ]; then
      printf -v "$__var" '%s' "$__pick"
      return 0
    fi
    _tty_available || die "invalid default choice '$__def' for: $__q"
    printf 'Please enter a number from 1 to %d.\n' "$#" >/dev/tty
  done
}

# ---------------------------------------------------------------- config

cfg_get() {
  local key="$1" def="${2:-}" line val
  if [ -f "$SAI_CONFIG" ]; then
    line="$(grep -E "^${key}=" "$SAI_CONFIG" | tail -n1 || true)"
    if [ -n "$line" ]; then
      val="${line#*=}"
      # Values are written with printf %q; eval only that quoted literal.
      eval "val=$val"
      printf '%s' "$val"
      return 0
    fi
  fi
  printf '%s' "$def"
}

cfg_set() {
  local key="$1" val="$2" tmp
  mkdir -p "$(dirname "$SAI_CONFIG")"
  touch "$SAI_CONFIG"
  chmod 600 "$SAI_CONFIG"
  tmp="$(mktemp "${SAI_CONFIG}.XXXX")"
  grep -vE "^${key}=" "$SAI_CONFIG" >"$tmp" || true
  printf '%s=%q\n' "$key" "$val" >>"$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$SAI_CONFIG"
}

# ---------------------------------------------------------------- state

step_done() { [ -f "$SAI_STATE_DIR/steps/$1.done" ]; }
mark_done() { mkdir -p "$SAI_STATE_DIR/steps"; date '+%s' >"$SAI_STATE_DIR/steps/$1.done"; }
clear_step() { rm -f "$SAI_STATE_DIR/steps/$1.done"; }

# step NAME "Description" function
step() {
  local name="$1" desc="$2" fn="$3"
  if step_done "$name" && [ "${REDO_STEP:-}" != "$name" ]; then
    printf '%s  skip%s %s (already done)\n' "$C_DIM" "$C_0" "$desc"
    return 0
  fi
  info "$desc"
  set_task "$desc"
  "$fn"
  [ "$DRY_RUN" = 1 ] || mark_done "$name"
  set_task ""
}

# The dashboard footer shows the running task.
set_task() {
  [ "$DRY_RUN" = 1 ] && return 0
  mkdir -p "$SAI_STATE_DIR"
  printf '%s' "$1" >"$SAI_STATE_DIR/current_task"
}

# Python helper package, run from the repo's virtualenv.
py() {
  PYTHONPATH="$SAI_REPO/scripts" "$SAI_VENV/bin/python" -m survivalai "$@"
}

json_get() {
  # json_get '<json>' 'python expression on d'
  "$SAI_VENV/bin/python" -c 'import json,sys; d=json.loads(sys.argv[1]); print(eval(sys.argv[2]))' "$1" "$2"
}
