"""Renderer and screenshot-comparison calibration (P2): the original ROM matches the original maps, a ROM whose maps differ from the maps
given to the renderer is reported at the right places, reruns are identical.

  python3 tests/py/run.py test_shots -v        (about 2-3 minutes: headless MAME runs; the atlas is built on first use)

The atlas is ROM-derived: it lives in build/atlas/ (git-ignored), tests only read it.
"""

import argparse
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import render_map as R  # noqa: E402
import shot_compare as S  # noqa: E402

SLOT1_ROM = ROOT / "build/p2shot-slot1.md"      # selector-slot1: water blocks beside the King's start, one marker per other continent
GEN_ROM = ROOT / "build/gen-slot1.md"
GEN_MAPS = ROOT / "build/gen/saharia"


def args(rom, maps, continent, points=60, seed=1, name=None, slot=0, at=()):
  """Namespace as tools/shot_compare.py main() builds it."""
  return argparse.Namespace(rom=str(rom), maps=str(maps), continent=continent, points=points, seed=seed, slot=slot,
                            name=name, strict=False, at=list(at))


def mark_cells(report, diff):
  """Cells (x, y, tile_x, tile_y) that the report says were compared and sit on a tile in `diff` (outside the hero-masked cells)."""
  out = set()
  for p in report:
    for r in R.ROW_RANGE:
      for c in range(R.COLS):
        if (c, r) in R.HERO_CELLS or S.compare_rows(c, r) is None:
          continue
        t = R.cell_tile(p["x"], p["y"], c, r)
        if t in diff:
          out.add((p["x"], p["y"], t[0], t[1]))
  return out


class ShotCompare(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.base = R.base_rom()
    if not SLOT1_ROM.exists():
      subprocess.run([sys.executable, str(ROOT / "build.py"), "--size", "4M", "selector-slot1", "--out", str(SLOT1_ROM)],
                     cwd=ROOT, check=True, capture_output=True)
    if not (R.ATLAS_DIR / "atlas.json").exists():
      R.build_atlas()

  def test_atlas_is_stable(self):
    """Every tile value of the original game has exactly one look (after the palette-cycle canonicalisation)."""
    atlas, meta = R.load_atlas()
    self.assertGreaterEqual(len(atlas), 70)
    self.assertEqual([hex(v) for v, m in meta.items() if not m["stable"]], [])

  def test_png_roundtrip(self):
    out = R.WORK / "p2shot-roundtrip.png"
    data = bytes(range(256)) * 3
    R.write_png(out, 16, 16, data)
    img = R.read_png(out)
    self.assertEqual((img.w, img.h, img.data), (16, 16, data))

  def test_originals_match(self):
    """Original maps on the original ROM: no mismatch over >= 40 points on Saharia (3) and on Continentia (0)."""
    for k in (3, 0):
      status, lines, report = S.run(args(self.base, "orig", k, name=f"p2shot-test-orig{k}"))
      self.assertEqual(status, 0, "\n".join(lines))
      self.assertGreaterEqual(len(report), 40)
      self.assertEqual(sum(len(p["mismatches"]) for p in report), 0)

  def test_different_maps_mismatch_at_the_right_cells(self):
    """selector-slot1 holds water blocks beside the King's start (Continentia) and one marker per other continent; rendered from the
    original maps, only cells on those tiles are reported, and every such visible cell (outside the hero sprite) is."""
    orig, other = R.load_maps("orig"), R.load_maps(SLOT1_ROM, 1)
    for k in (0, 1):
      diff = {(i % 64, i // 64) for i in range(4096) if orig.raw[k][i] != other.raw[k][i]}
      self.assertTrue(diff)
      at = [(min(63, x + 1), y) for x, y in sorted(diff)]      # a hero position beside every changed tile
      status, lines, report = S.run(args(SLOT1_ROM, "orig", k, points=60, name=f"p2shot-test-slot1-c{k}", at=at))
      self.assertEqual(status, 1, "\n".join(lines))
      flagged = {(p["x"], p["y"], *m["tile_xy"]) for p in report for m in p["mismatches"]}
      self.assertTrue(flagged)
      self.assertTrue(all(tuple(f[2:]) in diff for f in flagged), "\n".join(lines))        # nothing flagged elsewhere
      self.assertLessEqual(mark_cells(report, diff), flagged, "\n".join(lines))            # every visible changed cell is flagged

  def test_same_maps_on_the_matching_set(self):
    """The same ROM judged against its own maps (slot 1 of the ROM) matches."""
    status, lines, _ = S.run(args(SLOT1_ROM, SLOT1_ROM, 0, slot=1, name="p2shot-test-slot1-self"))
    self.assertEqual(status, 0, "\n".join(lines))

  def test_deterministic(self):
    """Two runs of the same comparison give the same summary and the same report."""
    first = S.run(args(self.base, "orig", 3, points=44, name="p2shot-test-det-a"))
    second = S.run(args(self.base, "orig", 3, points=44, name="p2shot-test-det-b"))
    strip = lambda ls: [l for l in ls if "details" not in l]  # noqa: E731
    self.assertEqual(strip(first[1]), strip(second[1]))
    self.assertEqual(first[2], second[2])

  def test_generated_saharia(self):
    """The real P2 comparison (skipped until the generator's ROM and maps exist)."""
    if not (GEN_ROM.exists() and GEN_MAPS.exists()):
      self.skipTest("build/gen-slot1.md or build/gen/saharia missing")
    status, lines, report = S.run(args(GEN_ROM, GEN_MAPS, 3, name="p2shot-test-gen3"))
    self.assertEqual(status, 0, "\n".join(lines))
    self.assertGreaterEqual(len(report), 40)

  def test_render_modes(self):
    """Renderer: sheet, false-colour and view modes write PNGs of the expected size."""
    for mode, size in (("false", (384, 384)), ("sheet", (384, 384)), ("atlas", (240, 192))):
      out = R.WORK / f"p2shot-render-{mode}.png"
      self.assertEqual(R.main(["orig", "--continent", "3", "--mode", mode, "--px", "6", "--out", str(out)]), 0)
      img = R.read_png(out)
      self.assertEqual((img.w, img.h), size)


if __name__ == "__main__":
  unittest.main()
