#!/usr/bin/env python3
"""P2 gate (first foreign continent: generated Saharia in pool slot 1): tools/gate.sh P2 [--quick]. One line per check.
--quick skips every emulator run (tour, screenshot comparison and its calibration, ClownMDEmu boot)."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import offsets  # noqa: E402
from kb.rom import Rom  # noqa: E402
import repo_scan  # noqa: E402

QUICK = "--quick" in sys.argv
PY = sys.executable
GEN = "build/gen/saharia"
ROM = "build/gen-slot1.md"
NAMES = ["continentia", "forestria", "archipelia", "saharia"]
results = []


def check(name, ok, detail=""):
  results.append(ok)
  print(f"{'PASS' if ok else 'FAIL'}  {name}{': ' + detail if detail else ''}")


def run(cmd, timeout=1800):
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
  return p.returncode, p.stdout + p.stderr


def last(out, n=1):
  lines = [ln.strip() for ln in out.strip().splitlines() if ln.strip()]
  return " / ".join(lines[-n:]) if lines else ""


def unittest_summary(out):
  m = re.search(r"Ran (\d+) tests? in [\d.]+s\s+(OK|FAILED[^\n]*)", out)
  return (m.group(1), m.group(2)) if m else ("0", "no result")


def main():
  if not (ROOT / GEN / "saharia.bin").exists():      # fresh checkout: the default seed fills build/gen/saharia first
    run(f"{PY} tools/gen_continent.py")
  code, out = run(f"{PY} tools/gen_continent.py --out build/gen/p2gate-check")
  a = [(ROOT / "build/gen/p2gate-check" / f"{n}.bin").read_bytes() for n in NAMES] if code == 0 else []
  code2, _ = run(f"{PY} tools/gen_continent.py --out build/gen/p2gate-check")
  b = [(ROOT / "build/gen/p2gate-check" / f"{n}.bin").read_bytes() for n in NAMES] if code2 == 0 else []
  stored = [(ROOT / GEN / f"{n}.bin").read_bytes() for n in NAMES] if (ROOT / GEN / "saharia.bin").exists() else []
  check("generator: default seed reruns byte-identical and equals build/gen/saharia", bool(a) and a == b == stored)

  code, out = run(f"{PY} -m unittest discover -s tests/py -p test_gensaharia.py 2>&1")
  n, verdict = unittest_summary(out)
  check("generator tests (counts, coordinates, desert/sea, seeds pass the checker)", code == 0, f"{n} tests {verdict}")

  code, out = run(f"{PY} tools/check_maps.py --dir {GEN}")
  check("checker passes the generated map set (Saharia generated + 3 originals)", code == 0, last(out))
  code, out = run(f"{PY} tools/check_maps.py --dir {GEN} --strict-edges -v | grep -c 'EDGE_TILE.*Saharia'")
  check("generated Saharia has no edge-tile mismatch even under --strict-edges", out.strip() == "0", f"{out.strip()} findings")

  code, out = run(f"{PY} build.py --size 4M gen-slot1 --out {ROM}")
  check("build gen-slot1 (4 MB, selector hook)", code == 0, last(out, 2) if code else "")
  rom = Rom((ROOT / ROM).read_bytes())
  hdr = len(rom.data) == 0x400000 and rom.u32(0x1A4) == 0x3FFFFF and rom.u16(0x18E) == rom.checksum() and rom.data[0x1B0:0x1B2] != b"RA"
  check("4 MB, header end $3FFFFF, checksum, no SRAM", hdr)
  slot = rom.data[offsets.MAP_POOL_SLOT1:offsets.MAP_POOL_SLOT1 + 4 * offsets.MAP_SIZE]
  orig = Rom.load().original
  check("slot 1 = generated Saharia + the 3 original continents; slot 0 untouched",
        slot == b"".join(stored) and stored[:3] == [orig[offsets.MAP_ROM + k * offsets.MAP_SIZE:offsets.MAP_ROM + (k + 1) * offsets.MAP_SIZE] for k in range(3)]
        and rom.data[offsets.MAP_ROM:offsets.MAP_ROM + 4 * offsets.MAP_SIZE] == orig[offsets.MAP_ROM:offsets.MAP_ROM + 4 * offsets.MAP_SIZE])
  code, out = run(f"{PY} tools/check_maps.py --rom {ROM}")
  check("checker on the maps at the original address of the ROM (slot 0 still the originals)", code == 0, last(out))

  bad = repo_scan.rom_derived_files()
  check("no ROM-derived data in git", not bad, ", ".join(bad))

  code, out = run("tools/gate.sh P1 --quick | tail -1; tools/gate.sh P0.6 --quick | tail -1")
  check("earlier gates (P1, P0.6 --quick) still pass", "5/5" in out and "6/6" in out, last(out, 2))

  if QUICK:
    print("SKIP  tour, screenshot comparison, ClownMDEmu boot (--quick)")
  else:
    code, out = run(f"{PY} tools/tour.py --rom {ROM} --plan-from {GEN} --continent 3 --name p2tour-gen --repeat 2")
    check("tour bot on the generated ROM: every Saharia town and castle on foot, rerun identical", code == 0, last(out.split('determinism')[0], 1) + " | " + (re.search(r"determinism[^\n]*", out) or [""])[0])
    code, out = run(f"{PY} -m unittest discover -s tests/py -p test_tour.py 2>&1")
    n, verdict = unittest_summary(out)
    check("tour bot calibrated on Saharia: control passes, walled-in town fails, --rom mode", code == 0, f"{n} tests {verdict}")
    code, out = run(f"{PY} tools/shot_compare.py {ROM} --maps {GEN} --continent 3 --points 60 --strict")
    check("in-game screenshots match the renderer (generated Saharia, 60 positions, strict)", code == 0, last(out, 3))
    code, out = run(f"{PY} tools/boot_smoke.py {ROM} --expect-slot1 {GEN}")
    check("ClownMDEmu boot smoke test: new game, slot-1 maps in RAM", code == 0, out.strip().splitlines()[0][:110])
    code, out = run(f"{PY} -m unittest discover -s tests/py -p test_shots.py 2>&1")
    n, verdict = unittest_summary(out)
    check("renderer comparison calibrated: originals match, altered maps mismatch", code == 0, f"{n} tests {verdict}")
  print(f"P2 gate: {sum(results)}/{len(results)} checks pass")
  sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
  main()
