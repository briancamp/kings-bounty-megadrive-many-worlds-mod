#!/usr/bin/env python3
"""Completion runner driver (P3 parallel item): build the test ROM, run tools/completion/runner.lua headless, judge the result.

  python3 tools/completion/run.py --stage 1 [--name NAME] [--repeat N]

The ROM under test = original ROM + BASE_PATCHES (built like tools/tour.py build_rom) -> build/completion/NAME-PID/rom.md; the original
is only read. MAME runs only through tools/mame-headless.sh (with -debug -debugger none: no window). Outputs per run in
build/completion/NAME-HASH-PID/ (unique per invocation, safe to run in parallel): events.jsonl, progress.json, mame.log, final.bin (RAM dump), PNG snapshots, result.json.
--repeat N compares result.json (minus wall-clock) and the SHA-1 of the final RAM dump. Exit status 0 = pass.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import offsets  # noqa: E402
from kb.patches import BASE_PATCHES  # noqa: E402
from kb.rom import Rom  # noqa: E402

OUT = ROOT / "build/completion"
MAME_SECONDS = {"1": 600, "boat": 900, "townprobe": 600, "continent": 3000, "full": 9000}
GOAL = None   # boat probe: "c,x,y" goal override
WORLD_CODE = None   # P4b: 10-symbol world code typed at the title (needs the world-code ROM); the new game starts from it
FORCE_MAPS = None   # P4a: "a,b,c,d" map indexes poked before the new game (needs a ROM with the select4 hook)
WALL_TIMEOUT = {"1": 900, "boat": 900, "townprobe": 600, "continent": 1800, "full": 3600}


def build_rom(path):
  """Original ROM + base patches, written to `path` (inside this run's own directory)."""
  rom = Rom.load()
  for patch in BASE_PATCHES.values():
    patch(rom)
  rom.fix_checksum()
  rom.write(path)
  return path


def run_mame(rom, stage, prefix, out_dir):
  """One MAME run; returns (log text, return code). `out_dir` is private to this run and `prefix` (the snapshot name MAME writes
  into the shared build/mame/snap) is unique to it, so concurrent runs cannot touch each other's files."""
  out_dir.mkdir(parents=True, exist_ok=True)
  env = dict(os.environ, KB_OUT=str(out_dir), KB_NAME=prefix, KB_STAGE=stage)
  if GOAL:
    env["KB_GOAL"] = GOAL
  if WORLD_CODE:
    env["KB_WORLD_CODE"] = WORLD_CODE
  if FORCE_MAPS:
    env.update(KB_FORCE_MAPS=FORCE_MAPS, KB_MAP_IDX=str(offsets.RAM_MAP_IDX), KB_MAP_FORCE=str(offsets.RAM_MAP_FORCE))
  cmd = [str(ROOT / "tools/mame-headless.sh"), str(rom), str(MAME_SECONDS[stage]), str(ROOT / "tools/completion/runner.lua"),
         "-debug", "-debugger", "none"]
  try:
    p = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=WALL_TIMEOUT[stage])
    text, rc = p.stdout + p.stderr, p.returncode
  except subprocess.TimeoutExpired as e:
    text, rc = (e.stdout or b"").decode(errors="replace") + "\nMAME-HUNG\n", -9
  (out_dir / "mame.log").write_text("\n".join(l for l in text.splitlines() if not l.startswith("MAME debugger")) + "\n")
  for f in (ROOT / "build/mame/snap").glob(f"completion-{prefix}-*.png"):
    shutil.move(str(f), out_dir / f.name.replace(f"completion-{prefix}-", ""))
  return text, rc


def events(out_dir):
  p = out_dir / "events.jsonl"
  return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def judge(stage, out_dir, rc, text):
  """Verdict from the logs. Stage 1: exactly one capture event with flag 1, occupant 0xFF, contract cleared (0xFF)."""
  ev = events(out_dir)
  prog = json.loads((out_dir / "progress.json").read_text()) if (out_dir / "progress.json").exists() else {}
  # ERROR = the harness or emulator broke (MAME exit status, hang, a Lua error, boot never reached the overworld);
  # FAIL = the game ran and a completion check failed (a failure event, or a verdict from the final RAM dump)
  errors = [f"MAME exit status {rc}"] if rc not in (0,) else []
  errors += [e.get("message") or "runner error" for e in ev if e["event"] == "error"]
  if "MAME-HUNG" in text:
    errors.append("MAME hung")
  if not any(e["event"] == "start" for e in ev):
    errors.append("runner never started (no start event: Lua load failure or driver error)")
  problems = errors + [e.get("reason") for e in ev if e["event"] == "failure"]
  if FORCE_MAPS and prog.get("map_idx") != [int(v) for v in FORCE_MAPS.split(",")]:
    problems.append(f"forced maps {FORCE_MAPS} were not used: RAM indexes {prog.get('map_idx')}")
  if WORLD_CODE:
    from kb import m1
    want = m1.decode(WORLD_CODE)
    if not want or prog.get("map_idx") != list(want[0]):
      problems.append(f"world code {WORLD_CODE} was not used: RAM indexes {prog.get('map_idx')}, expected {want and want[0]}")
    else:
      fb = (out_dir / "final.bin").read_bytes() if (out_dir / "final.bin").exists() else b""
      seed = int.from_bytes(fb[0xFF3E:0xFF40], "big") if len(fb) == 0x10000 else None
      if seed != want[1]:
        problems.append(f"world code {WORLD_CODE}: RAM seed {seed} != code seed {want[1]}")
  caps = [e for e in ev if e["event"] == "capture"]
  dump = out_dir / "final.bin"
  ram = dump.read_bytes() if dump.exists() else b""
  byte = lambda addr: ram[addr - 0xFF0000] if ram else None   # noqa: E731
  hits = {e["name"] for e in ev if e["event"] == "hit"}
  if stage == "1":
    # the capture event only says which villain and castle; the verdict is the game's own flags in the final RAM dump
    if len(caps) != 1:
      problems.append(f"expected 1 capture event, saw {len(caps)}")
    elif not ram:
      problems.append("no final RAM dump")
    else:
      v, c = caps[0]["villain"], caps[0]["castle"]
      if byte(0xFFE7B4 + v) != 1 or byte(0xFFE858 + c) != 0xFF or byte(0xFFE7E8) != 0xFF:
        problems.append(f"RAM disagrees: villain {v} flag {byte(0xFFE7B4 + v)}, castle {c} occupant {byte(0xFFE858 + c)}, contract {byte(0xFFE7E8)}")
  elif stage in ("continent", "full"):
    # judged from the final RAM dump (the game's own flags), not from the bot's log
    # continent: the villains whose castle lies on Continentia (ROM castle-continent table + $FFE858, read by the runner at start) and
    # the artifact sites on Continentia in the loaded RAM map; full: all 17 villains and 8 artifacts (the game's 25 pieces)
    want_v = prog.get("scope_villains") or [] if stage == "continent" else range(17)
    want_a = len([a for a in prog.get("artifact_sites") or [] if a[0] == 0]) if stage == "continent" else 8
    if stage == "continent" and not want_v:
      problems.append("runner recorded no Continentia villains")
    if not ram:
      problems.append("no final RAM dump")
    else:
      missing = [v for v in want_v if byte(0xFFE7B4 + v) != 1]
      flags = sum(1 for i in range(8) if byte(0xFFE7C6 + i) == 1)
      if missing:
        problems.append(f"villain flags not set in RAM: {missing}")
      if flags != want_a:
        problems.append(f"artifact flags in RAM: {flags}, expected {want_a}")
    if stage == "continent":
      got = sorted(map(tuple, prog.get("artifacts") or []))
      want = sorted(tuple(a) for a in prog.get("artifact_sites") or [] if a[0] == 0)   # sites in the loaded map's RAM copy
      if not want or got != want:
        problems.append(f"artifacts picked {got}, expected the Continentia sites of the loaded map {want}")
    if stage == "full":
      if "Won" not in hits:
        problems.append("breakpoint 0x775E (Won, EndGame from the sceptre branch) never fired")
      if "Lost" in hits:
        problems.append("0x7718 (days ran out) fired")
      if not prog.get("sceptre"):
        problems.append("sceptre not recorded")
  return {"stage": stage, "ok": not problems, "status": "ERROR" if errors else "FAIL" if problems else "PASS", "errors": errors, "problems": problems, "captures": [(c["villain"], c["castle"]) for c in caps],
          "villains": prog.get("villains"), "artifacts": prog.get("artifacts"), "sceptre": prog.get("sceptre", False), "frames": prog.get("frames"),
          "ram_sha1": hashlib.sha1(ram).hexdigest() if ram else None,
          "helpers": prog.get("helpers"), "maps": prog.get("maps"), "map_idx": prog.get("map_idx"),
          "events": len(ev), "plans": [e["length"] for e in ev if e["event"] == "plan"]}


def run(stage, name, repeat=1, rom_path=None, copy_rom=True):
  """Run `repeat` times in a directory of its own: build/completion/NAME-PID/ (ROM, result.json, rerunN/ for repeats)."""
  t0 = time.time()
  where = str(Path(rom_path).resolve()) if rom_path else "built"
  run_id = f"{name}-{hashlib.sha1(where.encode()).hexdigest()[:6]}-{os.getpid()}"   # NAME, short hash of the ROM path, PID
  base = OUT / run_id
  base.mkdir(parents=True)   # fails if it exists: a dir this run did not create is never reused or deleted
  if rom_path and not copy_rom:   # batch mode: MAME reads the input in place (4 MB x hundreds of copies is wasteful); never written
    rom = Path(rom_path)
  elif rom_path:   # a ready-made ROM (e.g. build/gen-slot1.md): copied into the run dir, the input is only read
    rom = base / "rom.md"
    shutil.copyfile(rom_path, rom)
  else:
    rom = build_rom(base / "rom.md")
  runs = []
  for r in range(repeat):
    d = base / ("" if r == 0 else f"rerun{r}")
    text, rc = run_mame(rom, stage, f"{run_id}-r{r}", d)
    runs.append(judge(stage, d, rc, text))
  res = dict(runs[0])
  res["repeat"] = repeat
  res["dir"] = str(base.relative_to(ROOT))
  res["rom"] = str(rom_path) if rom_path else "original (built)"
  res["force_maps"] = FORCE_MAPS
  res["world_code"] = WORLD_CODE
  res["rom_sha1"] = hashlib.sha1(rom.read_bytes()).hexdigest()
  if repeat > 1:
    same = all(r == runs[0] for r in runs[1:])
    res["determinism"] = {"identical": same, "ram_sha1": [r["ram_sha1"] for r in runs]}
    if not same:
      res["ok"] = False
      res["problems"] = ["nondeterministic: runs differ"] + res["problems"]
  res["wall_seconds"] = round(time.time() - t0, 1)
  (base / "result.json").write_text(json.dumps(res, indent=1) + "\n")
  return res


def summary(res, name):
  L = [f"{res['status']}  completion stage {res['stage']} ({name}){' maps ' + str(res['map_idx']) if res.get('force_maps') else ''}: {len(res['captures'])} villains, "
       f"{len(res['artifacts'] or [])} artifacts, sceptre {res['sceptre']}, frames {res['frames']}, {len(res['plans'])} plans"]
  L += [f"  PROBLEM {p}" for p in res["problems"][:8]]
  if res["repeat"] > 1:
    d = res["determinism"]
    L.append(f"  determinism: {'identical' if d['identical'] else 'NONDETERMINISTIC'} over {res['repeat']} runs, "
             f"final RAM sha1 {(d['ram_sha1'][0] or '-')[:12]}")
  L.append(f"  {res['wall_seconds']} s; details {res['dir']}/ (events.jsonl, progress.json, mame.log, final.bin, PNGs)")
  return "\n".join(L)


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--stage", default="1", choices=["1", "boat", "townprobe", "continent", "full"], help="1 = one contract + siege (continent/full come later)")
  ap.add_argument("--name", default=None)
  ap.add_argument("--repeat", type=int, default=1)
  ap.add_argument("--rom", default=None, help="run this ROM (copied into the run dir, never modified); default: original + base patches")
  ap.add_argument("--no-copy", action="store_true", help="with --rom: let MAME read the ROM in place (batch mode); still never modified")
  ap.add_argument("--goal", default=None, help="stage boat: goal as c,x,y (default 1,40,46)")
  ap.add_argument("--force-maps", default=None, help="P4a: map indexes a,b,c,d poked ($FF5624..7, $FF5628=0xA5) before the new game")
  ap.add_argument("--world-code", default=None, help="P4b: 10-symbol world code typed at the title (start menu entry 4) instead of a new game")
  a = ap.parse_args()
  global GOAL, FORCE_MAPS, WORLD_CODE
  if a.world_code:
    if not re.fullmatch(r"[A-Z0-9]{10}", a.world_code):
      ap.error("--world-code needs 10 symbols (A-Z, 0-9)")
    WORLD_CODE = a.world_code
  GOAL = a.goal
  if a.force_maps:
    if not re.fullmatch(r"\d+,\d+,\d+,\d+", a.force_maps):
      ap.error("--force-maps needs four numbers a,b,c,d")
    FORCE_MAPS = a.force_maps
  if a.stage == "boat" and not a.goal:
    ap.error("--stage boat needs --goal c,x,y")
  name = a.name or f"stage{a.stage}"
  res = run(a.stage, name, a.repeat, a.rom, copy_rom=not a.no_copy)
  print(summary(res, name))
  return 0 if res["ok"] else 1


if __name__ == "__main__":
  sys.exit(main())
