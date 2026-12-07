"""Generator core (kb/gencommon.py): sites for every continent, determinism, fixed-tile hook, CLI registry.

  python3 -m unittest discover -s tests/py -p test_gencommon.py
"""

import random
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import gencommon, gensaharia, mapcheck, rules  # noqa: E402
from kb.gencommon import GRASS, Plan, Sites  # noqa: E402
from kb.rom import Rom  # noqa: E402

ROM = None


def setUpModule():
  global ROM
  try:
    ROM = bytes(Rom.load().data)
  except SystemExit as e:
    raise RuntimeError(f"original ROM not available: {e}")


def flat_plan(k, extra=None, island=False):
  """A trivial theme of plain grass without terrain: just the sites' land (islets) or, with `island`, one big island."""
  class Flat(Plan):
    NAME = f"flat{k}"
    K = k
    BASE = GRASS
    JOIN = island

    def extra_fixed(self):
      return extra(self) if extra else {}

    def land(self):
      if island:
        land = gencommon.island_mask([[0.5] * 64 for _ in range(64)], 4.0, 0.06)
        self.shape_land(self.carve_inlets(land), base=GRASS)
      else:
        self.shape_land(set(), base=GRASS, single=False)

    def paint(self):
      pass

    def roads(self):
      if island:
        super().roads()
  return Flat


def build_flat(k, extra=None, seed=1, island=False):
  """(sites, plan, raw map). Islets (not `island`) are only stamped, not repaired: bays beside islets have no art."""
  sites = Sites(ROM, k)
  plan = flat_plan(k, extra, island)(sites, random.Random(seed), seed)
  if island:
    plan.build()
    return sites, plan, plan.tiles()
  plan.water_zones()
  plan.land()
  plan.paint()
  plan.stamp_sites()
  tiles = plan.tile_grid()
  raw = bytearray(tiles)
  for (x, y), v in plan.fixed.items():
    raw[y * 64 + x] = v
  return sites, plan, bytes(raw)


class SitesTest(unittest.TestCase):
  def test_counts_match_rules_for_every_continent(self):
    want = rules.load()["checker"]["counts"]
    for k in range(4):
      s = Sites(ROM, k)
      got = s.counts()
      for v in mapcheck.MARKERS:
        self.assertEqual(got.get(v, 0), want[f"0x{v:02X}"][k], f"continent {k} marker {v:#04x}")
      self.assertEqual(len(s.castles), want["0x85"][k] if k else want["0x85"][0], f"continent {k} castles")
      self.assertEqual(len(s.towns), want["0x8A"][k], f"continent {k} towns")
      self.assertEqual((len(s.docks), len(s.landings)), (len(s.towns), len(s.towns)))
      self.assertLessEqual(got.get(0x90, 0), mapcheck.SIGN_CAP)

  def test_markers_are_the_original_ones(self):
    orig = mapcheck.MapSet.from_rom(ROM)
    for k in range(4):
      s = Sites(ROM, k)
      self.assertEqual(s.markers, {(i % 64, i // 64): v for i, v in enumerate(orig.raw[k]) if v & 0x80})
      self.assertEqual(s.original, orig.raw[k])
      for gx, gy in s.castles:
        self.assertEqual(s.fixed[(gx, gy)], 0x85)
        self.assertEqual(s.fixed[(gx, gy - 1)], 1)


class CoreTest(unittest.TestCase):
  def test_sites_stamped_on_every_continent(self):
    """A trivial theme keeps every marker and castle tile where the original has it, docks/arrival water, landings grass."""
    for k in range(4):
      sites, plan, raw = build_flat(k)
      orig = mapcheck.MapSet.from_rom(ROM).raw[k]
      for p, v in sites.fixed.items():
        self.assertEqual(raw[p[1] * 64 + p[0]], v, f"continent {k} at {p}")
      for v in {t for t in orig if t & 0x80}:
        self.assertEqual([i for i, t in enumerate(raw) if t == v], [i for i, t in enumerate(orig) if t == v], f"continent {k} {v:#04x}")
      for x, y in list(sites.docks) + [sites.arrival]:
        self.assertEqual(plan.cls[y][x], "W", f"continent {k}: dock/arrival {x},{y}")
      for x, y in sites.landings:
        self.assertEqual(plan.cls[y][x], GRASS)

  def test_clear_and_road_class_hooks(self):
    """Defaults stay grass (other themes unchanged); with DESERT, clearings are desert except landings, desert roads are 2 wide."""
    self.assertEqual((Plan.clear_class, Plan.road_class), (GRASS, GRASS))
    sites = Sites(ROM, 3)
    plan = flat_plan(3)(sites, random.Random(1), 1)
    plan.clear_class = plan.road_class = gencommon.DESERT
    plan.water_zones()
    plan.land()
    plan.paint()
    plan.stamp_sites()
    for x, y in plan.clear - set(sites.landings):
      self.assertEqual(plan.cls[y][x], gencommon.DESERT, f"clearing {x},{y}")
    for x, y in sites.landings:
      self.assertEqual(plan.cls[y][x], GRASS)
    cx, cy = next((x, y) for x in range(2, 56) for y in range(2, 56)       # a 5x5 block free of sites
                  if not any((x + a, y + b) in plan.fixed or (x + a, y + b) in plan.keepw for a in range(5) for b in range(5)))
    for x in range(cx, cx + 5):
      for y in range(cy, cy + 5):
        plan.cls[y][x] = gencommon.MOUNT
    plan.carve([(cx, cy + 1), (cx + 1, cy + 1), (cx + 2, cy + 1)], desert_too=False)
    row = lambda y: "".join(plan.cls[y][x] for x in range(cx, cx + 5))   # noqa: E731
    self.assertEqual((row(cy), row(cy + 1), row(cy + 2), row(cy + 3)), ("MMMMM", "DDDDM", "DDDDM", "MMMMM"))
    plan.road_class = GRASS
    plan.carve([(cx, cy + 3), (cx + 1, cy + 3)], desert_too=False)
    self.assertEqual(row(cy + 3) + row(cy + 4), "GGMMM" + "MMMMM")

  def test_inlets_reach_the_sea(self):
    """On Saharia (docks near the coast) carve_inlets leaves every bay joined to the open sea."""
    sites, plan, raw = build_flat(3, island=True)
    sea = plan.sea_cells({(x, y) for y in range(64) for x in range(64) if plan.cls[y][x] != "W"})
    for dock in sites.docks:
      self.assertTrue(plan.bay_cells(dock) & sea, f"dock {dock}")

  def test_extra_fixed_hook_copies_tiles(self):
    """extra_fixed keeps original tiles verbatim (Continentia's valley box) and they are not repaired."""
    x0, x1, y0, y1 = rules.load()["checker"]["valley_box"]
    box = lambda plan: {(x, y): plan.s.original[y * 64 + x] for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}   # noqa: E731
    sites, plan, raw = build_flat(0, box)
    orig = sites.original
    for x in range(x0, x1 + 1):
      for y in range(y0, y1 + 1):
        self.assertEqual(raw[y * 64 + x], orig[y * 64 + x], f"valley tile {x},{y}")
        self.assertIn((x, y), plan.fixed)
        self.assertEqual(plan.cls[y][x], {"G": GRASS}.get(mapcheck.edge_family(orig[y * 64 + x] & 0x7F), mapcheck.edge_family(orig[y * 64 + x] & 0x7F)))

  def test_deterministic_and_attempt_stream(self):
    a = gencommon.generate(ROM, "saharia", 11)
    b = gencommon.generate(ROM, "saharia", 11)
    self.assertEqual(a, b)
    self.assertEqual(a[0][3], gensaharia.generate(ROM, 11)[0][3])
    self.assertNotEqual(a[0][3], gencommon.generate(ROM, "saharia", 12)[0][3])
    for k in range(3):
      self.assertEqual(a[0][k], mapcheck.MapSet.from_rom(ROM).raw[k])

  def test_accepts_only_checker_passing_maps(self):
    raw, attempt = gencommon.generate_map("saharia", ROM, 5)
    maps = mapcheck.MapSet(list(mapcheck.MapSet.from_rom(ROM).raw[:3]) + [raw])
    self.assertEqual(mapcheck.errors(mapcheck.check(maps, ROM)), [])
    self.assertEqual(mapcheck.edge_mismatches(maps)[3], [])
    self.assertGreaterEqual(attempt, 0)

  def test_reward_repair_removes_the_chokepoints_of_saharia_seed_9(self):
    """R13: without reward_repair, Saharia seed 9 (attempt 0) leaves tiles reachable only over a reward spot; the repair
    carves bypasses."""
    gencommon.load_themes()
    sites = Sites(ROM, 3)
    orig = mapcheck.MapSet.from_rom(ROM)

    def cut(repair):
      plan = gencommon.THEMES["saharia"](sites, random.Random(9 * 1000), 9)
      if not repair:
        plan.reward_repair = lambda: None
      plan.build()
      chk = mapcheck.Checker(mapcheck.MapSet(list(orig.raw[:3]) + [plan.tiles()]), mapcheck.Tables(ROM), strict_reward={3})
      return [b[1:3] for b in chk.reward_cut() if b[0] == 3]
    self.assertNotEqual(cut(False), [])
    self.assertEqual(cut(True), [])

  def test_every_theme_is_reward_cut_free(self):
    """Generated continents have no R13 baseline: seeds 1-3 of every theme pass with strict_reward."""
    gencommon.load_themes()
    for name in gencommon.NAMES:
      for seed in ((1, 3, 4) if name == "archipelia" else (1, 2, 3)):   # Archipelia seed 2: too few islands (no map)
        maps, _ = gencommon.generate(ROM, name, seed)
        errs = [f for f in mapcheck.check(mapcheck.MapSet(maps), ROM, strict_reward={gencommon.THEMES[name].K}) if f.rule == "R13"
                and f.severity == "error"]
        self.assertEqual([str(f) for f in errs], [], f"{name} seed {seed}")

  def test_unknown_theme(self):
    with self.assertRaises(gencommon.GenerationError):
      gencommon.theme_class("nosuch")

  def test_ascii_and_write(self):
    import tempfile
    maps = gencommon.generate(ROM, "saharia", 3)[0]
    self.assertEqual(len(gencommon.ascii_map(maps[3]).splitlines()), 64)
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
      gencommon.write_maps(maps, tmp)
      self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["archipelia.bin", "continentia.bin", "forestria.bin", "saharia.bin"])


class CliTest(unittest.TestCase):
  def run_cli(self, *args):
    return subprocess.run([sys.executable, str(ROOT / "tools/gen_continent.py"), *args], capture_output=True, text=True, cwd=ROOT)

  def test_unknown_continent_is_a_clear_error(self):
    run = self.run_cli("--continent", "nosuch", "--seed", "1")
    self.assertEqual(run.returncode, 2)
    self.assertIn("unknown continent 'nosuch'", run.stderr)

  def test_single_writes_pool_file(self):
    out = ROOT / "build/gen/p3core-test-s3"
    run = self.run_cli("--continent", "saharia", "--seed", "3", "--out", str(out), "--single")
    self.assertEqual(run.returncode, 0, run.stderr)
    single = ROOT / "build/pool/saharia/all/s3.bin"
    self.assertEqual(single.read_bytes(), (out / "saharia.bin").read_bytes())
    self.assertEqual(len(single.read_bytes()), 4096)
    self.assertEqual(subprocess.run(["git", "check-ignore", "-q", str(single)], cwd=ROOT).returncode, 0)

  def test_default_continent_and_seed(self):
    out = ROOT / "build/gen/p3core-test-default"
    run = self.run_cli("--out", str(out))
    self.assertEqual(run.returncode, 0, run.stderr)
    self.assertIn(f"seed {gensaharia.DEFAULT_SEED}", run.stdout)


if __name__ == "__main__":
  unittest.main()
