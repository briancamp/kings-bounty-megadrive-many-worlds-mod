# Intro screens: title picture and heroes picture

Design (from two mockups: "mock 11" for the title, "mock 09" for the heroes picture):
1. Title: a gold blackletter "Many Worlds Mod" under the logo (y 69-98), scepter 8 px lower. Everything else unchanged.
2. Heroes picture before Start: the hero-style top box (x 56-271, y 8-39) with "King's Bounty:" / "Many Worlds Mod" in
   the game's UI font. After Start, unchanged.

**Status:** built into the M1 pipeline (`kb/intro.py`, `asm/intro.s`, `assets/subtitle-many-worlds-mod.png`, step 4 of
`kb.m1.build_m1`). The title is pixel-identical to mock 11 (MEASURED: MAME snapshot vs the mock PNG, 0 px differ), and the
patch carries no original-ROM data (the title is built at run time from the game's own blobs). The hero-select screen after Start is pixel-identical to the
iteration-2 release. Before Start, the screen differs from mock 09 only in row 2: line 1 starts at x = 13,
because a 14-character line cannot be centred on whole cells. See "As built" below. The first half of this note is the
investigation that led there.

Labels: MEASURED = seen in MAME (command given); STATIC = read from the code.

## Reproduce

The gate check is `tools/gate_p4b.py --only i2` (check 8c, see "As built"). The investigation used throwaway scripts
that are not part of this repository: a VDP port trace in MAME from boot to just after Start, a decoder that renders a
picture from its ROM blobs (tiles, name table, palette; e.g. the title at 0x2EF20, 0x308DC, 0x30E24), a tile count for
the mock (88 cells, 87 unique new tiles) and a proof-of-concept ROM.

The throwaway LZSS decoder became `kb.intro.unlz`. It matches the 68000
routine. Every picture blob is consumed to exactly `csize + 8` bytes. The font blob 0x0B6E is consumed to `csize + 7`,
because its csize counts one byte past the stream (`tests/py/test_intro.py`).

## VDP layout in the intro (MEASURED, VDP port trace)

Registers are written at 0x0A04-0x0A48 (frame 866), and `Map64` 0x14128 writes reg 0x10 = 01:

| Reg | Value | Meaning |
|---|---|---|
| 0x0C | 0x81 | H40 (320 px) |
| 0x02 / 0x04 | 0x38 / 0x07 | plane A and plane B name tables both at VRAM 0xE000 |
| 0x03 | 0x34 | **window name table at 0xD000** |
| 0x11 / 0x12 | 0x00 / 0x1C | window covers rows 0-27 (the whole screen); plane A is never visible |
| 0x05 | 0x66 | sprite table 0xCC00 |
| 0x0D | 0x3C | H-scroll table 0xF000 (full-screen scroll, 4 bytes) |
| 0x10 | 0x01 | 64x32 planes (window rows are 64 cells = 128 bytes) |

- **The pictures are drawn on the WINDOW plane (0xD000).** The game's box, clear and print routines all write to it
  (base command 0x50000003 = VRAM 0xD000; offset = x*2 + y*128).
- **The UI font is VRAM tiles 0x780-0x7FB (0xF000-0xFF7F).** It is 124 tiles: LZSS blob ROM 0x0B6E, decompressed to
  `$FF0000` and DMA'd from `$FF0002` to 0xF000 by `MainCProgram` 0x1430-0x145A (trace frame 876: regs 13/14 = 0x07C1
  words, source 0xFF0002, command 7000 0083). It stays loaded for the whole game.

## Shared routines (STATIC; jump table `build/disasm/jumptable.txt`)

| A5 entry | Address | Arguments (C stack, caller pops) | What it does |
|---|---|---|---|
| `$c(a5)` | 0x18B0C | (src, dst) | **LZSS decompressor** (Okumura style: 4 KB ring buffer filled with spaces, r = 0xFEE, flag bit 1 = literal, else 12-bit offset + 4-bit length + 3). Blob = u32 csize, u32 dsize, stream. Only dsize is used. |
| `$6(a5)` | 0x18C46 | (src, vram, bytes) | DMA to VRAM (setup in 0x18BDA). 0x18C72 is the CRAM variant. |
| `$18(a5)` | 0x18CB6 | (x, y, str) | Prints a NUL- or 0xA5-terminated string on the window. Glyph = word table 0x18D26[c & 0x7F] (0x87xx: priority + tile 0x780+) OR `-$1de6(a5)` (`$FFE52C`, = 0x6000 = palette 3, set by InitKB 0x1144). |
| `$1e(a5)` | 0x18E26 | (x, y, w, h) | Draws a box on the window: corner 0x7E0, edge 0x7E1, side 0x7E2 (with flips), fill tile 0x781, palette 3, priority. Called `CLEARWIN` in `kb/m1.py`. |
| `$48(a5)` | 0x18EC2 | (x, y, w, h) | Fills a window rectangle with 0 (`WINDOW` in `kb/m1.py`). |
| `$3c` / `$30` | 0x1360A / 0x136F4 | (0x80) | Fadein / Fadeout. CRAM comes from a work buffer at `$FF9B3A` (DMA every frame, MEASURED frames 897+). |

The decompression buffer is `$FF0000` (`-$263e(a5)` = `-$263a(a5)`, set at 0x1130). The largest blob, the heroes
tiles (0x5622 bytes), ends at `$FF5621`. **The mod's RAM starts at `$FF5624`** (select4 and world code). Any new or
bigger blob must decompress to at most 0x5622 bytes.

## a) Title screen (`Intro` 0x1486-0x156E; shown about frames 920-1220)

| Step | Code | Data |
|---|---|---|
| clear window (0,0,40,28) | 0x149A-0x14A0 | |
| tiles | 0x14A4-0x14D0: decompress **0x2EF20** -> `$FF0000`, DMA `$FF0002` -> VRAM 0x0000, length = dsize read again from 0x2EF24 | 430 tiles (word 0 = 0x01AE, then raw 4bpp), csize 0x19B3, dsize 0x35C2 |
| name table | 0x14D4-0x1506: decompress **0x308DC**, DMA `$FF0004` -> 0xD000 (window), length dsize-4 | header 0x001C, 0x0040 (28 rows x 64), then 1792 entries; only columns 0-39 are visible |
| palette | 0x150A-0x1516: decompress **0x30E24** -> `-$26c0(a5)` = `$FFDC52` (64 colours, all 4 lines), then Music 0x7B88C, Fadein(0x80) | |
| wait | 0x1534-0x156E: up to 300 x Delay(1), or any button | |

- **Format:** LZSS-compressed raw 4bpp tiles plus a compressed name table (all 4 palette lines, no priority, H/V
  flips used). One picture on the window plane. Rendering 0x2EF20 + 0x308DC + 0x30E24 offline reproduces the MAME
  snapshot exactly (24 colours, one-to-one).
- **Logo, scepter and copyright are all baked into the picture.** Every name-table entry is < 0x1AE (title tiles),
  and no print call runs between the load and the wait (0x14A4-0x156E). The copyright text only looks like the UI
  font.
- Rows (name table): logo rows 2-8 (row 7 = descenders, row 8 = the tail of the "g"/"y" descender, tile 0x09C),
  rows 9-10 plain background, **scepter rows 11-20, row 21 plain background**, copyright rows 22-26.
- No other code references 0x2EF20 or 0x308DC (grep of `build/disasm/full.txt`: only 0x14AC/0x14B8/0x14DC/0x14E8).

## b) Heroes picture (`Intro` 0x1570-0x1650; about frame 1240 on) and the class box

| Step | Code | Data |
|---|---|---|
| tiles | 0x1570-0x15A4: decompress **0x2B28A**, Fadeout, DMA -> VRAM 0 | 689 tiles (0x02B1), dsize 0x5622 |
| credits crawl | 0x15A8-0x1602: decompress **0x2AF98**, OR 0x780 into each entry (0x15C2-0x15E0), DMA `$FF0004` -> 0xE000 (planes A/B) | 32x64 map of font tiles (0x781 = blue fill, which is the **sky**; the credits text "King's Bounty Designed By..." scrolls through it) |
| picture | 0x1606-0x1638: decompress **0x2E774** -> 0xD000 (window) | 28x64; the sky cells are transparent tile 0x002 |
| palette | 0x163C-0x1648: decompress **0x2EEAE** -> `$FFDC52`; 0x164C Fadein | |
| Start wait | 0x1654-0x1722: two rounds of 45 x Delay(4) waiting for a button, then plane B scrolls (VSRAM 0x0002, 0x16CA-0x16F4); after two rounds, demo mode (`-$1da2` = 1) | |
| after Start | 0x1724-0x1768: box (1,24,38,3), print (4,25,`$56(a5)` = 0x1EB12 prompt), box **(7,1,27,4)** (release: 0x1758 moveq #3 -> #4) | |
| class loop | 0x17F0-0x180A: print (8,2, `$5c(a5)` + class x 26) (26-byte pre-centred name), then `wc_title` prints the map line at (8,3) | |

CreateCode 0x19CC and GetCode 0x2358 reload the picture map 0x2E774 into the window later to erase boxes. Both run
only after Start.

**Font coverage (STATIC + rendered):** every character of "King's Bounty:" and "Many Worlds Mod" has a real glyph:
K 0x7AC, i 0x7C9, n 0x7CE, g 0x7C7, **' 0x788**, s 0x7D3, space 0x781, **B 0x7A3**, o 0x7CF, u 0x7D5, t 0x7D4,
y 0x7D9, **: 0x79B**, M 0x7AE, a 0x7C1, W 0x7B7, r 0x7D2, l 0x7CC, d 0x7C4. No character is missing. Every
printable ASCII character has a non-blank tile (checked on a proof-of-concept ROM).

## As built

### Title

`kb.intro.compose_title(orig)` defines the target picture from the user's ROM and the committed asset:

1. Decode the original tiles (0x2EF20) and name table (0x308DC) with `unlz`.
2. Shift name-table rows 10-20 down by one (rows 11-21 = old 10-20). This moves the scepter 8 px. Rows 10 and 21 are
   the same plain-background row, which is asserted.
3. Lay `assets/subtitle-many-worlds-mod.png` over y 69-98.
4. Re-tile every cell the asset touches (88 cells in rows 8-12). If an original tile shows the same 64 colours in some
   palette line and flip, reuse it; otherwise append a tile in the first palette line that holds all the cell's
   colours, using pens 1-15. The title uses no pen 0.
5. Result: 517 tiles (87 new). Name table 28 x 64.

**The patch carries no original-ROM data** (rework of 2026-12-06; the first build shipped the composed title as
literal-only LZSS blobs, about 17 KB of them original title art). The game decompresses and DMAs its own title blobs as
before; two hooks change the result (`asm/intro.s`, contract in its header):

- **0x14DC** (`move.l #$308dc,(a7)`, after the tiles' DMA at 0x14D0, before the name table's decompression) ->
  `intro_tiles`. The buffer `$FF0000` still holds every original title tile. The routine builds the 87 new tiles after
  them (`$FF35C2-$FF40A1`) and DMAs them to VRAM 0x35C0 with the game's DMA routine 0x18C46.
  Each new tile comes from `TILE_TAB`: the cell's original tile ("base"), a pen map from its palette line to the new
  tile's line (3 maps, 16 bytes each), and a 32-byte overlay, where nibble 0 keeps the mapped base pixel.
  - The overlay holds the subtitle's pixels, and the fill pen where the base is the one-colour background tile 0x005
    (85 of the 87 tiles).
  - Two tiles lie on original art: cell (33,8) on the logo's "g" tail (tile 0x09F), and cell (14,12) on the scepter
    top (tile 0x0A6). Their other pixels (55 and 57) are copied from the base at run time.
  - `kb.intro.build_tiles` models the routine; the build asserts that it rebuilds the composed tiles byte for byte.
- **0x14E8** (`move.l #$308dc,(a7)`, after the name table's decompression, before its DMA at 0x1506) -> `intro_map`.
  It moves buffer rows 10-20 down one row (backwards, 352 longs), then writes 88 (offset, entry) pairs from
  `CELL_TAB`. The unit test applies the same steps to the decoded original and gets the composed name table.
- Both hooks write `#$308dc` into the caller's slot (as `intro_box` does for 0x1642), so the decompressor and the DMA
  length (dsize - 4, read through that slot at 0x14EE) are unchanged. 0x14AE/0x14BA are no longer patched.
- **Layout:** 0x3F1000 entry vector (`bra.w` box / tiles / map), code 329 bytes, `PENMAPS` 0x3F1150 (48 bytes),
  `TILE_TAB` 0x3F1180 (3,136 bytes), `CELL_TAB` 0x3F1DC0 (354 bytes), end 0x3F1F30 (limit 0x3F8000).
- **Cost** (STATIC estimate): the tile loop runs about 2,800 bytes x ~100 cycles, about 2 frames, while the screen is still black
  (before Fadein at 0x152A).

The palette, the logo, the copyright and the frame are untouched. VRAM: the tiles end at 0x40A0; the sprite table
starts at 0xCC00. RAM: the buffer use ends at `$FF40A1`, below the mod's `$FF5624`.

**The asset** is a 320 x 30 8-bit palette PNG covering y 69-98:
- Pixel value = the title's CRAM index (line x 16 + pen) of its colour. Indices used: 1, 7, 23, 28, 34-37. 255 =
  transparent (tRNS).
- It holds only the subtitle's own pixels: those where mock 11 differs from the original title with the scepter
  moved.
- It was exported once from mock 11 (with PIL; the build does not need it). The mock's subtitle lettering was
  rendered from a blackletter font; the build never needs the font.
- Only the colour values of the indices matter, because the re-tiler picks the palette line per tile.
- Nothing decoded from the ROM is committed.

### Heroes box

`asm/intro.s` (contract in its header):
- **Hook:** 0x1642 `2EBC 0002 EEAE` -> `4EB9 003F 1000` (entry vector +0 -> `intro_box`, 115 bytes with the strings).
- **Calls:** CLEARWIN 0x18E26 (7, 1, 27, 4); PRINT 0x18CB6 (13, 2, "King's Bounty:") and (13, 3, "Many Worlds Mod").
- **Stack:** it writes `#$2EEAE` into the caller's slot at 4(a7). Stack +0; registers and flags are as the original
  instruction leaves them.
- **Timing:** it runs before the palette load and Fadein, so the box fades in with the picture.
- **After Start:** Intro 0x1768 draws the same box (the height 4 comes from 0x1758 in iteration 2) over it, then the
  class and map lines.
- **Crawl:** the credits crawl on plane B passes behind the box (accepted as is).
- **Height:** if BOX_H ever changes at 0x1758, `kb.intro.BOX` and the `BOX_H` symbol must follow.

### Checks

- **Unit:** `tests/py/test_intro.py`:
  - LZSS literal round trip at many lengths and at an offset; back references.
  - Every original blob decodes to its dsize.
  - The asset holds CRAM indices only.
  - Box geometry.
  - The composed title: scepter rows, logo and copyright unchanged, size within the limit.
- **Build:** `tools/release.py` and gate P4b static use `kb.intro.verify`: the three hooks, the routine and its tables are in place.
- **No ROM data:** `test_patch_carries_no_original_data`: no 32-byte run of the intro range (as is, and with every 9th
  byte dropped at each phase, which is how a literal-only LZSS stream hides data) or of the hook sites occurs in the
  original ROM or in a decoded intro blob (title tiles and map, heroes tiles and picture, font). On the first build's
  range (0x3F1000-0x3F690F) this check finds 594 hits as is and 13,730 at one phase. `test_overlays_hold_no_original_art`
  checks every non-zero overlay pixel.
- **Emulator:** gate P4b check 8c, run by `--only i2`; P5 runs it on the release ROM. It runs the ROM and
  `build/p4b/gate/m1-nointro.md` (the same build without the intro) with the same steps: wait 1000, snap title;
  wait 300, snap heroes; Start, wait 40, snap select.
  - **Title:** equals `kb.intro.expected_title` pixel for pixel. That image is rendered from the composed tiles and
    name table with MAME's colour levels 0/52/87/116/144/172/206/255.
  - **Heroes before Start:** equals the reference's screen with the box cells rendered from the ROM font and the
    heroes palette line 3 (`expected_heroes`). The difference from the reference lies inside (56,8)-(272,40).
  - **Select after Start:** identical to the reference.
  - The no-intro build of the release picks is byte-identical to the iteration-2 release (SHA-1 2b77d680...), so the
    reference stands for the previous release.

## Open questions

- The demo-mode path (no input for two crawl rounds) redraws the same box. This was not watched to the end.
- A licence check is needed for shipping glyph pixels rendered from Lucida Blackletter. The patch file carries them,
  and so does the asset.
