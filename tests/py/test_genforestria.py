"""Forestria generator (kb/genforestria.py): deterministic, passes the checker, keeps every site where the original has it,
mostly woods, and every seed draws a different style.

  python3 -m unittest discover -s tests/py -p test_genforestria.py
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import genforestria, mapcheck  # noqa: E402
from kb.rom import Rom  # noqa: E402

K = genforestria.K
SEEDS = (1, 2, 3, 4, 5)
ROM = None
CACHE = {}


def setUpModule():
  global ROM
  try:
    ROM = bytes(Rom.load().data)
  except SystemExit as e:
    raise RuntimeError(f"original ROM not available: {e}")


def forest_map(seed):
  """The generated Forestria raw map for `seed` (cached)."""
  if seed not in CACHE:
    CACHE[seed] = genforestria.generate(ROM, seed)[0]
  return CACHE[seed]


def woods_share(raw):
  return sum(1 for t in raw if 0x21 <= t <= 0x2D) / len(raw)


class Generator(unittest.TestCase):
  def test_deterministic(self):
    self.assertEqual(genforestria.generate(ROM, 3)[0], forest_map(3))
    self.assertNotEqual(forest_map(1)[K], forest_map(2)[K])

  def test_other_continents_are_the_originals(self):
    orig = mapcheck.MapSet.from_rom(ROM)
    for k in (0, 2, 3):
      self.assertEqual(forest_map(1)[k], orig.raw[k])

  def test_checker_passes(self):
    for seed in SEEDS:
      maps = mapcheck.MapSet(forest_map(seed))
      self.assertEqual([str(f) for f in mapcheck.errors(mapcheck.check(maps, ROM))], [], f"seed {seed}")
      self.assertEqual(mapcheck.edge_mismatches(maps)[K], [], f"seed {seed}: edge tiles")
      lone, diag = mapcheck.block2x2_violations(lambda x, y: maps.tile(K, x, y))
      self.assertEqual((lone, diag), ([], []), f"seed {seed}: 2x2 rule")

  def test_sites_keep_original_places(self):
    orig = mapcheck.MapSet.from_rom(ROM).raw[K]
    for seed in SEEDS:
      new = forest_map(seed)[K]
      for v in sorted({t for t in orig if t & 0x80}):
        want = [i for i, t in enumerate(orig) if t == v]
        self.assertEqual([i for i, t in enumerate(new) if t == v], want, f"seed {seed}: marker {v:#04x}")
      for i, t in enumerate(orig):
        if 1 <= t <= 7:
          self.assertEqual(new[i], t, f"seed {seed}: castle tile at {i % 64},{i // 64}")
    counts = {v: sum(1 for t in orig if t == v) for v in (0x85, 0x8A, 0x90, 0x91, 0x8B)}
    self.assertEqual(counts, {0x85: 6, 0x8A: 6, 0x90: 21, 0x91: 27, 0x8B: 66})
    self.assertEqual({v: sum(1 for t in forest_map(2)[K] if t == v) for v in counts}, counts)

  def test_arrival_water_touches_land(self):
    """R07: (1,37) is water that reaches the west edge and touches land."""
    raw = forest_map(4)[K]
    self.assertTrue(0x14 <= raw[37 * 64 + 1] <= 0x20)
    self.assertTrue(any(raw[37 * 64 + x] == 0x8A or raw[37 * 64 + x] < 0x14 for x in range(2, 5)))


class Routes(unittest.TestCase):
  def test_every_town_and_castle_has_a_quiet_foot_route(self):
    """The tour bot plans over quiet tiles only: no chest, sign or army spot may plug a corridor (nothing SKIPPED)."""
    sys.path.insert(0, str(ROOT / "tools"))
    import tour
    tabs = mapcheck.Tables(ROM)
    for seed in SEEDS:
      targets, skipped = tour.plan(mapcheck.MapSet(forest_map(seed)), K, tables=tabs)
      self.assertEqual(skipped, [], f"seed {seed}")
      self.assertEqual(len(targets), 12, f"seed {seed}: 6 castles + 6 towns")


class Styles(unittest.TestCase):
  def test_style_vectors_differ(self):
    styles = [genforestria.Style.draw(seed) for seed in range(1, 41)]
    self.assertGreaterEqual(len({st.coast_kind for st in styles}), 4)
    self.assertGreaterEqual(len({st.scale for st in styles}), 3)
    self.assertGreaterEqual(len({st.bays for st in styles}), 4)
    self.assertGreaterEqual(len({st.loops for st in styles}), 4)
    self.assertGreaterEqual(len({round(st.lakes, 2) for st in styles}), 8)
    self.assertEqual(genforestria.Style.draw(9), genforestria.Style.draw(9))

  def test_woods_share_spread(self):
    shares = [woods_share(forest_map(s)[K]) for s in range(1, 31)]
    self.assertGreater(max(shares) - min(shares), 0.15)
    self.assertGreater(sorted(shares)[len(shares) // 2], 0.2, "woods are a major terrain class")
    self.assertGreater(len({round(s, 2) for s in shares}), 15)

  def test_forest_theme_shares(self):
    """Seeds 1..20 (sites masked): woods are the largest wall class on average and in most seeds, grass at most 45% (corridors
    and pockets; R18 keeps every open square small), mountain ranges in most seeds and differing per seed, sand only in the
    2x2 monster fords."""
    from kb import pool
    ctx = pool.Context()
    shares = []
    for seed in range(1, 21):
      cells = [c for c in ctx.classes(K, forest_map(seed)[K]) if c >= 0]
      shares.append([cells.count(c) / len(cells) for c in range(5)])    # water, grass, desert, mountains, woods
    mean = [sum(col) / len(shares) for col in zip(*shares)]
    self.assertGreaterEqual(mean[4], 0.22, "woods")
    self.assertGreater(mean[4], 1.5 * mean[3], "woods before mountains")
    self.assertLessEqual(mean[1], 0.45, "grass")
    self.assertTrue(0.02 <= mean[3] <= 0.20, f"mountains {mean[3]:.3f}")
    self.assertLessEqual(mean[2], 0.02, "sand: fords only")
    self.assertGreaterEqual(sum(1 for sh in shares if sh[4] > sh[3]), 14, "woods before mountains in most seeds")
    self.assertGreaterEqual(sum(1 for sh in shares if sh[3] >= 0.03), 10, "mountain ranges in most seeds")
    self.assertGreater(max(sh[3] for sh in shares) - min(sh[3] for sh in shares), 0.08, "mountain share varies per seed")

  def test_inland_docks_have_water(self):
    """Every dock is water and has water or land of a bay next to it (boats can leave the quay): a bay cell touches the dock."""
    tabs = mapcheck.Tables(ROM)
    for seed in SEEDS:
      raw = forest_map(seed)[K]
      for (k, *_), dock in zip(tabs.towns, tabs.docks):
        if k == K:
          x, y = dock
          self.assertTrue(0x14 <= raw[y * 64 + x] <= 0x20, f"seed {seed}: dock {dock} is not water")
          wet = sum(1 for a, b in mapcheck.n4(x, y) if mapcheck.inb(a, b) and 0x14 <= raw[b * 64 + a] <= 0x20)
          self.assertGreaterEqual(wet, 1, f"seed {seed}: dock {dock} has no water around")


if __name__ == "__main__":
  unittest.main()
