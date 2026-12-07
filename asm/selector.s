| selector.s - map selector hook (P0.6).
|
| What it does
|   SetupGame (0x2738) copies the four 0x1000-byte continent maps (0x4000 bytes) from ROM to the RAM map
|   $FF9C52 with memcpy. This routine chooses the source: if the byte RAM_MAP_SLOT is 0 the copy reads
|   MAPS_SEL0, otherwise MAPS_SEL1. Normal build: SEL0 = 0x1AA8E (original maps), SEL1 = 0x80000 (pool slot 1).
|   The slot-1 variant (build.py selector-slot1) swaps the two values; the code is the same.
|
| Hook site (6 bytes at ROM 0x275A, replaced by build.py after asserting the original bytes)
|   original: 2EBC 0001 AA8E   move.l #$1aa8e,(a7)     ; memcpy src argument
|   patched : 4EB9 0007 FA80   jsr    map_select.l     ; same length, so no instruction boundary moves
|   Context: 0x2750 pea $4000.w (len) / 0x2754 pea -$66c0(a5) (dst) / 0x2758 subq.l #4,a7 (src slot) /
|            0x275A <hook> / 0x2760 jsr $96(a5) -> 0x3A8 jmp $18f2a.l (memcpy) / 0x2764 clr.w -2(a6) /
|            0x2768 lea $c(a7),a7.
|
| Caller contract and how it is kept
|   Stack:  on entry (a7) = return address 0x2760, 4(a7) = the src slot reserved by 0x2758. The routine
|           writes the src there, exactly where the original stored it, and rts pops only the return
|           address, so a7 on return equals a7 after the original move.l. Stack balance: +0.
|           memcpy 0x18F2A reads src 8(a6), dst $c(a6), len $10(a6) - the slots pushed at 0x2758/0x2754/0x2750.
|   Registers: none written (tst.b reads memory only; move.l #imm writes memory only). memcpy saves/restores
|           d0/a0/a1 itself; SetupGame's d3-d7/a3-a4/a6 are untouched.
|   CCR:    the original leaves N=0 Z=0 V=0 C=0 (positive non-zero immediate), X unchanged. The routine's
|           last flag-setting instruction is a move.l of a positive non-zero immediate, so it leaves the same
|           flags; tst.b also leaves X unchanged. (Nothing reads them anyway: memcpy's tst.l d0 at 0x18F40
|           sets the flags before its first conditional branch.) Requires MAPS_SEL0/1 in 1..0x7FFFFFFF.
|   Memory: reads RAM_MAP_SLOT (byte, any address is fine); writes only the long at 4(a7).
|   Alignment: a7 is always even on the 68000 (byte pushes to a7 move it by 2), so the long write to
|           4(a7) is aligned; the only other data access is a byte read. Code origin 0x7FA80 is even.
|   Interrupts: a VBlank during the routine pushes below a7 and cannot touch 4(a7).
|
| Build (symbols come only from --defsym; absolute operands are forced to abs.l):
|   m68k-elf-as -m68000 --defsym RAM_MAP_SLOT=0xFF5624 --defsym MAPS_SEL0=0x1AA8E \
|               --defsym MAPS_SEL1=0x80000 -o X.o asm/selector.s
|   m68k-elf-ld -Ttext=0x7FA80 -o X.elf X.o ; m68k-elf-objcopy -O binary X.elf X.bin
|   Entry = first byte of .text.

        .text
        .globl  map_select
map_select:
        tst.b   (RAM_MAP_SLOT).l        | Z=1 -> slot 0
        bne.s   1f
        move.l  #MAPS_SEL0,4(%a7)       | src argument for memcpy
        rts
1:      move.l  #MAPS_SEL1,4(%a7)
        rts
