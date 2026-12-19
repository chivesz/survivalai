#!/usr/bin/env bash
# Remove SurvivalAI: containers, images, services, config, logs and data.
#
#   sudo survivalai uninstall                 asks before deleting anything
#   sudo survivalai uninstall --keep-downloads  keep models, ZIMs and PDFs
#   sudo survivalai uninstall --yes           no questions (deletes everything)
#
# Docker, Avahi and the NVIDIA driver/toolkit are left installed; other
# software may use them.
set -Eeuo pipefail

SAI_REPO="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
export SAI_REPO
# shellcheck source=installer/lib/common.sh
. "$SAI_REPO/installer/lib/common.sh"

KEEP=0
for a in "$@"; do
  case "$a" in
    --keep-downloads) KEEP=1 ;;
    --yes|-y) ASSUME_YES=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) die "unknown option $a" ;;
  esac
done
[ "$(id -u)" = 0 ] || die "run with sudo"

if [ -f "$SAI_CONFIG" ]; then
  SAI_DATA_DIR="$(cfg_get DATA_DIR "$SAI_DATA_DIR")"
  SAI_LOG_DIR="$(cfg_get LOG_DIR "$SAI_LOG_DIR")"
  SAI_STATE_DIR="$(cfg_get STATE_DIR "$SAI_STATE_DIR")"
fi
SAI_RUN_DIR="$SAI_DATA_DIR/run"

log "This removes SurvivalAI from this machine:"
log "  containers and images, the survivalai services and command,"
log "  /etc/survivalai, $SAI_LOG_DIR, $SAI_STATE_DIR"
if [ "$KEEP" = 1 ]; then
  log "  $SAI_DATA_DIR except the downloads (models/, zim/, pdf/ are kept)"
else
  log "  $SAI_DATA_DIR including the downloaded model and library"
  if [ "$ASSUME_YES" != 1 ] && confirm "Keep the downloads (model, ZIMs, PDFs) so a reinstall skips them?" y; then
    KEEP=1
  fi
fi
confirm "Remove SurvivalAI now?" n || { log "Nothing removed."; exit 0; }

info "Stopping services"
systemctl disable --now survivalai-stats.service survivalai-mdns.service survivalai-resume.service 2>/dev/null || true
rm -f /etc/systemd/system/survivalai-*.service /etc/systemd/system/survivalai-*.timer
systemctl daemon-reload

info "Removing containers and images"
if [ -f "$SAI_RUN_DIR/.env" ]; then
  # shellcheck source=installer/lib/services.sh
  . "$SAI_REPO/installer/lib/services.sh"
  sai_compose down --rmi all --volumes --remove-orphans || warn "docker compose down reported errors"
else
  docker ps -aq --filter name=survivalai- | xargs -r docker rm -f
fi

info "Removing files"
rm -f /usr/local/bin/survivalai
rm -rf /etc/survivalai "$SAI_LOG_DIR" "$SAI_STATE_DIR"
if [ "$KEEP" = 1 ]; then
  find "$SAI_DATA_DIR" -mindepth 1 -maxdepth 1 \
    ! -name models ! -name zim ! -name pdf -exec rm -rf {} +
  ok "kept downloads in $SAI_DATA_DIR (models, zim, pdf)"
else
  rm -rf "$SAI_DATA_DIR"
fi

if [ "$SAI_REPO" = /opt/survivalai ]; then
  rm -rf /opt/survivalai
fi
ok "SurvivalAI removed. Docker and Avahi are still installed (apt remove them if unused)."
