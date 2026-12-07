#!/usr/bin/env python3
"""P0.6 gate (selector spike): tools/gate.sh P0.6 [--quick]. One line per check, at most ~20 lines.
--quick skips every emulator run (golden equivalence, slot-1 loads)."""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import offsets  # noqa: E402
from kb.patches import selector_code  # noqa: E402
from kb.rom import Rom  # noqa: E402
import check_slot1  # noqa: E402
import repo_scan  # noqa: E402

QUICK = "--quick" in sys.argv
PY = sys.executable
results = []


def check(name, ok, detail=""):
  results.append(ok)
  print(f"{'PASS' if ok else 'FAIL'}  {name}{': ' + detail if detail else ''}")


def run(cmd, timeout=900):
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
  return p.returncode, p.stdout + p.stderr


def build(name, patch):
  code, out = run(f"{PY} build.py --size 4M {patch} --out build/{name}.md")
  return code == 0, out


def keep_snap(src, dest):
  """Copy a run's screenshot to a stable name in build/ (the snap folder is shared between runs)."""
  if Path(src).exists():
    shutil.copy(src, ROOT / dest)


def slot1_run(label, cmd, dump, rom_orig):
  """Run an emulator command that writes `dump`, then check the dump for slot 1."""
  Path(dump).unlink(missing_ok=True)
  code, out = run(cmd)
  if not Path(dump).exists():
    check(label, False, "no dump written: " + out.strip()[-120:])
    return
  ok, line = check_slot1.check(Path(dump).read_bytes(), rom_orig)
  check(label, ok, line.split(";")[0] + "; " + line.split("; ")[-1])


def main():
  orig = Rom.load().original
  ok_all = True
  for name, patch in [("selector", "selector"), ("selector-slot1", "selector-slot1")]:
    ok, out = build(name, patch)
    ok_all = ok_all and ok
    if not ok:
      print(out[-300:])
  check("builds succeed (hook, free-ROM and pad asserts run inside the patch)", ok_all)

  headers = []
  for name in ("selector", "selector-slot1"):
    r = Rom((ROOT / f"build/{name}.md").read_bytes())
    headers.append(len(r.data) == 0x400000 and r.u32(0x1A4) == 0x3FFFFF and r.u16(0x18E) == r.checksum()
                   and r.data[0x1B0:0x1B2] != b"RA")
  check("4 MB, header end $3FFFFF, checksum, no SRAM (both ROMs)", all(headers))

  code, out = run(f"{PY} tools/disasm_patched.py build/selector.md")
  has_jsr = "275a:\t4eb9 0007 fa80" in out and "jsr 0x7fa80" in out
  has_rts = out.count("rts") >= 1 and "; selector routine 0x7fa80-" in out
  check("disasm_patched shows jsr $7FA80 at $275A and the routine", code == 0 and has_jsr and has_rts, "build/disasm/patched.txt")

  n = len(selector_code())
  lo, hi = offsets.SELECTOR_ORG, offsets.SELECTOR_ORG + n
  free = set(orig[lo:hi]) == {0xFF} and offsets.FREE_ROM[0] <= lo and hi - 1 <= offsets.FREE_ROM[1]
  slot = Rom((ROOT / "build/selector.md").read_bytes()).data
  pad_free = len(orig) <= offsets.MAP_POOL_SLOT1  # slot 1 lies above the original ROM: padding by construction
  check("routine range free (0xFF, inside FREE_ROM) and slot 1 in the pad", free and pad_free,
        f"{lo:#x}-{hi - 1:#x}, {n} bytes; slot 1 {offsets.MAP_POOL_SLOT1:#x}-{offsets.MAP_POOL_SLOT1 + 0x3FFF:#x}")

  code, out = run(f"{PY} tools/sync_engine_doc.py --check")
  check("engine.md generated tables in sync", code == 0, out.strip().splitlines()[-1])
  bad = repo_scan.rom_derived_files()
  check("no ROM-derived data in git", not bad, ", ".join(bad))

  if QUICK:
    print("SKIP  golden equivalence, RAM slot byte write check, slot 1 in MAME and ClownMDEmu (--quick)")
  else:
    code, out = run(f"{PY} tools/golden.py", timeout=1200)
    lines = out.splitlines()
    golden = [l for l in lines if l.startswith("PASS  golden:")]
    check("golden equivalence + calibrations (determinism, seeds differ, negative control)", code == 0,
          f"{len(golden)} golden lines pass; details build/golden/result.json" if code == 0 else
          "; ".join(l[:100] for l in lines if l.startswith("FAIL"))[:200])
    check("game never writes RAM slot byte $FF5624", any(l.startswith("PASS  game never wrote") for l in lines))
    slot1_run("slot 1 in MAME: selector ROM, poke $FF5624=1 before new game",
              f"KB_STEPS={ROOT}/tests/mame/slot1-poke.steps tools/mame-headless.sh build/selector.md 100 tests/mame/harness.lua",
              ROOT / "build/mame/slot1.bin", orig)
    keep_snap(ROOT / "build/mame/snap/slot1-west.png", "build/slot1-mame-poke.png")
    slot1_run("slot 1 in MAME: selector-slot1 ROM, no poke",
              f"KB_STEPS={ROOT}/tests/mame/slot1.steps tools/mame-headless.sh build/selector-slot1.md 100 tests/mame/harness.lua",
              ROOT / "build/mame/slot1.bin", orig)
    keep_snap(ROOT / "build/mame/snap/slot1-west.png", "build/slot1-mame.png")
    slot1_run("slot 1 in ClownMDEmu: selector-slot1 ROM",
              "tools/clownmdemu.sh build/selector-slot1.md tests/mame/slot1.steps",
              ROOT / "build/clownmdemu/slot1.bin", orig)
    keep_snap(ROOT / "build/clownmdemu/snap/slot1-west.png", "build/slot1-clown.png")
    print("      screenshots (hero at (9,4), pond where the woods were at (7,5)-(8,6)): build/slot1-{mame-poke,mame,clown}.png")
  print(f"P0.6 gate: {sum(results)}/{len(results)} checks pass")
  sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
  main()
