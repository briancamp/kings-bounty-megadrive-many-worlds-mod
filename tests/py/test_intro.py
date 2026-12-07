"""Intro screens (kb/intro.py): the LZSS decoder, the subtitle asset, the box layout, the composed title, the title tables and
that the patch carries no original-ROM data.

  python3 tests/py/run.py test_intro        (no emulator; the title tests decode the user's ROM, ~1 s)
"""

import random
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import intro  # noqa: E402
from kb.rom import Rom  # noqa: E402

LEAK_RUN = 32   # no run of this many bytes of the intro patch may occur in the original ROM or in a blob the intro decodes


class LzTest(unittest.TestCase):
  def test_back_reference(self):
    # flags 0b01 (LSB first): literal "A", then a match of 2 + 3 bytes at ring offset 0xFEE (the "A", then its own copies)
    stream = bytes((0x01, ord("A"), 0xEE, 0xF2))
    blob = struct.pack(">II", len(stream), 6) + stream
    self.assertEqual(intro.unlz(blob, 0)[0], b"AAAAAA")
    # a match into the initial ring (spaces)
    blob = struct.pack(">II", 2 + 1, 3) + bytes((0x00, 0x00, 0x00))
    self.assertEqual(intro.unlz(blob, 0)[0], b"   ")


class AssetTest(unittest.TestCase):
  def test_subtitle_png(self):
    w, h, idx, clear = intro.read_index_png(intro.SUBTITLE)
    self.assertEqual((w, h), (320, 30))
    self.assertEqual(clear, {255})
    used = set(idx) - clear
    self.assertTrue(used and all(v < 64 for v in used))         # CRAM indices only


class BoxTest(unittest.TestCase):
  def test_box_cells(self):
    glyphs = [0x8780 + i for i in range(128)]
    c = intro.box_cells(glyphs)
    x, y, w, h = intro.BOX
    self.assertEqual(c[(x, y)], 0xE7E0)
    self.assertEqual(c[(x + w - 1, y)], 0xEFE0)
    self.assertEqual(c[(x, y + h - 1)], 0xF7E0)
    self.assertEqual(c[(x + w - 1, y + h - 1)], 0xFFE0)
    self.assertEqual(c[(x, y + 1)], 0xE7E2)
    self.assertEqual(c[(x + 1, y + h - 1)], 0xF7E1)
    self.assertEqual(c[(13, 2)], (0x8780 + ord("K")) | 0x6000)
    self.assertEqual(c[(13 + 14, 3)], (0x8780 + ord("d")) | 0x6000)
    self.assertEqual(len(c), w * h)                                # the text stays inside the box


class TitleTest(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.orig = Rom.load().original

  def test_original_blobs_decode_exactly(self):
    for a in (intro.TITLE_TILES, intro.TITLE_MAP, intro.TITLE_PAL, intro.HERO_TILES, intro.HERO_MAP, intro.HERO_PAL, intro.FONT):
      out, used = intro.unlz(self.orig, a)
      csize, dsize = struct.unpack(">II", self.orig[a:a + 8])
      self.assertEqual(len(out), dsize, hex(a))
      self.assertIn(used, (csize + 7, csize + 8), hex(a))         # the font's csize counts one pad byte past its stream
    self.assertEqual(len(intro.unlz(self.orig, intro.HERO_TILES)[0]), intro.BUF_LIMIT)   # the limit is the largest original blob

  def test_composed_title(self):
    tiles, ent, info = intro.compose_title(self.orig)
    _, ent0, _ = intro.title_original(self.orig)
    W = intro.MAP_W
    self.assertEqual(ent[13 * W:22 * W], ent0[12 * W:21 * W])     # scepter one row lower (row 12 shares cells with the subtitle)
    self.assertEqual(ent[22 * W:], ent0[22 * W:])                  # copyright and frame unchanged
    self.assertEqual(ent[:8 * W], ent0[:8 * W])                    # logo unchanged
    self.assertEqual(tiles[:info["tiles_orig"] * 32], intro.title_original(self.orig)[0])
    self.assertLessEqual(2 + len(tiles), intro.BUF_LIMIT)

  def test_title_tables(self):
    """The tables rebuild the composed tiles (Python model of intro_tiles) and name table (shift + cells, as intro_map)."""
    tiles, ent, info = intro.compose_title(self.orig)
    t0, e0, _ = intro.title_original(self.orig)
    penmaps, tile_tab, cell_tab, info = intro.title_tables(self.orig)
    self.assertEqual(struct.unpack(">H", tile_tab[:2])[0], len(t0) // 32)       # new tiles go right after the original ones
    self.assertEqual(intro.build_tiles(t0, penmaps, tile_tab), tiles[len(t0):])
    m = intro._shifted(e0)
    n = struct.unpack(">H", cell_tab[:2])[0] + 1
    for k in range(n):
      off, e = struct.unpack(">HH", cell_tab[2 + 4 * k:6 + 4 * k])
      m[(off - 4) // 2] = e
    self.assertEqual(m, ent)
    self.assertEqual(n, 88)

  def test_overlays_hold_no_original_art(self):
    """A non-zero overlay pixel is a subtitle pixel or lies on a one-colour base tile; every other pixel comes from the ROM."""
    t0, e0, _ = intro.title_original(self.orig)
    sh = intro._shifted(e0)
    penmaps, tile_tab, cell_tab, _ = intro.title_tables(self.orig)
    w, h, idx, clear = intro.read_index_png(intro.SUBTITLE)
    _, n1 = struct.unpack(">HH", tile_tab[:4])
    cells = {o: e for o, e in (struct.unpack(">HH", cell_tab[2 + 4 * k:6 + 4 * k]) for k in range(struct.unpack(">H", cell_tab[:2])[0] + 1))}
    first = {}
    for o, e in sorted(cells.items()):
      first.setdefault(e & 0x7FF, (o - 4) // 2)
    art = 0
    for k in range(n1 + 1):
      rec = tile_tab[4 + 36 * k:4 + 36 * (k + 1)]
      i = first[len(t0) // 32 + k]
      self.assertEqual(struct.unpack(">H", rec[:2])[0], (sh[i] & 0x7FF) * 32)
      plain = len(set(intro._cell(t0, sh[i]))) == 1
      for p in range(64):
        v = rec[4 + p // 2] >> (4 if p % 2 == 0 else 0) & 15
        y, x = (i // intro.MAP_W) * 8 + p // 8 - intro.SUBTITLE_Y, (i % intro.MAP_W) * 8 + p % 8
        sub = 0 <= y < h and idx[y * w + x] not in clear
        self.assertTrue(sub or plain or v == 0, (k, p))
        art += not (sub or plain)
    self.assertGreater(art, 0)     # the "g" tail and the scepter top really are copied at run time

  def test_patch_carries_no_original_data(self):
    """The bytes apply() writes (intro range and hook sites) share no run of LEAK_RUN bytes with the original ROM or with any
    blob the intro decodes (title tiles and name table, heroes tiles and picture, font). The intro range is also checked with every
    9th byte dropped (each phase), the shape of a literal-only LZSS stream (flag 0xFF + 8 literals): iteration 3's first build
    shipped the original title tiles that way, and the plain check alone does not see them."""
    rom = Rom.load()
    rom.data = bytearray(rom.original) + b"\xff" * (0x400000 - len(rom.original))
    info = intro.apply(rom)
    rng = bytes(rom.data[intro.INTRO_ORG:info["end"]])
    written = [rng] + [bytes(b for i, b in enumerate(rng) if i % 9 != f) for f in range(9)]
    written += [bytes(rom.data[a:a + len(n)]) for a, o, n in intro.sites(info["addr"])]
    sources = [self.orig] + [intro.unlz(self.orig, a)[0] for a in (intro.TITLE_TILES, intro.TITLE_MAP, intro.HERO_TILES, intro.HERO_MAP, intro.FONT)]
    grams = {s[i:i + LEAK_RUN] for s in sources for i in range(len(s) - LEAK_RUN + 1)}
    hits = [(n, i) for n, d in enumerate(written) for i in range(len(d) - LEAK_RUN + 1) if d[i:i + LEAK_RUN] in grams]
    self.assertEqual(hits, [])
    self.assertEqual(rom.data[intro.TITLE_TILES - 8:intro.TITLE_TILES + 8], rom.original[intro.TITLE_TILES - 8:intro.TITLE_TILES + 8])

  def test_asset_holds_no_title_pixels(self):
    """The committed asset is our own art: no opaque pixel repeats the original title under it (as is, or scepter moved)."""
    tiles, ent, _ = intro.title_original(self.orig)
    W = intro.MAP_W

    def index(x, y):
      if not 0 <= y < intro.ROWS * 8:
        return None
      e = ent[(y // 8) * W + x // 8]
      return ((e >> 13) & 3) * 16 + intro._cell(tiles, e)[(y % 8) * 8 + x % 8]

    w, h, idx, clear = intro.read_index_png(intro.SUBTITLE)
    same = [(x, y) for y in range(h) for x in range(w) if idx[y * w + x] not in clear
            for Y in (intro.SUBTITLE_Y + y, intro.SUBTITLE_Y + y - 8) if index(x, Y) == idx[y * w + x]]
    self.assertEqual(same, [])


if __name__ == "__main__":
  unittest.main()
