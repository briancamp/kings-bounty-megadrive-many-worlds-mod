#!/bin/bash
# Run one phase gate's checks and print a short summary: tools/gate.sh PHASE [--quick]
# --quick skips the emulator runs that take minutes. Uses .venv/bin/python if it exists (capstone for the disassembly checks).
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
cd "$here"
phase=${1:?usage: gate.sh P0.6|P1|P2|P3|P4a|P4b|P5 [--quick]}
shift
py=python3
if [ -x .venv/bin/python ]; then
  py=.venv/bin/python
fi
case "$phase" in
  P0.6) exec "$py" tools/gate_p06.py "$@" ;;
  P1) exec "$py" tools/gate_p1.py "$@" ;;
  P2) exec "$py" tools/gate_p2.py "$@" ;;
  P3) exec "$py" tools/gate_p3.py "$@" ;;
  P4a) exec "$py" tools/gate_p4a.py "$@" ;;
  P4b) exec "$py" tools/gate_p4b.py "$@" ;;
  P5) exec "$py" tools/gate_p5.py "$@" ;;
  *) echo "no gate defined for $phase" >&2; exit 2 ;;
esac
