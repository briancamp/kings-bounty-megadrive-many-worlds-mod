# P3: Forestria generator (kb/genforestria.py)

Theme on `kb/gencommon.py` (continent 1, `BASE = WOODS`): a forest. Woods are the largest class; mountain ridges and strips, lakes and
rivers (with a ford), a few glades and meadows, one- or two-wide grass corridors, sea around the island. Sites keep the original coordinates
and counts (6 castles, 6 towns, 21 signs, 27 army spots, 66 chests); arrival (1,37) is water on the west edge touching land.

**Style vector** (`Style.draw(seed)`, from `random.Random(seed*7919+1)`, shared by all attempts): forest density (dense/patchy/sparse:
woods share of free land 0.78..1.0 by a noise quantile, clearing noise scale 6..24), extra glades, meadow share 0..0.08, 0..3 rivers with
orientation (h/v/diagonals/inward) and width 2-3, 0..3 ponds, one big lake or inner sea in 40% of the seeds (radius 6..11), mountains
as contour ridges of a smooth noise (`ridge` 6..32% of the free land, noise scale 14..36, so ranges wind and vary in width) plus 0..2
straight-ish strips with gaps, coast kind (round/blobby/long_x/long_y/squarish), road style, corridor width 1 or 2.

**Why it was grass before.** Every site had a 3x3 clearing (about 860 grass cells), and the shape repair turned every woods or mountain
sliver between clearings into grass (another ~400 cells): grass was 45% and woods 28%. Now `clearings()` is overridden: towns, castles and
landings keep 3x3, army spots a plus, signs and chests only the one neighbour nearest to the other clearings (a local RNG keeps the result
equal at every call); `heal()` merges a bad-shape cell into the commonest other land class around it (woods/mountains) instead of always
grass; mountains may touch clearings (only the clearing cells themselves are protected); roads join only the castles and towns (the
core's `join()` reaches the other clearings with the fewest cuts); grass in the noise is 3-22% of the free land.

**Docks.** A bay that does not reach the sea gets a core inlet (`carve_inlets` for that dock alone) or, when sites crowd the way (the
(34,22) town) or by 30% chance, a lake at the bay's far end: ellipse minus sites, opened with a 3x3 square so the shape always has art,
added to `self.keepw`. Land slivers between a bay and the map edge become water. Rivers/ponds/the big lake are only placed when all sites stay
connected over non-water cells (`try_water`).

**Corridors.** `carve` is overridden to make 2-wide corridors through woods in some styles (1-wide in most); `step_cost` penalises stepping on
chests, signs and army spots so that no road plugs a chest: all 12 towns/castles have a quiet foot route (tour.plan skips none) on seeds 1..100.

**Measured, seeds 1..100, sites masked (mean of the per-seed shares):** water 25.4%, grass 29.0%, mountains 9.8% (1%..21% per seed), woods
35.7% (largest class in 75/100 seeds, 50 seeds >= 35%), desert 0; first attempt passes 93/100 (the other 7 pass on attempt 2); mean
pairwise terrain similarity 0.568, max 0.725 (before: 0.668 / 0.801; shares were water 25.0, grass 44.7, mountains 2.4, woods 27.9).
Tours on seeds 1, 2, 3: 12/12.

Run: `python3 tools/gen_continent.py --continent forestria --seed N --single --ascii`; tests `tests/py/test_genforestria.py`.
