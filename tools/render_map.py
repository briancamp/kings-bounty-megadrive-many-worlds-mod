#!/usr/bin/env python3
"""Map renderer: draws a continent as the game does (tile atlas learned from the running game), or in false colour.

  tools/render_map.py --build-atlas [--rom ROM]            learn the atlas -> build/atlas/ (ROM-derived, git-ignored)
  tools/render_map.py MAPS --continent C [--mode M]        MAPS = orig | DIR | ROM.md | FILE.bin   (--slot 1: pool slot 1 of a ROM)
        --mode atlas   (default) the 5x5-cell game view around --view X Y, drawn from the atlas (240x192, as on screen)
        --mode sheet   whole 64x64 map, one atlas-mean colour per tile (--px 4..8 per tile): a contact sheet (tools/contact_sheet.py)
        --mode false   whole map, flat false colours (no atlas needed)
        --mode full    whole map with the atlas tile images (3072x2560)
        --out FILE     default build/render/NAME-cC-MODE.png

How the atlas is learned (docs/notes/p2-renderer.md): the ORIGINAL ROM (original + base patches) runs headless in MAME; for a
set of hero positions the harness does `teleport X Y C`, opens the puzzle screen and closes it (a full-screen event is what makes
the game redraw the whole map around the hero), takes a screenshot, and every fully visible cell is cut out and filed under the
tile value the original map has there. The atlas keeps the majority image per value; values whose cells differ between sightings
are flagged overlay/unknown and masked in comparisons.

Screen geometry (measured): the map window is x 8..247, y 24..215 (240x192); a tile is 48x40 px; the hero's tile is the cell at
the window's centre (cell column 2, row 2, drawn at x 104..151, y 100..139); rows above are y+1 (row 0 = y 0 is the bottom),
so cell (c, r) shows tile (hx + c - 2, hy + 2 - r); the top and bottom cell rows are clipped to 36 and 35 visible pixel rows.
The hero sprite (38x32) is the only overlay inside its own cell.
Pure standard library (own PNG reader and writer).
"""

import argparse
import colorsys
import json
import os
import struct
import subprocess
import sys
import zlib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kb import offsets  # noqa: E402
from kb.mapcheck import BARRIERS, MapSet  # noqa: E402
from kb.patches import BASE_PATCHES  # noqa: E402
from kb.rom import Rom  # noqa: E402

ATLAS_DIR = ROOT / "build/atlas"
RENDER_DIR = ROOT / "build/render"
WORK = ROOT / "build/p2shot"
BOOT_STEPS = ROOT / "tests/mame/shots/boot.steps"

# ---- screen geometry (measured, see the module docstring)
WIN = (8, 24, 248, 216)          # map window x0, y0, x1, y1 (exclusive)
TW, TH = 48, 40                  # tile size in px
CELL_X0, CELL_Y0 = 8, 32         # top-left of cell (0, 0); cell row -1 is only 8 px visible above it, row 4 only 24 px below
COLS = 5
ROW_RANGE = range(-1, 5)         # cell rows that are at least partly in the window
FULL_ROWS = (0, 1, 2, 3)         # cell rows fully inside the window
HERO = (2, 2)                    # hero cell (column, row)
HERO_RECT = (108, 102, 150, 138) # screen rect covered by the hero sprite (measured 110..147 x 104..135, plus margin)
HERO_CELLS = ((2, 1), (2, 2))    # cells the sprite touches: the one above the hero's tile gets its feet-end 8 px
SCREEN = (320, 224)
DAYS = 7000                      # test-only: days left poked before every shot (no "Week of" popup in the way)
MONSTER_X, MONSTER_BYTES = 0xFFF14E, 160
OFF = -1                         # atlas key for cells outside the map
# Palette-cycled colours: the coast outline (and similar water-edge pixels) cycles through these entries over time, so the same
# tile looks different in two screenshots. Comparisons treat every pixel in this set as equal (measured on tile 0x14).
CYCLE = ((0, 116, 0), (87, 206, 206), (52, 144, 144), (52, 172, 172), (87, 255, 255), (0, 87, 87))


# ---- PNG (stdlib)
class Image:
  """RGB image: width, height, row-major bytes (3 per pixel)."""

  def __init__(self, w, h, data):
    self.w, self.h, self.data = w, h, data

  def crop(self, x0, y0, x1, y1):
    """Bytes of the rectangle, rows concatenated."""
    return b"".join(self.data[(y * self.w + x0) * 3:(y * self.w + x1) * 3] for y in range(y0, y1))


def _unfilter(raw, w, h, bpp):
  """Undo the PNG scanline filters; returns rows as bytearrays."""
  stride, rows, prev = w * bpp, [], bytearray(w * bpp)
  for y in range(h):
    ft, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
    if ft == 1:
      for i in range(bpp, stride):
        line[i] = (line[i] + line[i - bpp]) & 255
    elif ft == 2:
      line = bytearray((a + b) & 255 for a, b in zip(line, prev))
    elif ft == 3:
      for i in range(stride):
        line[i] = (line[i] + (((line[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 255
    elif ft == 4:
      for i in range(stride):
        a, b, c = (line[i - bpp] if i >= bpp else 0), prev[i], (prev[i - bpp] if i >= bpp else 0)
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
    rows.append(line)
    prev = line
  return rows


def read_png(path):
  """Image from an 8-bit non-interlaced PNG (greyscale, RGB, palette, RGBA)."""
  d = Path(path).read_bytes()
  pos, idat, plte, hdr = 8, b"", b"", None
  while pos < len(d):
    n, t = struct.unpack(">I4s", d[pos:pos + 8])
    body = d[pos + 8:pos + 8 + n]
    pos += 12 + n
    if t == b"IHDR":
      hdr = struct.unpack(">IIBBBBB", body)
    elif t == b"PLTE":
      plte = body
    elif t == b"IDAT":
      idat += body
  w, h, depth, ctype, _, _, interlace = hdr
  if depth != 8 or interlace or ctype not in (0, 2, 3, 6):
    raise ValueError(f"{path}: unsupported PNG (depth {depth}, type {ctype}, interlace {interlace})")
  bpp = {0: 1, 2: 3, 3: 1, 6: 4}[ctype]
  rows = _unfilter(zlib.decompress(idat), w, h, bpp)
  out = bytearray()
  for r in rows:
    if ctype == 2:
      out += r
    elif ctype == 6:
      for i in range(0, len(r), 4):
        out += r[i:i + 3]
    elif ctype == 0:
      for v in r:
        out += bytes((v, v, v))
    else:
      for v in r:
        out += plte[v * 3:v * 3 + 3]
  return Image(w, h, bytes(out))


def write_png(path, w, h, data):
  """Write RGB bytes (w*h*3) as a PNG."""
  raw = b"".join(b"\x00" + data[y * w * 3:(y + 1) * w * 3] for y in range(h))

  def chunk(t, body):
    return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)
  Path(path).parent.mkdir(parents=True, exist_ok=True)
  Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                         + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# ---- maps
def load_maps(src, slot=0):
  """MapSet from `orig`, a folder of continent .bin files, a single .bin (used for all four), or a ROM image (pool slot 0/1)."""
  if isinstance(src, MapSet):
    return src
  if src == "orig":
    return MapSet.from_rom(bytes(Rom.load().data))
  p = Path(src)
  if p.is_dir():
    return MapSet.from_dir(p)
  data = p.read_bytes()
  if len(data) == 4096:
    return MapSet([data] * 4)
  return MapSet.from_rom(data, base=offsets.MAP_ROM if slot == 0 else offsets.MAP_POOL_SLOT1)


def game_tiles(maps):
  """What the game holds after a new game: bit 7 cleared, and Play's 0x11 on the three barrier tiles of Continentia."""
  out = [bytearray(n) for n in maps.norm]
  for x, y in BARRIERS:
    out[0][y * 64 + x] = 0x11
  return [bytes(b) for b in out]


def tile_at(tiles, k, x, y):
  """Tile value at (x, y) on continent k, or OFF outside the map."""
  return tiles[k][y * 64 + x] if 0 <= x < 64 and 0 <= y < 64 else OFF


# ---- geometry helpers
def cell_tile(hx, hy, c, r):
  """Map tile shown in cell (c, r) when the hero is on (hx, hy) (row 0 of the screen is the top = highest y)."""
  return hx + c - 2, hy + 2 - r


def cell_rect(c, r):
  """(x0, y0, x1, y1) of the visible part of cell (c, r) on screen and the first/last cell row it shows."""
  x0, y0 = CELL_X0 + c * TW, CELL_Y0 + r * TH
  vy0, vy1 = max(y0, WIN[1]), min(y0 + TH, WIN[3])
  return x0, vy0, x0 + TW, vy1, vy0 - y0, vy1 - y0


def shot_cell(img, c, r):
  """Visible pixels of cell (c, r) of a screenshot, and the cell-row range they correspond to."""
  x0, y0, x1, y1, lo, hi = cell_rect(c, r)
  return img.crop(x0, y0, x1, y1), lo, hi


def atlas_rows(tile_bytes, lo, hi):
  """Rows lo..hi of a 48x40 atlas tile (bytes)."""
  return tile_bytes[lo * TW * 3:hi * TW * 3]


def canon(data):
  """RGB bytes with every palette-cycled colour replaced by CYCLE[0], so that two sightings of one tile compare equal."""
  out = bytearray(data)
  for col in CYCLE[1:]:
    pat, i = bytes(col), data.find(bytes(col))
    while i >= 0:
      if i % 3 == 0:
        out[i:i + 3] = bytes(CYCLE[0])
      i = data.find(pat, i + 1)
  return bytes(out)


def diff_px(a, b):
  """Number of pixels that differ between two equally long RGB byte strings."""
  if a == b:
    return 0
  return sum(1 for i in range(0, len(a), 3) if a[i:i + 3] != b[i:i + 3])


# ---- running MAME: teleport + redraw + screenshot per point
def base_rom():
  """The original ROM + base patches (integrity check off) -> build/p2shot/atlas-base.md (a new file; the original is only read)."""
  rom = Rom.load()
  for patch in BASE_PATCHES.values():
    patch(rom)
  rom.fix_checksum()
  path = WORK / "atlas-base.md"
  WORK.mkdir(parents=True, exist_ok=True)
  rom.write(path)
  return path


def shot_steps(points, run, snap_name):
  """Step file text: boot, then per point: teleport, puzzle open/close (forces a full map redraw), peeks, snapshot."""
  L = [f"# {run}: generated by tools/render_map.py", f"include {BOOT_STEPS}", "tag helpers",
       f"fill8 {MONSTER_X:X} {MONSTER_BYTES} 7F        # no wandering armies on the screen", "wait 10",
       f"dumpram ../p2shot/{run}/ram.bin"]
  for i, (x, y, k) in enumerate(points):
    L += [f"tag p{i:04d}", "settle", f"poke16 {offsets.RAM_DAYS_LEFT:X} {DAYS:X}", f"teleport {x} {y} {k}", "menu 6",
          f"trywait8 {offsets.RAM_OVERWORLD:X} 0 90", "settle", f"trywait8 {offsets.RAM_OVERWORLD:X} 1 150", "wait 20"]
    L += [f"peek8 {a:X}" for a in (offsets.RAM_HERO_X, offsets.RAM_HERO_Y, offsets.RAM_CONTINENT, offsets.RAM_OVERWORLD, 0xFFE804, 0xFFE806)]
    L.append(f"snap {snap_name(i)}")
  L += ["tag done", "exit"]
  return "\n".join(L) + "\n"


def parse_shots(log, n):
  """Per point index: {'peek': {ADDR: value}, 'bad': [timeout lines]} from the MAME log."""
  out, cur = {}, None
  for line in log.splitlines():
    f = line.split("\t")
    if f[0] == "tag" and len(f) > 1 and f[1].startswith("p") and f[1][1:].isdigit():
      cur = out.setdefault(int(f[1][1:]), {"peek": {}, "bad": []})
    elif cur is not None and f[0].startswith("peek8") and len(f) >= 4:
      cur["peek"][f[1]] = int(f[3])
    elif cur is not None and line.startswith(("TRYWAIT-TIMEOUT", "SETTLE-FAILED", "TIMEOUT")):
      cur["bad"].append(line)
  return out


def read_ram_map(run):
  """The four continents as the running game holds them (RAM $FF9C52, dumped right after the new game started)."""
  ram = (WORK / run / "ram.bin").read_bytes()
  base = offsets.MAP_RAM - 0xFF0000
  return [ram[base + k * 4096: base + (k + 1) * 4096] for k in range(4)]


def resolve(tiles, ram):
  """`tiles` with the game's own new-game roll applied: a 0x0B spot becomes a chest, dwelling, army, ... (docs/notes/p2-renderer.md)."""
  return [bytes(r if t == 0x0B else t for t, r in zip(m, rm)) for m, rm in zip(tiles, ram)]


def capture(rom, points, run, timeout=1800, retry=True):
  """Run `rom` headless and screenshot the hero standing on each (x, y, continent) point.

  Returns a list of dicts {i, x, y, k, png (Path or None), ok, why}; the game's RAM map is read with read_ram_map(run).
  ok means the game agreed: hero on the point, right continent, overworld shown, hero sub-tile phase at the tile centre, no wait
  timed out. Points that are not ok are tried once more in a fresh run (RUN-retry). Files: build/p2shot/RUN/NNNN.png, shots.steps,
  mame.log, ram.bin.
  """
  res = run_once(rom, points, run, timeout)
  bad = [r["i"] for r in res if not r["ok"]]
  if retry and bad:
    again = run_once(rom, [points[i] for i in bad], run + "-retry", timeout)
    for j, i in enumerate(bad):
      if again[j]["ok"]:
        res[i] = dict(again[j], i=i)
  return res


def run_once(rom, points, run, timeout):
  """One MAME run over `points` (see capture)."""
  out = WORK / run
  out.mkdir(parents=True, exist_ok=True)
  steps = out / "shots.steps"
  name = lambda i: f"p2shot-{run}-{i:04d}"  # noqa: E731
  steps.write_text(shot_steps(points, run, name))
  seconds = int((2100 + 230 * len(points)) / 60 * 1.3) + 60
  env = dict(os.environ, KB_STEPS=str(steps))
  cmd = [str(ROOT / "tools/mame-headless.sh"), str(rom), str(seconds), str(ROOT / "tests/mame/harness.lua")]
  try:
    p = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    text = p.stdout + p.stderr
  except subprocess.TimeoutExpired as e:
    text = (e.stdout or b"").decode(errors="replace") + "\nMAME-HUNG\n"
  (out / "mame.log").write_text(text)
  info, res = parse_shots(text, len(points)), []
  for i, (x, y, k) in enumerate(points):
    src = ROOT / "build/mame/snap" / (name(i) + ".png")
    png = out / f"{i:04d}.png"
    if src.exists():
      src.replace(png)
    res.append(judge_shot(i, (x, y, k), info.get(i), png if png.exists() else None))
  return res


def judge_shot(i, point, info, png):
  """Did the game stand where we asked, in the overworld, before the screenshot?"""
  x, y, k = point
  r = {"i": i, "x": x, "y": y, "k": k, "png": png, "ok": False, "why": ""}
  if png is None or info is None:
    r["why"] = "no screenshot"
    return r
  pk = info["peek"]
  got = (pk.get("FFE800"), pk.get("FFE802"), pk.get("FFE7FA"))
  if info["bad"]:
    r["why"] = info["bad"][0][:80]
  elif got != (x, y, k):
    r["why"] = f"hero at {got}, wanted {(x, y, k)}"
  elif pk.get("FFE472") != 1:
    r["why"] = "overworld flag not set"
  elif (pk.get("FFE804"), pk.get("FFE806")) != (3, 2):
    r["why"] = f"hero phase {pk.get('FFE804')},{pk.get('FFE806')} not at the tile centre"
  else:
    r["ok"] = True
  return r


# ---- atlas
def pick_atlas_points(tiles, quota=6):
  """Greedy, deterministic list of (x, y, k) hero positions so that every tile value is seen in >= quota fully visible cells."""
  seen, where = Counter(), {}
  for k, m in enumerate(tiles):
    for i, v in enumerate(m):
      where.setdefault(v, []).append((k, i % 64, i // 64))
  points = [(0, 0, 0), (63, 63, 0), (0, 63, 0), (63, 0, 0), (0, 32, 0), (63, 32, 0), (32, 0, 0), (32, 63, 0),
            (0, 0, 3), (63, 63, 3), (0, 63, 3), (63, 0, 3)]
  order = [(1, 1), (3, 3), (0, 3), (4, 1), (1, 3), (3, 0), (0, 1), (4, 3), (2, 1), (2, 3), (1, 2), (3, 2), (0, 2), (4, 2), (2, 0), (1, 0), (0, 0)]
  chosen = set(points)

  def cover(p):
    hx, hy, k = p
    for c in range(COLS):
      for r in FULL_ROWS:
        if (c, r) not in HERO_CELLS:
          seen[tile_at(tiles, k, *cell_tile(hx, hy, c, r))] += 1
  for p in points:
    cover(p)
  for v in sorted(where, key=lambda v: len(where[v])):
    n, insts = 0, where[v]
    step = max(1, len(insts) // (quota * 3))
    for j in range(0, len(insts), step):
      if seen[v] >= quota:
        break
      k, x, y = insts[j]
      c, r = order[n % len(order)]
      n += 1
      hx, hy = x - (c - 2), y - (2 - r)
      if 0 <= hx < 64 and 0 <= hy < 64 and (hx, hy, k) not in chosen:
        chosen.add((hx, hy, k))
        points.append((hx, hy, k))
        cover((hx, hy, k))
  return points


def learn_atlas(results, tiles):
  """Cut every fully visible non-hero cell of the good screenshots and file it under its map tile value."""
  seen, reps = {}, {}
  for r in results:
    if not r["ok"]:
      continue
    img = read_png(r["png"])
    for c in range(COLS):
      for row in FULL_ROWS:
        if (c, row) in HERO_CELLS:
          continue
        v = tile_at(tiles, r["k"], *cell_tile(r["x"], r["y"], c, row))
        raw = shot_cell(img, c, row)[0]
        seen.setdefault(v, Counter())[canon(raw)] += 1
        reps.setdefault((v, canon(raw)), raw)
  return seen, reps


def save_atlas(seen, reps, meta):
  """Write build/atlas/: tile_NN.png (majority image), atlas.json (counts, variants, flags), sheet.png (overview)."""
  ATLAS_DIR.mkdir(parents=True, exist_ok=True)
  info = {}
  for v, cnt in sorted(seen.items()):
    key, n = cnt.most_common(1)[0]
    total = sum(cnt.values())
    name = "off" if v == OFF else f"{v:02X}"
    write_png(ATLAS_DIR / f"tile_{name}.png", TW, TH, reps[(v, key)])
    info[name] = {"sightings": total, "variants": len(cnt), "majority": n, "stable": n == total}
  (ATLAS_DIR / "atlas.json").write_text(json.dumps({"meta": meta, "geometry": {"win": WIN, "tile": [TW, TH]}, "tiles": info}, indent=1))
  write_sheet({v: reps[(v, cnt.most_common(1)[0][0])] for v, cnt in seen.items()})
  return info


def write_sheet(images):
  """build/atlas/sheet.png: all atlas tiles in a grid, 12 per row (unstable ones are listed in atlas.json)."""
  keys = sorted(images, key=lambda v: (v == OFF, v))
  per, rows = 12, (len(keys) + 11) // 12
  w, h = per * (TW + 2), rows * (TH + 2)
  buf = bytearray(b"\x20\x20\x20" * (w * h))
  for n, v in enumerate(keys):
    img = images[v]
    ox, oy = (n % per) * (TW + 2), (n // per) * (TH + 2)
    for y in range(TH):
      s = ((oy + y) * w + ox) * 3
      buf[s:s + TW * 3] = img[y * TW * 3:(y + 1) * TW * 3]
  write_png(ATLAS_DIR / "sheet.png", w, h, bytes(buf))


def load_atlas():
  """{value: 48x40 RGB bytes} plus {value: info}; raises SystemExit when the atlas is missing."""
  f = ATLAS_DIR / "atlas.json"
  if not f.exists():
    raise SystemExit("no atlas: run tools/render_map.py --build-atlas first (build/atlas/ is ROM-derived and not committed)")
  info = json.loads(f.read_text())["tiles"]
  tiles, meta = {}, {}
  for name, i in info.items():
    v = OFF if name == "off" else int(name, 16)
    tiles[v] = read_png(ATLAS_DIR / f"tile_{name}.png").data
    meta[v] = i
  return tiles, meta


def build_atlas(rom=None, quota=6):
  """Learn the atlas from the original ROM running in MAME. Returns the info dict."""
  rom = Path(rom) if rom else base_rom()
  capture(rom, [(0, 0, 0)], "atlas-ram", retry=False)          # one short run: the game's own RAM map (new-game roll included)
  tiles = read_ram_map("atlas-ram")
  points = pick_atlas_points(tiles, quota)
  results = capture(rom, points, "atlas")
  good = sum(r["ok"] for r in results)
  seen, reps = learn_atlas(results, tiles)
  info = save_atlas(seen, reps, {"rom": str(rom), "points": len(points), "good": good})
  unstable = sorted(k for k, i in info.items() if not i["stable"])
  print(f"atlas: {len(points)} shots ({good} good), {len(info)} tile values, unstable (variants differ): {' '.join(unstable) or 'none'}")
  print(f"       {ATLAS_DIR}/atlas.json, tile_NN.png, sheet.png")
  return info


# ---- rendering
def false_colour(v):
  """Flat colour for a tile value (water blue, grass green, the rest hashed)."""
  if v == OFF:
    return (0, 0, 0)
  if v == 0x20:
    return (40, 90, 200)
  if v == 0x00:
    return (90, 180, 70)
  r, g, b = colorsys.hsv_to_rgb((v * 0.618033) % 1, 0.55, 0.9)
  return (int(r * 255), int(g * 255), int(b * 255))


def mean_colour(img):
  """Average RGB of a 48x40 atlas tile."""
  n = len(img) // 3
  return tuple(sum(img[c::3]) // n for c in range(3))


def render_view(tiles, k, hx, hy, atlas):
  """The 240x192 map window for hero (hx, hy): cells from the atlas (false colour for values the atlas lacks), hero cell as is."""
  w, h = WIN[2] - WIN[0], WIN[3] - WIN[1]
  buf = bytearray(w * h * 3)
  for r in ROW_RANGE:
    for c in range(COLS):
      v = tile_at(tiles, k, *cell_tile(hx, hy, c, r))
      x0, y0, x1, y1, lo, hi = cell_rect(c, r)
      if v in atlas:
        rows = [atlas[v][j * TW * 3:(j + 1) * TW * 3] for j in range(lo, hi)]
      else:
        rows = [bytes(false_colour(v)) * TW] * (hi - lo)
      for j, row in enumerate(rows):
        s = ((y0 + j - WIN[1]) * w + (x0 - WIN[0])) * 3
        buf[s:s + TW * 3] = row
  return w, h, bytes(buf)


def render_sheet(tiles, k, px, colours):
  """Whole map, `px` x `px` per tile, row 63 at the top; colours = {value: (r, g, b)}."""
  rows = []
  for y in reversed(range(64)):
    line = b"".join(bytes(colours.get(tiles[k][y * 64 + x]) or false_colour(tiles[k][y * 64 + x])) * px for x in range(64))
    rows += [line] * px
  return 64 * px, 64 * px, b"".join(rows)


def render_full(tiles, k, atlas):
  """Whole map with atlas tile images (3072x2560); values without an atlas tile in false colour."""
  out = []
  for y in reversed(range(64)):
    cells = [atlas.get(tiles[k][y * 64 + x]) or bytes(false_colour(tiles[k][y * 64 + x])) * (TW * TH) for x in range(64)]
    for j in range(TH):
      out.append(b"".join(c[j * TW * 3:(j + 1) * TW * 3] for c in cells))
  return 64 * TW, 64 * TH, b"".join(out)


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  ap.add_argument("maps", nargs="?", help="orig | DIR | ROM image | FILE.bin")
  ap.add_argument("--build-atlas", action="store_true")
  ap.add_argument("--rom", help="ROM to learn the atlas from (default: original + base patches)")
  ap.add_argument("--continent", "-c", type=int, default=0)
  ap.add_argument("--slot", type=int, default=0, help="map pool slot of a ROM image (0 = 0x1AA8E, 1 = 0x80000)")
  ap.add_argument("--mode", choices=("atlas", "sheet", "false", "full"), default="atlas")
  ap.add_argument("--view", nargs=2, type=int, metavar=("X", "Y"), default=(32, 32), help="hero tile for --mode atlas")
  ap.add_argument("--px", type=int, default=6, help="pixels per tile for sheet/false")
  ap.add_argument("--out")
  a = ap.parse_args(argv)
  if a.build_atlas:
    build_atlas(a.rom)
    return 0
  if not a.maps:
    ap.error("MAPS or --build-atlas required")
  tiles = game_tiles(load_maps(a.maps, a.slot))
  k = a.continent
  if a.mode == "false":
    w, h, data = render_sheet(tiles, k, a.px, {})
  else:
    atlas, meta = load_atlas()
    if a.mode == "atlas":
      w, h, data = render_view(tiles, k, a.view[0], a.view[1], atlas)
    elif a.mode == "full":
      w, h, data = render_full(tiles, k, atlas)
    else:
      w, h, data = render_sheet(tiles, k, a.px, {v: mean_colour(t) for v, t in atlas.items()})
  name = Path(a.maps).stem if a.maps != "orig" else "orig"
  out = Path(a.out) if a.out else RENDER_DIR / f"{name}-c{k}-{a.mode}.png"
  write_png(out, w, h, data)
  print(f"{out} {w}x{h}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
