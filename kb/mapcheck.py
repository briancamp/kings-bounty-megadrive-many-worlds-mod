"""Static map checker: proves a set of four continent maps completable and contract-conformant.

A map set is four 64x64 byte maps in the ROM layout (row-major, row 0 = y 0 = bottom). Raw bytes are checked first
(bit 7 marks object spots), then everything else works on the game's own view: the new-game copy clears bit 7
(`andi.b #$7f`, docs/engine.md "Map data flow at a new game", step 3).

Every rule has an id (R01..) and cites the docs/engine.md section that justifies it (RULES below; tests/py checks
that each cited heading exists). Findings carry the rule id, a short error code, the continent and coordinates.

Completable is proved the strict way (docs/qa-strategy.md, Layer 1): every required tile (each plain-grass tile,
castle gate, town, chest, special spot, sign, army spot) is reachable on foot, or by a boat rented at a reachable
dock, from the King's start, with continents linked by sailing off the map edge. Bridge and flying are not relied on.
"""

import hashlib
import math
from collections import deque
from dataclasses import dataclass, field

from . import offsets, rules as rules_mod

W = H = 64
N = W * H
CONT = offsets.CONTINENTS
KING = 26   # castle table entry of the King's castle

# rule id -> (error code, engine.md heading that justifies it, one-line statement)
RULES = {
  "R01": ("ALPHABET", "Passability (MEASURED)", "only tile values the original maps use"),
  "R02": ("BARRIER", "King's castle valley (MEASURED)", "raw 0x80 only at the three barrier tiles; they are 0x00 after bit 7 is cleared"),
  "R03": ("COUNT", "Map data flow at a new game", "marker counts per continent equal the originals (signs: at most 22)"),
  "R04": ("CASTLE", "Events (MEASURED)", "castles have the full 3x2 body, gate at the table coordinates, approach tile 0x01 below it"),
  "R05": ("TOWN", "Readers (MEASURED + STATIC)", "towns, docks and Town Gate landings sit on the right tiles at the table coordinates"),
  "R06": ("VALLEY", "King's castle valley (MEASURED)", "the King's valley is sealed against 0x00 paths, with no monster spot inside"),
  "R07": ("ARRIVAL", "Continent arrival (MEASURED)", "arrival tiles are water, in a water body that reaches land and the map edge"),
  "R08": ("DESERT_SEA", "Passability (MEASURED)", "desert never touches the sea"),
  "R09": ("UNREACHABLE", "Events (MEASURED)", "every required tile is reachable on foot or by rented boat"),
  "R10": ("EDGE_TILE", "Passability (MEASURED)", "terrain edge and corner tiles match the terrain around them; only the originals' own exceptions pass"),
  "R11": ("ALCOVE", "Hard-coded coordinates (STATIC)", "the Archmage alcove 0x8E sits at Continentia (11,19)"),
  "R12": ("BLOCK2X2", "Passability (MEASURED)", "every terrain tile is in a 2x2 block of its own family; no woods/desert/mountain diagonal-only joins"),
  "R13": ("REWARD_CUT", "Map data flow at a new game", "everything R09 requires stays reachable when no reward spot (raw 0x8B) can be crossed"),
  "R14": ("BOAT_SEA", "Readers (MEASURED + STATIC)", "every town's boat dock lies in the water body of its continent's arrival tile, and that body touches the map edge"),
  "R15": ("NOTCH", "Passability (MEASURED)", "no terrain tile has an other-terrain diagonal neighbour that the tile art cannot draw (square notch); only the originals' own exceptions pass"),
  "R16": ("MONSTER_REGION", "King's castle valley (MEASURED)", "no region of tiles monsters can walk (0x00, army spots) holds more army spots than that continent's original's largest"),
  "R17": ("SPOT_DENSITY", "Map data flow at a new game", "reward and army spots are not packed together: mean number of other spots within 6 steps stays at that continent's original's level"),
  "R18": ("OPEN_FIELD", "Passability (MEASURED)", "no open square of scenery-free tiles larger than that continent's original's largest"),
  "R19": ("POCKET", "Events (MEASURED)", "castles and towns sit in pockets: the mean number of foot tiles within 8 steps of them stays near that continent's original's"),
}

BARRIERS = [(7, 8), (17, 7), (17, 6)]      # offsets.CODE_BARRIER_WRITES; docs/engine.md "King's castle valley"
START = (11, 5)
ALCOVE = (11, 19)
SIGN_CAP = offsets.SIGNS_PER_CONTINENT
MARKERS = (0x85, 0x8A, 0x8B, 0x8C, 0x8E, 0x91)  # raw marker values whose counts must match the originals
REQUIRED_TILES = (0x00, 0x05, 0x0A, 0x0B, 0x0C, 0x0E, 0x10, 0x11)  # normalized values that must be reachable


@dataclass
class Finding:
  rule: str
  continent: int
  message: str
  xy: list = field(default_factory=list)
  severity: str = "error"

  @property
  def code(self):
    return RULES[self.rule][0] if self.rule in RULES else self.rule

  def __str__(self):
    where = "" if self.continent is None else f"{CONT[self.continent]} "
    pts = ""
    if self.xy:
      pts = " at " + ", ".join(f"({x},{y})" for x, y in self.xy[:6]) + (" ..." if len(self.xy) > 6 else "")
    return f"{self.severity.upper():5} {self.rule} {self.code}: {where}{self.message}{pts}"


class MapSet:
  """Four raw continent maps, 4096 bytes each."""

  def __init__(self, maps):
    maps = [bytes(m) for m in maps]
    if len(maps) != 4 or any(len(m) != N for m in maps):
      raise ValueError("a map set is four maps of 4096 bytes")
    self.raw = maps
    self.norm = [bytes(t & 0x7F for t in m) for m in maps]   # what the game sees after 0x2778

  @classmethod
  def from_rom(cls, data, base=offsets.MAP_ROM):
    return cls([data[base + k * N: base + (k + 1) * N] for k in range(4)])

  @classmethod
  def from_dir(cls, path):
    from pathlib import Path
    names = [n.lower() for n in CONT]
    return cls([(Path(path) / f"{n}.bin").read_bytes() for n in names])

  def tile(self, k, x, y):
    """Normalized tile; off-map reads 0x48 like the game (Validmove 0x4A96)."""
    return self.norm[k][y * W + x] if 0 <= x < W and 0 <= y < H else 0x48

  def raw_tile(self, k, x, y):
    return self.raw[k][y * W + x]

  def digest(self):
    return hashlib.sha1(b"".join(self.raw)).hexdigest()[:12]


class Tables:
  """The game's per-site coordinate tables, read from a ROM image."""

  def __init__(self, data):
    def tab(a, n):
      return [data[a + i] for i in range(n)]
    cx, cy = tab(offsets.CASTLE_X, 27), tab(offsets.CASTLE_Y, 27)
    cc = tab(offsets.CASTLE_CONTINENT[0], 26) + [0]
    self.castles = [(cc[i], cx[i], cy[i]) for i in range(27)]        # (continent, gate x, gate y); 26 = King
    tx, ty = tab(offsets.TOWN_X, 26), tab(offsets.TOWN_Y, 26)
    self.towns = [(cc[i], tx[i], ty[i]) for i in range(26)]          # town i is on castle i's continent
    self.docks = list(zip(tab(offsets.BOAT_X, 26), tab(offsets.BOAT_Y, 26)))
    self.town_gates = list(zip(tab(offsets.TOWNGATE_X, 26), tab(offsets.TOWNGATE_Y, 26)))
    self.arrival = [(tab(offsets.CONTINENT_ENTRY_X, 4)[k], tab(offsets.CONTINENT_ENTRY_Y, 4)[k]) for k in range(4)]


def n4(x, y):
  return ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))


def n8(x, y):
  return tuple((x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy)


def inb(x, y):
  return 0 <= x < W and 0 <= y < H


EDGE_BASE = {"W": 0x14, "F": 0x21, "D": 0x2E, "M": 0x3B}   # terrain families: 13 tiles each, see docs/engine.md R10
_CORNER = {"W": {"NE": 0, "NW": 1, "SW": 2, "SE": 3}, "F": {"NW": 0, "SW": 1, "NE": 2, "SE": 3}}
_CORNER["D"] = _CORNER["M"] = _CORNER["F"]
_EDGE = {"E": 8, "W": 9, "N": 10, "S": 11}
_INNER = {"SE": 4, "NE": 5, "SW": 6, "NW": 7}


def edge_family(t):
  """Terrain family letter of a normalized tile: W water, F woods, D desert, M mountains, G anything else."""
  return "W" if 0x14 <= t <= 0x20 else "F" if 0x21 <= t <= 0x2D else "D" if 0x2E <= t <= 0x3A else "M" if 0x3B <= t <= 0x47 else "G"


def edge_wanted(tile, x, y):
  """Tile value the terrain around (x, y) implies, for `tile(x, y)` = normalized value (in bounds only).

  Returns None for a non-terrain tile or one with no constraint, -1 when no art exists for the shape (1x1 blob, 1-wide
  strip, peninsula: the 2x2 rule), else the wanted value."""
  f = edge_family(tile(x, y))
  if f == "G":
    return None

  def other(dx, dy):
    return inb(x + dx, y + dy) and edge_family(tile(x + dx, y + dy)) != f
  sides = "".join(s for s, (dx, dy) in zip("NESW", ((0, 1), (1, 0), (0, -1), (-1, 0))) if other(dx, dy))
  if not sides:
    dg = [s for s, (dx, dy) in {"NE": (1, 1), "SE": (1, -1), "SW": (-1, -1), "NW": (-1, 1)}.items() if other(dx, dy)]
    want = 12 if not dg else _INNER[dg[0]] if len(dg) == 1 else None
  elif len(sides) == 1:
    want = _EDGE[sides]
  elif sides in ("NE", "NW", "ES", "SW"):
    want = _CORNER[f]["SE" if sides == "ES" else sides]
  else:
    want = -1
  return None if want is None else want if want < 0 else EDGE_BASE[f] + want


def edge_mismatches(maps):
  """Per continent, the terrain tiles whose value differs from the one their surroundings imply."""
  out = []
  for k in range(4):
    def tile(x, y, k=k):
      return maps.tile(k, x, y)
    out.append([(x, y) for y in range(H) for x in range(W)
                if (w := edge_wanted(tile, x, y)) is not None and tile(x, y) != w])
  return out


def block2x2_violations(tile):
  """The DOS 2x2 rule on a tile reader `tile(x, y)` (normalized values; off-map is not terrain), whole 64x64 map.

  Returns (lone, diagonal): `lone` = terrain tiles that lie in no 2x2 block of their own family; `diagonal` = pairs
  ((x1, y1), (x2, y2), family) of same-family tiles that meet only diagonally, the other two cells of that 2x2 window
  being of another family (grass or other terrain)."""
  fam = {}

  def f(x, y):
    if (x, y) not in fam:
      fam[(x, y)] = edge_family(tile(x, y)) if inb(x, y) else "G"
    return fam[(x, y)]
  lone = [(x, y) for y in range(H) for x in range(W) if f(x, y) != "G" and not any(
      all(f(x + dx + i, y + dy + j) == f(x, y) for i in (0, 1) for j in (0, 1)) for dx in (-1, 0) for dy in (-1, 0))]
  diag = []
  for y in range(-1, H):
    for x in range(-1, W):
      a, b, c, d = f(x, y), f(x + 1, y), f(x, y + 1), f(x + 1, y + 1)
      if a != "G" and a == d and b != a and c != a:
        diag.append(((x, y), (x + 1, y + 1), a))
      if b != "G" and b == c and a != b and d != b:
        diag.append(((x + 1, y), (x, y + 1), b))
  return lone, diag


def edge_baseline(rom_data):
  """The original maps' own edge exceptions {(continent, x, y, tile value)} (river art), computed from the original ROM image."""
  maps = MapSet.from_rom(rom_data)
  return {(k, x, y, maps.tile(k, x, y)) for k, tiles in enumerate(edge_mismatches(maps)) for x, y in tiles}


def notches(tile):
  """Terrain tiles the edge art cannot draw: [(family, x, y)] on a tile reader `tile(x, y)` (normalized values, whole map).

  A tile has a notch when an other-family diagonal neighbour (in bounds) has both side neighbours next to that diagonal
  of the tile's own family; the plain inner corner (all four sides own family, exactly one diagonal other) is excluded."""
  out = []
  for y in range(H):
    for x in range(W):
      f = edge_family(tile(x, y))
      if f == "G":
        continue

      def other(dx, dy, f=f, x=x, y=y):
        return inb(x + dx, y + dy) and edge_family(tile(x + dx, y + dy)) != f
      sides = [d for d in ((1, 0), (-1, 0), (0, 1), (0, -1)) if other(*d)]
      diags = [(dx, dy) for dx in (1, -1) for dy in (1, -1) if other(dx, dy)]
      if not sides and len(diags) <= 1:
        continue
      if any(not other(dx, 0) and not other(0, dy) for dx, dy in diags):
        out.append((f, x, y))
  return out


def art_baseline(rom_data):
  """The original maps' own notch tiles {(continent, x, y, tile value)}, computed from the original ROM image."""
  maps = MapSet.from_rom(rom_data)
  return {(k, x, y, maps.tile(k, x, y)) for k in range(4) for _, x, y in notches(lambda a, b, k=k: maps.tile(k, a, b))}


def notch_tiles(maps, k):
  """Notch tiles of continent k of a MapSet: [(x, y)] (see `notches`)."""
  return [(x, y) for _, x, y in notches(lambda a, b: maps.tile(k, a, b))]


def ring(maps, k, x, y):
  """Normalized values of the 3x3 neighbourhood of (x, y), row by row from y-1 (None off the map)."""
  return tuple(maps.tile(k, x + dx, y + dy) if inb(x + dx, y + dy) else None for dy in (-1, 0, 1) for dx in (-1, 0, 1))


def art_rings(rom_data):
  """The originals' notch tiles with their 3x3 neighbourhoods {(continent, x, y, value): ring}."""
  maps = MapSet.from_rom(rom_data)
  return {(k, x, y, maps.tile(k, x, y)): ring(maps, k, x, y) for k in range(4) for x, y in notch_tiles(maps, k)}


def army_regions(raw):
  """Regions monsters can walk: 4-connected tiles that are 0x00 or an army spot (raw 0x91). The raw 0x80 barrier tiles are
  not walkable: Play writes 0x11 on them at every start (docs/engine.md "King's castle valley"). Returns the army spots of
  each region that holds any: [[(x, y)]]."""
  norm = [t & 0x7F for t in raw]
  seen, out = set(), []
  for i, v in enumerate(raw):
    p = (i % W, i // W)
    if v != 0x91 or p in seen:
      continue
    seen.add(p)
    dq, armies = deque([p]), []
    while dq:
      a = dq.popleft()
      if raw[a[1] * W + a[0]] == 0x91:
        armies.append(a)
      for q in n4(*a):
        if q not in seen and inb(*q) and (norm[q[1] * W + q[0]] == 0 and raw[q[1] * W + q[0]] != 0x80 or raw[q[1] * W + q[0]] == 0x91):
          seen.add(q)
          dq.append(q)
    out.append(sorted(armies))
  return out


def spot_density(raw, foot_ok, steps=6):
  """Mean number of other reward (0x8B) or army (0x91) spots within `steps` foot steps of a spot (4-connected BFS over
  foot-passable tiles), over all such spots; 0.0 without spots."""
  spots = {(i % W, i // W) for i, v in enumerate(raw) if v in (0x8B, 0x91)}
  total = 0
  for a in spots:
    dist, dq = {a: 0}, deque([a])
    while dq:
      p = dq.popleft()
      if dist[p] >= steps:
        continue
      for q in n4(*p):
        if q not in dist and inb(*q) and (raw[q[1] * W + q[0]] & 0x7F) in foot_ok:
          dist[q] = dist[p] + 1
          dq.append(q)
          total += q in spots
  return total / len(spots) if spots else 0.0


def open_square(norm):
  """Largest axis-aligned square of tiles without scenery (terrain family tile or castle tile 0x01-0x07; off-map is
  scenery). Returns (side, (x, y) of its lowest-left tile)."""
  def scenery(t):
    return edge_family(t) != "G" or 1 <= t <= 7
  best, corner = 0, None
  size = [[0] * (W + 1) for _ in range(H + 1)]
  for y in range(H):
    for x in range(W):
      if not scenery(norm[y * W + x]):
        size[y + 1][x + 1] = 1 + min(size[y][x + 1], size[y + 1][x], size[y][x])
        if size[y + 1][x + 1] > best:
          best, corner = size[y + 1][x + 1], (x + 1 - best, y + 1 - best)
  return best, corner


POCKET_STEPS = 8          # R19: foot steps counted from each castle gate and town
POCKET_MARGIN = 1.5       # R19: a continent's limit is its original's mean times this, rounded up


def pocket_reach(raw, k, tables, foot_ok, steps=POCKET_STEPS):
  """Mean over continent k's castle gates and towns (table coordinates) of the foot tiles within `steps` 4-connected foot
  steps (the start counts; foot-passable tiles only). Small when every site sits in a pocket with one-cell corridors out
  (the originals: 18-23, Saharia's sand 52); large on open ground."""
  starts = [(x, y) for c, x, y in tables.castles if c == k] + [(x, y) for c, x, y in tables.towns if c == k]
  total = 0
  for a in starts:
    dist, dq = {a: 0}, deque([a])
    while dq:
      p = dq.popleft()
      if dist[p] >= steps:
        continue
      for q in n4(*p):
        if q not in dist and inb(*q) and (raw[q[1] * W + q[0]] & 0x7F) in foot_ok:
          dist[q] = dist[p] + 1
          dq.append(q)
    total += len(dist)
  return total / len(starts) if starts else 0.0


def reference_limits(rom_data, passability):
  """The limits R16-R19 use, per continent [Continentia, Forestria, Archipelia, Saharia], each measured on that continent's
  original map (rules.json "checker" section; tests/py/test_mapcheck.py recomputes it): the largest number of army spots in one walkable region (R16), the spot
  density rounded up to 0.1, plus 0.1 (R17), the largest open square (R18), the pocket reach times POCKET_MARGIN, rounded
  up (R19)."""
  maps = MapSet.from_rom(rom_data)
  tables = Tables(rom_data)
  foot = {t for row in passability if row["foot"] for t in range(row["tiles"][0], row["tiles"][1] + 1)} - {0x48}
  region = [max(len(r) for r in army_regions(maps.raw[k])) for k in range(4)]
  dens = [round(math.ceil(round(spot_density(maps.raw[k], foot) * 10, 6)) / 10 + 0.1, 1) for k in range(4)]
  field = [open_square(maps.norm[k])[0] for k in range(4)]
  pocket = [math.ceil(round(pocket_reach(maps.raw[k], k, tables, foot) * POCKET_MARGIN, 6)) for k in range(4)]
  return {"monster_region_max": region, "spot_density_max": dens, "open_field_max": field, "pocket_reach_max": pocket}


def limit_of(value, k):
  """A rules.json limit for continent k: a per-continent list, or one number for all (rules v3)."""
  return value[k] if isinstance(value, list) else value


class Checker:
  def __init__(self, maps, tables, rules=None, edge_baseline=None, strict_edges=False, reward_baseline=None, strict_reward=False,
               art_baseline=None, strict_art=False, art_rings=None):
    self.m = maps
    self.t = tables
    self.edge_baseline = edge_baseline or set()   # (continent, x, y, value) of the originals' edge exceptions: warnings only
    self.strict_edges = strict_edges              # every edge mismatch is an error
    self.reward_baseline = reward_baseline or set()   # (continent, x, y, value) the originals' R13 violations: warnings only
    self.strict_reward = strict_reward            # True, or a collection of continents: every R13 violation there is an error (the generators)
    self.art_baseline = art_baseline or set()     # (continent, x, y, value) of the originals' R15 notches: warnings only
    self.art_rings = art_rings or {}              # original notch tile -> its 3x3 ring: excused wherever the ring is unchanged
    self.strict_art = strict_art                  # True, or a collection of continents: every notch there is an error
    self.rules = rules or rules_mod.load()
    spec = self.rules["checker"]
    self.alphabet = set(spec["alphabet_raw"])
    self.counts = spec["counts"]                       # {"0x85": [12, 6, 6, 3], ...}
    self.valley_box = spec["valley_box"]               # [x0, x1, y0, y1]
    self.valley_tiles = spec.get("valley_tiles")       # size of the original valley flood
    self.monster_region_max = spec.get("monster_region_max")   # R16 limit
    self.spot_density_max = spec.get("spot_density_max")       # R17 limit
    self.open_field_max = spec.get("open_field_max")           # R18 limit
    self.pocket_reach_max = spec.get("pocket_reach_max")       # R19 limit (all four: per continent)
    self.vaults = {(v["continent"], x, y) for v in spec["vaults"] for x, y in v["tiles"]}
    pas = self.rules["passability"]
    self.foot_ok, self.sail_ok = set(), set()
    for row in pas:
      for t in range(row["tiles"][0], row["tiles"][1] + 1):
        if row["foot"]:
          self.foot_ok.add(t)
        if row["boat"] == "sails":
          self.sail_ok.add(t)
    self.foot_ok.discard(0x48)   # walking off the map leads nowhere
    self.sail_ok.discard(0x48)
    self.findings = []

  # ---- helpers
  def add(self, rule, k, msg, xy=(), severity="error"):
    self.findings.append(Finding(rule, k, msg, list(xy), severity))

  def positions(self, k, raw_value, norm=False):
    arr = self.m.norm[k] if norm else self.m.raw[k]
    return [(i % W, i // W) for i, v in enumerate(arr) if v == raw_value]

  def foot(self, k, x, y):
    return inb(x, y) and self.m.tile(k, x, y) in self.foot_ok

  def sail(self, k, x, y):
    return inb(x, y) and self.m.tile(k, x, y) in self.sail_ok

  def components(self, k, ok):
    """Label 4-connected components of tiles accepted by `ok`; returns (label grid as dict, members list)."""
    label, members = {}, []
    for y in range(H):
      for x in range(W):
        if (x, y) in label or not ok(k, x, y):
          continue
        cid = len(members)
        label[(x, y)] = cid
        mem, dq = [(x, y)], deque([(x, y)])
        while dq:
          p = dq.popleft()
          for q in n4(*p):
            if q not in label and ok(k, *q):
              label[q] = cid
              mem.append(q)
              dq.append(q)
        members.append(mem)
    return label, members

  # ---- rules
  def check_alphabet(self):                                           # R01
    for k in range(4):
      bad = sorted({v for v in self.m.raw[k] if v not in self.alphabet})
      if bad:
        xy = [(i % W, i // W) for i, v in enumerate(self.m.raw[k]) if v in bad]
        self.add("R01", k, f"{len(xy)} tiles with values outside the original alphabet ({', '.join(f'0x{v:02X}' for v in bad)})", xy)

  def check_barriers(self):                                           # R02
    for k in range(4):
      places = self.positions(k, 0x80)
      want = BARRIERS if k == 0 else []
      extra = [p for p in places if p not in want]
      if extra:
        self.add("R02", k, "raw 0x80 outside the barrier tiles", extra)
    for x, y in BARRIERS:
      if self.m.tile(0, x, y) != 0x00:
        self.add("R02", 0, "barrier tile is not 0x00 once bit 7 is cleared", [(x, y)])

  def check_counts(self):                                             # R03
    for v in MARKERS:
      for k in range(4):
        have, want = len(self.positions(k, v)), self.counts[f"0x{v:02X}"][k]
        if have != want:
          self.add("R03", k, f"{have} markers 0x{v:02X}, the originals have {want}")
    for k in range(4):
      signs = self.positions(k, 0x90)
      if len(signs) > SIGN_CAP:
        self.add("R03", k, f"{len(signs)} signs 0x90, the sign table holds {SIGN_CAP}", signs)

  def check_castles(self):                                            # R04
    body = {(-1, 0): 3, (0, 0): 5, (1, 0): 7, (-1, 1): 2, (0, 1): 4, (1, 1): 6, (0, -1): 1}
    claimed = {k: set() for k in range(4)}
    gates = {k: set() for k in range(4)}
    for i, (k, gx, gy) in enumerate(self.t.castles):
      gates[k].add((gx, gy))
      for (dx, dy), want in body.items():
        if self.m.tile(k, gx + dx, gy + dy) != want:
          self.add("R04", k, f"castle {i} (gate table entry): tile {self.m.tile(k, gx + dx, gy + dy):#04x} at offset ({dx},{dy}), want {want:#04x}", [(gx, gy)])
          break
      claimed[k].update((gx + dx, gy + dy) for dx, dy in body)
      if self.m.raw_tile(k, gx, gy) != 0x85:
        self.add("R04", k, f"castle {i}: gate tile is not raw 0x85", [(gx, gy)])
    for k in range(4):
      stray = [p for p in self.positions(k, 0x85) if p not in gates[k]]
      if stray:
        self.add("R04", k, "gate marker 0x85 away from the castle table coordinates", stray)
      # body tiles 0x02-0x04, 0x06, 0x07 and approach 0x01 outside any castle: only whole 2x2 blocks (02 06 / 03 07) are allowed
      loose = set()
      for i, v in enumerate(self.m.norm[k]):
        p = (i % W, i // W)
        if v in (1, 2, 3, 4, 6, 7) and p not in claimed[k]:
          loose.add(p)
      blocks = set()
      for x, y in loose:
        if self.m.tile(k, x, y) == 2 and self.m.tile(k, x + 1, y) == 6 and self.m.tile(k, x, y - 1) == 3 and self.m.tile(k, x + 1, y - 1) == 7:
          blocks.update([(x, y), (x + 1, y), (x, y - 1), (x + 1, y - 1)])
      stray = sorted(loose - blocks)
      if stray:
        self.add("R04", k, f"{len(stray)} castle-body or approach tiles outside any castle or 2x2 block", stray)

  def check_towns(self):                                              # R05
    for i, (k, x, y) in enumerate(self.t.towns):
      if self.m.raw_tile(k, x, y) != 0x8A:
        self.add("R05", k, f"town {chr(65 + i)}: no raw 0x8A at the town table coordinates", [(x, y)])
      dx, dy = self.t.docks[i]
      if not 0x14 <= self.m.tile(k, dx, dy) <= 0x20:
        self.add("R05", k, f"town {chr(65 + i)}: boat dock tile is not water", [(dx, dy)])
      gx, gy = self.t.town_gates[i]
      if self.m.tile(k, gx, gy) != 0x00:
        self.add("R05", k, f"town {chr(65 + i)}: Town Gate landing tile is not plain grass", [(gx, gy)])
    for k in range(4):
      want = {(x, y) for kk, x, y in self.t.towns if kk == k}
      stray = [p for p in self.positions(k, 0x8A) if p not in want]
      if stray:
        self.add("R05", k, "town marker 0x8A away from the town table coordinates", stray)

  def check_alcove(self):                                             # R11
    for k in range(4):
      places = self.positions(k, 0x8E)
      want = [ALCOVE] if k == 0 else []
      if places != want:
        self.add("R11", k, f"Archmage alcove marker 0x8E must be exactly {want or 'absent'}", places)

  def check_valley(self):                                             # R06
    k = 0
    seen, dq = {START}, deque([START])
    while dq:
      for q in n8(*dq.popleft()):
        if inb(*q) and q not in seen and q not in BARRIERS and self.m.tile(k, *q) == 0x00:
          seen.add(q)
          dq.append(q)
    x0, x1, y0, y1 = self.valley_box
    out = sorted(p for p in seen if not (x0 <= p[0] <= x1 and y0 <= p[1] <= y1))
    if self.m.tile(k, *START) != 0x00:
      self.add("R06", k, "start tile (11,5) is not plain grass", [START])
    if out:
      self.add("R06", k, f"valley opened: 0x00 path from the start leaves the valley box {self.valley_box} ({len(seen)} tiles reached)", out)
    elif self.valley_tiles is not None and len(seen) != self.valley_tiles:
      self.add("R06", k, f"valley changed: {len(seen)} tiles reached from the start, the originals' valley has {self.valley_tiles}")
    near = {q for p in seen for q in n8(*p)} | seen
    spots = sorted(p for p in near if inb(*p) and self.m.tile(k, *p) == 0x11 and p not in BARRIERS)
    if spots:
      self.add("R06", k, "monster spot 0x91 inside or next to the valley", spots)
    for b in BARRIERS:
      if not any(q in seen for q in n8(*b)):
        self.add("R06", k, "barrier tile is not next to the valley interior", [b])

  def check_arrival(self):                                            # R07
    for k in range(4):
      x, y = self.t.arrival[k]
      if not (inb(x, y) and 0x14 <= self.m.tile(k, x, y) <= 0x20):
        self.add("R07", k, "arrival tile is not water", [(x, y)])
        continue
      label, members = self.components(k, self.sail)
      comp = members[label[(x, y)]]
      if not any(self.foot(k, *q) for p in comp for q in n4(*p)):
        self.add("R07", k, "arrival water body touches no land", [(x, y)])
      if not any(p[0] in (0, W - 1) or p[1] in (0, H - 1) for p in comp):
        self.add("R07", k, "arrival water body does not reach the map edge", [(x, y)])

  def check_desert_sea(self):                                         # R08
    for k in range(4):
      label, members = self.components(k, lambda kk, x, y: 0x14 <= self.m.tile(kk, x, y) <= 0x20)
      special = {self.t.arrival[k]} | {d for i, d in enumerate(self.t.docks) if self.t.towns[i][0] == k}
      sea = set()
      for cid, comp in enumerate(members):
        if any(p in special or p[0] in (0, W - 1) or p[1] in (0, H - 1) for p in comp):
          sea.add(cid)
      bad = []
      for y in range(H):
        for x in range(W):
          if 0x2E <= self.m.tile(k, x, y) <= 0x3A and any(label.get(q) in sea for q in n4(x, y)):
            bad.append((x, y))
      if bad:
        self.add("R08", k, f"{len(bad)} desert tiles touch the sea (a water body with a dock, arrival tile or map-edge tile)", bad)

  # ---- reachability (R09)
  def reach(self, cut=False):
    """Fixpoint of foot, boat and continent links from the King's start. Returns per-continent foot and sail sets.

    With `cut` (R13) a reward spot (raw 0x8B) is an endpoint only: it is reached when a neighbour is, but the hero never
    walks on through it (the new-game shuffle may make it a teleport cave) and never boards a boat from it."""
    def stop(k, p):
      return cut and self.m.raw_tile(k, *p) == 0x8B
    foot = [set() for _ in range(4)]
    sailable = [set() for _ in range(4)]          # water component ids the hero has a boat in
    seeds = [[] for _ in range(4)]
    seeds[0].append(START)
    water = [self.components(k, self.sail) for k in range(4)]
    exit_edge = [False] * 4
    arrived = [False] * 4
    changed = True
    while changed:
      changed = False
      for k in range(4):
        # foot flood
        dq = deque(s for s in seeds[k] if s not in foot[k] and self.foot(k, *s))
        for s in dq:
          foot[k].add(s)
        while dq:
          p = dq.popleft()
          if stop(k, p):
            continue
          for q in n4(*p):
            if q not in foot[k] and self.foot(k, *q):
              foot[k].add(q)
              dq.append(q)
              changed = True
        seeds[k] = []
        label, members = water[k]
        # rent a boat at every reachable town whose dock is boardable
        for i, (kk, tx, ty) in enumerate(self.t.towns):
          if kk != k or (tx, ty) not in foot[k]:
            continue
          d = self.t.docks[i]
          if d in label and label[d] not in sailable[k] and any(q in foot[k] and not stop(k, q) for q in n4(*d)):
            sailable[k].add(label[d])
            changed = True
        # sail: disembark on every land tile next to a sailable water body; note edge exits
        for cid in list(sailable[k]):
          for p in members[cid]:
            if p[0] in (0, W - 1) or p[1] in (0, H - 1):
              exit_edge[k] = True
            for q in n4(*p):
              if q not in foot[k] and self.foot(k, *q):
                seeds[k].append(q)
                changed = True
      # sail off an edge to the other continents' arrival tiles
      for k in range(4):
        if exit_edge[k]:
          for j in range(4):
            if j != k and not arrived[j]:
              arrived[j] = True
              ax, ay = self.t.arrival[j]
              if (ax, ay) in water[j][0]:
                sailable[j].add(water[j][0][(ax, ay)])
              changed = True
    return foot, water, sailable, arrived

  def unreachable(self, cut=False):
    """Required tiles that the strict model cannot reach: {continent: {normalized value: [(x, y)]}} plus arrival flags."""
    foot, water, sailable, arrived = self.reach(cut)
    out = {}
    for k in range(4):
      reached = set(foot[k])
      for cid in sailable[k]:
        reached.update(water[k][1][cid])
      for i, v in enumerate(self.m.norm[k]):
        p = (i % W, i // W)
        if v in REQUIRED_TILES and p not in reached:
          out.setdefault(k, {}).setdefault(v, []).append(p)
    return out, arrived

  def check_reach(self):                                              # R09
    out, arrived = self.unreachable()
    names = {0x0A: "town", 0x05: "castle gate", 0x0B: "chest", 0x0C: "dwelling spot", 0x0E: "alcove", 0x10: "sign", 0x11: "army spot"}
    for k in range(4):
      if k != 0 and not arrived[k]:
        self.add("R09", k, "no sailing route from the other continents reaches this continent's arrival tile")
      vault = []
      for v, pts in sorted(out.get(k, {}).items()):
        vault += [p for p in pts if (k, *p) in self.vaults]
        pts = [p for p in pts if (k, *p) not in self.vaults]
        if not pts:
          continue
        if v == 0x00:
          self.add("R09", k, f"{len(pts)} plain-grass tiles unreachable", pts)
        else:
          self.add("R09", k, f"{len(pts)} {names[v]}{'s' if len(pts) > 1 else ''} unreachable", pts)
      if vault:
        self.add("R09", k, f"{len(vault)} tiles in a known vault that needs flying troops (allowed: same tiles as the original)", sorted(vault), "info")

  # ---- reward spots as chokepoints (R13)
  def reward_cut(self):
    """Required tiles that R09 reaches but the cut model (reward spots never crossed) does not: [(continent, x, y, value)]."""
    plain, _ = self.unreachable()
    cut, _ = self.unreachable(cut=True)
    return [(k, *p, v) for k in range(4) for v, pts in sorted(cut.get(k, {}).items()) for p in pts
            if p not in plain.get(k, {}).get(v, []) and (k, *p) not in self.vaults]

  def blockers(self, bad):
    """Per continent, the reward spots on the only way in: reached spots (cut model) next to the walkable region that holds
    the cut tiles `bad` [(k, x, y, value)]. Returns {k: sorted [(x, y)]}."""
    foot = self.reach(cut=True)[0]
    out = {}
    for k in sorted({b[0] for b in bad}):
      seen, dq = set(), deque((x, y) for kk, x, y, _ in bad if kk == k)
      seen.update(dq)
      found = set()
      while dq:
        for q in n4(*dq.popleft()):
          if q in seen or not self.foot(k, *q):
            continue
          if q in foot[k]:
            if self.m.raw_tile(k, *q) == 0x8B:
              found.add(q)
          else:
            seen.add(q)
            dq.append(q)
      out[k] = sorted(found)
    return out

  def is_old_cut(self, b):
    """True for an R13 cut tile (k, x, y, value) that the originals' baseline excuses."""
    strict = self.strict_reward is True or (self.strict_reward and b[0] in self.strict_reward)
    return b in self.reward_baseline and not strict

  def check_reward_cut(self):
    """Baseline-relative like R10: the originals' own violations (reward spots inside one-tile mountain passes) are
    warnings, any other cut tile is an error (all of them if strict_reward)."""
    names = {0x0A: "towns", 0x05: "castle gates", 0x0B: "reward spots", 0x0C: "dwelling spots", 0x0E: "alcoves",
             0x10: "signs", 0x11: "army spots", 0x00: "plain-grass tiles"}
    bad = self.reward_cut()
    gate = self.blockers([b for b in bad if not self.is_old_cut(b)])
    for old_flag in (False, True):
      sel = [b for b in bad if self.is_old_cut(b) == old_flag]
      for k in range(4):
        for v in sorted({b[3] for b in sel if b[0] == k}):
          pts = [(x, y) for kk, x, y, vv in sel if kk == k and vv == v]
          if old_flag:
            self.add("R13", k, f"{len(pts)} {names[v]} cut off when reward spots cannot be crossed, as in the original maps", pts, "warn")
          else:
            spots = ", ".join(f"({x},{y})" for x, y in gate.get(k, [])[:6])
            self.add("R13", k, f"{len(pts)} {names[v]} reachable only through a reward spot (it may become a teleport cave), "
                     f"which are the spots {spots}", pts)

  # ---- edge tiles (R10)
  def check_edges(self):
    """Mismatches the original maps already have are warnings; any other mismatch is an error (all, if strict)."""
    for k, bad in enumerate(edge_mismatches(self.m)):
      old = [p for p in bad if (k, *p, self.m.tile(k, *p)) in self.edge_baseline and not self.strict_edges]
      new = [p for p in bad if p not in old]
      if new:
        self.add("R10", k, f"{len(new)} terrain tiles whose edge variant differs from the one the neighbours imply (not an exception of the originals)", new)
      if old:
        self.add("R10", k, f"{len(old)} terrain tiles whose edge variant differs, as in the original maps", old, "warn")

  # ---- 2x2 blocks (R12)
  def check_blocks(self):
    """No baseline: the originals have no lone tile and no woods/desert/mountain diagonal join. They have exactly one
    water diagonal (Archipelia, river art at (5,12)-(6,13)); water diagonals are warnings. A lone tile whose shape has no
    art at all (edge_wanted == -1: 1x1 blob, 1-wide strip, peninsula) is reported by R10 only."""
    for k in range(4):
      def tile(x, y, k=k):
        return self.m.tile(k, x, y)
      lone, diag = block2x2_violations(tile)
      lone = [p for p in lone if edge_wanted(tile, *p) != -1]   # shapes without art are R10's finding already
      if lone:
        self.add("R12", k, f"{len(lone)} terrain tiles in no 2x2 block of their own terrain", lone)
      hard = [p for a, b, fm in diag if fm != "W" for p in (a, b)]
      soft = [p for a, b, fm in diag if fm == "W" for p in (a, b)]
      if hard:
        self.add("R12", k, f"{len(hard) // 2} woods/desert/mountain diagonal-only joins", hard)
      if soft:
        self.add("R12", k, f"{len(soft) // 2} water diagonal-only joins, as in the original maps", soft, "warn")

  # ---- boat docks in the open sea (R14)
  def check_boat_sea(self):
    """Docks that are not water are R05's finding; here a water dock must be in the arrival tile's body, which reaches the edge."""
    for k in range(4):
      ax, ay = self.t.arrival[k]
      if not (inb(ax, ay) and 0x14 <= self.m.tile(k, ax, ay) <= 0x20):
        continue   # R07's finding
      label, members = self.components(k, lambda kk, x, y: 0x14 <= self.m.tile(kk, x, y) <= 0x20)
      sea = label[(ax, ay)]
      edge = any(p[0] in (0, W - 1) or p[1] in (0, H - 1) for p in members[sea])
      bad = [(chr(65 + i), d) for i, d in enumerate(self.t.docks) if self.t.towns[i][0] == k and d in label and label[d] != sea]
      if bad:
        self.add("R14", k, f"{len(bad)} towns ({', '.join(n for n, _ in bad)}) have their boat dock outside the open sea (the water body of the "
                 f"arrival tile): a boat there sails on an inland lake", [d for _, d in bad])
      if not edge:
        self.add("R14", k, "the water body of the arrival tile does not reach the map edge", [(ax, ay)])

  # ---- edge art notches (R15)
  def check_notches(self):
    """Baseline-relative like R10/R13: the originals' own notches are warnings (only on continents that are the original
    with local edits), any other is an error (all of them if strict_art). An original notch tile is excused everywhere while
    its 3x3 neighbourhood is identical to the original's (a generated map keeps fixed pieces such as the King's valley)."""
    for k in range(4):
      strict = self.strict_art is True or bool(self.strict_art and k in self.strict_art)
      bad = [(x, y) for _, x, y in notches(lambda x, y, k=k: self.m.tile(k, x, y))]
      old = [p for p in bad if (k, *p, self.m.tile(k, *p)) in self.art_baseline and not strict]
      old += [p for p in bad if p not in old and self.art_rings.get((k, *p, self.m.tile(k, *p))) == ring(self.m, k, *p)]
      new = [p for p in bad if p not in old]
      if new:
        self.add("R15", k, f"{len(new)} terrain tiles with a square notch: an other-terrain diagonal neighbour the tile art cannot draw", new)
      if old:
        self.add("R15", k, f"{len(old)} terrain tiles with a square notch, as in the original maps", old, "warn")

  # ---- monster regions, spot density, open field (R16-R18)
  def check_monster_region(self):
    for k in range(4):
      worst = max(army_regions(self.m.raw[k]), key=len, default=[])
      lim = limit_of(self.monster_region_max, k)
      if len(worst) > lim:
        self.add("R16", k, f"{len(worst)} army spots share one walkable region (0x00 tiles), the original's largest holds {lim}", worst)

  def check_spot_density(self):
    for k in range(4):
      d = spot_density(self.m.raw[k], self.foot_ok)
      lim = limit_of(self.spot_density_max, k)
      if d > lim:
        self.add("R17", k, f"reward and army spots have {d:.2f} others within 6 steps on average, the limit is {lim}")

  def check_open_field(self):
    for k in range(4):
      side, corner = open_square(self.m.norm[k])
      lim = limit_of(self.open_field_max, k)
      if side > lim:
        self.add("R18", k, f"open square of {side}x{side} tiles without scenery (limit {lim}), lower-left corner", [corner])

  def check_pocket(self):
    if self.pocket_reach_max is None:
      return
    for k in range(4):
      r = pocket_reach(self.m.raw[k], k, self.t, self.foot_ok)
      lim = limit_of(self.pocket_reach_max, k)
      if r > lim:
        self.add("R19", k, f"castles and towns reach {r:.1f} foot tiles within {POCKET_STEPS} steps on average (open ground, no pockets), the limit is {lim}")

  def run(self):
    self.findings = []
    self.check_alphabet()
    self.check_barriers()
    self.check_counts()
    self.check_castles()
    self.check_towns()
    self.check_alcove()
    self.check_valley()
    self.check_arrival()
    self.check_desert_sea()
    self.check_reach()
    self.check_edges()
    self.check_blocks()
    self.check_reward_cut()
    self.check_boat_sea()
    self.check_notches()
    self.check_monster_region()
    self.check_spot_density()
    self.check_open_field()
    self.check_pocket()
    return self.findings


_REWARD_BASELINES = {}


def reward_baseline(rom_data):
  """The original maps' own R13 violations {(continent, x, y, value)}, computed from the original ROM image (cached)."""
  key = bytes(rom_data[offsets.MAP_ROM: offsets.MAP_ROM + 4 * N])
  if key not in _REWARD_BASELINES:
    _REWARD_BASELINES[key] = set(Checker(MapSet.from_rom(rom_data), Tables(rom_data)).reward_cut())
  return _REWARD_BASELINES[key]


def check(maps, rom_data, rules=None, strict_edges=False, tables=None, strict_reward=False, strict_art=False):
  """Run every rule on a MapSet. `rom_data` must be the ORIGINAL ROM image: it supplies the coordinate tables (unless
  `tables` is given) and the original maps' edge exceptions and R13 cuts, the baselines R10 and R13 warn about instead of
  failing (`strict_reward`, `strict_art`: True or a collection of continents where R13 or R15 has no baseline)."""
  return Checker(maps, tables or Tables(rom_data), rules, edge_baseline(rom_data), strict_edges,
                 edited_originals(maps, rom_data, reward_baseline(rom_data)), strict_reward,
                 edited_originals(maps, rom_data, art_baseline(rom_data)), strict_art, art_rings(rom_data)).run()


def edited_originals(maps, rom_data, baseline):
  """The part of an R13 or R15 `baseline` that applies to `maps`: only continents that are the original with local edits
  (at least 75% of their tiles equal the original's) keep the excuse; a generated continent has none."""
  orig = MapSet.from_rom(rom_data)
  same = {k for k in range(4) if sum(a == b for a, b in zip(maps.raw[k], orig.raw[k])) >= 0.75 * N}
  return {b for b in baseline if b[0] in same}


def errors(findings):
  return [f for f in findings if f.severity == "error"]


def reference_vaults(rom_data):
  """Tiles of the original maps that need flying troops (strict model cannot reach them): [{continent, tiles}]."""
  maps = MapSet.from_rom(rom_data)
  spec = {"alphabet_raw": [], "counts": {}, "valley_box": [0, 0, 0, 0], "vaults": []}
  base = rules_mod.load()
  rules = dict(base, checker=spec)
  out, _ = Checker(maps, Tables(rom_data), rules).unreachable()
  return [{"continent": k, "tiles": sorted(p for pts in by.values() for p in pts)} for k, by in sorted(out.items())]


def reference_counts(rom_data):
  """Marker counts and the raw tile alphabet measured on the original maps (rules.json "checker" section)."""
  maps = MapSet.from_rom(rom_data)
  counts = {f"0x{v:02X}": [sum(1 for t in maps.raw[k] if t == v) for k in range(4)] for v in MARKERS}
  alphabet = sorted({t for m in maps.raw for t in m})
  return counts, alphabet
