#!/usr/bin/env python3
"""Build the release: the patched ROM from the committed pick lists, the IPS and BPS patches, checksums and a manifest.

  python3 tools/release.py [--rom PATH] [--out build/release] [--picks picks] [--jobs N]

The original ROM is --rom PATH, else $KB_ROM, else the matching file in roms/ (SHA-1 checked; only ever read).
picks/NAME.json lists, per continent (offsets.CONTINENTS order), the generated maps as (seed, attempt, SHA-1): map index i (1..n)
is the i-th entry, index 0 is the original map in place. The maps are regenerated from the ROM (kb/picks.py; cached in
build/pool/NAME/all/) and must match their SHA-1s. Builds the 4 MB ROM (kb.m1.build_m1: map selector + generic signs + world code +
intro screens) and writes to --out (default build/release/, git-ignored, ROM-derived: never commit):
  m1.bin  m1.ips  m1.bps  SHA1SUMS  manifest.json
Asserts: size 0x400000, header ROM end and checksum, pool end <= 0x3F0000 (world code), counts incl. index 0 <= 128 (and = 1 + the number of
picks), world code present, intro screens present (kb/intro.py: hooks, routine and title tables at 0x3F1000), pool maps equal the
picked maps. Self-test: both patches are applied to a fresh copy of the original by kb.patchfmt's independent appliers (and
by `flips` if it is on PATH) and must give the ROM byte for byte; neither patch may carry a literal run of >= 64 bytes that
also occurs in the original ROM (kb.patchfmt.original_runs).
Exit status 0 = all pass.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kb import intro, m1, offsets, p4a, patchfmt, picks as picks_mod  # noqa: E402
from kb.asm import assemble  # noqa: E402
from kb.rom import ROM_END_OFFSET, Rom, rom_path  # noqa: E402

ROM_SIZE = 0x400000
MAX_COUNT = 128
NAMES = [n.lower() for n in offsets.CONTINENTS]
OUT = ROOT / "build/release"
PICKS_DIR = picks_mod.PICKS_DIR
POOL_DIR = ROOT / "build/pool"     # regenerated maps are cached here (the same files tools/pool.py writes)
RUN_LIMIT = 64                     # no patch may carry a literal run this long that also occurs in the original ROM
ROM_NAME, IPS_NAME, BPS_NAME = "m1.bin", "m1.ips", "m1.bps"


def sha1(data):
  return hashlib.sha1(data).hexdigest()


# ---- inputs
def load_picks(picks_dir=PICKS_DIR, pool_dir=POOL_DIR, jobs=None):
  """({name: pick dict}, {name: pick file SHA-1}, {name: [map bytes of index 1, 2, ...]}); SystemExit if anything is missing."""
  picks = {name: picks_mod.load(name, picks_dir) for name in NAMES}
  digests = {name: sha1(picks_mod.pick_file(name, picks_dir).read_bytes()) for name in NAMES}
  maps = picks_mod.maps(picks, pool_dir, rom_path(), jobs)
  return picks, digests, maps


# ---- checks
def wc_sites_ok(rom):
  """World code present: every patched site and string holds the new bytes and the routine sits at WC_ORG."""
  code = assemble(m1.WORLDCODE_SRC, m1.WC_ORG, m1.WC_SYMS, tag="worldcode-release")
  sites = all(rom[a:a + len(n)] == n for a, o, n in m1.SITES + m1.TEXTS)
  return sites and rom[m1.WC_ORG:m1.WC_ORG + len(code)] == code, len(code)


def verify_rom(rom, maps=None, expect_counts=None):
  """[(check name, ok, detail)] for a built ROM image. `maps` ({name: [map bytes]}) also compares every pool map; expect_counts = counts incl. index 0."""
  out = []
  r = Rom(rom)
  out.append(("size", len(rom) == ROM_SIZE, f"{len(rom):#x}"))
  out.append(("header ROM end", len(rom) >= 0x1A8 and r.u32(ROM_END_OFFSET) == ROM_SIZE - 1, f"{r.u32(ROM_END_OFFSET):#x}"))
  out.append(("checksum", len(rom) >= 0x200 and r.u16(0x18E) == r.checksum(), f"{r.u16(0x18E):#06x}"))
  try:
    counts, bases = p4a.read_header(rom)
  except ValueError as e:
    return out + [("pool header", False, str(e))]
  end = bases[3] + (counts[3] - 1) * p4a.MAP
  ordered = all(bases[k] + (counts[k] - 1) * p4a.MAP == bases[k + 1] for k in range(3)) and bases[0] == p4a.POOL_MAPS
  out.append(("pool end", ordered and end <= m1.WC_ORG, f"{end:#x} <= {m1.WC_ORG:#x}, contiguous {ordered}"))
  out.append(("counts", all(1 <= c <= MAX_COUNT for c in counts) and (expect_counts is None or counts == list(expect_counts)),
              f"{counts} (limit {MAX_COUNT}, expected {expect_counts})"))
  ok, n = wc_sites_ok(rom)
  out.append(("world code", ok, f"routine {n} B at {m1.WC_ORG:#x} and {len(m1.SITES)} sites + {len(m1.TEXTS)} strings"))
  out += intro.verify(rom, Rom.load().original)
  if maps is not None:
    same = all(p4a.pool_map(rom, k, i + 1) == m for k, nm in enumerate(NAMES) for i, m in enumerate(maps[nm]))
    out.append(("pool maps", same, "every picked map file is at its index"))
  return out


# ---- patches
def flips_apply(flips, orig_path, patch, out):
  """Apply `patch` with Floating IPS; returns the output bytes."""
  subprocess.run([flips, "--apply", str(patch), str(orig_path), str(out)], check=True, capture_output=True)
  return Path(out).read_bytes()


def selftest(orig, rom, ips, bps, tmp):
  """[(name, ok, detail)]: both patches reproduce `rom` from `orig` via kb.patchfmt (and flips if installed) and carry no
  literal run of >= RUN_LIMIT bytes found in the original."""
  res = []
  for name, patch in (("IPS", ips), ("BPS", bps)):
    runs = patchfmt.original_runs(orig, patch, RUN_LIMIT)
    longest = patchfmt.original_runs(orig, patch, 16)
    res.append((f"{name} carries no original run >= {RUN_LIMIT} B", not runs,
                f"{len(runs)} runs; longest literal run also in the original: {max((n for _, n in longest), default=0)} B"))
  for name, fn, patch in (("IPS", patchfmt.apply_ips, ips), ("BPS", patchfmt.apply_bps, bps)):
    try:
      got = fn(bytes(orig), patch)
      res.append((f"{name} applier", got == rom, f"{len(patch)} B -> {len(got)} B"))
    except patchfmt.PatchError as e:
      res.append((f"{name} applier", False, str(e)))
  flips = shutil.which("flips")
  if not flips:
    res.append(("flips", True, "SKIPPED: flips is not on PATH"))
    return res
  tmp = Path(tmp)
  src = tmp / "orig.copy"
  src.write_bytes(orig)
  for name, patch, suffix in (("IPS", ips, ".ips"), ("BPS", bps, ".bps")):
    p = tmp / ("flips-in" + suffix)
    p.write_bytes(patch)
    try:
      got = flips_apply(flips, src, p, tmp / ("flips-out" + suffix))
      res.append((f"flips {name}", got == rom, "byte for byte" if got == rom else "differs"))
    except subprocess.CalledProcessError as e:
      res.append((f"flips {name}", False, (e.stderr or b"").decode()[:100]))
  return res


def make_patches(orig, rom, out):
  """Write m1.ips and m1.bps for orig -> rom into `out`; returns (ips, bps) bytes."""
  ips = patchfmt.make_ips(orig, rom)
  bps = patchfmt.make_bps(orig, rom)
  Path(out, IPS_NAME).write_bytes(ips)
  Path(out, BPS_NAME).write_bytes(bps)
  return ips, bps


# ---- bookkeeping
def git_info():
  def run(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()
  return {"commit": run("rev-parse", "HEAD"), "dirty": bool(run("status", "--porcelain", "--untracked-files=no"))}


ORIGINAL_NAME = "King's Bounty - The Conqueror's Quest (USA).md"   # the original's usual file name, for SHA1SUMS


def write_sums(out, orig, rom, ips, bps):
  lines = [f"{sha1(orig)}  {ORIGINAL_NAME}", f"{sha1(rom)}  {ROM_NAME}", f"{sha1(ips)}  {IPS_NAME}", f"{sha1(bps)}  {BPS_NAME}"]
  (Path(out) / "SHA1SUMS").write_text("\n".join(lines) + "\n")


def write_manifest(out, orig, rom, ips, bps, digests, counts, picks, info):
  files = {ROM_NAME: rom, IPS_NAME: ips, BPS_NAME: bps}
  man = {"git": git_info(), "built": time.strftime("%Y-%m-%d %H:%M:%S"), "original_sha1": sha1(orig),
         "picks_sha1": digests, "picked_maps": {n: len(p["maps"]) for n, p in picks.items()},
         "counts_incl_index0": counts, "pool_end": info["pool_end"], "world_code_org": m1.WC_ORG, "intro_org": intro.INTRO_ORG,
         "sizes": {k: len(v) for k, v in files.items()}, "crc32": {k: f"{patchfmt.crc32(v):08x}" for k, v in files.items()},
         "sha1": {k: sha1(v) for k, v in files.items()}}
  man["crc32"]["original"] = f"{patchfmt.crc32(orig):08x}"
  (Path(out) / "manifest.json").write_text(json.dumps(man, indent=1) + "\n")
  return man


def build_release(out, picks_dir=PICKS_DIR, pool_dir=POOL_DIR, jobs=None):
  """Build everything; returns (ok, [(name, ok, detail)], paths dict). Raises SystemExit on missing inputs."""
  out = Path(out)
  out.mkdir(parents=True, exist_ok=True)
  picks, digests, maps = load_picks(picks_dir, pool_dir, jobs)
  rom_file = out / ROM_NAME
  info = m1.build_m1(rom_file, [maps[n] for n in NAMES], "normal")
  rom = rom_file.read_bytes()
  orig_rom = Rom.load()
  orig = orig_rom.original
  expect = [1 + len(picks[n]["maps"]) for n in NAMES]
  results = verify_rom(rom, maps, expect)
  ips, bps = make_patches(orig, rom, out)
  results += selftest(orig, rom, ips, bps, out / "tmp")
  shutil.rmtree(out / "tmp", ignore_errors=True)
  write_sums(out, orig, rom, ips, bps)
  write_manifest(out, orig, rom, ips, bps, digests, expect, picks, info)
  return all(ok for _, ok, _ in results), results, {"rom": rom_file, "ips": len(ips), "bps": len(bps)}


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--rom", help="the original ROM (default: $KB_ROM, else the matching file in roms/)")
  ap.add_argument("--out", default=str(OUT))
  ap.add_argument("--picks", default=str(PICKS_DIR), help="folder with the four NAME.json pick lists")
  ap.add_argument("--pool-dir", default=str(POOL_DIR), help="cache of regenerated maps")
  ap.add_argument("--jobs", type=int, default=None, help="parallel map regeneration (default: one per CPU)")
  a = ap.parse_args()
  if a.rom:
    os.environ["KB_ROM"] = str(Path(a.rom).resolve())     # every Rom.load() in this process and its workers
  t0 = time.time()
  ok, results, paths = build_release(a.out, a.picks, a.pool_dir, a.jobs)
  for name, good, detail in results:
    print(f"{'PASS' if good else 'FAIL'}  {name}: {detail}")
  print(f"patches: m1.ips {paths['ips']} B, m1.bps {paths['bps']} B; files in {a.out} ({round(time.time() - t0, 1)} s)")
  sys.exit(0 if ok else 1)


if __name__ == "__main__":
  main()
