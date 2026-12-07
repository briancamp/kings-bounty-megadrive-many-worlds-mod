| worldcode.s - P4b "World code": replaces the password system (show in game, enter at the title). Builds on select4.s.
|
| What a world code is
|   10 symbols of the game's own 32-symbol password alphabet (ROM table ALPHABET = 0x2AAE2,
|   "ABCDEFGH1JKLMN0PQR5T7VWXYZ823496", value v = 0..31 -> glyph ALPHABET[v]).
|   Payload (45 bits, MSB first): idx0..idx3 (7 bits each, RAM_MAP_IDX[k]), seed14 (14 bits = RAM_SEED & 0x3FFF),
|   3 zero bits. s0..s8 = the 45 bits cut into 5-bit groups, s9 = (sum_{i=0..8} (2i+1) * s_i) mod 32.
|   seed14 holds rand10 | difficulty << 10 | class << 12 (CreateCode 0x1AF2-0x1B1E builds RAM_SEED exactly so; bits
|   14-15 are always 0), so a code fixes the maps, the seeded world layout, the class and the difficulty.
|   Shown and typed as two rows: "s0 s1 s2 - s3 s4 - s5 s6 s7" and "s8 s9" (the entry screen's 3-2-3 row layout).
|
| Entry points (a jump table at the origin, so the hook targets never move; WC_ORG must be even):
|   WC_ORG+0   wc_cc      jsr from CreateCode 0x18B2 (replaces movem.l d7/a3-a4,-(a7); lea -$4e6(a5),a4 + nop)
|   WC_ORG+6   wc_rand    jsr from CreateCode 0x1AF2 (replaces pea $400.w; jsr $0(a5) = Random(0x400) + nop)
|   WC_ORG+12  wc_decode  jmp from GetCode 0x20A8 (replaces clr.b d7; bra.b $20d2; moveq #0,d0: start of the old decode)
|   WC_ORG+18  wc_show    jmp from Showpassword 0x785A (replaces link.w a6,#$ff9c + first word of its movem)
|   WC_ORG+24  wc_short   jmp from GetCode 0x20AE (dead old-decode code, reached only through the retargeted 0x2094 blt.w,
|                         displacement 0x0602 -> 0x0018: "slot > 0x23", i.e. the first empty or 'U' slot)
|   WC_ORG+30  wc_title   jsr from Intro 0x180E (replaces pea $ff.w; jsr $12(a5) = Waitfor(0xFF) + nop)
|   WC_ORG+36  wc_titlekey jmp from Intro 0x1868 (replaces the Start test 0x1868-0x1877 + 5 nops)
|   WC_ORG+42  wc_ccend   jmp from CreateCode 0x1C3C (replaces its epilogue movem.l -$10(a6),d7/a3-a4)
|   Other patches (no code here): Intro 0x1892 bra.b $1898 -> nop (GetCode now falls through to CreateCode);
|   GetCode entry length 56 -> 10 (0x1FCE/0x1FD6/0x1FDE cursor wrap, 0x20A0 validation loop bound); GetCode 0x2094
|   blt.w displacement (above); Intro 0x1758 moveq #3 -> #4 (title box CLEARWIN(7,1,27,3) one row taller, rows 1-4),
|   0x1820 moveq #9 -> #8 and 0x1846 moveq #6 -> #4 (only Right / Left cycle the class; Up/Down now toggle the map);
|   texts (incl. the title prompt 0x1EB12 "Select Hero and Map, Press Start").
|
| RAM (free range $FF5624-$FF8311, docs/engine.md; select4 owns $FF5624-$FF5628)
|   WC_STATE (u8)  0 = idle, ARMED (0xA5) = valid code entered, new game pending, FORCED (0x5A) = RAM_MAP_FORCE was
|                  set by a world code or by Classic Map (cleared by the next unarmed new game), DRAGON (0xC3) = the
|                  dragon code was entered, new game pending (cleared by wc_ccend once the army is set).
|   WC_SEED (u16)  seed14 of the entered code.     WC_SYM (10 bytes) symbols of the code being shown.
|   WC_BUF (14 bytes) the two display rows, NUL-terminated ASCII: row 1 at WC_BUF, row 2 at WC_BUF+11 (ends $FF5643).
|   MAP_MODE (u8, $FF5644) 1 = Classic Map, anything else = Random Map (the title's map line; power-on 0 = Random).
|   Game RAM written: RAM_ARMY_TYPE ($FFE7EA, u8 x5, -$1b28(a5)), RAM_ARMY_COUNT ($FFFE2C, u16 x5, -$4e6(a5)),
|   RAM_LEAD ($FFFE24, u16 base leadership, -$4ee(a5); SetupGame 0x28A2 copies it to the current $FFFE26).
|
| Flows
|   Title, start-menu entry 4 ("Enter a World Code"): Intro 0x188E jsr GetCode (its own entry UI, 10 slots); Start ->
|     GetCode remaps glyph aliases and rejects empty slots (0x200C-0x20A4, now 10 entries) -> wc_decode:
|     bad check / non-zero pad bits / index >= pool count -> jmp GC_BAD (0x2698, the game's "Invalid ..." banner,
|     restore of the typed text, back to the entry loop; registers as on entry);
|     valid -> RAM_MAP_IDX = idx0..3, WC_SEED = seed14, RAM_CLASS = seed14 >> 12, RAM_DIFF = (seed14 >> 10) & 3,
|     WC_STATE = ARMED, jmp GC_DONE (0x2724, GetCode's epilogue). Intro 0x1892 (now nop) -> CreateCode:
|     wc_cc (armed): builds CreateCode's register frame, skips the difficulty box and its Input, resumes at
|     CC_RESUME 0x19BC with 12 zero bytes standing in for Input's three arguments (popped by 0x1A20 lea $1c(a7),a7).
|     wc_rand (armed): returns d0 = seed14 & 0x3FF instead of Random(0x400), so 0x1AFA-0x1B1E rebuilds
|     RAM_SEED = seed14; sets RAM_MAP_FORCE = 0xA5 and WC_STATE = FORCED. SetupGame -> select4 (forced path) copies
|     the four maps; Prandom is seeded from RAM_SEED as always.
|   Title, class/map screen (Intro 0x1776-0x1877 loop): each pass prints the class line at (8,2), then wc_title prints
|     the map line at (8,3) ("Random Map" / "Classic Map" by MAP_MODE, blank on entry 4) and waits as Waitfor(0xFF).
|     The key poll 0x181A: Right (mask 8) next class, Left (mask 4) previous class, then wc_titlekey: Start -> 0x1878
|     (start the game, as before); Up/Down (mask 3) on entries 0-3 -> MAP_MODE = 1 - (MAP_MODE == 1), back to the
|     loop top 0x1776 (redraw); anything else -> 0x181A (poll again, as the original's beq.b $181a). Demo mode
|     (0x1786 branch) never reaches wc_title: the box is 4 rows, the map row stays blank.
|   Dragon code (entry 4, type ARECH + 5 empty slots, Start): GetCode's validation loop meets the empty slot 5 ->
|     0x2094 -> 0x20AE -> wc_short: the raw typed backup -$66(a6)[0..9] (copied at 0x1FEA before the alias remap)
|     equals A R E C H (grid cells 0, 17, 4, 2, 7) + 5 x 0x24 (empty) -> RAM_CLASS = 0 (Knight), RAM_DIFF = 0
|     (Easy), WC_STATE = DRAGON, jmp GC_DONE; anything else -> jmp GC_BAD, as the original blt.w did. A world code
|     fills all 10 slots, so it never reaches wc_short. CreateCode: wc_cc skips the difficulty box (as armed);
|     wc_rand clears RAM_MAP_FORCE (a random world even with Classic on), keeps WC_STATE, jmp RANDOM (seed = rand10 |
|     Easy | Knight); wc_ccend (after the class army is set up): army slot 0 = Dragons (type 24) x 5, slots 1-4
|     type 0xFF count 0, base leadership 1000 (CheckControl 0x8622: out of control if HP * count > leadership;
|     Dragons 200 HP), WC_STATE = 0. Flying (Flyland 0x67E0, B) needs every slot type >= 20 and != 22: Dragons
|     and empty slots qualify. The in-game World code is that world's normal Knight/Easy code.
|   Normal new game (classes 0-3): wc_cc and wc_rand take the unarmed path: they do exactly what the replaced
|     instructions did (same stack contents, same registers); wc_rand tail-jumps into Random with the stack Random
|     expects. Only extra: if WC_STATE == FORCED (a world-code game, then a soft reset that kept RAM), wc_rand clears
|     RAM_MAP_FORCE and WC_STATE, so select4 picks at random again. A force byte poked by a test (WC_STATE 0) is kept,
|     unless Classic Map is on: then wc_rand sets RAM_MAP_IDX = 0000, RAM_MAP_FORCE = 0xA5, WC_STATE = FORCED (select4's
|     forced path copies the four original maps; the in-game code shows indexes 0000, which restarts Classic).
|   In game, menu item 10 ("World code"): Quit 0x782A jsr Showpassword 0x785A -> wc_show: encodes RAM_MAP_IDX and
|     RAM_SEED, draws the same box as Showpassword (Delay 1, WINDOW 3,7,26,16, CLEARWIN 6,9,20,13), prints HEADER at
|     (8,10), row 1 at (11,13), row 2 at (11,14), ErrMs(0x1B) "Press Start to continue.", Waitfor(0x80), rts to Quit.
|
| Contracts
|   wc_cc   entry (a7) = 0x18B8 (the nop after the hook). Unarmed: leaves 12(a7)..: d7, a3, a4 exactly as the
|           replaced movem.l d7/a3-a4,-(a7) would (memory order d7, a3, a4 upward), a4 = -$4e6(a5), returns to
|           0x18B8. Stack +12 like the original movem. No register other than a4 changes. CCR: the move.l and cmpi set
|           N/Z/V/C, X is unchanged (neither touches X); 0x18BA moveq #1,d0 sets N/Z/V/C before any reader, so
|           nothing depends on them. Armed: drops the return address, same frame, then 3 clr.l -(a7) and jmp
|           CC_RESUME (0x19BC): at that point the original has the frame + Input's 12 argument bytes on the stack and
|           d0/d1 dead (0x19C2 moveq #1,d1, 0x19D4 move.l 4(a0),d0 rewrite them; d7 is next written at 0x1A1E).
|           Skipped by the armed path: 0x18BA-0x19BB (difficulty box, the demo-only branch 0x194E-0x1996, Input,
|           RAM_DIFF store, -$1e0a = $80, which 0x19BC overwrites with $20). Armed implies demo flag 0: the code entry
|           needs buttons, and the first button at the title clears $FFE56E (0x16F6).
|   wc_rand entry (a7) = 0x1AF8 (the nop). Both paths leave (a7) = 0x1AF8, 4(a7) = $00000400 (what pea $400.w pushed;
|           0x1B38 addq.l #4,a7 pops it). Unarmed: jmp RANDOM with exactly that stack, so Random runs as if called
|           from 0x1AF6 and returns d0 = Random(0x400) to 0x1AF8. Armed: d0.l = seed14 & 0x3FF (Random's result is
|           read as a word: 0x1AFA moveq #0,d1; move.w d0,d1); no other register changes (Random itself may clobber
|           d1/d2/a0; the caller rewrites them first). CCR: dead (0x1AFA moveq). DRAGON and Classic take the unarmed
|           tail (jmp RANDOM, same stack) after their RAM writes; they touch no register.
|   wc_cc   DRAGON takes the armed path (identical frame and CC_RESUME stack); RAM_DIFF was set by wc_short.
|   wc_short entered by jmp from 0x20AE inside GetCode's frame (a6) at the validation loop's stack level, with d0 = $23,
|           d1 = the slot's value, d7 = slot index, a3 = entry buffer (what the original blt.w $2698 had). Saves and
|           restores a0/a1/d0 (the only registers it uses), so GC_BAD sees every register as the original blt.w left
|           it; GC_DONE restores d3-d7/a3-a4 from the frame. Stack balanced on both exits. CCR: dead at both targets.
|           -$66(a6) is a byte array (no alignment needed).
|   wc_title entry (a7) = 0x1814 (the nop), 4(a7).. = Print's 3 arguments pushed at 0x17FC-0x1808. Calls PRINT(8, 3,
|           str) (C; may clobber d0-d2/a0-a1, the same set Waitfor may clobber, and the Intro keeps nothing there: its
|           frame saves only d6/d7), pops its 12 bytes, then leaves (a7) = 0x1814, 4(a7) = $000000FF (what
|           pea $ff.w pushed; 0x1816 lea $10(a7),a7 pops it with Print's 3) and jmp WAITFOR, so Waitfor returns to
|           0x1814. CCR: dead (0x181A moveq).
|   wc_titlekey entered by jmp at 0x1868 at the loop's stack level (nothing pushed since 0x1816). Uses d0 only (dead:
|           all three targets begin with moveq #?,d0). Reads the pad word -$1e14(a5) as the original. CCR: dead.
|   wc_ccend entered by jmp at 0x1C3C inside CreateCode's frame; does the replaced movem.l -$10(a6),d7/a3-a4 itself,
|           then unlk a6; rts (the original 0x1C42/0x1C44, now unreachable). Uses no register beyond the original
|           epilogue; the RAM writes are absolute. CCR: changed (cmpi); the caller (Intro 0x1898 jsr SetupGame) and
|           SetupGame (link/movem/lea/clr first) never read it. Word/long writes go to RAM_ARMY_TYPE, RAM_ARMY_COUNT,
|           RAM_LEAD (asserted even below).
|   wc_decode runs inside GetCode's frame (a6), a3 = entry buffer (GetCode -$9e(a6), bytes 0..31 after the remap),
|           stack at the entry loop's base level. Saves and restores d0-d7/a0-a2 around its work, so GC_BAD sees
|           d4 (text cursor), d6 (grid column), a3/a4/a6 unchanged; GC_DONE restores d3-d7/a3-a4 from the frame.
|           Stack balanced on both exits (jmp, not rts). CCR: dead at both targets (0x2698 moveq, 0x2724 movem/unlk/rts).
|   wc_show called as Showpassword (C, no arguments) by Quit; returns with every register and the CCR as on entry
|           (move.w sr / movem d0-d7/a0-a4; a5/a6 never touched). Game routines are called with C conventions:
|           long arguments pushed right to left, caller pops; they may clobber d0-d2/a0-a1 (nothing is kept there
|           across a call).
|   Alignment: word/long accesses go to a7-relative slots, WC_SEED, RAM_SEED, RAM_MAP_IDX, POOL (all asserted even
|           below); everything else is byte access. Addressing: every absolute operand is (SYM).l; PC-relative only
|           for bsr/Bcc/dbra/lea to labels in this file.
|
| Build (symbols only from --defsym; values for the shipped ROM):
|   m68k-elf-as -m68000 --defsym POOL=0x80000 --defsym RAM_MAP_IDX=0xFF5624 --defsym RAM_MAP_FORCE=0xFF5628 \
|     --defsym WC_STATE=0xFF5629 --defsym WC_SEED=0xFF562A --defsym WC_SYM=0xFF562C --defsym WC_BUF=0xFF5636 \
|     --defsym RAM_SEED=0xFFFF3E --defsym RAM_CLASS=0xFFE7AC --defsym RAM_DIFF=0xFFE7F2 \
|     --defsym RANDOM=0x13B0C --defsym DELAY=0x1339E --defsym WAITFOR=0x133E8 --defsym PRINT=0x18CB6 \
|     --defsym CLEARWIN=0x18E26 --defsym WINDOW=0x18EC2 --defsym ERRMS=0x16520 --defsym ALPHABET=0x2AAE2 \
|     --defsym CC_RESUME=0x19BC --defsym GC_BAD=0x2698 --defsym GC_DONE=0x2724 \
|     --defsym MAP_MODE=0xFF5644 --defsym RAM_ARMY_TYPE=0xFFE7EA --defsym RAM_ARMY_COUNT=0xFFFE2C \
|     --defsym RAM_LEAD=0xFFFE24 --defsym TITLE_LOOP=0x1776 --defsym TITLE_POLL=0x181A --defsym TITLE_START=0x1878 \
|     -o X.o asm/worldcode.s
|   m68k-elf-ld -Ttext=WC_ORG ... ; WC_ORG = 0x3F0000 (4 MB pad, above any pool of <= 128 maps per continent,
|   which ends at 0x27D000 at most).

        .if     (POOL & 1) + (RAM_MAP_IDX & 1) + (WC_SEED & 1) + (RAM_SEED & 1)
        .error  "worldcode: POOL, RAM_MAP_IDX, WC_SEED and RAM_SEED must be even"
        .endif
        .if     (RAM_ARMY_TYPE & 1) + (RAM_ARMY_COUNT & 1) + (RAM_LEAD & 1)
        .error  "worldcode: RAM_ARMY_TYPE, RAM_ARMY_COUNT and RAM_LEAD must be even"
        .endif

        .set    ARMED, 0xA5
        .set    FORCED, 0x5A
        .set    DRAGON, 0xC3
        .set    CLASSIC, 1                      | MAP_MODE value for Classic Map
        .set    DRAGON_TYPE, 24                 | troop index of Dragons (HP 200, table 0x2A80A)
        .set    FORCE_MAGIC, 0xA5
        .set    POOL_MAGIC, 0x4B425034          | 'KBP4'

        .text
        .globl  wc_entry
wc_entry:
        jmp     (wc_cc).l                       | +0
        jmp     (wc_rand).l                     | +6
        jmp     (wc_decode).l                   | +12
        jmp     (wc_show).l                     | +18
        jmp     (wc_short).l                    | +24
        jmp     (wc_title).l                    | +30
        jmp     (wc_titlekey).l                 | +36
        jmp     (wc_ccend).l                    | +42

| ---- CreateCode entry (0x18B2)
wc_cc:
        cmpi.b  #ARMED,(WC_STATE).l
        beq.s   1f
        cmpi.b  #DRAGON,(WC_STATE).l
        beq.s   1f
        lea     -12(%a7),%a7
        move.l  12(%a7),(%a7)                   | return address below the frame
        movem.l %d7/%a3-%a4,4(%a7)              | the frame movem.l d7/a3-a4,-(a7) would have pushed
        lea     -0x4e6(%a5),%a4                 | the replaced lea, same a5-relative form
        rts
1:      addq.l  #4,%a7                          | armed: no return; build the frame and skip the difficulty menu
        movem.l %d7/%a3-%a4,-(%a7)
        lea     -0x4e6(%a5),%a4
        clr.l   -(%a7)                          | stand-ins for Input's 3 long arguments
        clr.l   -(%a7)
        clr.l   -(%a7)
        jmp     (CC_RESUME).l

| ---- Random(0x400) for the world seed (0x1AF2)
wc_rand:
        move.l  (%a7),-(%a7)
        move.l  #0x400,4(%a7)                   | stack as after pea $400.w; jsr
        cmpi.b  #ARMED,(WC_STATE).l
        beq.s   2f
        cmpi.b  #DRAGON,(WC_STATE).l
        bne.s   3f
        sf      (RAM_MAP_FORCE).l               | dragon code: always a random world (Classic ignored); state kept for wc_ccend
        bra.s   1f
3:      cmpi.b  #FORCED,(WC_STATE).l
        bne.s   4f
        sf      (RAM_MAP_FORCE).l               | stale world-code force (soft reset): back to a random pick
        sf      (WC_STATE).l
4:      cmpi.b  #CLASSIC,(MAP_MODE).l
        bne.s   1f
        clr.l   (RAM_MAP_IDX).l                 | Classic Map: the four original maps through select4's forced path
        move.b  #FORCE_MAGIC,(RAM_MAP_FORCE).l
        move.b  #FORCED,(WC_STATE).l
1:      jmp     (RANDOM).l
2:      move.b  #FORCED,(WC_STATE).l
        move.b  #FORCE_MAGIC,(RAM_MAP_FORCE).l
        moveq   #0,%d0
        move.w  (WC_SEED).l,%d0
        andi.w  #0x3FF,%d0                      | rand10; 0x1AFA-0x1B1E adds difficulty << 10 and class << 12
        rts

| ---- GetCode decode (0x20A8), inside GetCode's frame; a3 = entry buffer
wc_decode:
        movem.l %d0-%d7/%a0-%a2,-(%a7)
        movea.l %a3,%a0
        bsr.w   checksum
        cmp.b   9(%a3),%d0
        bne.w   .Lbad
        movea.l %a3,%a1
        moveq   #0,%d6                          | bits left in d5
        moveq   #0,%d3                          | idx0..idx3, one byte each, idx0 in the top byte
        moveq   #3,%d4
1:      moveq   #7,%d1
        bsr.w   getbits
        lsl.l   #8,%d3
        or.b    %d0,%d3
        dbra    %d4,1b
        moveq   #14,%d1
        bsr.w   getbits
        move.l  %d0,%d7                         | seed14
        moveq   #3,%d1
        bsr.w   getbits
        tst.b   %d0
        bne.w   .Lbad                           | pad bits must be 0
        lea     (POOL).l,%a0                    | every index must exist in this ROM's pool
        cmpi.l  #POOL_MAGIC,(%a0)+
        beq.s   2f
        tst.l   %d3
        bne.w   .Lbad                           | no pool: only 0000
        bra.s   .Lok
2:      move.l  %d3,%d2
        moveq   #3,%d4
3:      rol.l   #8,%d2                          | idx0 first
        moveq   #0,%d1
        move.b  (%a0)+,%d1                      | count[k]; 0 counts as 1 (as select4)
        bne.s   4f
        moveq   #1,%d1
4:      moveq   #0,%d0
        move.b  %d2,%d0
        cmp.w   %d1,%d0
        bhs.w   .Lbad
        dbra    %d4,3b
.Lok:   move.l  %d3,(RAM_MAP_IDX).l
        move.w  %d7,(WC_SEED).l
        move.w  %d7,%d0
        lsr.w   #8,%d0
        lsr.w   #2,%d0                          | seed14 >> 10
        move.b  %d0,%d1
        andi.b  #3,%d1
        move.b  %d1,(RAM_DIFF).l
        lsr.b   #2,%d0
        move.b  %d0,(RAM_CLASS).l               | 0..3 (seed14 < 0x4000)
        move.b  #ARMED,(WC_STATE).l
        movem.l (%a7)+,%d0-%d7/%a0-%a2
        jmp     (GC_DONE).l
.Lbad:  movem.l (%a7)+,%d0-%d7/%a0-%a2
        jmp     (GC_BAD).l

| ---- dragon code (GetCode 0x20AE, reached from the validation loop's "slot > 0x23" branch 0x2094)
wc_short:
        movem.l %d0/%a0-%a1,-(%a7)
        lea     -0x66(%a6),%a0                  | raw typed slots (backup taken at 0x1FEA, before the alias remap)
        lea     dragon(%pc),%a1
        moveq   #9,%d0
1:      cmpm.b  (%a1)+,(%a0)+
        dbne    %d0,1b
        bne.s   2f
        sf      (RAM_CLASS).l                   | Knight
        sf      (RAM_DIFF).l                    | Easy
        move.b  #DRAGON,(WC_STATE).l
        movem.l (%a7)+,%d0/%a0-%a1
        jmp     (GC_DONE).l
2:      movem.l (%a7)+,%d0/%a0-%a1
        jmp     (GC_BAD).l

| ---- title map line (Intro 0x180E): Print(8, 3, line), then Waitfor(0xFF) as the replaced pea/jsr
wc_title:
        lea     map_random(%pc),%a0
        cmpi.b  #4,(RAM_CLASS).l
        blo.s   1f
        lea     map_blank(%pc),%a0              | entry 4 "Enter a World Code": no map choice
        bra.s   2f
1:      cmpi.b  #CLASSIC,(MAP_MODE).l
        bne.s   2f
        lea     map_classic(%pc),%a0
2:      move.l  %a0,-(%a7)
        pea     (3).w
        pea     (8).w
        jsr     (PRINT).l
        lea     12(%a7),%a7
        move.l  (%a7),-(%a7)
        move.l  #0xFF,4(%a7)                    | stack as after pea $ff.w; jsr
        jmp     (WAITFOR).l

| ---- title key poll tail (Intro 0x1868; Right/Left were tested at 0x181A/0x1840)
wc_titlekey:
        moveq   #0,%d0
        move.w  -0x1e14(%a5),%d0                | pad word, same a5-relative form as the original
        btst    #7,%d0
        bne.s   3f                              | Start
        andi.w  #3,%d0                          | Up/Down
        beq.s   2f
        cmpi.b  #4,(RAM_CLASS).l
        bhs.s   2f                              | entry 4: no map choice
        cmpi.b  #CLASSIC,(MAP_MODE).l
        beq.s   1f
        move.b  #CLASSIC,(MAP_MODE).l
        jmp     (TITLE_LOOP).l
1:      sf      (MAP_MODE).l
        jmp     (TITLE_LOOP).l
2:      jmp     (TITLE_POLL).l
3:      jmp     (TITLE_START).l

| ---- CreateCode epilogue (0x1C3C): the dragon army, then the replaced movem + unlk + rts
wc_ccend:
        cmpi.b  #DRAGON,(WC_STATE).l
        bne.s   1f
        move.l  #(DRAGON_TYPE << 24) + 0xFFFFFF,(RAM_ARMY_TYPE).l   | slot 0 Dragons, slots 1-3 empty
        st      (RAM_ARMY_TYPE+4).l             | slot 4 empty
        move.l  #0x00050000,(RAM_ARMY_COUNT).l  | 5 Dragons, slot 1 count 0
        clr.l   (RAM_ARMY_COUNT+4).l
        clr.w   (RAM_ARMY_COUNT+8).l
        move.w  #1000,(RAM_LEAD).l              | 5 x 200 HP stays in control
        sf      (WC_STATE).l
1:      movem.l -0x10(%a6),%d7/%a3-%a4
        unlk    %a6
        rts

| ---- in-game display (Showpassword 0x785A)
wc_show:
        move.w  %sr,-(%a7)
        movem.l %d0-%d7/%a0-%a4,-(%a7)
        lea     (WC_SYM).l,%a1
        moveq   #0,%d5
        moveq   #0,%d6
        lea     (RAM_MAP_IDX).l,%a2
        moveq   #3,%d4
1:      moveq   #0,%d0
        move.b  (%a2)+,%d0
        moveq   #7,%d1
        bsr.w   putbits
        dbra    %d4,1b
        moveq   #0,%d0
        move.w  (RAM_SEED).l,%d0
        andi.w  #0x3FFF,%d0
        moveq   #14,%d1
        bsr.w   putbits
        moveq   #0,%d0
        moveq   #3,%d1
        bsr.w   putbits                         | a1 = WC_SYM + 9
        lea     (WC_SYM).l,%a0
        bsr.w   checksum
        move.b  %d0,(%a1)
        lea     layout(%pc),%a0                 | render the two rows
        lea     (WC_SYM).l,%a1
        lea     (WC_BUF).l,%a2
        lea     (ALPHABET).l,%a3
2:      moveq   #0,%d0
        move.b  (%a0)+,%d0
        bmi.s   4f                              | 0x80 = end of row, 0xFF = end
        cmpi.b  #10,%d0
        bhs.s   3f                              | literal ('-')
        move.b  (%a1,%d0.w),%d0
        move.b  (%a3,%d0.w),%d0
3:      move.b  %d0,(%a2)+
        bra.s   2b
4:      clr.b   (%a2)+
        cmpi.b  #0xFF,%d0
        bne.s   2b

        pea     (1).w
        jsr     (DELAY).l
        pea     (16).w                          | the box Showpassword draws
        pea     (26).w
        pea     (7).w
        pea     (3).w
        jsr     (WINDOW).l
        pea     (13).w
        pea     (20).w
        pea     (9).w
        pea     (6).w
        jsr     (CLEARWIN).l
        pea     (header).l
        pea     (10).w
        pea     (8).w
        jsr     (PRINT).l
        lea     48(%a7),%a7
        pea     (WC_BUF).l
        pea     (13).w
        pea     (11).w
        jsr     (PRINT).l
        pea     (WC_BUF+11).l
        pea     (14).w
        pea     (11).w
        jsr     (PRINT).l
        lea     24(%a7),%a7
        pea     (0x1B).w                        | "Press Start to continue."
        jsr     (ERRMS).l
        pea     (0x80).w
        jsr     (WAITFOR).l
        addq.l  #8,%a7
        movem.l (%a7)+,%d0-%d7/%a0-%a4
        move.w  (%a7)+,%ccr
        rts

| d0 = (sum_{i=0..8} (2i+1) * (a0)[i]) & 31; clobbers d1-d3, a0.
checksum:
        moveq   #0,%d0
        moveq   #1,%d1
        moveq   #8,%d2
1:      moveq   #0,%d3
        move.b  (%a0)+,%d3
        mulu.w  %d1,%d3
        add.w   %d3,%d0
        addq.w  #2,%d1
        dbra    %d2,1b
        andi.w  #31,%d0
        rts

| Append the low d1 bits of d0 (MSB first) to the 5-bit symbol stream at a1 (d5 = partial symbol, d6 = its bit count).
| Clobbers d1.
putbits:
        subq.w  #1,%d1
1:      add.b   %d5,%d5
        btst    %d1,%d0
        beq.s   2f
        addq.b  #1,%d5
2:      addq.b  #1,%d6
        cmpi.b  #5,%d6
        bne.s   3f
        move.b  %d5,(%a1)+
        moveq   #0,%d5
        moveq   #0,%d6
3:      dbra    %d1,1b
        rts

| d0 = the next d1 bits (MSB first) of the 5-bit symbol stream at a1 (d5 = current symbol, shifted; d6 = bits left).
| Clobbers d1.
getbits:
        moveq   #0,%d0
        subq.w  #1,%d1
1:      tst.b   %d6
        bne.s   2f
        move.b  (%a1)+,%d5
        moveq   #5,%d6
2:      add.l   %d0,%d0
        btst    #4,%d5
        beq.s   3f
        addq.l  #1,%d0
3:      add.b   %d5,%d5
        subq.b  #1,%d6
        dbra    %d1,1b
        rts

layout: .byte   0, 1, 2, '-', 3, 4, '-', 5, 6, 7, 0x80, 8, 9, 0xFF
header: .ascii  "   World Code   "
        .byte   0
dragon: .byte   0, 17, 4, 2, 7, 0x24, 0x24, 0x24, 0x24, 0x24    | A R E C H + 5 empty (GetCode grid cells)
map_random:  .ascii "       Random Map        "
        .byte   0
map_classic: .ascii "       Classic Map       "
        .byte   0
map_blank:   .ascii "                         "
        .byte   0
        .even
