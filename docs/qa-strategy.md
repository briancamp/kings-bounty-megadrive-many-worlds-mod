# QA strategy

**Aim:** a player should never be the one to find a broken map. Problems have to be caught by automated checks
before a release.

**Principles**

1. **The real game is the authority.** Our rules (what's walkable, what each tile does) are measured from the
   game running in an emulator, not assumed from DOS documentation.
2. **Every check is calibrated.** It must pass on the four original maps, and it must fail on maps broken on
   purpose. A check never seen failing is not trusted.
3. **Two independent ways to know a map is completable:** a static checker that predicts it, and the game itself
   confirming it in MAME. Any disagreement is a bug in one of them.
4. **Reproducible failures.** Every failure records the map IDs, inputs and screenshots, so it can be replayed
   exactly. MAME with scripted input is deterministic.
5. **A bug found in play becomes an automated check** before it is fixed.

## Layer 0: measure the engine (once, before generating maps)

- **Who reads the maps and tables:** log every code address that reads the map ROM, the coordinate-table block,
  and the RAM map buffer during long scripted sessions on all four continents (travel, battles, menus, spells,
  monster movement). That lists every consumer of map data, and exposes any other per-continent data in ROM:
  monster spawn or route tables, minimap/orb data, the puzzle picture.
- **Passability table:** in a test build, put each tile value next to the hero and try to move onto it on foot,
  by boat and flying; also watch where wandering monsters can go. This gives the true walk/sail/fly rules per tile.
- **Safe start:** find out what the three barrier tiles (0x80) become on the Genesis (in RAM they turn into 0x11)
  and how the game keeps wandering monsters out of the King's castle valley.
- **Event table:** step on each marker type and record what happens (town screen, siege prompt, chest, sign...).
- Results go to `docs/engine.md` and a machine-readable `rules.json` that the checker uses.

## Layer 1: static checker (Python, every map, milliseconds)

- **Tiles:** only values the original maps use; every edge and corner tile recomputed from the terrain around
  it must match; 2x2 rule; no desert touching sea; no stray marker tiles.
- **Contract with the game:** marker counts per continent within the game's limits; castles have the full 3x2
  footprint at their table coordinates; towns, docks, Town Gate and Castle Gate landings and continent arrival
  points are valid tiles; the King's castle valley is unchanged, with its barriers, and has no monster spot inside.
- **Completable (stricter than needed):** using the measured passability, everything must be reachable on foot
  from the start or arrival point, or by a boat rented at a reachable dock: every castle gate, town and reward
  spot, and every plain-grass tile (the sceptre can be buried on any of them). The game allows Bridge and flying
  routes; not relying on them is cheap insurance.
- **Calibration:** the 4 original maps pass. A library of broken maps each fails with the right error: walled-in
  castle, island town with no dock, unreachable grass pocket, 1x1 forest, desert touching sea, too many monsters,
  and so on.

## Layer 2: look at every map

- Render each map with the game's real tile graphics. The tile atlas is captured from MAME, or decoded from ROM.
- Contact sheets per continent (`tools/contact_sheet.py`), reviewed as images before a pick is accepted.

## Layer 3: in-game tour of every map (MAME, automated)

- A test ROM holds the candidate maps. Test-only helpers are RAM writes from the Lua harness, never shipped
  code: unlimited days, a large army, all continents unlocked.
- A tour bot drives the hero with real joypad input along paths from the checker. It walks to every castle gate
  and town and checks the right screen opens: the siege prompt for the right castle, the right town's name. It
  rents a boat at a dock, sails and lands. It visits reward spots and every grass region, sails to each continent
  to test its arrival point, and casts Town Gate and Castle Gate.
- Any stuck hero, hang (frozen screen, CPU in a loop), crash, or disagreement with the checker fails the map.
  The failure keeps its screenshot, input log and RAM dump.
- Hundreds of maps at roughly 25x real time, run in parallel (`tools/pool.py tour`).

## Layer 4: completion and endurance runs (per milestone)

- **Completion runs:** several random four-map combinations, including the hardest maps (longest routes, most
  isolated sites), played to the win screen: contracts, sieges, all 17 villains, all 8 artifacts, all 25 puzzle
  pieces, digging up the sceptre. Battles are scripted if feasible; otherwise they're resolved through RAM, and
  that shortcut is logged.
- **Endurance runs:** a random-walk bot with wandering monsters active and no helper cheats, overnight, across
  many combinations, looking for crashes, hangs and stuck states that the helpers could hide. They also check
  that no wandering monster ever enters the King's castle valley.
- **Save states:** save mid-game and reload, in a fresh emulator process (fresh game, start a battle, then load).
  The chosen maps and all progress must survive.

## Layer 5: a second emulator (release candidates)

- Boot and a short tour in a second accuracy-focused emulator besides MAME, run headless, so nothing relies on
  one emulator's behaviour. Also check the header (ROM size, no SRAM) and the ROM file size.

## Bug reports

- The game shows a **world code** (the four map indexes and the world seed) in its menu, so a report is the code
  plus the X/Y position from the continent map. That is enough to rebuild the exact world in MAME.
- Each release comes with notes ([CHANGELOG.md](../CHANGELOG.md)): what changed, and anything still known to be imperfect.

## Phases and gates

The work was done in phases; each ends with a gate, `tools/gate.sh PHASE [--quick]`, which prints one PASS/FAIL line
per check (the checks are listed in the docstring of `tools/gate_PHASE.py`). The names stay in the code and docs.
P3 checks the pool run that produced the picks (`build/pool/`, from `tools/pool.py`); in a fresh clone it checks the
committed pick lists (`picks/NAME.json`) instead and skips the checks that need the pool run's own records.

| Phase | Work | Gate |
|---|---|---|
| P0 Engine survey | Who reads the maps, passability, events, barrier tiles, RNG, free ROM and RAM, save states: [engine.md](engine.md), `rules.json` | (survey; its probes are not kept) |
| P0.5 | A 4 MB test ROM with its maps at the top of the ROM: proves emulators map the full 4 MB | (one-off) |
| P0.6 Selector spike | Smallest 68000 hook at the new-game map copy (0x275A): pool slot 0 or 1 chosen by a RAM byte; golden equivalence | `P0.6` |
| P1 Minimum tooling | Static checker with its calibration suite; tour bot (must fail on a walled-in town) | `P1` |
| P2 First generated continent | Saharia generator, renderer and in-game screenshot comparison, ClownMDEmu boot | `P2` |
| P3 Generators and pools | Generators for all four continents; pools; picks for variety; completion runner; [p3-report.md](p3-report.md) | `P3` |
| P4a Map selection | 4 MB pool, per-continent pick at new game (`asm/select4.s`) | `P4a` |
| P4b Front end | World code instead of the password; start choice (Random/Classic map) and dragon code; intro screens | `P4b` |
| P5 Release | Release build and patches, repository scan, ClownMDEmu, endurance, completion on random worlds | `P5` |

M1 is the first milestone (P4a, P4b and P5 with 100 picks per continent); iteration 2 the second (20 designed picks
per continent, the start choice, the dragon code). The release ROM and its patches keep the file names `m1.*`.
