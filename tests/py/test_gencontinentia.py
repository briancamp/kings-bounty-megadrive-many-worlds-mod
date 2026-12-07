"""Continentia generator (kb/gencontinentia.py): deterministic, passes the checker, keeps the sites and the King's valley.

  python3 -m unittest discover -s tests/py -p test_gencontinentia.py
"""

import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import gencommon, gencontinentia, mapcheck  # noqa: E402
from kb.rom import Rom  # noqa: E402

K = gencontinentia.K
SEEDS = (1, 2, 3, 4, 5)
VALLEY_SEEDS = range(1, 31)
ROM = None
ORIG = None
CACHE = {}


def setUpModule():
  global ROM, ORIG
  try:
    ROM = bytes(Rom.load().data)
  except SystemExit as e:
    raise RuntimeError(f"original ROM not available: {e}")
  ORIG = mapcheck.MapSet.from_rom(ROM).raw[K]


def maps_for(seed):
  if seed not in CACHE:
    CACHE[seed] = gencontinentia.generate(ROM, seed)
  return CACHE[seed][0]


def flood(raw):
  """The checker's valley: 8-connected 0x00 flood from the King's start, barriers excluded (normalized tiles)."""
  norm = [t & 0x7F for t in raw]
  seen, dq = {mapcheck.START}, deque([mapcheck.START])
  while dq:
    for q in mapcheck.n8(*dq.popleft()):
      if mapcheck.inb(*q) and q not in seen and q not in mapcheck.BARRIERS and norm[q[1] * 64 + q[0]] == 0:
        seen.add(q)
        dq.append(q)
  return seen


class Generator(unittest.TestCase):
  def test_registered(self):
    self.assertIs(gencommon.THEMES["continentia"], gencontinentia.ContinentiaPlan)
    self.assertEqual(gencontinentia.ContinentiaPlan.K, 0)

  def test_deterministic(self):
    a = gencontinentia.generate(ROM, 3)
    b = gencontinentia.generate(ROM, 3)
    self.assertEqual(a, b)
    self.assertNotEqual(maps_for(1)[K], maps_for(2)[K])

  def test_independent_of_hash_seed(self):
    """Same seed, same bytes in separate processes with different str hash seeds (set order of the class letters).
    Seed 54 tied MOUNT/WOODS in plug_open and differed by PYTHONHASHSEED before the tie-break was sorted."""
    root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory() as tmp:
      runs = [subprocess.Popen([sys.executable, "tools/gen_continent.py", "--continent", "continentia", "--seed", "54",
                                "--out", f"{tmp}/h{h}"], cwd=root, env={**os.environ, "PYTHONHASHSEED": str(h)},
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for h in (1, 2, 3)]
      for r in runs:
        self.assertEqual(r.wait(timeout=600), 0, r.stderr.read().decode()[-500:])
      out = [(Path(tmp) / f"h{h}" / "continentia.bin").read_bytes() for h in (1, 2, 3)]
    self.assertEqual(out[0], out[1])
    self.assertEqual(out[0], out[2])

  def test_other_continents_are_the_originals(self):
    orig = mapcheck.MapSet.from_rom(ROM)
    for k in range(1, 4):
      self.assertEqual(maps_for(1)[k], orig.raw[k])

  def test_checker_passes(self):
    for seed in SEEDS:
      maps = mapcheck.MapSet(maps_for(seed))
      self.assertEqual([str(f) for f in mapcheck.errors(mapcheck.check(maps, ROM))], [], f"seed {seed}")
      self.assertEqual(mapcheck.edge_mismatches(maps)[K], [], f"seed {seed}: R10 strict (no exceptions on the new map)")
      lone, diag = mapcheck.block2x2_violations(lambda x, y: maps.tile(K, x, y))
      self.assertEqual((lone, diag), ([], []), f"seed {seed}: R12")

  def test_few_attempts(self):
    """Robust, not lucky: at most 30 retries per seed and 8 on average over these seeds (pool seeds 1-60 under the
    per-continent R16-R19 limits: mean 5.1 attempts, max 28)."""
    used = []
    for seed in SEEDS:
      maps_for(seed)
      used.append(CACHE[seed][1])
      self.assertLessEqual(CACHE[seed][1], 30, f"seed {seed}")
    self.assertLessEqual(sum(used) / len(used), 8, used)

  def test_sites_keep_original_places_and_counts(self):
    for seed in SEEDS:
      new = maps_for(seed)[K]
      for v in sorted({t for t in ORIG if t & 0x80}):
        want = [i for i, t in enumerate(ORIG) if t == v]
        self.assertEqual([i for i, t in enumerate(new) if t == v], want, f"seed {seed}: marker {v:#04x}")
      for i, t in enumerate(ORIG):                         # castle bodies and approaches
        if 1 <= t <= 7:
          self.assertEqual(new[i], t, f"seed {seed}: castle tile at {i % 64},{i // 64}")
      counts = Counter(new)
      self.assertEqual({v: counts[v] for v in (0x85, 0x8A, 0x91, 0x8B, 0x90, 0x8C, 0x8E)},
                       {0x85: 12, 0x8A: 11, 0x91: 35, 0x8B: 75, 0x90: 22, 0x8C: 1, 0x8E: 1}, f"seed {seed}")
      self.assertEqual(new[19 * 64 + 11], 0x8E, "Archmage alcove (R11)")


class Valley(unittest.TestCase):
  def test_box_covers_everything_the_valley_touches(self):
    cover = gencontinentia.valley_cover(ORIG)
    x0, x1, y0, y1 = gencontinentia.valley_box(ORIG)
    self.assertEqual((x0, x1, y0, y1), gencontinentia.VALLEY_BOX)
    for name, cells in cover.items():
      for x, y in cells:
        self.assertTrue(x0 <= x <= x1 and y0 <= y <= y1, f"{name} cell ({x},{y}) outside the box")
    self.assertEqual(len(cover["flood"]), 26)
    self.assertEqual(cover["flood"], flood(ORIG))
    # every neighbour of the flood is inside the box and is not 0x00 (sealed), except the three barriers
    for x, y in cover["flood"]:
      for q in mapcheck.n8(x, y):
        if q not in cover["flood"] and q not in mapcheck.BARRIERS:
          self.assertTrue(x0 <= q[0] <= x1 and y0 <= q[1] <= y1)
          self.assertNotEqual(ORIG[q[1] * 64 + q[0]] & 0x7F, 0, f"flood leaks at {q}")
    # the box is minimal: dropping any border line loses a covered cell
    allc = set().union(*cover.values())
    self.assertEqual((min(c[0] for c in allc), max(c[0] for c in allc), min(c[1] for c in allc), max(c[1] for c in allc)), (x0, x1, y0, y1))

  def test_valley_bytes_identical_seeds_1_to_30(self):
    x0, x1, y0, y1 = gencontinentia.VALLEY_BOX
    for seed in VALLEY_SEEDS:
      new = maps_for(seed)[K]
      for y in range(y0, y1 + 1):
        self.assertEqual(new[y * 64 + x0:y * 64 + x1 + 1], ORIG[y * 64 + x0:y * 64 + x1 + 1], f"seed {seed}: box row {y}")

  def test_valley_sealed_and_barriers(self):
    for seed in VALLEY_SEEDS:
      new = maps_for(seed)[K]
      self.assertEqual(flood(new), flood(ORIG), f"seed {seed}: valley flood")
      self.assertEqual([(i % 64, i // 64) for i, t in enumerate(new) if t == 0x80], sorted(mapcheck.BARRIERS, key=lambda p: (p[1], p[0])))
      self.assertEqual(new[mapcheck.START[1] * 64 + mapcheck.START[0]], 0)
      near = {q for p in flood(new) for q in mapcheck.n8(*p)}
      self.assertFalse([p for p in near if new[p[1] * 64 + p[0]] == 0x91], f"seed {seed}: army spot next to the valley")
      findings = mapcheck.check(mapcheck.MapSet(maps_for(seed)), ROM)
      self.assertEqual([f for f in findings if f.rule in ("R02", "R06", "R07", "R11")], [], f"seed {seed}")

  def test_arrival_water_and_sailing_route(self):
    for seed in SEEDS:
      new = maps_for(seed)[K]
      ax, ay = 11, 1
      self.assertTrue(0x14 <= new[ay * 64 + ax] <= 0x20)
      self.assertTrue(all(0x14 <= new[y * 64 + ax] <= 0x20 for y in range(0, ay + 1)), "arrival water reaches the south edge")
      codes = {f.rule for f in mapcheck.errors(mapcheck.check(mapcheck.MapSet(maps_for(seed)), ROM))}
      self.assertNotIn("R09", codes)

  def test_pin_ring_matches_original_families(self):
    sites = gencommon.Sites(ROM, K)
    plan = gencontinentia.ContinentiaPlan(sites, __import__("random").Random(1), 1)
    for (x, y), c in plan.pin.items():
      fam = mapcheck.edge_family(ORIG[y * 64 + x] & 0x7F)
      self.assertEqual(c, gencontinentia.FAMILY_CLASS[fam])


class Style(unittest.TestCase):
  def test_styles_differ(self):
    styles = [gencontinentia.Style.draw(s) for s in range(1, 61)]
    self.assertGreaterEqual(len({round(st.lakes, 3) for st in styles}), 8)
    self.assertGreaterEqual(len({st.basin for st in styles}), 4)
    self.assertGreaterEqual(len({st.bays for st in styles}), 4)
    self.assertGreaterEqual(len({st.loops for st in styles}), 4)
    self.assertGreaterEqual(len({round(w, 1) for st in styles for w in st.weights.values()}), 6)
    self.assertGreater(max(st.coast["power"] for st in styles) - min(st.coast["power"] for st in styles), 2.0)
    self.assertEqual(gencontinentia.Style.draw(9), gencontinentia.Style.draw(9))

  def test_mixed_continent_and_maps_differ(self):
    seeds = range(1, 9)
    shares = []
    for seed in seeds:
      raw = maps_for(seed)[K]
      fam = Counter(mapcheck.edge_family(t & 0x7F) for t in raw)
      land = sum(fam[f] for f in "GFDM")
      shares.append({f: fam[f] / land for f in "GFDM"})
      self.assertLess(shares[-1]["G"], 0.7, f"seed {seed}")
      self.assertGreater(shares[-1]["M"], 0.02, f"seed {seed}")
      self.assertGreater(fam["W"] / 4096, 0.2, f"seed {seed}: a sea around")
    for f in "FM":                                             # the original: woods 12%, mountains 18%, sand 7% of all cells
      self.assertGreater(max(s[f] for s in shares) - min(s[f] for s in shares), 0.05, f"{f}: share varies across seeds")
    self.assertTrue(sum(1 for s in shares if min(s[f] for f in "FM") >= 0.08) >= 5, "most seeds mix woods and mountains")
    self.assertTrue(sum(1 for s in shares if s["D"] > 0) >= 4, "some sand")
    for a in range(1, 5):                                       # layouts differ clearly: > 25% of the terrain cells change class
      for b in range(a + 1, 6):
        ra, rb = maps_for(a)[K], maps_for(b)[K]
        diff = sum(1 for p, q in zip(ra, rb) if mapcheck.edge_family(p & 0x7F) != mapcheck.edge_family(q & 0x7F))
        self.assertGreater(diff, 0.25 * 4096 * 0.7, f"seeds {a},{b}")


if __name__ == "__main__":
  unittest.main()
