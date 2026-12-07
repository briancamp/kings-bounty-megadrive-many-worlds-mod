"""Generic sign texts (patch `generic-signs`): neutral lines that are true on every generated map.

The game's sign table (docs/engine.md "Sign texts (STATIC)") holds 2 lines x 29 bytes (28 characters padded with spaces, then a NUL)
per sign at offsets.SIGN_TEXT; index = continent x 22 + the order of the sign's 0x10 tile (rows from y = 0, x inner). The original
texts name places and directions of the four original maps, so on a generated map they would be wrong. Every used index is overwritten
with one of PAIRS (no directions, no place names, no distances), chosen by index alone, so the result is deterministic.

Used indexes follow from the marker count of each continent (the originals have 22 / 21 / 15 / 13 signs): Continentia 0-21,
Forestria 22-42, Archipelia 44-58, Saharia 66-78. Unused entries (43, 59-65) and everything from 79 on (other game text) stay
untouched. The original ROM supplies every byte that is checked; nothing of it is stored here.
"""

from . import offsets

LINE = offsets.SIGN_LINE_LEN                       # 29 bytes per line: 28 characters, then a NUL
ENTRY = 2 * LINE
MAX_CHARS = LINE - 1
SIGN_COUNTS = (22, 21, 15, 13)                     # 0x90 markers per continent in the original maps (docs/engine.md R03 table)
SIGN_MARKER = 0x90
TABLE_ENTRIES = 79                                 # indexes 0-78 are sign texts; 79 on is other text (narrative screens)
ALLOWED = frozenset(" !',-.0123456789ABCDEFGHIKMNOPRSTUVWYZabcdefghiklmnopqrstuvwxyz")   # characters the original sign texts use

# (line 1, line 2), each at most 28 characters. No directions, no names, no distances.
PAIRS = (
  ("Travellers pass this way.", ""),
  ("Mind the road ahead.", ""),
  ("Rest a while, friend.", "The road is long."),
  ("Many have walked here.", ""),
  ("Fortune favours the bold.", ""),
  ("Keep your wits about you.", ""),
  ("Every road leads somewhere.", ""),
  ("Walk with care.", "Not all is as it seems."),
  ("A quiet spot to think.", ""),
  ("Gold is made to be spent.", ""),
  ("Watch your footing, friend.", ""),
  ("Adventure awaits the brave.", ""),
)


def pair_for(global_index):
  """The text pair for a sign index (continent x 22 + order). 7 is coprime to 12: all pairs are used, neighbours differ."""
  return PAIRS[(global_index * 7 + 5) % len(PAIRS)]


def encode_line(text):
  """One 29-byte line: ASCII text padded with spaces to 28 characters, then a NUL (the table's own format)."""
  assert len(text) <= MAX_CHARS, f"sign line too long: {text!r}"
  assert set(text) <= ALLOWED, f"characters outside the game's sign font use: {sorted(set(text) - ALLOWED)}"
  return text.ljust(MAX_CHARS).encode("ascii") + b"\0"


def encode_entry(global_index):
  """The 58 bytes of the generic text for a sign index."""
  a, b = pair_for(global_index)
  return encode_line(a) + encode_line(b)


def sign_counts(original):
  """Signs per continent counted in the original ROM's maps (0x90 markers, bit 7 set)."""
  return tuple(original[offsets.MAP_ROM + k * offsets.MAP_SIZE:offsets.MAP_ROM + (k + 1) * offsets.MAP_SIZE].count(SIGN_MARKER)
               for k in range(4))


def used_indexes(original):
  """{continent: range of table indexes the game can ask for}, from the original maps' sign counts."""
  counts = sign_counts(original)
  assert counts == SIGN_COUNTS, f"sign counts {counts}, expected {SIGN_COUNTS}"
  return {k: range(k * offsets.SIGNS_PER_CONTINENT, k * offsets.SIGNS_PER_CONTINENT + n) for k, n in enumerate(counts)}


def entry_offset(global_index):
  return offsets.SIGN_TEXT + global_index * ENTRY


def sign_text(rom_bytes, continent, index):
  """(line 1, line 2) of sign number `index` (0-based order on the continent) in a ROM image: the original's text for the
  original ROM, the generic one for a patched build. Trailing padding removed."""
  assert 0 <= index < offsets.SIGNS_PER_CONTINENT
  off = entry_offset(continent * offsets.SIGNS_PER_CONTINENT + index)
  return tuple(bytes(rom_bytes[off + i * LINE:off + (i + 1) * LINE]).split(b"\0")[0].decode("latin-1").rstrip() for i in range(2))


def generic_text(continent, index):
  """What the patch writes for sign `index` of `continent`."""
  return tuple(t.rstrip() for t in pair_for(continent * offsets.SIGNS_PER_CONTINENT + index))


def apply(rom):
  """Overwrite every used sign entry of `rom` (a kb.rom.Rom) with generic text. Asserts the entries are still the original's
  and that nothing outside the sign table (indexes 0-78) is touched."""
  orig = rom.original
  lo = entry_offset(0)
  hi = entry_offset(TABLE_ENTRIES)
  used = used_indexes(orig)
  for k, idx in used.items():
    for g in idx:
      off = entry_offset(g)
      assert lo <= off and off + ENTRY <= hi, f"sign entry {g} is outside the sign table"
      assert rom.data[off:off + ENTRY] == orig[off:off + ENTRY], f"sign entry {g} is not the original's"
      assert orig[off:off + LINE] != b"x".ljust(MAX_CHARS) + b"\0", f"sign entry {g} is unused filler"
      assert orig[off + LINE - 1] == 0 and orig[off + ENTRY - 1] == 0, f"sign entry {g} is not NUL-terminated"
      rom.data[off:off + ENTRY] = encode_entry(g)
