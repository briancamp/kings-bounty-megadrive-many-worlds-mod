#!/usr/bin/env python3
"""Endurance runs (P5): long play with the wandering monsters ACTIVE and the day counter running down, over many in-game weeks.

  python3 tools/endurance.py [--rom PATH] [--worlds N] [--weeks W] [--jobs J] [--no-control] [--selftest]

One MAME run per world (tools/mame-headless.sh -> tools/completion/runner.lua, stage "endurance"; the runner's planner/executor walks
random goals: the King's valley, the ring around it, towns and far tiles; it earns the continent maps by their chests and sails there).
Worlds: the unpatched original as the control, then N worlds of the M1 ROM (random map tuples; odd ones forced through the RAM
indexes, even ones started through the world-code entry screen at the title). Per frame the Lua watcher checks
  - the valley: no wandering monster slot of Continentia (x $FFF14E[0-39], y $FFF1EE) on a valley cell or barrier tile, and no valley cell
    changed from 0x00 (a monster entering writes 0x11). Valley = 8-connected flood of RAM-map tiles == 0x00 from the hero's start tile
    (11,5), taken from the RAM map at the first overworld frame (26 cells on the original; the three 0x11 barrier tiles are forbidden too);
  - crash/hang: PC (sampled every 60 frames) stays in ROM code, the game state (hero, days, overworld flag, clock word $FFE4EC) keeps
    changing (no change for 3000 frames = hang), the bot keeps resolving popups and battles;
  - weeks: (days at start - days left) / 5; the days counter is NOT held; days running out is a legitimate end (reported).
Test helpers (logged in progress.json): gold 1,000,000, battles won by the forced-win breakpoint at 0xF77A, and monsters killed by a
forced win are respawned 3-5 tiles from the hero outside the valley (so the pressure on the valley lasts; KB_RESPAWN=0 turns it off).
`--selftest` pokes a monster into the valley and checks that the watcher flags it (the check can fail).
Outputs: build/p5/endurance/NAME/ (endurance.json, events.jsonl, progress.json, mame.log, final.bin, PNGs); summary <= 20 lines.
Library: run(rom, worlds, weeks, jobs) -> (ok, summary_lines); selftest(rom) -> (ok, lines).
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import m1, offsets, p4a  # noqa: E402
from kb.rom import Rom  # noqa: E402

OUT = ROOT / "build/p5/endurance"
M1_ROM = ROOT / "build/p5/m1-endurance.md"
MAME_SECONDS = 40000        # emulated seconds a run may take (the run ends by itself at the week target)
WALL_TIMEOUT = 3000         # wall-clock seconds per world


def build_m1(path=M1_ROM, pool_n=3):
  """The M1 ROM from the placeholder pool (as tools/gate_p4b.py), written to build/p5/ (never committed)."""
  Path(path).parent.mkdir(parents=True, exist_ok=True)
  orig = Rom.load().original
  pool = p4a.placeholder_pool(orig, pool_n, ROOT / "build/gen-slot1.md")
  m1.build_m1(path, pool, "normal")
  return Path(path)


def original_copy():
  """The unpatched original ROM as a file under build/p5 (a copy; the source is only read)."""
  p = ROOT / "build/p5/original.md"
  p.parent.mkdir(parents=True, exist_ok=True)
  p.write_bytes(bytes(Rom.load().original))
  return p


def default_rom():
  """build/release/m1.bin when tools/release.py has built it, else an M1 ROM from the placeholder pool."""
  rel = ROOT / "build/release/m1.bin"
  return rel if rel.exists() else build_m1()


def pool_counts(rom):
  """Maps per continent of an M1/P4a ROM, or None when the ROM has no pool header."""
  data = Path(rom).read_bytes()
  if len(data) < 0x400000:
    return None
  try:
    return list(p4a.read_header(data)[0])
  except Exception:
    return None


def make_worlds(rom, n, seed=2024):
  """[(name, rom, mode, spec)]: control first, then n M1 worlds; mode 'plain', 'force' (tuple) or 'code' (world code)."""
  rng = random.Random(seed)
  counts = pool_counts(rom)
  worlds = [("control", original_copy(), "plain", None)]
  for i in range(n):
    if not counts:
      worlds.append((f"w{i + 1}", Path(rom), "plain", None))
      continue
    tup = tuple(rng.randrange(max(c, 1)) for c in counts)
    if i % 2 == 0:
      worlds.append((f"w{i + 1}", Path(rom), "force", tup))
    else:
      worlds.append((f"w{i + 1}", Path(rom), "code", m1.encode(tup, rng.randrange(1 << 14))))
  return worlds


def run_mame(name, rom, mode, spec, weeks, rseed, out, selftest=False):
  """One MAME run in `out`; returns (returncode, text)."""
  out.mkdir(parents=True, exist_ok=True)
  prefix = f"{name}-{os.getpid()}-{rseed}"
  env = dict(os.environ, KB_OUT=str(out), KB_NAME=prefix, KB_STAGE="endurance", KB_WEEKS=str(weeks), KB_RSEED=str(rseed))
  if selftest:
    env["KB_SELFTEST"] = "1"
  if mode == "force":
    env.update(KB_FORCE_MAPS=",".join(map(str, spec)), KB_MAP_IDX=str(offsets.RAM_MAP_IDX), KB_MAP_FORCE=str(offsets.RAM_MAP_FORCE))
  elif mode == "code":
    env.update(KB_WORLD_CODE=spec, KB_MAP_IDX=str(offsets.RAM_MAP_IDX), KB_MAP_FORCE=str(offsets.RAM_MAP_FORCE))
  cmd = [str(ROOT / "tools/mame-headless.sh"), str(rom), str(MAME_SECONDS), str(ROOT / "tools/completion/runner.lua"), "-debug", "-debugger", "none"]
  try:
    p = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=WALL_TIMEOUT)
    text, rc = p.stdout + p.stderr, p.returncode
  except subprocess.TimeoutExpired as e:
    text, rc = (e.stdout or b"").decode(errors="replace") + "\nMAME-HUNG\n", -9
  (out / "mame.log").write_text("\n".join(l for l in text.splitlines() if not l.startswith("MAME debugger")) + "\n")
  for f in (ROOT / "build/mame/snap").glob(f"completion-{prefix}-*.png"):
    shutil.move(str(f), out / f.name.replace(f"completion-{prefix}-", ""))
  return rc, text


def load_json(p):
  return json.loads(p.read_text()) if p.exists() else {}


def judge(out, rc, text, weeks, mode, spec):
  """(problems, endurance.json dict) for one finished run."""
  rep, prog = load_json(out / "endurance.json"), load_json(out / "progress.json")
  ev = [json.loads(l) for l in (out / "events.jsonl").read_text().splitlines()] if (out / "events.jsonl").exists() else []
  problems = []
  if rc != 0:
    problems.append(f"MAME exit status {rc}")
  if "MAME-HUNG" in text:
    problems.append("MAME hung (wall timeout)")
  problems += [f"runner error: {e.get('message')}" for e in ev if e["event"] == "error"]
  if not rep:
    return problems + ["no endurance.json (runner never reached the end)"], rep
  if rep["why"] not in ("weeks", "days ran out (game over)"):
    problems.append(f"run ended: {rep['why']}")
  if rep["why"] == "weeks" and rep["weeks"] < weeks:
    problems.append(f"only {rep['weeks']} of {weeks} weeks")
  if rep["violations"] or rep["tile_violations"]:
    problems.append(f"VALLEY: {rep['violations']} monster-in-valley frames, {rep['tile_violations']} changed valley cells, first {rep['violation_list'][:2]}")
  if rep["hang"]:
    problems.append("hang: game state unchanged for 3000 frames")
  if rep["pc_bad"]:
    problems.append(f"PC left ROM code {rep['pc_bad']} times (last {rep.get('pc_last_bad'):#x})")
  if rep["valley_size"] not in (26, 27):   # the King's valley is byte-identical on every map (checker R06): 26 cells of 0x00 from (11,5),
    # 27 when a friendly army stands on its water-walled reward-spot pocket (8,3) at the first frame (the flood counts cells under friendly armies)
    problems.append(f"valley flood has {rep['valley_size']} cells (expected 26, or 27 with a friendly army on (8,3))")
  if rep["monster_near_frames"] == 0 or rep["monster_moves"] == 0:
    problems.append("no monster ever came within 4 tiles of the hero: the check had nothing to test")
  if rep["round_errors"] > max(3, rep["rounds"] // 4):
    problems.append(f"{rep['round_errors']} of {rep['rounds']} walking rounds ended in a stuck dialog")
  if mode in ("force", "code"):
    want = list(spec) if mode == "force" else list(m1.decode(spec)[0])
    if prog.get("map_idx") != want:
      problems.append(f"map indexes in RAM {prog.get('map_idx')}, expected {want}")
  return problems, rep


def one_world(w, weeks, idx):
  name, rom, mode, spec = w
  out = OUT / f"{name}-{hashlib.sha1(str(rom).encode()).hexdigest()[:6]}-{os.getpid()}"
  t0 = time.time()
  rc, text = run_mame(name, rom, mode, spec, weeks, 100 + idx, out)
  problems, rep = judge(out, rc, text, weeks, mode, spec)
  return {"name": name, "mode": mode, "spec": spec, "ok": not problems, "problems": problems, "rep": rep, "wall": round(time.time() - t0, 1),
          "dir": str(out.relative_to(ROOT))}


def line_of(r):
  rep = r["rep"]
  label = {"plain": "original" if r["name"] == "control" else "rom", "force": f"maps {r['spec']}", "code": f"code {r['spec']}"}[r["mode"]]
  head = f"{'PASS' if r['ok'] else 'FAIL'}  {r['name']:8s} ({label})"
  if not rep:
    return head + ": no report"
  return (head + f": {rep['weeks']} weeks ({rep['why']}), {rep['battles']} battles, {rep['checks']} valley checks, {rep['violations']} violations, "
          f"{rep['monster_days']} monster-days on Continentia ({rep['days_on_c0']} days there, {rep['monster_moves']} moves, {rep['respawned']} respawned), "
          f"{rep['popups']} popups, {rep['round_errors']} stuck rounds, {r['wall']} s")


def run(rom=None, worlds=4, weeks=20, jobs=None, control=True):
  """Endurance runs on `rom` (default: an M1 ROM built into build/p5/). Returns (ok, summary_lines)."""
  t0 = time.time()
  rom = Path(rom) if rom else default_rom()
  ws = make_worlds(rom, worlds)
  if not control:
    ws = ws[1:]
  jobs = jobs or min(len(ws), 8)
  with cf.ThreadPoolExecutor(jobs) as ex:
    results = list(ex.map(lambda iw: one_world(iw[1], weeks, iw[0]), enumerate(ws)))
  lines = [line_of(r) for r in results]
  for r in results:
    lines += [f"  PROBLEM {r['name']}: {p}"[:300] for p in r["problems"]]
  ok = all(r["ok"] for r in results)
  tot = lambda k: sum(r["rep"].get(k, 0) for r in results if r["rep"])  # noqa: E731
  lines.append(f"{'PASS' if ok else 'FAIL'}  endurance: {len(results)} worlds, {tot('weeks')} weeks, {tot('battles')} battles, {tot('checks')} valley checks, "
               f"{tot('violations') + tot('tile_violations')} violations, {tot('monster_days')} monster-days, {round(time.time() - t0)} s; details {OUT.relative_to(ROOT)}/")
  (OUT / "last-summary.txt").parent.mkdir(parents=True, exist_ok=True)
  (OUT / "last-summary.txt").write_text("\n".join(lines) + "\n")
  return ok, lines


def selftest(rom=None):
  """Poke a monster into the valley (RAM) and confirm the watcher flags it; a clean start must show no violation before the poke."""
  rom = Path(rom) if rom else default_rom()
  out = OUT / f"selftest-{os.getpid()}"
  rc, text = run_mame("selftest", rom, "plain", None, 1, 1, out, selftest=True)
  rep = load_json(out / "endurance.json")
  st = rep.get("selftest") or {}
  ok = rc == 0 and bool(st.get("flagged")) and st.get("before") == 0 and rep.get("valley_size", 0) >= 20
  line = (f"{'PASS' if ok else 'FAIL'}  selftest: monster poked into the valley at {st.get('poked')}: violations {st.get('before')} -> {st.get('after')}"
          f" ({'flagged' if st.get('flagged') else 'NOT flagged'}), valley {rep.get('valley_size')} cells; {out.relative_to(ROOT)}/")
  return ok, [line]


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--rom", default=None, help="M1 ROM to test (default: build/release/m1.bin, else a placeholder-pool M1 built into build/p5/)")
  ap.add_argument("--worlds", type=int, default=4, help="M1 worlds (random map tuples / world codes), besides the control")
  ap.add_argument("--weeks", type=int, default=20)
  ap.add_argument("--jobs", type=int, default=None)
  ap.add_argument("--no-control", action="store_true", help="skip the unpatched-original control world")
  ap.add_argument("--selftest", action="store_true", help="only check that the valley check can fail")
  a = ap.parse_args()
  ok, lines = selftest(a.rom) if a.selftest else run(a.rom, a.worlds, a.weeks, a.jobs, not a.no_control)
  print("\n".join(lines))
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
