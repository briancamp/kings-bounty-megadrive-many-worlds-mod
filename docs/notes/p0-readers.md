# P0 readers: every map / table / RAM-map reader, its feature and its P4 verdict

Inputs: `docs/notes/readers.tsv` (built during the engine survey from the reader traces of the feature tours below and a
static reference scan; those survey tools are not part of this repository), the listing `build/disasm/full.txt`
(regenerate with `python3 tools/listing.py`). Regions: map ROM 0x1AA8E-0x1EA8D, table block
0x2A4F8-0x2AAA9, RAM map $FF9C52-$FFDC51. **MEASURED** = trace or RAM peek; **STATIC** = read from code.

Verdicts for P4 (pool maps): **redirect** = reads the original ROM maps or per-map data a pool map changes;
**ok** = works on whatever is in the RAM map; **check** = assumes original layout or coordinates (fine only while
towns, castles, docks and the start valley keep their original places, as decisions.md allows).

## 1. Coverage gaps closed (task A)

All MEASURED with the survey's reader tracer and function-hit logger on scripted tours `tour-gaps-NAME` (not kept in this repository).

| Feature | Steps / tag | What it needed | Evidence |
|---|---|---|---|
| Boat rental in a town | `tour-gaps-boat` / `boat-rent` | Town of Fjord (town 22, Continentia 46,35); menu row 2 "Rent boat". Rental code 0xB2EA: only if no boat (`-$1af6` = $FFE81C = FF; a second rent cancels it, 0xB394); costs 500 (100 with the artifact flag `-$1b49`, 0xB2FE); boat placed at dock 0x2A548[town], 0x2A562[town] = 47,36 | $FFE81C FF -> 00, boat 47,36, gold 7500 -> 7000; hits `Town`, `SubtractGold`, `PlotGold`; table reads 0xB342/0xB34C |
| Board by walking onto it | `boat-board-rent` | walk 47,35 -> Up; Validmove 0x4AE4 sets mode 1 | $FFE5B6 = 1 at 47,38 (walk overshot the dock tile, still on water) |
| Sail, land | `boat-sail-rent`, `boat-land-rent` | sail along y=38, walk Right onto land | $FFE5B6 = 0, hero 52,38, boat left at 50,38 (= previous tile, Validmove 0x4B48). A wandering army met at the landing tile started a battle (`Battle` hit in `boat-land-rent`) |
| Castle Gate teleports | `tour-gaps-gates` / `gate-castle` | TCGate(0) 0x17F34 lists castles with `-$1aa0[i]` = $FFE872+i set (i<26); none -> ErrMs (what tour-spells hit). Poke $FFE872 = 1 (castle 0). Destination 0x2A8EC[i], 0x2A907[i]-1, continent 0x2AA28[i] (0x182B0-0x182EA). Clear the 40 continent-0 armies first (a battle interrupted the first run) | hero 30,26 continent 0 (castle 0 = 30,27); reads 0x182BC/0x182D2/0x182EA |
| Town Gate teleports | `gate-town` | TCGate(1) 0x17EF6 lists towns with `-$1a86[0x2AA90[i]]` = $FFE88C+j set; poke $FFE88F (town 3, first in the 0x2AA90 order). Destination 0x2AA42/0x2AA5C/0x2AA76[j] (0x1825E-0x182A6). In boat mode the boat is parked first (0x18222) | hero 35,23 continent 1 = table entry 3; reads 0x1826E-0x182A6 |
| Wandering army walks to the hero | `tour-gaps-battle` / `wander-approach` | hero teleported to 30,6 on Continentia, 3 tiles from slot 1 (33,6) with 0x00 tiles between | slot 1 x $FFF14F 33 -> 31, slot 0 x $FFF14E 26 -> 28 within 120 frames; `Wanderi` hit |
| Battle started by collision | `wander-approach` | just wait | $FFE472 = 0 by frame +240; hits `Battle`, `Combat`, `BCheckControl` in that tag |
| Defeat / give up -> 11,5 | `battle-giveup`, `defeat-return` | combat menu `Comenu` 0x1295E opens on pad bit 0x10 = **B** (0x1229C; A and C act on the unit); last row "Give up", confirm row 2. Result byte `-$16(a6)` = 0 -> 0xEEB8 / 0xF520: x,y = 11,5, previous = 11,5, continent 0, boat removed (`-$1af6` = FF) | hero 11,5 continent 0, $FFE81C = FF; hits `Comenu`, `Sortenc`, `DisGrace` |

Not reached: `Damage` (no unit attacked; any melee or shot will do: callers 0x10878/0x10DAA), `Showpassword`
(the tour's `menu 10` ended in `Inputnum`, not `Quit`; needs a look at the menu), `GetCode` 0x2532 (needs a valid
password typed at the title, not attempted), `Sadjust`, `RndType1` (unreachable, see 2).

## 2. Static references that no trace hit (task B)

* **CreateCode 0x199E** `move.l #$1e000,-(a7)`: **not a map pointer.** It is the 3rd argument of `Input` 0x14172,
  a bit mask of selectable menu rows (0x14198: `1 << row & mask`); 0x1E000 = rows 13-16, the 4-row
  **difficulty** menu. Result - 13 -> `-$1b20` ($FFE4E0). Verdict ok.
* **Sadjust 0x891C / 0x8940** `#$1c000`: same thing, row mask 14-16 for `Input2`/`Input` (sound/controls
  adjust screen). Verdict ok.
* **SetupGame 0x275A** `move.l #$1aa8e,(a7)`: source of `memcpy($1AA8E, $FF9C52, $4000)` via `jsr $96(a5)` ->
  0x18F2A; the byte loop is 0x18F46. Runs at every new game and every password restore (GetCode -> SetupGame).
  Verdict **redirect** (the only one).
* **Showpassword 0x7A0A**: for k = 0..3 counts tiles 0x0B (chests) in continent k of the RAM map (0x79F4-0x7A32)
  and stores min(count/2, 15) in the password record (+$1A+2k). GetCode 0x24C6 restores it x2 into `-$54c[k]`
  ($FFFDC6); SetupGame 0x3660-0x36CC then clears random chests until that many are left. Verdict ok (and dead once
  the password goes).
* **GetCode 0x2532**: loads pointer 0x2A992 (21 bytes 11 10 0e 0e 06 07 ...) into a local, next to text 0x22FD4;
  used after the 23-character decode loop. Not decoded; password-only. Verdict ok (removed with the password).
* **Damage 0x124AC**: per-troop table 0x2A823 (25 bytes, one per troop type). Battle only. Verdict ok.
* **RndType1 0x16B92**: table 0x2A754. **Dead code**: no `jsr/bsr` to 0x16B8A anywhere, no jump-table slot, no
  stored pointer (byte search of the whole ROM). Verdict ok.

**Map-ROM readers, exhaustive search** (STATIC, reproduce with the snippet in section 5): every instruction with an
immediate, absolute-long or pc-relative operand in 0x1AA8E-0x1EA8D, in named and unnamed code (0x200-0xA7A,
0x18B0A-...): only 0x199E, 0x275A, 0x891C, 0x8940. No absolute-word form can reach it; the 32-bit value 0x0001AA8E
appears once in the ROM (0x275C); 0x1BA8E/0x1CA8E/0x1DA8E appear nowhere; no jump-table slot points into it. All 79
other aligned longs that fall in the range are A5 displacements after a 0x0001 immediate (e.g. `1b7c 0001 e238`).
MEASURED: in every trace the map ROM is read only by 0x18F46 (memcpy, new game) and 0x7FA40 (boot checksum).
So P4 needs exactly one redirect: the source pointer at 0x275C (or a hook around the call at 0x2760) plus the
checksum, which is already disabled by the integrity patch.

## 3. Other answers

* **MakeBridge 0x17CF0(x, y, tile, msg)**: called 8 times by `Bridge` 0x17A56 with tile **9** (0x17B90-0x17C12,
  4 calls) or **8** (0x17C38-0x17CB4, 4 calls), by facing direction. Writes only if the target tile & 0x7F is water
  0x14..0x20 and 3 <= x,y <= 60 (0x17D36-0x17D78), else ErrMs 0x0D/0x0E/0x0F; write at 0x17DCA
  `move.b $13(a6),(a0,d0.l)`. So 8 and 9 are the two bridge orientations (passable by foot and boat, Validmove).
* **Seed choices in CreateCode**: `-$1b66` ($FFE49A) = **class** (start-menu entry 0-3; 4 = password; indexes the
  class tables 0x2A584/0x2A580 at 0x19F4/0x1A0A), `-$1b20` ($FFE4E0) = **difficulty** (0-3, indexes days table
  0x2A5B0 = 900/600/400/200 at 0x1AD6; strings "Easy 900", "Normal 600", "Impossible? 200" at 0x1EB4D). Seed =
  Random(0x400) + difficulty<<10 + class<<12.
* **`-$1da4` ($FFE56E) = attract/demo mode.** Set to 1 at boot (`InitKB` 0x13DE); cleared at 0x16F6 when a
  button (pad mask 0xF0) is pressed on the title (0x16BA-0x16C8). While set, `Intro` 0x1780 and `CreateCode`
  0x194E pick a random class and difficulty, `Play` 0x3C88 runs the self-playing demo (and jumps to 0x3F36 only
  when not in demo), and SetupGame skips the teleport caves (0x2CB4) and the orb (0x2DDE). Also tested at 0x41F6,
  0x520C, 0x5CAE. Normal games always have it 0.

## 4. Every function in readers.tsv

Format: function (pcs) - what it uses - trigger (trace: tag) - verdict.

Outside named functions (rows with function `?`, matched by pc):

* `?` **0x18F46** (maprom r, ramMap w) - memcpy byte loop of 0x18F2A; the map copy ROM 0x1AA8E -> $FF9C52 called
  from SetupGame 0x2760 (other memcpy calls copy graphics) - baseline.tsv: newgame - **redirect** (via its caller's
  pointer at 0x275C).
* `?` **0x7FA40** (maprom r, tables r) - boot integrity checksum summing the ROM (called from 0x302) - baseline.tsv:
  boot - ok (disabled by the base patch; it would also fail on any change).
* `?` **0x25C** (ramMap w) - boot RAM clear loop `move.l d0,-(a6)` - baseline.tsv: boot - ok.
* `?` **0x285BC** (ramMap w) - boot entry (jmp at 0x308 -> 0x28566): clears $FF9C1E.. (0x63E1 bytes) after the
  title wait, then sets pointers to 0x2A478.. - baseline.tsv: boot - ok.

Named functions:

* **CreateCode** (0x199E static; tables 0x1A02-0x1BE0) - row mask (not a map pointer); class/difficulty tables
  0x2A57C-0x2A5B0 - baseline.tsv: newgame - ok.
* **SetupGame** (0x275A; ramMap 0x2778-0x38F4; tables 0x2A1A-0x3006) - map copy source, bit-7 clear, sceptre,
  caves, orb, artifacts, monster slots, friendlies, chest removal; per-continent castle/villain tables 0x2A5F3-0x2A5FF,
  0x2AB44, dwelling tables 0x2A654/0x2A73C - baseline.tsv: newgame - **redirect** (0x275C) + check (castle lists
  per continent are original-layout data).
* **Sadjust** (0x891C, 0x8940 static) - menu row mask - not triggered (sound/control settings) - ok.
* **SetGenData** (0x3B14 w) - writes dwelling tiles 0x0C-0x0F into the RAM map - baseline.tsv: newgame - ok.
* **Play** (ramMap r 0x489E, 0x48DC; w 0x3F36/0x3F3C/0x3F42; tables 0x3FD6/0x3FF4 = 0x2A5B8/0x2A5C0 by
  difficulty) - per-frame tile reads around the hero (inferred), barrier tiles as absolute RAM bytes - baseline.tsv:
  newgame; tour-features.tsv: ev-dwelling0f - **check** (barrier coordinates (7,8), (17,7), (17,6) hard-coded).
* **Validmove** (0x4A62) - passability of the target tile - baseline.tsv: walk, boat-board-rent - ok.
* **CheckMove** (0x4BF8) - tile under the hero (castle-gate re-trigger flag) - baseline.tsv: start - ok.
* **Scrollit** (0x80B4) - castle gate 0x05 under the hero blocks moving north - baseline.tsv: walk - ok.
* **Events** (r 0xA310, w 0xA17C) - tile dispatch, sail-off limits - baseline.tsv: walk; probe-events.tsv: probe-0B
  - ok.
* **Quickmap** (0x14022) - draws the visible window from the RAM map - baseline.tsv: walk - ok.
* **Drawmap** (ramMap 0x60F2; tables 0x60FE/0x610C = 0x2A9B7 colours) - continent map screen - tour-features.tsv:
  menu-contmap; tour-orb.tsv: orb-pickup, orb-view (the map after the orb) - ok.
* **Flyland** (0x6828) - landing needs tile 0x00 - tour-sail.tsv: fly-land - ok.
* **Puzzle** (0x6E32) - puzzle picture drawn from the RAM map (sceptre area) - tour-features.tsv: menu-puzzle - ok.
* **Showpassword** (0x7A0A static) - counts chests 0x0B per continent - not triggered - ok (removed with password).
* **Sign** (0xA574) - counts 0x10 tiles up to the hero; text slot = continent*22 + count - tour-features.tsv:
  ev-sign - **check** (text table is ordered for the original sign order; rewrite planned).
* **Chest** (r/w 0xADDC, 0xA84A) - clears the chest tile; orb branch (0xA78E-0xA886) compares hero x,y with the
  per-continent orb spot $FFF136+c / $FFF13A+c (bytes; continent 0 = 36,39), sets visited flag `-$1b40[c]`, clears the
  tile and calls `Viewmap`(0,1) - tour-features.tsv: ev-chest; tour-orb.tsv: orb-pickup (orb message and map shown) - ok.
* **Gen** (ramMap r/w 0xBD1A; tables 0x2A7D8/0x2A80A) - dwellings, teleport caves, Archmage alcove literal
  (0,11,19) at 0xBC4A - tour-features.tsv: ev-archmage-alcove, ev-dwelling0c - **check** (alcove coordinates).
* **CastleDoor** (ramMap w 0xC350/0xC366; tables 0xC358/0xC36E/0xC3B2, 0xCB76-0xCC58) - finds the castle by hero
  position in 0x2A8EC/0x2A907, garrison and recruit tables 0x2A922-0x2A9A6, troop tables - tour-features.tsv:
  ev-castle-gate, ev-kings-castle; probe-events.tsv: probe-05 - **check** (castle coordinates).
* **Artifact** (r/w 0xDAB2) - clears the artifact tile - tour-features.tsv: ev-artifact12 - ok.
* **Battle** (ramMap 0xE4CA; tables 0xEB1C/0xEBF0, static 0xE38A/0xE396/0xEF48) - castle by position
  (0x2A8EC/0x2A907) for sieges, troop tables 0x2A5C8/0x2A80A/0x2A888, defeat return (11,5) at 0xEEB8/0xF526 -
  tour-combat.tsv: battle-start; tour-gaps-battle.tsv: wander-approach, battle-giveup - **check** (castle
  coordinates, start tile).
* **Join** (r/w 0x13116) - friendly army joins, tile cleared - tour-features.tsv: ev-artifact49 - ok.
* **Wanderi** (r 0x1587E-0x15B58, w 0x15400-0x15E54) - monster moves onto 0x00 only, writes 0x11 / clears 0 -
  tour-features.tsv: ev-chest; tour-gaps-battle.tsv: wander-approach - ok (the valley must stay sealed by
  non-0x00 tiles, see p0-static.md section 1).
* **MakeBridge** (r 0x17D32, w 0x17DCA) - writes bridge tile 8 or 9 on water - tour-spells.tsv: spell-bridge - ok.
* **GetCode** (0x2532 static) - password decode table 0x2A992 - not triggered - ok (removed with password).
* **Eicon** (0x3BAA/0x3C08) - troop icon table 0x2A80A - baseline.tsv: newgame; tour-gaps-battle.tsv:
  battle-giveup - ok.
* **Viewarmy** (0x503C-0x51CC) - troop stat tables 0x2A80A-0x2A888 - tour-features.tsv: menu-army - ok.
* **CheckMorale** (0x8586-0x85EA) - morale groups 0x2A8BA/0x2A8D3 - tour-features.tsv: menu-army - ok.
* **CheckControl** (0x8648) - troop table 0x2A80A - tour-features.tsv: menu-army - ok.
* **BCheckControl** (0x126E2) - troop table 0x2A80A - tour-combat.tsv: battle-start - ok.
* **Endofweek** (0x951A/0x97F4) - days 0x2A5B0, weekly cost 0x2A888 - tour-week.tsv: week-1 - ok.
* **Town** (0xAE96/0xAEAC/0xAF1A, 0xB342/0xB34C) - finds the town by hero position in 0x2A4F8/0x2A512, prices
  0x2A52C, spell tables 0x2A5C8/0x2A5D9, dock 0x2A548/0x2A562 - tour-town.tsv: ev-town; tour-gaps-boat.tsv:
  boat-rent - **check** (town and dock coordinates; the dock must be water on a pool map).
* **ShowContract** (0xB7AE) - villain's castle continent 0x2AA28 - tour-town.tsv: ev-town - ok.
* **Sailnext** (0xE130/0xE144/0xE158) - arrival x/y/direction 0x2A9AB/0x2A9AF/0x2A9B3 - tour-sail.tsv: sail-to-0..3
  - **check** (arrival tile must be water reachable from that edge).
* **Damage** (0x124AC static) - per-troop table 0x2A823 - not triggered (no attack in the tours) - ok.
* **PrintAmount** (0x16810/0x1683C) - troop name tables 0x2A7C8/0x2A7D2 - tour-features.tsv: ev-artifact49 - ok.
* **FillCastle** (0x16A30/0x16A98) - castle garrison roll 0x2A6FE - baseline.tsv: newgame - ok.
* **RndType2** (0x16B44-0x16B70) - army roll tables 0x2A718/0x2A728 - baseline.tsv: newgame - ok.
* **RndType1** (0x16B92 static) - 0x2A754; dead code - never - ok.
* **RndMon** (0x16C46) - monster table 0x2A763 - baseline.tsv: newgame - ok.
* **TCGate** (0x17F12-0x182EA) - town list order 0x2AA90, town x/y/continent 0x2AA42/0x2AA5C/0x2AA76, castle
  x/y/continent 0x2A8EC/0x2A907/0x2AA28 - tour-spells.tsv: spell-towngate (ErrMs); tour-gaps-gates.tsv: gate-castle,
  gate-town - **check** (lands in front of original castles and at original towns).
* **InstantArmy** (0x183C6) - per-continent troop 0x2AA18 - tour-spells.tsv: spell-instantarmy - ok.

## 5. Reproduce

The traces came from survey tools that are not part of this repository. The static part can be redone from the
listing (`python3 tools/listing.py`, needs `capstone`): a map-ROM operand scan over the code (skipping the map data
itself, 0x1A000-0x1EFFF)

    python3 - <<'EOF'
    import re
    for l in open('build/disasm/full.txt'):
      if l.startswith(';') or not l.strip() or l[:2] == '01' and l[2] in 'abcdeABCDE': continue
      for m in re.finditer(r'(#)?\$([0-9a-f]+)(\.l|\(pc\))?', l[29:]):
        if 0x1aa8e <= int(m.group(2), 16) < 0x1ea8e and (m.group(1) or m.group(3)): print(l.rstrip())
    EOF

Open: what Play 0x489E/0x48DC read exactly (inferred: tiles near the hero); 0x2A992 and the castle tables
0x2A922-0x2A9A6 not decoded; `menu 10` path to Showpassword; Damage and GetCode still untraced.
