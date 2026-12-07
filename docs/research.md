# Research notes: how King's Bounty builds a world

The Genesis port keeps the world data and new-game randomization of the 1990 DOS game; the real-time map
monsters are the Genesis addition. Open-source DOS reimplementations document those rules, and the checks below
confirm them against our ROM (SHA-1 32f908...e967). Anything marked *DOS* has not been checked on Genesis yet.

## Sources

- OpenKB wiki, MegaDrive formats: <https://sourceforge.net/p/openkb/wiki/Formats/>
  ("World: Raw, 64x64x4 bytes, starting at 0x1AA8E. The indexes are the same as in the DOS version."
  Saves: a 57-character password, ciphered.)
- OpenKB source (C reimplementation): <https://sourceforge.net/p/openkb/code/> (`src/bounty.c`, `src/bounty.h`,
  `src/play.c` `spawn_game`/`salt_continent`, `src/game.c` `take_chest`, `src/tools/kbtmx.py`)
- OpenBounty engine: <https://github.com/dannyheskett/openbounty> (`engine/game_world.c`, `assets/kings-bounty/game.json`)
- ModdingWiki (DOS): [map format](https://moddingwiki.shikadi.net/wiki/King's_Bounty_Map_Format),
  [index tables](https://moddingwiki.shikadi.net/wiki/King%27s_Bounty_Index_Tables),
  [saved game](https://moddingwiki.shikadi.net/wiki/King's_Bounty_Saved_game_Format)
- Royal Reward, a public-domain (Unlicense) C++17 DOS map generator and installer:
  <https://github.com/treeswift/royalreward> (`MAPGEN.md`, `algos/ground/geo_*.cpp`, `modena/mod.cpp`)
- Not fetched: GameFAQs and Sega Retro refuse automated fetches.

## Map tiles

One byte per tile, 4 continents x 64 x 64, row 0 = bottom. In the ROM, object spots carry bit 7:

| ROM byte | Meaning | Count C/F/A/S | Becomes at new game (seen in RAM) |
|---|---|---|---|
| 0x85 | castle gate | 12/6/6/3 (C includes King Maximus) | 0x05 |
| 0x8A | town | 11/6/6/3 | 0x0A |
| 0x90 | signpost (text picked by order of appearance, *DOS*) | 22/21/15/13 | 0x10 |
| 0x91 | monster spot (army rolled per game) | 35/27/10/15 | 0x11 |
| 0x8B | reward spot | 75/66/45/55 | chest 0x0B (most); dwelling 0x0C-0x0F; friendly army 0x11 (5 per continent); artifact 0x12/0x13/0x49-0x4E (2 per continent); teleport cave 0x0E (2 per continent, *DOS*) |
| 0x80 | 3 special spots on Continentia | | 0x11 (monsters) |
| 0x8C, 0x8E | one fixed dwelling / alcove on Continentia | | 0x0C, 0x0E |

Plain tiles (*DOS* names, same indexes): 0x00 grass, 0x20 water (0x14-0x20 water and coast edges), plus edge and corner
variants of forest, mountain and desert. Walkable on foot: grass, desert, objects, bridges.

## New-game randomization (*DOS*, consistent with the RAM dump)

1. Copy the 4 maps to RAM (Genesis: routine at 0x18F46, to $FF9C52).
2. Sceptre: random continent, then a random **plain grass** tile on it.
3. Per continent, reward spots are shuffled into: 2 artifacts, 1 continent map (unlocks the next continent),
   1 orb (reveals this continent's map), 2 teleport caves (a linked pair), 10 dwellings, 5 friendly armies;
   the rest are chests (gold, commission, spell power, max spells or spells).
4. Villains (6/4/4/3) are assigned to random castles on their own continent; other castles get monster garrisons.
5. Town spells are shuffled (Hunterville always sells Bridge).
6. Genesis: bit 7 is cleared on the whole map (`andi.b #$7F` loop at 0x2778).

## Fixed tables (Genesis ROM, all found, values identical to DOS)

All X bytes then all Y bytes, indexed in castle order (A=Azram ... Z=Zyzzarzaz); town k belongs to castle k.
See `kb/offsets.py`.

| Table | Offset | Entries |
|---|---|---|
| Town square x / y | 0x2A4F8 / 0x2A512 | 26 |
| Boat dock x / y | 0x2A548 / 0x2A562 | 26 |
| Castle continent (3 copies) | 0x2A6FE, 0x2AA28, 0x2AA76 | 26 |
| Castle gate x / y | 0x2A8EC / 0x2A907 | 27 (last = King Maximus, 11,7) |
| Town Gate landing x / y | 0x2AA42 / 0x2AA5C | 26 |
| Town letter -> castle | 0x2AA90 | 26 |
| Continent arrival x | 0x2A9AB | 4 (11, 1, 14, 9); y not confirmed |

Other hard-coded spots (*DOS*): King's castle gate (11,7), start (11,5), Archmage's alcove (11,19).
Stepping on a castle-gate tile that is not in the table freezes the DOS game; an unknown town tile just bounces
the hero. Castle and town must be on the same continent.

## Drawing rules (ModdingWiki map format, *DOS*)

- Solid tiles: sea 0x20, woods 0x2D, desert 0x3A, mountains 0x47. **DOS layout:** edge and corner tiles are the solid tile
  minus 1..12, by which corners border another terrain (bit weights lb=1, rb=2, lt=4, rt=8):
  sea: lt|rt -1, lb|rb -2, rt|rb -3, lt|lb -4, rt|rb|lb -5, lt|rt|rb -6, rb|lb|lt -7, rt|lt|lb -8,
  lt -9, rt -10, rb -11, lb -12. Woods, desert and mountains: same, except lb -10, rt -11, rb -12.
  The **Genesis layout** the checker uses is different (13 tiles per family from 0x14 / 0x21 / 0x2E / 0x3B: 0-3 outer
  corner, 4-7 inner corner, 8-11 edge, 12 centre): see docs/engine.md, "Checker rules (P1)", R10.
- 0x00 (road/grass) borders every terrain cleanly. Every sea/woods/desert/mountain tile must be part of a 2x2
  block of its terrain; no diagonal-only joins.
- Desert touching sea lets a boat cross the desert; keep a grass strip between them.
- Monster spots and dwellings have per-continent array limits (DOS saves: 35/27/10/15 monsters, 11/10/8/7 dwellings).

## Royal Reward (prior art)

Generates DOS continents "loosely like the originals" in 4 stages: plates and coastlines, smoothing terrain,
castles and roads (castles get a 3x2 footprint with the gate in the bottom middle and grass below), then ports,
signs, chests, dwellings and monsters, and patches the EXE's tables. It checks that each port touches water and
that there are enough treasure spots, but has no full beatability search. Per-continent settings in
`modena/mod.cpp` (castles / monsters / dwellings: 11/35/11, 6/27/10, 6/10/8, 3/15/7).

## What this means for generated maps

- A map only has to provide terrain plus marker tiles; the game's own shuffle fills them, so every game on a
  generated map still varies.
- Beatable means, per continent: every reward spot, castle gate, town and **every plain grass tile** (the sceptre
  can land on any of them) reachable on foot from the arrival point or from water a rented boat can reach;
  a town with a boat dock reachable from the start; enough reward spots for the shuffle (at least 21).
- Castles, towns, docks and arrival points are table entries, not just tiles: either keep them at the original
  coordinates, or give each map its own tables and point the game at them.
