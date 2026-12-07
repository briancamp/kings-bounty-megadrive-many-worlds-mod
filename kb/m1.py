"""The release build (milestone M1 and later): the P4a map selector + P3's generic sign texts + the P4b world code + the intro screens.

    build_m1(out, maps_per_continent, variant="normal", world_code=None, apply_signs=True, apply_intro=True)

1. `kb.p4a.build_p4a` writes the 4 MB ROM (pool, select4 hook, base patches).
2. `kb.patches.generic_signs` (kb/signs.py) overwrites the used sign-text entries with neutral text. The sign table
   (offsets.SIGN_TEXT, 79 entries) lies below 0x80000 and far from the select4 routine and the pool (asserted).
3. The world-code patch (P4b: asm/worldcode.s at WC_ORG, the patched SITES and TEXTS; `encode`/`decode` are its Python
   twins) is applied by `world_code(rom, info)`: any callable taking the Rom (data already holds steps 1-2) and the info
   dict and returning a dict that is merged into the result; `None` (default) uses `default_world_code`.
4. The intro screens (kb/intro.py + asm/intro.s): the title gets the "Many Worlds Mod" subtitle and a lower scepter, the
   heroes picture a box before Start. Its routine and title tables sit at kb.intro.INTRO_ORG.. (0x3F1000), after the
   world code (asserted). `apply_intro=False` builds the ROM without it (the gate's reference for the screens).
Output goes to build/ (ROM-derived, never committed).
"""

import hashlib
from pathlib import Path

from kb import intro, offsets, p4a, signs
from kb.asm import assemble
from kb.patches import generic_signs
from kb.rom import Rom

ROOT = Path(__file__).resolve().parent.parent
WORLDCODE_SRC = ROOT / "asm/worldcode.s"


WC_ORG = 0x3F0000
ALPHA = "ABCDEFGH1JKLMN0PQR5T7VWXYZ823496"      # ROM 0x2AAE2: 5-bit value -> glyph shown (and typed)
WC_SYMS = {"POOL": p4a.POOL, "RAM_MAP_IDX": offsets.RAM_MAP_IDX, "RAM_MAP_FORCE": offsets.RAM_MAP_FORCE, "WC_STATE": 0xFF5629,
           "WC_SEED": 0xFF562A, "WC_SYM": 0xFF562C, "WC_BUF": 0xFF5636, "RAM_SEED": offsets.RAM_WORLD_SEED, "RAM_CLASS": offsets.RAM_CLASS,
           "RAM_DIFF": offsets.RAM_DIFFICULTY, "RANDOM": 0x13B0C, "DELAY": 0x1339E, "WAITFOR": 0x133E8, "PRINT": 0x18CB6, "CLEARWIN": 0x18E26,
           "WINDOW": 0x18EC2, "ERRMS": 0x16520, "ALPHABET": 0x2AAE2, "CC_RESUME": 0x19BC, "GC_BAD": 0x2698, "GC_DONE": 0x2724,
           # iteration 2: Random/Classic map choice on the title, dragon code
           "MAP_MODE": 0xFF5644, "RAM_ARMY_TYPE": 0xFFE7EA, "RAM_ARMY_COUNT": 0xFFFE2C, "RAM_LEAD": 0xFFFE24,
           "TITLE_LOOP": 0x1776, "TITLE_POLL": 0x181A, "TITLE_START": 0x1878}
MAP_MODE = WC_SYMS["MAP_MODE"]   # u8: 1 = Classic Map (the four original maps), else Random Map
RAM_ARMY_TYPE = WC_SYMS["RAM_ARMY_TYPE"]     # u8 x5: troop type per army slot (0xFF empty; 24 = Dragons)
RAM_ARMY_COUNT = WC_SYMS["RAM_ARMY_COUNT"]   # u16 x5: troop count per slot
RAM_LEAD = WC_SYMS["RAM_LEAD"]               # u16: base leadership (SetupGame 0x28A2 copies it to RAM_LEAD_CUR)
RAM_LEAD_CUR = 0xFFFE26                      # u16: current leadership (CheckControl 0x8622 compares HP x count with it)
# The dragon code: typed at the world-code screen as ARECH (5 glyphs, the other 5 slots empty) it starts a random world as Knight/Easy
# with Dragons x5 and leadership 1000 (wc_short + wc_ccend in asm/worldcode.s). It is not a world code: encode/decode never produce it.
DRAGON_CODE = "ARECH"


def _jsr(k):
  return bytes.fromhex("4eb9") + (WC_ORG + 6 * k).to_bytes(4, "big")


def _jmp(k):
  return bytes.fromhex("4ef9") + (WC_ORG + 6 * k).to_bytes(4, "big")


def _txt(s, n):
  b = s.encode("latin1")
  assert len(b) == n, (s, len(b), n)
  return b


_ROW = "       ...-..-...\xa5      \0"
# (address, original bytes, new bytes): p4b-worldcode.md "Patched sites" and "ROM text changed"
SITES = [
  (0x1892, bytes.fromhex("6004"), bytes.fromhex("4e71")),
  (0x18B2, bytes.fromhex("48e7011849edfb1a"), _jsr(0) + bytes.fromhex("4e71")),
  (0x1AF2, bytes.fromhex("487804004ead0000"), _jsr(1) + bytes.fromhex("4e71")),
  (0x1FCE, bytes.fromhex("06040038"), bytes.fromhex("0604000a")),
  (0x1FD6, bytes.fromhex("7237"), bytes.fromhex("7209")),
  (0x1FDE, bytes.fromhex("04040038"), bytes.fromhex("0404000a")),
  (0x20A0, bytes.fromhex("7238"), bytes.fromhex("720a")),
  (0x20A8, bytes.fromhex("420760267000"), _jmp(2)),
  (0x785A, bytes.fromhex("4e56ff9c48e7"), _jmp(3)),
  # iteration 2 (asm/worldcode.s header): title map line + key poll, title box one row taller, Right/Left only cycle the class,
  # dragon code (validation-loop branch retargeted to a trampoline in the dead old decode), dragon army at CreateCode's epilogue
  (0x1758, bytes.fromhex("7003"), bytes.fromhex("7004")),
  (0x180E, bytes.fromhex("487800ff4ead0012"), _jsr(5) + bytes.fromhex("4e71")),
  (0x1820, bytes.fromhex("7209"), bytes.fromhex("7208")),
  (0x1846, bytes.fromhex("7206"), bytes.fromhex("7204")),
  (0x1868, bytes.fromhex("7000302de1ec223c00000080c28067a2"), _jmp(6) + bytes.fromhex("4e71") * 5),
  (0x1C3C, bytes.fromhex("4cee1880fff0"), _jmp(7)),
  (0x2094, bytes.fromhex("6d000602"), bytes.fromhex("6d000018")),
  (0x20AE, bytes.fromhex("100772001207"), _jmp(4)),
]
TEXTS = [   # the 12 changed strings
  (0x1EAF8, _txt("Continue Game in Progress\0", 26), _txt("   Enter a World Code    \0", 26)),
  (0x24007, _txt("        Password\xa5       \0", 25), _txt("       World Code\xa5      \0", 25)),
  (0x24020, _txt("        ________\xa5       \0", 25), _txt("       __________\xa5      \0", 25)),
  (0x2406B, _txt(_ROW, 25), _txt("       ..\xa5              \0", 25)),
] + [(0x24084 + 25 * i, _txt(_ROW, 25), _txt("\xa5" + " " * 23 + "\0", 25)) for i in range(5)] + [
  (0x24197, _txt("Enter Password and Press Start\0", 31), _txt("Enter World Code, Press Start \0", 31)),
  (0x241B6, _txt("       Invalid Password!      \0", 31), _txt("     Invalid World Code!      \0", 31)),
  (0x23C5F, _txt("Get password\xa5         \0", 23), _txt("World code  \xa5         \0", 23)),
  (0x1EB12, _txt("Select Character and Press Start\0", 33), _txt("Select Hero and Map, Press Start\0", 33)),   # title prompt (iteration 2)
]


def encode(idx, seed):
  """World code (10 glyphs) for map indexes `idx` (4 ints 0..127) and the seed word (only the low 14 bits are carried)."""
  assert len(idx) == 4 and all(0 <= v < 128 for v in idx)
  bits = "".join(f"{v:07b}" for v in idx) + f"{seed & 0x3FFF:014b}" + "000"
  s = [int(bits[5 * i:5 * i + 5], 2) for i in range(9)]
  s.append(sum((2 * i + 1) * s[i] for i in range(9)) % 32)
  return "".join(ALPHA[v] for v in s)


ALIAS = {"I": 8, "O": 14, "S": 18, "7": 20, "8": 26, "9": 30}   # glyphs the game's entry grid remaps (GetCode)


def decode(code, counts=None):
  """(idx tuple, seed14) for a valid code, else None. `counts` = pool counts per continent (default: no limit but 128)."""
  if len(code) != 10:
    return None
  vals = []
  for c in code:
    v = ALIAS.get(c, ALPHA.find(c) if c in ALPHA else -1)
    if v < 0 or c == "U":
      return None
    vals.append(v)
  if sum((2 * i + 1) * vals[i] for i in range(9)) % 32 != vals[9]:
    return None
  bits = "".join(f"{v:05b}" for v in vals[:9])
  if bits[42:] != "000":
    return None
  idx = tuple(int(bits[7 * k:7 * k + 7], 2) for k in range(4))
  if counts and any(idx[k] >= max(counts[k], 1) for k in range(4)):
    return None
  return idx, int(bits[28:42], 2)


def rows(code):
  """The two rows as the screen shows them."""
  return code[0:3] + "-" + code[3:5] + "-" + code[5:8], code[8:10]


def apply_sites(rom):
  """Assert the original bytes at every patched site, then write the new bytes."""
  for a, o, n in SITES + TEXTS:
    assert len(o) == len(n), hex(a)
    assert rom.original[a:a + len(o)] == o, f"original bytes differ at {a:#x}"
    rom.data[a:a + len(n)] = n


def default_world_code(rom, info):
  """P4b world-code patch: asm/worldcode.s at WC_ORG + the patched sites. Asserts free space, the pool bound and <= 128 maps per continent."""
  assert all(c <= 128 for c in info["counts"]), "world code carries 7-bit map indexes: at most 128 maps per continent"
  assert info["pool_end"] <= WC_ORG, "pool runs into the world-code routine"
  code = assemble(WORLDCODE_SRC, WC_ORG, WC_SYMS, tag="worldcode")
  assert set(rom.data[WC_ORG:WC_ORG + len(code)]) == {0xFF}, "world-code routine's range is not free"
  apply_sites(rom)
  rom.data[WC_ORG:WC_ORG + len(code)] = code
  return {"org": WC_ORG, "len": len(code)}


def sign_range():
  """(first, last+1) ROM offsets of the generic-sign table entries that `generic_signs` overwrites."""
  return signs.entry_offset(0), signs.entry_offset(signs.TABLE_ENTRIES)


def build_m1(out, maps_per_continent, variant="normal", world_code=None, apply_signs=True, rom_path=None, install_hook=True, apply_intro=True):
  """Write the M1 ROM to `out`; returns build_p4a's info dict plus 'signs' (bool), 'sign_range', 'worldcode' (the hook's result)
  and 'intro' (kb.intro.apply's info, {} without it)."""
  info = p4a.build_p4a(out, maps_per_continent, variant, rom_path, install_hook)
  rom = Rom.load(rom_path)                      # SHA-checked original, read only; its bytes are `original` for the asserts
  rom.data = bytearray(Path(out).read_bytes())  # the p4a build (4 MB), patched below
  lo, hi = sign_range()
  if apply_signs:
    assert hi <= p4a.POOL, "sign table must lie below the pool"
    if install_hook:
      assert hi <= info["code_lo"] or lo > info["code_hi"], "sign table overlaps the select4 routine"
    generic_signs(rom)
  info["signs"] = apply_signs
  info["sign_range"] = (lo, hi)
  info["worldcode"] = (world_code or default_world_code)(rom, info) or {}
  wc = info["worldcode"]
  assert "org" not in wc or wc["org"] + wc["len"] <= intro.INTRO_ORG, "world-code routine runs into the intro data"
  assert info["pool_end"] <= intro.INTRO_ORG, "pool runs into the intro data"
  info["intro"] = intro.apply(rom) if apply_intro else {}
  rom.fix_checksum()
  rom.write(out)
  info["sha1"] = hashlib.sha1(bytes(rom.data)).hexdigest()
  return info


def sign_texts(rom_bytes):
  """{(continent, index): (line 1, line 2)} for every sign the game can show, read from a ROM image (kb.signs.sign_text)."""
  used = signs.used_indexes(Rom.load().original)
  return {(k, g - k * offsets.SIGNS_PER_CONTINENT): signs.sign_text(rom_bytes, k, g - k * offsets.SIGNS_PER_CONTINENT)
          for k, r in used.items() for g in r}
