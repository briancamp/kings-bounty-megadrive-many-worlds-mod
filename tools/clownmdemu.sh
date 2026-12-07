#!/bin/bash
# Run a ROM through the headless ClownMDEmu harness with a step file.
# Usage: tools/clownmdemu.sh ROM STEPFILE   (snapshots: build/clownmdemu/snap/NAME.png)
set -e
root="$(cd "$(dirname "$0")/.." && pwd)"
core_url="https://github.com/Clownacy/clownmdemu-frontend"
core_commit="1199162d2b4c1d7559ed2747dd53266f4f2cd7ea"
src="$root/build/clownmdemu/src"
bin="$root/build/clownmdemu/clownmdemu-harness"

if [ $# -lt 2 ]; then
  echo "usage: $0 ROM STEPFILE" >&2
  exit 2
fi
if [ ! -d "$src/common/core" ]; then
  mkdir -p "$root/build/clownmdemu"
  git clone --recursive "$core_url" "$src"
  git -C "$src" checkout "$core_commit"
  git -C "$src" submodule update --init --recursive
fi
make -s -C "$root/tools/clownmdemu" 2>&1 | tail -20
cd "$root"
exec "$bin" "$1" "$2" build/clownmdemu
