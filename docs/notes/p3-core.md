# P3 stage 1: shared generator core and Saharia variety

`kb/gencommon.py` holds everything continent-independent (its module docstring is the extension API: subclass `Plan`,
override `land()`/`paint()`, hooks `extra_fixed()` (verbatim tiles such as Continentia's valley box), `roads()`/`road_nodes()`,
`needs_reach()`, `JOIN`, `register(cls)`; entry points `generate(rom, continent, seed)`, `generate_map`, `Sites(rom, k)`,
`THEMES`, `load_themes()`, `main`). `kb/gensaharia.py` is the Saharia theme only. The refactor alone reproduced the old bytes
(seed 7 digest e5deed6084b1); the variety knobs then intentionally changed them.

**Core helpers added for the other themes.** `island_mask` (super-ellipse land from a noise field), `shape_land(land, base, single,
smooth)` (sites + rings land, clearings, majority smoothing, docks/bays water, optional single landmass),
`carve_inlets(land)` (3-wide channels from inland dock bays to the sea, 2 cells clear of every site; raises `Fail` when the
site density leaves no way, e.g. Forestria's (34,22): such themes draw their own lakes and add them to `self.keepw`),
`stamp_sites()`, road knobs `jitter_amp` / `road_desert` / `road_loops`. `JOIN = False` (islands: boats join, R09 decides) and
`shape_land(single=False)` keep several landmasses. The attempt loop (`Random(seed*1000+attempt)`) accepts a map only when the full checker
passes the 4-map set and R10 is clean on the new continent.

**Saharia styles.** `Style.draw(seed)` (from `random.Random(seed)`, shared by all attempts of a seed): maze size (30% none; 3..7
cells per axis, pitch 5..8, wall density, ring gaps, offset), 0..4 noise mountain ranges (orientation h/v/diagonals/any/ring,
width, gaps), steppe grass, woods amount (0..0.9), 0..5 oases of 0.8..1.4 size, 0..2 inland lakes, coast (super-ellipse power 2.4..6,
noise weight/scale/octaves, offset, aspect, smoothing) and road style (natural/direct/winding/loops/passes = roads only through
mountains and woods/sparse). Measured on seeds 1..100: all pass on attempt 0 (pass rate 100%); desert share 0.08..0.43 (mean
0.26, the rest of the land is mostly the sites' grass clearings), mountains 0.01..0.21, woods 0..0.18, sea 0.17..0.46.
**DEFAULT_SEED 7 output changed** (digest 90e228ea8005); `build/gen/saharia` and `build/gen-slot1.md` were rebuilt.

CLI: `tools/gen_continent.py --continent NAME --seed N [--out DIR] [--ascii] [--single]`; unknown names give exit 2 and the list of
registered themes. Tests: `tests/py/test_gencommon.py`, `tests/py/test_gensaharia.py`.
