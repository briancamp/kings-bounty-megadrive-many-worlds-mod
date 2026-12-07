#!/usr/bin/env python3
"""P4a gate (map selection, asm/select4.s + kb/p4a.py): python3 tools/gate_p4a.py [--quick] [--skip-earlier] [--only golden]

Builds the placeholder-pool ROMs (build/p4a/p4a.md, build/p4a/p4a-counts1.md, p4a-copy1.md: 3 maps per continent = original + 2 marked
variants; Saharia index 1 = the P2 generated Saharia while it passes the current checker, else an island), then one PASS/FAIL line per check (whole output <= ~40 lines):
 1 hook bytes, free space, pool header   1b map ROM readers (docs/notes/readers.tsv)   2 golden equivalence (shipped routine: counts=1 build, forced 0000, forced copy of the originals vs unpatched)
 3 pick depends on input timing, RAM map == chosen maps   4 force override ($FF5628 = 0xA5)   5 tours on forced tuples
 6 save-state round trip in a new MAME process   7 completion runner (batch.py, stage full) on forced tuples   8 earlier gates
--quick skips every emulator run; --only golden runs the build, static checks and the golden check. Details and dumps: build/p4a/. Exit status 0 = every check passes.
"""

import argparse
import concurrent.futures as cf
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import mapcheck, offsets, p4a  # noqa: E402
from kb.rom import Rom  # noqa: E402
import check_slot1  # noqa: E402
import golden  # noqa: E402

PY = sys.executable
B = ROOT / "build/p4a"
GEN_ROM = ROOT / "build/gen-slot1.md"
NAMES = ["continentia", "forestria", "archipelia", "saharia"]
START_WAITS = [0, 3, 11, 19, 37, 53]          # extra frames before the first Start press (6 new games)
FORCE_TUPLES = [(1, 2, 1, 2), (2, 1, 2, 1)]
TOUR_TUPLES = [((1, 1, 1, 1), 0), ((2, 2, 2, 2), 2), ((0, 0, 0, 1), 3)]   # (tuple, continent toured); (0,0,0,1) = Saharia index 1 (P2 generated or island)
COMPLETION_TUPLES = ["1,1,1,1", "2,2,2,2", "2,1,2,0"]
results, t_start = [], time.time()


def check(name, ok, detail=""):
  results.append(ok)
  print(f"{'PASS' if ok else 'FAIL'}  {name}{': ' + detail if detail else ''}", flush=True)


def info(text):
  print(f"      {text}", flush=True)


def sh(cmd, timeout=3600):
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
  return p.returncode, p.stdout + p.stderr


def last(out, n=1):
  lines = [ln.strip() for ln in out.strip().splitlines() if ln.strip()]
  return " / ".join(lines[-n:]) if lines else ""


# ---- MAME helpers
BOOT = ["press Start", "wait 120", "press Start", "wait 120", "press Start", "wait 120", "press Start", "wait 180", "press Start"]


def newgame_steps(extra_wait=0, force=None, tail=()):
  """Step lines: power-on, optional RAM poke of the forced tuple at the title screen, new game (Knight, Normal), wait on RAM."""
  L = [f"wait {1200 + extra_wait}"]
  if force:
    L += [f"poke8 {p4a.RAM_MAP_IDX + k:X} {i:02X}" for k, i in enumerate(force)] + [f"poke8 {p4a.RAM_MAP_FORCE:X} {p4a.FORCE_MAGIC:X}"]
  return L + BOOT + ["waitram8 FFE472 01 1500", "wait 20"] + list(tail)


def mame(rom, name, lines, extra_env=""):
  """Run the step lines headless; returns (log, rc). Dumps named p4a/NAME-*.bin land in build/mame/p4a/."""
  (ROOT / "build/mame/p4a").mkdir(parents=True, exist_ok=True)
  B.mkdir(parents=True, exist_ok=True)
  steps = B / f"{name}.steps"
  steps.write_text("\n".join(lines + ["exit"]) + "\n")
  p = subprocess.run(f"{extra_env} KB_STEPS={steps} tools/mame-headless.sh {rom} 150 tests/mame/harness.lua", shell=True, cwd=ROOT,
                     capture_output=True, text=True, timeout=600)
  out = p.stdout + p.stderr
  (B / f"{name}.log").write_text(out)
  return out, p.returncode


def dump(name, label="ram"):
  p = ROOT / f"build/mame/p4a/{name}-{label}.bin"
  return p.read_bytes() if p.exists() else b""


def state(ram):
  """(index tuple, force byte) from a RAM dump."""
  return tuple(ram[0x5624:0x5628]), ram[0x5628]


def map_matches(ram, expected):
  """(ok, differing bytes, chest spots re-rolled): the RAM map vs the expected one, as tools/check_slot1.py judges it."""
  base = offsets.MAP_RAM & 0xFFFF
  got = ram[base:base + 4 * p4a.MAP]
  chest = [i for i in range(len(expected)) if expected[i] == check_slot1.CHEST_SPOT and got[i] != expected[i] and got[i] in check_slot1.REWARD_VALUES]
  bad = [i for i in range(len(expected)) if got[i] != expected[i] and i not in set(chest)]
  # a reward spot can roll a wandering army (0x11) that moves at once: the spot reads 0x00 and the army sits on a tile nearby
  # (at most 4 such armies; each vacated spot needs an army on a formerly empty 0x00 tile within 3 tiles, same continent)
  W = 64
  left = [i for i in bad if expected[i] == check_slot1.CHEST_SPOT and got[i] == 0x00]
  near = lambda i, j: i // p4a.MAP == j // p4a.MAP and max(abs(i % W - j % W), abs(i % p4a.MAP // W - j % p4a.MAP // W)) <= 3   # noqa: E731
  moved = [i for i in bad if got[i] == 0x11 and expected[i] == 0x00 and any(near(i, j) for j in left)]
  if len(left) <= 4 and len(moved) == len(left) and all(any(near(i, j) for i in moved) for j in left):
    bad = [i for i in bad if i not in set(left) | set(moved)]
  return len(got) == len(expected) and not bad, len(bad), len(chest)


def tuple_dir(t):
  """build/p4a/tuple-a-b-c-d/: the four maps of that tuple as continentia.bin ... (plan-from folder for tools/tour.py)."""
  d = B / ("tuple-" + "-".join(map(str, t)))
  d.mkdir(parents=True, exist_ok=True)
  rom = (B / "p4a.md").read_bytes()
  orig = Rom.load().original
  for k, n in enumerate(NAMES):
    m = p4a.pool_map(rom, k, t[k]) if t[k] else orig[offsets.MAP_ROM + k * p4a.MAP:offsets.MAP_ROM + (k + 1) * p4a.MAP]
    (d / f"{n}.bin").write_bytes(m)
  return d


# ---- checks
def build_roms(orig, pool):
  """normal ROM (the pool) + the golden builds: the same routine and pool data with every header count 1 (counts1), and a
  pool whose index 1 of every continent is a byte copy of the original map (copy1: full copy path when forced to 1111)."""
  copies = [[orig[offsets.MAP_ROM + k * p4a.MAP:offsets.MAP_ROM + (k + 1) * p4a.MAP]] for k in range(4)]
  return (p4a.build_p4a(B / "p4a.md", pool, "normal"), p4a.build_p4a(B / "p4a-counts1.md", pool, "counts1"),
          p4a.build_p4a(B / "p4a-copy1.md", copies, "normal"))


def check_static(orig, pool, info_n, info_g):
  rom = (B / "p4a.md").read_bytes()
  lo0, hi0 = info_n["code_lo"], info_n["code_hi"]
  hook_ok = (orig[p4a.HOOK:p4a.HOOK + 6] == p4a.HOOK_ORIGINAL and rom[p4a.HOOK:p4a.HOOK + 6] == bytes.fromhex("4eb9") + p4a.SELECT4_ORG.to_bytes(4, "big")
             and (B / "p4a-counts1.md").read_bytes()[p4a.HOOK:p4a.HOOK + 6] == rom[p4a.HOOK:p4a.HOOK + 6]
             and (B / "p4a-counts1.md").read_bytes()[lo0:hi0 + 1] == rom[lo0:hi0 + 1])
  lo, hi = info_n["code_lo"], info_n["code_hi"]
  free = set(orig[lo:hi + 1]) == {0xFF} and offsets.FREE_ROM[0] <= lo and hi <= offsets.FREE_ROM[1] and hi < p4a.POOL
  counts, bases = p4a.read_header(rom)
  maps_ok = all(p4a.pool_map(rom, k, i) == pool[k][i - 1] for k in range(4) for i in range(1, counts[k]))
  slot0 = all(p4a.pool_map(rom, k, 0) == orig[offsets.MAP_ROM + k * p4a.MAP:offsets.MAP_ROM + (k + 1) * p4a.MAP] for k in range(4))
  hdr_ok = (counts == [1 + len(p) for p in pool] and all(b % 0x1000 == 0 and b >= p4a.POOL_MAPS for b in bases)
            and all(bases[k + 1] - bases[k] == (counts[k] - 1) * p4a.MAP for k in range(3)) and bases[3] + (counts[3] - 1) * p4a.MAP <= len(rom)
            and maps_ok and slot0)
  r = Rom(rom)
  size_ok = len(rom) == 0x400000 and r.u32(0x1A4) == 0x3FFFFF and r.u16(0x18E) == r.checksum()
  check("hook bytes, routine in free ROM, pool header sane, slot 0 untouched, 4 MB header/checksum",
        hook_ok and free and hdr_ok and size_ok,
        f"hook {p4a.HOOK:#x} -> jsr {p4a.SELECT4_ORG:#x}; routine {lo:#x}-{hi:#x} ({hi - lo + 1} B, 0xFF in the original); counts {counts}; bases {[hex(b) for b in bases]}")
  bad = [str(f) for k in range(4) for i in range(1, counts[k])
         for f in mapcheck.errors(mapcheck.check(mapcheck.MapSet([p4a.pool_map(rom, c, i if c == k else 0) for c in range(4)]), orig))]
  check("static checker passes every placeholder as a 4-map set (placeholder + 3 originals)", not bad, "; ".join(bad[:2]))


def check_readers():
  rows = [l.split("\t") for l in (ROOT / "docs/notes/readers.tsv").read_text().splitlines()[1:]]
  traced = sorted({r[2] for r in rows if r[0] == "maprom" and r[1] == "r"})
  static = sorted({r[2] for r in rows if r[0] == "maprom" and r[1] == "static"})
  check("map ROM readers: only memcpy 0x18F46 (new game) and 0x7FA40 (boot checksum, disabled); only operand 0x275A is the hook",
        traced == ["018F46", "07FA40"] and "00275A" in static,
        f"traced reads at {traced}; static refs {static} (0x199E/0x891C/0x8940 are menu masks, docs/engine.md)")


# Measured (INFO lines): stale interrupt frames of counts1/force0 lie in FF8B01-FF8B69 (as in P0.6, docs/engine.md), 4 KB below SP (FF9BBA).
# The copy path also differs in FF9A8A-FF9B67 (the routine's own saved-register frame and interrupt frames shifted by ~80k fewer cycles).
DEAD_WINDOWS = {"base": [(0xFF8B00, 0xFF8B6A)], "copy1": [(0xFF8B00, 0xFF8B6A), (0xFF9A80, 0xFF9B6A)]}
# copy1 only: the copy replaces the game's ~360k-cycle byte loop by an ~80k-cycle copy, so the game sees 1-2 fewer VBlank ticks (depends on the
# seed's frame phase) and its frame counter ($FFE4EA, long) is that much lower, constant over the checkpoints; these bytes derive from it
# (checked: FFE4ED differs by the same constant 1 or 2 at all 4 checkpoints).
TIMING_DERIVED = {"copy1": {0xFF9C25, 0xFF9C28, 0xFFE4ED, 0xFFE4F9, 0xFFE4FD}}
IDX_BYTES = range(p4a.RAM_MAP_IDX, p4a.RAM_MAP_FORCE + 1)   # $FF5624-$FF5628: free RAM the routine writes by design
GOLDEN_VARIANTS = {   # name: (ROM, forced tuple or None, what it exercises)
  "counts1": ("build/p4a/p4a-counts1.md", None, "random path: seed, xorshift, store indexes, all-zero exit"),
  "force0": ("build/p4a/p4a.md", (0, 0, 0, 0), "forced slow path, all zero"),
  "copy1": ("build/p4a/p4a-copy1.md", (1, 1, 1, 1), "full copy path: 4 x 0x1000 copy, len 0, memcpy skip"),
}


def golden_run(rom, hv, tag, force=None):
  """tools/golden.py's run() with the forced-tuple pokes added after the title-screen wait (golden.py is not edited)."""
  steps = (ROOT / "tests/mame/golden.steps").read_text().replace("golden/", f"golden/{tag}/")
  if force:
    pokes = "".join(f"poke8 {p4a.RAM_MAP_IDX + k:X} {i:02X}\n" for k, i in enumerate(force)) + f"poke8 {p4a.RAM_MAP_FORCE:X} {p4a.FORCE_MAGIC:X}\n"
    steps = steps.replace("wait 1200\n", "wait 1200\n" + pokes, 1)
  step_file = B / f"{tag}.steps"
  step_file.write_text(steps)
  (golden.DUMPS / tag).mkdir(parents=True, exist_ok=True)
  env = (f"KB_HV={hv} KB_EXTRA={ROOT}/tests/mame/golden.lua KB_STEPS={step_file} KB_PIN_FRAME={hv} KB_PIN_WANDER=1")
  code, out = sh(f"{env} tools/mame-headless.sh {rom} 100 tests/mame/harness.lua", 300)
  (B / f"{tag}.txt").write_text(out)
  dumps = {c: (golden.DUMPS / tag / f"{c}.bin").read_bytes() for c in golden.CHECKPOINTS if (golden.DUMPS / tag / f"{c}.bin").exists()}
  sp = {m.group(1): int(m.group(2), 16) for m in re.finditer(r"dumpram\t\S*/([\w-]+)\.bin\tframe\t\d+\tsp\t(\w+)", out)}
  pinned = re.search(r"GOLDEN-HV n=(\d+)", out)
  bad = [l for l in out.splitlines() if "TIMEOUT" in l or "SETTLE-FAILED" in l]
  seed = re.search(r"peek16\tFFFF3E\t(\w+)", out)
  return {"dumps": dumps, "sp": sp, "problems": bad, "rc": code, "pinned": int(pinned.group(1)) if pinned else 0, "seed": seed.group(1) if seed else None}


def classify(ref, cand):
  """Differing addresses split into (design: $FF5624-8, dead stack in [STACK_FLOOR, SP), live: anything else) over all checkpoints."""
  design, dead, live = set(), set(), []
  for c in golden.CHECKPOINTS:
    sp = min(ref["sp"].get(c, 0), cand["sp"].get(c, 0))
    for a in golden.diff(ref["dumps"].get(c, b""), cand["dumps"].get(c, b"\0")):
      if a in IDX_BYTES:
        design.add(a)
      elif sp and golden.STACK_FLOOR <= a < sp:
        dead.add(a)
      else:
        live.append((c, f"{a:06X}"))
  return design, dead, live


def check_golden():
  code, out = sh(f"{PY} build.py --base-only --out build/base.md")
  hvs = ["1234", "0000", "5A5A"]
  jobs, detail = {}, []
  with cf.ThreadPoolExecutor(12) as ex:
    for hv in hvs:
      jobs[("ref", hv)] = ex.submit(golden_run, "build/base.md", hv, f"p4a-ref-{hv}")
      for n, (rom, force, _) in GOLDEN_VARIANTS.items():
        jobs[(n, hv)] = ex.submit(golden_run, rom, hv, f"p4a-{n}-{hv}", force)
  runs = {k: f.result() for k, f in jobs.items()}
  clean = code == 0 and all(not r["problems"] and r["rc"] == 0 and len(r["dumps"]) == len(golden.CHECKPOINTS) for r in runs.values())
  check(f"golden: all {len(runs)} runs completed (unpatched + 3 variants of the shipped routine, 3 seeds, 4 checkpoints)", clean,
        "; ".join(f"{k}: {r['problems'][:1]}" for k, r in runs.items() if r["problems"] or r["rc"]))
  seeds = {runs[("ref", hv)]["seed"] for hv in hvs}
  check("golden: timing pinned and seeds differ", all(r["pinned"] > 0 for r in runs.values()) and len(seeds) == 3, f"{len(seeds)} distinct world seeds")
  for n, (_, force, what) in GOLDEN_VARIANTS.items():
    ok, notes = True, []
    wins = DEAD_WINDOWS.get(n, DEAD_WINDOWS["base"])
    for hv in hvs:
      design, dead, live = classify(runs[("ref", hv)], runs[(n, hv)])
      derived = {int(x, 16) for _, x in live if int(x, 16) in TIMING_DERIVED.get(n, ())}
      live = [(c, x) for c, x in live if int(x, 16) not in derived]
      lag = {c: runs[("ref", hv)]["dumps"][c][0xE4ED] - runs[(n, hv)]["dumps"][c][0xE4ED] for c in golden.CHECKPOINTS}
      lag_ok = n not in TIMING_DERIVED or (len(set(lag.values())) == 1 and set(lag.values()) <= {1, 2})
      # FFE4F9 (phase 0-3, +1 every 8 ticks) and FFE4FD (countdown 7..0) are the VBlank animation counters (0x2A442-0x2A456):
      # together a 32-tick phase that must lag by exactly the frame-counter lag. Every other exempted byte must differ by
      # one constant (mod 256) at all checkpoints.
      if n in TIMING_DERIVED:
        ph = lambda d: (d[0xE4F9] & 3) * 8 + (7 - (d[0xE4FD] & 7))
        bad = [c for c in golden.CHECKPOINTS
               if (ph(runs[("ref", hv)]["dumps"][c]) - ph(runs[(n, hv)]["dumps"][c])) % 32 != lag[c] % 32]
        if bad:
          lag_ok = False
          notes.append(f"{hv}: VBlank animation phase does not lag by the frame-counter lag at {bad}")
      for a in TIMING_DERIVED.get(n, set()) - {0xFFE4F9, 0xFFE4FD}:
        o = a & 0xFFFF
        dl = {(runs[("ref", hv)]["dumps"][c][o] - runs[(n, hv)]["dumps"][c][o]) & 0xFF for c in golden.CHECKPOINTS}
        if len(dl) != 1:
          lag_ok = False
          notes.append(f"{hv}: {a:06X} difference not constant {sorted(dl)}")
      out_win = [a for a in dead if not any(lo <= a < hi for lo, hi in wins)]
      ok = ok and not live and not out_win and lag_ok
      d = sorted(dead)
      notes.append(f"{hv}: {len(dead)} dead-stack bytes" + (f" {d[0]:06X}-{d[-1]:06X}" if d else "") + (f", frame counter lag {sorted(set(lag.values()))}" if n in TIMING_DERIVED else ""))
      detail.append(f"{n} KB_HV={hv}: design {sorted(f'{a:06X}' for a in design)}; timing-derived {sorted(f'{a:06X}' for a in derived)}; "
                    f"dead stack ({len(d)}): {' '.join(f'{a:06X}' for a in d)}; live {live}; outside window {[hex(a) for a in out_win]}")
      info(f"{n} {hv}: design {len(design)} B, timing-derived {len(derived)} B, dead stack {len(d)} B, live {len(live)}")
    check(f"golden: {n} ({what}) == unpatched; differences only $FF5624-8 (free RAM written by design) + dead stack in "
          f"{'+'.join(f'{lo:06X}-{hi:06X}' for lo, hi in DEAD_WINDOWS.get(n, DEAD_WINDOWS['base']))}", ok, "; ".join(notes))
  (B / "golden-diffs.txt").write_text("\n".join(detail) + "\n")


def newgame_runs(rom, jobs):
  """jobs: {name: (extra_wait, force)} -> {name: ram dump}; runs in parallel."""
  with cf.ThreadPoolExecutor(8) as ex:
    futs = {n: ex.submit(mame, rom, n, newgame_steps(w, f, [f"dumpram p4a/{n}-ram.bin"])) for n, (w, f) in jobs.items()}
    logs = {n: f.result() for n, f in futs.items()}
  return {n: dump(n) for n in jobs}, logs


HOOKLOG_LUA = """-- generated by tools/gate_p4a.py: log the select4 routine's inputs (frame counter long, VDP H/V word) as it reads them
local cpu = manager.machine.devices[":maincpu"]
local mem = cpu.spaces["program"]
local curpc = cpu.state["CURPC"]
local function inside() local pc = curpc.value; return pc >= %(lo)d and pc <= %(hi)d end
hk_hv = mem:install_read_tap(0xC00008, 0xC00009, "hk_hv", function(offset, data, mask)
  if inside() then print(string.format("HOOKIN hv %%04X", data & 0xFFFF)) end
  return data
end)
hk_fc = mem:install_read_tap(0xFFE4EA, 0xFFE4ED, "hk_fc", function(offset, data, mask)
  if inside() then print(string.format("HOOKIN fc %%06X %%04X", offset & 0xFFFFFF, data & 0xFFFF)) end
  return data
end)
"""


def model_pick(fc, hv, counts):
  """The routine's pick in Python (asm/select4.s): d2 = swap(frame) ^ hv.w ^ 0x9E3779B9 (0 -> 1), 4 warm-up xorshift32 (13, 17, 5)
  steps, then per continent one step and index = ((state >> 16) * count) >> 16."""
  M = 0xFFFFFFFF

  def xs(x):
    x ^= (x << 13) & M
    x ^= x >> 17
    x ^= (x << 5) & M
    return x
  d2 = ((fc << 16) | (fc >> 16)) & M
  d2 = (d2 ^ hv ^ 0x9E3779B9) & M or 1
  for _ in range(4):
    d2 = xs(d2)
  out = []
  for k in range(4):
    d2 = xs(d2)
    out.append(((d2 >> 16) * counts[k]) >> 16)
  return tuple(out)


def hook_inputs(log):
  """(frame counter long, H/V word) read by the routine, from the HOOKIN lines of a MAME log; None if not both seen."""
  hv = re.findall(r"HOOKIN hv (\w+)", log)
  fc = {int(a, 16): int(d, 16) for a, d in re.findall(r"HOOKIN fc (\w+) (\w+)", log)}
  hi, lo = fc.get(offsets.RAM_FRAME_COUNTER), fc.get(offsets.RAM_FRAME_COUNTER + 2)
  if len(hv) != 1 or hi is None or lo is None:
    return None
  return (hi << 16) | lo, int(hv[0], 16)


def check_timing(orig):
  rom = (B / "p4a.md").read_bytes()
  counts, _ = p4a.read_header(rom)
  (B / "hooklog.lua").write_text(HOOKLOG_LUA % {"lo": p4a.SELECT4_ORG, "hi": p4a.SELECT4_ORG + 0x1FF})
  jobs = {f"t{w}": (w, None) for w in START_WAITS}
  jobs["t0b"] = (0, None)
  with cf.ThreadPoolExecutor(8) as ex:
    futs = {n: ex.submit(mame, B / "p4a.md", n, newgame_steps(w, f, [f"dumpram p4a/{n}-ram.bin"]), f"KB_EXTRA={B / 'hooklog.lua'}") for n, (w, f) in jobs.items()}
    logs = {n: f.result()[0] for n, f in futs.items()}
  rams = {n: dump(n) for n in jobs}
  ok_dump = all(len(r) == 0x10000 for r in rams.values())
  tup = {n: state(r)[0] if r else None for n, r in rams.items()}
  valid = all(t and all(t[k] < counts[k] for k in range(4)) for t in tup.values())
  distinct = {tup[f"t{w}"] for w in START_WAITS}
  check("pick depends on input timing: 6 starts at different frames give >= 3 different index tuples; same timing, same tuple",
        ok_dump and valid and len(distinct) >= 3 and tup["t0"] == tup["t0b"],
        f"{len(distinct)} distinct; " + " ".join(f"+{w}f:{''.join(map(str, tup[f't{w}']))}" if tup[f't{w}'] else f"+{w}f:none" for w in START_WAITS) + f"; rerun +0f:{''.join(map(str, tup['t0b'] or ()))}")
  ins = {n: hook_inputs(logs[n]) for n in jobs}
  model = {n: model_pick(*ins[n], counts) if ins[n] else None for n in jobs}
  fcs = [ins[f"t{w}"][0] for w in START_WAITS if ins[f"t{w}"]]
  hv0 = next((i[1] for i in ins.values() if i), 0)
  fc_only = {model_pick(fc, hv0, counts) for fc in fcs}   # hold H/V fixed: does the frame counter alone change the pick?
  (B / "hook-inputs.txt").write_text("\n".join(f"{n}: frame {ins[n][0]:08X} hv {ins[n][1]:04X} model {model[n]} RAM {tup[n]}" if ins[n] else f"{n}: no inputs logged" for n in jobs) + "\n")
  check("hook inputs logged ($FFE4EA long, $C00008 word); Python model of the routine == RAM tuple; frame counter differs across the 6 starts and alone changes the pick",
        all(ins.values()) and all(model[n] == tup[n] for n in jobs) and len(set(fcs)) == len(START_WAITS) and len(fc_only) >= 2,
        f"model==RAM {sum(model[n] == tup[n] for n in jobs)}/{len(jobs)}; {len(set(fcs))} distinct frame counters, H/V fixed gives {len(fc_only)} tuples; "
        f"frames {' '.join(f'{f:X}' for f in fcs)}; build/p4a/hook-inputs.txt")
  mm = {n: map_matches(r, p4a.expected_ram_map(rom, orig, tup[n])) if r and tup[n] else (False, -1, 0) for n, r in rams.items()}
  check("RAM map == chosen maps (bit 7 cleared, barriers 0x11, chests re-rolled) for every start; force byte stays 0",
        all(v[0] for v in mm.values()) and all(state(r)[1] == 0 for r in rams.values() if r),
        f"{sum(v[0] for v in mm.values())}/{len(mm)} runs; chest spots re-rolled {sorted({v[2] for v in mm.values()})}")


def check_force(orig):
  rom = (B / "p4a.md").read_bytes()
  jobs = {f"f{''.join(map(str, t))}": (0, t) for t in FORCE_TUPLES}
  rams, _ = newgame_runs(B / "p4a.md", jobs)
  res = []
  for (n, (_, t)), ram in zip(jobs.items(), rams.values()):
    got = state(ram)[0] if ram else None
    ok = got == t and map_matches(ram, p4a.expected_ram_map(rom, orig, t))[0]
    res.append((t, got, ok))
  check("force override: poke $FF5624..7 + $FF5628=0xA5 before the new game -> those maps in RAM", all(r[2] for r in res),
        "; ".join(f"forced {''.join(map(str, t))} got {''.join(map(str, g)) if g else None}" for t, g, _ in res))


def check_tours():
  t0 = time.time()
  with cf.ThreadPoolExecutor(3) as ex:
    futs = []
    for t, c in TOUR_TUPLES:
      d = tuple_dir(t)
      name = "p4atour-" + "".join(map(str, t))
      futs.append((t, c, ex.submit(sh, f"{PY} tools/tour_forced.py --force-maps {','.join(map(str, t))} --rom build/p4a/p4a.md "
                                       f"--plan-from {d.relative_to(ROOT)} --continent {c} --name {name}", 3000)))
  outs = [(t, c, f.result()) for t, c, f in futs]
  used = {}
  for t, c, _ in outs:
    fb = ROOT / "build/tour" / ("p4atour-" + "".join(map(str, t))) / "final.bin"
    used[t] = state(fb.read_bytes())[0] if fb.exists() else None
  ok = all(code == 0 for _, _, (code, _) in outs) and all(used[t] == t for t, _ in TOUR_TUPLES)   # forced tuple really in RAM
  check("tour bot on picked worlds (tools/tour_forced.py = tour.py + title-screen pokes): every town and castle of the continent", ok,
        "; ".join(f"{''.join(map(str, t))}/c{c} (RAM idx {''.join(map(str, used[t] or ()))}): " + (re.search(r"(\d+/\d+ targets)", o) or [""])[0] for t, c, (_, o) in outs) + f"; {round(time.time() - t0)} s")
  for t, c, (code, o) in outs:
    if code:
      info(f"{''.join(map(str, t))}: {last(o, 2)[:150]}")


def check_savestate(orig):
  rom = (B / "p4a.md").read_bytes()
  t = (1, 2, 1, 2)
  for f in (ROOT / "build/mame/sta").glob("**/p4a-ss.sta"):
    f.unlink()
  a, _ = mame(B / "p4a.md", "ssA", newgame_steps(0, t, ["walk Down 11 4 240", "wait 20", "dumpram p4a/ssA-ram.bin", "savestate p4a-ss"]))
  before = dump("ssA")
  b, _ = mame(B / "p4a.md", "ssB", ["wait 30", "loadstate p4a-ss", "wait 20", "dumpram p4a/ssB-load.bin", "walk Up 11 5 240", "wait 20",
                                    "dumpram p4a/ssB-walk.bin"])
  loaded, walked = dump("ssB", "load"), dump("ssB", "walk")
  exp = p4a.expected_ram_map(rom, orig, t)
  same_idx = bool(loaded) and state(loaded)[0] == t == state(before)[0] == state(walked)[0]
  maps = bool(loaded) and map_matches(loaded, exp)[0] and map_matches(walked, exp)[0]
  moved = bool(walked) and (walked[0xE800], walked[0xE802]) != (loaded[0xE800], loaded[0xE802]) if loaded else False
  check("save state saved after a new game with tuple 1212, loaded in a new MAME process: indexes and RAM map unchanged, hero walks",
        same_idx and maps and moved,
        f"idx {state(loaded)[0] if loaded else None}, hero {(loaded[0xE800], loaded[0xE802]) if loaded else None} -> {(walked[0xE800], walked[0xE802]) if walked else None}")


def check_completion():
  t0 = time.time()
  procs = []
  for f in COMPLETION_TUPLES:
    tsv = B / f"batch-{f.replace(',', '')}.tsv"
    cmd = f"{PY} tools/completion/batch.py build/p4a/p4a.md --stage full --jobs 1 --force --force-maps {f} --tsv {tsv.relative_to(ROOT)}"
    procs.append((f, tsv, subprocess.Popen(cmd, shell=True, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)))
  rows = []
  for f, tsv, p in procs:
    out, _ = p.communicate()
    line = tsv.read_text().splitlines()[1].split("\t") if tsv.exists() and len(tsv.read_text().splitlines()) > 1 else []
    used = None
    if line and line[6] and (ROOT / line[6] / "result.json").exists():
      used = json.loads((ROOT / line[6] / "result.json").read_text()).get("map_idx")
    ok = bool(line) and line[2] == "PASS" and used == [int(v) for v in f.split(",")]   # the forced tuple was really used
    rows.append((f, "PASS" if ok else (line[2] if line and line[2] != "PASS" else "FAIL(tuple)"), (line[3] if line else last(out))[:90], line[4] if line else "", used))
  check("completion runner (full stage: 17 villains, 8 artifacts, sceptre) on picked worlds; RAM indexes == forced tuple",
        all(r[1] == "PASS" for r in rows),
        "; ".join(f"{f}: {res} idx {''.join(map(str, used or []))} {fr} frames {why}" for f, res, why, fr, used in rows) + f"; {round(time.time() - t0)} s")


def check_earlier(quick):
  q = " --quick" if quick else ""
  for g in ("P0.6", "P2"):
    code, out = sh(f"tools/gate.sh {g}{q}", 3600)
    m = re.search(rf"{re.escape(g)} gate: (\d+)/(\d+) checks pass", out)
    check(f"earlier gate {g}{q} still passes (read only)", code == 0 and bool(m) and m.group(1) == m.group(2), m.group(0) if m else last(out))


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--quick", action="store_true", help="skip every emulator run")
  ap.add_argument("--only", choices=["golden"], help="run only the build, static checks and this check")
  ap.add_argument("--skip-earlier", action="store_true", help="do not run tools/gate.sh P0.6 and P2")
  a = ap.parse_args()
  orig = Rom.load().original
  pool = p4a.placeholder_pool(orig, 3, GEN_ROM)
  info_n, info_g, _ = build_roms(orig, pool)
  check_static(orig, pool, info_n, info_g)
  check_readers()
  if a.only == "golden":
    check_golden()
    a.skip_earlier = True
  elif a.quick:
    print("SKIP  golden, timing, force, tours, save state, completion (--quick)")
  else:
    check_golden()
    check_timing(orig)
    check_force(orig)
    check_savestate(orig)
    check_tours()
    check_completion()
  if not a.skip_earlier:
    check_earlier(a.quick)
  print(f"P4a gate: {sum(results)}/{len(results)} checks pass in {round(time.time() - t_start)} s")
  sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
  main()
