# Completion runner: design, measured facts, open points

Files: `runner.lua` (closed-loop bot, one MAME autoboot script), `run.py` (build ROM, run MAME headless, judge from the
game's own RAM flags, `--repeat`), `check.py` (gate-style PASS/FAIL, default repeat 2). Per run, in `build/completion/NAME/`:
events.jsonl, progress.json (villains, artifacts, sceptre, helpers used, frames), result.json, mame.log, final.bin (RAM dump), PNGs
(gate, capture-N, artifact, rent, sailnext-K, event-T, search, end, fail/error/popup on trouble).

## Rerun
    python3 tools/completion/run.py --stage 1            #  ~5 s,   4.0k frames: contract + siege of villain 0
    python3 tools/completion/run.py --stage boat --goal 1,40,46   # probe: rent, board, sail, land at c,x,y (an artifact on Forestria)
    python3 tools/completion/run.py --stage continent    # ~20 s,  21k frames: villains 0-5 + both Continentia artifacts
    python3 tools/completion/run.py --stage full         # ~90 s,  85k frames: 17 villains, 8 artifacts, sceptre dug (Won 0x775E)
    python3 tools/completion/check.py --stage full       # same as a gate check, repeat 2 (each invocation writes build/completion/NAME-PID/, safe in parallel) (determinism: result + final RAM SHA-1)
    python3 tools/endurance.py [--rom R] [--worlds 4] [--weeks 20]   # stage "endurance" (P5): monsters active, days running, King's valley watched
Add `--repeat N` / `--name NAME` to run.py. Judging reads the final RAM dump (flags at $FFE7B4 x17, $FFE7C6 x8) and the Won hit.

## Design as built
- Planner: Dijkstra over (continent, x, y, mode foot/boat, owner). `owner` = which boat can be boarded: 1 = the boat in RAM, 2+i = a boat
  rented at town i (appears at its dock), 0 = none. Edges: foot on quiet tiles (0x00 0x01 0x08 0x09 0x2E-0x3A, 0x11 once slots are
  empty; desert costs 2); board (step onto the boat tile); sail on water 0x14-0x20 and bridges; land on a quiet tile (boat stays, owner
  becomes 0); rent (step onto a town square, +30); sail off the map edge to any other continent (+10, Sailnext menu); cross a chest or
  sign (+25, the only way into the Archipelia artifact enclosure). Goals: lists of tiles (nearest wins); a castle gate is entered only
  moving Up; `plain` goals (sceptre) stop after 12 extra frames.
- Executor: segments of equal direction/mode, the key held until `$FFE800/2` reach the segment end, +12 frames to the tile centre (+40
  on the last one when an event must start). Before the last segment the perpendicular sub-tile phase is nudged into the event window.
  Actions (rent, sail, chest) end a plan and force a replan from the real state (12 tries), failure = events.jsonl + fail.png + final.bin.
- Goal order (sweep): the cheaper (by plan cost) of the next window villain's castle and the nearest artifact; a villain needs a
  contract first: nearest town, cycle Get New Contract until `$FFE7E8` = the villain wanted; siege weapons bought at the first town.
- Forced win: debugger breakpoint at 0xF77A (first Stillgame call in Combat) with action `do b@ffe635=ff` ... `b@ffe639=ff`, enabled only
  while a siege is laid; the Victory/garrison screens are dismissed by `settle` (B, C, A, Start). Chosen over polling + combat-menu input:
  no battle input, one fixed point, outcome checked from RAM (`$FFE7B4[v]`, `$FFE858[c]`, `$FFE7E8`).
- Hits: breakpoints print `H,Name` at Town, CastleDoor, Artifact, Battle, Combat, Sailnext, Won 0x775E, Lost 0x7718, EndGame, Search,
  Chest, Sign; drained from consolelog each frame into `hit` events (needs `-debug -debugger none`; run.py passes it).

## Test helpers (each logged as a `helper` event, counted in progress.json)
- monster slots emptied (`$FFF14E` x160 = 0x7F) at start and after every continent change: no battles on the way (Layer 3 helper).
- gold = 1,000,000 (`$FFFF50`): boat rentals, spells and siege weapons never fail for money.
- (no maps-owned poke any more: the maps are earned, see "Continent maps".)
- days left poked to 7003 (`$FFFF3C`; logged once) every segment and every 20 frames: day limit ignored; 7003 is never a multiple of 5, so the end-of-week
  popup never blocks walking (poking a multiple of 5 let it through). An unexpected popup is closed (`popup` event) and walking goes on.
- forced win through RAM by breakpoint (enemy unit types set to 0xFF) at 0xF77A.
No other pokes. The sceptre is found by the game's own Search (days 7002 > search days).

## Continent maps (earned, not poked)
Sailnext (0xE028-0xE030) lists only continents whose flag `$FFE7CE[k]` is 1; a new game sets only [0] (0x1A8A). The Chest handler
(0xA678, code A6C4-A70E) writes `$FFE7CF[c] = 1` (= the map of continent c+1) when the hero stands on (`$FFF12E[c]`, `$FFF132[c]`) on
continent c: RAM tables read at run time. Original seed (chest tile 0x0B each time):
- Continentia (59,57) -> Forestria map, flag `$FFE7CF`
- Forestria (51,35) -> Archipelia map, flag `$FFE7D0`
- Archipelia (7,57) -> Saharia map, flag `$FFE7D1` (this chest is also the only way into the Archipelia artifact (8,57); the planner crosses it)
The sweep takes the next map chest whenever no villain or artifact is reachable with the maps owned; the planner only sails to owned
continents; the Sailnext line index counts owned continents only. The `continent` stage needs no map (all of it is reachable on Continentia).

## Measured facts
- Boat: rent = town menu line 1, immediate, boat at BOAT_X/Y; boat vars `$FFE818/A/C` valid only while on foot. Rent when a boat exists:
  not exercised (the planner only rents when `$FFE81C == 0xFF`, or as fallback when no plan exists).
- Sailnext: arrow starts on the current continent; arrival at CONTINENT_ENTRY_X/Y in boat mode; sailing off the edge works from any edge tile.
- Town menu cursor persists between visits; only readable from the screen (yellow arrow). Siege owned flag `$FFE7E6`.
- Event window (x phase 1-4, y phase 1-3) matters after sails/landings; see executor.
- Contract cycling: A then B until `$FFE7E8` matches (always matched on the first try here, the planner only asks
  for window villains).
- Search asks "search? No/Yes" (cursor on No).

## Open problems / next
- Rent boat when a boat already lies on another continent (branch 0xB394) is never exercised; a boat left behind is simply not used (rent again).
- Time: 90 s wall for a full game; the planner is O(states) per plan (~60 plans).

## Generated maps, `--rom`, batch (added)
- `run.py/check.py --rom PATH` runs a ready ROM (copied into the run dir; `--no-copy` reads in place; input never modified). Default = original +
  base patches. Verdicts read the game's RAM; the artifact sites expected by the `continent` stage come from the loaded map's RAM
  (`sites` event / progress.json `artifact_sites`), not from the original world.
- Everything that depends on the world is read at run time: tile classes and routes from the RAM map `$FF9C52`, castle/town/dock/entry tables from the
  ROM in use (program space), villain castles from `$FFE858`, map chests from `$FFF12E/$FFF132`, sceptre from `$FFE8A6/A8/AA`, artifacts by scanning the
  RAM map (0x12 0x13 0x49-0x4E).
- Constants that remain (the game has no table for them): the foot/boat tile classes (`QUIET`, `sail_ok`, chest/sign crossing: docs/engine.md Passability),
  menu structure (town menu: Get New Contract = line 0, Rent boat = line 1, siege weapons = last line; Sailnext arrow base y=178 pitch 8; overworld menu
  item 7 = Search, Down = Yes), UI pixel regions, boot key sequence, handler/breakpoint addresses (code, not data), RAM variable addresses, the
  helpers (gold 1,000,000, days 7003, monster slots 0x7F), `$FFE7E6` (siege owned). No coordinates are baked in.
- `batch.py ROM... [--list F] [--jobs N] [--timeout S] [--stage full] [--resume] [--tsv build/completion/batch.tsv]`: one process group per ROM, killed
  on timeout, rows flushed as they finish (rom, result, reason, frames, seconds, dir); jobs default = cores/2 (18 cores -> 9).

## Batch / run.py hardening (review round)
- Run dir = `build/completion/NAME-HASH-PID/` (hash of the ROM's absolute path); `run.py` fails if it exists, never deletes. Result status
  PASS / FAIL (the game ran, a completion check failed) / ERROR (MAME exit status, hang, Lua error, boot never reached the overworld).
- `batch.py`: absolute paths; TSV columns rom, sha1, result, reason, frames, seconds, dir; `--resume` keys on (path, sha1) and retries ERROR rows;
  an existing TSV needs `--resume` or `--force`; Ctrl-C/SIGTERM kills all live process groups (MAME included), cancels the queue, removes the killed
  runs' snapshots, exit 130.
- The `continent` verdict derives its expectations from the loaded game: villains whose castle is on Continentia (ROM castle-continent table +
  `$FFE858`, `progress.scope_villains`), artifacts from the RAM map (`progress.artifact_sites`). `--stage boat` needs `--goal c,x,y`.
- LIMIT: sites (castles, towns, docks, artifacts, sceptre, map chests) are assumed to stay at the ORIGINAL coordinates only in the sense that the
  runner reads them from the game's tables, but the generator contract is that they do not move; a map with moved sites is not a tested configuration
  (a moved castle would still be found through the tables, a moved town without its dock/table update would not).

## Endurance stage (P5)

`KB_STAGE=endurance` (driven by `tools/endurance.py`): monster slots are not emptied and the day counter is not held; the forced-win
breakpoint stays on for every battle, gold is 1,000,000, and a wandering monster killed in battle reappears 3-5 tiles from the hero
outside the valley (`KB_RESPAWN=0` turns that off). Goals are random: valley tiles, the ring around it, towns, far tiles, other continents.
A per-frame watcher (`watch` in runner.lua) flags a hostile slot (0-34) on a valley cell or barrier, a friendly army (35-39) in the valley
unless it was first seen in the valley or next to it (the water-walled reward spot (8,3)), a valley cell that is not 0x00 without a friendly
army on it, a PC outside ROM code, and a hang. The valley is the 8-connected 0x00 flood from (11,5) at the first overworld frame (cells under
friendly armies count as 0x00): 26 cells, 27 with a friendly army on (8,3). `--selftest` pokes a monster into the valley.
