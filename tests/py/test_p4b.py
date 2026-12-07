"""P4b prep helpers: world-state comparison (tools/p4b_world.py), log parsing (tools/p4b_flows.py), the M1 build (kb/m1.py).

  python3 tests/py/run.py test_p4b        (no emulator; the M1 build needs the ROM and takes ~1 s)
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import m1, offsets, p4a, signs  # noqa: E402
from kb.rom import Rom  # noqa: E402
import p4b_flows  # noqa: E402
import p4b_world  # noqa: E402


def blank():
  return bytearray(0x10000)


class WorldTest(unittest.TestCase):
  def test_identical_dumps_match(self):
    a = blank()
    self.assertFalse(any(p4b_world.compare(a, bytes(a)).values()))

  def test_each_field_is_noticed(self):
    for name, (addr, ln) in p4b_world.FIELDS.items():
      a, b = blank(), blank()
      b[addr - p4b_world.RAM_BASE + ln - 1] = 1
      res = p4b_world.compare(a, b)
      self.assertEqual(res[name], 1, name)
      self.assertEqual(res["other RAM"], 0, name)   # a known field is never also reported as "other"

  def test_noise_and_other(self):
    a, b = blank(), blank()
    b[0xE4EC] = 1          # frame counter: noise
    b[0xFF46 - 0] = 1      # Random state: noise
    self.assertEqual(p4b_world.compare(a, b)["other RAM"], 0)
    b[0xE900] = 1          # game state outside every field
    self.assertEqual(p4b_world.compare(a, b)["other RAM"], 1)

  def test_artifact_positions(self):
    a = blank()
    a[offsets.MAP_RAM - p4b_world.RAM_BASE + 2 * 4096 + 5 * 64 + 7] = 0x4A
    self.assertEqual(p4b_world.artifact_positions(a), [(2, 7, 5, 0x4A)])


class FlowsTest(unittest.TestCase):
  def test_parse_texts(self):
    log = "x\nP4B-TEXT show ABCDEFGH/12345678\nnoise\nP4B-TEXT entry AB....../........\n"
    self.assertEqual(p4b_flows.parse_texts(log), [("show", "ABCDEFGH12345678"), ("entry", "AB..............")])


class M1Test(unittest.TestCase):
  def test_build_changes_signs_only(self):
    orig = Rom.load().original
    pool = p4a.placeholder_pool(orig, 2)
    with tempfile.TemporaryDirectory() as d:
      plain = Path(d) / "p.md"
      mod = Path(d) / "m.md"
      p4a.build_p4a(plain, pool)
      info = m1.build_m1(mod, pool, world_code=lambda r, i: {}, apply_intro=False)   # signs only (the intro patch has its own tests)
      a, b = plain.read_bytes(), mod.read_bytes()
    lo, hi = m1.sign_range()
    diff = [i for i in range(len(a)) if a[i] != b[i]]
    self.assertTrue(diff)
    self.assertTrue(all(lo <= i < hi or 0x18E <= i < 0x190 for i in diff))
    self.assertEqual(m1.sign_texts(b)[(0, 0)], signs.generic_text(0, 0))
    self.assertNotEqual(m1.sign_texts(b)[(0, 0)], signs.sign_text(orig, 0, 0))
    self.assertEqual(info["worldcode"], {})


if __name__ == "__main__":
  unittest.main()
