"""Intro screens (iteration 3): "Many Worlds Mod" on the title picture and a box on the heroes picture before Start.

    apply(rom)                  patch a Rom (data = the M1 build so far, original = the clean ROM); returns an info dict
    verify(rom_bytes, orig)     [(name, ok, detail)] for a built ROM
    expected_title(orig)        (320, 224, RGB bytes): what MAME must show on the patched title
    expected_heroes(orig, ref)  RGB bytes: the heroes picture before Start = `ref` (the unpatched ROM's screen) + the box

Design (docs/notes/intro-screens.md, docs/engine.md "Intro screens"):
- Title (Intro 0x14A4-0x1506): the picture is LZSS blobs on the window plane (VRAM 0xD000), tiles 0x2EF20 -> VRAM 0,
  name table 0x308DC -> 0xD000, palette 0x30E24. The target picture is defined by `compose_title`: the original with
  the scepter one row lower (rows 11-20 -> 12-21; rows 10 and 21 are the same plain-background row) and the committed
  subtitle art (assets/subtitle-many-worlds-mod.png) laid over rows 8-12, re-tiled (an original tile is reused when an
  8x8 block matches it in any palette line and flip, else a new tile is appended: 87 new tiles).
- The patch carries NO original-ROM data: the game still decompresses its own title blobs. Two hooks in asm/intro.s
  (HOOK_TILES after the tiles' DMA, HOOK_MAP after the name table's decompression) build the 87 new tiles from
  original base tiles + pen maps + overlays (TILE_TAB, PENMAPS: only subtitle pixels and one-colour background) and
  DMA them after the original 430, then move the scepter rows and write the 88 subtitle cells (CELL_TAB) in the
  buffer before the game DMAs it. `title_tables` derives the tables from `compose_title` and checks them with a
  Python model of the routines (`build_tiles`), so the tiles in VRAM equal the composed ones byte for byte.
- RAM limit: the decompressor writes to $FF0000; the largest original blob (heroes tiles) ends at $FF5621 and the
  mod's RAM starts at $FF5624 (select4, world code). The new tiles are built in the buffer after the original ones and
  must end at or below BUF_LIMIT (asserted).
- Heroes picture: asm/intro.s's intro_box, called from Intro 0x1642 (HOOK), draws the class box CLEARWIN(7,1,27,4)
  and prints two lines with the game's own routines before the palette load and fade-in.

The subtitle asset is a palette PNG: pixel value = title CRAM index (palette line * 16 + pen) of its colour,
255 = transparent; it covers y SUBTITLE_Y.. (30 rows). Only its colour values matter: the re-tiler picks the palette
line per tile. Stdlib only (gate scripts run in .venv without PIL).
"""

import struct
import zlib
from pathlib import Path

from kb.asm import assemble

ROOT = Path(__file__).resolve().parent.parent
INTRO_SRC = ROOT / "asm/intro.s"
SUBTITLE = ROOT / "assets/subtitle-many-worlds-mod.png"
SUBTITLE_Y = 69

# ---- original ROM (STATIC + MEASURED, docs/notes/intro-screens.md)
LZ_DECODER = 0x18B0C                      # $c(a5): (src, dst); blob = u32 csize, u32 dsize, stream
TITLE_TILES, TITLE_MAP, TITLE_PAL = 0x2EF20, 0x308DC, 0x30E24
HERO_TILES, HERO_MAP, HERO_PAL = 0x2B28A, 0x2E774, 0x2EEAE
FONT = 0x0B6E                             # UI font, 124 tiles loaded at VRAM tile 0x780 by MainCProgram 0x1432
FONT_BASE = 0x780
GLYPHS = 0x18D26                          # PRINT's glyph table: u16[128], index = char & 0x7F
PRINT, CLEARWIN = 0x18CB6, 0x18E26
DMA = 0x18C46                             # $6(a5): (src, vram, bytes) 68k -> VRAM
BUF_PTR = -0x263E                         # -$263e(a5) = $FF0000, the decompression buffer (Intro 0x14A4, 0x14D4, 0x14FE)
PRINT_PAL = 0x6000                        # $FFE52C, OR'd into every glyph (InitKB 0x1144)
BOX = (7, 1, 27, 4)                       # x, y, w, h in cells: the class box after Start (h patched to 4 at 0x1758)
LINES = ((13, 2, "King's Bounty:"), (13, 3, "Many Worlds Mod"))
BUF_LIMIT = 0x5622                        # max decompressed bytes: $FF0000..$FF5621 (the heroes tiles' own size)
MAP_W, ROWS, COLS = 64, 28, 40            # name table 64 x 28; 40 columns visible (H40)
SCEPTER = (11, 20)                        # name-table rows of the scepter, moved down one row
HOOK = 0x1642
HOOK_ORIGINAL = bytes.fromhex("2ebc0002eeae")   # move.l #$2eeae,(a7)
HOOK_TILES, HOOK_MAP = 0x14DC, 0x14E8           # both move.l #$308dc,(a7): before / after the name table's decompression
HOOK_MAP_ORIGINAL = bytes.fromhex("2ebc000308dc")
VEC = {"box": 0, "tiles": 4, "map": 8}         # asm/intro.s entry vector: bra.w per hook
LEVELS = (0, 52, 87, 116, 144, 172, 206, 255)  # MAME's 8-bit value for a 3-bit CRAM component (measured on the title)

# ---- placement in the 4 MB ROM (after the world code at 0x3F0000, below the end; kb/m1.py asserts no overlap)
INTRO_ORG = 0x3F1000
INTRO_LIMIT = 0x3F8000
SYMS = {"PRINT": PRINT, "CLEARWIN": CLEARWIN, "DMA": DMA, "HERO_PAL": HERO_PAL, "TITLE_MAP": TITLE_MAP, "BUF_PTR": BUF_PTR,
        "BOX_H": BOX[3], "SHIFT_LO": SCEPTER[0] - 1, "SHIFT_HI": SCEPTER[1]}


# ---- LZSS (the game's format)
def unlz(data, addr):
  """Decode the blob at `addr`: returns (bytes, stream length incl. the 8-byte header). Mirrors 0x18B0C exactly:
  4 KB ring of spaces, write pointer 0xFEE, flag bits LSB first (1 = literal byte; 0 = 2 bytes: 12-bit ring offset,
  4-bit length + 3)."""
  n = struct.unpack(">I", data[addr + 4:addr + 8])[0]
  p, ring, r, out, flags = addr + 8, bytearray(b" " * 4096), 0xFEE, bytearray(), 0
  while len(out) < n:
    flags >>= 1
    if not flags & 0x100:
      flags = data[p] | 0xFF00
      p += 1
    if flags & 1:
      c = data[p]
      p += 1
      out.append(c)
      ring[r] = c
      r = (r + 1) & 0xFFF
    else:
      off = data[p] | (data[p + 1] & 0xF0) << 4
      ln = (data[p + 1] & 0xF) + 3
      p += 2
      for k in range(ln):
        c = ring[(off + k) & 0xFFF]
        out.append(c)
        ring[r] = c
        r = (r + 1) & 0xFFF
        if len(out) >= n:
          break
  return bytes(out), p - addr


# ---- PNG (palette, 8 bit) without PIL
def read_index_png(path):
  """(w, h, indices bytes, transparent index set) of an 8-bit palette PNG (any filter, no interlace)."""
  d = Path(path).read_bytes()
  pos, idat, trns, hdr = 8, b"", b"", None
  while pos < len(d):
    n, t = struct.unpack(">I4s", d[pos:pos + 8])
    body = d[pos + 8:pos + 8 + n]
    pos += 12 + n
    if t == b"IHDR":
      hdr = struct.unpack(">IIBBBBB", body)
    elif t == b"tRNS":
      trns = body
    elif t == b"IDAT":
      idat += body
  w, h, depth, ctype, _, _, interlace = hdr
  if (depth, ctype, interlace) != (8, 3, 0):
    raise ValueError(f"{path}: want an 8-bit palette PNG, not interlaced")
  raw, out, prev = zlib.decompress(idat), bytearray(), bytearray(w)
  for y in range(h):
    ft, line = raw[y * (w + 1)], bytearray(raw[y * (w + 1) + 1:(y + 1) * (w + 1)])
    for i in range(w):
      a, b, c = (line[i - 1] if i else 0), prev[i], (prev[i - 1] if i else 0)
      if ft == 1:
        line[i] = (line[i] + a) & 255
      elif ft == 2:
        line[i] = (line[i] + b) & 255
      elif ft == 3:
        line[i] = (line[i] + ((a + b) >> 1)) & 255
      elif ft == 4:
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
    out += line
    prev = line
  return w, h, bytes(out), {i for i, v in enumerate(trns) if v == 0}


# ---- tiles and pictures
def _pixel(tiles, ti, x, y):
  b = tiles[ti * 32 + y * 4 + x // 2]
  return b >> 4 if x % 2 == 0 else b & 15


def _cell(tiles, e):
  """64 pens of the cell shown by name-table entry e (flips applied), row-major."""
  ti, hf, vf = e & 0x7FF, e & 0x800, e & 0x1000
  return [_pixel(tiles, ti, 7 - x if hf else x, 7 - y if vf else y) for y in range(8) for x in range(8)]


def _palette(orig, addr):
  p, _ = unlz(orig, addr)
  return list(struct.unpack(">64H", p[:128]))


def _rgb(c):
  return bytes((LEVELS[(c >> 1) & 7], LEVELS[(c >> 5) & 7], LEVELS[(c >> 9) & 7]))


def title_original(orig):
  """(tiles bytes, name-table entries list, palette words) of the original title, decoded from the ROM."""
  t, _ = unlz(orig, TITLE_TILES)
  m, _ = unlz(orig, TITLE_MAP)
  n = struct.unpack(">H", t[:2])[0]
  h, w = struct.unpack(">HH", m[:4])
  assert (h, w) == (ROWS, MAP_W) and len(t) == 2 + 32 * n, "unexpected title blob layout"
  return t[2:], list(struct.unpack(f">{h * w}H", m[4:4 + 2 * h * w])), _palette(orig, TITLE_PAL)


def compose_title(orig, subtitle=SUBTITLE):
  """(tiles bytes, entries, info): the original title with the scepter one row lower and the subtitle laid over it."""
  tiles, ent, pal = title_original(orig)
  ntiles = len(tiles) // 32
  row = lambda r: ent[r * MAP_W:(r + 1) * MAP_W]
  lo, hi = SCEPTER
  assert row(hi + 1) == row(lo - 1), "the rows above and below the scepter should be the same background row"
  for r in range(hi + 1, lo - 1, -1):
    ent[r * MAP_W:(r + 1) * MAP_W] = row(r - 1)
  w, h, idx, clear = read_index_png(subtitle)
  assert w == COLS * 8 and SUBTITLE_Y + h <= ROWS * 8
  tiles = bytearray(tiles)
  # library: colour block (64 CRAM words) -> entry, over every tile, palette line and flip
  lib = {}

  def learn(ti):
    for line in range(4):
      for f in range(4):
        e = ti | f << 11 | line << 13
        lib.setdefault(tuple(pal[line * 16 + v] for v in _cell(tiles, e)), e)

  for ti in range(ntiles):
    learn(ti)
  reused = changed = 0
  for cy in range(SUBTITLE_Y // 8, (SUBTITLE_Y + h - 1) // 8 + 1):
    for cx in range(COLS):
      e = ent[cy * MAP_W + cx]
      pens = _cell(tiles, e)
      assert 0 not in pens, "pen 0 (transparent) in a title tile"
      blk = [pal[(e >> 13 & 3) * 16 + v] for v in pens]
      touched = False
      for k in range(64):
        y = cy * 8 + k // 8 - SUBTITLE_Y
        if 0 <= y < h:
          v = idx[y * w + cx * 8 + k % 8]
          if v not in clear:
            assert v < 64, f"subtitle pixel index {v} is not a CRAM index"
            blk[k], touched = pal[v], True
      if not touched:
        continue
      changed += 1
      key = tuple(blk)
      if key not in lib:
        line = next((L for L in range(4) if set(blk) <= set(pal[L * 16 + 1:L * 16 + 16])), None)
        assert line is not None, f"cell ({cx},{cy}): its colours are not in one palette line"
        pens = [pal[line * 16 + 1:line * 16 + 16].index(c) + 1 for c in blk]
        tiles += bytes(pens[i] << 4 | pens[i + 1] for i in range(0, 64, 2))
        learn(len(tiles) // 32 - 1)
      else:
        reused += 1
      ent[cy * MAP_W + cx] = lib[key]
  info = {"tiles_orig": ntiles, "tiles": len(tiles) // 32, "cells": changed, "cells_reused": reused}
  return bytes(tiles), ent, info


def _shifted(ent):
  """The original name table with rows SCEPTER[0]-1..SCEPTER[1] moved down one row (what intro_map's copy loop does)."""
  ent = list(ent)
  lo, hi = SCEPTER
  for r in range(hi + 1, lo - 1, -1):
    ent[r * MAP_W:(r + 1) * MAP_W] = ent[(r - 1) * MAP_W:r * MAP_W]
  return ent


def title_tables(orig, subtitle=SUBTITLE):
  """(penmaps, tile table, cell table, info): the data asm/intro.s needs to turn the original title into compose_title's.
  Formats in asm/intro.s. Each new tile is described by the cell that first uses it: base = that cell's entry before the
  subtitle, pen map = base palette line -> new tile's line, overlay = the subtitle's pens there, plus the fill pen where
  the base tile is one plain colour; every other pixel (original art) is left 0 and comes from the base tile at run time."""
  tiles, ent, info = compose_title(orig, subtitle)
  t0, e0, pal = title_original(orig)
  n0 = len(t0) // 32
  sh = _shifted(e0)
  w, h, idx, clear = read_index_png(subtitle)
  cells = [(4 + 2 * i, ent[i]) for i in range(len(ent)) if ent[i] != sh[i]]
  assert ent == [dict(cells).get(4 + 2 * i, v) for i, v in enumerate(sh)]
  first = {}
  for i in range(len(ent)):
    if ent[i] != sh[i] and ent[i] & 0x7FF >= n0:
      first.setdefault(ent[i] & 0x7FF, i)
  n = len(tiles) // 32 - n0
  assert sorted(first) == list(range(n0, n0 + n)), "every new tile must be used by a cell"
  maps, recs = [], bytearray()
  for ti in range(n0, n0 + n):
    i = first[ti]
    b, e = sh[i], ent[i]
    assert not (b | e) & 0x1800 and e & 0x7FF == ti, f"cell {i}: flipped base or new tile"
    line, line2 = b >> 13 & 3, e >> 13 & 3
    row = pal[line2 * 16 + 1:line2 * 16 + 16]
    pm = bytes([0] + [row.index(pal[line * 16 + p]) + 1 if pal[line * 16 + p] in row else p for p in range(1, 16)])
    if pm not in maps:
      maps.append(pm)
    base = _cell(t0, b)
    ov = [0] * 64
    for k in range(64):
      y, x = (i // MAP_W) * 8 + k // 8 - SUBTITLE_Y, (i % MAP_W) * 8 + k % 8
      if 0 <= y < h and idx[y * w + x] not in clear:
        ov[k] = row.index(pal[idx[y * w + x]]) + 1
      elif len(set(base)) == 1:
        ov[k] = pm[base[k]]                       # plain one-colour background: not original art, stored as is
    recs += struct.pack(">HH", (b & 0x7FF) * 32, maps.index(pm) * 16) + bytes(ov[j] << 4 | ov[j + 1] for j in range(0, 64, 2))
  penmaps = b"".join(maps)
  tile_tab = struct.pack(">HH", n0, n - 1) + bytes(recs)
  cell_tab = struct.pack(">H", len(cells) - 1) + b"".join(struct.pack(">HH", o, v) for o, v in cells)
  assert build_tiles(t0, penmaps, tile_tab) == tiles[n0 * 32:], "tile tables do not rebuild the composed tiles"
  assert 2 + len(tiles) <= BUF_LIMIT, f"new title tiles end at $FF{2 + len(tiles):04X}: past the buffer limit, into the mod's RAM"
  info.update({"cells_written": len(cells), "penmaps": len(maps), "tiles_end": 2 + len(tiles)})
  return penmaps, tile_tab, cell_tab, info


def build_tiles(t0, penmaps, tile_tab):
  """Python model of intro_tiles: the new tiles' bytes from the original tiles `t0` (without the count word)."""
  first, n1 = struct.unpack(">HH", tile_tab[:4])
  out, p = bytearray(), 4
  for _ in range(n1 + 1):
    bo, mo = struct.unpack(">HH", tile_tab[p:p + 4])
    p += 4
    m = penmaps[mo:mo + 16]
    for j in range(32):
      v, o = t0[bo + j], tile_tab[p]
      p += 1
      out.append((o & 0xF0 or m[v >> 4] << 4) | (o & 0x0F or m[v & 15]))
  return bytes(out)


def render(tiles, ent, pal, under=None, cells=None):
  """RGB bytes (320 x 224) of a window-plane picture. `cells` limits drawing to {(cx, cy)}; elsewhere (and for pen 0)
  the pixel comes from `under` (RGB bytes) or is black."""
  out = bytearray(under) if under else bytearray(COLS * 8 * ROWS * 8 * 3)
  for cy in range(ROWS):
    for cx in range(COLS):
      if cells is not None and (cx, cy) not in cells:
        continue
      e = ent[cy * MAP_W + cx] if isinstance(ent, list) else ent[(cx, cy)]
      for k, v in enumerate(_cell(tiles, e)):
        if v:
          o = ((cy * 8 + k // 8) * COLS * 8 + cx * 8 + k % 8) * 3
          out[o:o + 3] = _rgb(pal[(e >> 13 & 3) * 16 + v])
  return bytes(out)


def expected_title(orig, subtitle=SUBTITLE):
  tiles, ent, _ = compose_title(orig, subtitle)
  return COLS * 8, ROWS * 8, render(tiles, ent, _palette(orig, TITLE_PAL))


# ---- heroes box
def box_cells(glyphs, box=BOX, lines=LINES):
  """{(cx, cy): window entry} the hook writes: CLEARWIN 0x18E26's tiles, then PRINT's glyphs (table at GLYPHS | PRINT_PAL)."""
  x, y, w, h = box
  cells = {}
  for j in range(h):
    edge, mid = ((0xE7E0, 0xE7E1) if j == 0 else (0xF7E0, 0xF7E1) if j == h - 1 else (0xE7E2, 0xE781))
    for i in range(w):
      cells[(x + i, y + j)] = mid if 0 < i < w - 1 else edge | (0x800 if i == w - 1 else 0)
  for lx, ly, s in lines:
    for i, ch in enumerate(s.encode("ascii")):
      cells[(lx + i, ly)] = glyphs[ch & 0x7F] | PRINT_PAL
  return cells


def expected_heroes(orig, ref):
  """RGB bytes of the heroes picture before Start: `ref` (the same frame on a ROM without this patch) with the box and
  both lines drawn from the ROM's font and the heroes palette (line 3). The box tiles have no pen 0."""
  f, _ = unlz(orig, FONT)
  font = bytes(FONT_BASE * 32) + f[2:]          # index by VRAM tile number
  glyphs = struct.unpack(">128H", orig[GLYPHS:GLYPHS + 256])
  cells = box_cells(glyphs)
  return render(font, cells, _palette(orig, HERO_PAL), under=ref, cells=set(cells))


# ---- patch
def layout(orig):
  """(blobs [(name, bytes)], {name: address}, info): the code and tables apply() writes, 16-byte aligned from INTRO_ORG."""
  penmaps, tile_tab, cell_tab, info = title_tables(orig)

  def place(code_len):
    addr, a = {}, INTRO_ORG
    for name, n in (("code", code_len), ("penmaps", len(penmaps)), ("tiles", len(tile_tab)), ("cells", len(cell_tab))):
      addr[name] = a
      a = (a + n + 15) & ~15
    return addr, a

  syms = lambda addr: {**SYMS, "PENMAPS": addr["penmaps"], "TILE_TAB": addr["tiles"], "CELL_TAB": addr["cells"]}
  c = assemble(INTRO_SRC, INTRO_ORG, syms(place(0)[0]), tag="intro")     # sizes do not depend on the table addresses (abs.l)
  addr, end = place(len(c))
  c2 = assemble(INTRO_SRC, INTRO_ORG, syms(addr), tag="intro")
  assert len(c2) == len(c)
  assert end <= INTRO_LIMIT, f"intro data ends at {end:#x} > {INTRO_LIMIT:#x}"
  info["end"] = end
  return [("code", c2), ("penmaps", penmaps), ("tiles", tile_tab), ("cells", cell_tab)], addr, info


def sites(addr):
  """[(rom address, original bytes, new bytes)] of every patched site: jsr to the routine's vector entry."""
  jsr = lambda k: bytes.fromhex("4eb9") + (addr["code"] + VEC[k]).to_bytes(4, "big")
  return [(HOOK_TILES, HOOK_MAP_ORIGINAL, jsr("tiles")), (HOOK_MAP, HOOK_MAP_ORIGINAL, jsr("map")), (HOOK, HOOK_ORIGINAL, jsr("box"))]


def apply(rom):
  """Write the intro patch into rom.data (asserting the original bytes and free space); returns an info dict."""
  blobs, addr, info = layout(rom.original)
  for a, o, n in sites(addr):
    assert rom.original[a:a + len(o)] == o and rom.data[a:a + len(o)] == o, f"intro site {a:#x}: unexpected bytes"
  assert set(rom.data[INTRO_ORG:info["end"]]) == {0xFF}, "intro range is not free"
  for name, blob in blobs:
    rom.data[addr[name]:addr[name] + len(blob)] = blob
  for a, o, n in sites(addr):
    rom.data[a:a + len(n)] = n
  info.update({"org": INTRO_ORG, "addr": addr, "code_len": len(blobs[0][1])})
  return info


def verify(rom_bytes, orig):
  """[(name, ok, detail)]: the hook sites, the routine and its tables are in place (the tables rebuild the composed title)."""
  blobs, addr, info = layout(orig)
  s_ok = all(rom_bytes[a:a + len(n)] == n for a, o, n in sites(addr))
  b_ok = all(rom_bytes[addr[k]:addr[k] + len(b)] == b for k, b in blobs)
  return [("intro", s_ok and b_ok, f"{len(sites(addr))} hooks, routine {len(blobs[0][1])} B at {addr['code']:#x}, title +{info['tiles'] - info['tiles_orig']} tiles "
           f"(table {addr['tiles']:#x}), {info['cells_written']} cells (table {addr['cells']:#x}), end {info['end']:#x}")]
