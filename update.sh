#!/usr/bin/env bash
# Update SurvivalAI.
#
#   sudo survivalai update               code, Python packages, container images
#   sudo survivalai update --library     also fetch newer ZIM versions (Kiwix shows them at once)
#   sudo survivalai update --rebuild-db  wipe and rebuild the database from the current library
#
# A library refresh does not touch the database by default: rebuilding takes
# hours, and searches keep working from the older text meanwhile. Run
# --rebuild-db when convenient (it can be combined with --library).
set -Eeuo pipefail

SAI_REPO="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
export SAI_REPO
# shellcheck source=installer/lib/common.sh
. "$SAI_REPO/installer/lib/common.sh"
[ -f "$SAI_CONFIG" ] || die "SurvivalAI is not installed ($SAI_CONFIG missing)"
SAI_DATA_DIR="$(cfg_get DATA_DIR "$SAI_DATA_DIR")"
SAI_RUN_DIR="$SAI_DATA_DIR/run"
export SURVIVALAI_CONFIG="$SAI_CONFIG"
# shellcheck source=installer/lib/detect.sh
. "$SAI_REPO/installer/lib/detect.sh"
# shellcheck source=installer/lib/services.sh
. "$SAI_REPO/installer/lib/services.sh"

LIBRARY=0; REBUILD=0
for a in "$@"; do
  case "$a" in
    --library) LIBRARY=1 ;;
    --rebuild-db) REBUILD=1 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) die "unknown option $a" ;;
  esac
done
[ "$(id -u)" = 0 ] || die "run with sudo"
start_logging

info "Updating SurvivalAI code"
if [ -d "$SAI_REPO/.git" ]; then
  git -C "$SAI_REPO" pull --ff-only || warn "could not fast-forward the repo; local changes? Continuing with the current code."
fi
"$SAI_VENV/bin/pip" install -q -r "$SAI_REPO/scripts/requirements.txt"
for unit in "$SAI_REPO"/systemd/*.service; do
  install -m 0644 "$unit" /etc/systemd/system/
done
sed -i "s#@SAI_REPO@#$SAI_REPO#g" /etc/systemd/system/survivalai-stats.service /etc/systemd/system/survivalai-mdns.service
systemctl daemon-reload

if [ "$LIBRARY" = 1 ]; then
  set_task "Updating the library"
  info "Checking for newer library versions"
  py resolve
  py download
  py prune-zims
fi

info "Regenerating settings"
[ -n "$(cfg_get PG_PASSWORD)" ] || cfg_set PG_PASSWORD "$(openssl rand -hex 24)"
py render --model-files "$(py model-files)"

info "Updating container images"
sai_compose pull
mkdir -p "$SAI_DATA_DIR/postgres"
sai_compose up -d postgres reranker
sai_compose up -d --force-recreate caddy open-webui
restart_kiwix
systemctl restart survivalai-stats survivalai-mdns

if [ "$REBUILD" = 1 ]; then
  set_task "Rebuilding the database"
  info "Rebuilding the database from scratch"
  py reset-db --text
  py extract
  restart_kiwix
  mode_build
  rc=0; py build-db || rc=$?
  [ "$rc" = 0 ] || warn "some files failed; run 'sudo survivalai rebuild-db' to retry them"
fi

# Return to whatever mode the system was in (chat unless a build was running).
if [ "$(cat "$SAI_STATE_DIR/mode" 2>/dev/null)" = build ] && [ "$REBUILD" = 0 ]; then
  mode_build
else
  mode_chat
  py assistant || warn "could not refresh the Survival Assistant model"
fi
set_task ""
ok "update finished"
