"""Archipelia theme (continent 2) on the shared generator core kb/gencommon.py.

Many islands in a sea. The sites keep their original coordinates; they are grouped (single linkage, Chebyshev
distance `Style.group`) and every group grows an island around a skeleton (the minimum spanning tree of its sites, plus
optional lobes), with a per-seed roughness and bays. Per seed the sea share is drawn (water 50..70%): the grown islands'
width is bisected to a share of the land budget (`Style.free` is left to empty islands of any size and shape, placed in the
free water, so the sea looks different from seed to seed even though the sites never move). Islands keep a channel of
`Style.gap` cells to each other. Clearings vary per site (`Style.clear`: 3x3, plus shape, or the tile with one path cell;
castles and towns keep their rings): the checker's join, shape and reward-cut repairs make every site reachable.
Terrain, corridors and repairs are the art core's (kb/genart.py, ArtPlan): every island gets a biome (woods, mountain
or mixed ranges, via the `bias` hook), then sand, ponds, ridges between the spots' neighbourhoods and winding ranges; the
corridor network never crosses the sea (`step_cost`), `join()` joins the walk pieces of each island on foot, boats join
the islands (R09 starts at the arrival tile on the open sea), and the repair loop adds open-square rocks (R18) and spot
spreading (R17). `repair()` then checks: every dock on the open sea, at least 5 islands (the original has 5), at least half of the map water.

  python -m kb.genarchipelia --seed 1 [--out DIR] [--ascii]    (same as tools/gen_continent.py --continent archipelia)
"""

import math
import random
import sys
from dataclasses import dataclass

from .gencommon import (BODY, DESERT, GRASS, H, MOUNT, W, WATER, WOODS, Fail, components, dilate, fbm, main as _main,
                        register)
from .genart import ArtPlan
from .mapcheck import N, block2x2_violations, edge_wanted, n4

K = 2                      # Archipelia's continent index
DEFAULT_SEED = 1
SHAPES = ("round", "long", "crescent")


@dataclass
class Style:
  """Per-seed layout choices (drawn from random.Random(seed) only, so every attempt of a seed shares them)."""
  link: int = 6               # sites closer than this (Chebyshev, chained) share an island: 5 -> ~12 groups, 8 -> 3
  gap: int = 3                # water width kept between islands (2..6)
  thick: float = 2.5          # base half width of the grown land around a group's skeleton (scaled to hit the land budget)
  water: float = 0.6          # target water share of the map (0.50..0.70)
  free: float = 0.4           # share of the land beyond the sites' cores that goes to empty islands
  lobes: int = 1              # extra lobes (peninsulas) per big group
  p_big: float = 0.3          # chance that an empty island is a big one
  tiny_r: tuple = (1.8, 3.2)  # tiny island radius range
  big_r: tuple = (5.0, 8.0)
  shapes: tuple = (1.0, 1.0, 1.0)     # weights of round / long / crescent for the empty islands and the lobes
  rough: float = 0.5          # coast noise amplitude (0..1 of the width)
  noise: int = 8              # coast noise scale
  bays: float = 0.0           # 0..1 how many notches are bitten out of the islands
  beach: float = 0.5          # share of the coast that keeps a grass band (the rest may be woods or mountains to the water)
  smooth: int = 1
  clear: tuple = (1.0, 1.0, 1.0)      # weights of full 3x3 / plus / single-path clearings of the small sites
  patch: int = 6              # terrain patch scale
  room: float = 0.08          # how much terrain prefers cells away from the sites (0: ignores them)
  tw: float = 0.3             # per-seed share of an island's free cells that is woods / mountains / desert (island biomes scale it)
  tm: float = 0.3
  td: float = 0.1
  biomes: tuple = (2, 3, 3, 1, 2)      # weights of grass / woods / mountain / desert / mixed islands
  merge: int = 0              # closing radius: islands closer than 2*merge cells fuse (fewer, bigger islands)
  splits: int = 0             # channels cut across big islands (more islands)
  isl: int = 10               # islands wanted: tiny empty islands and split channels until there are this many
  lakes: int = 1
  lake_r: tuple = (1.8, 3.4)
  road: str = "natural"
  loops: int = 0

  @classmethod
  def draw(cls, seed):
    """The style vector of `seed`: independent draws."""
    r = random.Random(seed)
    st = cls()
    st.link = r.choice((9, 10, 10, 11))                # few groups: one main island like the original's (58% of the land)
    st.gap = r.choice((2, 2, 3, 3, 4, 5, 6))
    st.thick = r.uniform(1.5, 3.5)
    st.water = r.uniform(0.52, 0.64)
    st.free = r.choice((0.05, 0.1, 0.2, 0.3))
    st.lobes = r.choice((0, 0, 1, 1, 2, 3))
    st.p_big = r.choice((0.0, 0.15, 0.3, 0.5, 0.8))
    a = r.uniform(1.6, 2.8)
    st.tiny_r = (a, a + r.uniform(0.5, 2.0))
    b = r.uniform(4.0, 7.0)
    st.big_r = (b, b + r.uniform(1.0, 5.0))
    st.shapes = tuple(r.choice((0.2, 1.0, 1.0, 3.0)) for _ in SHAPES)
    st.rough = r.uniform(0.15, 0.9)
    st.noise = r.choice((5, 7, 9, 12, 16))
    st.bays = r.choice((0.0, 0.0, 0.3, 0.6, 1.0))
    st.beach = r.choice((0.0, 0.0, 0.1, 0.3, 0.5))
    st.smooth = r.choice((1, 1, 2))
    st.clear = (r.choice((0.0, 0.0, 0.0, 1.0, 2.0)), r.choice((0.0, 1.0, 2.0)), r.choice((2.0, 4.0, 8.0)))   # 3x3, plus, one
    st.patch = r.choice((5, 6, 8, 10, 12))
    st.room = r.choice((0.04, 0.08, 0.12))
    u, split = r.uniform(0.85, 1.0), r.choice((0.1, 0.3, 0.5, 0.5, 0.7, 0.9)) * r.uniform(0.8, 1.1)
    st.tw, st.tm = u * min(1.0, split), u * (1 - min(1.0, split))
    st.td = r.choice((0.0, 0.0, 0.2, 0.4, 0.7))
    st.biomes = (r.choice((0, 1, 2)),) + tuple(r.choice((0, 1, 2, 4)) for _ in range(4))   # grass, woods, mount, desert, mixed
    if not any(st.biomes[1:]):
      st.biomes = (1, 1, 1, 0, 1)
    st.merge = r.choice((0, 0, 0, 0, 0, 1))
    st.splits = r.choice((0, 0, 0, 1))
    st.isl = r.choice((5, 6, 6, 7, 8))                  # islands wanted (the original has 5)
    st.lakes = r.choice((0, 1, 2, 3, 4))
    a = r.uniform(1.8, 3.0)
    st.lake_r = (a, a + r.uniform(0.0, 2.0))
    st.road = r.choice(("natural", "direct", "winding", "loops"))
    st.loops = 2 if st.road == "loops" else 0
    st.weights = {WOODS: r.uniform(1.0, 1.6), MOUNT: r.uniform(0.7, 1.2)}   # ArtPlan.paint: range classes
    st.scale = r.choice((8, 12, 16))
    st.basin = r.choice((0.0, 0.0, 0.04, 0.08))         # sand share of the land
    st.lakes = r.choice((0.0, 0.0, 0.02, 0.04))         # lake share of the land
    st.group = r.choice((2, 3, 3, 4))                   # cell_ridges: spots per neighbourhood
    st.mass = True                                      # solid wall islands the corridors carve (wall pieces like the original's)
    return st


def seg_points(a, b):
  """Cells (floats allowed) along the segment a-b, one per unit length."""
  n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1])))
  return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]


def mst_edges(pts):
  """Prim minimum spanning tree over points (Euclid): list of (a, b)."""
  if len(pts) < 2:
    return []
  done, todo, out = [pts[0]], list(pts[1:]), []
  while todo:
    a, b = min(((p, q) for p in done for q in todo), key=lambda pq: (pq[0][0] - pq[1][0]) ** 2 + (pq[0][1] - pq[1][1]) ** 2)
    out.append((a, b))
    done.append(b)
    todo.remove(b)
  return out


@register
class ArchipeliaPlan(ArtPlan):
  NAME = "archipelia"
  K = K
  DEFAULT_SEED = DEFAULT_SEED
  JOIN = True                           # join() works per island: boats join the islands
  ROCK = (WOODS, MOUNT)
  SEAMS = 0.02                          # a mixed island keeps woods and mountains, touching
  SHORE = True                          # the network hangs off a coast ring in dead ends: masses stay whole
  JOIN_WALLS = "sea"                    # then plugs join wall pieces and seal unused coast
  GRASS_TARGET = 0.2
  REGION_TARGET = 3                     # checker R16: Archipelia's original holds at most 3 armies in one region
  DENSITY_TARGET = 0.92                 # checker R17 limit 1.0 (the original 0.87)

  def __init__(self, sites, rng, seed=0):
    super().__init__(sites, rng, seed)
    st = self.style = Style.draw(seed)
    self.jitter_amp = {"direct": 0.1, "winding": 1.6}.get(st.road, 0.6)
    self.road_loops = st.loops
    self.shape_noise = None
    self.open_water = set()
    self.sites_all = set()
    self.core = set()
    self.islands = 0
    self.style_ring = 1                  # how far a channel keeps from sites (relaxed to 1 when it cannot pass)

  # ---- land
  def groups(self, dist=None):
    """Site groups (single linkage, Chebyshev distance < style.group or `dist`), each a sorted list; docks excluded."""
    dist = dist or self.style.link
    pts = sorted(p for p in self.fixed if p not in self.s.docks)
    seen, out = set(), []
    for p in pts:
      if p in seen:
        continue
      comp, stack = [p], [p]
      seen.add(p)
      while stack:
        a = stack.pop()
        for q in pts:
          if q not in seen and max(abs(a[0] - q[0]), abs(a[1] - q[1])) < dist:
            seen.add(q)
            comp.append(q)
            stack.append(q)
      out.append(sorted(comp))
    return out

  def approaches(self):
    """Open water in front of every dock: the core's 3-wide bay, extended to 15 cells and 5 wide (never over a site's 2-ring),
    so the islands do not close the way out to the sea."""
    s = self.s
    protected = dilate((set(self.fixed) - set(s.docks)) | set(s.landings), 2)
    out = set()
    for (tx, ty), (dx, dy) in zip(s.towns, s.docks):
      ux, uy = dx - tx, dy - ty
      vx, vy = (0, 1) if ux else (1, 0)
      out |= {(dx + t * ux + p * vx, dy + t * uy + p * vy) for t in range(15) for p in (-2, -1, 0, 1, 2)}
    return {c for c in out if 0 <= c[0] < W and 0 <= c[1] < H and c not in protected}

  def pick_shape(self):
    return self.rng.choices(SHAPES, weights=self.style.shapes)[0]

  def skeleton(self, shape, cx, cy, size):
    """Points of a round / elongated / crescent skeleton of about `size` cells across, centred on (cx, cy)."""
    rng = self.rng
    if shape == "round":
      return [(cx, cy)]
    theta = rng.uniform(0, math.pi)
    if shape == "long":
      ln = size * rng.uniform(0.8, 1.6)
      dx, dy = math.cos(theta) * ln / 2, math.sin(theta) * ln / 2
      bend = rng.uniform(-0.25, 0.25) * ln
      mx, my = cx - math.sin(theta) * bend, cy + math.cos(theta) * bend
      return seg_points((cx - dx, cy - dy), (mx, my)) + seg_points((mx, my), (cx + dx, cy + dy))
    rad = size * rng.uniform(0.5, 0.9)                    # crescent: an arc of 100..220 degrees
    span = math.radians(rng.uniform(100, 220))
    n = max(3, int(rad * span))
    return [(cx + rad * math.cos(theta + span * (i / n - 0.5)), cy + rad * math.sin(theta + span * (i / n - 0.5))) for i in range(n + 1)]

  def isl_blob(self, points, width):
    """Land cells within a noisy `width` of the skeleton points (the bay notches bite out discs near the rim)."""
    st, noise = self.style, self.shape_noise
    amp = st.rough
    reach = int(width * (1 + amp) + 2)
    cells = set()
    for px, py in points:
      for y in range(max(2, int(py) - reach), min(H - 2, int(py) + reach + 1)):
        for x in range(max(2, int(px) - reach), min(W - 2, int(px) + reach + 1)):
          if math.hypot(x - px, y - py) < width * (1 + amp * (noise[y][x] - 0.5) * 2):
            cells.add((x, y))
    if st.bays and cells and len(points) > 4:
      cells -= self.bites(cells, st.bays)
    return cells

  def bites(self, cells, strength):
    """Discs bitten out of the rim of an island (bays), at most a couple per island, scaled by `strength`."""
    rng = self.rng
    rim = sorted(c for c in cells if any(q not in cells for q in n4(*c)))
    bite = set()
    for _ in range(rng.randint(0, 1 + int(2 * strength))):
      if not rim:
        break
      cx, cy = rng.choice(rim)
      r = rng.uniform(1.6, 2.2 + 2.0 * strength)
      bite |= {(x, y) for x in range(int(cx - r) - 1, int(cx + r) + 2) for y in range(int(cy - r) - 1, int(cy + r) + 2)
               if math.hypot(x - cx, y - cy) <= r}
    return bite

  # ---- sites: clearings and forced land
  def plan_sites(self):
    """Choose every site's clearing and the land that is forced around it (self.clear, self.core, self.sites_all).
    Castles (body + a 3x3 clearing at the foot of the gate) and towns (3x3) keep theirs; the small sites (rewards, signs, army spots) get, per site, a full 3x3 clearing, a plus,
    or only the tile with one path cell (the joining repair carves the rest)."""
    s, st, rng = self.s, self.style, self.rng
    sites = set(self.fixed) - set(s.docks)
    towns = set(s.towns)
    bodies = set()
    clear = set(dilate(towns, 1))
    core = set(dilate(towns, 2))
    for gx, gy in s.castles:                              # a castle: its body, and a 3x3 clearing at the foot of its gate
      body = {(gx + dx, gy + dy) for dx, dy in BODY}
      bodies |= body
      clear |= body | dilate([(gx, gy - 1)], 1)
      core |= dilate(body, 1) | dilate([(gx, gy - 1)], 2)
    big = towns | bodies
    chests = {p for p, v in s.markers.items() if v == 0x8B}
    for p in sorted(sites - big):
      mode = rng.choices(("full", "plus", "one"), weights=st.clear)[0]
      x, y = p
      near = [(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
      if mode == "full":
        cells = dilate([p], 1) if p not in chests else {p, *near}
      elif mode == "plus":
        cells = {p, *near}
      else:
        cells = {p, rng.choice(near)}
      clear |= cells
      core |= cells
    box = {(x, y) for x in range(2, 62) for y in range(2, 62)}
    self.sites_all = sites
    self.clear = clear - self.keepw
    self.core = ((core & box) | self.clear) - self.keepw

  def clearings(self):
    """The core's hook: the plan made in plan_sites (the clearing sets are stored; the site set is returned)."""
    return self.sites_all

  def shape_land(self, land, base=GRASS, single=False, smooth=1):
    """The core's shape_land with the forced land of plan_sites (ring 1 around small sites, 2 around castles and towns)."""
    self.clearings()
    land = set(land) | self.core
    for _ in range(smooth):
      land = {(x, y) for y in range(H) for x in range(W)
              if (x, y) in self.clear or ((x, y) in land and sum((x + a, y + b) in land for a in (-1, 0, 1) for b in (-1, 0, 1)) >= 4)
              or sum((x + a, y + b) in land for a in (-1, 0, 1) for b in (-1, 0, 1)) >= 6}
    land -= self.keepw
    land |= self.core | self.clear | set(self.fixed)
    land -= self.keepw - set(self.fixed)
    self.landset = land
    for y in range(H):
      for x in range(W):
        self.cls[y][x] = base if (x, y) in self.landset else WATER

  # ---- land
  def group_island(self, sites, others, scale):
    """Grown land of one site group: skeleton (MST of the sites, + lobes), thickness from the style x `scale`, minus the channel to others."""
    rng, st = self.rng, self.style
    width = st.thick * scale * rng.uniform(0.6, 1.5)
    pts = []
    for a, b in mst_edges(sites):
      pts += seg_points(a, b)
    if not pts:
      pts = [sites[0]]
    cx = sum(x for x, _ in sites) / len(sites)
    cy = sum(y for _, y in sites) / len(sites)
    land = self.isl_blob(pts, width)
    if len(sites) < 4:                                    # small groups get a shape of their own around the sites
      land |= self.isl_blob(self.skeleton(self.pick_shape(), cx, cy, 6 + 2 * width), width * 0.8)
    for _ in range(st.lobes if len(sites) >= 4 else 0):
      sx, sy = rng.choice(sites)
      ang = rng.uniform(0, 2 * math.pi)
      d = rng.uniform(4, 9) * max(0.5, scale)
      lx, ly = sx + math.cos(ang) * d, sy + math.sin(ang) * d
      land |= self.isl_blob(self.skeleton(self.pick_shape(), lx, ly, rng.uniform(5, 11)), width * rng.uniform(0.6, 1.0))
    return land - dilate(others, st.gap)

  def empty_island(self, forbid, radius):
    """An island without sites placed in free water (`forbid` = cells too near land or docks); None when no place was found."""
    rng = self.rng
    shape = self.pick_shape()
    for _ in range(40):
      r = rng.uniform(*radius)
      cx, cy = rng.uniform(3 + 0.6 * r, 60 - 0.6 * r), rng.uniform(3 + 0.6 * r, 60 - 0.6 * r)
      if (int(cx), int(cy)) in forbid:
        continue
      land = self.isl_blob(self.skeleton(shape, cx, cy, 2 * r), r * 0.8 if shape != "round" else r)
      if len(land) < 9 or land & forbid:
        continue
      return land
    return None

  def grown_land(self, groups, order, scale, seed, free):
    """All group islands for one width `scale` (`free` = land of the empty islands, which they keep a channel to); random choices
    come from a stream of `seed`, so trials differ only by `scale`."""
    saved, self.rng = self.rng, random.Random(seed)
    try:
      cores = [dilate(g, 1) for g in groups]
      grown = {}
      for i in order:
        others = set(free)
        for j, c in enumerate(cores):
          if j != i:
            others |= c
        for j, g in grown.items():
          others |= g
        grown[i] = (self.group_island(groups[i], others, scale) - self.open_water) | cores[i]
      land = set()
      for g in grown.values():
        land |= g
      return land
    finally:
      self.rng = saved

  def free_islands(self, budget):
    """Empty islands (big and tiny, any shape) in the water away from the sites until they hold `budget` cells
    (smaller ones when it gets crowded); returns their land."""
    rng, st = self.rng, self.style
    forbid = dilate(self.core, st.gap) | dilate(self.keepw, 2) | self.open_water
    land, fails, shrink = set(), 0, 1.0
    while len(land) < budget and fails < 16:
      radius = st.big_r if rng.random() < st.p_big else st.tiny_r
      isl = self.empty_island(forbid, (max(1.6, radius[0] * shrink), max(1.8, radius[1] * shrink)))
      if not isl:
        fails += 1
        shrink *= 0.85
        continue
      land |= isl
      forbid |= dilate(isl, st.gap)
    return land

  def land(self):
    """Empty islands first, then islands around the site groups (width bisected to the land budget); docks and bays are water."""
    st, rng = self.style, self.rng
    self.shape_noise = fbm(rng, st.noise, 2)
    self.plan_sites()
    self.open_water = open_water = self.approaches()
    seed = rng.randrange(1 << 30)
    want = (1 - st.water) * 4020                           # land cells wanted (the checker's share excludes the markers)
    base = len(self.core)
    free = self.free_islands(st.free * max(0.0, want - base))
    goal = max(base, 1.12 * want - len(free - self.core))  # the grown islands' share (with the cores); the repairs eat ~10%
    for dist in range(st.link, st.link + 6):             # sites farther apart share an island when the islands cannot grow enough
      groups = self.groups(dist)
      order = list(range(len(groups)))
      rng.shuffle(order)
      if len(self.grown_land(groups, order, 3.5, seed, free) | self.core) >= 0.95 * goal:
        break
    lo, hi, scale, best = 0.05, 3.5, 1.0, None
    for _ in range(6):                                     # bisection on the island width
      land = self.grown_land(groups, order, scale, seed, free)
      if best is None or abs(len(land | self.core) - goal) < abs(len(best | self.core) - goal):
        best = land
      if len(land | self.core) > goal:
        hi = scale
      else:
        lo = scale
      scale = (lo + hi) / 2
    land = set(best) | self.core | free
    forbid = dilate(land, st.gap) | dilate(self.keepw, 2) | open_water
    for _ in range(14):                                    # enough islands even in a dense layout
      if len(components(land)) >= st.isl:
        break
      isl = self.empty_island(forbid, st.tiny_r)
      if isl:
        land |= isl
        forbid |= dilate(isl, st.gap)
    if st.merge and st.gap > 2 * st.merge and len(components(land)) >= 16:
      land = self.close(land, st.merge)
    land = self.carve_inlets(land - open_water)
    self.shape_land(land, base=GRASS, single=False, smooth=st.smooth)
    self.split(minimum=st.isl)
    for x, y in sorted(self.landset):                      # the smoothing may creep onto the border band: keep two rows of sea
      if not (2 <= x <= 61 and 2 <= y <= 61) and (x, y) not in self.clear and (x, y) not in self.fixed:
        self.landset.discard((x, y))
        self.cls[y][x] = WATER
    self.open_closed_waters()
    self.islands = len(components(self.landset))
    if self.islands < 5:
      raise Fail("too few islands")

  def close(self, land, r):
    """Morphological closing (dilate, then erode, by `r`): narrow straits and small bays between nearby islands fill up."""
    grown = dilate(land, r)
    return {c for c in grown if all((c[0] + a, c[1] + b) in grown for a in range(-r, r + 1) for b in range(-r, r + 1)
                                    if 0 <= c[0] + a < W and 0 <= c[1] + b < H)} & {(x, y) for x in range(2, 62) for y in range(2, 62)}

  def split(self, minimum=0):
    """Cut style.splits channels (about style.gap wide, bent once) across the shaped islands, where they miss the sites'
    clearings and leave two pieces of at least 10 cells (more, until there are `minimum` islands); more islands, closer to the sites
    than the rings alone allow."""
    rng, st = self.rng, self.style
    keep = self.clear | set(self.fixed) | set(self.s.landings)
    land = set(self.landset)
    done = 0
    for _ in range(max(st.splits, minimum) * 30):
      allc = components(land)
      comps = [c for c in allc if len(c) >= 50]
      if done >= st.splits and len(allc) >= minimum:
        break
      if not comps:
        break
      comp = max(rng.sample(comps, min(2, len(comps))), key=len)
      cx, cy = rng.choice(sorted(comp))
      ang = rng.uniform(0, math.pi)
      pts = []
      for sign in (0, math.pi):
        a = ang + sign + rng.uniform(-0.6, 0.6)
        pts += [(cx + math.cos(a) * d, cy + math.sin(a) * d) for d in range(0, rng.randint(6, 26))]
      width = max(1, st.gap // 2)
      cut = {(int(round(x)) + dx, int(round(y)) + dy) for x, y in pts for dx in range(-width + 1, width + 1) for dy in range(-width + 1, width + 1)}
      cut &= comp
      if not cut or cut & keep:
        continue
      rest = components(comp - cut)
      if len([c for c in rest if len(c) >= 10]) > 1:
        land -= cut
        done += 1
    for x, y in self.landset - land:
      self.cls[y][x] = WATER
    self.landset = land

  def sea(self, cells_water=None):
    """The water component of the arrival tile (the open sea) as a set, from the class grid."""
    water = {(x, y) for y in range(H) for x in range(W) if self.cls[y][x] == WATER or (x, y) in self.keepw}
    ax, ay = self.s.arrival
    for comp in components(water):
      if (ax, ay) in comp:
        return comp, water
    raise Fail("arrival is not water")

  def open_closed_waters(self):
    """Water that is not the open sea: bays of docks and water touching several islands get a channel to the sea
    (3 wide, 2 cells away from sites); water of a single island stays a lake."""
    for _ in range(40):
      sea, water = self.sea()
      closed = [c for c in components(water) if not (c & sea)]
      land_comps = components({(x, y) for y in range(H) for x in range(W) if self.cls[y][x] != WATER and (x, y) not in self.keepw})
      todo = None
      for c in sorted(closed, key=lambda c: -len(c)):
        touching = sum(1 for lc in land_comps if any(q in lc for p in c for q in n4(*p)))
        if c & self.keepw or touching > 1:
          todo = c
          break
      if todo is None:
        return
      try:
        self.channel(todo, sea)
      except Fail:
        self.style_ring = 0
        self.channel(todo, sea)
    raise Fail("closed waters remain")

  def channel(self, comp, sea):
    """Cut a 3-wide channel from the closed water `comp` to the sea through land (Fail when the sites are in the way)."""
    sites = set(self.fixed) - set(self.s.docks)
    blocked = dilate(sites | set(self.s.landings), 1 + self.style_ring) - comp
    prev = {c: None for c in sorted(comp)}
    queue = sorted(comp)
    hit = None
    while queue and hit is None:
      nxt = []
      for p in queue:
        for q in n4(*p):
          if q in prev or q in blocked or not (0 <= q[0] < W and 0 <= q[1] < H):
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
      raise Fail("a closed water cannot reach the sea")
    path, p = [], hit
    while p is not None:
      path.append(p)
      p = prev[p]
    cut = dilate(path, 1) - dilate(sites | set(self.s.landings), 1)
    for x, y in cut:
      self.cls[y][x] = WATER
      self.landset.discard((x, y))

  # ---- terrain: the art core's ranges, per island biome
  def paint(self):
    """Every island gets a biome (woods, mountain or mixed ranges); then the core's paint (sand, ponds, ridges between
    the spots' neighbourhoods, winding ranges, closed shapes) over all islands."""
    rng = self.rng
    self.biome_of = {}
    for comp in components(self.landset):
      b = rng.choices(("woods", "mount", "mixed"), weights=(2, 2, 1))[0]
      for c in comp:
        self.biome_of[c] = b
    s = self.s                                           # the islands are grown: only the art core's clearings stay forced
    self.clear = ({(gx, gy - 1) for gx, gy in s.castles} | set(s.landings)) - self.keepw - set(self.extra)
    super().paint()

  def bias(self, x, y, b):
    mod = {"woods": {WOODS: 2.5, MOUNT: 0.4}, "mount": {WOODS: 0.4, MOUNT: 2.5}}.get(self.biome_of.get((x, y)), {})
    return mod.get(b, 1.0)

  def step_cost(self, x, y, walk=0.5):
    """The core's cost, but the sea is never crossed (boats join the islands); ponds may be filled."""
    if self.cls[y][x] == WATER and (x, y) not in self.fixed and ((x, y) in self.keepw or (x, y) in self.sea_now):
      return None
    return super().step_cost(x, y, walk)

  def islands_now(self):
    """Cell -> island index (land cells: not water, or a fixed non-dock tile)."""
    docks = set(self.s.docks)
    land = {(x, y) for y in range(H) for x in range(W)
            if ((x, y) in self.fixed and (x, y) not in docks) or (self.cls[y][x] != WATER and (x, y) not in self.keepw)}
    out = {}
    for i, comp in enumerate(components(land)):
      for c in comp:
        out[c] = i
    return out

  def pieces_by_island(self):
    isl = self.islands_now()
    by = {}
    for c in self.walk_components():
      if self.needs_reach(c):
        by.setdefault(isl.get(min(c)), []).append(c)
    return by

  def join(self):
    """Per island: every walk piece that needs reaching joins the island's largest piece on foot (a piece no corridor
    reaches stays for the boat: coast_access)."""
    for _ in range(200):
      self.sea_now = self.open_sea()
      todo = [ps for ps in self.pieces_by_island().values() if len(ps) > 1]
      if not todo:
        return
      ps = sorted(todo[0], key=lambda c: (-len(c), min(c)))
      path = self.path(ps[1], ps[0], walk=0.05)
      if path is None:
        self.islets |= ps[1]
        continue
      self.carve(path)
    raise Fail("join does not converge")

  def joined(self):
    return all(len(ps) <= 1 for ps in self.pieces_by_island().values())

  def network(self):
    self.sea_now = self.open_sea()
    super().network()

  def coast_access(self):
    self.sea_now = self.open_sea()
    super().coast_access()

  def build(self):
    self.sea_now = set()
    super().build()

  # ---- repair
  def shaky_bays(self):
    """Protected water cells (docks, bays, arrival) whose shape has no art or that only touch water diagonally."""
    t = self.tile_grid()
    tile = lambda x, y: t[y * W + x]   # noqa: E731
    bad = {p for p in self.keepw if edge_wanted(tile, *p) == -1}
    lone, diag = block2x2_violations(tile)
    bad |= {p for p in lone if p in self.keepw}
    free = lambda p: p not in self.fixed and self.cls[p[1]][p[0]] in (DESERT, MOUNT, WOODS, WATER) and p not in self.keepw   # noqa: E731
    for a, b, _ in diag:
      if not free(a) and not free(b):
        bad |= {p for p in (a, b) if p in self.keepw}
    return bad

  def open_bays(self):
    """Where a dock bay has an odd shape, turn the land around it into water (never a site, clearing or landing)."""
    safe = set(self.fixed) | self.clear | set(self.s.landings)
    for rnd in range(40):
      bad = self.shaky_bays()
      if not bad:
        return
      if rnd >= 20:                                      # hemmed in by clearings: give those bay cells up (not the docks)
        for x, y in sorted(bad - set(self.s.docks)):
          self.keepw.discard((x, y))
          self.cls[y][x] = GRASS
          self.landset.add((x, y))
        continue
      for x, y in sorted(bad):
        for dx in (-1, 0, 1):
          for dy in (-1, 0, 1):
            q = (x + dx, y + dy)
            if 0 <= q[0] < W and 0 <= q[1] < H and q not in safe:
              self.cls[q[1]][q[0]] = WATER
              self.landset.discard(q)
              self.keepw.add(q)
    raise Fail("a dock bay keeps a bad shape")

  def fix_shapes(self):
    """The core's shape repair; when it trips over an odd dock bay, widen the bay (open_bays) and go on."""
    for _ in range(8):
      try:
        return super().fix_shapes()
      except Fail as e:
        if "protected water" not in str(e) and "diagonal join" not in str(e):
          raise
        self.open_bays()
    return super().fix_shapes()

  def repair(self):
    """The art core's repair loop (shapes, per-island joins, R13, open squares, spot spreading, fords), then the island
    checks: every dock on the open sea, at least 5 islands (the original has 5), at least half of the map water."""
    self.open_bays()
    super().repair()
    sea, _ = self.sea()
    if any(d not in sea for d in self.s.docks):
      raise Fail("a dock is not in the open sea")
    self.islands = len(components({(x, y) for y in range(H) for x in range(W) if self.cls[y][x] != WATER and (x, y) not in self.keepw}))
    water = sum(1 for y in range(H) for x in range(W) if self.cls[y][x] == WATER or (x, y) in self.keepw)
    if self.islands < 5:
      raise Fail("too few islands after the repairs")
    if water < 0.5 * (N - len(self.s.markers)):
      raise Fail("less than half of the map is water")


def main(argv=None):
  return _main(argv, default_continent="archipelia")


if __name__ == "__main__":
  sys.exit(main())
