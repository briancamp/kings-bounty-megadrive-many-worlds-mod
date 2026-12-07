#!/usr/bin/env python3
"""Seeded world state (P4b): does a world match? which RAM fields depend on the world seed?

  python3 tools/p4b_world.py compare A.bin B.bin            # two 64 KB work-RAM dumps (harness `dumpram`) right after a new game
  python3 tools/p4b_world.py measure [--rom build/p4a/p4a.md] [--tuple 1,2,1,2] [--waits 0,13,37,91]
  python3 tools/p4b_world.py roundtrip [--rom ROM] [--tuple 1,2,1,2]   # new game -> in-game code -> title "password" entry -> compare

`measure`: new games on a P4a/M1 ROM with the same forced map tuple ($FF5624.. + $FF5628 = 0xA5) but different start timing (extra frames
before power-on input), plus one repeat of the first timing (determinism control). Pairwise comparison per field (`FIELDS`) and for the whole
work RAM minus known noise; summary <= 20 lines on stdout, details in build/p4b/world/measure.txt. Library use: `fields(ram)`, `compare(a, b)`.
"""

import argparse
import itertools
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import offsets  # noqa: E402

OUT = ROOT / "build/p4b/world"
RAM_BASE = 0xFF0000
MAP = offsets.MAP_SIZE
ARTIFACT_TILES = {0x12, 0x13, 0x49, 0x4A, 0x4B, 0x4C, 0x4D, 0x4E}

# name: (address, length) - the world as a new game leaves it. Seed-derived and Random()-derived state both live here.
FIELDS = {
  "map RAM": (offsets.MAP_RAM, 4 * MAP),
  "castle occupants $FFE858": (0xFFE858, 27),
  "sceptre cont $FFE8A6": (0xFFE8A6, 1),
  "sceptre x $FFE8A8": (0xFFE8A8, 1),
  "sceptre y $FFE8AA": (0xFFE8AA, 1),
  "map chest x $FFF12E": (0xFFF12E, 4),
  "map chest y $FFF132": (0xFFF132, 4),
  "orb x $FFF136": (0xFFF136, 4),
  "orb y $FFF13A": (0xFFF13A, 4),
  "monster x $FFF14E": (0xFFF14E, 160),
  "monster y $FFF1EE": (0xFFF1EE, 160),
  "world seed $FFFF3E": (0xFFFF3E, 2),
}
# Not world state: frame counter + the timing-derived animation bytes, Random() state, the stack and free RAM below the map copy.
NOISE = [(0xFF0000, 0xFF9C52), (0xFFE4E0, 0xFFE500), (0xFFFF40, 0xFFFF4C)]


def fields(ram):
  """{name: bytes} of the world fields in a 64 KB work-RAM dump."""
  return {n: bytes(ram[a - RAM_BASE:a - RAM_BASE + ln]) for n, (a, ln) in FIELDS.items()}


def artifact_positions(ram):
  """[(continent, x, y, tile)] of the artifact tiles in the RAM map (the 'artifact / chest positions' of the world)."""
  m = ram[offsets.MAP_RAM - RAM_BASE:offsets.MAP_RAM - RAM_BASE + 4 * MAP]
  return [(i // MAP, i % 64, (i % MAP) // 64, t) for i, t in enumerate(m) if t in ARTIFACT_TILES]


def compare(a, b):
  """{field: number of differing bytes}, with 'artifact positions' as 0/1 and 'RAM outside the fields and noise' as bytes; 0 = match."""
  fa, fb = fields(a), fields(b)
  res = {n: sum(x != y for x, y in zip(fa[n], fb[n])) for n in FIELDS}
  res["artifact positions"] = int(artifact_positions(a) != artifact_positions(b))
  res["other RAM"] = len(other_diff(a, b))
  return res


def map_diff_nonchest(a, b):
  """Differing map RAM bytes that are not chest-spot re-rolls (a tile 0x0B on either side: the game re-rolls those with Random)."""
  o = offsets.MAP_RAM - RAM_BASE
  return sum(1 for x, y in zip(a[o:o + 4 * MAP], b[o:o + 4 * MAP]) if x != y and 0x0B not in (x, y))


def other_diff(a, b):
  """Addresses that differ outside FIELDS and NOISE."""
  skip = [(x, x + ln) for x, ln in FIELDS.values()] + NOISE
  return [RAM_BASE + i for i in range(len(a)) if a[i] != b[i] and not any(lo <= RAM_BASE + i < hi for lo, hi in skip)]


def runs(addrs):
  """Group addresses into (first, last) ranges (gap <= 8 merges)."""
  out = []
  for x in sorted(addrs):
    if out and x - out[-1][1] <= 8:
      out[-1][1] = x
    else:
      out.append([x, x])
  return out


def map_tile_diff(a, b):
  """Differing map tiles as {(old, new): count} for a vs b (shows what kind of tile the seed moves)."""
  ma = a[offsets.MAP_RAM - RAM_BASE:offsets.MAP_RAM - RAM_BASE + 4 * MAP]
  mb = b[offsets.MAP_RAM - RAM_BASE:offsets.MAP_RAM - RAM_BASE + 4 * MAP]
  d = {}
  for x, y in zip(ma, mb):
    if x != y:
      d[(x, y)] = d.get((x, y), 0) + 1
  return d


# ---- MAME runs
def newgame_steps(extra_wait, tuple_, dump):
  """Step lines: power-on wait, forced tuple, new game as the Knight on Normal, dump the RAM when the overworld is up."""
  L = [f"wait {extra_wait}"] if extra_wait else []
  L += ["p4b_boot"]
  if tuple_:
    from kb import p4a
    L += [f"poke8 {p4a.RAM_MAP_IDX + k:X} {i:02X}" for k, i in enumerate(tuple_)] + [f"poke8 {p4a.RAM_MAP_FORCE:X} {p4a.FORCE_MAGIC:X}"]
  return L + ["p4b_title 0", "press Start", "wait 180", "press Start", "waitram8 FFE472 01 1500", "wait 20", f"dumpram p4b/{dump}.bin"]


def run_mame(rom, name, lines):
  import p4b_flows
  return p4b_flows.run_steps(rom, lines, name)


def dump_of(name):
  p = ROOT / f"build/mame/p4b/{name}.bin"
  return p.read_bytes() if p.exists() else b""


def measure(rom, tuple_, waits):
  import concurrent.futures as cf
  OUT.mkdir(parents=True, exist_ok=True)
  jobs = [(f"w{w}", w) for w in waits] + [(f"w{waits[0]}b", waits[0])]
  with cf.ThreadPoolExecutor(6) as ex:
    futs = {n: ex.submit(run_mame, rom, f"world-{n}", newgame_steps(w, tuple_, f"world-{n}")) for n, w in jobs}
    logs = {n: f.result() for n, f in futs.items()}
  rams = {n: dump_of(f"world-{n}") for n, _ in jobs}
  bad = [n for n, r in rams.items() if len(r) != 0x10000 or "TIMEOUT" in logs[n][0]]
  if bad:
    raise SystemExit(f"runs failed: {bad} (see build/p4b/world-*.log)")
  return rams


def report(rams, label):
  names = list(rams)
  pairs = [(a, b) for a, b in itertools.combinations(names, 2)]
  seeds = {n: int.from_bytes(fields(r)["world seed $FFFF3E"], "big") for n, r in rams.items()}
  tab = {p: compare(rams[p[0]], rams[p[1]]) for p in pairs}
  lines = [f"{label}: {len(names)} new games ({', '.join(f'{n} seed {s:04X}' for n, s in seeds.items())})"]
  keys = list(FIELDS) + ["artifact positions", "other RAM"]
  detail = list(lines)
  twin = [p for p in pairs if p[1].startswith(p[0]) and p[1].endswith("b")]   # same timing twice = determinism control
  diff_pairs = [p for p in pairs if p not in twin and seeds[p[0]] != seeds[p[1]]]
  for k in keys:
    changed = sum(1 for p in diff_pairs if tab[p][k])
    ctl = all(tab[p][k] == 0 for p in twin)
    lines.append(f"  {k:28s} differs in {changed}/{len(diff_pairs)} pairs with different seeds"
                 + ("" if ctl else "  [NOT deterministic on the repeat]"))
    detail.append(f"{k}: " + " ".join(f"{a}-{b}:{tab[(a, b)][k]}" for a, b in pairs))
  a, b = diff_pairs[0]
  td = map_tile_diff(rams[a], rams[b])
  detail.append(f"map tile changes {a}-{b} (old->new: count): " + ", ".join(f"{x:02X}->{y:02X}:{n}" for (x, y), n in sorted(td.items())))
  detail.append(f"artifacts {a}: {artifact_positions(rams[a])}\nartifacts {b}: {artifact_positions(rams[b])}")
  od = runs(other_diff(rams[a], rams[b]))
  detail.append(f"other RAM {a}-{b}: " + " ".join(f"{x:06X}-{y:06X}" for x, y in od))
  lines.append(f"  other-RAM runs ({a} vs {b}): " + " ".join(f"{x:06X}" + (f"-{y:06X}" if y != x else "") for x, y in od[:14]) + (" ..." if len(od) > 14 else ""))
  (OUT / "measure.txt").write_text("\n".join(detail) + "\n")
  return lines, tab, diff_pairs


def cmd_compare(a):
  ra, rb = Path(a.a).read_bytes(), Path(a.b).read_bytes()
  res = compare(ra, rb)
  for k, v in res.items():
    print(f"{'same' if not v else 'DIFF':5s} {k}: {v}")
  sys.exit(0 if not any(res.values()) else 1)


def cmd_measure(a):
  tuple_ = tuple(int(x) for x in a.tuple.split(",")) if a.tuple else None
  waits = [int(x) for x in a.waits.split(",")]
  rams = measure(a.rom, tuple_, waits)
  lines, _, _ = report(rams, f"seed dependence on {Path(a.rom).name}, forced tuple {a.tuple}")
  print("\n".join(lines))
  print(f"details: {OUT / 'measure.txt'}")


def cmd_roundtrip(a):
  import p4b_flows
  tuple_ = tuple(int(x) for x in a.tuple.split(",")) if a.tuple else None
  OUT.mkdir(parents=True, exist_ok=True)
  force = ([f"poke8 {0xFF5624 + k:X} {i:02X}" for k, i in enumerate(tuple_)] + ["poke8 FF5628 A5"]) if tuple_ else []
  game = ["p4b_boot"] + force + ["p4b_title 0", "press Start", "wait 180", "press Start", "waitram8 FFE472 01 1500", "wait 20",
                                  "dumpram p4b/rt-a.bin", "p4b_getpw", f"p4b_text p4b/rt-code.txt"]
  log, _ = p4b_flows.run_steps(a.rom, game, "rt-a")
  codes = p4b_flows.parse_texts(log)
  code = next((c for k, c in codes if k == "show"), None)
  if not code:
    raise SystemExit("no code shown")
  load = ["p4b_boot"] + force + ["p4b_title 4", f"p4b_pwtype {code}", "press Start", "waitram8 FFE472 01 1500", "wait 20", "dumpram p4b/rt-b.bin"]
  log2, rc = p4b_flows.run_steps(a.rom, load, "rt-b")
  ra, rb = dump_of("rt-a"), dump_of("rt-b")
  if len(rb) != 0x10000:
    raise SystemExit(f"password game did not start: {log2[-300:]}")
  res = compare(ra, rb)
  print(f"code {code}")
  for k, v in res.items():
    print(f"  {'same' if not v else 'DIFF':5s} {k}: {v}")


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="cmd", required=True)
  c = sub.add_parser("compare")
  c.add_argument("a")
  c.add_argument("b")
  c.set_defaults(fn=cmd_compare)
  for name, fn in (("measure", cmd_measure), ("roundtrip", cmd_roundtrip)):
    m = sub.add_parser(name)
    m.add_argument("--rom", default=str(ROOT / "build/p4a/p4a.md"))
    m.add_argument("--tuple", default="1,2,1,2", help="forced map indexes a,b,c,d ('' = let the selector pick)")
    m.add_argument("--waits", default="0,13,37,91", help="extra frames before the first input (one new game each)")
    m.set_defaults(fn=fn)
  a = ap.parse_args()
  a.fn(a)


if __name__ == "__main__":
  main()
