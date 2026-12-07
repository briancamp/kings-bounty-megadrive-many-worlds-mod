"""Broken-map calibration suite for the static checker (docs/qa-strategy.md, Layer 1: "a check never seen failing is
not trusted").

Every variant is made at runtime from the original ROM's four maps: a function edits a copy of the raw bytes (and
sometimes of the coordinate tables), and the plain checker must report exactly the expected set of error codes
(R01..R12 codes from kb/mapcheck.py). Nothing here is a map: only edits and expectations, so nothing ROM-derived is
committed. Scratch output goes to build/brokenmaps/.

  python3 -m kb.brokenmaps            # run all variants, summary + build/brokenmaps/report.txt
  python3 -m kb.brokenmaps --write    # also write each variant's four .bin files (for check_maps.py --dir
                                               # or a test ROM) to build/brokenmaps/NAME/

Each edit returns the (continent, x, y) tiles the checker should point at (`points="edit"` pins the exact finding
coordinates, `contains` only requires some). `msgs` pins a sub-rule: each substring must occur in an error message, so a
variant fails when that one condition is disabled even if another finding carries the same code. Edits are picked
deterministically (first match scanning rows from y = 0, x inner), so the suite is reproducible.

Terrain edits call `Ctx.repair()`, which recomputes the edge and corner art around the changed tiles the way the game's
maps have it; a variant therefore only reports EDGE_TILE when the shape has no art at all (a 1x1 blob, a 1-wide strip),
and then says so.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from . import mapcheck as mc
from .mapcheck import H, W, inb, n4, n8

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "brokenmaps"

MOUNTAINS, DESERTS, WATERS = (0x3B, 0x47), (0x2E, 0x3A), (0x14, 0x20)   # raw value ranges
GRASS, MOUNTAIN, DESERT, WOODS, WATER = 0x00, 0x47, 0x3A, 0x2D, 0x20   # centre variants of each terrain
CROSS = ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))   # a tile and its four neighbours
STRIP = ((0, -1), (0, 0), (0, 1), (0, 2), (1, 0), (-1, 0), (1, 1), (-1, 1))   # two tiles in a column and their sides
SQUARE = tuple((dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
BIG = SQUARE + ((2, 0), (-2, 0), (0, 2), (0, -2))   # a 3x3 with one more tile on each side: deep inside a mass
POND = tuple((dx, dy) for dx in range(-2, 4) for dy in range(-2, 4))    # 6x6 around a 2x2 pond
GATE, TOWN, CHEST, DWELLING, SIGN, ARMY, ALCOVE, BARRIER = 0x85, 0x8A, 0x8B, 0x8C, 0x90, 0x91, 0x8E, 0x80
APPROACH, BODY = 0x01, 0x04


class Ctx:
  """Editable copy of a map set (raw bytes) plus a private copy of the ROM's coordinate tables."""

  def __init__(self, maps, tables):
    self.m = [bytearray(r) for r in maps.raw]
    self.t = tables
    self.touched = [set() for _ in range(4)]

  def get(self, k, x, y):
    return self.m[k][y * W + x]

  def put(self, k, x, y, v):
    self.m[k][y * W + x] = v
    self.touched[k].add((x, y))

  def spots(self, k, value):
    """Raw positions of `value` on continent k, rows from y = 0."""
    return [(i % W, i // W) for i, v in enumerate(self.m[k]) if v == value]

  def fit(self, k, value, cells):
    """First anchor (x, y) where every (x+dx, y+dy) for (dx, dy) in `cells` is raw `value` (an int or a (lo, hi)
    range; stays off the map edge)."""
    lo, hi = value if isinstance(value, tuple) else (value, value)
    for y in range(3, H - 3):
      for x in range(3, W - 3):
        if all(lo <= self.get(k, x + dx, y + dy) <= hi for dx, dy in cells):
          return x, y
    raise LookupError(f"no {len(cells)}-tile fit of {value} on continent {k}")

  def shore(self, k):
    """First plain-grass tile (raw 0x00) with open sea (water) on one 4-side and grass on the other three."""
    for y in range(2, H - 2):
      for x in range(2, W - 2):
        near = [self.get(k, *q) for q in n4(x, y)]
        if k == 0 and 5 <= x <= 18 and y <= 10:   # not the King's valley
          continue
        if self.get(k, x, y) == GRASS and sum(0x14 <= v <= 0x20 for v in near) == 1 and near.count(GRASS) == 3:
          return x, y
    raise LookupError("no shore tile")

  def wall(self, region, k, tile=MOUNTAIN):
    """Replace every 4-neighbour of `region` (a set of (x, y)) that is not in it with a wall tile."""
    for p in sorted(region):
      for q in n4(*p):
        if q not in region and inb(*q):
          self.put(k, *q, tile)

  def repair(self):
    """Give every terrain tile around the edited tiles the edge/corner variant its surroundings imply (where the
    art has one), so an edit does not add EDGE_TILE findings of its own."""
    for k in range(4):
      def tile(x, y, k=k):
        return self.get(k, x, y) & 0x7F
      work = sorted({q for p in self.touched[k] for q in (p, *n8(*p)) if inb(*q)})
      while work:
        p = work.pop()
        want = mc.edge_wanted(tile, *p)
        if want is not None and want >= 0 and self.get(k, *p) != want and self.get(k, *p) < 0x80:
          self.m[k][p[1] * W + p[0]] = want
          work += [q for q in n8(*p) if inb(*q)]


@dataclass
class Variant:
  name: str
  why: str                      # what the broken map is, and the reason for any extra expected code
  edit: object                  # Ctx -> list of (k, x, y) the checker should point at
  codes: frozenset              # expected error codes, exactly
  points: object = None         # None: unchecked; "edit": the edit's tiles exactly; or an explicit set of (k, x, y)
  n_errors: int = None          # exact number of error findings, when deterministic
  contains: tuple = ()          # (k, x, y) tiles that must be among the error findings' coordinates
  msgs: tuple = ()              # substrings that must each occur in some error message (pins one sub-rule)


# ---- helpers shared by edits
def start_landmass_towns(c):
  """Indices of the towns on the King's start landmass (foot component of the start tile)."""
  chk = mc.Checker(mc.MapSet([bytes(m) for m in c.m]), c.t)
  label, members = chk.components(0, chk.foot)
  comp = set(members[label[mc.START]])
  return [i for i, (k, x, y) in enumerate(c.t.towns) if k == 0 and (x, y) in comp]


def into_mountain(c, k, source, value):
  """Move a marker: the last `source` spot of continent k becomes grass, `value` goes into a mountain mass."""
  gone = c.spots(k, source)[-1]
  x, y = c.fit(k, MOUNTAINS, BIG)
  c.put(k, *gone, GRASS)
  c.put(k, x, y, value)
  c.repair()
  return [(k, x, y)]


# ---- edits (each returns the tiles to be flagged)
def town_walled(c):
  """Town 15 (Continentia) with its Town Gate landing, both sealed by mountains (1x1 wall tiles have no art)."""
  _, x, y = c.t.towns[15]
  region = {(x, y), c.t.town_gates[15]}
  c.wall(region, 0)
  return [(0, *p) for p in sorted(region)]


def island_no_dock(c):
  """Town X is the island town of Archipelia (3-tile island); its dock tile becomes grass."""
  c.put(2, *c.t.docks[23], GRASS)
  c.repair()
  return [(2, *c.t.docks[23])]


def dock_land_mainland(c):
  c.put(0, *c.t.docks[10], GRASS)
  c.repair()
  return [(0, *c.t.docks[10])]


def boats_from_unreachable_towns(c):
  """The start landmass's docks become grass: only towns on other, unreachable islands still have a dock."""
  for i in start_landmass_towns(c):
    c.put(0, *c.t.docks[i], GRASS)
  c.repair()
  return [(0, *c.t.docks[i]) for i in start_landmass_towns(c)]


def dock_not_boardable(c):
  """The start landmass's docks move (table edit, as M2 will) to open water with no land beside them."""
  x, y = c.fit(0, WATERS, CROSS)
  for i in start_landmass_towns(c):
    c.t.docks[i] = (x, y)
  return []


def castle_gate_walled(c):
  _, gx, gy = c.t.castles[2]
  for q in ((gx - 1, gy - 1), (gx + 1, gy - 1), (gx, gy - 2)):   # around the 0x01 approach tile, the gate's only open side
    c.put(0, *q, MOUNTAIN)
  return [(0, gx, gy)]


def valley_opened(c):
  """Turn (18,5), the mountain between the valley's east end (17,5) and the grass at (19,4), into grass."""
  c.put(0, 18, 5, GRASS)
  c.repair()
  return [(0, 18, 5)]


def valley_diagonal_leak(c):
  """A grass tile that joins the valley to the outside only diagonally (4-connected movement would not leak)."""
  chk = mc.Checker(mc.MapSet([bytes(m) for m in c.m]), c.t)
  seen, todo = {mc.START}, [mc.START]
  while todo:
    for q in n8(*todo.pop()):
      if inb(*q) and q not in seen and q not in mc.BARRIERS and chk.m.tile(0, *q) == 0:
        seen.add(q)
        todo.append(q)
  for y in range(H):
    for x in range(W):
      if chk.m.tile(0, x, y) < 0x3B or any(q in seen for q in n4(x, y)):
        continue
      if any(q in seen for q in n8(x, y)) and any(inb(*q) and q not in seen and chk.m.tile(0, *q) == 0 and q not in mc.BARRIERS
                                                  for q in n4(x, y)):
        c.put(0, x, y, GRASS)
        c.repair()
        return [(0, x, y)]
  raise LookupError("no diagonal valley leak")


def barrier_to_wall(c):
  c.put(0, 17, 6, MOUNTAIN)   # (17,7) stays open, so the valley's other exit and the grass behind it stay reachable
  c.repair()
  return [(0, 17, 6)]


def barrier_apart(c):
  """Wall the two valley tiles beside barrier (7,8): it no longer touches the valley interior (the flood also shrinks)."""
  for p in ((6, 7), (7, 7)):
    c.put(0, *p, MOUNTAIN)
  c.repair()
  return [(0, 7, 8)]


def stray_barrier(c):
  x, y = c.fit(0, GRASS, CROSS)
  c.put(0, x, y, BARRIER)
  return [(0, x, y)]


def monster_in_valley(c):
  """Move one army spot of Continentia into the valley's dead end (7,7) (count unchanged; the valley stays one piece)."""
  gone = c.spots(0, ARMY)[-1]
  c.put(0, *gone, GRASS)
  c.put(0, 7, 7, ARMY)
  return [(0, 7, 7)]


def desert_on_shore(c):
  x, y = c.shore(0)
  c.put(0, x, y, DESERT)
  return [(0, x, y)]


def desert_by_arrival_pond(c):
  """Continentia's arrival tile (11,1) is walled into a one-tile pond with a desert tile on one side: only the arrival
  tile makes that pond 'the sea' (no dock, not on the map edge)."""
  ax, ay = c.t.arrival[0]
  c.wall({(ax, ay), (ax + 1, ay)}, 0)   # mountains around the arrival tile and the tile beside it ...
  c.put(0, ax + 1, ay, DESERT)          # ... which becomes the desert tile
  c.repair()
  return [(0, ax + 1, ay)]


def desert_by_edge_pocket(c):
  """A pocket of Saharia's west sea (x 0-1, y 28-29) cut off by walls, one of them desert: the pocket has no dock and
  no arrival tile, only map-edge tiles."""
  for p in ((0, 27), (1, 27), (2, 27), (0, 30), (1, 30), (2, 29)):
    c.put(3, *p, MOUNTAIN)
  c.put(3, 2, 28, DESERT)
  c.repair()
  return [(3, 2, 28)]


def dock_in_desert_pond(c):
  """Town F's dock moves (table edit) into the original pond that touches desert: with a dock it is the sea."""
  chk = mc.Checker(mc.MapSet([bytes(m) for m in c.m]), c.t)
  label, members = chk.components(0, lambda k, x, y: chk.m.tile(k, x, y) in range(0x14, 0x21))
  for comp in members:
    if len(comp) < 20 and not any(p[0] in (0, W - 1) or p[1] in (0, H - 1) or p == c.t.arrival[0] for p in comp) \
        and any(0x2E <= chk.m.tile(0, *q) <= 0x3A for p in comp for q in n4(*p) if inb(*q)):
      c.t.docks[5] = min(comp)
      return []
  raise LookupError("no pond beside desert")


def boat_only_via_unreachable_town(c):
  """The start landmass's docks move to open water, and island town 17's dock moves beside the King's valley: the dock is
  boardable, but its town is on an island the hero cannot walk to."""
  x, y = c.fit(0, WATERS, CROSS)
  for i in start_landmass_towns(c):
    c.t.docks[i] = (x, y)
  c.t.docks[17] = (11, 3)
  return []


def pond_in_desert(c):
  """A 2x2 pond (the smallest with edge art) inside desert."""
  x, y = c.fit(3, DESERTS, POND)
  for p in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)):
    c.put(3, *p, WATER)
  c.repair()
  return []


def grass_pocket(c):
  x, y = c.fit(0, MOUNTAINS, BIG)
  c.put(0, x, y, GRASS)
  c.repair()
  return [(0, x, y)]


def vault_extended(c):
  """A third grass tile next to the Saharia vault pair is not covered by the exemption."""
  c.put(3, 13, 52, GRASS)
  c.repair()
  return [(3, 13, 52)]


def vault_cloned(c):
  x, y = c.fit(3, MOUNTAINS, BIG)
  c.put(3, x, y, GRASS)
  c.repair()
  return [(3, x, y)]


def vault_opened(c):
  for x in (9, 10):          # woods west of the vault become grass: the vault is now reachable, no exemption needed
    c.put(3, x, 52, GRASS)
  c.repair()
  return []


def reward_choke(castle, sides=(-2, -1, 1, 2)):
  """Castle `castle`: 2x2 mountain blocks (columns `sides` relative to the gate, the two rows below the body) wall the
  approach in, except the column straight below the gate, where the reward spot now sits: it is the only way to the
  approach tile. The last chest moves there (counts stay equal)."""
  def edit(c):
    k, gx, gy = c.t.castles[castle]
    c.put(k, *c.spots(k, CHEST)[-1], GRASS)
    for dx in sides:
      for dy in (-2, -1):
        c.put(k, gx + dx, gy + dy, MOUNTAIN)
    c.put(k, gx, gy - 2, CHEST)
    c.repair()
    return [(k, gx, gy)]
  return edit


def chest_unreachable(c):
  return into_mountain(c, 0, CHEST, CHEST)


def sign_unreachable(c):
  return into_mountain(c, 0, SIGN, SIGN)


def army_unreachable(c):
  return into_mountain(c, 0, ARMY, ARMY)


def dwelling_unreachable(c):
  return into_mountain(c, 0, DWELLING, DWELLING)


def alcove_unreachable(c):
  c.wall({(11, 19)}, 0)       # its four sides become mountains (those that were not already)
  c.repair()
  return [(0, 11, 19)]


def signs_over_cap(c):
  x, y = c.fit(0, GRASS, CROSS)
  c.put(0, x, y, SIGN)       # Continentia already has the 22 the sign table holds
  return []


def add_marker(k, value):
  def edit(c):
    x, y = c.fit(k, GRASS, CROSS)
    c.put(k, x, y, value)
    return []
  return edit


def drop_marker(k, value):
  def edit(c):
    c.put(k, *c.spots(k, value)[-1], GRASS)
    return []
  return edit


def castle_body_damaged(c):
  _, gx, gy = c.t.castles[4]
  c.put(2, gx + 1, gy + 1, GRASS)
  return [(2, gx, gy)]


def castle_approach_lost(c):
  _, gx, gy = c.t.castles[4]
  c.put(2, gx, gy - 1, GRASS)
  return [(2, gx, gy)]


def stray_tile(value):
  def edit(c):
    x, y = c.fit(1, GRASS, CROSS)
    c.put(1, x, y, value)
    return [(1, x, y)]
  return edit


def gate_marker_extra(c):
  x, y = c.fit(1, GRASS, CROSS)
  c.put(1, x, y, GATE)
  return []


def gate_marker_moved(c):
  _, gx, gy = c.t.castles[1]
  c.put(1, gx, gy, 0x05)       # the real gate loses bit 7 ...
  x, y = c.fit(1, GRASS, CROSS)
  c.put(1, x, y, GATE)         # ... and the marker sits on grass instead (count unchanged)
  return [(1, gx, gy), (1, x, y)]


def town_marker_extra(c):
  x, y = c.fit(1, GRASS, CROSS)
  c.put(1, x, y, TOWN)
  return []


def bad_tile_low(c):
  x, y = c.fit(1, GRASS, CROSS)
  c.put(1, x, y, 0x12)
  return [(1, x, y)]


def bad_tile_high(c):
  x, y = c.fit(1, GRASS, CROSS)
  c.put(1, x, y, 0xC8)
  return [(1, x, y)]


def alcove_moved(c):
  c.put(0, 11, 19, GRASS)
  c.put(0, 12, 19, ALCOVE)
  return [(0, 12, 19)]


def arrival_on_land(c):
  c.put(2, *c.t.arrival[2], GRASS)
  c.repair()
  return [(2, *c.t.arrival[2])]


def arrival_no_land(c):
  """Continentia's arrival tile (11,1) walled into a one-tile pond: touches no land and not the map edge."""
  ax, ay = c.t.arrival[0]
  for q in ((ax, ay - 1), (ax - 1, ay), (ax + 1, ay), (ax, ay + 1)):
    c.put(0, *q, MOUNTAIN)
  c.repair()
  return [(0, ax, ay)]


def town_gate_not_grass(c):
  """Town P's landing (inland, away from water, so no desert-meets-sea finding)."""
  c.put(0, *c.t.town_gates[15], DESERT)
  return [(0, *c.t.town_gates[15])]


def start_not_grass(c):
  c.put(0, *mc.START, DESERT)
  return [(0, *mc.START)]


def sealed_sea(c):
  """Mountains along all four map edges of Continentia: no boat can leave it (the arrival body also loses the edge)."""
  for i in range(W):
    for p in ((i, 0), (i, H - 1), (0, i), (W - 1, i)):
      c.put(0, *p, MOUNTAIN)
  c.repair()
  return []


def forest_1x1(c):
  x, y = c.fit(1, GRASS, CROSS)
  c.put(1, x, y, WOODS)
  return [(1, x, y)]


def desert_strip(c):
  """A 1-wide desert strip in grass: no edge art exists for it."""
  x, y = c.fit(1, GRASS, STRIP)
  c.put(1, x, y, DESERT)
  c.put(1, x, y + 1, DESERT)
  return [(1, x, y), (1, x, y + 1)]


def woods_diagonal_join(c):
  """Two 2x2 woods blocks in the open sea that meet only diagonally: every tile is in a block and has edge art, so only R12 sees it."""
  x, y = c.fit(2, WATERS, tuple((dx, dy) for dx in range(-1, 5) for dy in range(-1, 5)))
  tiles = [(x + dx, y + dy) for dx in (0, 1) for dy in (0, 1)] + [(x + 2 + dx, y + 2 + dy) for dx in (0, 1) for dy in (0, 1)]
  for p in tiles:
    c.put(2, *p, WOODS)
  c.repair()
  return [(2, x + 1, y + 1), (2, x + 2, y + 2)]


def woods_corner_spur(c):
  """A woods tile on the outer corner between two woods blocks that touch only diagonally: its two same-terrain sides give
  it a corner variant (edge art exists), but the diagonal between them is sea, so it is in no 2x2 block."""
  x, y = c.fit(2, WATERS, tuple((dx, dy) for dx in range(-1, 5) for dy in range(-1, 5)))
  tiles = [(x + dx, y + dy) for dx in (0, 1) for dy in (0, 1)] + [(x + 2 + dx, y + 2 + dy) for dx in (0, 1) for dy in (0, 1)]
  for p in tiles + [(x + 2, y + 1)]:
    c.put(2, *p, WOODS)
  c.repair()
  return [(2, x + 2, y + 1)]


def wrong_edge_tile(c):
  """First 0x43 (mountain edge variant 8) of Saharia gets variant 9, which belongs on the other side."""
  x, y = c.spots(3, 0x43)[0]
  c.put(3, x, y, 0x44)
  return [(3, x, y)]


def dock_in_lake(c):
  """Town F's dock (Continentia) moves (table edit) into the 8-tile inland lake at (17,17), which touches no desert: a boat
  there sails on a lake, not the sea."""
  c.t.docks[5] = (17, 17)
  if not 0x14 <= c.get(0, 17, 17) <= 0x20:
    raise LookupError("the original lake moved")
  return [(0, 17, 17)]


def mountain_notch(c):
  """Continentia (34,3), a mountain tile on the edge of the pass, becomes grass: the mountain tile at (35,4) then has a grass
  diagonal and no art for it (found by search over single-tile edits; edge art repaired, so only R15 sees it)."""
  c.put(0, 34, 3, GRASS)
  c.repair()
  return []


def open_field(c):
  """Continentia: the woods and mountain bits inside the 5x5 window at (25,6) become grass (markers stay): a 5x5 scenery-free
  square, the originals' largest is 3x3 (found by search; edge art repaired)."""
  for dx in range(5):
    for dy in range(5):
      if c.get(0, 25 + dx, 6 + dy) < 0x80:
        c.put(0, 25 + dx, 6 + dy, GRASS)
  c.repair()
  return []


def open_pocket(c):
  """Forestria: every woods or mountain mass (8-connected tiles of one family) that comes within 3 tiles of a castle gate or
  town becomes grass, whole (markers, water and castle tiles stay; no cut shape is left): the sites stand on open ground,
  not in pockets (R19). Opening that much ground also merges monster regions (R16) and leaves open squares (R18)."""
  sites = [(x, y) for k, x, y in c.t.castles if k == 1] + [(x, y) for k, x, y in c.t.towns if k == 1]
  fam = lambda x, y: mc.edge_family(c.get(1, x, y)) if c.get(1, x, y) < 0x80 else "G"   # noqa: E731
  seeds = {(x, y) for sx, sy in sites for x in range(max(0, sx - 3), min(W, sx + 4)) for y in range(max(0, sy - 3), min(H, sy + 4))
           if fam(x, y) in ("F", "M")}
  seen = set()
  for p in sorted(seeds):
    if p in seen:
      continue
    f, stack = fam(*p), [p]
    seen.add(p)
    while stack:
      x, y = stack.pop()
      c.put(1, x, y, GRASS)
      for q in n8(x, y):
        if q not in seen and 0 <= q[0] < W and 0 <= q[1] < H and fam(*q) == f:
          seen.add(q)
          stack.append(q)
  c.repair()
  return []


def army_crowd(c):
  """Forestria: one army spot moves into the biggest region of walkable 0x00 tiles (15 army spots, as in the original), so
  that region holds 16 (the count of army spots is unchanged)."""
  regions = mc.army_regions(bytes(c.m[1]))
  big = max(regions, key=len)
  small = next(r for r in regions if len(r) < len(big))
  chk = mc.Checker(mc.MapSet([bytes(m) for m in c.m]), c.t)
  label, members = chk.components(1, lambda k, x, y: c.get(k, x, y) in (0x00, ARMY))
  comp = members[label[big[0]]]
  x, y = next(p for p in comp if c.get(1, *p) == GRASS and all(c.get(1, *q) == GRASS for q in n4(*p)))
  gone = small[-1]
  c.put(1, *gone, GRASS)
  c.put(1, x, y, ARMY)
  return [(1, *p) for p in sorted(big + [(x, y)])][:6]


def spot_cluster(c):
  """Saharia: eight chests move into one row of plain grass: reward spots packed together (mean density above the originals')."""
  for y in range(2, H - 2):
    for x in range(2, W - 10):
      run = [(x + i, y) for i in range(8)]
      if all(c.get(3, *p) == GRASS for p in run):
        far = [p for p in c.spots(3, CHEST) if abs(p[1] - y) > 8][-8:]
        for p in far:
          c.put(3, *p, GRASS)
        for p in run:
          c.put(3, *p, CHEST)
        return []
  raise LookupError("no grass row")


V = Variant
R = frozenset
E = "EDGE_TILE"
B = "BLOCK2X2"
VARIANTS = [
  V("original", "the four original maps, untouched", lambda c: [], R(), n_errors=0),
  # R09 reachability
  V("town_walled", "town + Town Gate landing sealed in by mountains; the 1x1 wall tiles have no edge art (EDGE_TILE)",
    town_walled, R({B, E, "NOTCH", "UNREACHABLE"}), contains=((0, 50, 13), (0, 50, 14)), msgs=("1 town unreachable",)),
  V("castle_gate_walled", "castle gate's approach tile sealed by three 1x1 wall tiles (EDGE_TILE: no art; BLOCK2X2: the walls meet diagonally)",
    castle_gate_walled, R({B, E, "NOTCH", "UNREACHABLE"}), contains=((0, 36, 49),), msgs=("1 castle gate unreachable",)),
  V("grass_pocket", "one 0x00 tile inside a mountain mass", grass_pocket, R({"NOTCH", "UNREACHABLE"}), contains=((0, 50, 33),), n_errors=2),
  V("chest_unreachable", "a chest moved into a mountain mass", chest_unreachable, R({"NOTCH", "UNREACHABLE"}), contains=((0, 50, 33),), n_errors=2,
    msgs=("chest unreachable",)),
  V("sign_unreachable", "a sign (0x10) moved into a mountain mass", sign_unreachable, R({"NOTCH", "UNREACHABLE"}), contains=((0, 50, 33),),
    n_errors=2, msgs=("sign unreachable",)),
  V("army_unreachable", "an army spot (0x11) moved into a mountain mass", army_unreachable, R({"NOTCH", "UNREACHABLE"}), contains=((0, 50, 33),),
    n_errors=2, msgs=("army spot unreachable",)),
  V("dwelling_unreachable", "the dwelling spot (0x0C) moved into a mountain mass", dwelling_unreachable, R({"NOTCH", "UNREACHABLE"}),
    contains=((0, 50, 33),), n_errors=2, msgs=("dwelling spot unreachable",)),
  V("alcove_unreachable", "the Archmage alcove (0x0E) walled in (the wall tiles meet diagonally: BLOCK2X2)", alcove_unreachable,
    R({"UNREACHABLE", B}), contains=((0, 11, 19),), n_errors=2, msgs=("alcove unreachable",)),
  # R13 reward spots as chokepoints
  V("reward_choke_castle", "castle 21 (Continentia): 2x2 mountain blocks wall in its approach; the only way in is a reward spot "
    "(a teleport cave after the shuffle), so the gate is reachable only through it", reward_choke(21), R({"REWARD_CUT"}),
    points="edit", n_errors=1, msgs=("castle gates reachable only through a reward spot",)),
  V("reward_choke_castle_saharia", "castle 25 (Saharia): the same, on a desert map", reward_choke(25), R({"NOTCH", "REWARD_CUT"}),
    contains=((3, 46, 43),), n_errors=2, msgs=("castle gates reachable only through a reward spot",)),
  V("reward_bypass_ok", "castle 21 with the reward spot below the approach but the east side open: a way round exists",
    reward_choke(21, sides=(-2, -1)), R(), n_errors=0),
  V("boats_from_unreachable_towns", "the start landmass has no usable dock (grass); boats at unreachable island towns do not count "
    "(the valley town's dock (11,3) touches the valley, so grass there also changes the VALLEY flood)",
    boats_from_unreachable_towns, R({"NOTCH", "TOWN", "UNREACHABLE", "VALLEY"}), msgs=("unreachable", "valley changed")),
  V("dock_not_boardable", "the start landmass's docks (moved to open water) have no land beside them: no boat can be rented",
    dock_not_boardable, R({"UNREACHABLE"}), msgs=("unreachable",)),
  V("boat_only_via_unreachable_town", "a dock beside reachable land whose town is on an unreachable island: no boat there",
    boat_only_via_unreachable_town, R({"UNREACHABLE"}), msgs=("unreachable",)),
  V("vault_extended", "third grass tile next to the Saharia vault pair (it leaves a 1-wide woods strip: EDGE_TILE)", vault_extended,
    R({E, "NOTCH", "UNREACHABLE"}), contains=((3, 13, 52),), n_errors=3, msgs=("plain-grass tiles unreachable",)),
  V("vault_cloned", "a vault-like pocket in Saharia's mountains", vault_cloned, R({"NOTCH", "UNREACHABLE"}), contains=((3, 29, 21),), n_errors=2),
  V("vault_opened_ok", "the Saharia vault opened up: reachable, fine", vault_opened, R(), n_errors=0),
  # R05 / R07 / R08 sea and towns
  V("island_no_dock", "the island town's dock tile is grass: boats can still land, only the contract breaks (the 1-wide inlet "
    "beside the dock loses its edge art)", island_no_dock, R({E, "NOTCH", "TOWN"}), contains=((2, 50, 9),), n_errors=3),
  V("dock_land_mainland", "a mainland town's dock tile is grass", dock_land_mainland, R({"TOWN"}), points="edit", n_errors=1),
  V("town_gate_not_grass", "a Town Gate landing tile is desert (a 1x1 desert tile has no art)", town_gate_not_grass,
    R({"TOWN", E}), contains=((0, 50, 14),), n_errors=2),
  V("arrival_on_land", "Archipelia's arrival tile is grass: no boat can arrive, so the continent is also unreachable",
    arrival_on_land, R({"ARRIVAL", "UNREACHABLE"}), msgs=("arrival tile is not water",)),
  V("arrival_no_land", "Continentia's arrival tile is a one-tile pond walled by mountains: no land, no map edge (the 1x1 wall "
    "tiles have no art; they also meet diagonally: BLOCK2X2)", arrival_no_land, R({"ARRIVAL", B, "BOAT_SEA", E, "NOTCH"}), contains=((0, 11, 1),), msgs=("touches no land",)),
  V("sealed_sea", "mountains on Continentia's edges: no sailing route to the others (and the arrival body loses the edge; the 1-deep "
    "border is in no 2x2 block: BLOCK2X2)", sealed_sea, R({"ARRIVAL", B, "BOAT_SEA", "UNREACHABLE"}), msgs=("no sailing route",)),
  V("desert_on_shore", "desert tile on the shore of the open sea (a 1x1 desert tile has no art)", desert_on_shore,
    R({"DESERT_SEA", E}), n_errors=2),
  V("desert_by_arrival_pond", "desert beside a one-tile pond that is 'sea' only through the arrival tile", desert_by_arrival_pond,
    R({"ARRIVAL", B, "BOAT_SEA", "DESERT_SEA", E, "NOTCH"}), contains=((0, 12, 1),), msgs=("desert tiles touch the sea",)),
  V("desert_by_edge_pocket", "desert beside a cut-off pocket that is 'sea' only through its map-edge tiles",
    desert_by_edge_pocket, R({B, "DESERT_SEA", E, "NOTCH"}), contains=((3, 2, 28),), msgs=("desert tiles touch the sea",)),
  V("dock_in_desert_pond", "a town's dock moved into the Continentia pond that touches desert: the pond is now the sea",
    dock_in_desert_pond, R({"DESERT_SEA", "BOAT_SEA"}), n_errors=2, msgs=("desert tiles touch the sea",)),
  V("dock_in_lake", "a town's dock moved into an 8-tile inland lake: not in the arrival tile's open sea", dock_in_lake, R({"BOAT_SEA"}),
    points="edit", n_errors=1, msgs=("inland lake",)),
  V("pond_in_desert_ok", "a 2x2 pond in the middle of Saharia's desert is allowed (it has no dock, arrival tile or map-edge tile)", pond_in_desert, R(), n_errors=0),
  # R06 valley, R02 barriers, R11 alcove
  V("valley_opened", "a valley wall tile becomes grass, so monsters can walk in (the hole leaves a 1-wide mountain strip: EDGE_TILE)",
    valley_opened, R({E, "NOTCH", "VALLEY"}), contains=((0, 18, 5),), n_errors=3, msgs=("valley opened",)),
  V("valley_diagonal_leak", "a grass tile joins the valley to the outside only diagonally: the flood is 8-connected "
    "(the hole leaves a 1-wide mountain strip: EDGE_TILE)", valley_diagonal_leak, R({E, "NOTCH", "VALLEY"}), msgs=("valley opened",)),
  V("monster_in_valley", "a 0x91 army spot inside the valley (it also cuts the 0x00 flood: 25 tiles, not 26)", monster_in_valley,
    R({"VALLEY"}), points="edit", n_errors=2, msgs=("monster spot", "valley changed")),
  V("barrier_apart", "a barrier tile no longer next to the valley interior (the flood also shrinks; the grass behind (7,8) "
    "is now cut off, and the 1x1 wall has no art)", barrier_apart, R({E, "NOTCH", "UNREACHABLE", "VALLEY"}),
    contains=((0, 7, 8),), msgs=("barrier tile is not next", "valley changed")),
  V("start_not_grass", "the King's start tile (11,5) is desert (a 1x1 desert tile has no art)", start_not_grass,
    R({"VALLEY", E}), contains=((0, 11, 5),), n_errors=2, msgs=("start tile",)),
  V("barrier_to_wall", "a 0x80 barrier tile becomes a mountain (1x1: EDGE_TILE)", barrier_to_wall, R({"BARRIER", E, "NOTCH"}),
    contains=((0, 17, 6),), n_errors=3, msgs=("barrier tile is not 0x00",)),
  V("stray_barrier", "a 0x80 on plain grass elsewhere", stray_barrier, R({"BARRIER"}), points="edit", n_errors=1),
  V("alcove_moved", "Archmage alcove 0x8E one tile east", alcove_moved, R({"ALCOVE"}), n_errors=1),
  # R03 counts, R04 castles, R01 alphabet
  V("signs_over_cap", "23 signs on Continentia, the table holds 22", signs_over_cap, R({"COUNT"}), n_errors=1),
  V("army_extra", "one army spot too many", add_marker(1, ARMY), R({"COUNT"}), n_errors=1),
  V("army_missing", "one army spot too few", drop_marker(2, ARMY), R({"COUNT"}), n_errors=1),
  V("chest_extra", "one chest too many", add_marker(3, CHEST), R({"COUNT"}), n_errors=1),
  V("chest_missing", "one chest too few", drop_marker(0, CHEST), R({"COUNT"}), n_errors=1),
  V("dwelling_missing", "Continentia's dwelling spot 0x8C removed", drop_marker(0, DWELLING), R({"COUNT"}), n_errors=1),
  V("castle_body_damaged", "a castle body tile is grass", castle_body_damaged, R({"CASTLE"}), points="edit", n_errors=1),
  V("castle_approach_lost", "the 0x01 approach tile below a gate is grass", castle_approach_lost, R({"CASTLE"}), points="edit", n_errors=1),
  V("stray_approach_tile", "a 0x01 approach tile on open grass, outside any castle", stray_tile(APPROACH), R({"CASTLE"}),
    points="edit", n_errors=1, msgs=("outside any castle",)),
  V("stray_body_tile", "a 0x04 castle body tile on open grass, outside any castle or 2x2 block", stray_tile(BODY), R({"CASTLE"}),
    points="edit", n_errors=1, msgs=("outside any castle",)),
  V("gate_marker_extra", "an extra 0x85 on grass: wrong place and wrong count", gate_marker_extra, R({"COUNT", "CASTLE"}), n_errors=2),
  V("gate_marker_moved", "the 0x85 moved off its castle: count equal; the bare 0x05 left behind is also outside the alphabet",
    gate_marker_moved, R({"CASTLE", "ALPHABET"}), points="edit", n_errors=3),
  V("town_marker_extra", "an extra 0x8A on grass: wrong place and wrong count", town_marker_extra, R({"COUNT", "TOWN"}), n_errors=2),
  V("bad_tile_low", "tile 0x12 is not in the original alphabet", bad_tile_low, R({"ALPHABET"}), points="edit", n_errors=1),
  V("bad_tile_high", "raw 0xC8 is not in the original alphabet", bad_tile_high, R({"ALPHABET"}), points="edit", n_errors=1),
  # R10 edge art, plain checker (new mismatches are errors; the originals' own are warnings)
  V("forest_1x1", "a lone woods tile in grass (edge art has no 1x1 forest)", forest_1x1, R({E}), points="edit", n_errors=1),
  V("desert_strip", "a 1-wide desert strip in grass", desert_strip, R({E}), points="edit", n_errors=1),
  # R12 the 2x2 rule: only the shapes that have edge art but break the rule
  V("woods_diagonal_join", "two 2x2 woods blocks that meet only diagonally", woods_diagonal_join, R({"BLOCK2X2"}), points="edit",
    n_errors=1, msgs=("diagonal-only joins",)),
  V("woods_corner_spur", "a woods tile on an outer corner whose diagonal neighbour is grass (in no 2x2 block)", woods_corner_spur,
    R({B, "NOTCH"}), contains=((2, 5, 4),), n_errors=2, msgs=("no 2x2 block",)),
  # R15 notches, R18 open field
  V("mountain_notch", "a mountain tile with a grass diagonal and mountains beside it (no art for the square notch)", mountain_notch, R({"NOTCH"}),
    contains=((0, 35, 4),), n_errors=1, msgs=("square notch",)),
  # R16 monster regions, R17 spot density
  V("army_crowd", "an army spot moved into the region that already holds the originals' maximum (15)", army_crowd, R({"MONSTER_REGION"}),
    contains=(), n_errors=1, msgs=("share one walkable region",)),
  V("spot_cluster", "eight chests packed into one row of grass", spot_cluster, R({"SPOT_DENSITY"}), n_errors=1, msgs=("within 6 steps",)),
  V("open_field", "a 5x5 scenery-free square (the originals' largest is 3x3)", open_field, R({"OPEN_FIELD"}),
    points={(0, 26, 7)}, n_errors=1, msgs=("5x5",)),
  # R19 pockets
  V("open_pocket", "Forestria's woods and mountain masses around its castles and towns removed whole: the sites on open ground; "
    "the open ground also merges monster regions (R16), brings spots together (R17) and leaves open squares (R18)", open_pocket,
    R({"POCKET", "MONSTER_REGION", "SPOT_DENSITY", "OPEN_FIELD"}), n_errors=4, msgs=("within 8 steps",)),
  V("wrong_edge_tile", "a straight mountain edge tile swapped for the edge on the opposite side", wrong_edge_tile, R({E}),
    points="edit", n_errors=1),
]


# ---- running
def build(variant, rom_data):
  """The variant's MapSet, the tiles its edit says the checker should flag, and its (possibly edited) tables."""
  ctx = Ctx(mc.MapSet.from_rom(rom_data), mc.Tables(rom_data))
  tiles = variant.edit(ctx)
  return mc.MapSet(ctx.m), tiles, ctx.t


def evaluate(variant, rom_data, strict_edges=False):
  """Run the plain checker on a variant; returns (maps, findings, error findings, tiles the edit expects)."""
  maps, tiles, tables = build(variant, rom_data)
  findings = mc.check(maps, rom_data, strict_edges=strict_edges, tables=tables)
  return maps, findings, mc.errors(findings), tiles


def points_of(errs):
  return {(f.continent, x, y) for f in errs for x, y in f.xy}


def verdict(variant, rom_data):
  """Compare one variant with its expectation; returns a list of problems (empty = the variant behaves)."""
  _, _, errs, tiles = evaluate(variant, rom_data)
  problems = []
  codes = {f.code for f in errs}
  if codes != set(variant.codes):
    problems.append(f"codes {sorted(codes)} != expected {sorted(variant.codes)}")
  if variant.n_errors is not None and len(errs) != variant.n_errors:
    problems.append(f"{len(errs)} error findings, expected {variant.n_errors}")
  want = {tuple(t) for t in tiles} if variant.points == "edit" else variant.points
  if want is not None and points_of(errs) != set(want):
    problems.append(f"finding coordinates {sorted(points_of(errs))[:6]} != expected {sorted(want)[:6]}")
  missing = [p for p in variant.contains if p not in points_of(errs)]
  if missing:
    problems.append(f"coordinates {missing} not flagged")
  for m in variant.msgs:
    if not any(m in f.message for f in errs):
      problems.append(f"no error message contains {m!r}")
  return problems


def main(argv):
  from .rom import Rom
  rom_data = bytes(Rom.load().data)
  OUT.mkdir(parents=True, exist_ok=True)
  lines, bad = [], 0
  for v in VARIANTS:
    problems = verdict(v, rom_data)
    maps, _, errs, _ = evaluate(v, rom_data)
    status = "ok  " if not problems else "FAIL"
    bad += bool(problems)
    lines.append(f"{status} {v.name:30} {','.join(sorted({f.code for f in errs})) or '-':30} {'; '.join(problems)}")
    if "--write" in argv:
      d = OUT / v.name
      d.mkdir(exist_ok=True)
      for k, name in enumerate(mc.CONT):
        (d / f"{name.lower()}.bin").write_bytes(maps.raw[k])
  (OUT / "report.txt").write_text("\n".join(lines) + "\n")
  print("\n".join(l for l in lines if l.startswith("FAIL")))
  print(f"{len(VARIANTS) - bad}/{len(VARIANTS)} variants behave as expected (details: {OUT / 'report.txt'})")
  return 1 if bad else 0


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
