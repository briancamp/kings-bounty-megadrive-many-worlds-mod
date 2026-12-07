#!/usr/bin/env python3
"""P5 gate (the release): python3 tools/gate_p5.py [--quick] [--only NAME] [--rom PATH] [--worlds N] [--seed S] [--jobs J] [--out DIR]

Checks (names for --only in brackets):
 1 [build]      tools/release.py builds the release ROM from the four picks/NAME.json lists: size 4 MB, header ROM end, checksum, pool end
                <= 0x3F0000, counts <= 128, world code present, pool maps = picked maps. --rom PATH checks that ROM's structure instead of building
 2 [patches]    SHA-1 of the clean original first; m1.ips and m1.bps (written fresh from the ROM) reproduce it byte for byte through the
                independent appliers in kb/patchfmt.py (and `flips` if on PATH), and carry no literal run >= 64 B of the original
 3 [scan]       `git ls-files -co --exclude-standard` (tracked and committable files): no ROM-like or state files, nothing over 256 KB, no run >= 512 bytes of the original ROM or of any pool map
 4 [notes]      CHANGELOG.md has the sections (apply, what changed, known limits, QA evidence) and the original ROM's SHA-1, and
                no TBD left (--draft-notes allows TBD before the final release run)
 5 [clownmdemu] second emulator: tools/clownmdemu_m1.py (boot, new game, world-code round trip, invalid code, start popup, a short
                tour)                                                                                                        (emulator)
   [endurance]  tools/endurance.py --selftest (the valley check can fail), then --endurance-worlds M1 worlds + the unpatched
                original, --endurance-weeks in-game weeks each: no hostile monster in the King's valley, no crash or hang     (emulator)
 5b [i2]        start choice and dragon code on the release ROM in MAME: tools/gate_p4b.py --only i2 --i2-rom ROM (title Random/Classic
                toggle, Classic = maps 0000 + code round trip, plain game random, ARECH x3 + round trip, rejected short codes; intro screens:
                title and heroes box pixel for pixel, hero select unchanged, gate_p4b 8c) (emulator)
 6 [completion] --worlds N random worlds (default 8, seeded: the seed is printed), the first two by world code, the rest by forced map
                tuple; tools/completion/batch.py --stage full on the release ROM, all must PASS                          (emulator)
 7 [earlier]    tools/gate_p4a.py --quick --skip-earlier and tools/gate_p4b.py --only static --skip-earlier (they build their own ROMs)
--quick skips the emulator checks (clownmdemu, i2, endurance, completion). Details: build/p5/ and build/release/. Exit status 0 = every check passes.
"""

import argparse
import concurrent.futures as cf
import hashlib
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import m1, p4a  # noqa: E402
from kb.rom import EXPECTED_SHA1, rom_path  # noqa: E402
import release  # noqa: E402

PY = sys.executable
P5 = ROOT / "build/p5"
NOTES = ROOT / "CHANGELOG.md"
MAX_FILE = 256 * 1024
RUN_MIN = 512
WINDOW = 64
FORBIDDEN_EXT = {".bin", ".gen", ".smd", ".ips", ".bps", ".sav", ".srm", ".state", ".sta", ".st0", ".st1", ".nv", ".rom", ".32x", ".sms"}
NAMES = ["build", "patches", "scan", "notes", "clownmdemu", "i2", "endurance", "completion", "earlier"]
EMULATOR = {"clownmdemu", "i2", "endurance", "completion"}
results, t_start = [], time.time()


def check(name, ok, detail=""):
  results.append(bool(ok))
  print(f"{'PASS' if ok else 'FAIL'}  {name}{(': ' + detail) if detail else ''}"[:330], flush=True)


def sh(cmd, timeout=7200):
  """(returncode, combined output) of an argv list run in the repo root."""
  try:
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
  except subprocess.TimeoutExpired as e:
    return -9, f"TIMEOUT after {timeout} s\n{e.stdout or ''}"
  return p.returncode, p.stdout + p.stderr


# ---- 1 build
def check_build(a):
  """Build (or load --rom) and verify; returns (rom bytes, rom path) or (None, None)."""
  if a.rom:
    path = Path(a.rom)
    rom = path.read_bytes()
    res = release.verify_rom(rom)
  else:
    ok, res, paths = release.build_release(a.out, a.picks, a.pool_dir)
    path = paths["rom"]
    rom = path.read_bytes()
  bad = [f"{n}: {d}" for n, ok, d in res if not ok]
  counts = p4a.read_header(rom)[0] if rom[p4a.POOL:p4a.POOL + 4] == p4a.MAGIC else None
  check(f"build: {path.name} {len(rom):#x} B, header, checksum, pool bounds, counts {counts}, world code" + (", pool maps = picks" if not a.rom else ""),
        not bad, "; ".join(bad))
  return rom, path


# ---- 2 patches
def check_patches(rom, a):
  orig = rom_path().read_bytes()
  check(f"patches: clean original SHA-1 {EXPECTED_SHA1[:10]}...", hashlib.sha1(orig).hexdigest() == EXPECTED_SHA1)
  out = Path(a.out)
  out.mkdir(parents=True, exist_ok=True)
  ips, bps = release.make_patches(orig, rom, out)
  with tempfile.TemporaryDirectory(dir=P5) as tmp:
    res = release.selftest(orig, rom, ips, bps, tmp)
  bad = [f"{n}: {d}" for n, ok, d in res if not ok]
  flips = [d for n, ok, d in res if n == "flips"]
  check(f"patches: IPS {len(ips)} B and BPS {len(bps)} B reproduce the ROM byte for byte from a clean original "
        f"({flips[0] if flips else 'flips applied them too'})", not bad, "; ".join(bad))
  man = out / "SHA1SUMS"
  if man.exists() and not a.rom:
    sums = dict(reversed(l.split("  ", 1)) for l in man.read_text().splitlines())
    check("patches: SHA1SUMS lists original, ROM and both patches, matching the files",
          sums.get(release.ROM_NAME) == release.sha1(rom) and sums.get(release.IPS_NAME) == release.sha1(ips)
          and sums.get(release.BPS_NAME) == release.sha1(bps) and EXPECTED_SHA1 in sums.values())


# ---- 3 repo scan
def tracked_files():
  rc, out = sh(["git", "ls-files", "-z", "-c", "-o", "--exclude-standard"])   # tracked + untracked not ignored: what could be committed
  return [ROOT / f for f in out.split("\0") if f and (ROOT / f).is_file()]


def windows(data, into):
  """Add every aligned 64-byte window of `data` that has at least 4 distinct byte values to the set."""
  for i in range(0, len(data) - WINDOW + 1, WINDOW):
    w = data[i:i + WINDOW]
    if len(set(w)) >= 4:
      into.add(w)


def rom_window_set(a):
  """Windows of the original ROM and of every pool map (build/pool/*/all/*.bin) and, with --rom, of that ROM's pool region."""
  s = set()
  windows(rom_path().read_bytes(), s)
  for f in (Path(a.pool_dir)).glob("*/all/*.bin"):
    windows(f.read_bytes(), s)
  return s


def longest_chain(data, wins):
  """Longest run, in bytes, found in `data` as consecutive aligned-window hits (hits at offsets spaced 64 apart): a run of >= 512
  bytes of a ROM contains at least 7 aligned windows, so a chain of 7 hits means a possible 512-byte run."""
  hits = set()
  for i in range(len(data) - WINDOW + 1):
    if data[i:i + WINDOW] in wins:
      hits.add(i)
  best = 0
  for h in hits:
    if h - WINDOW in hits:
      continue
    n = 1
    while h + n * WINDOW in hits:
      n += 1
    best = max(best, n)
  return best


def check_scan(a):
  files = tracked_files()
  names = [f.relative_to(ROOT).as_posix() for f in files]
  bad = []
  for f, n in zip(files, names):
    size = f.stat().st_size
    ext = f.suffix.lower()
    head = f.read_bytes()[:0x200] if ext == ".md" and size > 0x200 else b""
    if ext in FORBIDDEN_EXT:
      bad.append(f"{n} (extension)")
    elif ext == ".md" and (b"SEGA" in head[0x100:0x110] or b"\0" in head):
      bad.append(f"{n} (looks like a Genesis ROM)")
    elif size > MAX_FILE:
      bad.append(f"{n} ({size} B over limit)")
    elif f.name.startswith(("state", "snapshot")) or "/state/" in n:
      bad.append(f"{n} (state file)")
  check(f"scan: {len(files)} tracked files: no ROM/patch/save/state extensions, none over {MAX_FILE // 1024} KB", not bad, "; ".join(bad[:5]))
  t0 = time.time()
  wins = rom_window_set(a)
  orig = rom_path().read_bytes()
  planted = b"x\n" * 37 + orig[0x3000:0x3000 + 700] + b"\ny" * 11     # calibration: an unaligned 700-byte excerpt must be found, a 300-byte one not
  short = b"x" * 33 + orig[0x3000:0x3000 + 300] + b"y" * 17
  cal = longest_chain(planted, wins) * WINDOW >= RUN_MIN and longest_chain(short, wins) * WINDOW < RUN_MIN
  check("scan: calibrated (a planted 700 B ROM excerpt is found, a 300 B one is not)", cal)
  runs = []
  for f, n in zip(files, names):
    if f.stat().st_size > MAX_FILE or f.stat().st_size < RUN_MIN:
      continue
    chain = longest_chain(f.read_bytes(), wins)
    if chain >= RUN_MIN // WINDOW - 1:
      runs.append(f"{n} (~{chain * WINDOW} B)")
  check(f"scan: no tracked file holds a run >= {RUN_MIN} B of the original ROM or a pool map ({len(wins)} windows, {round(time.time() - t0)} s)",
        not runs, "; ".join(runs[:5]))


# ---- 4 release notes
def check_notes(draft_notes=False):
  if not NOTES.is_file():
    check("notes: CHANGELOG.md exists", False, "missing")
    return
  text = NOTES.read_text()
  heads = [h.lower() for h in re.findall(r"^#+\s*(.+)$", text, re.M)]
  want = {"apply": "appl", "what changed": "what changed", "known limits": "known limit", "QA evidence": "qa evidence"}
  missing = [k for k, v in want.items() if not any(v in h for h in heads)]
  check("notes: CHANGELOG.md has sections apply / what changed / known limits / QA evidence, and the original SHA-1",
        not missing and EXPECTED_SHA1 in text, "" if not missing and EXPECTED_SHA1 in text else f"missing sections {missing}; sha1 present {EXPECTED_SHA1 in text}")
  tbd = [i + 1 for i, line in enumerate(text.splitlines()) if "TBD" in line]
  if draft_notes:
    print(f"INFO  notes: {len(tbd)} TBD lines left (allowed by --draft-notes): {tbd[:12]}")
  else:
    check("notes: no TBD left (final numbers filled in; --draft-notes allows them before the release)", not tbd, f"TBD on lines {tbd[:12]}")


# ---- 5 second emulator
def check_clownmdemu(rom):
  """tools/clownmdemu_m1.py on `rom`: boot, new game, world-code round trip, invalid code, start popup, dragon code, Classic, a short walk."""
  rc, out = sh([PY, str(ROOT / "tools/clownmdemu_m1.py"), "--rom", str(rom)], 900)
  (P5 / "clownmdemu.log").write_text(out)
  lines = [l for l in out.strip().splitlines() if l.strip()]
  check("clownmdemu: second emulator boots the release ROM, starts a new game and round-trips a world code", rc == 0,
        "clownmdemu_m1.py: " + (lines[-1] if lines else "no output"))


# ---- endurance: monsters active, days running, the King's valley watched (tools/endurance.py)
def check_endurance(rom, a):
  for label, cmd, timeout in (("selftest: a monster poked into the valley is flagged", ["--selftest"], 900),
                              (f"{a.endurance_worlds} worlds + the unpatched control, {a.endurance_weeks} weeks each, monsters active, days running",
                               ["--worlds", str(a.endurance_worlds), "--weeks", str(a.endurance_weeks), "--jobs", str(a.jobs)], 3600)):
    rc, out = sh([PY, str(ROOT / "tools/endurance.py"), "--rom", str(rom), *cmd], timeout)
    (P5 / f"endurance{'-selftest' if cmd[0] == '--selftest' else ''}.log").write_text(out)
    lines = [l for l in out.strip().splitlines() if l.strip()]
    check(f"endurance: {label}", rc == 0, lines[-1] if lines else "no output")


# ---- 6 completion runs on random worlds
def random_worlds(n, seed, counts):
  """[(label, kind, arg)]: n worlds from RNG `seed`; the first two (or fewer) are world codes, the rest forced map tuples."""
  rng = random.Random(seed)
  worlds = []
  for i in range(n):
    tup = tuple(rng.randrange(c) for c in counts)
    if i < 2:
      code = m1.encode(tup, rng.randrange(0x4000))
      worlds.append((f"w{i + 1}", "code", code, tup))
    else:
      worlds.append((f"w{i + 1}", "maps", ",".join(map(str, tup)), tup))
  return worlds


def run_world(rom, w, stage, timeout):
  label, kind, arg, _ = w
  tsv = P5 / f"completion-{label}.tsv"
  flag = ["--world-code", arg] if kind == "code" else ["--force-maps", arg]
  cmd = [PY, str(ROOT / "tools/completion/batch.py"), str(rom), *flag, "--stage", stage, "--jobs", "1", "--timeout", str(timeout),
         "--tsv", str(tsv), "--force"]
  rc, out = sh(cmd, timeout + 300)
  (P5 / f"completion-{label}.log").write_text(out)
  row = tsv.read_text().strip().splitlines()[-1].split("\t") if tsv.exists() and tsv.read_text().strip() else []
  result = row[2] if len(row) > 2 else "NO RESULT"
  reason = row[3] if len(row) > 3 else ""
  return result == "PASS" and rc == 0, result, reason, row[5] if len(row) > 5 else "?"


def check_completion(rom, a, counts):
  seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1 << 30)
  worlds = random_worlds(a.worlds, seed, counts)
  print(f"completion: seed {seed} (rerun with --seed {seed}); worlds: " + ", ".join(f"{l}={k}:{g}" for l, k, g, _ in worlds), flush=True)
  with cf.ThreadPoolExecutor(a.jobs) as ex:
    futs = {w[0]: ex.submit(run_world, rom, w, "full", 1500) for w in worlds}
    out = {k: f.result() for k, f in futs.items()}
  for label, kind, arg, tup in worlds:
    ok, result, reason, secs = out[label]
    check(f"completion: {label} {kind} {arg} maps {tup}: {result} in {secs} s", ok, reason)


# ---- 5b start choice and dragon code (iteration 2) on the release ROM
def check_i2(rom):
  rc, out = sh([PY, "tools/gate_p4b.py", "--only", "i2", "--skip-earlier", "--i2-rom", str(Path(rom).resolve())], 1800)
  (P5 / "i2.log").write_text(out)
  lines = [l for l in out.splitlines() if l.startswith(("PASS  i2", "FAIL  i2", "PASS  intro", "FAIL  intro"))]
  bad = [l[6:120] for l in lines if l.startswith("FAIL")]
  check(f"i2: start choice (Random/Classic), the ARECH dragon code and the intro screens work on the release ROM in MAME: {len(lines) - len(bad)}/{len(lines)}",
        rc == 0 and len(lines) == 9 and not bad, "; ".join(bad) or (lines[-1][:120] if lines else out.strip()[-200:]))


# ---- 7 earlier gates
def check_earlier():
  for name, cmd in (("P4a --quick", ["tools/gate_p4a.py", "--quick", "--skip-earlier"]), ("P4b --only static", ["tools/gate_p4b.py", "--only", "static", "--skip-earlier"])):
    rc, out = sh([PY, *cmd], 1800)
    (P5 / f"earlier-{name.split()[0]}.log").write_text(out)
    m = re.findall(r"(P4[ab] gate: \d+/\d+ checks pass[^\n]*)", out)
    check(f"earlier: gate {name} still passes (own build, not the release ROM)", rc == 0, m[-1] if m else out.strip().splitlines()[-1][:200] if out.strip() else "no output")


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--quick", action="store_true", help="skip the emulator checks")
  ap.add_argument("--only", choices=NAMES)
  ap.add_argument("--rom", help="check this existing ROM instead of building (structure, patches, emulator runs)")
  ap.add_argument("--worlds", type=int, default=8)
  ap.add_argument("--seed", type=int, help="RNG seed for the random worlds (default: random, printed)")
  ap.add_argument("--jobs", type=int, default=4, help="parallel completion and endurance runs")
  ap.add_argument("--draft-notes", action="store_true", help="allow TBD in CHANGELOG.md (before the final release run)")
  ap.add_argument("--endurance-worlds", type=int, default=4)
  ap.add_argument("--endurance-weeks", type=int, default=20)
  ap.add_argument("--out", default=str(release.OUT))
  ap.add_argument("--picks", default=str(release.PICKS_DIR), help="folder with the four NAME.json pick lists")
  ap.add_argument("--pool-dir", default=str(release.POOL_DIR), help="cache of regenerated maps (also scanned by the scan check)")
  a = ap.parse_args()
  P5.mkdir(parents=True, exist_ok=True)

  def want(n):
    return (a.only is None or a.only == n) and not (a.quick and n in EMULATOR)
  need_rom = a.only in (None, "build", "patches", "clownmdemu", "i2", "endurance", "completion")
  rom = path = None
  build_ok = True   # False only if this run's build/structure check failed
  if need_rom:
    if a.only in (None, "build") or not (Path(a.out) / release.ROM_NAME).is_file() or a.rom:
      rom, path = check_build(a)
      build_ok = bool(results) and all(results)
    else:
      path = Path(a.out) / release.ROM_NAME
      rom = path.read_bytes()
  if rom is not None and results and not all(results):
    print("SKIP  later ROM checks: the build failed")
  elif rom is not None:
    if want("patches"):
      check_patches(rom, a)
  if want("scan"):
    check_scan(a)
  if want("notes"):
    check_notes(a.draft_notes)
  if rom is not None and build_ok:
    if want("clownmdemu"):
      check_clownmdemu(path)
    if want("i2"):
      check_i2(path)
    if want("endurance"):
      check_endurance(path, a)
    if want("completion"):
      check_completion(path, a, p4a.read_header(rom)[0])
  if a.quick:
    print("SKIP  second emulator, endurance, completion runs (--quick)")
  if want("earlier"):
    check_earlier()
  print(f"P5 gate: {sum(results)}/{len(results)} checks pass in {round(time.time() - t_start)} s")
  sys.exit(0 if results and all(results) else 1)


if __name__ == "__main__":
  main()
