# P2 renderer and screenshot comparison (track B)

Tools: `tools/render_map.py` (atlas learning, renderer), `tools/shot_compare.py` (in-game comparison), tests `tests/py/test_shots.py`.
Everything ROM-derived (atlas, screenshots) is written to `build/` only.

## Commands

```bash
python3 tools/render_map.py --build-atlas                      # ~20 s -> build/atlas/ (atlas.json, tile_NN.png, sheet.png)
python3 tools/render_map.py build/gen/saharia -c 3 --mode sheet --px 8   # contact sheet -> build/render/
python3 tools/render_map.py orig -c 3 --mode full              # whole map with game tiles (3072x2560); modes: atlas|sheet|false|full
python3 tools/shot_compare.py build/gen-slot1.md --maps build/gen/saharia --continent 3 [--points 60] [--seed 1] [--at X,Y]
python3 tests/py/run.py test_shots -v                          # calibration, ~100 s
```

## Screen geometry (measured, 320x224 snapshots)

- Map window x 8..247, y 24..215 (240x192). Tile = 48x40 px. The map redraws around the hero; hero sprite 38x32 at x 110..147, y 104..135.
- Cell grid: cell (c, r) top-left = (8 + 48c, 32 + 40r); r = -1 (8 px visible at the top) .. 4 (24 px visible at the bottom); the hero's tile is
  cell (2, 2). Cell (c, r) shows tile (hx + c - 2, hy + 2 - r) (y grows upward). Off-map cells are drawn like plain water.
- Hero sub-tile phase after the redraw is $FFE804 = 3, $FFE806 = 2 (tile centre); the scroll is by the hero's phase, the grid above is for that phase.

## How to teleport for a screenshot (for the tour bot and the generators)

`teleport X Y C` only moves the hero in RAM: the screen is NOT redrawn (it keeps showing the old area and scrolls only by streaming
new rows). A full redraw happens when a full-screen screen is closed: `menu 6` (puzzle), wait until $FFE472 = 0, `settle`
(closes it), wait until $FFE472 = 1, wait 20 frames. Setting the continent byte $FFE7FA together with the position is enough: the
game then draws that continent's RAM map (no boat or arrival needed). Days left are re-poked (7000) before every point; wandering armies
are emptied (`fill8 FFF14E 160 7F`). A few positions (e.g. Continentia (41,24), (60,48)) never open the puzzle within 90 frames:
they are retried once in a fresh run and then reported as skipped.

## What the atlas is, and what is masked

- One 48x40 image per tile value, learned from the original ROM in MAME (66+ shots, hero positions chosen so every value of the game's
  own RAM map is seen in at least 6 fully visible cells). 77 values (0x00-0x4E that exist; 0x08, 0x09, 0x48 never occur in the
  originals; plus `off`). Every value has exactly one look.
- The new-game roll rewrites every ROM 0x0B spot (chest) into 0x0C-0x13, 0x49-0x4E or 0x11 (army) or keeps it: the atlas is keyed by the
  RAM values, and the comparison takes the expected tile of a 0x0B spot from the tested game's own RAM map (dumped after boot).
  Barriers (7,8), (17,7), (17,6) of Continentia are 0x11 (Play).
- Masked: hero sprite (cell above the hero from y 102; hero cell down to y 138), palette-cycled colours (coast outline cycles through
  (0,116,0), (87,206,206), (52,144,144), (52,172,172), (87,255,255), (0,87,87): all compare equal), cells of values the atlas never saw
  (counted as `unknown`, `--strict` fails on them), points whose position the game did not confirm in RAM.
- Not masked: army-spot, chest, sign, castle and town art are map tiles and are compared. Wandering monsters are emptied; boats and
  sea monsters are not on screen at these positions.
- Limits: a tile value outside the atlas (never in the originals) cannot be judged; a mismatch means "the ROM draws something other than
  the atlas tile for the map's value", it does not say which map is right.
