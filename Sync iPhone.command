#!/bin/bash
# Open this file from Finder after installing the sync extra.
set -euo pipefail
cd "$(dirname "$0")"

show_help() {
  printf '%s\n' "$1" >&2
  if [ -t 0 ]; then
    read -r -p 'Press Return to close. ' _ || true
  fi
  exit 1
}

[ -x .venv/bin/healthrelay ] && .venv/bin/python -I -c 'import healthrelay.receiver' 2>/dev/null \
  || show_help 'In this folder, run uv sync --locked --extra sync first.'

wifi=$(/usr/sbin/networksetup -listallhardwareports | awk '/^Hardware Port: (Wi-Fi|AirPort)$/ {getline; print $2}') || wifi=''
[ -n "$wifi" ] || show_help 'Wi-Fi was not found. Use the manual receiver command in README.md.'
ip=$(/usr/sbin/ipconfig getifaddr "$wifi") || ip=''
[ -n "$ip" ] || show_help 'Connect your Mac and iPhone to the same private Wi-Fi, then try again.'

printf '%s\n' 'Open HealthRelay on your iPhone. Tap Pair with Mac or Use a new code.' \
  'Scan the code, check the IP address, then tap Sync now.' \
  'Leave this window open while syncing. Control+C stops the receiver.' ''
exec .venv/bin/healthrelay receive --host "$ip"
