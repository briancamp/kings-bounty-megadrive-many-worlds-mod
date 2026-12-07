#!/usr/bin/env python3
"""Check that a work-RAM dump holds pool slot 1 in the RAM map after a new game.

  python3 tools/check_slot1.py RAMDUMP [--rom build/selector.md --original]

Expected = the four original maps with the slot-1 edits (kb.patches.selector_slot1_bytes), bit 7 cleared (the game does
that after the copy), except the three barrier bytes $FF9E59, $FF9E23, $FF9DE3 = 0x11 (Play writes them) and the chest
spots: tiles 0x0B in the pool are replaced by SetupGame with seed-dependent chest or artifact tiles (0x0B-0x4E), as in the
unpatched game. Also reports how many of the 8 water tiles / 3 markers are present. Exit 0 if the whole 16 KB map matches.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kb import offsets  # noqa: E402
from kb.patches import SLOT1_WATER_BLOCKS, selector_markers, selector_slot1_bytes  # noqa: E402
from kb.rom import Rom  # noqa: E402

CHEST_SPOT = 0x0B
# What a reward spot (raw 0x8B, 0x0B in a generated map) can become at a new game (docs/research.md map table): chest,
# dwelling or cave 0x0C-0x0F, friendly army 0x11, artifact 0x12 0x13 0x49-0x4E. Never a sign (0x10) or terrain.
REWARD_VALUES = frozenset([0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x11, 0x12, 0x13, *range(0x49, 0x4F)])
BARRIERS = (0xFF9E59, 0xFF9E23, 0xFF9DE3)


def expected_ram_map(original):
  exp = bytearray(b & 0x7F for b in selector_slot1_bytes(original))
  for a in BARRIERS:
    exp[a - offsets.MAP_RAM] = 0x11
  return bytes(exp)


def check(dump, original):
  """Return (ok, summary line) for a 64 KB RAM dump (offset = address & 0xFFFF)."""
  base = offsets.MAP_RAM & 0xFFFF
  got = dump[base:base + 4 * offsets.MAP_SIZE]
  exp = expected_ram_map(original)
  chest = [i for i in range(len(exp)) if exp[i] == CHEST_SPOT and got[i] != exp[i] and got[i] in REWARD_VALUES]
  bad = [i for i in range(len(exp)) if got[i] != exp[i] and i not in set(chest)]
  water = sum(got[y * offsets.MAP_W + x] == offsets.TILE_WATER for x, y in SLOT1_WATER_BLOCKS)
  marks = sum(got[o] == offsets.TILE_WATER for o in selector_markers(original))
  # Slot 0 would show woods in the water blocks; say which map it looks like.
  orig = bytes(b & 0x7F for b in original[offsets.MAP_ROM:offsets.MAP_ROM + 4 * offsets.MAP_SIZE])
  is_slot0 = sum(got[i] != orig[i] for i in range(len(orig))) <= 3 + 0
  line = (f"map RAM {'==' if not bad else '!='} slot 1 ({len(bad)} bytes differ"
          f"{', first ' + ', '.join(f'{offsets.MAP_RAM + i:06X}' for i in bad[:5]) if bad else ''}; "
          f"{len(chest)} chest spots re-rolled by the game); "
          f"water {water}/8, markers {marks}/3{'; looks like slot 0' if is_slot0 else ''}")
  return not bad, line


def main():
  dump = Path(sys.argv[1]).read_bytes()
  ok, line = check(dump, Rom.load().original)
  print(("PASS " if ok else "FAIL ") + line)
  sys.exit(0 if ok else 1)


if __name__ == "__main__":
  main()
