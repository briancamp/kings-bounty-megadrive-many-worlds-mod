"""Generic sign texts (patch `generic-signs`, kb/signs.py): table content, coverage, nothing else changed, and one MAME check.

  python3 -m unittest tests/py/test_signs.py -v     (data tests ~1 s; the MAME check runs 3 headless ROMs, ~10 s)

The MAME check steps the hero onto a Saharia sign (the first one, index 66) of the original maps on the unpatched and the patched
ROM: the screenshots must differ, the patched one must be identical across two runs. (The sign text is not copied into work RAM:
a RAM dump of both runs is identical, so the screenshot is the evidence.)
"""

import hashlib
import re
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import offsets, signs  # noqa: E402
from kb.patches import BASE_PATCHES, PATCHES  # noqa: E402
from kb.rom import Rom  # noqa: E402

OUT = ROOT / "build/p3"
SAHARIA, SIGN_XY, START = 3, (6, 5), (9, 4)     # Saharia's first sign (table index 66), 4 steps from the tour start tile
FORBIDDEN = re.compile(r"\b(north|south|east|west|left|right|up|down|miles|league|kilometre|steps?)\b", re.I)


def build(*names):
  rom = Rom.load()
  for p in BASE_PATCHES.values():
    p(rom)
  for n in names:
    PATCHES[n](rom)
  return rom


class SignData(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.base = build()
    cls.patched = build("generic-signs")
    cls.orig = cls.base.original

  def test_used_indexes_follow_the_sign_counts(self):
    used = signs.used_indexes(self.orig)
    self.assertEqual({k: (r.start, r.stop - 1) for k, r in used.items()}, {0: (0, 21), 1: (22, 42), 2: (44, 58), 3: (66, 78)})

  def test_every_used_entry_has_the_generic_text(self):
    for k, idx in signs.used_indexes(self.orig).items():
      for g in idx:
        off = signs.entry_offset(g)
        self.assertEqual(bytes(self.patched.data[off:off + signs.ENTRY]), signs.encode_entry(g))
        self.assertEqual(signs.sign_text(self.patched.data, k, g - 22 * k), signs.generic_text(k, g - 22 * k))
        self.assertNotEqual(signs.sign_text(self.patched.data, k, g - 22 * k), signs.sign_text(self.orig, k, g - 22 * k))

  def test_only_used_entries_change(self):
    used = {signs.entry_offset(g) for r in signs.used_indexes(self.orig).values() for g in r}
    lo, hi = offsets.SIGN_TEXT, offsets.SIGN_TEXT + signs.TABLE_ENTRIES * signs.ENTRY
    changed = [i for i in range(len(self.orig)) if self.patched.data[i] != self.base.data[i]]
    self.assertTrue(changed)
    self.assertTrue(all(lo <= i < hi for i in changed))
    self.assertTrue(all(any(o <= i < o + signs.ENTRY for o in used) for i in changed))
    for g in (43, 59, 60, 65, 79, 80):          # unused sign entries and the text after the table
      off = signs.entry_offset(g)
      self.assertEqual(self.patched.data[off:off + signs.ENTRY], self.orig[off:off + signs.ENTRY])

  def test_text_is_neutral_and_fits(self):
    original_chars = set()
    for g in range(signs.TABLE_ENTRIES):
      off = signs.entry_offset(g)
      original_chars |= set(self.orig[off:off + signs.ENTRY])
    for a, b in signs.PAIRS:
      for line in (a, b):
        self.assertLessEqual(len(line), 28)
        self.assertTrue(line.isascii())
        self.assertFalse(FORBIDDEN.search(line), line)
        self.assertTrue(set(line.encode()) <= original_chars, f"{line!r} uses a character the original sign texts never use")
    self.assertEqual(len(set(signs.PAIRS)), len(signs.PAIRS))
    self.assertTrue(all(signs.pair_for(i) != signs.pair_for(i + 1) for i in range(79)))
    self.assertEqual(len({signs.pair_for(i) for i in range(12)}), 12)
    self.assertEqual(len(signs.encode_entry(0)), 58)

  def test_deterministic_and_refuses_a_changed_table(self):
    self.assertEqual(bytes(self.patched.data), bytes(build("generic-signs").data))
    rom = build()
    off = signs.entry_offset(5)
    rom.data[off] ^= 1
    with self.assertRaises(AssertionError):
      signs.apply(rom)

  def test_patch_is_registered(self):
    self.assertIn("generic-signs", PATCHES)


def sign_steps(name):
  """Step file: boot, teleport to Saharia's tour start, walk onto the first sign, wait for its window, snapshot."""
  import tour
  maps = tour.load_maps("orig")
  route = tour.plan_route(maps, SIGN_XY, SAHARIA, START)
  segs = tour.segments(route, lambda x, y: tour.tile_frames(maps.tile(SAHARIA, x, y)))
  L = [f"include {ROOT}/tests/mame/tour/boot.steps", "tag helpers", f"fill8 {tour.MONSTER_X:X} {tour.MONSTER_BYTES} 7F",
       f"poke32 {offsets.RAM_GOLD:X} {tour.GOLD:X}", "wait 10", "tag sign", f"teleport {START[0]} {START[1]} {SAHARIA}", "wait 20"]
  for j, (d, x, y, _, frames) in enumerate(segs):
    L += [f"poke16 {offsets.RAM_DAYS_LEFT:X} {tour.DAYS:X}", f"walkx {d} {x} {y} {frames} {tour.FINAL_EXTRA if j == len(segs) - 1 else tour.TURN_EXTRA}"]
  L += ["trywait8 FFE472 0 150", "wait 60", f"snap signtest-{name}", "exit"]
  return "\n".join(L) + "\n"


def sign_screenshot(rom, name):
  """Run the sign step in headless MAME on `rom`; returns (PNG bytes, hit logger saw the Sign handler)."""
  import tour
  out = OUT / name
  out.mkdir(parents=True, exist_ok=True)
  steps = out / "sign.steps"
  steps.write_text(sign_steps(name))
  log, hits, _ = tour.run_mame(rom, steps, out, name)
  png = ROOT / "build/mame/snap" / f"signtest-{name}.png"
  shutil.copy(png, out / "sign.png")
  return (out / "sign.png").read_bytes(), "Sign" in {h[3] for h in hits}, log


class SignInGame(unittest.TestCase):
  def test_patched_sign_window_differs_from_original_and_is_stable(self):
    OUT.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, patches in (("orig", ()), ("gen1", ("generic-signs",)), ("gen2", ("generic-signs",))):
      rom = build(*patches)
      rom.fix_checksum()
      paths[name] = OUT / f"signs-{name}.md"
      rom.write(paths[name])
    shots = {n: sign_screenshot(p, n) for n, p in paths.items()}
    for n, (_, saw, log) in shots.items():
      self.assertTrue(saw, f"{n}: the Sign handler did not run:\n{log[-600:]}")
    sha = {n: hashlib.sha1(s[0]).hexdigest() for n, s in shots.items()}
    self.assertNotEqual(sha["orig"], sha["gen1"], "the sign window looks the same with the generic text")
    self.assertEqual(sha["gen1"], sha["gen2"], "the patched screenshot is not stable across two runs")


if __name__ == "__main__":
  unittest.main()
