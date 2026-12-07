#!/usr/bin/env python3
"""In-game screenshot comparison: does the ROM draw the maps we think it holds?

  tools/shot_compare.py ROM --maps SRC --continent C [--points N] [--seed S] [--slot N] [--name NAME]

ROM = the ROM under test (as shipped, e.g. build/gen-slot1.md); SRC = the maps the renderer should draw: `orig` (the original ROM's
maps), a folder with continentia.bin/forestria.bin/archipelia.bin/saharia.bin, or a ROM image (--slot 1 = its pool slot 1).
The ROM runs headless in MAME (tools/mame-headless.sh). For each point of a deterministic set (the 4 corners; any --at X,Y; every castle
approach tile, town landing and dock of continent C from the original site tables; then seeded random positions up to N, default 48)
the harness does `teleport X Y C`, opens and closes the puzzle screen (that makes the game redraw the whole map around the hero),
waits on RAM (overworld flag $FFE472, hero position and sub-tile phase) and takes a screenshot (tools/render_map.py does the
capture). Every cell of the 5x6 window is compared with the atlas tile (build/atlas/, learned from the original game; built
automatically when missing) of the tile value the maps hold there.

Comparison rules (docs/notes/p2-renderer.md):
  - the expected tile is the map's value with bit 7 cleared, the three King's-valley barriers 0x11 (Play), and a 0x0B spot taken
    from the game's own RAM map (the new-game roll turns a 0x0B into a chest, dwelling, army, ... at random);
  - the hero sprite is masked (cell above the hero from y 102, the hero's cell down to y 138);
  - the palette-cycled coast outline colours compare equal (render_map.CYCLE);
  - cells of values the atlas has never seen are counted as `unknown` and skipped (--strict makes them failures);
  - points where the game did not confirm the position (not ok after one retry) are skipped and listed.
Output: at most ~12 lines; details in build/p2shot/NAME/ (report.json, mismatch-NN.png: screenshot beside the expected render).
Exit status 0 = no mismatch, 1 = mismatch (or too few points), 2 = setup problem.
"""

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import render_map as R  # noqa: E402
from kb.mapcheck import Tables  # noqa: E402
from kb.rom import Rom  # noqa: E402


# ---- the point set
def site_points(k, tables):
  """Hero positions next to the sites of continent k (never on them: an event would start): castle approach tile below the gate,
  town landing (Town Gate), dock. Each as (x, y, label)."""
  pts = []
  for i, (c, x, y) in enumerate(tables.castles):
    if c == k:
      pts.append((x, y - 1, f"castle{i}"))
  for i in range(26):
    if tables.towns[i][0] == k:
      pts.append((*tables.town_gates[i], f"town{i}"))
      pts.append((*tables.docks[i], f"dock{i}"))
  return pts


def pick_points(k, n, seed, tables, extra=()):
  """Deterministic [(x, y, k)]: corners, sites, then seeded random positions up to n in total (labels kept in a side dict)."""
  labelled = [(0, 0, "corner"), (63, 0, "corner"), (0, 63, "corner"), (63, 63, "corner")] + site_points(k, tables) \
    + [(x, y, "at") for x, y in extra]
  rng, seen, pts, labels = random.Random(seed), set(), [], {}
  for x, y, lab in labelled:
    if 0 <= x < 64 and 0 <= y < 64 and (x, y) not in seen:
      seen.add((x, y))
      pts.append((x, y, k))
      labels[len(pts) - 1] = lab
  while len(pts) < n:
    x, y = rng.randrange(64), rng.randrange(64)
    if (x, y) not in seen:
      seen.add((x, y))
      pts.append((x, y, k))
      labels[len(pts) - 1] = "random"
  return pts, labels


# ---- comparing
def compare_rows(c, r):
  """(lo, hi) rows of cell (c, r) that are visible and not under the hero sprite, or None."""
  x0, y0, x1, y1, lo, hi = R.cell_rect(c, r)
  if (c, r) == (2, 1):
    hi = min(hi, R.HERO_RECT[1] - y0)
  elif (c, r) == (2, 2):
    lo = max(lo, R.HERO_RECT[3] - y0)
  return (lo, hi) if hi > lo else None


def cell_bytes(img, c, r, lo, hi):
  """Canonical screenshot pixels of cell rows lo..hi."""
  x0 = R.CELL_X0 + c * R.TW
  y0 = R.CELL_Y0 + r * R.TH
  return R.canon(img.crop(x0, y0 + lo, x0 + R.TW, y0 + hi))


def best_match(got, lo, hi, canon_atlas):
  """(value, differing pixels) of the atlas tile closest to the observed rows."""
  best = None
  for v, t in sorted(canon_atlas.items(), key=lambda kv: (kv[0] == R.OFF, kv[0])):   # ties: a real tile before off-map
    d = R.diff_px(got, R.atlas_rows(t, lo, hi))
    if best is None or d < best[1]:
      best = (v, d)
  return best


def compare_shot(img, point, tiles, canon_atlas):
  """Compare one screenshot with the expected tiles. Returns (compared, unknown, mismatches [dict])."""
  x, y, k = point["x"], point["y"], point["k"]
  compared = unknown = 0
  bad = []
  for r in R.ROW_RANGE:
    for c in range(R.COLS):
      rows = compare_rows(c, r)
      if rows is None:
        continue
      tx, ty = R.cell_tile(x, y, c, r)
      v = R.tile_at(tiles, k, tx, ty)
      if v not in canon_atlas:
        unknown += 1
        continue
      lo, hi = rows
      got = cell_bytes(img, c, r, lo, hi)
      compared += 1
      want = R.atlas_rows(canon_atlas[v], lo, hi)
      if got != want:
        best = best_match(got, lo, hi, canon_atlas)
        bad.append({"cell": [c, r], "tile_xy": [tx, ty], "expected": v, "diff_px": R.diff_px(got, want),
                    "best": best[0], "best_diff_px": best[1]})
  return compared, unknown, bad


def hexv(v):
  return "off-map" if v == R.OFF else f"0x{v:02X}"


def side_by_side(png, point, tiles, atlas, out):
  """build/p2shot/NAME/mismatch-NN.png: the screenshot's map window beside the renderer's view of the same position."""
  img = R.read_png(png)
  w, h = R.WIN[2] - R.WIN[0], R.WIN[3] - R.WIN[1]
  shot = img.crop(R.WIN[0], R.WIN[1], R.WIN[2], R.WIN[3])
  _, _, want = R.render_view(tiles, point["k"], point["x"], point["y"], atlas)
  rows = [shot[j * w * 3:(j + 1) * w * 3] + b"\x00\x00\x00" * 4 + want[j * w * 3:(j + 1) * w * 3] for j in range(h)]
  R.write_png(out, 2 * w + 4, h, b"".join(rows))


def run(a):
  """Capture and compare; returns (exit status, summary lines, report dict)."""
  rom_data = bytes(Rom.load().data)
  tables = Tables(rom_data)
  expect = R.game_tiles(R.load_maps(a.maps, a.slot))
  if not (R.ATLAS_DIR / "atlas.json").exists():
    R.build_atlas()
  atlas, meta = R.load_atlas()
  canon_atlas = {v: R.canon(t) for v, t in atlas.items()}
  points, labels = pick_points(a.continent, a.points, a.seed, tables, getattr(a, 'at', None) or ())
  name = a.name or f"cmp-{Path(a.rom).stem}-c{a.continent}-s{a.seed}"
  results = R.capture(a.rom, points, name)
  tiles = R.resolve(expect, R.read_ram_map(name))
  out = R.WORK / name
  report, worst, compared, unknown, skipped, nmis, bad_points = [], None, 0, 0, [], 0, 0
  for p in results:
    p["label"] = labels[p["i"]]
    if not p["ok"]:
      skipped.append(p)
      continue
    img = R.read_png(p["png"])
    c, u, bad = compare_shot(img, p, tiles, canon_atlas)
    compared, unknown, nmis = compared + c, unknown + u, nmis + len(bad)
    if bad:
      bad_points += 1
      side_by_side(p["png"], p, tiles, atlas, out / f"mismatch-{p['i']:04d}.png")
      top = max(bad, key=lambda b: (b["diff_px"], -b["cell"][0], -b["cell"][1]))
      if worst is None or top["diff_px"] > worst[1]["diff_px"]:
        worst = (p, top)
    report.append({"i": p["i"], "x": p["x"], "y": p["y"], "k": p["k"], "label": p["label"], "cells": c, "unknown": u, "mismatches": bad})
  (out / "report.json").write_text(json.dumps({"rom": str(a.rom), "maps": str(a.maps), "continent": a.continent, "seed": a.seed,
                                               "points": report, "skipped": [{k: v for k, v in s.items() if k != "png"} for s in skipped]},
                                              indent=1))
  good = len(results) - len(skipped)
  lines = [f"shot_compare {Path(a.rom).name} maps={a.maps}{' slot ' + str(a.slot) if a.slot else ''} continent {a.continent} seed {a.seed}",
           f"  points {len(results)}: {good} compared, {len(skipped)} skipped"
           + "".join(f"\n    skipped ({s['x']},{s['y']}) {s['label']}: {s['why']}" for s in skipped[:3]),
           f"  cells compared {compared}, unknown (no atlas tile) {unknown}, mismatches {nmis} in {bad_points} points"]
  if worst:
    p, b = worst
    lines.append(f"  worst: point ({p['x']},{p['y']}) {p['label']} cell {tuple(b['cell'])} = tile ({b['tile_xy'][0]},{b['tile_xy'][1]}): "
                 f"expected {hexv(b['expected'])}, best-matching atlas tile {hexv(b['best'])} (differs in {b['diff_px']} / {b['best_diff_px']} px)")
    first = sorted(report, key=lambda r: r["i"])
    lines.append("  mismatching points: " + " ".join(f"({r['x']},{r['y']})" for r in first if r["mismatches"])[:200])
  status = 0 if nmis == 0 and good >= max(1, len(results) // 2) and not (a.strict and unknown) else 1
  lines.append(f"  {'MATCH' if status == 0 else 'MISMATCH'}  details {out}/report.json")
  return status, lines, report


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  ap.add_argument("rom", help="ROM under test (shipped, not rebuilt)")
  ap.add_argument("--maps", required=True, help="orig | DIR | ROM image: the maps the renderer draws")
  ap.add_argument("--continent", "-c", type=int, required=True)
  ap.add_argument("--points", type=int, default=48)
  ap.add_argument("--seed", type=int, default=1)
  ap.add_argument("--at", action="append", default=[], type=lambda t: tuple(int(v) for v in t.split(",")), metavar="X,Y",
                  help="extra hero position (repeatable)")
  ap.add_argument("--slot", type=int, default=0, help="pool slot when --maps is a ROM image")
  ap.add_argument("--name", help="build/p2shot/NAME (default cmp-ROM-cC-sSEED)")
  ap.add_argument("--strict", action="store_true", help="cells of unseen tile values count as failures")
  a = ap.parse_args(argv)
  if not Path(a.rom).exists():
    print(f"no such ROM: {a.rom}")
    return 2
  status, lines, _ = run(a)
  print("\n".join(lines))
  return status


if __name__ == "__main__":
  sys.exit(main())
