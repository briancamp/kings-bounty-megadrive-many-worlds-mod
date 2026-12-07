#!/usr/bin/env python3
"""Contact sheet of a continent's picks (iteration 2): every pick rendered with the tile atlas (tools/render_map.py --mode
full), scaled down and laid out 5 per row, the seed number in the top-left corner of each.

  tools/contact_sheet.py NAME [--seeds 1,4,9] [--scale 6] [--cols 5] [--out build/p3/sheet-NAME.png] [--each DIR]

Seeds default to build/pool/NAME/pick.json. --each DIR also writes one full-size render per seed (DIR/NAME-sS.png), for
looking at every map. Output is ROM-derived (git-ignored build/)."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import pool  # noqa: E402
import render_map  # noqa: E402

DIGITS = {                               # 3x5 pixel font, rows top to bottom
  "0": ("111", "101", "101", "101", "111"), "1": ("010", "110", "010", "010", "111"), "2": ("111", "001", "111", "100", "111"),
  "3": ("111", "001", "111", "001", "111"), "4": ("101", "101", "111", "001", "001"), "5": ("111", "100", "111", "001", "111"),
  "6": ("111", "100", "111", "101", "111"), "7": ("111", "001", "010", "010", "010"), "8": ("111", "101", "111", "101", "111"),
  "9": ("111", "101", "111", "001", "111"), "s": ("000", "111", "100", "011", "111"),
}
GAP = 8
BG = b"\x20\x20\x20"
_CTX = []


def ctx():
  if not _CTX:
    _CTX.append(pool.Context())
  return _CTX[0]


def scaled(seed_map, k, atlas, f):
  """The full render of one continent map, every f-th pixel: (w, h, rows of RGB bytes)."""
  maps = ctx().maps_with(k, seed_map)
  w, h, data = render_map.render_full(render_map.game_tiles(maps), k, atlas)
  rows = []
  for y in range(0, h, f):
    row = data[y * w * 3:(y + 1) * w * 3]
    rows.append(b"".join(row[x * 3:x * 3 + 3] for x in range(0, w, f)))
  return len(rows[0]) // 3, len(rows), rows


def label(rows, text, px=4):
  """Write `text` (digits) into the top-left corner of rows (a list of bytearrays), white on black."""
  wpx = (len(text) * 4 + 1) * px
  for y in range(7 * px):
    rows[y][0:wpx * 3] = b"\x00" * (wpx * 3)
  for i, ch in enumerate(text):
    for r, line in enumerate(DIGITS[ch]):
      for c, bit in enumerate(line):
        if bit == "1":
          for dy in range(px):
            x0 = (1 + i * 4 + c) * px
            rows[(1 + r) * px + dy][x0 * 3:(x0 + px) * 3] = b"\xff" * (px * 3)


def main(argv=None):
  ap = argparse.ArgumentParser()
  ap.add_argument("name")
  ap.add_argument("--seeds")
  ap.add_argument("--scale", type=int, default=6)
  ap.add_argument("--cols", type=int, default=5)
  ap.add_argument("--out")
  ap.add_argument("--each")
  a = ap.parse_args(argv)
  name = a.name.lower()
  k = pool.continent_index(name)
  seeds = [int(s) for s in a.seeds.split(",") if s.strip()] if a.seeds else json.loads((pool.pool_path(name) / "pick.json").read_text())["seeds"]
  atlas, _ = render_map.load_atlas()
  tiles = []
  for s in seeds:
    raw = pool.load_pool_map(name, s)
    if a.each:
      maps = ctx().maps_with(k, raw)
      w, h, data = render_map.render_full(render_map.game_tiles(maps), k, atlas)
      render_map.write_png(Path(a.each) / f"{name}-s{s}.png", w, h, data)
    w, h, rows = scaled(raw, k, atlas, a.scale)
    rows = [bytearray(r) for r in rows]
    label(rows, f"s{s}")
    tiles.append(rows)
  cols = min(a.cols, len(tiles))
  nrows = (len(tiles) + cols - 1) // cols
  W, H = cols * w + (cols + 1) * GAP, nrows * h + (nrows + 1) * GAP
  out = [bytearray(BG * W) for _ in range(H)]
  for i, rows in enumerate(tiles):
    x0, y0 = GAP + (i % cols) * (w + GAP), GAP + (i // cols) * (h + GAP)
    for y, row in enumerate(rows):
      out[y0 + y][x0 * 3:x0 * 3 + len(row)] = row
  path = Path(a.out) if a.out else ROOT / f"build/p3/sheet-{name}.png"
  render_map.write_png(path, W, H, b"".join(bytes(r) for r in out))
  print(f"{path} {W}x{H} ({len(tiles)} maps: {', '.join(f's{s}' for s in seeds)})")
  return 0


if __name__ == "__main__":
  sys.exit(main())
