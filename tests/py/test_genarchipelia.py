"""Archipelia generator (kb/genarchipelia.py): deterministic, passes the checker, sites at the original places, varied islands.

  python3 -m unittest discover -s tests/py -p test_genarchipelia.py
"""

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import gencommon, genarchipelia, mapcheck, pool  # noqa: E402
from kb.rom import Rom  # noqa: E402

K = genarchipelia.K
SEEDS = (1, 3, 4, 5, 6)
VARIETY_SEEDS = tuple(s for s in range(1, 19) if s != 11)   # 17 seeds
# 7 of pool seeds 1-120 make no map (11, 24, 25, 50, 63, 83, 110: too few islands, or spots and pockets over Archipelia's tight limits)
ROM = None
CACHE = {}


def setUpModule():
  global ROM
  try:
    ROM = bytes(Rom.load().data)
  except SystemExit as e:
    raise RuntimeError(f"original ROM not available: {e}")


def maps_for(seed):
  if seed not in CACHE:
    CACHE[seed] = gencommon.generate(ROM, "archipelia", seed)[0]
  return CACHE[seed]


def land_components(raw):
  """4-connected landmasses (every non-water tile) of a raw map."""
  cells = {(i % 64, i // 64) for i, t in enumerate(raw) if not (0x14 <= (t & 0x7F) <= 0x20)}
  return gencommon.components(cells)


class Generator(unittest.TestCase):
  def test_registered(self):
    self.assertIn("archipelia", gencommon.load_themes())

  def test_deterministic(self):
    a = gencommon.generate(ROM, "archipelia", 3)[0]
    self.assertEqual(a, gencommon.generate(ROM, "archipelia", 3)[0])
    self.assertNotEqual(maps_for(1)[K], maps_for(3)[K])

  def test_other_continents_are_the_originals(self):
    orig = mapcheck.MapSet.from_rom(ROM)
    for k in range(4):
      if k != K:
        self.assertEqual(maps_for(1)[k], orig.raw[k])

  def test_checker_passes(self):
    for seed in SEEDS:
      maps = mapcheck.MapSet(maps_for(seed))
      self.assertEqual([str(f) for f in mapcheck.errors(mapcheck.check(maps, ROM))], [], f"seed {seed}")
      self.assertEqual(mapcheck.edge_mismatches(maps)[K], [], f"seed {seed}: edge tiles")
      lone, diag = mapcheck.block2x2_violations(lambda x, y: maps.tile(K, x, y))
      self.assertEqual((lone, diag), ([], []), f"seed {seed}: 2x2 rule")

  def test_sites_keep_original_places(self):
    orig = mapcheck.MapSet.from_rom(ROM).raw[K]
    for seed in SEEDS:
      new = maps_for(seed)[K]
      for v in sorted({t for t in orig if t & 0x80}):
        want = [i for i, t in enumerate(orig) if t == v]
        self.assertEqual([i for i, t in enumerate(new) if t == v], want, f"seed {seed}: marker {v:#04x}")
      for i, t in enumerate(orig):
        if 1 <= t <= 7:
          self.assertEqual(new[i], t, f"seed {seed}: castle tile at {i % 64},{i // 64}")

  def test_many_islands_and_one_sea(self):
    """At least 5 islands, every island touches the open sea, which holds the arrival tile and every dock."""
    sites = gencommon.Sites(ROM, K)
    for seed in SEEDS:
      raw = maps_for(seed)[K]
      self.assertGreaterEqual(len(land_components(raw)), 5, f"seed {seed}")
      water = {(i % 64, i // 64) for i, t in enumerate(raw) if 0x14 <= t <= 0x20}
      sea = next(c for c in gencommon.components(water) if sites.arrival in c)
      for d in sites.docks:
        self.assertIn(d, sea, f"seed {seed}: dock {d} outside the open sea")
      for isl in land_components(raw):
        self.assertTrue(any(q in sea for p in isl for q in mapcheck.n4(*p)), f"seed {seed}: island without shore on the sea")

  def test_island_counts_differ(self):
    """The style vector (not only the noise) varies the island count, sizes and terrain between seeds."""
    counts, sizes, terrain = set(), set(), set()
    for seed in range(1, 31):
      plan = genarchipelia.ArchipeliaPlan(gencommon.Sites(ROM, K), random.Random(seed * 1000), seed)
      try:
        plan.build()
        raw = plan.tiles()
      except gencommon.Fail:
        continue
      counts.add(plan.islands)
      sizes.add(max(len(c) for c in land_components(raw)))
      terrain.add(sum(1 for y in range(64) for x in range(64) if plan.cls[y][x] in (gencommon.WOODS, gencommon.MOUNT, gencommon.DESERT)) // 20)
    self.assertGreaterEqual(len(counts), 4)
    self.assertGreaterEqual(max(counts) - min(counts), 4)
    self.assertGreaterEqual(len(sizes), 10)          # fewer, larger islands since the second design pass (main island 40-60% of the land)
    self.assertGreaterEqual(len(terrain), 5)

  def test_water_share_and_terrain(self):
    """Water is 50..72% of the terrain cells (sites masked), at least 5 islands (the original has 5), and woods and mountains are real parts of the land."""
    ctx = pool.Context(ROM)
    shares = []
    for seed in VARIETY_SEEDS:
      raw = maps_for(seed)[K]
      f = pool.class_fractions(ctx.classes(K, raw))
      self.assertTrue(0.5 <= f[0] <= 0.72, f"seed {seed}: water {f[0]:.2f}")
      self.assertGreaterEqual(len(land_components(raw)), 5, f"seed {seed}")
      shares.append(f)
    mean = lambda i: sum(f[i] for f in shares) / len(shares)   # noqa: E731
    self.assertGreaterEqual(mean(3) + mean(4), 0.07, "woods + mountains")      # classes: water, grass, desert, mountains, woods
    self.assertGreaterEqual(mean(3), 0.03)
    self.assertGreaterEqual(mean(4), 0.03)
    self.assertLessEqual(mean(1), 0.36, "grass share")

  def test_one_main_island_and_joined_walls(self):
    """Fewer, bigger islands than iteration 1 and walls in larger pieces (second design pass: 8-20 islands, main 33-46% of the
    land, wall pieces 58; the original: 5 islands, main 58%, wall pieces 529). Measured on these seeds: 5-12 islands, main
    mean 0.47, wall pieces mean 95."""
    walls, mains = [], []
    for seed in VARIETY_SEEDS:
      raw = maps_for(seed)[K]
      land = pool.land_pieces(raw)
      self.assertLessEqual(land["islands"], 16, f"seed {seed}")
      mains.append(land["main"])
      walls.append(pool.wall_pieces(raw))
    self.assertGreaterEqual(sum(mains) / len(mains), 0.42)
    self.assertGreaterEqual(sum(walls) / len(walls), 80)

  def test_maps_differ_clearly(self):
    """Mean pairwise terrain similarity (equal classes over the unmasked cells) of 16 seeds stays low, no pair is near-identical."""
    ctx = pool.Context(ROM)
    bs = {s: pool.class_bitsets(ctx.classes(K, maps_for(s)[K])) for s in VARIETY_SEEDS}
    sims = list(pool.pairwise_similarity(bs).values())
    self.assertLessEqual(sum(sims) / len(sims), 0.70)
    self.assertLessEqual(max(sims), 0.85)

  def test_clearings_vary_per_seed(self):
    """The small sites get 3x3, plus-shaped or single-path clearings (per seed weights); towns keep their 3x3."""
    sizes = set()
    for seed in range(1, 21):
      plan = genarchipelia.ArchipeliaPlan(gencommon.Sites(ROM, K), random.Random(seed * 1000), seed)
      plan.water_zones()
      plan.plan_sites()
      sizes.add(len(plan.clear) // 15)
      for p in plan.s.towns:
        self.assertLessEqual({(p[0] + a, p[1] + b) for a in (-1, 0, 1) for b in (-1, 0, 1)} - plan.keepw, plan.clear)
    self.assertGreaterEqual(len(sizes), 5)

  def test_styles_are_drawn_from_the_seed_only(self):
    self.assertEqual(genarchipelia.Style.draw(9), genarchipelia.Style.draw(9))
    self.assertNotEqual(genarchipelia.Style.draw(9), genarchipelia.Style.draw(10))


if __name__ == "__main__":
  unittest.main()
