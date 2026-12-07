# P3 tour bot: boat mode (tools/tour.py)

`tools/tour.py` now also visits the targets only a boat reaches. `--boats` is the default; `--no-boats` gives the old behaviour (boat targets
`SKIPPED (boat)`; its step files are byte-identical to the P2 ones, checked against `git show HEAD:tools/tour.py`). `tour.run(..., boats=False)`
keeps the old default for library callers; the CLI (and so `tools/pool.py tour`) uses boats.

## Planner (`boat_search`)
Dijkstra over (tile, on foot / in the boat, dock of the boat rented last, direction): the checker's R09 reach model as a route.
- foot: quiet tiles (as before); signs 0x10 and chests 0x0B only as a last resort (cost 20 steps; the `event` leg, see below);
- stepping on a town square of town i whose dock (BOAT_X/Y) is a water tile opens the Town screen: **rent** (3000 cost) puts the boat on dock i;
- **board** = step from land (or the town square) onto the dock tile; **sail** water 0x14-0x20 and bridges 0x08/09; **land** = step onto a
  quiet foot tile (never onto a town, gate or event tile: boats trigger no events); the boat stays there and is forgotten (a later rental drops it);
- a gate is entered from below moving Up, a town from any quiet tile, always on foot.
Targets inside the foot flood keep the old `plan_route` route; only the others go through `boat_search`. Result per target: `via` = `foot` or
`boat`, `ops`, `rents`, `events`, `sail_steps`. A target with no route is `unreachable` when even a search that may cross every foot tile of the
checker's model finds none (then the tour FAILS: "no route on foot or by boat"), else `events` (skipped, a dwelling/artifact is in the way).
Planning takes about 0.1 s.

## Game side
- **Rent** (from `tools/completion`, `docs/engine.md`): on the town square the Town screen opens; menu line 1 = "Rent boat", takes effect at once
  (no confirm), the boat vars `$FFE81C/18/1A` = continent, dock x, dock y. The cursor is remembered between visits and has no RAM cell, so the new
  harness op `townselect N` (`tests/mame/tour/ops.lua`, loaded through `KB_EXTRA`) reads the yellow arrow off the screen and presses Down until it
  is on line N, then A. `dismiss` (B) leaves the Town screen. The boat RAM is peeked after every rental and the judge fails the target
  (`RENT-FAILED`) if it is not on the continent.
- Board/sail/land are plain `walkx` runs with real joypad input; the hero coordinates are the boat's while sailing. Measured on Archipelia:
  sailing 17.5 frames per tile, the step counter drops 1.3 per tile, so the existing frame budget (40 per tile + 90) and the
  days chunking (DAYS 7004, a run is cut after 40 tiles, every run starts with a fresh poke) hold unchanged.
- **Event leg** (sign/chest in the way): the run ends on the tile with the long final key hold, `trywait8 FFE472 0`, `dismiss`. A chest is emptied
  by the first target that opens it (RAM tile 0x0B -> 0x00), so every target that crosses one pokes the tile back before it starts.
- Test helpers per boat/event target (like the gold and monster ones): travel mode `$FFE5B6` = 0 and boat continent `$FFE81C` = FF before the
  teleport, so a failed target cannot leave a boat or a boat mode behind.
- `tests/mame/harness.lua` got a 4-line additive hook: an unknown op is looked up in `_G.KB_OPS` (a function returning the steps to run next).

## Findings
- The game does **not** check the dock terrain: with the dock tile turned into grass the rental, boarding and sailing work. The only guards are the
  checker rule R05 and the planner (a grass dock plans as `unreachable`). The in-game calibration therefore uses a dock turned into a mountain
  (the boat cannot be boarded) and a dock walled in by mountains (the boat cannot leave): both FAIL with `WALK-TIMEOUT ... blocked at (14,60)`.
- Wanted sets in a result: foot targets may also cross events (`events`), so "by foot" counts every target without a sailing leg.

## Results (see the validation table in the report; reruns: `tools/tour.py --maps orig --continent K --name p3boat-X`)
Tests: `tests/py/test_tour.py` (24 tests: the 17 old ones plus `TourBoat`, about 2.5 minutes).
