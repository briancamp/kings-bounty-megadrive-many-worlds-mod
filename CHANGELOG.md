# Changelog

A patch for the Genesis / Mega Drive game *King's Bounty: The Conqueror's Quest* (USA). Each new game plays on
generated continents: the four overworld maps are picked from a pool of generated maps, and every world can be
started again from a short **world code**.

## Many Worlds Mod (2026-12-06)

The first public release. It contains everything listed under the earlier milestones below, plus the intro screens.

### Applying the patch

You need your own, legally obtained copy of the original ROM. The patch only works on this exact file:

| | |
|---|---|
| Original ROM | *King's Bounty - The Conqueror's Quest (USA)*, raw binary (`.md`/`.bin`, not interleaved `.smd`), 524,288 bytes |
| Original SHA-1 | `32f90806f44a0bd1d65d84ceeb644681b9cee967` |
| Patched ROM | 4,194,304 bytes (4 MB), SHA-1 `e6eae1a404fefedcbc72a21923ab0e012a1c1ec0` |
| Patches | `m1.bps` (recommended: it checks the source and result CRCs) and `m1.ips`, with `SHA1SUMS` |

1. Check the original's SHA-1 (`shasum -a 1 FILE` on macOS, `sha1sum FILE` on Linux). If it differs, the patch
   produces a broken ROM (BPS refuses to apply).
2. Apply `m1.bps` with [Floating IPS (Flips)](https://github.com/Alcaro/Flips) or the web-based
   [ROM Patcher JS](https://www.marcrobledo.com/RomPatcher.js/). Use `m1.ips` only if your tool has no BPS support;
   IPS cannot check the source file.
3. Check the patched ROM's SHA-1 against `SHA1SUMS`.
4. Give the patched file a name of its own, so your emulator does not mix it up with the original game (artwork,
   save states).

Neither patch carries a run of 64 bytes or more that also occurs in the original ROM (`tools/release.py` checks
this on every build), so both formats are shipped. The BPS patch copies original data that the mod moves from the
source file (SourceCopy), so none of its literal data occurs in the original; the IPS format cannot do that and
carries runs of up to 46 bytes (map rows that happen to match the original). The title picture is not in either
patch: the game decompresses its own title as before, and the mod's code adds the subtitle tiles and moves the
scepter at run time (a unit test checks that the intro code and tables share no 32-byte run with the original ROM
or with the pictures it decodes).

To build the ROM and both patches yourself from the repository and your own ROM (needs Python 3 and GNU binutils for
m68k-elf, e.g. `brew install m68k-elf-binutils`): `python3 tools/release.py --rom PATH` (or put the ROM in `roms/`,
or set `KB_ROM`). The files go to `build/release/`; `m1.bin` must have the SHA-1 above.

### What changed: intro screens

- **Title:** "Many Worlds Mod" in the logo's gold blackletter under *King's Bounty*; the scepter is drawn one row (8 px)
  lower. Logo, copyright lines, frame and palette are unchanged. Two hooks in the title routine add 87 tiles for the
  subtitle (`assets/subtitle-many-worlds-mod.png`), each built at run time from the original tile under it, and move
  the scepter rows in the name table before it is sent to the VDP.
- **Heroes picture before Start:** the class box reads "King's Bounty:" / "Many Worlds Mod" (the game's own box and
  font routines, hooked at 0x1642). Start draws the hero and map line exactly as before.
- **Checks:** P4b check 8c compares the title and the heroes picture pixel for pixel with images composed from the ROM
  and the asset, and the hero-select screen with the build without the intro (identical). Without the intro the build
  is byte-identical to iteration 2.

### Known limits

- **A world code is not a save.** It restarts the same world from day one. Use your emulator's save states to keep
  progress.
- **Not everything repeats.** Under the same world code, monster armies, castle garrisons, dwelling populations and
  chest contents are rolled again (the original game draws them from its random generator, not from the world
  seed), so a replay is the same map with different fights and loot.
- **Castles and towns do not move.** They and their docks are always where they are in the original game; only the
  landscape around them changes. If you know the original maps, you know where every castle and town is.
- **One map in 21 per continent is the original** in a Random Map game.
- **Archipelia's walls are more broken up than the original's.** The P3 gate asks every continent's picks for walls
  in pieces at least half the original's mean size; Archipelia gets an exception at a quarter (134 against 529). The
  corridors that link the sites on the main island cut its walls apart, and three repair attempts only doubled the
  size. The picks are the 20 seeds with the largest wall pieces that passed review as rendered maps. A possible
  follow-up: a corridor network that leaves the coast in dead ends into the main island.
- **No cancel on the code screen**, as with the original password screen. The code `AAAAAAAAAA` is always valid and
  starts the original maps as a Knight on Easy.
- **A random string is accepted about 1 time in 256**: every single-character typo is caught, but an invented code can
  happen to be valid and start some world.
- **The dragon code is for testing.** Leadership is exactly what the five Dragons need, so recruiting more troops
  of any kind puts the army out of control; the score is a Knight-on-Easy score. `ARECH` can never be a world code
  (those fill all ten slots); a longer or different short entry still shows "Invalid World Code!".
- **Up/Down no longer cycle the hero** on the character screen; use Left/Right.
- **Attract mode** (the demo that plays when the title is left alone): the name box is one row taller and, going by the
  code, its second line stays blank (not checked on screen).
- **"Some Peasants" may greet you at the start.** The reward spot just north of the King's castle valley, at (8,3), is
  walled by water and opens only onto the valley. When a new game turns it into a friendly army, that army can walk
  up to the hero within the first seconds and offer to join. The original game does the same. Hostile monsters
  cannot enter the valley: it is identical on every map, and (8,3) is its only reward spot.
- **The 4 MB ROM needs an emulator that maps the full 4 MB.** Checked in MAME and ClownMDEmu. Real hardware and flash
  carts were not tested.

### QA evidence

Each phase has a gate (`tools/gate.sh PHASE`). Results for this release:

| Gate | What it proves | Result |
|---|---|---|
| P3 | 20 picks per continent; checker (R14-R19 included), tour and completion for every pick; wall-piece size; picks reviewed as rendered maps | 16/16 |
| P4a | 4 MB pool and per-continent pick; golden equivalence; save states; tours and completion on picked worlds | 17/17 |
| P4b | world codes, the start choice and the dragon code (title toggle, Classic world and code round trip, three dragon worlds, dragon code round trip, rejected short codes); intro screens pixel for pixel | 26/26 |
| P5 | release build and patches; no ROM data in the repository; ClownMDEmu incl. the dragon code and Classic; endurance; the start choice, dragon code and intro screens in MAME; completion on random worlds of this ROM | 23/23 |

- **Completion runs** (`tools/completion/`): a scripted player finishes the whole game (17 villains, 8 artifacts, the
  sceptre dig). It uses logged helpers so that only the maps are tested: battles are won through RAM (a breakpoint
  sets the enemy armies to none), gold is set to 1,000,000, wandering monsters are removed and the day counter is
  held. On this ROM: a full completion run on every picked map (world tuples i,i,i,i for i = 1..20), 20 of 20 PASS
  (64-79k frames each), the map indexes confirmed in the final RAM; plus 16 runs on random worlds in the P5 gates
  (4 started by world code), all finished.
- **Endurance runs** (`tools/endurance.py`): long play with wandering monsters active and the day counter running, on
  the unpatched original and random worlds, sailing between continents. A watcher checks the King's valley every
  frame; a self-test pokes a monster in to show the check can fail. Helpers, logged: battles are won through RAM, gold
  is 1,000,000, and a monster killed in battle reappears 3-5 tiles from the hero. These runs look for crashes, hangs
  and valley entries; they do not test battles. Result: 5 runs, 100 in-game weeks, 347 battles, 0 monsters in the
  King's valley, no crash or hang. A longer series on this ROM: 6 random worlds plus the unpatched original, 40 in-game
  weeks each: no monster entered the King's valley (3.1 million checks), no crash or hang. The endurance runner now
  ends a run when the game ends at day 0 (a world on Impossible has only 200 days) and counts weeks from the lowest
  days-left value seen.
- **Second emulator** (`tools/clownmdemu_m1.py`): ClownMDEmu, headless. Boot, new game (the RAM map equals the picked
  maps), world-code round trip, an invalid code, the dragon code (five Dragons, flying) and Classic passed; the
  scripted walk entered all 11 Continentia towns and opened the map chest (541 steps). Full completion runs are MAME
  only.
- **Golden equivalence:** a normal new game on the patched ROM differs from the unpatched game only in dead stack and
  the selector's own RAM bytes.

## Iteration 2 (2026-12-04)

- **Fewer, designed maps.** Each continent has **20 generated maps** plus the original (index 0), down from 100.
  The generators were rewritten (`kb/genart.py` and one generator per continent): thick mountain and woods walls,
  every castle, town and site tucked into a pocket enclosed by natural walls, pockets joined by one-tile corridors
  (passes and valleys), and real scenery. Every pick passed the checker, the tour bot and a full completion run, and
  every pick was reviewed as a full-map render; seeds with open grass and scattered wall crumbs were rejected.
  Statistics per continent: [docs/p3-report.md](docs/p3-report.md).
- **No square mountain corners or steps** (checker rule R15 NOTCH). The tile art has no picture for one kind of
  corner, so the game drew a square cut; the rule rejects every such tile (the originals' own few are excused only
  where their surroundings are unchanged).
- **No arbitrary layouts or big open fields:** rules R18 OPEN_FIELD (no square of open ground without scenery larger
  than the original's largest, 3x3) and R19 POCKET (castles and towns enclosed about as tightly as on the originals),
  plus the pocket-and-corridor generators above.
- **Monsters no longer cluster:** rules R16 MONSTER_REGION (no open region holds more monster spots than the
  original's largest) and R17 SPOT_DENSITY (monster and reward spots spaced like the originals).
- **Every town's boat dock reaches the open sea** (rule R14 BOAT_SEA): every dock must be on the sea that reaches the
  map edge, as on all 26 original docks. Before, a town's boat could sit on an inland lake.
- **Troop odds unchanged, measured:** the game picks wandering-army troops from the continent and its random number
  generator only; where the spots lie plays no part. In MAME, Giants were in 1.18 % of Continentia armies on the
  original, 1.25 % on a generated map and 1.05 % with every army spot moved (about 13,000 armies each, no significant
  difference). Details: [docs/troop-odds.md](docs/troop-odds.md).
- **Start menu: Random Map / Classic Map.** The character screen after the title has a second line under the hero's
  name: **Random Map** (the default) or **Classic Map**, switched with **Up/Down**; Left/Right still change the hero,
  and the prompt reads "Select Hero and Map, Press Start". Classic plays the four original maps. Its world code begins
  with `AAAAAA` (map numbers 0000), so typing it restarts a Classic game.
- **Dragon code.** On the **Enter a World Code** screen, type **`ARECH`** (the first five letters of the dragon boss,
  Arech Dragonbreath; leave the other five slots empty) and press Start. It starts a random world, picked as for a new
  game, as **Sir Crimsaun the Knight on Easy** (900 days) with an army of **five Dragons** and leadership 1000,
  exactly enough to keep them under control. Press **B** on the map to fly. The in-game world code is the normal
  code for that world: typed later, it restarts the same world with the Knight's own army.

## M1 (2026-12-03)

The first milestone, with 100 picks per continent.

- **Generated continents.** Each continent has generated maps plus the original one (index 0). A new game picks
  one map per continent at random, seeded by the moment you press the button. All maps passed the map checker, the
  tour bot (every town and castle reachable on foot or by the routes the game allows) and a full completion run
  (all villains, all artifacts, the sceptre found).
- **What the generator keeps.** Castles, towns with their docks and Town Gate landings, the Archmage alcove and the
  start stay at their original coordinates (the game's code has them in fixed tables). Signposts, chest and reward
  spots and wandering-monster spots keep their original counts but move. The terrain (water, grass, desert,
  mountains, woods) is new. The King's castle valley is byte-identical to the original, so wandering monsters still
  cannot enter it.
- **World code replaces the password.** The password system is gone.
  - In game, the last menu item is now **World code**. It shows 10 characters as `xxx-xx-xxx` / `xx`.
  - At the start menu, the fifth entry **Enter a World Code** starts that world directly (no class or difficulty
    menu: the code carries both).
  - A code fixes the maps, the class, the difficulty and the world layout: castle occupants, villains, sceptre
    location, map chests, orb, artifacts and wandering monsters' starting places.
- **Signposts** show generic text, since the original signs describe the original maps.
- Everything else (battles, spells, towns, contracts, the 68000 game code) is the original game.
- **QA at M1:** gates P0.6 (map-selector hook, golden equivalence) 11/11, P1 (checker calibration, tour bot) 6/6, P2
  (one generated continent; in-game screenshots equal the renderer; ClownMDEmu boot) 15/15, P3 (4 x 200 generated
  maps; 560 completion runs, 0 failures) 14/14, P4a 17/17, P4b (world-code menus, round trip on 5 worlds, invalid
  codes) 16/16, P5 22/22 (8 completion runs on random worlds of the release ROM; endurance: 5 runs, 100 in-game weeks,
  430 battles, 506,074 valley checks, 0 hostile monsters in the valley).
