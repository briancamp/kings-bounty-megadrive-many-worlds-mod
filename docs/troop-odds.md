# Troop odds: are rare wandering-army troops more common on generated maps?

Question: on a generated Continentia the rock thrower (Giants) can seem to turn up more often than on the original.
Do generated spot positions change which troops the wandering armies get?

**Answer: no.** Troop types and counts depend only on the continent and the game's random number generator; an
army's position, the terrain and the slot order play no part. A generated map with the same number of army spots
(every generator keeps all 35 Continentia spots, at their original coordinates) cannot change the odds, and neither
could a map whose spots sit elsewhere. Measured in MAME: Giants are in 1.18 % of Continentia armies on the original ROM,
1.25 % on a ROM with a generated Continentia (13,400 armies each, p = 0.59) and 1.05 % on that map with all 35 army
spots moved to other grass tiles (13,300 armies, p = 0.32), against 1.1 % predicted. That is about 0.4 Giant armies per game, at least one in
about a third of games, on the original and the generated maps alike.

## How the game picks troops (static analysis of the original ROM)

At a new game (`SetupGame` 0x2738) the game scans each continent's map row by row, starting from row 0. Every army-spot
tile (raw 0x91) becomes the next wandering-army slot; it stores x/y, nothing else about the place. Each army gets
3 stacks (p 2/3), 4 (2/9) or 5 (1/9), of distinct troop types. Each type is drawn by `RndType2(c)` (0x16AEC):

- a column 0..2 (`Random(11) >> 2`);
- a tier from `Random(100)` against per-continent thresholds;
- the type is table[tier][column].

The count comes from `RndMon(c, t)` (0x16C20): base + `Random(base/8)` + `Random(2)`. `Random(n)` (0x13B0C) mixes
the VDP H/V counter and the frame counter. Tier odds per continent (tiers 0-4, %):

- Continentia 59 / 30 / 10 / 0.9 / 0
- Forestria 19 / 50 / 25 / 5 / 0.9
- Archipelia 9 / 10 / 30 / 40 / 10.9
- Saharia 2 / 3 / 4 / 30 / 61

Giants (troop 22) sit in tier 3, which is 0.9 % of draws on Continentia.

The only map property that matters is the **number** of army spots per continent. More spots mean more armies, and
more than 35 would overrun the slot arrays, because the scan has no bound check. A battle won clears the slot; there
is no respawn.

Addresses: `SetupGame` 0x2738 (the spot scan), `RndType2` 0x16AEC (type), `RndMon` 0x16C20 (count), `Random` 0x13B0C;
RAM: troop types `$FFF50E`, counts `$FFF7CA` (5 stacks per army slot).

## Measurement (MAME)

A one-off probe (a MAME Lua script run headless; not kept in this repository) ran about 400 games on each of
three ROMs. It boots to the title screen and saves a state. For each game it presses
Start on a varied frame, waits for the first overworld frame, and dumps the troop arrays (`$FFF50E` types,
`$FFF7CA` counts). The three ROMs are:

- the original;
- the original with the boot integrity check off;
- the second one with Continentia replaced by a generated map (art generator, seed 1, 35 army spots). The integrity sum
  covers the map data, so this ROM needs the check off.

A second run, on a copy of that map whose 35 army spots were moved to 35 other grass tiles (none at an original spot),
tests positions directly: the troop scan reads spots in row order, so moved spots also change which slot each army gets.

| ROM | Continent | Armies | Giants armies % (95 % CI) | Predicted | Stacks 3/4/5 % |
|---|---|---|---|---|---|
| original | Continentia | 13,370 | 1.18 (1.01-1.38) | 1.1 | 66.2 / 22.7 / 11.1 |
| generated Continentia | Continentia | 13,405 | 1.25 (1.08-1.46) | 1.1 | 66.2 / 22.6 / 11.1 |
| generated, spots moved | Continentia | 13,300 | 1.05 (0.89-1.24) | 1.1 | 67.0 / 22.0 / 11.0 |
| original | Forestria | 10,314 | 5.36 (4.94-5.81) | 5.6 | 66.1 / 22.7 / 11.1 |
| original | Archipelia | 3,820 | 37.5 (36.0-39.0) | 36.7 | 65.8 / 22.4 / 11.8 |
| original | Saharia | 5,730 | 32.8 (31.6-34.0) | 32.7 | 66.7 / 22.0 / 11.3 |

- **Games:** 382 games on the original ROM and 383 on the generated one; every dump is distinct.
- **Original against generated Continentia:** two-proportion z = -0.53, p = 0.59, so there is no difference. Original
  against the moved spots: z = 1.00, p = 0.32 (380 games), no difference either.
- **Giants as the map icon** on Continentia: 0.96 %, against 0.90 % predicted. The icon is the stack with the most hit
  points.
- **Open point, troop names:** the tally counts troop ids 0x0F and 0x18 as "Zombies" and "Demons", the names the
  static notes gave the never-used table column 3. Both ids occur, at the rates the static analysis predicts for types
  it gave other names: 0x18 is in 57 % of Saharia armies, which matches Saharia's top tier. So the id-to-name mapping of a few table entries is
  inconsistent between the notes and the tally. This does not touch the Giants answer: the Giants rates (id 22) match
  the predictions on all four continents, and those predictions come from the same id tables.
