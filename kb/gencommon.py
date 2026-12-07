"""Shared core of the continent generators (kb/gen<name>.py): everything that does not depend on the continent.

A generated continent keeps the ORIGINAL sites (markers, castle bodies, docks, town gates, arrival, signs, chests,
army spots) at their original coordinates and counts; only terrain is new. The other three maps are copied from the
original ROM at run time. Output = the four raw 64x64 maps; one seed always gives the same bytes.

Write a theme (kb/gen<name>.py) in four steps:
  1. subclass `Plan`; set NAME ("forestria"), K (continent index 0..3), DEFAULT_SEED, JOIN (True: every walk component
     with grass or a site is joined by carved corridors; False for island worlds where boats join them, R09 decides).
  2. override `land()`: build a land set (`island_mask` helps), then call `self.shape_land(land, base=..., single=...)`.
     Core state is ready: self.s (Sites: castles, towns, docks, landings, arrival, markers, fixed, original),
     self.fixed {(x, y): raw value} (sites; kept as they are), self.keepw (docks, bays, arrival: always water),
     self.clear (clearings: always grass), self.rng (random.Random(seed*1000+attempt)), self.seed, self.cls[y][x].
  3. override `paint()`: fill self.cls with the classes WATER W, GRASS G, DESERT D, MOUNT M, WOODS F (noise: `fbm`,
     `value_noise`; sets: `dilate`, `components`). `self.path(sources, targets)` finds cheapest walk paths and
     `self.carve(cells, desert_too)` turns them to grass; `self.roads()` (default: Prim over castles, towns, signs;
     override `road_nodes()` or the knobs `jitter_amp`, `road_desert`, `road_loops`) draws grass roads. Draw a per-seed style vector from
     random.Random(seed) (self.seed) when the layout should differ between seeds, not only the noise.
  4. end the module with `register(MyPlan)`; add the ready-made name to the CLI via THEMES (done by register).
Hooks (all optional): `extra_fixed()` -> {(x, y): raw tile} copied verbatim and treated as fixed (e.g. the King's
valley box of Continentia; use `self.s.original[y * W + x]`), `is_walkable_fixed(v)`, `needs_reach(comp)`,
`road_nodes()`, `water_zones()`, `roads()`, `repair()`. `carve_inlets(land)` (in land(), before shape_land) cuts channels from
inland dock bays to the sea; `shape_land(land, single=False)` keeps several landmasses (islands, boats join them).
Core guarantees, after paint() and roads(): `stamp_sites()` puts clearings (3x3, chests a plus), castle rings and
town-gate landings as grass and the dock bays/arrival as water; `repair()` loops until no shape lacks art (R10/R12:
`edge_wanted == -1` and lone tiles and diagonal joins become grass), desert never touches water, and (if JOIN) all
walk components are one network; `tiles()` derives the final edge/corner tile variants from the class grid, so R10
cannot mismatch. Raise `Fail("reason")` anywhere to abandon an attempt.
After repair(), `reward_repair()` makes R13 hold (reward spots, raw 0x8B, may be teleport caves at a new game, so no required
tile may be reachable only through one): it finds the cut pieces of every walk component with reward spots as walls and carves a
grass bypass (cheapest path, reward spots are obstacles, a lake cell may be filled in) from each smaller piece to the largest;
`Fail` when none exists. A theme that draws its own water must keep reward spots off islets (Forestria's dock lakes).
Acceptance and determinism: `generate_map` tries attempts a = 0, 1, ... (Plan seeded with Random(seed*1000+a)) and
accepts the first whose 4-map set passes `kb.mapcheck.check` (all rules, R10 strict and R13 strict on the new continent). Same
(continent, seed) -> same bytes; the attempt number is part of the result. CLI: tools/gen_continent.py --continent NAME.
Entry points: `generate(rom_data, continent, seed)` -> (4 raw maps, attempt), `generate_map`, `Sites`, `write_maps`,
`ascii_map`, `THEMES`, `load_themes`, `main`.
"""

import argparse
import heapq
import random
import sys
from pathlib import Path

from . import offsets
from .mapcheck import H, MapSet, N, Tables, W, block2x2_violations, check, edge_family, edge_mismatches, edge_wanted, errors, n4

ATTEMPTS = 60
ROOT = Path(__file__).resolve().parent.parent
GEN_DIR = ROOT / "build/gen"
POOL_DIR = ROOT / "build/pool"
NAMES = [n.lower() for n in offsets.CONTINENTS]       # continentia, forestria, archipelia, saharia (index = continent k)

WATER, GRASS, DESERT, MOUNT, WOODS = "W", "G", "D", "M", "F"
TERRAIN = (WATER, DESERT, MOUNT, WOODS)
SOLID = {WATER: 0x20, WOODS: 0x2D, DESERT: 0x3A, MOUNT: 0x47, GRASS: 0x00}   # centre tile of each family
BODY = {(-1, 0): 3, (0, 0): 0x85, (1, 0): 7, (-1, 1): 2, (0, 1): 4, (1, 1): 6, (0, -1): 1}   # castle, relative to the gate
WALKABLE_FIXED = (0x00, 0x01, 0x05, 0x0A, 0x0B, 0x0C, 0x0E, 0x10, 0x11)    # normalized fixed values the hero can step on
THEMES = {}                                           # name -> Plan subclass, filled by register() from kb/gen<name>.py


class Fail(Exception):
  """An attempt cannot be repaired; the next attempt (a different derived RNG stream) is tried."""


class GenerationError(Exception):
  pass


# ---- sites (read from the original ROM at run time)
class Sites:
  """Positions of everything the game's tables and the object markers pin down on continent `k`."""

  def __init__(self, rom_data, k):
    maps, tabs = MapSet.from_rom(rom_data), Tables(rom_data)
    self.k = k
    self.original = maps.raw[k]                                   # the original raw map (for extra_fixed copies)
    self.fixed = {(i % W, i // W): v for i, v in enumerate(maps.raw[k]) if v & 0x80}   # (x, y) -> raw value
    self.markers = dict(self.fixed)
    self.castles = [(x, y) for kk, x, y in tabs.castles if kk == k]
    mine = [i for i, t in enumerate(tabs.towns) if t[0] == k]
    self.towns = [tabs.towns[i][1:] for i in mine]
    self.docks = [tabs.docks[i] for i in mine]
    self.landings = [tabs.town_gates[i] for i in mine]
    self.arrival = tabs.arrival[k]
    for gx, gy in self.castles:
      for (dx, dy), v in BODY.items():
        self.fixed.setdefault((gx + dx, gy + dy), v)

  def counts(self):
    """{raw marker value: count} of the original markers of this continent."""
    out = {}
    for v in self.markers.values():
      out[v] = out.get(v, 0) + 1
    return out


def walkable_fixed(v):
  """True when the hero can step on a fixed tile of raw value `v` (markers like chests, towns, gates; not the barrier 0x80)."""
  return v != 0x80 and (v & 0x7F) in WALKABLE_FIXED


# ---- noise
def value_noise(rng, scale):
  """Smooth random field over the map, values 0..1: bilinear (smoothstep) interpolation of a random lattice."""
  n = W // scale + 3
  lat = [[rng.random() for _ in range(n)] for _ in range(n)]
  def sm(t):
    return t * t * (3 - 2 * t)
  out = [[0.0] * W for _ in range(H)]
  for y in range(H):
    gy, fy = divmod(y / scale, 1)
    gy, fy = int(gy), sm(fy)
    for x in range(W):
      gx, fx = divmod(x / scale, 1)
      gx, fx = int(gx), sm(fx)
      a = lat[gy][gx] * (1 - fx) + lat[gy][gx + 1] * fx
      b = lat[gy + 1][gx] * (1 - fx) + lat[gy + 1][gx + 1] * fx
      out[y][x] = a * (1 - fy) + b * fy
  return out


def fbm(rng, scale, octaves=3):
  """Sum of value-noise octaves (each half the scale and weight), normalized to 0..1."""
  fields = [value_noise(rng, max(2, scale >> o)) for o in range(octaves)]
  wts = [0.5 ** o for o in range(octaves)]
  tot = sum(wts)
  return [[sum(w * f[y][x] for w, f in zip(wts, fields)) / tot for x in range(W)] for y in range(H)]


# ---- small grid helpers
def dilate(cells, r):
  """Cells within Chebyshev distance r of any cell (clipped to the map)."""
  return {(x + dx, y + dy) for x, y in cells for dx in range(-r, r + 1) for dy in range(-r, r + 1)
          if 0 <= x + dx < W and 0 <= y + dy < H}


def components(cells):
  """4-connected components of a set of cells, as a list of sets (deterministic order)."""
  seen, out = set(), []
  for s in sorted(cells):
    if s in seen:
      continue
    comp, stack = {s}, [s]
    seen.add(s)
    while stack:
      for q in n4(*stack.pop()):
        if q in cells and q not in seen:
          seen.add(q)
          comp.add(q)
          stack.append(q)
    out.append(comp)
  return out


def island_mask(noise, power=4.0, thresh=0.06, weight=1.0, rx=31.0, ry=31.0, cx=31.5, cy=31.5, margin=2):
  """Land cells where 1 - superellipse_radius + weight * (noise - 0.5) > thresh, inside `margin` cells of the map edge."""
  land = set()
  for y in range(margin, H - margin):
    for x in range(margin, W - margin):
      dx, dy = (x - cx) / rx, (y - cy) / ry
      r = (abs(dx) ** power + abs(dy) ** power) ** (1.0 / power)
      if 1.0 - r + weight * (noise[y][x] - 0.5) > thresh:
        land.add((x, y))
  return land


# ---- the plan: terrain classes
class Plan:
  """Terrain-class grid `cls[y][x]` for one continent plus the constraints it must respect. Subclass per continent."""

  NAME = None             # "saharia"
  K = None                # continent index
  DEFAULT_SEED = 1        # seed whose maps are also copied to build/gen/NAME
  CUT = frozenset({0x8B})  # markers reward_repair treats as walls: nothing required may be reachable only across one
  JOIN = True             # carve corridors until all walk components with grass or sites are one network
  BASE = DESERT           # class of land cells right after shape_land()
  clear_class = GRASS     # class of the 3x3 clearings around sites (DESERT: a desert theme; beaches and shape repair still turn some to grass)
  road_class = GRASS      # class roads and join corridors carve through mountains and woods (DESERT: carved 2 cells wide, R12)

  def __init__(self, sites, rng, seed=0):
    self.s = sites
    self.rng = rng
    self.seed = seed
    self.cls = [[WATER] * W for _ in range(H)]
    self.extra = dict(self.extra_fixed())
    self.fixed = dict(sites.fixed)
    self.fixed.update(self.extra)
    self.keepw = set()                  # forced water: docks, their bays, the arrival
    self.clear = set()                  # forced grass: clearings around sites
    self.jitter = [[rng.random() for _ in range(W)] for _ in range(H)]
    self.jitter_amp = 0.6               # road/corridor cost noise amplitude (0 = straight roads)
    self.road_desert = True             # roads also turn desert to grass (False: only mountains/woods on the way)
    self.road_loops = 0                 # extra random road links after the Prim tree
    self.cutmode = False                # True while reward spots (raw 0x8B) are obstacles for paths (reward_repair, R13)

  # -- hooks
  def extra_fixed(self):
    """{(x, y): raw tile} copied verbatim and never repaired (Continentia: the King's valley). Default none."""
    return {}

  def is_walkable_fixed(self, v):
    return walkable_fixed(v)

  def land(self):
    raise NotImplementedError("a theme must override land()")

  def paint(self):
    raise NotImplementedError("a theme must override paint()")

  # -- water that must stay water
  def water_zones(self):
    """Docks get a 3-wide bay running away from the town, the arrival tile a 3x3 block (all reach the open sea)."""
    s = self.s
    protected = set(self.fixed) | set(s.landings)
    zone = {(x, y) for x, y in dilate([s.arrival], 1)} - protected
    for (tx, ty), (dx, dy) in zip(s.towns, s.docks):
      ux, uy = dx - tx, dy - ty
      vx, vy = (0, 1) if ux else (1, 0)
      options = []
      for shift in (0, 1, -1):
        cells = [(dx + t * ux + (p + shift) * vx, dy + t * uy + (p + shift) * vy) for t in range(8) for p in (-1, 0, 1)]
        cells = [c for c in cells if 0 <= c[0] < W and 0 <= c[1] < H]
        options.append((sum(c in protected for c in cells), cells))
      zone |= {c for c in min(options, key=lambda o: o[0])[1] if c not in protected}
      zone.add((dx, dy))
    self.keepw = zone

  # -- land mask helpers
  def bay_cells(self, dock):
    """The protected water cells (self.keepw) belonging to a dock: those within 8 cells of it."""
    return {c for c in self.keepw if abs(c[0] - dock[0]) <= 8 and abs(c[1] - dock[1]) <= 8}

  def sea_cells(self, land):
    """Water cells (not in `land`, or protected water) 4-connected to the map border: the open sea."""
    water = lambda p: p in self.keepw or p not in land   # noqa: E731
    edge = [(x, y) for x in range(W) for y in (0, H - 1)] + [(x, y) for y in range(1, H - 1) for x in (0, W - 1)]
    seen = {p for p in edge if water(p)}
    stack = sorted(seen)
    while stack:
      for q in n4(*stack.pop()):
        if 0 <= q[0] < W and 0 <= q[1] < H and q not in seen and water(q):
          seen.add(q)
          stack.append(q)
    return seen

  def carve_inlets(self, land):
    """Make every dock bay reach the open sea: where a bay (self.keepw) lies inland of `land`, cut a 3-wide channel
    through the land to the nearest sea (the channel stays 2 cells from every site, so clearings survive), add it to self.keepw and return `land`
    without it. Call in land() before shape_land(). Raises Fail when a bay cannot reach the sea."""
    land = set(land)
    fixed_nodock = set(self.fixed) - set(self.s.docks)
    for dock in self.s.docks:
      bay = self.bay_cells(dock)
      sea = self.sea_cells(land)
      if bay & sea:
        continue
      blocked = dilate(fixed_nodock | set(self.s.landings), 2) - bay
      prev = {c: None for c in sorted(bay)}
      queue = sorted(bay)
      hit = None
      while queue and hit is None:
        nxt = []
        for p in queue:
          for q in n4(*p):
            if q in prev or not (0 <= q[0] < W and 0 <= q[1] < H) or q in blocked:
              continue
            prev[q] = p
            if q in sea:
              hit = q
              break
            nxt.append(q)
          if hit is not None:
            break
        queue = nxt
      if hit is None:
        raise Fail("a dock bay cannot reach the sea")
      path, p = [], hit
      while p is not None:
        path.append(p)
        p = prev[p]
      cut = dilate(path, 1) - dilate(fixed_nodock | set(self.s.landings), 1)
      self.keepw |= cut
      land -= cut
    return land

  def clearings(self):
    """Fill self.clear: 3x3 around every site (chests a plus shape), minus the protected water."""
    s = self.s
    sites = set(self.fixed) - set(s.docks)
    chests = {p for p, v in s.markers.items() if v == 0x8B}
    plus = {(x + dx, y + dy) for x, y in chests for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))}
    self.clear = (dilate(sites - chests, 1) | plus) - self.keepw
    return sites

  def shape_land(self, land, base=None, single=True, smooth=2):
    """Finish a raw land set: sites (+2 ring) and clearings are land, majority smoothing (keeps the coast blobby),
    docks and bays water, and with `single` one landmass (`one_island`). Sets self.landset and cls (land = base, else water)."""
    sites = self.clearings()
    land = set(land) | (dilate(sites, 2) & {(x, y) for x in range(2, 62) for y in range(2, 62)})
    land |= self.clear
    for _ in range(smooth):
      land = {(x, y) for y in range(H) for x in range(W)
              if (x, y) in self.clear or ((x, y) in land and sum((x + a, y + b) in land for a in (-1, 0, 1) for b in (-1, 0, 1)) >= 4)
              or sum((x + a, y + b) in land for a in (-1, 0, 1) for b in (-1, 0, 1)) >= 6}
    land -= self.keepw
    land |= self.clear | set(self.fixed)
    self.landset = self.one_island(land) if single else land
    base = base or self.BASE
    for y in range(H):
      for x in range(W):
        self.cls[y][x] = base if (x, y) in self.landset else WATER

  def one_island(self, land):
    """The land mask reduced to the landmass holding the sites: other site-holding islands get a 3-wide land bridge."""
    sites = set(self.fixed)
    for _ in range(20):
      holders = [c for c in components(land) if c & sites]
      if len(holders) == 1:
        return holders[0]
      holders.sort(key=lambda c: -len(c))
      main, other = holders[0], holders[1]
      a, b = min(((p, q) for p in sorted(other)[::3] for q in sorted(main)[::3]),
                 key=lambda pq: abs(pq[0][0] - pq[1][0]) + abs(pq[0][1] - pq[1][1]))
      x, y = a
      while (x, y) != b:                                  # L-shaped bridge: along x, then along y
        if x != b[0]:
          x += 1 if b[0] > x else -1
        else:
          y += 1 if b[1] > y else -1
        land |= {(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if 2 <= x + dx <= 61 and 2 <= y + dy <= 61} - self.keepw
    raise Fail("sites on several islands")

  def stamp_sites(self):
    """Clearings, castle rings and landings grass; docks, bays and the arrival water; extra fixed tiles' own class."""
    cls = self.cls
    for x, y in self.clear:
      cls[y][x] = self.clear_class
    for x, y in self.s.landings:
      cls[y][x] = GRASS
    for x, y in self.keepw:
      cls[y][x] = WATER
    for (x, y), v in self.extra.items():
      f = edge_family(v & 0x7F)
      cls[y][x] = GRASS if f == "G" else f

  # -- costs and paths
  def step_cost(self, x, y, walk=0.5):
    v = self.fixed.get((x, y))
    if v is not None:
      return None if self.cutmode and v in self.CUT else walk if self.is_walkable_fixed(v) else None
    c = self.cls[y][x]
    if c == WATER and self.cutmode and (x, y) not in self.keepw:
      return 3.0 + self.jitter[y][x] * self.jitter_amp          # a reward-spot bypass may fill in a lake cell (reward_repair)
    base = {WATER: None, GRASS: walk, DESERT: 0.8 * walk / 0.5, MOUNT: 4.0, WOODS: 3.0}[c]
    return None if base is None else base + self.jitter[y][x] * self.jitter_amp

  def path(self, sources, targets, walk=0.5):
    """Cheapest 4-connected path from any source cell to any target cell (list of cells, source first), or None."""
    dist = {s: 0.0 for s in sources}
    prev = {}
    heap = [(0.0, s) for s in sorted(sources)]
    heapq.heapify(heap)
    while heap:
      d, p = heapq.heappop(heap)
      if d > dist.get(p, 1e9):
        continue
      if p in targets:
        out = [p]
        while out[-1] in prev:
          out.append(prev[out[-1]])
        return out[::-1]
      for q in n4(*p):
        if not (0 <= q[0] < W and 0 <= q[1] < H):
          continue
        c = self.step_cost(*q, walk)
        if c is None or d + c >= dist.get(q, 1e9):
          continue
        dist[q] = d + c
        prev[q] = p
        heapq.heappush(heap, (d + c, q))
    return None

  def carve(self, cells, desert_too):
    """Turn mountain/woods (and desert) cells of a path into `road_class`; fixed cells stay. A desert road is widened to
    2 cells (a 1-wide desert strip has no art, R12); grass roads are 1 wide."""
    if self.road_class != GRASS:
      cells = {(x + a, y + b) for x, y in cells for a in (0, 1) for b in (0, 1) if x + a < W and y + b < H}
    kinds = (MOUNT, WOODS, DESERT) if desert_too else (MOUNT, WOODS)
    for x, y in cells:
      if (x, y) not in self.fixed and self.cls[y][x] in kinds:
        self.cls[y][x] = self.road_class

  def road_nodes(self):
    """Sites the roads join: castles, towns and signs (override for other sets)."""
    s = self.s
    return list(s.castles) + list(s.towns) + sorted(p for p, v in s.markers.items() if v == 0x90)

  def roads(self):
    """Grass roads joining the road nodes (Prim: each next site to the network built so far)."""
    nodes = self.road_nodes()
    net = {nodes[0]}
    todo = nodes[1:]
    while todo:
      nxt = min(todo, key=lambda a: min(abs(a[0] - b[0]) + abs(a[1] - b[1]) for b in net))
      todo.remove(nxt)
      path = self.path({nxt}, net, walk=0.5)
      if path is None:
        raise Fail("road blocked")
      net |= set(path)
      self.carve(path, desert_too=self.road_desert)
    for _ in range(self.road_loops):
      a, b = self.rng.sample(self.road_nodes(), 2)
      path = self.path({a}, {b}, walk=0.5)
      if path:
        self.carve(path, desert_too=self.road_desert)

  # -- repair loop
  def tile_grid(self):
    t = [0] * N
    for y in range(H):
      for x in range(W):
        v = self.fixed.get((x, y))
        t[y * W + x] = SOLID[self.cls[y][x]] if v is None else v & 0x7F
    return t

  def bad_cells(self):
    """Terrain cells to turn into grass: shapes without art (edge_wanted == -1), tiles in no 2x2 block of their own
    terrain, and one cell of each pair that meets another only diagonally (checker rule R12; the generator also
    rejects water diagonals, which the checker only warns about). Fixed cells are never returned; a pair of two
    fixed or protected cells cannot be repaired and raises Fail."""
    t = self.tile_grid()
    tile = lambda x, y: t[y * W + x]   # noqa: E731
    free = lambda p: p not in self.fixed and self.cls[p[1]][p[0]] in TERRAIN   # noqa: E731
    bad = {(x, y) for y in range(H) for x in range(W) if free((x, y)) and edge_wanted(tile, x, y) == -1}
    lone, diag = block2x2_violations(tile)
    bad.update(p for p in lone if free(p))
    for a, b, _ in diag:
      if a in bad or b in bad:
        continue
      options = [p for p in (a, b) if free(p) and p not in self.keepw]
      if not options:
        raise Fail("diagonal join of fixed or protected cells")
      bad.add(options[0])
    return sorted(bad, key=lambda p: (p[1], p[0]))

  def beach(self):
    """Desert within one step (8 directions) of any water becomes grass: the desert never touches the sea."""
    changed = False
    for y in range(H):
      for x in range(W):
        if (x, y) not in self.fixed and self.cls[y][x] == DESERT and any(
            0 <= x + a < W and 0 <= y + b < H and self.cls[y + b][x + a] == WATER for a in (-1, 0, 1) for b in (-1, 0, 1)):
          self.cls[y][x] = GRASS
          changed = True
    return changed

  def heal(self, x, y, rnd):
    """Class a shape-repair cell takes in round `rnd` of fix_shapes (default grass; a theme may merge it into its surroundings)."""
    return GRASS

  def fix_shapes(self):
    """Turn every shape without art into `heal()`'s class (grass) until none is left (never touches the protected water)."""
    for rnd in range(60):
      self.beach()
      bad = self.bad_cells()
      if not bad:
        return
      new = {}
      for x, y in bad:
        if (x, y) in self.keepw:
          raise Fail("protected water has a bad shape")
        new[(x, y)] = self.heal(x, y, rnd)
      for (x, y), c in new.items():
        self.cls[y][x] = c
    raise Fail("shape repair does not converge")

  def walk_components(self):
    cells = {(x, y) for y in range(H) for x in range(W)
             if (self.is_walkable_fixed(self.fixed[(x, y)]) if (x, y) in self.fixed else self.cls[y][x] in (GRASS, DESERT))}
    return components(cells)

  def needs_reach(self, comp):
    """A walk component matters when it holds a plain-grass tile or a site (desert-only pockets are optional)."""
    return any((x, y) in self.fixed or self.cls[y][x] == GRASS for x, y in comp)

  def join(self):
    """Carve a grass corridor from every stray walk component to the main one until there is a single network."""
    for _ in range(200):
      comps = [c for c in self.walk_components() if self.needs_reach(c)]
      if len(comps) <= 1:
        return
      comps.sort(key=lambda c: (-len(c), min(c)))
      main = comps[0]
      path = self.path(comps[1], main, walk=0.05)
      if path is None:
        raise Fail("a component cannot be joined")
      self.carve(path, desert_too=False)
    raise Fail("join does not converge")

  def repair(self):
    """Shape repair (+ joining when JOIN) until stable; raises Fail when it cannot."""
    for _ in range(12):
      self.fix_shapes()
      before = [row[:] for row in self.cls]
      if self.JOIN:
        self.join()
      if before == self.cls:
        break
    self.fix_shapes()
    if self.JOIN and len([c for c in self.walk_components() if self.needs_reach(c)]) > 1:
      raise Fail("not one network")

  # -- reward spots as chokepoints (checker R13)
  def reward_pieces(self):
    """(pieces, plain, chests) for the R13 model: `pieces` = 4-connected groups of walkable cells when no reward spot
    (raw 0x8B) can be crossed, `plain` = the same with reward spots crossable (each a list of cell sets)."""
    walk = {(x, y) for y in range(H) for x in range(W)
            if (self.is_walkable_fixed(self.fixed[(x, y)]) if (x, y) in self.fixed else self.cls[y][x] in (GRASS, DESERT))}
    chests = {p for p, v in self.fixed.items() if v in self.CUT}
    return components(walk - chests), components(walk), chests

  def open_sea(self):
    """Water cells (class WATER) 4-connected to a map-edge water cell."""
    edge = [(x, y) for x in range(W) for y in (0, H - 1)] + [(x, y) for y in range(1, H - 1) for x in (0, W - 1)]
    seen = {p for p in edge if self.cls[p[1]][p[0]] == WATER}
    stack = sorted(seen)
    while stack:
      for q in n4(*stack.pop()):
        if 0 <= q[0] < W and 0 <= q[1] < H and q not in seen and self.cls[q[1]][q[0]] == WATER:
          seen.add(q)
          stack.append(q)
    return seen

  def carve_bypass(self, path):
    """Mountains, woods (and desert) of a bypass path become road; lake cells (not protected water) become grass."""
    self.carve(path, desert_too=False)
    for x, y in path:
      if self.cls[y][x] == WATER and (x, y) not in self.keepw and (x, y) not in self.fixed:
        self.cls[y][x] = GRASS

  def reward_groups(self):
    """(groups, lonely, required): `groups` = groups of required cut pieces that lie in one plain walk component, [[piece,
    ...]] with 2 or more pieces each; `lonely` = reward spots with no walkable cell next to them at all (only other reward
    spots); `required` = the cells of every required piece. A piece is required when it holds plain grass or a site (not a
    reward spot); a reward spot with no required piece next to it makes its largest neighbouring piece required (the spot
    itself must stay reachable)."""
    pieces, plain, chests = self.reward_pieces()
    owner = {c: i for i, comp in enumerate(pieces) for c in comp}
    plain_of = {c: i for i, comp in enumerate(plain) for c in comp}
    need = {i for i, comp in enumerate(pieces)
            if any(c in self.fixed or self.cls[c[1]][c[0]] == GRASS for c in comp)}
    lonely, sea = [], None
    for p in sorted(chests):
      near = {owner[q] for q in n4(*p) if q in owner}
      if not near:
        sea = self.open_sea() if sea is None else sea
        if not any(q in sea for q in n4(*p)):               # next to the open sea a boat lands on it: not lonely
          lonely.append(p)
      elif not near & need:
        need.add(min(near, key=lambda i: (-len(pieces[i]), min(pieces[i]))))
    groups = {}
    for i in sorted(need):
      groups.setdefault(plain_of[min(pieces[i])], []).append(pieces[i])
    return [g for g in groups.values() if len(g) > 1], lonely, set().union(*(pieces[i] for i in need)) if need else set()

  def reward_repair(self):
    """Make every required tile reachable without crossing a reward spot (R13): per group of cut pieces of one walk
    component, carve a bypass (cheapest path that treats reward spots as walls, mountains and woods turn to road) from
    each smaller piece to the largest. Raises Fail when no bypass exists (e.g. a spot on a one-tile land bridge)."""
    self.cutmode = True
    road_class, self.road_class = self.road_class, GRASS   # a bypass is a grass road (one cell is enough; desert needs 2x2)
    try:
      for _ in range(30):
        groups, lonely, required = self.reward_groups()
        if not groups and not lonely:
          return
        for p in lonely:                                  # a spot walled in by terrain: open one side towards the network
          path = self.path({p}, required, walk=0.05)
          if path is None:
            raise Fail("a reward spot cannot be reached")
          self.carve_bypass(path[1:])
        for g in groups:
          g.sort(key=lambda c: (-len(c), min(c)))
          main = set(g[0])
          for other in g[1:]:
            path = self.path(other, main, walk=0.05)
            if path is None:
              raise Fail("a reward spot cannot be bypassed")
            self.carve_bypass(path)
            main |= other | set(path)
        self.fix_shapes()
      raise Fail("reward-spot bypasses do not converge")
    finally:
      self.cutmode = False
      self.road_class = road_class

  def build(self):
    self.water_zones()
    self.land()
    self.paint()
    self.stamp_sites()
    self.roads()
    self.stamp_sites()
    self.repair()
    self.reward_repair()

  # -- final tiles
  def tiles(self):
    """Raw map bytes: fixed tiles as they are, terrain as the edge/corner variant its neighbours imply."""
    t = self.tile_grid()
    tile = lambda x, y: t[y * W + x]   # noqa: E731
    out = bytearray(N)
    for y in range(H):
      for x in range(W):
        p = (x, y)
        if p in self.fixed:
          out[y * W + x] = self.fixed[p]
        elif self.cls[y][x] == GRASS:
          out[y * W + x] = 0
        else:
          want = edge_wanted(tile, x, y)
          if want == -1:
            raise Fail("shape without art")
          out[y * W + x] = SOLID[self.cls[y][x]] if want is None else want
    return bytes(out)


def register(plan_cls):
  """Add a Plan subclass to THEMES under its NAME (use at the bottom of kb/gen<name>.py)."""
  THEMES[plan_cls.NAME] = plan_cls
  return plan_cls


def load_themes():
  """Import kb/gen<name>.py for every continent name; modules that do not exist yet are skipped."""
  import importlib
  for name in NAMES:
    try:
      importlib.import_module(f"kb.gen{name}")
    except ImportError as e:
      if getattr(e, "name", None) != f"kb.gen{name}":
        print(f"warning: kb.gen{name} failed to import: {e}", file=sys.stderr)
  return THEMES


def theme_class(theme):
  """Plan subclass for a registered name or a class."""
  if isinstance(theme, str):
    if theme not in THEMES:
      load_themes()
    if theme not in THEMES:
      raise GenerationError(f"unknown continent {theme!r}: available {sorted(THEMES) or 'none'}, planned {', '.join(NAMES)}")
    return THEMES[theme]
  return theme


# ---- driver
def generate_map(theme, rom_data, seed, sites=None, attempts=ATTEMPTS, original=None):
  """(raw map bytes of the theme's continent, attempt number) for `seed`; the first attempt whose 4-map set passes the
  whole checker wins (R10 mismatches count as errors on the new continent). Raises GenerationError when none passes."""
  plan_cls = theme_class(theme)
  k = plan_cls.K
  sites = sites or Sites(rom_data, k)
  original = original or MapSet.from_rom(rom_data)
  last = None
  for attempt in range(attempts):
    rng = random.Random(seed * 1000 + attempt)
    plan = plan_cls(sites, rng, seed)
    try:
      plan.build()
      raw = plan.tiles()
    except Fail as e:
      last = f"attempt {attempt}: {e}"
      continue
    raws = list(original.raw)
    raws[k] = raw
    maps = MapSet(raws)
    errs = errors(check(maps, rom_data, strict_reward={k}, strict_art={k}))
    bad = edge_mismatches(maps)[k]               # the originals' exceptions must not excuse anything on the new continent
    if bad:
      errs.append(f"{len(bad)} edge-tile mismatches at {bad[:3]}")
    if not errs:
      return raw, attempt
    last = f"attempt {attempt}: " + "; ".join(str(f) for f in errs[:2])
  raise GenerationError(f"{plan_cls.NAME} seed {seed}: no attempt passed ({last})")


def generate_attempt(theme, rom_data, seed, attempt, sites=None):
  """Raw map bytes of one attempt of `seed`, without the checker: the build regenerates a picked map from its recorded
  (seed, attempt) this way and compares the result with the recorded SHA-1. Raises Fail if the attempt fails."""
  plan_cls = theme_class(theme)
  plan = plan_cls(sites or Sites(rom_data, plan_cls.K), random.Random(seed * 1000 + attempt), seed)
  plan.build()
  return plan.tiles()


def generate(rom_data, continent, seed, **kw):
  """The four raw maps [Continentia, Forestria, Archipelia, Saharia] as bytes (the named one generated), and the attempt used."""
  plan_cls = theme_class(continent)
  original = MapSet.from_rom(rom_data)
  raw, attempt = generate_map(plan_cls, rom_data, seed, original=original, **kw)
  maps = list(original.raw)
  maps[plan_cls.K] = raw
  return maps, attempt


def write_maps(maps, out):
  """Write the four maps as DIR/{continentia,forestria,archipelia,saharia}.bin."""
  out = Path(out)
  out.mkdir(parents=True, exist_ok=True)
  for name, data in zip(NAMES, maps):
    (out / f"{name}.bin").write_bytes(data)
  return out


def ascii_map(raw):
  """64 lines of text, y = 63 first. ~ sea, . grass, d desert, M mountains, f woods, c castle, C gate, T town, $ chest, s sign, a army."""
  marks = {0x85: "C", 0x8A: "T", 0x8B: "$", 0x90: "s", 0x91: "a"}
  def ch(v):
    if v & 0x80:
      return marks.get(v, "?")
    return "." if v == 0 else "c" if v < 8 else "~" if v <= 0x20 else "f" if v <= 0x2D else "d" if v <= 0x3A else "M" if v <= 0x47 else "!"
  return "\n".join("".join(ch(raw[y * W + x]) for x in range(W)) for y in range(H - 1, -1, -1))


def main(argv=None, default_continent="saharia"):
  """CLI: --continent NAME --seed N [--out DIR] [--ascii] [--single]."""
  from .rom import Rom
  ap = argparse.ArgumentParser(description="Generate a continent and write the four-map set.")
  ap.add_argument("--continent", default=default_continent, help="saharia|forestria|archipelia|continentia (those with a kb/gen<name>.py)")
  ap.add_argument("--seed", type=int, help="seed (default: the theme's DEFAULT_SEED)")
  ap.add_argument("--out", help="output folder (default build/gen/NAME-sN; the default seed also fills build/gen/NAME)")
  ap.add_argument("--ascii", action="store_true", help="print the generated continent as 64 lines of text")
  ap.add_argument("--single", action="store_true", help="also write the single 4096-byte map to build/pool/NAME/all/sN.bin")
  args = ap.parse_args(argv)
  load_themes()
  if args.continent not in THEMES:
    print(f"error: unknown continent {args.continent!r}; available: {', '.join(sorted(THEMES)) or 'none'} "
          f"(planned: {', '.join(NAMES)})", file=sys.stderr)
    return 2
  plan_cls = THEMES[args.continent]
  seed = plan_cls.DEFAULT_SEED if args.seed is None else args.seed
  maps, attempt = generate(bytes(Rom.load().data), plan_cls, seed)
  name = plan_cls.NAME
  outs = [Path(args.out)] if args.out else [GEN_DIR / f"{name}-s{seed}"] + ([GEN_DIR / name] if seed == plan_cls.DEFAULT_SEED else [])
  for out in outs:
    write_maps(maps, out)
  if args.single:
    single = POOL_DIR / name / "all" / f"s{seed}.bin"
    single.parent.mkdir(parents=True, exist_ok=True)
    single.write_bytes(maps[plan_cls.K])
    outs.append(single)
  print(f"{name} seed {seed}: attempt {attempt}, checker passes, digest {MapSet(maps).digest()}")
  print("wrote " + ", ".join(str(o) for o in outs))
  if args.ascii:
    print(ascii_map(maps[plan_cls.K]))
  return 0
