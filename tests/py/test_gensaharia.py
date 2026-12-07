"""Saharia generator (kb/gensaharia.py): deterministic, passes the checker, keeps every site where the original has it.

  python3 -m unittest discover -s tests/py -p test_gensaharia.py
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import gensaharia, mapcheck, offsets, patches  # noqa: E402
from kb.gencommon import Sites  # noqa: E402
from kb.rom import Rom  # noqa: E402

K = gensaharia.K
SEEDS = (1, 2, 3, 4, 5)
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
    CACHE[seed] = gensaharia.generate(ROM, seed)[0]
  return CACHE[seed]


def land_neighbours(raw, x, y):
  return [(a, b) for a, b in mapcheck.n4(x, y) if mapcheck.inb(a, b)]


class Generator(unittest.TestCase):
  def test_deterministic(self):
    a = gensaharia.generate(ROM, 3)[0]
    b = gensaharia.generate(ROM, 3)[0]
    self.assertEqual(a, b)
    self.assertNotEqual(maps_for(1)[K], maps_for(2)[K])

  def test_other_continents_are_the_originals(self):
    orig = mapcheck.MapSet.from_rom(ROM)
    for k in range(K):
      self.assertEqual(maps_for(1)[k], orig.raw[k])

  def test_checker_passes(self):
    for seed in SEEDS:
      findings = mapcheck.check(mapcheck.MapSet(maps_for(seed)), ROM)
      self.assertEqual([str(f) for f in mapcheck.errors(findings)], [], f"seed {seed}")
      self.assertEqual(mapcheck.edge_mismatches(mapcheck.MapSet(maps_for(seed)))[K], [], f"seed {seed}: edge tiles")

  def test_2x2_rule_holds(self):
    """R12 on Saharia for seeds 1..5 and the default seed: no lone terrain tile, no diagonal-only join (water included)."""
    for seed in SEEDS + (gensaharia.DEFAULT_SEED,):
      maps = mapcheck.MapSet(maps_for(seed))
      lone, diag = mapcheck.block2x2_violations(lambda x, y: maps.tile(K, x, y))
      self.assertEqual((lone, diag), ([], []), f"seed {seed}")
      codes = {f.code for f in mapcheck.errors(mapcheck.check(maps, ROM))}
      self.assertNotIn("BLOCK2X2", codes, f"seed {seed}")

  def test_sites_keep_original_places(self):
    orig = mapcheck.MapSet.from_rom(ROM).raw[K]
    for seed in SEEDS:
      new = maps_for(seed)[K]
      for v in sorted({t for t in orig if t & 0x80}):
        want = [i for i, t in enumerate(orig) if t == v]
        self.assertEqual([i for i, t in enumerate(new) if t == v], want, f"seed {seed}: marker {v:#04x}")
      for i, t in enumerate(orig):     # castle body and approach tiles too
        if 1 <= t <= 7:
          self.assertEqual(new[i], t, f"seed {seed}: castle tile at {i % 64},{i // 64}")
      self.assertEqual(sum(1 for t in new if 1 <= t <= 7), sum(1 for t in orig if 1 <= t <= 7))

  def test_styles_differ(self):
    """The per-seed style vector spans basin sizes, lake shares, bays, ridge grouping, corridor loops and coast shapes."""
    styles = [gensaharia.Style.draw(seed) for seed in range(1, 41)]
    self.assertGreater(max(st.basin for st in styles) - min(st.basin for st in styles), 0.08)
    self.assertGreaterEqual(len({round(st.lakes, 3) for st in styles}), 6)
    self.assertGreaterEqual(len({st.bays for st in styles}), 4)
    self.assertGreaterEqual(len({st.group for st in styles}), 2)
    self.assertGreaterEqual(len({st.loops for st in styles}), 4)
    self.assertGreater(max(st.coast["power"] for st in styles) - min(st.coast["power"] for st in styles), 2.0)
    self.assertEqual(gensaharia.Style.draw(9), gensaharia.Style.draw(9))
    self.assertEqual(len({maps_for(s)[K] for s in SEEDS}), len(SEEDS))

  def test_terrain_is_new(self):
    orig = mapcheck.MapSet.from_rom(ROM).raw[K]
    new = maps_for(1)[K]
    same = sum(1 for a, b in zip(orig, new) if a == b and 0x14 <= a <= 0x47)
    self.assertLess(same, 0.4 * sum(1 for t in orig if 0x14 <= t <= 0x47))

  def test_desert_never_touches_water(self):
    for seed in SEEDS:
      raw = maps_for(seed)[K]
      for y in range(64):
        for x in range(64):
          if 0x2E <= raw[y * 64 + x] <= 0x3A:
            for a, b in land_neighbours(raw, x, y):
              self.assertFalse(0x14 <= raw[b * 64 + a] <= 0x20, f"seed {seed}: desert at ({x},{y}) touches water")

  def test_mostly_desert(self):
    """More sand than woods and mountains over these seeds (the original: 32% sand, 25% walls). Per seed the joined
    mountain core (second design pass) can come close to the sand: at least 85% of it; the pool picks keep sand > walls."""
    desert_all = other_all = 0
    for seed in SEEDS:
      raw = maps_for(seed)[K]
      desert = sum(1 for t in raw if 0x2E <= t <= 0x3A)
      other = sum(1 for t in raw if 0x21 <= t <= 0x2D or 0x3B <= t <= 0x47)   # woods and mountains
      self.assertGreater(desert, 0.85 * other, f"seed {seed}")
      desert_all, other_all = desert_all + desert, other_all + other
      self.assertGreater(sum(1 for t in raw if 0x3B <= t <= 0x47), 40, f"seed {seed}: ridges are there")
    self.assertGreater(desert_all, other_all)

  def test_shares_desert_theme(self):
    """Mean terrain shares of seeds 1..5 (sites masked): desert >= 25% and ahead of mountains and woods, grass <= 35%,
    mountains 8-25% (the original: desert 32%, grass 15%, mountains 22%, sea 28%; the art generator's corridors are grass)."""
    fixed = set(Sites(ROM, K).fixed)
    mean = {c: 0.0 for c in "WGDMF"}
    for seed in SEEDS:
      raw = maps_for(seed)[K]
      cells = [(i, raw[i]) for i in range(len(raw)) if (i % 64, i // 64) not in fixed]
      for _, v in cells:
        mean["G" if v == 0 else mapcheck.edge_family(v)] += 1.0 / len(cells) / len(SEEDS)
    self.assertGreaterEqual(mean["D"], 0.25, mean)
    self.assertLessEqual(mean["G"], 0.35, mean)
    self.assertTrue(0.08 <= mean["M"] <= 0.25, mean)
    self.assertGreater(mean["D"], max(mean["M"], mean["F"]), mean)

  def test_landings_are_grass(self):
    """The Town Gate landings are plain grass (the art generator keeps chests in grass alcoves off the corridors)."""
    sites = Sites(ROM, K)
    for seed in SEEDS:
      raw = maps_for(seed)[K]
      for x, y in sites.landings:
        self.assertEqual(raw[y * 64 + x], 0)


class Outputs(unittest.TestCase):
  def test_cli_writes_only_under_build(self):
    out = ROOT / "build/gen/p2gen-test-s2"
    run = subprocess.run([sys.executable, str(ROOT / "tools/gen_continent.py"), "--seed", "2", "--out", str(out)],
                         capture_output=True, text=True, cwd=ROOT)
    self.assertEqual(run.returncode, 0, run.stderr)
    self.assertEqual(sorted(p.name for p in out.iterdir()), ["archipelia.bin", "continentia.bin", "forestria.bin", "saharia.bin"])
    ignored = subprocess.run(["git", "check-ignore", "-q", str(out / "saharia.bin")], cwd=ROOT)
    self.assertEqual(ignored.returncode, 0, "build/gen output must be git-ignored")
    self.assertEqual(b"".join((out / f"{n}.bin").read_bytes() for n in gensaharia.NAMES), b"".join(maps_for(2)))
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True, cwd=ROOT).stdout
    self.assertNotIn(".bin", status)

  def test_gen_slot1_patch(self):
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
      gensaharia.write_maps(maps_for(1), tmp)
      rom = Rom(ROM)
      rom.pad(4 << 20)
      old = patches.os.environ.get("KB_GEN_DIR")
      patches.os.environ["KB_GEN_DIR"] = tmp
      try:
        patches.gen_slot1(rom)
      finally:
        if old is None:
          del patches.os.environ["KB_GEN_DIR"]
        else:
          patches.os.environ["KB_GEN_DIR"] = old
      slot = bytes(rom.data[offsets.MAP_POOL_SLOT1:offsets.MAP_POOL_SLOT1 + 4 * offsets.MAP_SIZE])
      self.assertEqual(slot, b"".join(maps_for(1)))
      self.assertEqual(bytes(rom.data[offsets.MAP_ROM:offsets.MAP_ROM + 4 * offsets.MAP_SIZE]), ROM[offsets.MAP_ROM:offsets.MAP_ROM + 4 * offsets.MAP_SIZE])

  def test_gen_slot1_rejects_short_files(self):
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
      gensaharia.write_maps(maps_for(1), tmp)
      (Path(tmp) / "saharia.bin").write_bytes(b"\0" * 100)
      with self.assertRaises(AssertionError):
        patches.gen_maps(tmp)
      (Path(tmp) / "saharia.bin").unlink()
      with self.assertRaises(SystemExit):
        patches.gen_maps(tmp)


if __name__ == "__main__":
  unittest.main()
