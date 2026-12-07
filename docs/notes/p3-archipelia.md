# P3: Archipelia generator (`kb/genarchipelia.py`)

Continent 2, many islands in one sea; theme on the shared core (`kb/gencommon.py`, `JOIN = False`). The theme overrides
`clearings`, `shape_land` (forced land per site, see below), `land`, `paint`, `roads`, `repair`; the core is unchanged.

**Sites and clearings.** Sites keep their original coordinates and counts. Castles keep their body and a 3x3 clearing at the foot of
the gate, towns a 3x3 clearing (R04/R05 landings stay). The other sites (rewards, signs, army spots) get, per site and per seed
weights (`Style.clear`), a full 3x3 clearing (rewards: a plus), a plus, or only the tile with one random path cell; the land forced
around a site is just its clearing, so a lone reward can sit on a 2-cell islet. The core's join/shape/reward-cut repairs
(`repair`, `join_islands`, `reward_repair`, R13) carve whatever else is needed.

**Land.** Per seed the sea share is drawn (`Style.water` 0.50..0.66 of the terrain cells; the pool lands at 51..70%). Empty islands (any
size and shape, `Style.free` of the land budget) are placed first in free water, then the site groups (single linkage,
`Style.group`, widened when the islands cannot reach the budget) grow islands around the minimum spanning tree of their sites with a
width bisected to the rest of the budget (`grown_land`), keeping `Style.gap` (2..6) cells of water to each other. Then `merge`
(only when the gap allows), `split` (at least 9 islands), channels for docks. The final land is ~10% below the plan (repairs), hence
the 1.12 factor in `land()`. The dock bays are extended to 15 cells (`approaches`); closed water that holds a bay or touches two islands
gets a channel to the sea; odd bay shapes are widened (`open_bays`).

**Terrain.** Each island (>= 8 free cells) gets a biome (grass, woods, mountain, desert, mixed) that scales the seed's amounts
`tw` / `tm` / `td`; each class takes the best-ranked cells of its own noise field (`patch` scale) with a preference for cells away
from the sites (`room`), a share `beach` of the coast stays grass, a majority filter and pocket fill make blobs, 0..4 lakes.
The shape repair still turns about a third of the painted woods/mountains to grass (thin shapes have no art).

**Measured (seeds 1..100, all pairs):** checker passes at attempt 0 for 99/100 (199/200 over seeds 1..200; all rules R01-R13).
Pairwise terrain similarity (equal classes, sites masked) mean 0.644 (max 0.815); a farthest-point pick of 100 from 200 gives mean 0.627,
max 0.763. Mean terrain shares: water 59.8%, grass 28.7%, desert 1.0%, mountains 6.1%, woods 4.4% (before: similarity 0.84 / 0.97,
grass 37%, woods 0.8%, mountains 0.7%). Islands 9..51 (median 25). Tour bot seeds 1, 5, 12: PASS (12/12); completion run seeds 1, 5: PASS.

Tests: `tests/py/test_genarchipelia.py`. Run: `python3 tools/gen_continent.py --continent archipelia --seed N --single [--ascii]`.
