#!/usr/bin/env python3
"""Golden equivalence (P0.6): slot 0 of the selector ROM must play byte-identically to the unpatched game.

  python3 tools/golden.py [--hv 1234,0000,5A5A] [--json build/golden.json]

Builds base.md (unpatched), selector.md (RAM slot byte left at 0) and selector-ref.md (the same hook reading a ROM
zero byte: identical cycle count, always slot 0), and runs them through tests/mame/golden.steps with the timing inputs
pinned (tests/mame/golden.lua: VDP H/V counter inside Random and monster movement, frame counter inside Random).
Pass = (1) unpatched vs selector: every differing byte, at every checkpoint, lies in the dead stack: below the stack pointer of
both runs and above STACK_FLOOR; the hook adds ~70 cycles, which moves where interrupts leave stale stack frames; (2) those bytes
are the same set as unpatched vs selector-ref (so they come from timing, not slot logic); (3) whole-RAM byte equality
of selector and selector-ref at every checkpoint.
Calibrations: unpatched run twice is identical, different KB_HV give different world seeds, and the selector-slot1
ROM must differ in map RAM (negative control).
Exit status 0 only if every check passes. Details: build/golden/*.txt, dumps in build/mame/golden/RUN/.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
MAP_FIRST, MAP_LAST = 0xFF9C52, 0xFFDC51
# Dead stack = [STACK_FLOOR, SP at the dump). STACK_FLOOR is one above the top of the measured-unused RAM
# (docs/engine.md, Free ROM and RAM: unused up to $FF87B8 in 9 RAM-use runs), so the stack never went lower;
# game variables below it can never count as dead stack.
STACK_FLOOR = 0xFF87B9
CHECKPOINTS = ["g0-newgame", "g1-walk", "g2-menu", "g3-days"]
DUMPS = ROOT / "build/mame/golden"


def sh(cmd, **kw):
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, **kw)
  return p.returncode, p.stdout + p.stderr


def build():
  for name, args in [("base", "--base-only"), ("selector", "--size 4M selector"), ("selector-ref", "--size 4M selector-ref"),
                     ("selector-slot1", "--size 4M selector-slot1")]:
    code, out = sh(f"{PY} build.py {args} --out build/{name}.md")
    if code:
      raise SystemExit(f"build {name} failed:\n{out}")


def run(rom, hv, tag, full=True):
  """Run one emulation; return dict(dumps={checkpoint: bytes}, seed, days, pinned, slot_writes, log)."""
  steps = (ROOT / "tests/mame/golden.steps").read_text().replace("golden/", f"golden/{tag}/")
  step_file = ROOT / f"build/golden/{tag}.steps"
  step_file.parent.mkdir(parents=True, exist_ok=True)
  step_file.write_text(steps)
  (DUMPS / tag).mkdir(parents=True, exist_ok=True)
  env = f"KB_HV={hv} KB_EXTRA={ROOT}/tests/mame/golden.lua KB_STEPS={step_file}"
  if full:   # pin every timing input: frame counter and monster-movement H/V reads, besides H/V inside Random
    env += f" KB_PIN_FRAME={hv} KB_PIN_WANDER=1"
  code, out = sh(f"{env} tools/mame-headless.sh {rom} 100 tests/mame/harness.lua", timeout=300)
  (ROOT / f"build/golden/{tag}.txt").write_text(out)
  dumps = {c: (DUMPS / tag / f"{c}.bin").read_bytes() for c in CHECKPOINTS if (DUMPS / tag / f"{c}.bin").exists()}
  seed = re.search(r"peek16\tFFFF3E\t(\w+)", out)
  pinned = re.search(r"GOLDEN-HV n=(\d+) slot_writes=(\d+)", out)
  bad = [l for l in out.splitlines() if "TIMEOUT" in l or "SETTLE-FAILED" in l]
  sp = {m.group(1): int(m.group(2), 16) for m in re.finditer(r"dumpram\t\S*/([\w-]+)\.bin\tframe\t\d+\tsp\t(\w+)", out)}
  return {"dumps": dumps, "sp": sp, "seed": seed.group(1) if seed else None, "pinned": int(pinned.group(1)) if pinned else 0,
          "slot_writes": int(pinned.group(2)) if pinned else -1, "problems": bad, "rc": code}


def diff(a, b):
  """Addresses (0xFF0000 | offset) where two RAM dumps differ."""
  return [0xFF0000 + i for i in range(min(len(a), len(b))) if a[i] != b[i]]


def compare(ref, cand, map_only=False):
  """List of (checkpoint, count, first addresses) for dumps that differ."""
  out = []
  for c in CHECKPOINTS:
    d = diff(ref["dumps"].get(c, b""), cand["dumps"].get(c, b"\0"))
    if map_only:
      d = [a for a in d if MAP_FIRST <= a <= MAP_LAST]
    if d or c not in ref["dumps"] or c not in cand["dumps"]:
      out.append((c, len(d), [f"{a:06X}" for a in d[:6]]))
  return out


def live_diffs(ref, cand):
  """Differing addresses outside the dead stack [STACK_FLOOR, lower of the two SPs) at each checkpoint."""
  out = []
  for c in CHECKPOINTS:
    sp = min(ref["sp"].get(c, 0), cand["sp"].get(c, 0))
    if not sp:
      out.append((c, "no SP recorded"))
      continue
    out += [(c, f"{a:06X} (SP {sp:06X})") for a in diff(ref["dumps"].get(c, b""), cand["dumps"].get(c, b"\0")) if not STACK_FLOOR <= a < sp]
  return out


def diff_set(ref, cand):
  return {a for c in CHECKPOINTS for a in diff(ref["dumps"].get(c, b""), cand["dumps"].get(c, b"\0"))}


def fmt(d):
  return "; ".join(f"{c}: {n} bytes, first {a}" for c, n, a in d)


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--hv", default="1234,0000,5A5A", help="comma-separated hex H/V values to pin")
  ap.add_argument("--json", type=Path, default=ROOT / "build/golden/result.json")
  args = ap.parse_args()
  hvs = args.hv.split(",")
  build()
  ok, lines = True, []

  def report(name, passed, detail=""):
    nonlocal ok
    ok = ok and passed
    lines.append(f"{'PASS' if passed else 'FAIL'}  {name}{': ' + detail if detail else ''}")

  runs = {}
  for hv in hvs:
    for key, rom in [("ref", "base"), ("tref", "selector-ref"), ("sel", "selector")]:
      runs[(key, hv)] = run(f"build/{rom}.md", hv, f"{key}-{hv}")
  h0 = hvs[0]
  runs[("ref2", h0)] = run("build/base.md", h0, f"ref2-{h0}")
  runs[("slot1", h0)] = run("build/selector-slot1.md", h0, f"slot1-{h0}")
  runs[("ref-hvonly", h0)] = run("build/base.md", h0, f"ref-hvonly-{h0}", full=False)
  runs[("sel-hvonly", h0)] = run("build/selector.md", h0, f"sel-hvonly-{h0}", full=False)

  clean = all(not r["problems"] and r["rc"] == 0 and len(r["dumps"]) == len(CHECKPOINTS) for r in runs.values())
  report("all runs completed, no TIMEOUT / SETTLE-FAILED", clean,
         "; ".join(f"{k}: {r['problems'][:1]}" for k, r in runs.items() if r["problems"] or r["rc"]))
  report("timing inputs pinned (H/V inside Random and monster movement, frame counter inside Random)",
         all(r["pinned"] > 0 for r in runs.values()), f"{min(r['pinned'] for r in runs.values())} H/V reads minimum")
  report("game never wrote RAM slot byte $FF5624", all(r["slot_writes"] == 0 for r in runs.values()),
         f"{len(runs)} runs")
  for hv in hvs:
    d = compare(runs[("tref", hv)], runs[("sel", hv)])
    report(f"golden: selector == timing-matched original, whole RAM, KB_HV={hv} ({len(CHECKPOINTS)} dumps x 64 KB)", not d, fmt(d))
    do, dt = diff_set(runs[("ref", hv)], runs[("sel", hv)]), diff_set(runs[("ref", hv)], runs[("tref", hv)])
    lo, hi = (f"{min(do):06X}-{max(do):06X}", ) * 2 if do else ("-", "-")
    live = live_diffs(runs[("ref", hv)], runs[("sel", hv)])
    report(f"golden: unpatched game vs selector, whole RAM, KB_HV={hv}: every difference is dead stack (STACK_FLOOR..SP)",
           not live, f"{len(do)} bytes in {lo}" if not live else f"{len(live)} live, first {live[:3]}")
    report(f"golden: those bytes are the same set as unpatched vs timing-matched copy (timing, not slot logic), KB_HV={hv}",
           do == dt)
  d = compare(runs[("ref", h0)], runs[("ref2", h0)])
  report("calibration: unpatched game run twice is identical (determinism)", not d, fmt(d))
  seeds = {hv: runs[("ref", hv)]["seed"] for hv in hvs}
  report("calibration: different KB_HV give different world seeds", len(set(seeds.values())) == len(seeds),
         ", ".join(f"{hv}->{s}" for hv, s in seeds.items()))
  d = compare(runs[("sel", h0)], runs[("slot1", h0)], map_only=True)
  report("negative control: selector-slot1 differs in map RAM $FF9C52-$FFDC51", bool(d),
         f"{d[0][1]} bytes differ at {d[0][0]}" if d else "no difference: the test cannot fail")
  d = compare(runs[("ref-hvonly", h0)], runs[("sel-hvonly", h0)])
  lines.append(f"INFO  without the frame/monster pins (H/V in Random only), unpatched vs selector, KB_HV={h0}: "
               f"{d[0][1] if d else 0} bytes differ: Random's frame-counter input is timing-dependent")
  print("\n".join(lines))
  print(f"golden: {'PASS' if ok else 'FAIL'}")
  args.json.parent.mkdir(parents=True, exist_ok=True)
  args.json.write_text(json.dumps({"ok": ok, "lines": lines}, indent=1))
  sys.exit(0 if ok else 1)


if __name__ == "__main__":
  main()
