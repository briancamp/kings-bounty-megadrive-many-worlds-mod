#!/bin/bash
# Run MAME's Genesis driver with no window, no full-screen takeover, no sound and no input capture.
# Usage: tools/mame-headless.sh ROM SECONDS [LUA_SCRIPT] [extra mame args...]
# MAME's own files (cfg, nvram, snapshots) go to build/mame/.

set -euo pipefail

if [ $# -lt 2 ]; then
  echo "usage: $0 ROM SECONDS [LUA_SCRIPT] [extra mame args...]" >&2
  exit 2
fi

rom=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
seconds=$2
shift 2
script_args=()
if [ $# -gt 0 ] && [ "${1##*.}" = "lua" ]; then
  script_args=(-autoboot_script "$(cd "$(dirname "$1")" && pwd)/$(basename "$1")")
  shift
fi

work_dir=$(cd "$(dirname "$0")/.." && pwd)/build/mame
mkdir -p "$work_dir"
cd "$work_dir"

# SDL's dummy drivers stop MAME from opening any window or taking over the display.
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy exec mame genesis -cart "$rom" \
  -window -nomaximize -video none -sound none \
  -keyboardprovider none -mouseprovider none -joystickprovider none -uifontprovider none \
  -nothrottle -seconds_to_run "$seconds" -skip_gameinfo \
  -nvram_directory nv -cfg_directory cfg -snapshot_directory snap \
  ${script_args[@]+"${script_args[@]}"} "$@"
