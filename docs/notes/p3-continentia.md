# P3: Continentia generator (kb/gencontinentia.py)

Continent 0, mixed: meadow, forests, deserts, mountains, lakes, river inlets, a sea around. Sites (12 castles, 11 towns, 22 signs,
35 army spots, 75 chests, dwelling, alcove (11,19)) keep their original coordinates. Rerun: `tools/gen_continent.py --continent
continentia --seed N [--single] [--ascii]`; tests `tests/py/test_gencontinentia.py`.

**King's valley (verbatim).** `extra_fixed()` copies the box x 5..18, y 0..10 from the original: `valley_cover()` computes what it
must hold (the 26-tile 0x00 flood from (11,5), its 8-neighbour sealing ring, the three barriers and their outlets, the King's castle,
the 2x2 decor blocks, town (12,3) with dock and landing, the arrival water (11,1) down to the edge) and `valley_box()` is its bounding
box; a test proves cover and box, R06 holds, bytes identical for seeds 1..30 (script check: 1..100). Around the box, the cells
within 2 steps (`PIN_RING`) keep the original terrain class (so the box's border tiles still match: R10/R12); a pinned cell with no
art grows its class over free neighbours (about 16 cells). The doors stay open: original walkable cells up to 4 steps beyond the box
are pinned grass (`exit_cells`), the barrier counts as walkable for the planner, and a valley the planner cannot join raises `Fail`.

**Style vector** (`Style.draw(seed)`): layout patches/bands/rings with 3..11 regions and warp; biome weights (target mix; the best of 12
layouts wins); terrain density and noise scale; 0..3 ridges; 0..5 lakes; 0..3 river inlets (2 wide, never cutting land holding
sites); 0..4 sea bites; coast shape; road style. `top_up` guarantees every terrain >= 9% before repair.
Differences from the core: clearings (3x3 grass) only around castles and towns (single markers are one-cell holes; `join()` cuts a
lane to them), which keeps the terrain share near the original's; dock bays are axis-parallel and cut short at sites; docks whose
bay cannot reach the sea stay inland ponds; roads avoid stepping on event tiles (the tour bot's quiet routes); a walled-in islet
(the original's boat-only sign/chest at (3,3),(3,4)) is left to the boat.

**Measured, seeds 1..100:** all pass the checker (R10 strict, R12) on attempt 0; 100 distinct maps; valley box identical in 100.
Land shares (grass/forest/desert/mountain): mean 0.52/0.15/0.12/0.20; grass > 0.6 in 5 seeds (max 0.62); sea 25..35% of the map.
Tour (`tools/tour.py --maps build/gen/continentia-sN --continent 0`), seeds 1..3: 23/23 targets reached on foot, 0 skipped
(the original: 5 reached, 18 skipped).
Caveat: terrain is blobby and dense with sites; deserts are small (min 2%) in a few seeds.
