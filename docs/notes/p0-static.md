# P0 static survey: movement, events, RNG, arrival, password, signs, free ROM

All claims are **STATIC** (read from code) unless marked **MEASURED**. Nothing here was run in MAME except where a
RAM dump already in `build/mame/ram_orig.bin` (new game, Knight, before moving) is cited.

Reproduce any listing with `python3 tools/disasm.py START LEN` (hex). The full annotated listing lives in
`build/disasm/full.txt` (not committed); it is split at function boundaries and every `jsr` is labelled.

## 0. Key discovery: the ROM carries MacsBug function names

Every function ends `unlk a6; rts` followed by a MacsBug symbol (`0x80|len`, name), e.g. `Prandom` at 0x13B02.
142 names were recovered (`build/disasm/names.txt`, `build/disasm/functions.txt` = start-end name).
Function start = the `link a6` after the previous name. The A5 "jump table" at 0x312+6k (`jmp abs.l`) serves both
as a call table (`jsr $90(a5)` -> 0x3A2 -> `jmp $13A78`) and as a pointer table (`move.l $284(a5),..` reads the
4-byte operand of the entry at 0x594, i.e. a string address). Table dump: `build/disasm/jumptable.txt`.

Useful RAM (A5 = $000312; address = $FF0312 + d16 wrapped): continent `-$1b18` = $FFE7FA, hero x `-$1b12` =
$FFE800, hero y `-$1b10` = $FFE802, candidate x/y `-$1b16/-$1b14` = $FFE7FC/$FFE7FE, previous x/y `-$1b06/-$1b04`
= $FFE80C/$FFE80E, travel mode `-$1d5c` = $FFE5B6 (0 foot, 1 boat, 2 flying), boat continent/x/y
`-$1af6/-$1afa/-$1af8` = $FFE81C/$FFE818/$FFE81A (-1 = no boat). MEASURED in `ram_orig.bin`: $FFE7FA=0,
$FFE800=11, $FFE802=5, $FFE5B6=0.

## 1. Movement and passability

**Hero, all modes** (STATIC). `Scrollit` 0x7F82-0x82DC takes a direction bitmask (8 = x+1, 4 = x-1, 1 = y+1,
2 = y-1), advances sub-tile pixel counters `-$1b0e` (0..5) / `-$1b0c` (0..4), and when a tile boundary is crossed
calls `Validmove` 0x4A18 (at 0x81C8; then per axis at 0x81F2 and 0x827C so a blocked diagonal slides). Return 0 =
allowed: the new tile is committed at 0x82C2 (`move.b -$1b16(a5),-$1b12(a5)`). Moving north (bit 1) is skipped
while standing on a castle gate 0x05 unless flying (0x80B8-0x80C8). `Validmovex/Validmovey` 0x4950/0x499E have
no callers.

`Validmove` 0x4A18 reads tile t at (continent, -$1b16, -$1b14); off-map gives t = 0x48 (0x4A96).

| Check (address) | Rule |
|---|---|
| 0x4A24 | mode 2 (flying): always allowed, no tile test, no bounds test |
| 0x4A98-0x4ADE | blocked in every non-flying mode: t in 2..7 except 5 (castle body), 0x21..0x2D (woods), 0x3B..0x47 (mountains) |
| 0x4AE4-0x4B2E | foot: target = boat position -> mode becomes 1 (board), allowed |
| 0x4B30-0x4B46 | foot: 0x14..0x20 (water) blocked; everything else allowed (grass 0, castle gate 5, 8, 9, objects 0x0A-0x13, desert 0x2E-0x3A, 0x48+) |
| 0x4B48-0x4BA8 | boat: water 0x14..0x20, 0x48 (off map), 8 and 9 allowed and stay on boat; any other passable tile = disembark: boat left at previous tile (-$1b06,-$1b04), mode 0 |

So desert next to water is a legal disembark tile but the boat cannot sail onto it (the DOS "boat crosses desert"
trick does not apply here; needs an in-game check). Tiles 8 and 9 are passable by boat and foot (bridges?
`MakeBridge` 0x17CF0 not read yet).

**Flying** (STATIC): `Flyland` 0x67E0: landing (mode 2 -> 0) only if the tile under the hero is 0x00 and inside
0..63 (`move.b (a0,d0.l),d6; bne $68c8` at 0x6828-0x6830), else sound 3. Take-off (0x68D6..) requires mode 0 and
checks every army slot `-$1b28[i]` (troop type >= 0x14, i.e. flyers; needs check).

**Wandering monsters** (STATIC). Data: per continent 40 slots (`k*0x28+i`): tile x `-$11c4` = $FFF14E, y `-$1124`
= $FFF1EE, pixel offsets `-$1084`/`-$fe4`, army `-$f44`; x = 0x7F means empty. Slots 0..34 come from 0x11 tiles
(scan in `SetupGame` 0x31AE-0x353C, after `andi.b #$7f` turned ROM 0x91 into 0x11); slots 35..39 are the 5
friendly armies placed on reward spots (0x3546-0x3626, tile set to 0x11 at 0x35FC). MEASURED: Continentia slots
in `ram_orig.bin` = 35 spawn spots + 5 friendlies, none at the barrier tiles.
`Wanderi` 0x153EC-0x15E94 moves a monster only while it is within 4 tiles of the hero (0x1547C-0x154C2) and only
onto a tile whose value is **exactly 0x00**: tests at 0x1587E (diagonal), 0x159CC (y only), 0x15AF8 (x only), each
`move.b (a0,d0.l),d1; bne`. On a move it clears the old tile to 0 and writes 0x11 to the new one (0x1597A,
0x15AA8, 0x15BD4). `Wander` 0x15E9E only animates sprites.

**King's valley barrier** (STATIC + MEASURED). The ROM 0x80 tiles become 0x00 in the bit-7 loop (0x2778); then
`Play` 0x3C7A writes 0x11 to three absolute RAM bytes every time play starts (new game or password): at 0x3F36,
0x3F3C and 0x3F42, to `$FF9E59` = Continentia (7,8), `$FF9E23` = (17,7) and `$FF9DE3` = (17,6).

These 0x11 tiles have no monster slot, so the hero walks through them (Validmove allows 0x11; Events only fights
monsters found in the slot arrays), while monsters, which only enter 0x00, cannot. MEASURED: all three are 0x11
in `ram_orig.bin`. Consequence for generated maps: the valley must be closed by non-0x00 terrain everywhere except
these three coordinates, or `Play` must be patched to write the new map's plug tiles. Any 0x00 tile path into the
valley lets monsters in. A monster whose slot ever leaves its tile frees it to 0x00 (fine, the barrier tiles are
never slot tiles). In-game check wanted: monster chasing the hero at the valley mouth.

Reproduce: `tools/disasm.py 4A18 1A0`, `tools/disasm.py 7F82 360`, `tools/disasm.py 15840 400`,
`tools/disasm.py 3EF0 60`, `tools/disasm.py 67E0 100`.

## 2. Event dispatch

`Play` 0x491C calls `CheckMove` 0x4BC0, which clears the re-trigger flag `-$1d5a` ($FFE5B8) when the hero has left
a castle gate, then calls `Events` 0xA014-0xA516 (STATIC):

1. Off-map (x or y outside -2..65) in a boat -> `Sailnext` 0xDFE4 (0xA076). Off by one tile -> position restored.
2. Not on foot (mode != 0) -> return (0xA104): boats and flyers trigger nothing.
3. Army collision 0xA158-0xA2D4: loop over the 40 slots of this continent; pixel-distance test; slot >= 35 ->
   `Join` (friendly army, 0xA29C); else `Battle(0,0,slot)` 0xA2B0. Tile 0x11 itself is never dispatched.
4. If `-$1d5a` is set, return. Tile 0x05 -> `CastleDoor` 0xC318 (0xA336), sets `-$1d5a`.
5. Other tiles fire only mid-tile (sub-x not 0/5 and sub-y not 0/4, 0xA35A-0xA38E). Switch at 0xA392
   (`subi.b #$a,d0; beq ..` chain): 0x0A `Town` 0xAE1E; 0x0B `Chest` 0xA678; 0x0C..0x0F `Gen(0..3)` 0xB9C2
   (dwellings; `Gen(2)` also handles teleport caves and the Archmage alcove, see 5); 0x10 `Sign` 0xA520;
   0x12, 0x13 `Artifact(0,1)` 0xD8FE; 0x49..0x4E `Artifact(2..7)`. Anything else: nothing.

Teleport caves (STATIC): `Gen` 0xB9F6-0xBAD8: if the type is 2 and the hero stands on cave A or B of this
continent (`-$11d4[2k]`/`-$11cc[2k]` = x/y pairs at $FFF13E/$FFF146) he is moved to the other one.

Reproduce: `tools/disasm.py A014 500`, `tools/disasm.py B9C2 120`.

## 3. Random numbers and new-game seed

Two generators (STATIC):

* `Prandom(n)` 0x13A78 (A5 slot `$90`): three 16-bit words `-$3d2/-$3d0/-$3ce` = $FFFF40/$FFFF42/$FFFF44,
  shift/xor/add, result `d7 % n` via the divide helper at `$38a(a5)`. Fully deterministic.
* `Random(n)` 0x13B0C (A5 slot `$0`): state `-$3cc/-$3ca/-$3c8` = $FFFF46/48/4A, mixed every call with the VDP
  H/V counter (pointer `-$1e42` = $C00008, set at 0x10FA) and the frame counter `-$1e28` = $FFE4EA (incremented
  by the VBlank handler at 0x2A088). Not reproducible.

Seed path: `Intro` 0x1874-0x1898: if the chosen entry `-$1b66` == 4 (password) -> `GetCode` 0x1C54, else
`CreateCode` 0x18AE; then `SetupGame` 0x2738. `CreateCode` 0x1AF2-0x1B1E sets the 16-bit world seed
`-$3d4` ($FFFF3E) = `Random(0x400) + (-$1b20 << 10) + (-$1b66 << 12)` (10 random bits + two 2-bit menu choices,
probably difficulty and class: needs check). `GetCode` restores it from the password at 0x2392-0x23B8.
`SetupGame` 0x2794-0x27D4 seeds Prandom from it: s0 = seed ^ (seed << 6), s1 = (seed & $53C6) + $C576,
s2 = (seed & $AC39) + $B4BF.

New-game calls (all in `SetupGame` 0x2738-0x3946):

| What | Where | Generator |
|---|---|---|
| map copy, clear bit 7 | 0x2760 (memcpy 0x18F2A), 0x2778 | - |
| start (11,5) Continentia, boat none | 0x2814-0x2830 | - |
| sceptre continent, then x,y = Prandom(64) until tile == 0x00 | 0x28DE-0x2966 | Prandom |
| villain -> castle `-$1af2[26]` ($FFE820) | 0x2992-0x2A0E, 0x2AA4 (per-continent tables 0x2A5F3 villains 6/4/4/3, 0x2A5F7 castles 11/6/6/3, 0x2A5FB first castle 0/11/17/23, 0x2AB44 castles by continent) | Prandom |
| castle garrisons? | 0x2B56-0x2B98 | Random |
| per continent: list reward spots (0x0B) in `-$3be` ($FFFF54) | 0x2C56-0x2CB0 | - |
| 2 teleport caves (tile 0x0E) if `-$1da4` == 0 | 0x2CC4, 0x2D2E | Prandom via `GetMapCord` 0x3952 |
| continent map spot (not on Saharia) `-$11e4/-$11e0` | 0x2DA4 | Prandom |
| orb spot `-$11dc/-$11d8` if `-$1da4` == 0 | 0x2DEC | Prandom |
| 2 artifacts, tiles from 0x2AB02 (0x12,0x13,0x49..0x4E) | 0x2E2C, 0x2E6E | Prandom |
| chest contents | 0x2F6A-0x2FA6 | Random |
| dwellings via `SetGenData` 0x39FE (tables 0x2A73C, 0x2AB0A, 0x2AB0E, 0x2AB12, 0x2AB2B) | 0x2FDE-0x30DE | Prandom |
| monster slots from 0x11 tiles, armies `RndType1/2`, `RndMon` | 0x31AE-0x353C | Random |
| 5 friendly armies on reward spots | 0x3546-0x3626 | Prandom |
| some leftover reward spots cleared to 0x00 | 0x3686-0x36CC (`GetMapCord2` 0x39A8) | Random |
| 26 x Prandom(25) into `-$1ad8` (town spells?) | 0x36E2-0x3704 | Prandom |
| castles without villain -> `FillCastle` | 0x386C-0x3898 | - |

So the world layout (sceptre, caves, orb, map, artifacts, dwellings, friendlies, villains) is a pure function of
the 16-bit seed; armies, chest contents and leftover-chest removal are not. The golden-equivalence test can pin the
seed by writing $FFFF3E (and must also pin `Random`, e.g. by fixed frame timing). `-$1da4` ($FFE56E) gates caves
and orb: set to 1 at 0x13DE (`InitKB`), cleared at 0x16F6 and tested at 0x1780 (`Intro`); meaning unknown, needs check.

Reproduce: `tools/disasm.py 13A78 150`, `tools/disasm.py 1AF2 30`, `tools/disasm.py 2738 1220`.

## 4. Continent arrival

`Sailnext` 0xDFE4-0xE196 (STATIC): menu of owned continents (`-$1b44[k]`), then for a different continent k:
x = byte[0x2A9AB + k], **y = byte[0x2A9AF + k]**, sail-direction flags = byte[0x2A9B3 + k], then `Newmapsail`
0x13D24. Values: x = 11, 1, 14, 9; y = 1, 37, 63, 1; dir = 1, 8, 2, 1 (1 = north, 8 = east, 2 = south, as in
Scrollit). Choosing the current continent bounces the boat back one tile (0xE0BA-0xE11A). Arrival is always by
boat; the arrival tile must be water reachable from the map edge in that direction (needs check in game).

Reproduce: `tools/disasm.py DFE4 1B4`; bytes `0x2A9AB..0x2A9B6`.

## 5. Hard-coded coordinates

Found by scanning every literal compare/assignment on hero x/y/continent (STATIC):

| Address | Function | Literal |
|---|---|---|
| 0x2818-0x2830 | SetupGame | start (11,5), also previous-pos (11,5), continent 0 |
| 0x9DF0-0x9E0A | DisGrace | back to (11,5) Continentia |
| 0xEEB8-0xEECE, 0xF526-0xF532 | Battle | defeat: back to (11,5) |
| 0xBC4A-0xBC70 | Gen | Archmage alcove: continent 0 and x == 11 and y == 19 |
| 0x3F36-0x3F42 | Play | barrier tiles (7,8), (17,7), (17,6) as absolute RAM bytes |
| 0xA01C-0xA052 | Events | sail-off limits -2 / 65 |

The King's castle (11,7) is not a literal: it is entry 26 of the castle tables 0x2A8EC/0x2A907 (used by
`CastleDoor` 0xC338/0xC342, `Battle` 0xE38A, `TCGate` 0x182B0). Text also hard-codes "11,19" (strings at 0x230C1
and 0x24393). Other ROM tables referenced by code are listed with their users in section 9.

## 6. Password

* `CreateCode` 0x18AE-0x1C46: new game, picks the seed (section 3) and builds the code.
* `GetCode` 0x1C54-0x272E: title-screen entry and decode ("Enter Password and Press Start", "Invalid Password!"
  near 0x2419D; entry template "Password / ________" at 0x24007, A5 slot `$72`). Called from `Intro` 0x188E when
  the start menu returns 4.
* `Showpassword` 0x785A-0x7F72: display; called only by `Quit` 0x7826, which `Play` calls at 0x47FE for the last
  in-game menu item "Get password" (menu strings from 0x23B62: View your army ... Game controls, Get password;
  header "Password" at 0x23C76, A5 slot `$1d4`).

Removing the password: skip the `Intro` branch to `GetCode` and the `Play` menu entry calling `Quit`. Both STATIC.

## 7. Sign texts

`Sign` 0xA520-0xA66E (STATIC): scans the current continent row by row from y = 0 (x inner loop) counting 0x10
tiles until it reaches the hero's tile; index = continent * 22 + count (0xA5AA `muls.w #$16`). Text = two
29-byte NUL-padded lines at `ptr($284(a5)) + index*58` and `+29`; `ptr($284(a5))` = 0x20EED, header
`ptr($27e(a5))` = 0x20EE0 "A sign reads". Table from 0x20EED, 4 x 22 slots (last real text, slot 78, ends 0x220D2), Continentia 0-21, Forestria
22-42 (43 = "x" filler), Archipelia 44-59 (60-65 "x"), Saharia 66-78; slots past 78 run into other text. The
order of 0x10 tiles on a generated map decides which text shows, so rewriting the texts is a table patch at fixed
size (29 chars x 2 lines, max 22 signs per continent).

Reproduce: `tools/disasm.py A520 150`; bytes 0x20EE0..0x220D2.

## 8. Free ROM

Runs of 0xFF or 0x00 of 256 bytes or more in 0x200-0x7FFFF (STATIC scan):

| Range | Bytes | Note |
|---|---|---|
| 0x7FA7C-0x7FFFF | 1412 x 0xFF | after the integrity check (0x7FA2C..); outside its sum range; best candidate |
| 0x19062-0x19661 | ~1530 x 0x00 | **used**: 0x19062 and 0x19362 are code-referenced buffers |
| 0x68021, 0x6986A, 0x69E6A, 0x70431, 0x70D39, 0x71915, 0x7796B | 256-326 x 0x00 each | inside graphics data, assume used |

All must still be proven unread by a trace. The 4 MB budget (0x80000-0x3FFFFF) makes ROM space a non-issue; only
the small 0x7FA7C hole is needed if a hook must sit below 0x80000 (it need not: `jsr abs.l` reaches 4 MB).

## 9. Other per-continent ROM data met

| Offset | Content (STATIC; meaning inferred from use) | Users |
|---|---|---|
| 0x2A5F3 / 0x2A5F7 / 0x2A5FB / 0x2A5FF | villains 6,4,4,3 / castles 11,6,6,3 / first castle 0,11,17,23 / 0,11,1,3 (?) | SetupGame 0x2A18-0x2A44 |
| 0x2AB44 | 26 castle indexes grouped by continent | SetupGame 0x2A4A |
| 0x2AB02 | 8 artifact tiles 0x12,0x13,0x49..0x4E (2 per continent) | SetupGame 0x2C0C |
| 0x2AB0A / 0x2AB0E | 4,4,4,2 / 6,6,4,5 (dwelling counts?) | SetupGame 0x2C18/0x2C24 |
| 0x2A73C, 0x2AB12, 0x2AB2B | dwelling troop table, populations, dwelling tile 0x0C-0x0F per troop | SetupGame, SetGenData 0x3A18/0x3A22, Endofweek 0x999E |
| 0x2A718, 0x2A728, 0x2A754, 0x2A763 | monster army roll tables | RndType2 0x16AFA/0x16B04, RndType1 0x16B92, RndMon 0x16C2A |
| 0x2A9B7 | 170,170,221x6 (map draw colours?) | Drawmap 0x6058 |
| 0x2AB5E/0x2AB66, 0x2AB6E/0x2AB7F | puzzle piece grid positions (8 artifacts, 17 villains) | Puzzle 0x6A1E, Puzzlemini 0x185F6 |
| 0x2A992, 0x2A996, 0x2A9A6 | small tables used by CastleDoor/GetCode | not decoded |
| 0x1AA8E | the four maps (operand at 0x275C) | SetupGame 0x275A |

Orb / minimap: the orb spot is only stored (`-$11dc/-$11d8`); the reveal code (`Viewmap` 0x5D7C, `SetAutoMapping`
0x16C86) was not read.

## Open questions (need an in-game check or more reading)

1. Tiles 8 and 9 (boat-passable land) and what `MakeBridge` writes.
2. Meaning of `-$1b66`/`-$1b20` in the seed (class/difficulty?) and of `-$1da4` (disables caves and orb).
3. Whether a boat can cross desert (code says it cannot sail onto desert).
4. Monster behaviour at the barrier tiles and with 0x11 tiles left by killed monsters.
5. Which reward spots `GetMapCord2` clears (Random, so chest count varies per game).
