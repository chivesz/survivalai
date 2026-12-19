#!/usr/bin/env bash
# Advertise the SurvivalAI .local names on the LAN through Avahi.
#
# Separate single-label names (survivalai-chat.local rather than
# chat.survivalai.local) because many mDNS clients only resolve single-label
# names. Re-publishes when the machine's IP address changes.
set -uo pipefail

CONFIG="${SURVIVALAI_CONFIG:-/etc/survivalai/config.env}"
DATA_DIR="$(grep -E '^DATA_DIR=' "$CONFIG" 2>/dev/null | cut -d= -f2- | tr -d "'\"")"
NAMES_FILE="${DATA_DIR:-/srv/survivalai}/run/mdns-names"

current_ip() {
  ip -4 route get 1.1.1.1 2>/dev/null | awk '{ for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit } }'
}

pids=()
stop_all() {
  for p in "${pids[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null; done
  pids=()
}
trap 'stop_all; exit 0' TERM INT

host_name="$(hostname -s).local"
while :; do
  ip="$(current_ip)"
  if [ -z "$ip" ]; then sleep 10; continue; fi
  stop_all
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    # The machine's own hostname is already published by avahi-daemon.
    [ "$name" = "$host_name" ] && continue
    avahi-publish --address --no-reverse "$name" "$ip" &
    pids+=("$!")
    echo "published $name -> $ip"
  done <"$NAMES_FILE"
  while [ "$(current_ip)" = "$ip" ]; do
    sleep 30
    for p in "${pids[@]}"; do kill -0 "$p" 2>/dev/null || { echo "publisher exited; restarting"; break 2; }; done
  done
done
