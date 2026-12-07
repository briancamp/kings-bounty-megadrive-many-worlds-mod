# Engine survey (P0)

What the Genesis King's Bounty engine does with map data, measured in MAME and read from the code.
Addresses and rules live in [kb/offsets.py](../kb/offsets.py) and [rules.json](../rules.json); the tables marked
*generated* below are rendered from them by `tools/sync_engine_doc.py`, and `tools/gate.sh P1` fails if they drift.
Evidence notes: [notes/p0-static.md](notes/p0-static.md) (code reading), [notes/p0-readers.md](notes/p0-readers.md)
(every reader explained), [notes/readers.tsv](notes/readers.tsv) (every traced and statically found reader).

**Labels:** MEASURED = seen in MAME with the command given; STATIC = read from code only.
All runs use `build/base.md` (original ROM + the integrity-check patch: `python3 build.py --base-only --out build/base.md`)
unless noted. The first feature tours ran on a test build that also added gold and two water tiles at (12,4),
(13,4); neither change touches code or reader addresses.

## How to reproduce

The survey's one-off probes (reader traces, function-hit logger, passability, monster, event, RAM-use and save-state
probes) are not part of this repository; their results are this document, [rules.json](../rules.json) and
[notes/readers.tsv](notes/readers.tsv). The tools that remain:

| What | Command | Output |
|---|---|---|
| Labelled disassembly | `python3 tools/listing.py` (needs `capstone`, e.g. in `.venv`) | `build/disasm/` |
| Disassembly of a range | `python3 tools/disasm.py START [LEN]` (needs `capstone`) | stdout |
| Test ROM with base patches | `python3 build.py --base-only --out build/base.md` | `build/base.md` |
| Scripted MAME run | `KB_STEPS=FILE.steps tools/mame-headless.sh ROM SECONDS tests/mame/harness.lua` | `build/mame/` |
| Rules tables in this file | `python3 tools/sync_engine_doc.py` (`--check` in the gates) | this file |
| Second emulator | `tools/clownmdemu.sh ROM STEPFILE` | `build/clownmdemu/snap/` |

## Program structure

- The game is compiled C (Macintosh-style toolchain). **A5 = $00000312** for the whole game (set at 0x28566).
  Negative `d16(a5)` addresses RAM through 24-bit wrap: RAM address = `$FF0000 | ((0x312 + d16) & 0xFFFF)`, so
  `-$66C0(a5)` is the RAM map `$FF9C52`. Positive `d16(a5)` addresses ROM 0x312.., a table of `jmp abs.l` entries
  used both as calls (`jsr $96(a5)` -> memcpy) and as pointers (`move.l $284(a5),..` reads an entry's operand).
- **The ROM keeps its MacsBug function names** (142 of them, after each `unlk a6; rts`). Function names below are the
  game's own.
- The survey's static reference scan therefore resolved A5-relative operands as well as absolute ones.
- MAME's Lua `CURPC` is the accessing instruction in a memory tap (`PC` is prefetch-advanced): calibrated on
  0x18F46 and 0x2778 (MEASURED).

## Map data flow at a new game

1. `Intro` 0x1874: `CreateCode` (new game) or `GetCode` (password) sets the world seed, then `SetupGame` 0x2738.
2. `SetupGame` pushes `#$1AA8E` (0x275A, the **only** reference to the map ROM's address) and calls memcpy
   (0x18F46) for 0x4000 bytes to `$FF9C52`. MEASURED: baseline trace, 16384 reads at 0x18F46.
3. 0x2778 clears bit 7 of every tile: ROM 0x80 barrier spots become 0x00, 0x85 castle gates 0x05, etc.
4. `SetupGame` then randomizes the world from the seed (sceptre, caves, orb, continent map, artifacts, dwellings,
   friendly armies, villains, town spells) and builds the 40 monster slots per continent from the 0x11 tiles.
5. `Play` 0x3C7A writes 0x11 to the three barrier bytes (0x3F36-0x3F42), **each time play starts** (new game or
   password).

From then on, every reader uses the RAM copy; the only other map-ROM reader is the boot integrity checksum (see Readers).

## Readers (MEASURED + STATIC)

[notes/readers.tsv](notes/readers.tsv) lists every reader: region (`maprom` 0x1AA8E-0x1EA8D, `tables`
0x2A4F8-0x2AAA9, `ramMap` $FF9C52-$FFDC51), r/w, instruction address, function, access count, the features
(trace tags) that triggered it, the trace file, and the static reference kind at that address. 152 rows come from
traces; 135 are static-only (mostly the `lea`/`move.l #` that loads a base address, with the indexed access traced at
a later address of the same function). [notes/p0-readers.md](notes/p0-readers.md) gives every function a line:
what it reads, trace file and tag, and a P4 verdict.

**Map ROM.** In every trace the map ROM is read only by 0x18F46 (memcpy, new game) and 0x7FA40 (boot integrity
checksum, already disabled for patched builds). The only reference to the map ROM's address is the operand at
0x275C (`SetupGame` 0x275A); a byte search of the whole ROM finds no other stored pointer, jump-table slot or
computed access (0x199E `CreateCode` and 0x891C/0x8940 `Sadjust` match the range by accident: they are menu-row
masks). **P4 needs exactly one map redirect: the source of the new-game copy.** An early 4 MB test ROM (P0.5) already
did it by changing that operand.

**RAM map.** All other readers work on the RAM copy and are fine with any map ("ok"), except those that assume
original coordinates ("check"): `Play` (barrier bytes), `SetupGame` (castle, town and dock tables), `Sign` (text
order), `Gen` (Archmage alcove (11,19)), `CastleDoor` and `Battle` (castle tables), `Town` (dock coordinates; the
dock must be water), `Sailnext` (arrival tiles must be water reachable from that edge), `TCGate` (Town Gate and
Castle Gate land at table coordinates). These only matter if castles, towns or docks move (M2), or if a pool map
breaks the tiles they assume; the checker enforces the barrier, alcove, castle, town, dock, Town Gate landing and arrival
tiles ("Checker rules (P1)"), not the Castle Gate landing.

**Tables.** Every coordinate-table reader is listed; none reads beyond the documented tables. Not decoded yet:
0x2A992 and 0x2A922-0x2A9A6 (`CastleDoor`/`GetCode` helpers), noted as open.

**Features exercised** (trace file: tags): walk, every overworld menu item, search/dig at the sceptre, sign, chest,
dwellings, artifacts, teleport caves, Archmage alcove, friendly army join, castle gate, King's castle, town
(`tour-features`, `tour-town`, `probe-events`); boat rental, boarding, sailing, landing (`tour-gaps-boat`); sailing
to all four continents (`tour-sail`); flying take-off and landing, Bridge, Time Stop, Find Villain, Instant Army,
Raise Control (`tour-spells`); Castle Gate and Town Gate teleports (`tour-gaps-gates`); wandering monsters moving
toward the hero and starting a battle by collision, give-up returning the hero to (11,5) (`tour-gaps-battle`;
losing a battle takes the same return path, `Battle` 0xEEB8/0xF526, STATIC only);
end of week (`tour-week`); the orb: stepping on its chest spot runs the orb branch of `Chest` (0xA78E-0xA886), which
calls `SetAutoMapping`/`Quickmap` and `Viewmap`, then the continent map from the menu (`tour-orb`: `orb-pickup`,
`orb-view`). The puzzle: `menu-puzzle` (`Puzzle` 0x6E32) and `Puzzlemini` after every artifact. Not traced: `Damage` (no attack was made in battle), `GetCode` (needs a valid password
typed at the title) and `Showpassword` (the menu run ended in a number prompt). All three are battle- or
password-only and read tables or the RAM map only (STATIC). The password paths are not traced on purpose: P4b removes
them.

## Passability (MEASURED)

`probe_passability.lua` puts every tile value 0x00-0x7F east of the hero and tries to move on foot, by boat and
flying; 0 disagreements with the code (`Validmove` 0x4A18, `Flyland` 0x67E0). Monster column: `probe_monsters.lua`
for 0x00, 0x01, 0x05, 0x08-0x0B, 0x10, 0x11, 0x14, 0x21, 0x2E; the rest from `Wanderi` 0x153EC (STATIC).
Boat "disembarks" = the hero steps off and the boat stays on the previous tile.

<!-- BEGIN generated:passability -->
| Tiles | Name | Foot | Boat | Flying | Fly landing | Monsters |
|---|---|---|---|---|---|---|
| 0x00 | grass | yes | disembarks | yes | yes | yes |
| 0x01 | unused (0x01) | yes | disembarks | yes | no | no |
| 0x02-0x04 | castle body | no | blocked | yes | no | no |
| 0x05 | castle gate | yes | disembarks | yes | no | no |
| 0x06-0x07 | castle body | no | blocked | yes | no | no |
| 0x08-0x09 | bridge | yes | sails | yes | no | no |
| 0x0A | town | yes | disembarks | yes | no | no |
| 0x0B | chest | yes | disembarks | yes | no | no |
| 0x0C-0x0F | dwelling / cave | yes | disembarks | yes | no | no |
| 0x10 | sign | yes | disembarks | yes | no | no |
| 0x11 | army spot / barrier | yes | disembarks | yes | no | no |
| 0x12-0x13 | artifact | yes | disembarks | yes | no | no |
| 0x14-0x20 | water | no | sails | yes | no | no |
| 0x21-0x2D | woods | no | blocked | yes | no | no |
| 0x2E-0x3A | desert | yes | disembarks | yes | no | no |
| 0x3B-0x47 | mountains | no | blocked | yes | no | no |
| 0x48 | off-map value | yes | sails | yes | no | no |
| 0x49-0x4E | artifact | yes | disembarks | yes | no | no |
| 0x4F-0x7F | unused | yes | disembarks | yes | no | no |
<!-- END generated:passability -->

Notes:
- Flying ignores tiles and map bounds; landing (B) only on 0x00.
- Water next to desert: the boat cannot sail onto desert, only land there (the DOS "boat across desert" quirk does
  not exist here).
- Off-map tiles read as 0x48. Sailing off the map edge calls `Sailnext` (choose a continent).
- Tiles 0x08/0x09 are bridges (written by `MakeBridge` 0x17CF0): walkable and sailable.

## Events (MEASURED)

`Events` 0xA014 runs only on foot. Army collisions use the monster slot lists, not tiles (a 0x11 tile with no slot
does nothing). The castle gate fires on entry; other tiles fire mid-tile.

<!-- BEGIN generated:events -->
| Tile | Handler | Address | Measured result |
|---|---|---|---|
| 0x00 | - | - | nothing; hero walks through |
| 0x05 | CastleDoor | 0xC318 | ran CastleDoor |
| 0x08 | - | - | nothing; hero walks through |
| 0x09 | - | - | nothing; hero walks through |
| 0x0A | Town | 0xAE1E | probe blocked by an earlier dialog; Town ran in tour-town.tsv (tag town) |
| 0x0B | Chest | 0xA678 | ran Chest, Addperiod |
| 0x0C | Gen | 0xB9C2 | ran Gen, Eventpic, PrintK, Addperiod, AddK, Inputnum |
| 0x0D | Gen | 0xB9C2 | ran Gen, Eventpic, PrintK, Addperiod, AddK, Inputnum |
| 0x0E | Gen | 0xB9C2 | ran Gen, Eventpic, PrintK, Addperiod, AddK, Inputnum |
| 0x0F | Gen | 0xB9C2 | ran Gen, Eventpic, PrintK, Addperiod, AddK, Inputnum |
| 0x10 | Sign | 0xA520 | ran Sign |
| 0x11 | - | - | nothing; hero walks through |
| 0x12 | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
| 0x13 | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
| 0x2E | - | - | nothing; hero walks through |
| 0x49 | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
| 0x4A | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
| 0x4B | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
| 0x4C | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
| 0x4D | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
| 0x4E | Artifact | 0xD8FE | ran Artifact, Puzzlemini |
<!-- END generated:events -->

## King's castle valley (MEASURED)

- The three ROM 0x80 spots become 0x00 at 0x2778, then `Play` sets them to 0x11 at absolute RAM addresses
  (`$FF9E59` = (7,8), `$FF9E23` = (17,7), `$FF9DE3` = (17,6)).
- The hero walks through them (0x11 without a monster slot triggers nothing). Monsters only ever enter tiles equal
  to **0x00**, so they cannot. `probe_monsters.lua`: with 0x11 no monster entered in 2000 frames at any of the
  three; with 0x00 instead, the monster entered within 25 frames.
- Wandering monsters move only within 4 tiles of the hero (`Wanderi` 0x1547C) and write 0x11 to the tile they
  move onto, 0x00 to the one they leave.
- **Rule for generated Continentia maps:** keep the valley closed by non-0x00 tiles except at those three
  coordinates (or patch the three `Play` writes). Any 0x00 path into the valley lets monsters in.

## Random numbers and the world seed (STATIC, partly MEASURED)

- `Prandom` 0x13A78: deterministic, state `$FFFF40-$FFFF45`. `Random` 0x13B0C: state `$FFFF46-$FFFF4B`, mixed with
  the VDP H/V counter and the frame counter `$FFE4EA`.
- `CreateCode` 0x1AF2: world seed u16 `$FFFF3E` = `Random(0x400)` + difficulty (`$FFE7F2`) << 10 + class
  (`$FFE7AC`) << 12. So only 1024 worlds exist per class and difficulty. `SetupGame` 0x2794 seeds `Prandom` from it.
- `$FFE56E` (`-$1da4`) is the attract/demo flag: set at boot, cleared by a button on the title; in demo mode the
  game picks a random class and difficulty, skips the teleport caves and orb, and plays itself.
- The world layout (sceptre, caves, orb, continent map spot, artifacts, dwellings, friendly armies, villains, town
  spells) is a pure function of the seed; monster armies, chest contents and the removal of some leftover chests use
  `Random`.
- Save states replay `Random` identically too (MEASURED), because MAME restores the VDP and timing state.

## Password (STATIC)

| Function | Range | Role |
|---|---|---|
| `CreateCode` | 0x18AE-0x1C46 | new game: picks the seed and builds the code |
| `GetCode` | 0x1C54-0x272E | title-screen entry and decode; `Intro` 0x188E calls it when the start menu returns 4 |
| `Showpassword` | 0x785A-0x7F72 | display; called by `Quit` 0x7826 from the last in-game menu item, "Get password" (`Play` 0x47FE) |

To remove passwords (P4b): skip the `Intro` branch to `GetCode` and replace the menu item that calls `Quit`. Done in
P4b, see "World code (P4b)".

## World code (P4b)

Source: [asm/worldcode.s](../asm/worldcode.s) (contract header); build `kb/m1.py` (M1 = P4a + generic signs + world code);
gate `tools/gate_p4b.py`. The password system is gone: GetCode 0x20AE-0x2694 (old decode) and Showpassword 0x7860-0x7F70
(old encode) are dead code.

- **Code:** 10 symbols of the game's display alphabet (ROM 0x2AAE2, `ABCDEFGH1JKLMN0PQR5T7VWXYZ823496`), shown and typed as
  `xxx-xx-xxx` / `xx`. 45 bits MSB first: the four map indexes (7 bits each, `$FF5624-7`), the world seed's low 14 bits
  (`$FFFF3E` = Random(0x400) | difficulty << 10 | class << 12; bits 14-15 are always 0), 3 zero pad bits; then a check
  symbol = sum((2i + 1) * s[i], i < 9) mod 32. Deterministic (no XOR key). Python: `kb.m1.encode`/`decode`.
- **Valid** = check matches, pad bits 0, every index < count[k] of the P4a pool header (count 0 counts as 1; without the
  `KBP4` magic only 0000). Entry glyphs go through GetCode's alias remap (I->1, O->0, S->5, ...). Every single-symbol
  typo is caught; a random string passes about 1 time in 256. `AAAAAAAAAA` (original maps, seed 0 = Knight, Easy) is
  always valid. Indexes are 7 bits, so the pool may hold at most 128 maps per continent (asserted by the build).
- **Title:** start-menu entry 4 ("Enter a World Code") opens GetCode's entry screen cut to 10 slots. A valid code starts
  that world at once (no class or difficulty menu: the seed carries both): `wc_cc` (CreateCode 0x18B2) skips the
  difficulty box, `wc_rand` (0x1AF2) returns the code's seed instead of the Random draw and sets the P4a force flag. An
  invalid code shows the game's banner "Invalid World Code!" and keeps the typed text. There is no cancel (as in the
  original); `AAAAAAAAAA` is always a way out.
- **In game:** the last menu item, now "World code", shows the box (`wc_show`, hooked at Showpassword 0x785A); Start leaves.
- **Normal new game:** both CreateCode hooks run exactly the replaced instructions (about 100 extra cycles); P4a golden
  passes on the M1 build.
- **Patched sites:** 0x1892 (`bra` -> `nop`), 0x18B2, 0x1AF2, 0x1FCE, 0x1FD6, 0x1FDE (entry wrap 56 -> 10), 0x20A0 (validate
  10 slots), 0x20A8 (-> `wc_decode`), 0x785A, and 12 text strings (start-menu entry, entry template rows, prompt, banner,
  in-game menu label). Code at 0x3F0000 (732 bytes in P4b, 1184 since the I2 start choice below), a jump table first (`wc_cc` +0, `wc_rand` +6, `wc_decode` +12,
  `wc_show` +18). The P4a pool must end at or below 0x3F0000 (asserted).
- **RAM** (`$FF5629-$FF5643`, inside the free range): `$FF5629` state (0 idle, 0xA5 code entered and new game pending,
  0x5A force set by a code: the next unarmed new game clears it and `$FF5628`, so a stale force after a soft reset is
  dropped; untested), `$FF562A` u16 entered seed, `$FF562C` the 10 shown symbol values, `$FF5636`/`$FF5641` the two
  display rows (ASCII).
- **Same world** (MEASURED, `tools/gate_p4b.py` round trip and `tools/p4b_world.py`): a code reproduces the map RAM,
  castle occupants, sceptre, map chests, orb and monster slots exactly. Armies, garrisons, dwelling and chest contents
  use Random and differ. SetupGame 0x3634-0x36CC also removes leftover 0x0B reward spots with Random when more than 64
  remain on a continent, so a pool map with more than 64 leftover spots would get Random chest positions (the map
  checker should cap this).

### Start choice and dragon code (iteration 2)

Source: [asm/worldcode.s](../asm/worldcode.s) (same routine block, new jump-table entries), build `kb/m1.py`, gate `tools/gate_p4b.py --only i2`.

- **Start choice (title class screen):** the top box is one row taller. Row 2 is the class (Left/Right cycle it, as before; Up/Down no
  longer do), row 3 is the map choice, **Random Map** (default) or **Classic Map**, toggled with Up/Down; blank on "Enter a World Code".
  Prompt: "Select Hero and Map, Press Start". RAM `$FF5644` MAP_MODE (1 = Classic). Classic = `wc_rand` forces indexes 0000
  (`$FF5628` = 0xA5, `$FF5629` = 0x5A), so the four original maps; its World code carries 0000 and restarts Classic. No extra button press in
  either path, so every scripted new game (Start x5) is unchanged.
- **Dragon code `ARECH`:** typed on the world-code screen with the other 5 slots empty, then Start. GetCode's validate loop sends the first
  empty slot to `wc_short` (0x2094 blt.w retargeted to a trampoline at 0x20AE in the dead old decode), which compares the raw typed
  backup (-$66(a6)) with A R E C H + 5 empty. Match: Knight, Easy, state DRAGON; `wc_cc` skips the difficulty box, `wc_rand` clears the
  force byte and draws the seed with Random as for a new game (random maps too, Classic ignored); `wc_ccend` (CreateCode epilogue 0x1C3C)
  sets the army to 5 Dragons (type 24, slots 1-4 empty) and base leadership `$FFFE24` to 1000 (5 x 200 HP: CheckControl 0x8622 loses
  control when HP x count > leadership). Flyland 0x67E0 allows flying (B) when every slot type is >= 20 and != 22 (Giants).
  The in-game World code is the normal code for that world (Knight, Easy); typed later it restarts the world with the Knight's own army.
- **Patched sites** (on top of P4b): 0x1758 (title box height 3 -> 4), 0x180E (`wc_title`: prints the map line, then Waitfor),
  0x1820/0x1846 (Right/Left masks 9/6 -> 8/4), 0x1868 (`wc_titlekey`: Start, Up/Down), 0x1C3C (`wc_ccend`), 0x2094 (blt.w
  displacement 0x0602 -> 0x0018), 0x20AE (trampoline `jmp wc_short`), the prompt at 0x1EB12. Jump table: `wc_short` +24, `wc_title`
  +30, `wc_titlekey` +36, `wc_ccend` +42; the routine block is 1184 bytes. RAM: `$FF5629` gains state 0xC3 (dragon code entered),
  `$FF5644` MAP_MODE. Army: types `$FFE7EA` (u8 x5), counts `$FFFE2C` (u16 x5), base leadership `$FFFE24`, current `$FFFE26`
  (SetupGame 0x28A2 copies base to current).

## Intro screens (iteration 3)

Source: [kb/intro.py](../kb/intro.py) (build, expectations), [asm/intro.s](../asm/intro.s) (hook, contract header),
asset [assets/subtitle-many-worlds-mod.png](../assets/subtitle-many-worlds-mod.png). Build: `kb.m1.build_m1` (step 4, after the
world code). Gate: `tools/gate_p4b.py --only i2` (check 8c; P5 runs it on the release ROM). Evidence and design:
[notes/intro-screens.md](notes/intro-screens.md).

- **How the game draws them** (STATIC + MEASURED): `Intro` decompresses LZSS blobs (decoder 0x18B0C = `$c(a5)`,
  blob = u32 csize, u32 dsize, stream) into `$FF0000` and DMAs them (0x18C46 = `$6(a5)`). Pictures are on the
  **window plane** (VRAM 0xD000, it covers the whole screen); the UI font is VRAM tiles 0x780-0x7FB (ROM 0x0B6E, loaded
  once by `MainCProgram`). Title: tiles 0x2EF20 -> VRAM 0, name table 0x308DC -> 0xD000, palette 0x30E24; logo,
  scepter and copyright are all baked into the picture. Heroes: tiles 0x2B28A, credits crawl 0x2AF98 (plane B, font
  tiles), picture 0x2E774, palette 0x2EEAE.
- **Title:** target = the original with name-table rows 11-20 (scepter) one row lower and the subtitle asset over rows
  8-12, re-tiled (430 -> 517 tiles: 87 new; `kb.intro.compose_title`). **The patch carries no original-ROM data:** the
  game still decompresses its own blobs 0x2EF20 and 0x308DC; two hooks in `asm/intro.s` change the result.
  - **Hook 0x14DC** `move.l #$308dc,(a7)` -> `jsr 0x3F1004` (`intro_tiles`), after the tiles' DMA and before the name
    table's decompression: it builds the 87 new tiles in the buffer after the original ones (`$FF35C2-$FF40A1`) from
    `TILE_TAB` (per tile: original base tile, a 16-byte pen map to the new palette line, a 32-byte overlay of subtitle
    pixels and one-colour background; nibble 0 = keep the base pixel) and DMAs them (0x18C46) to VRAM 0x35C0-0x409F.
    Two new tiles take original art from their base tile at run time (the logo's "g" tail, tile 0x09F; the scepter
    top, 0x0A6); the other 85 lie on the one-colour background tile 0x005.
  - **Hook 0x14E8** `move.l #$308dc,(a7)` -> `jsr 0x3F1008` (`intro_map`), after the name table's decompression and
    before its DMA: it moves buffer rows 10-20 down one row (rows 10 and 21 are the same background row) and writes 88
    (offset, entry) pairs from `CELL_TAB`.
  - Both write `#$308dc` into the caller's slot, so the decompressor and the DMA length (dsize - 4, read through the
    slot at 0x14EE) are unchanged. 0x14AE/0x14BA (tiles) and the palette are untouched.
- **Heroes picture:** **hook 0x1642** `move.l #$2eeae,(a7)` -> `jsr 0x3F1000` (`intro_box`). It draws
  CLEARWIN 0x18E26 (7,1,27,4), the box Intro 0x1768 draws after Start, and PRINT 0x18CB6 (13,2,"King's Bounty:") and
  (13,3,"Many Worlds Mod"), then stores the palette pointer in the caller's slot. After Start the game draws the
  identical box over it, so the hero-select screen is unchanged (MEASURED, gate 8c). The credits crawl passes behind
  the box.
- **ROM:** 0x3F1000 entry vector (`bra.w` box / tiles / map at +0/+4/+8), code 329 bytes, then `PENMAPS` 0x3F1150,
  `TILE_TAB` 0x3F1180, `CELL_TAB` 0x3F1DC0, end 0x3F1F30 (limit 0x3F8000, asserted free); the world code (0x3F0000,
  1184 bytes) must end at or below 0x3F1000 and the pool below 0x3F0000 (asserted in `build_m1`).
- **RAM limit:** the decompression buffer `$FF0000` must not reach the mod's RAM at `$FF5624`: nothing may write past
  `$FF5621` (the heroes tiles' own size, 0x5622 bytes). The build asserts it for the new tiles (end `$FF40A2`).
- **No ROM data in the patch:** `tests/py/test_intro.py` checks that no 32-byte run of the intro range (also with every
  9th byte dropped, the shape of a literal-only LZSS stream) or of the hook sites occurs in the original ROM or in a
  decoded intro blob (title, heroes, font), and that overlay pixels are subtitle or one-colour background only.

## Continent arrival (MEASURED)

`Sailnext` 0xDFE4 places the boat at `x = 0x2A9AB[k]`, `y = 0x2A9AF[k]`, direction `0x2A9B3[k]`. Measured in
`tour-sail` (tags `arrived-k`): Continentia (11,1), Forestria (1,37), Archipelia (14,63), Saharia (9,1), all in
mode 1 (boat). The arrival tile must be water reachable from that map edge.

## Hard-coded coordinates (STATIC)

| Address | Function | Literal |
|---|---|---|
| 0x2818-0x2830 | SetupGame | start (11,5) Continentia |
| 0x9DF0-0x9E0A | DisGrace | back to (11,5) |
| 0xEEB8-0xEECE, 0xF526-0xF532 | Battle | defeat: back to (11,5) |
| 0xBC4A-0xBC70 | Gen | Archmage alcove: Continentia (11,19) |
| 0x3F36-0x3F42 | Play | barrier tiles (7,8), (17,7), (17,6) |
| 0xA01C-0xA052 | Events | sail-off limits -2 and 65 |

The King's castle (11,7) is entry 26 of the castle tables, not a literal. The strings at 0x230C1 and 0x24393 say
"11,19" in text.

## Sign texts (STATIC)

`Sign` 0xA520: index = continent x 22 + the number of 0x10 tiles before the hero's, scanning rows from y = 0 with x
inner; text = two 29-byte NUL-padded lines at 0x20EED + index x 58. Continentia 0-21, Forestria 22-42,
Archipelia 44-59, Saharia 66-78; the rest is "x" filler. At most 22 signs per continent; rewriting texts is a
fixed-size table patch.

## Free ROM and RAM

- **ROM** (STATIC): 0x7FA7C-0x7FFFF (1412 bytes of 0xFF) is the only sizeable hole below 512 KB; the 4 MB pad above
  0x80000 is free by construction. Not read in any trace (no reader of that range in `build/trace/*.tsv`).
- **RAM** (MEASURED by watchpoints + STATIC): `probe_ramuse.lua` taps every RAM byte; "used" = ever read or ever
  written non-zero (boot clears everything). Candidates are then checked for any reference from a named function.

- The survey's free-RAM analysis combined 9 runs (the long random-play probe plus every feature tour with
  a RAM tap) with a static check (no operand of any named function within 0x100 bytes below).
  Result:

| Range | Bytes | Note |
|---|---|---|
| `$FF5624-$FF8311` | 11502 | **use this one** (it starts right after the intro's decompression buffer `$FF0000-$FF5621`: new LZSS blobs must stay <= 0x5622 bytes, see "Intro screens"): below A5's reach (`$FF8312`), so only abs.l code could touch it, and none does. The measured range continues to `$FF87B8`, but that top part is A5-reachable, so it is left out |
| `$FFECA9-$FFEE94`, `$FFEEC6-$FFF096` | 492, 465 | between monster-slot and other tables; avoid |
| `$FF88F9-$FF8A4D`, `$FFEAAC-$FFEBC3`, `$FFFAEA-$FFFBE3`, `$FFFC7A-$FFFD41` | 341, 280, 250, 200 | avoid |

  Earlier candidates that turned out to be used: `$FFDF60-$FFE45F` (sprite save buffers, `Savespr`/`Savespr2`) and
  `$FFE6B6-$FFE78B` (battle state). Battles were only partly exercised; P0.6/P4 must keep a watchpoint on the bytes
  they take during the golden and endurance runs.

## Map selector hook (P0.6)

Source: [asm/selector.s](../asm/selector.s) (header holds the full contract). STATIC unless noted.

- **Hook site 0x275A** (6 bytes): `2EBC 0001 AA8E` `move.l #$1aa8e,(a7)` becomes `4EB9 0007 FA80` `jsr $7FA80.l`.
  Same length, and no branch targets 0x275A-0x275F (`grep '\$275[a-f]' build/disasm/full.txt`: one hit, a data
  operand at 0x40632).
- **Routine `map_select` at 0x7FA80**, 28 bytes, in the free hole above the integrity-checksum range (that routine
  sums longs 0x0-0x7FA2B; 0x7FA7C-0x7FFFF is 0xFF; no operand in `build/scan/refs.tsv` points at 0x7FAxx).
- **RAM byte `$FF5624`** (u8, first byte of the free range): 0 = slot 0 (original maps, ROM 0x1AA8E), non-zero =
  slot 1 (ROM 0x80000, 4 x 0x1000 bytes in a 4 MB build). The `selector-slot1` variant swaps the two addresses.
- **Contract:** at entry `(a7)` = return 0x2760 and `4(a7)` = the src slot reserved by `subq.l #4,a7` at 0x2758.
  The routine writes src there and returns: stack +0, no register written, CCR as the original `move.l` leaves it
  (N/Z/V/C = 0, X kept; memcpy's `tst.l d0` at 0x18F40 rewrites it first anyway). memcpy 0x18F2A (via 0x3A8) reads
  src `8(a6)`, dst `$c(a6)` (0x2754), len `$10(a6)` (0x2750) and saves d0/a0/a1 itself; 0x2768 `lea $c(a7),a7`
  pops all three. a7 is always even, so the long write to `4(a7)` is aligned; the RAM access is a byte read.
- MEASURED (`tools/gate.sh P0.6`, `tools/golden.py`): with the timing inputs pinned (H/V counter inside `Random`
  and monster movement, frame counter inside `Random`), slot 0 matches the unpatched game over all 64 KB of RAM at
  4 checkpoints (new game, walk, menu, days passed) for 3 seeds, except 4-11 bytes around `$FF8B01-$FF8B69`, 4 KB
  below SP (`$FF9BBA`): dead stack, where the hook's ~70 extra cycles move a stale interrupt frame. A timing-matched
  copy (`selector-ref`, same hook reading a ROM zero byte) differs from the unpatched game in exactly those bytes and
  equals the selector byte for byte. Without the frame-counter pin, `Random` makes 332 bytes differ: golden runs must
  pin it. The game never writes `$FF5624` (write tap, boot clear excepted). Slot 1 loads in MAME (poke and the
  `selector-slot1` variant) and ClownMDEmu: map RAM equals slot 1 with bit 7 cleared, barriers 0x11, chests re-rolled.

## Per-continent map selection (P4a)

Source: [asm/select4.s](../asm/select4.s) (header holds the full contract); build `kb/p4a.py`; gate `tools/gate_p4a.py`.
P4a builds replace the P0.6 routine and slot-1 layout; the hook site, origin and caller contract above stay the same.

- **Routine `select4` at 0x7FA80** (`SELECT4_ORG`), about 258 bytes in the free hole; 0x7FB82-0x7FFFF stays free.
- **Pool header at 0x80000** (`POOL_HEADER`): `'KBP4'`, u8 count[4] (maps per continent, index 0 included), u32 base[4]
  = ROM address of continent k's index 1; index i >= 1 is at base[k] + (i - 1) * 0x1000. Index 0 is always the
  original map in place (0x1AA8E + k * 0x1000). Maps start at 0x81000 (`POOL_MAPS`). The build asserts bases even,
  4 KB-aligned and inside the ROM; the routine only rejects an odd base. 100 maps per continent end near 0x20D000.
- **RAM:** `$FF5624-$FF5627` (`RAM_MAP_IDX`) = chosen index per continent; `$FF5628` (`RAM_MAP_FORCE`) = 0xA5 makes
  the routine use the indexes already in RAM (test override, poked before a new game; boot clears it).
- **Pick:** seed = swap(frame counter u32 at `$FFE4EA`) xor the VDP H/V word (`$C00008`) xor 0x9E3779B9 (0 -> 1);
  4 discarded xorshift32 (13, 17, 5) steps; per continent one step, index = (state >> 16) * count >> 16. The frame
  counter depends on when the player pressed Start/A through the menus. The game's Random/Prandom are not touched.
- **Copy:** all indexes 0 -> src = 0x1AA8E and the game's memcpy runs as in the original. Otherwise the routine
  copies the four 0x1000-byte maps to dst (`8(a7)` on entry) itself and sets the len slot to 0: memcpy's
  `subq.l #1,d0` / `tst.l` / `blt.w` (0x18F3E-0x18F42) then skips the byte loop. The bit-7 loop at 0x276E uses an
  immediate length, and 0x2768 pops the slot.
- **Readers:** the traced map-ROM readers are only the memcpy (0x18F46) and the boot checksum (0x7FA40, disabled in
  patched builds); statically the hook operand 0x275A is the only code reference (`docs/notes/readers.tsv`).
- **Golden** (MEASURED, `tools/gate_p4a.py --only golden`; pinned timing, 3 seeds x 4 checkpoints, against the
  unpatched game; details in `build/p4a/golden-diffs.txt`):
  - shipped routine with header counts = 1 (random path, every pick 0): only dead stack differs, 19-23 bytes in
    `$FF8B01-$FF8B69` (SP `$FF9BBA`);
  - forced 0000: the same, plus `$FF5628` (the poked force byte);
  - forced copy of byte-identical maps (copy path): `$FF5624-$FF5628`, dead stack in `$FF8B00-$FF8B69` and
    `$FF9A8A-$FF9B67`, and the VBlank frame counter lags by a constant 1-2 ticks (the routine's ~80k-cycle long copy
    replaces memcpy's ~360k-cycle byte loop), with the bytes derived from it: `$FFE4ED` (counter low byte),
    `$FFE4FD` and `$FFE4F9` (the VBlank animation divider, a 7..0 countdown, and the 0-3 phase it advances; 0x2A442-0x2A456;
    the gate checks that their 32-tick phase lags by exactly the counter lag), and `$FF9C25`, `$FF9C28` (a constant
    difference at every checkpoint). Map 0 everywhere is therefore byte-identical in behaviour; a picked world starts a frame
    or two earlier, which only shifts the input-timing-dependent RNG like a slightly different button press.

## Game state RAM map (MEASURED unless noted)

For the tour bot. Full list in the generated address table at the end.

| Address | Size | Meaning |
|---|---|---|
| `$FFE7FA` | u8 | continent 0..3 |
| `$FFE800` / `$FFE802` | u8 | hero x / y (committed); candidate `$FFE7FC/$FFE7FE`, previous `$FFE80C/$FFE80E` |
| `$FFE5B6` | u8 | travel mode: 0 foot, 1 boat, 2 flying |
| `$FFE818` / `$FFE81A` / `$FFE81C` | u8 | boat x / y / continent (-1 = no boat) |
| `$FFE472` | u8 | 1 while the overworld is shown (0 on title, class screen, menus, events) |
| `$FFFF3C` | u16 | days left |
| `$FFFF50` | u32 | gold |
| `$FFFF3E` | u16 | world seed |
| `$FFE4EA` | u32 | frame counter (VBlank, `addq.l` at 0x2A088) |
| `$FFE7CE` | u8 x4 | continent maps owned |
| `$FFF14E` / `$FFF1EE` | u8 x160 | monster slot x / y, `[continent * 40 + slot]`, 0x7F = empty |

No single "game mode" byte was found; the overworld flag plus the hit logger's current function serve instead.

## Progress, contracts and endgame (MEASURED unless noted)

Found for the completion runner (`tools/completion/`, P3). A5 = $312, so `-$off(a5)` is RAM `$FF0312 + 0x10000 - off`.

| Address | Size | Meaning |
|---|---|---|
| `$FFE7B4` | u8 x17 | villain captured (index = villain 0-16) |
| `$FFE7C6` | u8 x8 | artifact found (artifacts are map tiles 0x12, 0x13, 0x49-0x4E, two per continent) |
| `$FFE7E6` | u8 | nonzero once siege weapons are bought |
| `$FFE7E8` | u8 | contracted villain, 0xFF = none |
| `$FFE858` | u8 x27 | castle occupant: low 5 bits villain, 0x7F empty, 0xFF taken by the hero; bit 0x40 = location known (STATIC) |
| `$FFE8A6` / `$FFE8A8` / `$FFE8AA` | u8 each | sceptre continent / x / y |
| `$FFF12E` / `$FFF132` | u8 x4 | per continent: the chest that grants the next continent's map |
| `$FFE51A` | u16 | overworld menu cursor, 9 + item index, remembered between openings |
| `$FFE630` / `$FFE644` / `$FFE66C` | x10 | battle unit type (u8; 0-4 player, 5-9 enemy; 0xFF empty or dead) / count (u16) / side (u8; 0 player, 2 enemy) |

- **Contracts (STATIC, Town 0xB276-0xB2E2):** Get New Contract moves `$FFE7E8` to the next uncaught villain within a window of
  the first five uncaught villains, wrapping, so repeated presses cycle the five.
- **Rent boat (Town 0xB2EA):** takes effect at once; the boat appears at `BOAT_X/Y` of that town. Another branch (0xB394)
  runs when `$FFE81C` != 0xFF (a boat already exists); not exercised. Cost 500, or 100 with artifact 3.
- **Continent maps:** a new game sets only `$FFE7CE[0]` (0x1A8A). The Chest handler (0xA678, code 0xA6C4-0xA70E) sets
  `$FFE7CF[c]` (the map of continent c + 1) when the hero stands on (`$FFF12E[c]`, `$FFF132[c]`) on continent c. Sailnext
  (0xDFE4) lists only owned continents (0xE028-0xE030); its cursor starts on the current continent.
- **Battles:** `Combat` (0xF660) calls `Stillgame` (0x118B8) before every unit turn (0xF77A, 0xF7EA): 1 lost, 0 continue,
  2 won; Combat returns Stillgame - 1. The completion runner forces a win with a breakpoint at 0xF77A that writes 0xFF to the
  enemy types `$FFE635-$FFE639`; the game then shows its own Victory screen, bounty and puzzle piece.
- **Search (0x75EE, overworld menu item 7):** asks a confirmation with the cursor on No. It compares continent/x/y with the
  sceptre (0x7720-0x7750) and on a match calls `EndGame` (0x8BA8) from 0x775E (won); out of days, from 0x7718 (lost).
- **Tile events** fire only inside a sub-tile phase window (`$FFE804` x phase 1-4, `$FFE806` y phase 1-3): after a landing
  or a sail the perpendicular phase is 0, so a town on that line can be walked over without an event.
- **Weekly popup:** an end-of-week popup blocks walking. Holding days left at a value that is not a multiple of 5 (the
  runner uses 7003) keeps it from appearing.

## Save states (MEASURED)

A save-state probe showed: MAME states restore RAM, VDP, timers and both RNGs exactly; replays after a reload are
byte-identical, also when loaded in a new process and when saved at the title screen. The earlier "unreliable"
reports were harness effects: held buttons are not part of a state (save and load with buttons released), and the
harness's Lua frame counter is not restored by a load (use relative waits). States are not tied to the ROM image:
re-create them after any code patch.

## What this changes in the plan

- **P0.6/P4 hook point:** the map selector only has to replace the source address of one memcpy (operand at 0x275C,
  or a `jsr` hook around 0x2760). No other code reads the map ROM. Proven on the P0.5 test ROM, which loaded
  its maps from 0x3FC000 in MAME and ClownMDEmu.
- **Seed and world code:** the game already has a 16-bit world seed (10 random bits + class + difficulty) that fixes
  the whole layout; the "world code" can carry the four map numbers next to it. `Random` (H/V counter) varies armies
  and chests, so golden-equivalence runs must pin both `$FFFF3E` and the input timing (MAME is deterministic for a
  fixed input script: two power-on runs are byte-identical).
- **Safe valley:** generated Continentia maps keep the valley sealed by non-0x00 tiles, with 0x00 at exactly
  (7,8), (17,7), (17,6), which `Play` turns into 0x11; or P4 patches those three writes.
- **Checker rules from measurement:** foot, boat, flying and monster passability (`rules.json`), arrival tiles,
  bridge tiles 8/9, sign order and the 22-per-continent cap, 40 monster slots per continent (35 spots + 5 friendly).
- **Free space:** ROM above 0x80000 (4 MB build), RAM `$FF5624-$FF8311`.
- **Save states work** in MAME; the harness must release buttons across a load.

## Second emulator

ClownMDEmu runs headless: `tools/clownmdemu.sh ROM STEPFILE` (frontend commit `1199162d`, core `eeedbc08`; cloned into `build/clownmdemu/` on first use). A smoke test
on the 4 MB P0.5 test ROM read water at (12,4) and (13,4), so it reads the maps from ROM 0x3FC000 (the full 4 MB). The harness also takes `poke8/16/32`, `hold`, `walk`, `readram`, `waitram`, `autowin` (the forced battle win, as the MAME
runner's breakpoint) and step file `-` (commands on stdin, one `ok` per line). `tools/clownmdemu_m1.py` (P5) uses them on the M1 ROM: boot,
new game, world-code round trip, invalid code, a scripted walk through the towns of Continentia.

## Checker rules (P1)

`kb/mapcheck.py` (`tools/check_maps.py`) turns the sections above into rules. Its `RULES` table cites, per rule, the
section it rests on (named first in the Evidence column; `tests/py/test_mapcheck.py` checks that each exists and is not
this one); what this phase measured on the original maps comes after it. Raw bytes are checked first (bit 7 marks
object spots), everything else on the game's view after 0x2778 cleared bit 7. Calibration: the four original maps pass,
and each variant of `kb/brokenmaps.py` (made from the original maps at runtime) fails with exactly its expected
codes: `python3 tests/py/run.py test_mapcheck`.

| Rule | Code | Statement | Evidence |
|---|---|---|---|
| R01 | `ALPHABET` | only raw tile values the four originals use | Passability: the probe covers all of 0x00-0x7F, but an unseen value in a map is unmeasured territory. Measured here: 67 values, 0x00-0x04, 0x06, 0x07, 0x14-0x47 and the markers below |
| R02 | `BARRIER` | raw 0x80 only at (7,8), (17,7), (17,6) of Continentia, and 0x00 once bit 7 is cleared | King's castle valley: `Play` 0x3F36-0x3F42 overwrites exactly those three bytes with 0x11 |
| R03 | `COUNT` | per continent, marker counts equal the originals (table below); signs at most 22 | Map data flow at a new game, step 4: the 40 monster slots come from the 0x91 tiles (35 + 5 friendly armies, `monster_slots`). Sign texts: `Sign` 0xA5AA indexes continent*22 + order (`sign_text`) |
| R04 | `CASTLE` | each castle has the full 3x2 body at its table coordinates, raw 0x85 on the gate, 0x01 below it; no other body or 0x01 tile except whole 2x2 decor blocks | Events: the gate fires `CastleDoor` 0xC318 on entry. Measured here: the footprint on all 27 castles (`CASTLE_X/Y`, King = 26), below |
| R05 | `TOWN` | raw 0x8A at each `TOWN_X/Y`, a water tile at its `BOAT_X/Y` dock, plain grass at its `TOWNGATE_X/Y` landing; no 0x8A elsewhere | Readers (RAM map paragraph): `Town` needs the dock to be water, `TCGate` lands the Town Gate at the table coordinates. Measured here: the originals meet all three for all 26 towns |
| R06 | `VALLEY` | start (11,5) is grass; an 8-connected 0x00 flood from it, not passing the three barriers, stays inside x 6-17, y 3-9 and has exactly the original 26 tiles; no 0x91 inside or next to it; each barrier touches the interior | King's castle valley: monsters enter only tiles equal to 0x00. Measured here: the originals' flood is 26 tiles (`rules.json` `valley_tiles`); diagonals count (the safe side) |
| R07 | `ARRIVAL` | each arrival tile is water, in a water body that touches land and reaches the map edge | Continent arrival: `Sailnext` 0xDFE4 puts the boat on the tile; sailing off the edge calls `Sailnext`, so the body must reach the edge |
| R08 | `DESERT_SEA` | no desert tile (0x2E-0x3A) 4-adjacent to the sea: a water body that holds a dock, the arrival tile or a map-edge tile | Passability notes (no boat across desert). Measured here: the originals have none; inland ponds are exempt (the originals have one 4-tile pond touching desert, Continentia) |
| R09 | `UNREACHABLE` | every plain-grass tile, castle gate, town, chest, 0x0C spot, sign, 0x0E alcove and army spot is reachable (model below); each continent's arrival tile is reached by sailing | Events: all these tiles fire on foot (the sceptre can be buried on any grass tile; chests, signs and spots are rewards); Continent arrival: `Sailnext` links the continents |
| R10 | `EDGE_TILE` | every terrain tile's edge variant matches the terrain around it; exceptions the original maps already have are **warnings**, any other mismatch is an **error** | Passability: the terrain families. Measured here: 13 tiles per family from 0x14, 0x21, 0x2E, 0x3B (0-3 outer corner, 4-7 inner corner, 8-11 edge, 12 centre); the originals have 231 / 30 / 7 / 12 exceptions (river art), and no 1x1, 1-wide or peninsula shape, so those have no art and fail |
| R11 | `ALCOVE` | raw 0x8E exactly once, at Continentia (11,19) | Hard-coded coordinates: `Gen` 0xBC4A-0xBC70 |
| R12 | `BLOCK2X2` | every terrain tile (water 0x14-0x20, woods 0x21-0x2D, desert 0x2E-0x3A, mountains 0x3B-0x47) lies in a 2x2 block of its own family; no two woods, desert or mountain tiles meet only diagonally (a 2x2 window with the same family on one diagonal and another family or grass on the other); water diagonals are warnings | Passability: the terrain families (and the DOS drawing rule, `docs/research.md` "Drawing rules"). Measured here: the four originals have 0 lone terrain tiles and 0 woods/desert/mountain diagonal joins; they have exactly one water diagonal (Archipelia (5,12)-(6,13), river art), so that is the only warning. R10 cannot see this: it ignores the diagonal cell next to an outer corner |
| R13 | `REWARD_CUT` | R09's model again, but a reward spot (raw 0x8B) is an endpoint only: reached when a neighbour is, never walked through nor boarded from. Every tile R09 reaches must stay reachable. Baseline-relative like R10: the originals' own cuts (19 tiles) are warnings, any other is an error; the baseline only excuses continents that are the original with local edits (at least 75% of the tiles equal), and `strict_reward` (the generators) has none | Map data flow at a new game, step 4: the shuffle turns reward spots into chests, dwellings, friendly armies, artifacts and 2 teleport caves per continent (`docs/research.md`, "New-game randomization"); a cave sends the hero to its twin, so any spot may be a tile nobody can cross. Only 0x8B is shuffled: the fixed 0x8C dwelling and the 0x8E alcove are hard-coded, and also treating them as blocked adds 0 cuts on the originals. Measured here: the originals have 19 cut tiles, all behind reward spots that sit in one-tile mountain or woods passes: Continentia 1 reward spot ((6,39)), Forestria 1 ((11,11)), Archipelia 5 reward spots and 8 grass tiles, Saharia 1 reward spot ((27,33)) and 3 grass tiles; no castle, town or sign. Found on a generated map: Saharia seed 80, castle gate (41,12) only reachable over the spot (42,11) |
| R14 | `BOAT_SEA` | every town's boat dock (`BOAT_X/Y`) lies in the 4-connected water body (0x14-0x20) that holds its continent's arrival tile (the open sea), and that body touches the map edge; a dock that is not water is R05's finding | Readers (RAM map paragraph): `Town` rents the boat on the dock tile, so a dock on an inland lake gives a boat that cannot leave it; Continent arrival: the sea is the body of the arrival tile. Measured here: on the originals all 26 docks lie in their continent's arrival body (one sea per continent). Found on an early pool map: old pool seed 14 (Continentia) fails it for 9 of 11 towns |
| R15 | `NOTCH` | no terrain tile has an other-family diagonal neighbour (in bounds) whose two side neighbours next to that diagonal are both of the tile's own family, except the plain inner corner (all four sides own family, exactly one diagonal other). Baseline-relative like R10/R13: the originals' own notch tiles (5) are warnings on continents that are the original with local edits (75% test), any other is an error; `strict_art` (True or a collection of continents) removes that excuse, except that an original notch tile stays a warning wherever its 3x3 neighbourhood is identical to the original's (the fixed King's valley keeps Continentia (4,5)) | Passability: the terrain families. The tile art has no picture for such a corner: the game draws a square cut (a square mountain corner and step, seen on old pool seed 14 at (20,6) and (43,14)/(44,14)). Measured here: the originals have 5 notch tiles: Continentia (47,4) woods, (4,5) water, (28,25) desert; Archipelia (13,17), (13,18) water (river art); the old pool maps have 17-33 per map |
| R16 | `MONSTER_REGION` | label the 4-connected regions of tiles that are 0x00 or an army spot (raw 0x91), the three raw 0x80 barrier tiles not walkable (`Play` writes 0x11 on them at every start); no region holds more army spots than that continent's `monster_region_max` (`rules.json`, per continent [Continentia, Forestria, Archipelia, Saharia]: its original's largest region, 9 / 15 / 3 / 8) | King's castle valley: monsters enter only tiles equal to 0x00, so army spots in one region are one crowd. Measured here: armies per region on the originals, others sharing a region mean / max: Continentia 6 / 10, Forestria 9.9 / 14, Archipelia 1.2 / 2, Saharia 5.7 / 7 (largest region 15 spots); old pool seed 14 has one region with 34 of 35 |
| R17 | `SPOT_DENSITY` | over all reward spots (raw 0x8B) and army spots (raw 0x91) of a continent, the mean number of other such spots within 6 foot steps (4-connected, foot-passable tiles) is at most that continent's `spot_density_max` (`rules.json`, per continent: ceil(its original * 10) / 10 + 0.1 = 1.1 / 1.0 / 1.0 / 1.3) | Map data flow at a new game, step 4: the 0x8B and 0x91 spots become the rewards and monsters of the map. Measured here: the originals 0.96 / 0.82 / 0.87 / 1.17 (Continentia / Forestria / Archipelia / Saharia); old pools 1.3-1.6 (Saharia 3.0); seed 14 1.47 (things sprinkled on open ground) |
| R18 | `OPEN_FIELD` | the largest axis-aligned square of tiles without scenery (any terrain family tile or castle tile 0x01-0x07; off-map counts as scenery; markers are not scenery) has a side of at most that continent's `open_field_max` (`rules.json`, per continent: its original's largest = 3 on all four); the finding gives the square's lower-left corner | Passability: the terrain families (and the drawing rules, `docs/research.md`). Measured here: the largest open square is 3x3 on all four originals; old pool seed 14 has 11x11, old pools up to 17 |
| R19 | `POCKET` | the mean, over a continent's castle gates and towns (table coordinates), of the foot-passable tiles within 8 4-connected foot steps (`mapcheck.pocket_reach`, the start counts) is at most that continent's `pocket_reach_max` (`rules.json`, per continent: its original's mean times 1.5, rounded up = 36 / 35 / 28 / 78) | Events: castles and towns are entered from the tile in front of them. Measured here: the originals 23.4 / 23.1 / 18.5 / 51.7 (Saharia's sand is walkable), every site in a pocket with one-cell corridors out; the iteration-2 picks before this rule 40-48 (walls broken into small pieces, sites on open ground, found when the picks were reviewed) |

R10 compares with the original maps at check time: `mapcheck.check(maps, original_rom)` computes the originals'
exception tiles from the original ROM image (nothing is stored in git), so the originals pass, every new mismatch fails,
and `--strict-edges` makes all of them errors.

**Not checked:** the Castle Gate landing (`TCGate`; where it lands is not measured), sign text, and anything about
battles or monster strength.

**Wall pieces (P3 gate, not a checker rule).** `pool.wall_pieces`: the tile-weighted mean size of the 4-connected
woods and mountain pieces, i.e. the size of the piece an average wall tile lies in. The originals: 151 / 461 / 529 / 780.
A maze of stubs measures about 50 (the iteration-2 Saharia picks before this check: 70). The P3 gate asks the picks' mean for
at least 0.5x the original's on Continentia, Forestria and Saharia. **Archipelia only (documented exception):** its floor
is 0.25x, the share its 20 picks reach (134; the seeds with the largest wall pieces among those of 120 that passed when looked at;
`tools/gate_p3.py` WALL_FLOOR), with the same measurement. Its site-to-site corridors on the
main island cut the walls apart, and the generator fixes (coast ring, joining plugs, shape-repair penalty;
`kb/genart.py` SHORE, JOIN_WALLS, BRIDGE) measured only about 2x. Because that floor is what the picks reach, it guards
against regressions (a generator change or re-pick that breaks the walls up again), not a quality bar; the quality check for
Archipelia is looking at the picks. The reasons and the open follow-up are in `docs/p3-report.md`.

Facts measured in P1 on the original maps (`rules.json` "checker" section; `tests/py/test_mapcheck.py` recomputes it from the ROM):

| Raw | Meaning (events, above) | Counts (Continentia / Forestria / Archipelia / Saharia) |
|---|---|---|
| 0x85 | castle gate (0x05, `CastleDoor`) | 12 / 6 / 6 / 3 |
| 0x8A | town (0x0A) | 11 / 6 / 6 / 3 |
| 0x8B | chest (0x0B) | 75 / 66 / 45 / 55 |
| 0x8C | dwelling or cave spot (0x0C) | 1 / 0 / 0 / 0 |
| 0x8E | Archmage alcove (0x0E) | 1 / 0 / 0 / 0 |
| 0x90 | sign (0x10): 22 / 21 / 15 / 13, only the cap of 22 is enforced | - |
| 0x91 | army spot (0x11, monster slot source) | 35 / 27 / 10 / 15 |

- **Castle footprint**, relative to the gate: gate 0x05 (raw 0x85) at (0,0), 0x03 and 0x07 left and right of it, 0x02 0x04
  0x06 on the row above, the walkable approach 0x01 below. The gate is the only entry: its other sides are body.
- **2x2 decor blocks** `02 06 / 03 07` (upper row, lower row): 6 in the King's valley (Continentia), none elsewhere; the
  only loose body tiles the rule allows.
- **Saharia vault:** the chest (11,52) and grass (12,52) sit inside a woods block and need flying troops. They are the
  only tiles the strict model cannot reach; the exemption lists exactly these two tiles, so a generated map
  may not add others.
- **Reachability model** (stricter than the game: Bridge and flying are not relied on): 4-connected
  moves; walk on every tile `rules.json` marks foot-passable; a boat is rented at a reachable town whose dock tile is
  water and 4-adjacent to reachable land, and sails every water tile of that body; the hero disembarks onto any foot
  tile next to it; sailing off a map-edge water tile of a rented body reaches the other continents' arrival tiles
  (so Continentia must have a route out). Iterated to a fixed point from (11,5).

## Fixed rules (generated from rules.json)

<!-- BEGIN generated:fixed -->
| Rule | Value |
|---|---|
| `start` | Continentia (11,5), on foot, no boat (SetupGame 0x2814-0x2830); defeat/disgrace also return here (0x9DF0, 0xEEB8, 0xF526) |
| `king_castle` | castle table entry 26 = (11,7) (CASTLE_X/CASTLE_Y) |
| `archmage_alcove` | Continentia (11,19) (Gen 0xBC4A-0xBC70), tile 0x0E |
| `barrier_tiles` | Continentia (7,8), (17,7), (17,6) set to 0x11 by Play 0x3F36-0x3F42 at absolute RAM bytes each time play starts |
| `valley_safety` | monsters enter only tile 0x00; the King's valley must be closed by non-0x00 tiles except the three barrier tiles |
| `monster_wake_radius` | a wandering monster moves only within 4 tiles of the hero (Wanderi 0x1547C) |
| `monster_slots` | 40 per continent: 35 from 0x91 spots, 5 friendly armies on reward spots |
| `arrival` | by boat; x = 0x2A9AB[k], y = 0x2A9AF[k], direction = 0x2A9B3[k]: (11,1) N, (1,37) E, (14,63) S, (9,1) N |
| `events_on_foot_only` | boats and flyers trigger no tile events (Events 0xA104) |
| `event_mid_tile` | tile events fire mid-tile; castle gate fires on entry and blocks moving north unless flying |
| `fly_landing` | only on 0x00, inside 0..63 (Flyland 0x6828) |
| `sign_text` | index = continent*22 + order of 0x10 tiles scanning rows from y=0, x inner (Sign 0xA5AA); 2 lines x 29 bytes |
| `world_seed` | u16 $FFFF3E = Random(0x400) + (choice1 << 10) + (choice2 << 12) (CreateCode 0x1AF2); seeds Prandom at 0x2794 |
<!-- END generated:fixed -->

## Addresses (generated from kb/offsets.py)

<!-- BEGIN generated:offsets -->
| Name | Value |
|---|---|
| `A5` | 0x312 |
| `BOAT_X` | 0x2A548 |
| `BOAT_Y` | 0x2A562 |
| `CASTLE_CONTINENT` | 0x2A6FE, 0x2AA28, 0x2AA76 |
| `CASTLE_X` | 0x2A8EC |
| `CASTLE_Y` | 0x2A907 |
| `CLASS_COMMISSION` | 0x2A590 |
| `CLASS_LEADERSHIP` | 0x2A57C |
| `CLASS_MAX_SPELLS` | 0x2A580 |
| `CLASS_SPELL_POWER` | 0x2A584 |
| `CLASS_START_GOLD` | 0x2A588 |
| `CODE_ARTIFACT` | 0xD8FE |
| `CODE_BARRIER_WRITES` | 0x3F36, 0x3F3C, 0x3F42 |
| `CODE_BATTLE` | 0xE1A4 |
| `CODE_CASTLE_DOOR` | 0xC318 |
| `CODE_CHEST` | 0xA678 |
| `CODE_CLEAR_BIT7` | 0x2778 |
| `CODE_COMBAT` | 0xF660 |
| `CODE_ENDGAME` | 0x8BA8 |
| `CODE_FORCE_WIN_BP` | 0xF77A |
| `CODE_MAP_COPY_PUSH` | 0x275A |
| `CODE_MAP_MEMCPY` | 0x18F46 |
| `CODE_NEW_GAME_MAP0` | 0x1A8A |
| `CODE_RANDOM` | 0x13B0C |
| `CODE_RND_MON` | 0x16C20 |
| `CODE_RND_TYPE2` | 0x16AEC |
| `CODE_SAILNEXT` | 0xDFE4 |
| `CODE_SEARCH` | 0x75EE |
| `CODE_SEARCH_LOST` | 0x7718 |
| `CODE_SEARCH_WON` | 0x775E |
| `CODE_SETUP_GAME` | 0x2738 |
| `CODE_SIGN` | 0xA520 |
| `CODE_START_POS` | 0x2814 |
| `CODE_STILLGAME` | 0x118B8 |
| `CODE_TOWN` | 0xAE1E |
| `CONTINENT_ENTRY_DIR` | 0x2A9B3 |
| `CONTINENT_ENTRY_X` | 0x2A9AB |
| `CONTINENT_ENTRY_Y` | 0x2A9AF |
| `DIFFICULTY_DAYS` | 0x2A5B0 |
| `FREE_ROM` | 0x7FA7C, 0x7FFFF |
| `MAP_H` | 0x40 |
| `MAP_POOL_SLOT1` | 0x80000 |
| `MAP_RAM` | 0xFF9C52 |
| `MAP_ROM` | 0x1AA8E |
| `MAP_SIZE` | 0x1000 |
| `MAP_W` | 0x40 |
| `POOL_HEADER` | 0x80000 |
| `POOL_MAPS` | 0x81000 |
| `RAM_ARMY_COUNTS` | 0xFFF7CA |
| `RAM_ARMY_TYPES` | 0xFFF50E |
| `RAM_ARTIFACTS` | 0xFFE7C6 |
| `RAM_BATTLE_COUNT` | 0xFFE644 |
| `RAM_BATTLE_SIDE` | 0xFFE66C |
| `RAM_BATTLE_TYPE` | 0xFFE630 |
| `RAM_BOAT_CONTINENT` | 0xFFE81C |
| `RAM_BOAT_X` | 0xFFE818 |
| `RAM_BOAT_Y` | 0xFFE81A |
| `RAM_CASTLE_OCCUPANT` | 0xFFE858 |
| `RAM_CASTLE_VISITED` | 0xFFE872 |
| `RAM_CLASS` | 0xFFE7AC |
| `RAM_CONTINENT` | 0xFFE7FA |
| `RAM_CONTINENT_MAPS` | 0xFFE7CE |
| `RAM_CONTRACT` | 0xFFE7E8 |
| `RAM_DAYS_LEFT` | 0xFFFF3C |
| `RAM_DEMO` | 0xFFE56E |
| `RAM_DIFFICULTY` | 0xFFE7F2 |
| `RAM_FRAME_COUNTER` | 0xFFE4EA |
| `RAM_FREE` | 0xFF5624, 0xFF8311 |
| `RAM_GOLD` | 0xFFFF50 |
| `RAM_HERO_X` | 0xFFE800 |
| `RAM_HERO_Y` | 0xFFE802 |
| `RAM_MAP_CHEST_X` | 0xFFF12E |
| `RAM_MAP_CHEST_Y` | 0xFFF132 |
| `RAM_MAP_FORCE` | 0xFF5628 |
| `RAM_MAP_IDX` | 0xFF5624 |
| `RAM_MAP_SLOT` | 0xFF5624 |
| `RAM_MONSTER_X` | 0xFFF14E |
| `RAM_MONSTER_Y` | 0xFFF1EE |
| `RAM_ORB_X` | 0xFFF136 |
| `RAM_ORB_Y` | 0xFFF13A |
| `RAM_OVERWORLD` | 0xFFE472 |
| `RAM_OVERWORLD_MENU` | 0xFFE51A |
| `RAM_PRANDOM_STATE` | 0xFFFF40 |
| `RAM_RANDOM_STATE` | 0xFFFF46 |
| `RAM_SCEPTRE` | 0xFFE8A6, 0xFFE8A8, 0xFFE8AA |
| `RAM_SIEGE_WEAPONS` | 0xFFE7E6 |
| `RAM_TOWN_VISITED` | 0xFFE88C |
| `RAM_TRAVEL_MODE` | 0xFFE5B6 |
| `RAM_VILLAINS_CAUGHT` | 0xFFE7B4 |
| `RAM_WORLD_SEED` | 0xFFFF3E |
| `SELECT4_ORG` | 0x7FA80 |
| `SELECTOR_HOOK` | 0x275A |
| `SELECTOR_ORG` | 0x7FA80 |
| `SIGNS_PER_CONTINENT` | 0x16 |
| `SIGN_LINE_LEN` | 0x1D |
| `SIGN_TEXT` | 0x20EED |
| `TILE_GRASS` | 0x0 |
| `TILE_WATER` | 0x20 |
| `TOWNGATE_X` | 0x2AA42 |
| `TOWNGATE_Y` | 0x2AA5C |
| `TOWN_LETTER_TO_CASTLE` | 0x2AA90 |
| `TOWN_X` | 0x2A4F8 |
| `TOWN_Y` | 0x2A512 |
<!-- END generated:offsets -->
