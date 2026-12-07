"""Patches: each takes a Rom and changes it in place. Register them in PATCHES."""

import os
from pathlib import Path

from kb import offsets, signs
from kb.asm import assemble

# The game's own anti-tamper check (called once at boot from 0x0302): it adds up the ROM
# as 32-bit words from 0x000000 to 0x07FA2C, skipping the long at 0x18C, and compares the
# total with $CF90C7FB. On a mismatch it paints the screen red and loops forever.
INTEGRITY_BRANCH = 0x7FA4C   # bne.b $7FA50 (66 02): taken when the sum is wrong
INTEGRITY_CONST = 0x7FA48    # the expected sum, $CF90C7FB


def disable_integrity_check(rom):
  """Always applied: let a modified ROM boot. Replaces the bne with a nop, so the check returns."""
  assert rom.data[INTEGRITY_CONST:INTEGRITY_CONST + 4] == bytes.fromhex("cf90c7fb")
  assert rom.data[INTEGRITY_BRANCH:INTEGRITY_BRANCH + 2] == bytes.fromhex("6602")
  rom.data[INTEGRITY_BRANCH:INTEGRITY_BRANCH + 2] = bytes.fromhex("4e71")


# P0.6 selector spike: a hook at the new-game map copy picks the source map pool by a RAM byte.
SELECTOR_SRC = Path(__file__).resolve().parent.parent / "asm/selector.s"
SELECTOR_ORIGINAL = bytes.fromhex("2ebc0001aa8e")   # move.l #$1AA8E,(a7)
SLOT1_WATER_BLOCKS = [(7, 5), (8, 5), (7, 6), (8, 6), (14, 5), (15, 5), (14, 6), (15, 6)]  # Continentia woods beside the start
WOODS = range(0x21, 0x2E)
MOUNTAINS = range(0x3B, 0x48)


def _marker_offset(maps, continent):
  """Offset (in `maps`) of the first woods or mountain tile of a continent in scan order (row 0 first)."""
  base = continent * offsets.MAP_SIZE
  for i in range(offsets.MAP_SIZE):
    t = maps[base + i]
    if t & 0x80 == 0 and (t in WOODS or t in MOUNTAINS):
      return base + i
  raise AssertionError(f"no woods or mountain tile on continent {continent}")


def selector_slot1_bytes(original):
  """Expected content of pool slot 1: the four original maps with the visible edits (for tests and the patch)."""
  maps = bytearray(original[offsets.MAP_ROM:offsets.MAP_ROM + 4 * offsets.MAP_SIZE])
  for x, y in SLOT1_WATER_BLOCKS:
    off = y * offsets.MAP_W + x   # Continentia is continent 0
    assert maps[off] & 0x80 == 0 and maps[off] in WOODS, f"({x},{y}) is not woods"
    maps[off] = offsets.TILE_WATER
  for c in (1, 2, 3):
    maps[_marker_offset(maps, c)] = offsets.TILE_WATER
  return bytes(maps)


def selector_markers(original):
  """Offsets in slot 1 of the three marker tiles (continents 1-3), for tests."""
  maps = original[offsets.MAP_ROM:offsets.MAP_ROM + 4 * offsets.MAP_SIZE]
  return [_marker_offset(maps, c) for c in (1, 2, 3)]


def selector_code(swap=False, slot_addr=None):
  """Assemble asm/selector.s; swap=True makes byte 0 select slot 1 (MAPS_SEL0 and MAPS_SEL1 exchanged).
  slot_addr replaces RAM_MAP_SLOT (the timing-matched reference reads a ROM zero byte instead)."""
  sel0, sel1 = offsets.MAP_ROM, offsets.MAP_POOL_SLOT1
  if swap:
    sel0, sel1 = sel1, sel0
  return assemble(SELECTOR_SRC, offsets.SELECTOR_ORG, {
    "RAM_MAP_SLOT": slot_addr or offsets.RAM_MAP_SLOT, "MAPS_SEL0": sel0, "MAPS_SEL1": sel1},
    tag="selector-swap" if swap else "selector-ref" if slot_addr else "selector")


def zero_byte_in_rom(original):
  """Address (>= 0x10000, so the assembler keeps a 32-bit absolute operand) of a 0x00 byte in the original ROM."""
  return original.index(b"\0", 0x10000)


def _selector(rom, swap, slot_addr=None, slot1=None):
  """Install the selector hook; `slot1` = the 16 KB for pool slot 1 (default: the original maps with visible edits)."""
  if len(rom.data) < offsets.MAP_POOL_SLOT1 + 4 * offsets.MAP_SIZE:
    raise SystemExit("selector needs --size 4M")
  orig = rom.original
  hook = offsets.SELECTOR_HOOK
  assert orig[hook:hook + 6] == SELECTOR_ORIGINAL, "unexpected bytes at the map-copy hook"
  code = selector_code(swap, slot_addr)
  lo, hi = offsets.SELECTOR_ORG, offsets.SELECTOR_ORG + len(code) - 1
  assert offsets.FREE_ROM[0] <= lo and hi <= offsets.FREE_ROM[1], "selector routine outside FREE_ROM"
  assert set(orig[lo:hi + 1]) == {0xFF}, "selector routine's range is not free in the original ROM"
  slot_end = offsets.MAP_POOL_SLOT1 + 4 * offsets.MAP_SIZE
  assert set(rom.data[offsets.MAP_POOL_SLOT1:slot_end]) == {0xFF}, "pool slot 1 is not padding"
  rom.data[offsets.MAP_POOL_SLOT1:slot_end] = selector_slot1_bytes(orig) if slot1 is None else slot1
  rom.data[lo:hi + 1] = code
  rom.data[hook:hook + 6] = bytes.fromhex("4eb9") + offsets.SELECTOR_ORG.to_bytes(4, "big")   # jsr SELECTOR_ORG.l


def selector(rom):
  """P0.6: slot byte 0 = original maps, 1 = the edited copy at 0x80000. Needs --size 4M."""
  _selector(rom, swap=False)


def selector_slot1(rom):
  """P0.6: the same, with byte 0 selecting slot 1 (no poke needed)."""
  _selector(rom, swap=True)


GEN_DIR_DEFAULT = Path(__file__).resolve().parent.parent / "build/gen/saharia"


def gen_maps(directory=None):
  """The four generated maps (4 x 4096 bytes, continent order) from $KB_GEN_DIR (default build/gen/saharia/)."""
  directory = Path(directory or os.environ.get("KB_GEN_DIR") or GEN_DIR_DEFAULT)
  out = b""
  for name in offsets.CONTINENTS:
    path = directory / f"{name.lower()}.bin"
    if not path.is_file():
      raise SystemExit(f"gen-slot1: {path} is missing (run tools/gen_continent.py first)")
    data = path.read_bytes()
    assert len(data) == offsets.MAP_SIZE, f"{path}: {len(data)} bytes, want {offsets.MAP_SIZE}"
    out += data
  return out


def gen_slot1(rom):
  """P2: like selector-slot1 (byte 0 selects slot 1), but slot 1 holds the generated maps from $KB_GEN_DIR. Needs --size 4M."""
  _selector(rom, swap=True, slot1=gen_maps())


def generic_signs(rom):
  """P3: every used sign-text entry (docs/engine.md "Sign texts") gets neutral text that is true on any map (kb/signs.py)."""
  signs.apply(rom)


def selector_ref(rom):
  """P0.6 golden reference: the selector with the slot byte read from a ROM zero byte, so slot 0 always runs and
  the hook costs exactly the same cycles as in `selector`. Compared with `selector` it isolates the logic from timing."""
  _selector(rom, swap=False, slot_addr=zero_byte_in_rom(rom.original))


# Applied to every build, before the selected patches.
BASE_PATCHES = {
  "disable-integrity-check": disable_integrity_check,
}

PATCHES = {
  "selector": selector,                 # P0.6, needs --size 4M
  "selector-ref": selector_ref,         # P0.6 golden: timing-matched reference (slot byte read from ROM zero), 4M
  "selector-slot1": selector_slot1,     # P0.6, needs --size 4M: byte 0 loads slot 1 (no RAM poke needed)
  "gen-slot1": gen_slot1,               # P2, needs --size 4M: like selector-slot1, slot 1 = maps in $KB_GEN_DIR
  "generic-signs": generic_signs,        # P3: neutral sign texts (kb/signs.py)
}
