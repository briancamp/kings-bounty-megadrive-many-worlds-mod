"""IPS/BPS encoders and appliers (kb/patchfmt.py), synthetic data only (no ROM needed).

  python3 tests/py/run.py test_patchfmt
"""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from kb import patchfmt as pf  # noqa: E402


def sample(seed=1, n=70000):
  r = random.Random(seed)
  src = bytes(r.randrange(256) for _ in range(n))
  tgt = bytearray(src)
  for _ in range(40):
    p = r.randrange(n - 50)
    k = r.randrange(1, 50)
    tgt[p:p + k] = bytes(r.randrange(256) for _ in range(k))
  tgt[3000:3600] = b"\xff" * 600
  return src, bytes(tgt)


class Ips(unittest.TestCase):
  def test_round_trip(self):
    src, tgt = sample()
    self.assertEqual(pf.apply_ips(src, pf.make_ips(src, tgt)), tgt)

  def test_identical_is_empty_patch(self):
    src, _ = sample()
    self.assertEqual(pf.make_ips(src, src), b"PATCHEOF")

  def test_growth_with_rle(self):
    src, tgt = sample()
    big = tgt + b"\xff" * 300000 + b"\x00" * 100000 + bytes(range(256)) * 3 + b"\x00" * 5
    ips = pf.make_ips(src, big)
    self.assertEqual(pf.apply_ips(src, ips), big)
    self.assertLess(len(ips), 3000 + len(tgt) // 10)      # the long runs are RLE records
    self.assertIn(b"\0\0\xff\xff\xff", ips)                 # size 0, length 0xFFFF, byte 0xFF

  def test_eof_offset_literal(self):
    src = bytes(0x454F40)
    tgt = bytearray(src + bytes(0x100))
    tgt[0x454F46:0x454F4A] = b"\x01\x02\x03\x04"
    tgt[0x454F45] = 0x09
    ips = pf.make_ips(src, bytes(tgt))
    self.assertEqual(pf.apply_ips(src, ips), bytes(tgt))
    self._no_record_at_eof(ips)

  def test_eof_offset_rle_and_growth_boundary(self):
    for prev in (0x00, 0xAA):
      src = bytes(0x454F46)
      tgt = bytearray(src) + bytearray(b"\x77" * 64)
      tgt[0x454F45] = prev
      ips = pf.make_ips(src, bytes(tgt))
      self.assertEqual(pf.apply_ips(src, ips), bytes(tgt))
      self._no_record_at_eof(ips)

  def _no_record_at_eof(self, ips):
    p = 5
    while ips[p:p + 3] != b"EOF" or p + 3 != len(ips):
      off, size = int.from_bytes(ips[p:p + 3], "big"), int.from_bytes(ips[p + 3:p + 5], "big")
      self.assertNotEqual(off, pf.EOF_OFFSET)
      p += 5 + (3 if size == 0 else size)
      if p >= len(ips):
        self.fail("no EOF marker")
    self.assertEqual(p + 3, len(ips))

  def test_shrink_refused_and_bad_input(self):
    with self.assertRaises(pf.PatchError):
      pf.make_ips(b"abc", b"ab")
    with self.assertRaises(pf.PatchError):
      pf.apply_ips(b"", b"NOPE")


class Bps(unittest.TestCase):
  def test_round_trip_random(self):
    src, tgt = sample(2)
    self.assertEqual(pf.apply_bps(src, pf.make_bps(src, tgt)), tgt)

  def test_round_trip_growth_and_runs(self):
    src, tgt = sample(3)
    big = tgt + b"\xff" * 200000 + bytes(random.Random(4).randrange(256) for _ in range(5000)) + b"\x00" * 70000 + b"\xff"
    bps = pf.make_bps(src, big, b"meta")
    self.assertEqual(pf.apply_bps(src, bps), big)
    self.assertLess(len(bps), 20000 + len(tgt) // 5)

  def test_tiny_and_empty(self):
    for s, t in ((b"", b""), (b"", b"abc"), (b"abc", b"abc"), (b"abcdef", b"abXdef"), (b"abc", b"")):
      self.assertEqual(pf.apply_bps(s, pf.make_bps(s, t)), t)

  def test_varint_round_trip_values(self):
    self.assertEqual(pf.bps_varint(0), b"\x80")
    self.assertEqual(pf.bps_varint(127), b"\xff")
    self.assertEqual(pf.bps_varint(128), b"\x00\x80")

  def test_crc_failures_detected(self):
    src, tgt = sample(5, 5000)
    bps = pf.make_bps(src, tgt)
    with self.assertRaises(pf.PatchError):                      # wrong source
      pf.apply_bps(src[:-1] + bytes([src[-1] ^ 1]), bps)
    bad = bytearray(bps)
    bad[10] ^= 1                                                 # damaged body: patch CRC
    with self.assertRaises(pf.PatchError):
      pf.apply_bps(src, bytes(bad))
    bad = bytearray(bps)
    bad[-8] ^= 1                                                 # wrong target CRC, patch CRC fixed up
    bad[-4:] = pf.crc32(bytes(bad[:-4])).to_bytes(4, "little")
    with self.assertRaises(pf.PatchError) as cm:
      pf.apply_bps(src, bytes(bad))
    self.assertIn("target", str(cm.exception))

  def test_target_copy_overlap_and_source_copy_applier(self):
    # hand-made patch: TargetRead "a", TargetCopy 4 bytes from 0 (overlapping run), SourceCopy "XY" from source offset 1
    src = b"_XY_"
    p = bytearray(b"BPS1") + pf.bps_varint(len(src)) + pf.bps_varint(7) + pf.bps_varint(0)
    p += pf.bps_varint((0 << 2) | 1) + b"a"
    p += pf.bps_varint((3 << 2) | 3) + pf.bps_varint(0 << 1)
    p += pf.bps_varint((1 << 2) | 2) + pf.bps_varint(1 << 1)
    tgt = b"aaaaaXY"
    p += pf.crc32(src).to_bytes(4, "little") + pf.crc32(tgt).to_bytes(4, "little")
    p += pf.crc32(bytes(p)).to_bytes(4, "little")
    self.assertEqual(pf.apply_bps(src, bytes(p)), tgt)


  def test_moved_source_data_uses_source_copy(self):
    # source blocks copied to other places (forwards, backwards, past the end): BPS copies them from the source, IPS cannot
    r = random.Random(6)
    src = bytes(r.randrange(256) for _ in range(40000))
    tgt = bytearray(src)
    tgt[100:1100] = src[30000:31000]
    tgt[35000:35300] = src[2000:2300]
    tgt += bytes(r.randrange(256) for _ in range(50)) + src[5000:9000] + src[100:117]
    tgt = bytes(tgt)
    bps, ips = pf.make_bps(src, tgt), pf.make_ips(src, tgt)
    self.assertEqual(pf.apply_bps(src, bps), tgt)
    self.assertEqual(pf.apply_ips(src, ips), tgt)
    self.assertEqual(pf.original_runs(src, bps, 16), [])
    self.assertLess(sum(len(d) for _, d in pf.literals(bps)), 100)
    self.assertEqual(sorted(n for _, n in pf.original_runs(src, ips, 64)), [300, 1000, 4000])


if __name__ == "__main__":
  unittest.main()
