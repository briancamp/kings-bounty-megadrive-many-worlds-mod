"""P4a map selection: build a 4 MB ROM with a pool of N maps per continent and the select4 hook.

Interface with asm/select4.s:
  Hook   0x275A, 6 bytes `2EBC 0001 AA8E` (move.l #$1AA8E,(a7)) -> `4EB9` + the long address of select4.
  Pool   header at POOL = 0x80000: 'KBP4', u8 count[4] (index 0 included), u32 base[4] = ROM address of continent k's map
         index 1; map i >= 1 lies at base[k] + (i - 1) * 0x1000. Index 0 is the original map in place (0x1AA8E + k * 0x1000)
         and is never copied into the pool. Maps start at 0x81000.
  RAM    $FF5624..7 = the chosen index per continent; $FF5628 = 0xA5 means "use the poked indexes" (test override).
The seam for real pools (P3) is `build_p4a(out, maps_per_continent)`: four lists of 0x1000-byte maps (index >= 1).
Everything lands in build/ (ROM-derived, never committed).
"""

import hashlib
from pathlib import Path

from kb import mapcheck, offsets
from kb.asm import assemble
from kb.patches import BASE_PATCHES
from kb.rom import Rom

ROOT = Path(__file__).resolve().parent.parent
SELECT4_SRC = ROOT / "asm/select4.s"
SELECT4_ORG = offsets.SELECT4_ORG
HOOK = offsets.SELECTOR_HOOK     # 0x275A
HOOK_ORIGINAL = bytes.fromhex("2ebc0001aa8e")
POOL = offsets.POOL_HEADER
POOL_MAPS = offsets.POOL_MAPS    # first pool map (the header owns 0x80000-0x80FFF)
MAGIC = b"KBP4"
HEADER_LEN = 4 + 4 + 16
RAM_MAP_IDX = offsets.RAM_MAP_IDX
RAM_MAP_FORCE = offsets.RAM_MAP_FORCE
FORCE_MAGIC = 0xA5
VDP_HV = 0xC00008                # VDP H/V counter port (hardware, not in offsets.py)
ROM_SIZE = 0x400000
MAP = offsets.MAP_SIZE
CONT = offsets.CONTINENTS


# ---- pool layout
def pool_layout(maps_per_continent):
  """(counts, bases, blob): header fields and the concatenated pool maps (continent-major) for four lists of maps."""
  if len(maps_per_continent) != 4:
    raise ValueError("four lists of maps (one per continent) expected")
  counts, bases, blob = [], [], bytearray()
  for k, maps in enumerate(maps_per_continent):
    for m in maps:
      if len(m) != MAP:
        raise ValueError(f"continent {k}: a pool map has {len(m)} bytes, want {MAP}")
    if not 0 <= len(maps) <= 254:
      raise ValueError("at most 254 pool maps per continent")
    counts.append(1 + len(maps))
    bases.append(POOL_MAPS + len(blob))
    for m in maps:
      blob += bytes(m)
  if POOL_MAPS + len(blob) > ROM_SIZE:
    raise ValueError("pool does not fit in 4 MB")
  return counts, bases, bytes(blob)


def pool_header(counts, bases):
  return MAGIC + bytes(counts) + b"".join(b.to_bytes(4, "big") for b in bases)


def read_header(rom):
  """(counts, bases) from a ROM image's pool header; raises ValueError if the magic is wrong."""
  if rom[POOL:POOL + 4] != MAGIC:
    raise ValueError("no KBP4 pool header")
  counts = list(rom[POOL + 4:POOL + 8])
  bases = [int.from_bytes(rom[POOL + 8 + 4 * k:POOL + 12 + 4 * k], "big") for k in range(4)]
  return counts, bases


def pool_map(rom, k, i):
  """Raw 0x1000-byte map `i` of continent `k` as the selector would copy it from a built ROM image (index 0 = in place)."""
  counts, bases = read_header(rom)
  if not 0 <= i < counts[k]:
    raise ValueError(f"continent {k} has {counts[k]} maps, no index {i}")
  a = offsets.MAP_ROM + k * MAP if i == 0 else bases[k] + (i - 1) * MAP
  return bytes(rom[a:a + MAP])


# ---- the routine
def select4_code(org=SELECT4_ORG):
  """Assemble asm/select4.s for `org` (one routine for every build; tests vary the pool header, not the code)."""
  syms = {"POOL": POOL, "ORIG_MAPS": offsets.MAP_ROM, "RAM_MAP_IDX": RAM_MAP_IDX, "RAM_MAP_FORCE": RAM_MAP_FORCE,
          "RAM_FRAME_COUNTER": offsets.RAM_FRAME_COUNTER, "VDP_HV": VDP_HV}
  return assemble(SELECT4_SRC, org, syms, tag="select4")


def check_layout(counts, bases, blob_len):
  """Build-time asserts on the pool header (the routine does no range check): bases even and 4 KB-aligned, no overlap
  with the header, every map inside the ROM."""
  for k in range(4):
    assert bases[k] % MAP == 0 and bases[k] % 2 == 0, f"continent {k}: base {bases[k]:#x} not 4 KB-aligned"
    assert bases[k] >= POOL_MAPS, f"continent {k}: base {bases[k]:#x} overlaps the header"
    assert bases[k] + (counts[k] - 1) * MAP <= ROM_SIZE, f"continent {k}: pool maps run past the end of the ROM"
  assert POOL + HEADER_LEN <= POOL_MAPS and POOL_MAPS + blob_len <= ROM_SIZE


# ---- build
def base_rom(rom_path=None):
  """The original ROM (read only) + the base patches, padded to 4 MB; returns a Rom."""
  rom = Rom.load(rom_path)
  rom.pad(ROM_SIZE)
  for patch in BASE_PATCHES.values():
    patch(rom)
  return rom


def build_p4a(out, maps_per_continent, variant="normal", rom_path=None, install_hook=True):
  """Write a 4 MB ROM to `out`: the pool (header + maps) and the select4 hook. Returns a dict describing it.

  variant "normal" = the pool as given; "counts1" = the same routine and pool data but every header count 1, so every pick
  is index 0 (the golden-equivalence build). `maps_per_continent` = four lists of 0x1000-byte maps for indexes >= 1 (index 0 stays the original in place).
  Asserts: the original bytes at the hook, the routine's range free (0xFF, inside FREE_ROM) in the original, the pool
  area still padding. `install_hook=False` writes the pool only (tests that do not need the assembler)."""
  rom = base_rom(rom_path)
  orig = rom.original
  counts, bases, blob = pool_layout(maps_per_continent)
  check_layout(counts, bases, len(blob))
  if variant == "counts1":
    counts = [1, 1, 1, 1]
  elif variant != "normal":
    raise ValueError(f"unknown variant {variant!r}")
  hdr = pool_header(counts, bases)
  assert set(rom.data[POOL:POOL_MAPS + len(blob)]) == {0xFF}, "pool area is not padding"
  rom.data[POOL:POOL + len(hdr)] = hdr
  rom.data[POOL_MAPS:POOL_MAPS + len(blob)] = blob
  info = {"variant": variant, "counts": counts, "bases": bases, "pool_end": POOL_MAPS + len(blob)}
  if install_hook:
    assert orig[HOOK:HOOK + 6] == HOOK_ORIGINAL, "unexpected bytes at the map-copy hook"
    code = select4_code()
    lo, hi = SELECT4_ORG, SELECT4_ORG + len(code) - 1
    assert offsets.FREE_ROM[0] <= lo and hi <= offsets.FREE_ROM[1], "select4 routine outside FREE_ROM"
    assert set(orig[lo:hi + 1]) == {0xFF}, "select4 routine's range is not free in the original ROM"
    assert hi < POOL or lo >= POOL_MAPS + len(blob), "select4 overlaps the pool"
    rom.data[lo:hi + 1] = code
    rom.data[HOOK:HOOK + 6] = bytes.fromhex("4eb9") + SELECT4_ORG.to_bytes(4, "big")
    info.update(code_lo=lo, code_hi=hi, code_len=len(code))
  rom.fix_checksum()
  rom.write(out)
  info["sha1"] = hashlib.sha1(bytes(rom.data)).hexdigest()
  return info


# ---- placeholder pool (stand-in for P3's real pools)
PLACEHOLDER_SIZES = [(2, 2), (1, 2), (2, 1), (1, 1)]   # island width x height for index 1, 2, ...


def _island(orig_map, w, h, skip):
  """Copy of `orig_map` with a w x h grass island in open sea: the `skip`-th (fixed scan order, spread by a prime step) spot
  whose area plus a 1-tile ring is deep water 0x20. The ring's water tiles get the edge variants the checker's own rule
  (mapcheck.edge_wanted) implies, so the map keeps passing R10/R12. Returns (map, (x, y))."""
  W = mapcheck.W
  m = bytearray(orig_map)
  spots = [(x, y) for y in range(1, mapcheck.H - h - 1) for x in range(1, W - w - 1)
           if all(m[(y + j) * W + x + i] == offsets.TILE_WATER for j in range(-1, h + 1) for i in range(-1, w + 1))]
  inner = [s for s in spots if min(s[0], s[1], W - 1 - s[0], mapcheck.H - 1 - s[1]) >= 4]   # keep off the map border
  spots = inner or spots
  x, y = spots[(skip * 7919) % len(spots)]
  for j in range(h):
    for i in range(w):
      m[(y + j) * W + x + i] = offsets.TILE_GRASS
  tile = lambda a, b: m[b * W + a]   # noqa: E731
  for j in range(-1, h + 1):
    for i in range(-1, w + 1):
      if 0 <= j < h and 0 <= i < w:
        continue
      want = mapcheck.edge_wanted(tile, x + i, y + j)
      assert want is not None and want >= 0, "island shape has no art"
      m[(y + j) * W + x + i] = want
  return bytes(m), (x, y)


def placeholder_pool(original, n=3, gen_rom=None):
  """Four lists of n - 1 placeholder maps (index 1..n-1) from the original ROM image: the original plus a marked grass island, a
  different size and place per (continent, index). If `gen_rom` (e.g. build/gen-slot1.md) exists, Saharia index 1 is the
  P2 generated Saharia read from its pool slot 1 (continent 3), if it still passes the current checker; the island then goes to index 2 and later.
  Each map passes the static checker as a set with the three originals (asserted)."""
  orig_maps = [original[offsets.MAP_ROM + k * MAP:offsets.MAP_ROM + (k + 1) * MAP] for k in range(4)]
  gen = None
  if gen_rom and Path(gen_rom).is_file():
    data = Path(gen_rom).read_bytes()
    gen = data[offsets.MAP_POOL_SLOT1 + 3 * MAP:offsets.MAP_POOL_SLOT1 + 4 * MAP]
    assert len(gen) == MAP and gen != orig_maps[3]
    if _check_set(original, 3, gen):   # the P2 map predates later checker rules (R15+, iteration 2): use an island instead
      gen = None
  pool = []
  for k in range(4):
    maps, i = [], 1
    while len(maps) < n - 1:
      if k == 3 and gen is not None and i == 1:
        m = gen
      else:
        size = PLACEHOLDER_SIZES[(i - 1) % len(PLACEHOLDER_SIZES)]
        skip = (k * 5 + i)
        for attempt in range(40):
          m, _ = _island(orig_maps[k], *size, skip + 11 * attempt)
          if not _check_set(original, k, m):
            break
        else:
          raise AssertionError(f"no placeholder spot passes the checker (continent {k}, index {i})")
      errs = _check_set(original, k, m)
      assert not errs, f"placeholder {CONT[k]} {i} fails the checker: {errs[:2]}"
      maps.append(m)
      i += 1
    pool.append(maps)
  return pool


def _check_set(original, k, m):
  """Checker errors of the four-map set: continent k = `m`, the other three the originals."""
  maps = [original[offsets.MAP_ROM + c * MAP:offsets.MAP_ROM + (c + 1) * MAP] for c in range(4)]
  maps[k] = m
  return [str(f) for f in mapcheck.errors(mapcheck.check(mapcheck.MapSet(maps), original))]


def expected_ram_map(rom, original, tuple_):
  """Expected RAM map ($FF9C52, 16 KB) after a new game for the index tuple on built ROM `rom`: the chosen maps with bit 7
  cleared (tiles 0x0B stay: the game re-rolls them) and the three barrier bytes 0x11 (as tools/check_slot1.py)."""
  out = bytearray()
  for k in range(4):
    m = pool_map(rom, k, tuple_[k]) if tuple_[k] else original[offsets.MAP_ROM + k * MAP:offsets.MAP_ROM + (k + 1) * MAP]
    out += bytes(b & 0x7F for b in m)
  for a in (0xFF9E59, 0xFF9E23, 0xFF9DE3):
    out[a - offsets.MAP_RAM] = 0x11
  return bytes(out)
