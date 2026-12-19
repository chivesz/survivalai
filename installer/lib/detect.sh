# shellcheck shell=bash
# shellcheck disable=SC2034  # variables are used by the scripts that source this file
# Hardware and OS detection. Sets HW_* and OS_* variables; changes nothing.

detect_os() {
  OS_ID=""; OS_VERSION=""; OS_CODENAME=""; OS_PRETTY=""
  if [ -r "${SAI_OS_RELEASE:-/etc/os-release}" ]; then
    # shellcheck disable=SC1090
    . "${SAI_OS_RELEASE:-/etc/os-release}"
    OS_ID="${ID:-}"; OS_VERSION="${VERSION_ID:-}"
    OS_CODENAME="${VERSION_CODENAME:-}"; OS_PRETTY="${PRETTY_NAME:-}"
  fi
}

os_supported() {
  [ "$OS_ID" = ubuntu ] || return 1
  case "$OS_VERSION" in 22.04|24.04|26.04) return 0 ;; *) return 1 ;; esac
}

_gb() { awk -v kb="$1" 'BEGIN { printf "%.1f", kb / 1048576 }'; }

detect_hw() {
  HW_CPU="$(awk -F: '/^model name/ { sub(/^ +/, "", $2); print $2; exit }' /proc/cpuinfo 2>/dev/null)"
  HW_THREADS="$(nproc 2>/dev/null || echo 1)"
  HW_RAM_GB="$(_gb "$(awk '/^MemTotal:/ { print $2 }' "${SAI_PROC_MEMINFO:-/proc/meminfo}")")"

  HW_NVIDIA=0; HW_NVIDIA_DRIVER=0; HW_AMD=0; HW_AMD_KFD=0
  HW_GPU_NAME=""; HW_VRAM_GB=0

  # NVIDIA: PCI vendor 10de with a display class.
  if lspci -nn 2>/dev/null | grep -Ei 'vga|3d|display' | grep -qi '\[10de:'; then
    HW_NVIDIA=1
    HW_GPU_NAME="$(lspci 2>/dev/null | grep -Ei 'vga|3d|display' | grep -i nvidia | head -n1 | sed 's/^[^:]*: //')"
  fi
  if command -v nvidia-smi >/dev/null 2>&1; then
    local line
    line="$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits 2>/dev/null | head -n1)"
    if [ -n "$line" ]; then
      HW_NVIDIA=1; HW_NVIDIA_DRIVER=1
      HW_GPU_NAME="$(printf '%s' "$line" | cut -d, -f1 | sed 's/^ *//; s/ *$//')"
      HW_VRAM_GB="$(awk -v mb="$(printf '%s' "$line" | cut -d, -f2)" 'BEGIN { printf "%.1f", mb / 1024 }')"
    fi
  fi

  # AMD: amdgpu exposes VRAM size in sysfs. Skip APUs with a tiny carve-out.
  if [ "$HW_NVIDIA" = 0 ]; then
    local dev vram best=0 bestdev=""
    for dev in "${SAI_SYS_DRM:-/sys/class/drm}"/card*/device; do
      [ -r "$dev/vendor" ] || continue
      [ "$(cat "$dev/vendor")" = 0x1002 ] || continue
      [ -r "$dev/mem_info_vram_total" ] || continue
      vram="$(cat "$dev/mem_info_vram_total")"
      if [ "$vram" -gt "$best" ]; then best="$vram"; bestdev="$dev"; fi
    done
    if [ "$best" -ge $((2 * 1024 * 1024 * 1024)) ]; then
      HW_AMD=1
      HW_VRAM_GB="$(awk -v b="$best" 'BEGIN { printf "%.1f", b / 1073741824 }')"
      HW_GPU_NAME="$(cat "$bestdev/product_name" 2>/dev/null || true)"
      [ -n "$HW_GPU_NAME" ] || HW_GPU_NAME="$(lspci 2>/dev/null | grep -Ei 'vga|3d|display' | grep -Ei 'amd|ati' | head -n1 | sed 's/^[^:]*: //')"
      [ -e /dev/kfd ] && HW_AMD_KFD=1
    fi
  fi

  if [ "$HW_NVIDIA" = 1 ]; then HW_SUGGESTED=nvidia
  elif [ "$HW_AMD" = 1 ]; then HW_SUGGESTED=amd
  else HW_SUGGESTED=cpu
  fi
}

free_gb_at() {
  local p="$1"
  while [ ! -d "$p" ]; do p="$(dirname "$p")"; done
  df -Pk "$p" | awk 'NR == 2 { printf "%.1f", $4 / 1048576 }'
}

secure_boot_enabled() {
  command -v mokutil >/dev/null 2>&1 && mokutil --sb-state 2>/dev/null | grep -qi 'SecureBoot enabled'
}

primary_ip() {
  { ip -4 route get 1.1.1.1 2>/dev/null || true; } | awk '{ for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit } }'
}
