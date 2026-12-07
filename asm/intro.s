| intro.s - intro screens (iteration 3, kb/intro.py): "Many Worlds Mod" on the title picture and a
| "King's Bounty: / Many Worlds Mod" box on the heroes picture before Start.
|
| The patch carries no original-ROM data: the game still decompresses its own title tiles (0x2EF20) and name
| table (0x308DC); two hooks add the subtitle on top, from tables kb/intro.py writes after this code.
|
| Entry vector (INTRO_ORG + 0 / 4 / 8): bra.w to intro_box, intro_tiles, intro_map. Every hook replaces a 6-byte
|   move.l #imm,(a7) that stores a decompressor src argument with a 6-byte jsr to its vector entry; the routine
|   writes the same immediate into the caller's slot 4(a7) and returns. Stack +0. N/Z/V/C end as after the
|   original move.l (the last flag-setting instruction is that move.l of a positive non-zero immediate; movem
|   does not touch the flags), X is not touched by it either way. The decompressor reads no flags.
|
| Title (Intro 0x14A4-0x1506: decompress 0x2EF20 -> buffer, DMA buffer+2 -> VRAM 0 (430 tiles), decompress
|   0x308DC -> buffer, DMA buffer+4 -> VRAM 0xD000 (window plane, 28 rows x 64 entries)). The buffer pointer is
|   BUF_PTR(a5) (-$263e(a5) = $FF0000), read exactly as Intro reads it at 0x14D4 and 0x14FE.
|   0x14DC  2EBC 0003 08DC  move.l #$308dc,(a7)  -> jsr INTRO_ORG+4 (intro_tiles); runs after the tiles' DMA
|           (0x14D0) and before the name table's decompression (0x14E2), so the buffer still holds every
|           original title tile.
|     intro_tiles builds the new tiles in the buffer right after the original ones and DMAs them to VRAM right
|     after the original ones (tile TILE_TAB.first = 430 -> VRAM 0x35C0). Each new tile = an original tile
|     ("base", the cell's tile before the subtitle) with its pens moved to the new tile's palette line through
|     a 16-byte pen map, then an overlay: a non-zero overlay nibble replaces the pixel. The overlay holds only
|     subtitle pixels and plain one-colour background; every pixel of original art (the "g" tail of the logo,
|     the scepter top) comes from the base tile at run time.
|       TILE_TAB:  u16 first new tile (= the original tile count), u16 count - 1, then per tile:
|                  u16 base tile byte offset (index * 32), u16 pen map byte offset (from PENMAPS), u8 overlay[32]
|       PENMAPS:   u8[16] per map: new pen for each base pen
|     Buffer: the new tiles end at $FF0002 + 517 * 32 = $FF40A2 < $FF5624 (the mod's RAM). VRAM: they end at
|     0x40A0; the sprite table is at 0xCC00, the window at 0xD000.
|   0x14E8  2EBC 0003 08DC  move.l #$308dc,(a7)  -> jsr INTRO_ORG+8 (intro_map); runs after the name table's
|           decompression (0x14E2) and before its DMA (0x1506; length = dsize - 4 read through this slot).
|     intro_map moves name-table rows SHIFT_LO..SHIFT_HI (10-20) down one row (rows 11-21; the scepter goes
|     8 px lower; rows 10 and 21 are the same plain-background row) and then writes the subtitle cells:
|       CELL_TAB:  u16 count - 1, then per cell: u16 buffer byte offset (4 + 2 * (row * 64 + column)), u16 entry
|   Registers: intro_tiles saves d0-d5/a0-a4, intro_map d0-d1/a0-a1; Intro keeps d6/d7/a6 (not touched).
|   DMA 0x18C46 (src, vram, bytes) is the game's own ($6(a5)); it masks interrupts and waits for the DMA.
|
| Heroes picture: Intro loads the heroes tiles (0x2B28A) and window name table (0x2E774), then its palette
|   0x2EEAE, then fades in and waits for a button.
|   0x1642  2EBC 0002 EEAE  move.l #$2eeae,(a7)  -> jsr INTRO_ORG+0 (intro_box)
|   Context: 0x163C pea -$26c0(a5) (dst) / 0x1640 subq.l #4,a7 (src slot) / 0x1642 <hook> / 0x1648 jsr $c(a5)
|            (LZSS 0x18B0C) / 0x164C pea $80.w / 0x1650 jsr $3c(a5) (Fadein).
|   intro_box draws the same box the game draws after Start (CLEARWIN(7, 1, 27, BOX_H): the class box,
|   BOX_H = Intro 0x1758's patched height 4) and prints PRINT(13, 2, "King's Bounty:") and
|   PRINT(13, 3, "Many Worlds Mod") on the window plane that holds the picture, so the box fades in with it.
|   After Start, Intro 0x1768 draws the identical box over it and prints the class line, so the hero-select
|   screen is unchanged. The credits crawl (plane B) passes behind the box (box tiles have the priority bit).
|   Registers: d0-d2/a0-a1 saved (CLEARWIN and PRINT save their own, PRINT returns a value in d0).
|   Game routines (C conventions: long arguments pushed right to left, caller pops):
|     CLEARWIN 0x18E26 (x, y, w, h): box border tiles 0x7E0-0x7E2, fill 0x781, palette 3, priority, on the window.
|     PRINT    0x18CB6 (x, y, str): NUL-terminated ASCII through the glyph table 0x18D26, OR the palette word
|              $FFE52C (0x6000, set by InitKB 0x1144).
|
| Alignment: long writes go to 4(a7) (a7 always even) and to the buffer at even offsets; the tables are
|   word-aligned (kb/intro.py places them on 16-byte boundaries); the strings are byte data.
|
| Build (symbols only from --defsym; values for the shipped ROM):
|   m68k-elf-as -m68000 --defsym PRINT=0x18CB6 --defsym CLEARWIN=0x18E26 --defsym DMA=0x18C46 \
|     --defsym HERO_PAL=0x2EEAE --defsym TITLE_MAP=0x308DC --defsym BUF_PTR=-0x263e --defsym BOX_H=4 \
|     --defsym SHIFT_LO=10 --defsym SHIFT_HI=20 --defsym TILE_TAB=... --defsym PENMAPS=... --defsym CELL_TAB=... \
|     -o X.o asm/intro.s
|   m68k-elf-ld -Ttext=INTRO_ORG ... ; INTRO_ORG = 0x3F1000 (kb/intro.py; after the world code at 0x3F0000).
|   Entry vector = first bytes of .text.

        .text
        .globl  intro_vec
intro_vec:
        bra.w   intro_box                       | +0: hook 0x1642
        bra.w   intro_tiles                     | +4: hook 0x14DC
        bra.w   intro_map                       | +8: hook 0x14E8

| ---- title tiles: build the new tiles after the original ones in the buffer, DMA them after the original ones in VRAM
intro_tiles:
        movem.l %d0-%d5/%a0-%a4,-(%a7)
        movea.l BUF_PTR(%a5),%a1
        addq.l  #2,%a1                          | a1 = tile 0 (word 0 of the blob is the tile count)
        lea     (TILE_TAB).l,%a3
        move.w  (%a3)+,%d5
        lsl.w   #5,%d5                          | d5 = byte offset of the first new tile (0x35C0), in the buffer and in VRAM
        lea     0(%a1,%d5.w),%a2                | a2 = where the new tiles go
        move.w  (%a3)+,%d4                      | tiles - 1
1:      move.w  (%a3)+,%d0
        lea     0(%a1,%d0.w),%a0                | a0 = the base tile
        lea     (PENMAPS).l,%a4
        adda.w  (%a3)+,%a4                      | a4 = its pen map
        moveq   #31,%d1
2:      moveq   #0,%d0
        move.b  (%a0)+,%d0                      | two base pixels
        moveq   #15,%d2
        and.w   %d0,%d2                         | right pen
        lsr.w   #4,%d0                          | left pen
        move.b  0(%a4,%d0.w),%d0
        lsl.b   #4,%d0
        or.b    0(%a4,%d2.w),%d0                | both pens in the new tile's palette line
        move.b  (%a3)+,%d2                      | overlay byte: a non-zero nibble replaces the pixel
        moveq   #-16,%d3
        and.b   %d2,%d3
        beq.s   3f
        andi.b  #0x0f,%d0
        or.b    %d3,%d0
3:      andi.b  #0x0f,%d2
        beq.s   4f
        andi.b  #0xf0,%d0
        or.b    %d2,%d0
4:      move.b  %d0,(%a2)+
        dbra    %d1,2b
        dbra    %d4,1b
        lea     0(%a1,%d5.w),%a0                | DMA(src = first new tile, vram = the same offset, bytes)
        move.l  %a2,%d0
        sub.l   %a0,%d0
        move.l  %d0,-(%a7)
        moveq   #0,%d0
        move.w  %d5,%d0
        move.l  %d0,-(%a7)
        move.l  %a0,-(%a7)
        jsr     (DMA).l
        lea     12(%a7),%a7
        movem.l (%a7)+,%d0-%d5/%a0-%a4
        move.l  #TITLE_MAP,4(%a7)               | the replaced instruction, into the caller's src slot
        rts

| ---- title name table: scepter one row lower, then the subtitle cells
intro_map:
        movem.l %d0-%d1/%a0-%a1,-(%a7)
        movea.l BUF_PTR(%a5),%a0
        lea     4+(SHIFT_HI+2)*128(%a0),%a1     | end of row SHIFT_HI + 1 (the entries start after the 4-byte header)
        lea     4+(SHIFT_HI+1)*128(%a0),%a0     | end of row SHIFT_HI
        move.w  #(SHIFT_HI-SHIFT_LO+1)*32-1,%d0 | rows of 128 bytes, in longs
1:      move.l  -(%a0),-(%a1)
        dbra    %d0,1b
        movea.l BUF_PTR(%a5),%a0
        lea     (CELL_TAB).l,%a1
        move.w  (%a1)+,%d0                      | cells - 1
2:      move.w  (%a1)+,%d1
        move.w  (%a1)+,0(%a0,%d1.w)
        dbra    %d0,2b
        movem.l (%a7)+,%d0-%d1/%a0-%a1
        move.l  #TITLE_MAP,4(%a7)               | the replaced instruction, into the caller's src slot
        rts

| ---- heroes picture: the box before Start
intro_box:
        movem.l %d0-%d2/%a0-%a1,-(%a7)
        pea     (BOX_H).w                       | h: the class box's height (Intro 0x1758)
        pea     (27).w                          | w
        pea     (1).w                           | y
        pea     (7).w                           | x: cells 7-33 = pixels 56-271
        jsr     (CLEARWIN).l
        pea     (line1).l
        pea     (2).w
        pea     (13).w
        jsr     (PRINT).l
        pea     (line2).l
        pea     (3).w
        pea     (13).w
        jsr     (PRINT).l
        lea     40(%a7),%a7
        movem.l (%a7)+,%d0-%d2/%a0-%a1
        move.l  #HERO_PAL,4(%a7)                | the replaced instruction, into the caller's src slot
        rts

line1:  .asciz  "King's Bounty:"
line2:  .asciz  "Many Worlds Mod"
