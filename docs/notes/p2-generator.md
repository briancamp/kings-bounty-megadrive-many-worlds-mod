# P2 track A: the Saharia generator (crude, deterministic)

`kb/gensaharia.py` (`python -m kb.gensaharia` or `tools/gen_continent.py`): `--seed N [--out DIR] [--ascii]`.
Output `DIR/{continentia,forestria,archipelia,saharia}.bin`; the first three are read from the original ROM at run time.
Default DIR `build/gen/saharia-sN`; the default seed (`DEFAULT_SEED`) also fills `build/gen/saharia`.

**Sites stay put.** Markers (bit 7), castle bodies and approach tiles are read from the original Saharia and the game's
coordinate tables; only terrain is new. Around each site a clearing of grass (3x3, chests a plus shape); castles get a
ring. Docks get a 3-wide bay running away from the town to the open sea, the arrival tile a 3x3 water block.

**Terrain.** A terrain-class grid (W sea, G grass, D desert, M mountains, F woods) from seeded value noise:
super-ellipse island plus noise; desert everywhere; a 6x6-cell ridge maze (2-wide mountain walls, random spanning tree,
walls that hold sites are opened first); noise ridges; woods; up to three oases (pond, grass ring, woods ring);
grass roads (Prim over castles, towns, signs; cheapest path with noise jitter).

**Repair loop.** Desert within one step of water becomes grass; terrain cells whose shape has no art
(`kb.mapcheck.edge_wanted == -1`: 1x1, 1-wide, peninsula) become grass, until none is left; every walk component
holding grass or a site is joined to the main one by a carved grass corridor (cheapest path through mountains/woods).
Final tiles (edge and corner variants) are `edge_wanted` of the class grid, so R10 has no mismatch.

**Determinism.** Attempt `a` of seed `s` uses `random.Random(s * 1000 + a)`; each attempt is checked with the real
checker (R10 edge mismatches count as errors on Saharia whether or not the originals have the same one). The first
passing attempt wins. Seeds 1-40 all pass at attempt 0.

**ROM.** `python3 build.py --size 4M gen-slot1 --out build/gen-slot1.md` (`kb/patches.py` `gen-slot1`): the selector
of `selector-slot1` with slot 1 = the four files of `$KB_GEN_DIR` (default `build/gen/saharia/`, each 4096 bytes).

Tests: `python3 -m unittest discover -s tests/py -p test_gensaharia.py` (about 2 s).
Known limits: coasts are blobby but the corners hold the town sites, so the island is nearly rectangular; the maze is
broken wherever sites sit in its walls; no sign/monster balance work (the game's shuffle does that).
