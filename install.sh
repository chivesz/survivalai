#!/usr/bin/env bash
# SurvivalAI bootstrapper.
#
#   curl -fsSL https://raw.githubusercontent.com/chivesz/survivalai/main/install.sh | sudo bash
#
# Options go after "-s --", for example an unattended install:
#   curl -fsSL .../install.sh | sudo bash -s -- --yes --preset essentials
#
# Clones (or updates) the repository into /opt/survivalai and runs the real
# installer from there. Everything is wrapped in a function so a partial
# download of this script can't run half a command.
set -euo pipefail

main() {
  local repo_url="${SURVIVALAI_REPO_URL:-https://github.com/chivesz/survivalai.git}"
  local branch="${SURVIVALAI_BRANCH:-main}"
  local dest="${SURVIVALAI_DIR:-/opt/survivalai}"

  if [ "$(id -u)" != 0 ]; then
    echo "Please run as root, for example:" >&2
    echo "  curl -fsSL https://raw.githubusercontent.com/chivesz/survivalai/main/install.sh | sudo bash" >&2
    exit 1
  fi
  if ! grep -qi '^ID=ubuntu' /etc/os-release 2>/dev/null; then
    echo "warning: SurvivalAI v1 supports Ubuntu LTS only; the installer will check the version." >&2
  fi

  if ! command -v git >/dev/null 2>&1; then
    echo "==> Installing git"
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends git ca-certificates
  fi

  if [ -d "$dest/.git" ]; then
    echo "==> Updating $dest"
    git -C "$dest" fetch --quiet origin "$branch"
    git -C "$dest" checkout --quiet "$branch"
    git -C "$dest" reset --quiet --hard "origin/$branch"
  else
    echo "==> Downloading SurvivalAI into $dest"
    git clone --quiet --branch "$branch" --depth 1 "$repo_url" "$dest"
  fi

  # Piped installs have the script on stdin; give the installer the terminal.
  if [ -r /dev/tty ] && { : </dev/tty; } 2>/dev/null; then
    exec "$dest/installer/survivalai-install" "$@" </dev/tty
  else
    exec "$dest/installer/survivalai-install" "$@"
  fi
}

main "$@"
