| select4.s - per-continent map selection at new game (P4a). Extends selector.s (P0.6).
|
| What it does
|   SetupGame (0x2738) copies the four 0x1000-byte continent maps (0x4000 bytes) from ROM 0x1AA8E to the RAM map
|   $FF9C52 with memcpy. This routine runs in place of the memcpy's src store and chooses one map index per
|   continent k = 0..3 (Continentia, Forestria, Archipelia, Saharia; the order of the original ROM blocks):
|     index 0      = the original map, ORIG_MAPS + k*0x1000 (in place, nothing moved);
|     index i >= 1 = pool map, base[k] + (i-1)*0x1000 (pool header below).
|   The indexes go to RAM_MAP_IDX[0..3]. If all four are 0 the routine stores src = ORIG_MAPS exactly like the
|   original move.l and the game's memcpy does the copy, unchanged. Otherwise it copies the four blocks to dst
|   itself (move.l loop) and sets memcpy's len argument to 0, so memcpy copies nothing.
|
| Pool header at POOL (ROM, 4 MB build; written by kb/p4a.py)
|   +0  'KBP4' (0x4B425034)         magic; anything else = no pool, all indexes 0
|   +4  u8  count[4]                maps per continent including index 0 (1..255; 0 is treated as 1)
|   +8  u32 base[4]                 ROM address of continent k's map index 1; must be even (an odd base makes the
|                                   routine fall back to index 0 for that continent rather than take an address error)
|   No range check on base[k]: the routine only tests bit 0. That base[k] + (count[k]-1)*0x1000 lies inside the ROM
|   (above the header, below 4 MB) is asserted by the build (kb/p4a.py), not here.
|
| Index choice
|   RAM_MAP_FORCE == 0xA5 (test hook): skip the pick; use RAM_MAP_IDX[k] as poked, clamped to 0 when >= count[k].
|   No force: seed = (frame << 16 | frame >> 16) ^ hv ^ 0x9E3779B9, where frame = the u32 at
|     RAM_FRAME_COUNTER (VBlank adds 1 at 0x2A088 `addq.l #1,-$1e28(a5)`, so it is a long; the low word is the
|     fast-changing half) and hv = the word at VDP_HV ($C00008, a read with no side effects; Random reads the same
|     port). A zero state is replaced by 1. Four warm-up xorshift32 (13, 17, 5) steps, then per continent one step
|     and index = (state >> 16) * count[k] >> 16, which is in 0..count[k]-1 without a divide.
|     The game's Random/Prandom are not called and their state ($FFFF40-$FFFF4B) is not touched.
|   The H/V counter and frame counter are read on every unforced new game, also when the pick comes out all 0
|   (reads only, no state change). One code path; there is no build variant.
|
| Golden equivalence (how the gate tests the shipped routine)
|   Build the shipped routine with a pool header whose counts are all 1. Then every pick is 0 ((state>>16)*1 >> 16
|   = 0), RAM_MAP_IDX is written with 0 (already 0 after the boot clear), the len slot is left alone and src =
|   ORIG_MAPS, so the game's own memcpy copies the original maps exactly as before. The only difference from the
|   unpatched game is time: ~2400 cycles before the memcpy instead of 20, which can only move stale bytes in dead
|   stack. Forced 0000 (same path, no H/V read) and a forced non-zero tuple (copy path) are tested separately.
|
| Hook site (6 bytes at ROM 0x275A, replaced by build.py after asserting the original bytes)
|   original: 2EBC 0001 AA8E   move.l #$1aa8e,(a7)     ; memcpy src argument
|   patched : 4EB9 xxxx xxxx   jsr    select4.l        ; xxxx xxxx = SELECT4_ORG; same length, no boundary moves
|   Context: 0x2750 pea $4000.w (len) / 0x2754 pea -$66c0(a5) (dst = $FF9C52) / 0x2758 subq.l #4,a7 (src slot) /
|            0x275A <hook> / 0x2760 jsr $96(a5) -> 0x3A8 jmp $18f2a.l (memcpy) / 0x2764 clr.w -2(a6) /
|            0x2768 lea $c(a7),a7 (pops src, dst, len) / 0x276E-0x2792 loop clears bit 7 of 0x4000 bytes at dst
|            (bound is the immediate #$4000 at 0x278C, not the len slot).
|
| memcpy (0x18F2A) with len 0
|   0x18F32 move.l $10(a6),d0 (len) / 0x18F3E subq.l #1,d0 / 0x18F40 tst.l d0 / 0x18F42 blt.w $18f4c -> taken for
|   len 0 (d0 = -1), skipping the byte loop at 0x18F46; then movem/unlk/rts. It reads neither src nor dst. The len
|   slot is dead after the call (0x2768 pops it). Chosen over src = dst, which would rewrite 0x4000 bytes onto
|   themselves (~360k cycles) for nothing.
|
| Caller contract and how it is kept
|   Stack:  on entry (a7) = return 0x2760, 4(a7) = src slot, 8(a7) = dst, 12(a7) = len. The routine writes
|           ORIG_MAPS to the src slot on every path (as the original did) and, on the copy path only, 0 to the len
|           slot. The routine pushes SR (2) + 11 registers (44), so inside it src/dst/len are 50/54/58(a7).
|           Every push is popped; rts pops only the return address. Stack balance: +0.
|   Registers: d0-d5/a0-a4 are saved with movem and restored. a5/a6/d6/d7 are never touched. memcpy saves
|           d0/a0/a1 itself.
|   CCR:    the original leaves N=0 Z=0 V=0 C=0, X unchanged. The entry SR is saved and restored with
|           move.w (a7)+,ccr (X back to entry); the last flag-setting instruction is then move.l #ORIG_MAPS
|           (positive, non-zero) -> N=Z=V=C=0. Requires ORIG_MAPS in 1..0x7FFFFFFF. (memcpy's subq/tst rewrite
|           the flags anyway.)
|   Memory: reads RAM_MAP_FORCE (byte), the pool header, RAM_FRAME_COUNTER (long), VDP_HV (word), the source maps;
|           writes RAM_MAP_IDX (4 bytes), the stack slots above, and on the copy path dst..dst+0x3FFF.
|   Alignment: word/long accesses are to a7-relative slots (a7 is always even), RAM_MAP_IDX (asserted even below),
|           POOL and POOL+8+4k (POOL asserted even), RAM_FRAME_COUNTER (asserted even), $C00008, and the copy:
|           dst $FF9C52 even, ORIG_MAPS asserted even, pool sources even when base[k] is even (checked at run
|           time; (i-1)*0x1000 is even). Code origin must be even (ld puts .text at SELECT4_ORG).
|   Addressing: every absolute operand is written (SYM).l, so nothing depends on abs.w sign extension or PC range.
|           The only PC-relative transfers (bsr.w, Bcc.s/.w, dbra) target labels inside this file.
|   Interrupts: VBlank pushes below a7 and cannot touch the saved registers or the argument slots. The copy runs
|           with interrupts as the caller left them, like the original memcpy.
|
| Build (symbols come only from --defsym):
|   m68k-elf-as -m68000 --defsym POOL=0x80000 --defsym ORIG_MAPS=0x1AA8E --defsym RAM_MAP_IDX=0xFF5624 \
|               --defsym RAM_MAP_FORCE=0xFF5628 --defsym RAM_FRAME_COUNTER=0xFFE4EA --defsym VDP_HV=0xC00008 \
|               -o X.o asm/select4.s
|   m68k-elf-ld -Ttext=SELECT4_ORG -o X.elf X.o ; m68k-elf-objcopy -O binary X.elf X.bin
|   SELECT4_ORG = 0x7FA80 (free hole 0x7FA7C-0x7FFFF, above the checksum range 0x0-0x7FA2B). Entry = first byte.

        .if     (POOL & 1) + (ORIG_MAPS & 1) + (RAM_MAP_IDX & 1) + (RAM_FRAME_COUNTER & 1) + (VDP_HV & 1)
        .error  "select4: POOL, ORIG_MAPS, RAM_MAP_IDX, RAM_FRAME_COUNTER and VDP_HV must be even"
        .endif

        .set    FORCE_MAGIC, 0xA5
        .set    POOL_MAGIC, 0x4B425034          | 'KBP4'
        .set    SAVED, 2 + 11*4                 | SR word + d0-d5/a0-a4
        .set    SLOT_SRC, 4
        .set    SLOT_DST, 8
        .set    SLOT_LEN, 12

        .text
        .globl  select4
select4:
        move.w  %sr,-(%a7)                      | keep X for the caller
        movem.l %d0-%d5/%a0-%a4,-(%a7)
        lea     (POOL).l,%a0
        lea     (RAM_MAP_IDX).l,%a1
        cmpi.l  #POOL_MAGIC,(%a0)
        bne.w   .Lnopool
        cmpi.b  #FORCE_MAGIC,(RAM_MAP_FORCE).l
        seq     %d5                             | d5.b = 0xFF: forced indexes

        tst.b   %d5
        bne.s   2f
        move.l  (RAM_FRAME_COUNTER).l,%d2       | u32 VBlank counter
        swap    %d2                             | fast low word to the top
        move.w  (VDP_HV).l,%d0
        eor.w   %d0,%d2
        eori.l  #0x9E3779B9,%d2
        bne.s   1f
        moveq   #1,%d2                          | xorshift must not start at 0
1:      moveq   #3,%d4
0:      bsr.w   xorshift
        dbra    %d4,0b                          | 4 warm-up steps
2:

        lea     4(%a0),%a2                      | count[]
        lea     8(%a0),%a3                      | base[]
        moveq   #3,%d4
1:      moveq   #0,%d3
        move.b  (%a2)+,%d3                      | count[k]
        moveq   #0,%d0
        tst.b   %d5
        bne.s   2f
        bsr.w   xorshift
        move.l  %d2,%d0
        swap    %d0                             | d0.w = state >> 16
        mulu.w  %d3,%d0                         | (state >> 16) * count
        clr.w   %d0
        swap    %d0                             | >> 16: 0..count-1
        bra.s   3f
2:      move.b  (%a1),%d0                       | forced index
3:      cmp.w   %d3,%d0
        bhs.s   4f                              | index >= count -> 0
        move.l  (%a3),%d1
        btst    #0,%d1
        beq.s   5f                              | base even: keep
4:      moveq   #0,%d0
5:      move.b  %d0,(%a1)+                      | RAM_MAP_IDX[k]
        addq.l  #4,%a3
        dbra    %d4,1b

        tst.l   (RAM_MAP_IDX).l
        beq.s   .Ldone                          | all 0: the game's memcpy copies ORIG_MAPS

        movea.l SAVED+SLOT_DST(%a7),%a1         | dst ($FF9C52)
        lea     (RAM_MAP_IDX).l,%a2
        lea     8(%a0),%a3                      | base[]
        lea     (ORIG_MAPS).l,%a4               | original block k
        moveq   #3,%d4
6:      moveq   #0,%d0
        move.b  (%a2)+,%d0
        beq.s   7f
        subq.w  #1,%d0
        moveq   #12,%d1
        lsl.l   %d1,%d0                         | (i-1) * 0x1000
        add.l   (%a3),%d0
        movea.l %d0,%a0
        bra.s   8f
7:      movea.l %a4,%a0                         | index 0: original map in place
8:      move.w  #0x1000/4-1,%d1
9:      move.l  (%a0)+,(%a1)+
        dbra    %d1,9b
        addq.l  #4,%a3
        lea     0x1000(%a4),%a4
        dbra    %d4,6b
        clr.l   SAVED+SLOT_LEN(%a7)             | memcpy len 0: copies nothing (0x18F42 blt taken)
        bra.s   .Ldone

.Lnopool:
        clr.l   (%a1)                           | no pool: all indexes 0
.Ldone:
        movem.l (%a7)+,%d0-%d5/%a0-%a4
        move.w  (%a7)+,%ccr                     | X (and the rest) as on entry
        move.l  #ORIG_MAPS,SLOT_SRC(%a7)        | src as the original; N=Z=V=C=0
        rts

| xorshift32 (13, 17, 5) on d2; clobbers d0, d1.
xorshift:
        move.l  %d2,%d0
        moveq   #13,%d1
        lsl.l   %d1,%d0
        eor.l   %d0,%d2
        move.l  %d2,%d0
        clr.w   %d0
        swap    %d0
        lsr.l   #1,%d0                          | d2 >> 17
        eor.l   %d0,%d2
        move.l  %d2,%d0
        lsl.l   #5,%d0
        eor.l   %d0,%d2
        rts
