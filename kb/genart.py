"""Layout-first ("artistic") generator core, iteration 2: walls first, then pockets and corridors carved through them.

The aim is maps like the originals: every castle and town tucked into a pocket enclosed by natural walls, pockets joined
by natural corridors, no large open field sprinkled with monsters and chests, and every town's boat on the open sea. The original maps are dense: about 16% grass on Continentia,
mostly one-cell paths between thick mountain, woods and water walls, chests at the end of short dead ends.

A theme (kb/gen<name>.py) subclasses `ArtPlan` (itself a gencommon.Plan, so Sites, the dock bays, `shape_land`, `tiles()`,
`join()` and the R13 `reward_repair()` are the core's) and provides:
  - `land()`: the land mask (call `self.shape_land(land, base=..., single=...)`); every dock bay must reach the open sea
    (`carve_inlets`, which raises Fail otherwise: checker R14);
  - `paint()`: a WALL class for every land cell (mountains, woods, desert, lakes); no grass;
  - knobs (class attributes): POCKET_R / TOWN_R (pocket radius ranges), MEANDER (corridor wiggle), LOOPS (extra
    corridors closing loops), GLADES (small widenings), REGION_TARGET (armies per monster region), PATH_CLASS.

Pipeline (`build`): water_zones -> land -> paint -> pockets around castles and towns -> corridor network over the hubs
(castle approaches, towns, landings, signs, army spots, dwellings; Prim on a meandering cost field; chests are walls for
it, so no corridor runs through a reward spot: R13) -> a spur from every chest to the network (dead-end alcoves) ->
glades -> coast access for walk pieces without one -> repair loop until stable:
  - `fix_shapes()`: the core's shape repair plus NOTCHES (checker R15, the square cut the tile art draws when a diagonal
    neighbour is another family while both sides next to it are the tile's own);
  - `join()` (JOIN themes), `reward_repair()` (R13);
  - `plug_open()`: a free-standing 2x2 rock in every open square larger than OPEN_MAX (checker R18);
  - `fords()`: a 2x2 sand ford on a one-cell corridor that splits every monster region holding more than REGION_TARGET
    army spots (monsters only enter 0x00 tiles, docs/engine.md "King's castle valley"; checker R16).
R13 model: `CUT` (chests, signs, dwellings: the tiles the tour never walks across) are walls for the bypass search, so no
castle, town or required tile is reachable only across one. Hooks: `bias(x, y, cls)` (per-cell range-class weight;
Archipelia's island biomes), `joined()` (when the repair loop may stop; Archipelia: one walk network per island), SEAMS
(a wall network keeps both woods and mountains, with a grass pass where they meet: Forestria).
Cells in `self.pin` keep their class (Continentia's ring around the verbatim King's valley); a bad pinned cell grows its
class over its free neighbours instead.
"""

import math

from .gencommon import (DESERT, GRASS, H, MOUNT, TERRAIN, W, WATER, WOODS, Fail, Plan, components, dilate, fbm,
                        island_mask)
from .mapcheck import edge_family, n4, n8, notches

EVENT_COST = {0x0A: 3.0, 0x10: 2.0, 0x0C: 3.0, 0x0E: 3.0, 0x11: 1.0, 0x05: 3.0}   # stepping on an event tile (tour bot: quiet routes)
WALL_COST = {MOUNT: 1.0, WOODS: 1.0, DESERT: 0.6}


def notch_cells(tile, cells=None):
  """Terrain tiles with a NOTCH (checker R15): an other-family diagonal neighbour (in bounds) whose two side neighbours next
  to it are both the tile's own family, except the plain inner corner (four own sides, exactly one other diagonal).
  `tile(x, y)` gives normalized values; returns [(x, y, (dx, dy))] with the offending diagonal."""
  out = []
  inb = lambda x, y: 0 <= x < W and 0 <= y < H   # noqa: E731
  for y in range(H):
    for x in range(W):
      f = edge_family(tile(x, y))
      if f == "G":
        continue
      def other(dx, dy, x=x, y=y, f=f):
        return inb(x + dx, y + dy) and edge_family(tile(x + dx, y + dy)) != f
      sides = [d for d in ((1, 0), (-1, 0), (0, 1), (0, -1)) if other(*d)]
      diags = [(dx, dy) for dx in (1, -1) for dy in (1, -1) if other(dx, dy)]
      if not sides and len(diags) <= 1:
        continue
      for dx, dy in diags:
        if not other(dx, 0) and not other(0, dy):
          out.append((x, y, (dx, dy)))
          break
  return out


def close_shapes(S, allowed):
    """A wall mask the tile art can draw: repeatedly fill the diagonal cell of every notch and one free cell of every
    diagonal-only join (only cells in `allowed`), and drop cells in no 2x2 block or 1 wide between opposite sides."""
    S = set(S)
    inb = lambda p: 0 <= p[0] < W and 0 <= p[1] < H   # noqa: E731
    banned = set()
    for _ in range(40):
      add, drop = set(), set()
      for x, y in S:
        out = lambda dx, dy, x=x, y=y: inb((x + dx, y + dy)) and (x + dx, y + dy) not in S   # noqa: E731
        sides = [d for d in ((1, 0), (-1, 0), (0, 1), (0, -1)) if out(*d)]
        if any(sides[i][0] == -sides[j][0] and sides[i][1] == -sides[j][1] for i in range(len(sides)) for j in range(i)):
          drop.add((x, y))
          continue
        if not any(all((x + ox + i, y + oy + j) in S or not inb((x + ox + i, y + oy + j)) for i in (0, 1) for j in (0, 1))
                   for ox in (-1, 0) for oy in (-1, 0)):
          drop.add((x, y))
          continue
        diags = [(dx, dy) for dx in (1, -1) for dy in (1, -1) if out(dx, dy)]
        for dx, dy in diags:
          if (sides or len(diags) > 1) and not out(dx, 0) and not out(0, dy):
            if (x + dx, y + dy) in allowed:
              add.add((x + dx, y + dy))
            elif (x, y) in allowed:
              drop.add((x, y))                         # the notch's corner is not ours to fill: cut the cell instead
        for dx in (1, -1):
          for dy in (1, -1):
            if (x + dx, y + dy) in S and out(dx, 0) and out(0, dy):
              if (x + dx, y) in allowed:
                add.add((x + dx, y))
              elif (x, y + dy) in allowed:
                add.add((x, y + dy))
              elif (x, y) in allowed:
                drop.add((x, y))
      add = {p for p in add if p in allowed and p not in banned} - drop
      drop = {p for p in drop if p in allowed}
      banned |= drop                                   # a dropped cell is not filled again (no add/drop cycles)
      if not add and not drop:
        break
      S = (S | add) - drop
    return S


def largest_open(open_cell):
  """(size, x, y) of the largest axis-aligned square of open cells (`open_cell(x, y)`), (x, y) its lower-left corner."""
  best = (0, 0, 0)
  prev = [0] * (W + 1)
  for y in range(H):
    cur = [0] * (W + 1)
    for x in range(W):
      if open_cell(x, y):
        cur[x + 1] = 1 + min(prev[x + 1], cur[x], prev[x])
        if cur[x + 1] > best[0]:
          best = (cur[x + 1], x - cur[x + 1] + 1, y - cur[x + 1] + 1)
    prev = cur
  return best


class _FreeView:
  """`p in view` is plan.free(p)."""
  def __init__(self, plan):
    self.plan = plan

  def __contains__(self, p):
    return self.plan.free(p)


class ArtPlan(Plan):
  BASE = MOUNT
  POCKET_R = (1.6, 2.4)        # castle pocket radius (cells), in front of the gate
  TOWN_R = (1.1, 1.9)          # town pocket radius
  MEANDER = 1.8                # amplitude of the smooth cost noise corridors follow
  MEANDER_SCALE = 7
  LOOPS = 3                    # extra corridors that close loops between nearby hubs
  GLADES = 0                   # small widenings along corridors (none: thicken() would fill them again)
  REGION_TARGET = 10           # army spots one monster region may hold (checker R16: each continent's original's largest)
  OPEN_MAX = 3                 # largest open square allowed (checker R18: every original has 3)
  PATH_CLASS = GRASS
  CUT = frozenset({0x8B, 0x90, 0x8C, 0x8E})   # chests, signs, dwellings: tiles the tour never walks across (R13 model)
  SEAMS = 0.0                  # > 0: a wall component whose minority class holds this share keeps both, touching; walls may touch sand
  OPEN = (GRASS,)              # classes ranges grow over (Saharia: sand too)
  ROCK = (MOUNT, WOODS)        # classes of the 2x2 rocks plug_open() sets into open squares
  RIDGE_COST = 6.0             # extra cost of crossing a ridge cell (ridges stay long; passes are few)
  SPOT_PENALTY = 2.5
  THICKEN = True               # thicken(): fill the grass the corridor network does not need
  GRASS_TARGET = 0.30          # break_loops(): close corridor loops while grass is above this share of the land
  BRIDGE = 0.8                 # fix_shapes: extra cost of opening a wall cell between walls on opposite sides (JOIN_WALLS only)
  SHORE = False                # shore(): a grass ring on the coast before the network, which then hangs off it in dead
                               # ends (a corridor that meets the coast twice cuts a mass); join_walls("sea") seals what is unused
  JOIN_WALLS = False           # join_walls(): plug corridor bits between two wall pieces (Saharia: one mountain core); "sea": the sea counts as a piece
  DENSITY_TARGET = 1.15        # mean other spots within 6 steps spread_spots() aims at (checker R17: a limit per continent)

  def __init__(self, sites, rng, seed=0):
    super().__init__(sites, rng, seed)
    self.pin = {}
    self.meander = fbm(rng, self.MEANDER_SCALE, 3)
    self.islets = set()
    self.endpoints = set()
    self.ridge = set()                 # ridge cells (contour_ridges): corridors cross them only where they must
    spots = [p for p, v in sites.markers.items() if v in (0x8B, 0x91, 0x90)]
    self.near_spots = {}
    self.spot_list = sorted(p for p, v in sites.markers.items() if v in (0x8B, 0x91))
    for sx, sy in spots:
      for dx in range(-2, 3):
        for dy in range(-2, 3):
          self.near_spots.setdefault((sx + dx, sy + dy), []).append((sx, sy))

  # -- helpers
  def free(self, p):
    """A cell the generator may change: in bounds, not fixed, not pinned, not protected water, not a landing."""
    x, y = p
    return 0 <= x < W and 0 <= y < H and p not in self.fixed and p not in self.pin and p not in self.keepw and p not in self.s.landings

  def walkable(self, p):
    v = self.fixed.get(p)
    if v is not None:
      return self.is_walkable_fixed(v)
    return self.cls[p[1]][p[0]] in (GRASS, DESERT)

  def set_cls(self, p, c):
    if self.free(p):
      self.cls[p[1]][p[0]] = c

  def snapshot(self):
    return [row[:] for row in self.cls]

  def smooth_walls(self, passes=2):
    """Majority filter over the wall classes of free land cells (3x3): removes the slivers where biomes meet, which shape
    repair would otherwise turn into grass."""
    for _ in range(passes):
      new = {}
      for y in range(H):
        for x in range(W):
          c = self.cls[y][x]
          if c in (GRASS, WATER) or not self.free((x, y)):
            continue
          cnt = {}
          for b in range(y - 1, y + 2):
            for a in range(x - 1, x + 2):
              if 0 <= a < W and 0 <= b < H and self.cls[b][a] in (MOUNT, WOODS, DESERT):
                cnt[self.cls[b][a]] = cnt.get(self.cls[b][a], 0) + 1
          best = max(sorted(cnt), key=lambda k: cnt[k])
          if cnt[best] > cnt.get(c, 0):
            new[(x, y)] = best
      for (x, y), c in new.items():
        self.cls[y][x] = c

  def close_walls(self, cells):
    """close_shapes() per wall class over the free cells of `cells`: the painted walls become shapes the art can draw
    before corridors are carved (repair would otherwise turn every bad cell into grass)."""
    cls = self.cls
    walls = {p for p in cells if self.free(p) and cls[p[1]][p[0]] in (MOUNT, WOODS)}
    seen = set()
    for p0 in sorted(walls):                             # one class per range: no mountain-woods seams
      if p0 in seen:
        continue
      comp, stack = [], [p0]
      seen.add(p0)
      while stack:
        p = stack.pop()
        comp.append(p)
        for q in n8(*p):
          if q in walls and q not in seen:
            seen.add(q)
            stack.append(q)
      cnt = {}
      for x, y in comp:
        cnt[cls[y][x]] = cnt.get(cls[y][x], 0) + 1
      major = max(sorted(cnt), key=lambda k: cnt[k])
      if self.SEAMS and len(cnt) > 1 and min(cnt.values()) >= self.SEAMS * len(comp):
        continue                                         # both kinds stay, touching (the tile art draws each one's edge)
      for x, y in comp:
        cls[y][x] = major
    for c in (WATER, MOUNT, WOODS, DESERT):
      S = {p for p in cells if self.free(p) and cls[p[1]][p[0]] == c}
      if not S:
        continue
      mixed = (MOUNT, WOODS) if self.SEAMS and c in (MOUNT, WOODS) else ()
      T = close_shapes(S, {p for p in cells if self.free(p) and (cls[p[1]][p[0]] in (GRASS, c) or cls[p[1]][p[0]] in mixed)})
      for x, y in S - T:
        cls[y][x] = GRASS
      for x, y in T - S:
        cls[y][x] = c
      self.ridge -= S - T
      self.ridge |= T - S

  def cell_ridges(self, land, pick, group=3, amp=3.0, pass_share=0.05, avoid=()):
    """Ranges between neighbourhoods: the spots and sites are grouped (about `group` each, groups grown from far-apart
    seeds), every land cell takes the group of its nearest point (distance bent by noise, `amp` cells), and the borders
    between groups become 2-wide ranges (some gaps left as passes). Spots of different groups end up on different sides
    of a range (checker R17), each group a valley of its own. Returns the range cells (added to self.ridge)."""
    rng, cls = self.rng, self.cls
    pts = sorted(set(p for p, v in self.fixed.items() if v in (0x8B, 0x91, 0x90)) | set(self.hubs()))
    pts = [p for p in pts if p in land or p in self.fixed]
    if len(pts) < 2:
      return set()
    n = max(2, len(pts) // group)
    seeds = [rng.choice(pts)]
    while len(seeds) < n:
      seeds.append(max(pts, key=lambda p: (min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in seeds) * rng.uniform(0.8, 1.0), p)))
    gof = {p: min(range(n), key=lambda i: math.hypot(p[0] - seeds[i][0], p[1] - seeds[i][1])) for p in pts}
    bend = fbm(rng, 6, 2)
    lab = {}
    for c in land:
      x, y = c
      best = min(pts, key=lambda p: math.hypot(p[0] - x, p[1] - y))
      d0 = math.hypot(best[0] - x, best[1] - y) + amp * bend[y][x]
      near = [p for p in pts if math.hypot(p[0] - x, p[1] - y) <= d0 + amp]
      lab[c] = gof[min(near, key=lambda p: (math.hypot(p[0] - x, p[1] - y) + amp * (bend[(y + 7 * gof[p]) % H][(x + 13 * gof[p]) % W] - 0.5), p))]
    line = set()
    for (x, y), g in lab.items():
      for q in ((x + 1, y), (x, y + 1)):
        if q in lab and lab[q] != g:
          line.add((x, y))
    gap = fbm(rng, 5, 2)
    ok = {p for p in land if self.free(p) and p not in set(avoid)}
    ridge = {(x + i, y + j) for x, y in line for i in (0, 1) for j in (0, 1)}
    vals = sorted(gap[y][x] for x, y in ridge if 0 <= x < W and 0 <= y < H)
    thr = vals[int((1 - pass_share) * (len(vals) - 1))] if vals and pass_share > 0 else 2.0
    ridge = close_shapes({p for p in ridge if p in ok and gap[p[1]][p[0]] < thr}, ok)
    for x, y in ridge:
      cls[y][x] = pick(x, y)
    self.ridge |= ridge
    return ridge

  def range_worms(self, land, pick, max_open=1, length=(12, 40), gaps=(0, 0, 1, 1), drift=0.3, branch=0.05, avoid=(),
                  widths=(2,), budget=None):
    """Ranges like the original's: long, winding, 2-wide staircase lines. While some grass cell of `land` is more than
    `max_open` cells (Chebyshev) from any non-grass cell, a range starts at the most open cell with a random heading and
    grows both ways, its heading drifting, until its length is reached or its next 2x2 step would come within its end
    gap (0 joins the range to what it meets, closing a pocket; 1-2 leave a pass) of other scenery. Branches start off
    the side now and then. `pick(x, y)` gives a range's class at its start. Returns the range cells (added to self.ridge)."""
    rng, cls = self.rng, self.cls
    avoid = set(avoid)
    ok = {p for p in land if self.free(p) and p not in avoid}
    out = set()
    spots = {p for p, v in self.fixed.items() if v in (0x8B, 0x91, 0x90)}

    def solid(q):
      """Scenery a range keeps its gap from (spots are not: ranges run right past them)."""
      if not (0 <= q[0] < W and 0 <= q[1] < H) or q not in land and q not in spots:
        return True
      return (q in self.fixed and q not in spots) or (q not in self.fixed and cls[q[1]][q[0]] not in self.OPEN)

    def openness():
      dist, dq = {}, []
      for p in land:
        if solid(p):
          continue
        if any(solid(q) for q in n4(*p)):
          dist[p] = 1
          dq.append(p)
      i = 0
      while i < len(dq):
        p = dq[i]
        i += 1
        for q in n4(*p):
          if q in land and q not in dist and not solid(q):
            dist[q] = dist[p] + 1
            dq.append(q)
      return dist

    def grow(fx, fy, ang, n, c, own, w=2):
      gap = rng.choice(gaps)
      base = ang
      for _ in range(n):
        ang += drift * rng.uniform(-1, 1) + 0.15 * (base - ang)
        for turn in (0.0, 0.5, -0.5, 1.0, -1.0):         # steer around spots and site surroundings
          nx, ny = fx + math.cos(ang + turn), fy + math.sin(ang + turn)
          x, y = int(round(nx)), int(round(ny))
          stamp = [(x + i, y + j) for i in range(w) for j in range(w)]
          if all(p in ok for p in stamp) and not all(p in own for p in stamp):
            break
        else:
          return
        fx, fy, ang = nx, ny, ang + turn
        near = {(a + i, b + j) for a, b in stamp for i in range(-gap - 1, gap + 2) for j in range(-gap - 1, gap + 2)}
        hit = [q for q in near if q not in own and q not in stamp and solid(q)]
        touch = [q for q in hit if any(max(abs(q[0] - a), abs(q[1] - b)) <= 1 for a, b in stamp)]
        if (hit and gap > 0) or any(not (0 <= q[0] < W and 0 <= q[1] < H) or q in self.fixed
                                    or cls[q[1]][q[0]] != c for q in touch):
          return                        # a pass; a range joins only its own kind (grass along shores and seams)
        for p in stamp:
          if p in ok and cls[p[1]][p[0]] in self.OPEN:
            under[p] = cls[p[1]][p[0]]
            cls[p[1]][p[0]] = c
            own.add(p)
        if hit:                       # gap 0: joined what it met
          return
        if rng.random() < branch:
          todo.append((fx, fy, ang + rng.choice((-1, 1)) * rng.uniform(1.0, 1.6), rng.randint(4, length[0] + 4), c, w))

    tried = set()
    under = {}
    for _ in range(600):
      if budget is not None and len(out) >= budget:
        break
      dist = openness()
      cand = {p: d for p, d in dist.items() if d > max_open and p in ok and p not in tried}
      if not cand:
        break
      best = max(cand.values())
      sx, sy = rng.choice(sorted(p for p, d in cand.items() if d == best))
      c = pick(sx, sy)
      ang = rng.uniform(0, 2 * math.pi)
      L = rng.randint(*length)
      w = rng.choice(widths)
      own = set()
      todo = []
      for p in [(sx + i, sy + j) for i in range(w) for j in range(w)]:
        if p in ok and cls[p[1]][p[0]] in self.OPEN:
          under[p] = cls[p[1]][p[0]]
          cls[p[1]][p[0]] = c
          own.add(p)
      grow(sx, sy, ang, L // 2, c, own, w)
      grow(sx, sy, ang + math.pi, L - L // 2, c, own, w)
      while todo:
        bx, by, ba, bn, bc, bw = todo.pop()
        grow(bx, by, ba, bn, bc, own, bw)
      if len(own) <= 6:                 # no room to grow: no lone rock here
        for x, y in own:
          cls[y][x] = under.get((x, y), GRASS)
        tried.add((sx, sy))
        continue
      out |= own
    for c in sorted({cls[y][x] for x, y in out}):      # shapes the tile art can draw, per class
      S = {p for p in out if cls[p[1]][p[0]] == c}
      T = close_shapes(S, {p for p in ok if cls[p[1]][p[0]] in (GRASS, c)})
      for x, y in S - T:
        cls[y][x] = GRASS
      for x, y in T - S:
        cls[y][x] = c
      out = (out - S) | T
    self.ridge |= out
    return out

  # -- generic land and walls (a theme sets self.style: coast, bays, weights, basin, scale, lakes)
  def water_zones(self):
    """Dock bays (3 wide, up to 8 long, away from the town), cut short before the first protected cell."""
    s = self.s
    protected = set(self.fixed) | set(s.landings)
    zone = {(x, y) for x, y in dilate([s.arrival], 1)} - protected
    for (tx, ty), (dx, dy) in zip(s.towns, s.docks):
      ux, uy = dx - tx, dy - ty
      dirs = [(ux, uy)] if not (ux and uy) else [(ux, 0), (0, uy)]
      best = None
      for ux, uy in dirs:
        vx, vy = (0, 1) if ux else (1, 0)
        for shift in (0, 1, -1):
          rows = []
          for t in range(8):
            row = [(dx + t * ux + (p + shift) * vx, dy + t * uy + (p + shift) * vy) for p in (-1, 0, 1)]
            if t and any(c in protected or not (1 <= c[0] <= 62 and 1 <= c[1] <= 62) for c in row):
              break
            rows.append(row)
          if best is None or len(rows) > len(best):
            best = rows
      zone |= {c for row in best for c in row if c not in protected and 0 <= c[0] < W and 0 <= c[1] < H}
      zone.add((dx, dy))
    self.keepw = zone

  def land_extra(self, land):
    """Theme hook: cells to add to or take from the raw land before the dock inlets."""
    return land

  def land(self):
    """Super-ellipse continent + noise, sea bites from the coast; every dock bay gets a channel to the open sea
    (inlets() raises Fail otherwise: checker R14)."""
    c, rng = self.style.coast, self.rng
    n = fbm(rng, c["scale"], c["octaves"])
    land = island_mask(n, c["power"], c["thresh"], c["weight"], c["rx"], c["ry"], c["cx"], c["cy"])
    for _ in range(self.style.bays):
      side = rng.randrange(4)
      along = rng.uniform(14, 55)
      bx, by = {0: (along, 0), 1: (along, 63), 2: (0, along), 3: (63, along)}[side]
      rx, ry = rng.uniform(3, 10), rng.uniform(3, 10)
      land -= {(x, y) for x, y in land if math.hypot((x - bx) / rx, (y - by) / ry) <= 1.0}
    land = self.inlets(self.land_extra(land))
    try:
      self.shape_land(land, base=MOUNT, smooth=c["smooth"])
    except Fail:                                         # a dock's sea route splits the land: the boat joins the pieces (R09)
      self.shape_land(land, base=MOUNT, smooth=c["smooth"], single=False)

  def paint(self):
    """Ranges like the originals': a desert basin where a large noise is highest (style.basin of the land); long water
    ranges (lakes, sea arms: style.lakes of the land); ranges on the borders between neighbourhoods of spots
    (cell_ridges); winding ranges in what is still open (range_worms); each range one class from the biome noise
    (style.weights); then shapes the tile art can draw (close_walls)."""
    st, rng, cls = self.style, self.rng, self.cls
    land = {(x, y) for y in range(H) for x in range(W) if cls[y][x] != WATER and (x, y) not in self.fixed}
    bio = {b: fbm(rng, st.scale, 2) for b in st.weights}
    basin = fbm(rng, 14, 2)
    if getattr(st, "basin_far", False):                  # sand where the spots are not (Saharia's sand belt)
      pts = list(self.fixed) + list(self.s.landings)
      kth, noise = getattr(st, "basin_k", 1) - 1, getattr(st, "basin_noise", 4.0)   # k-th nearest: lone coast sites
      far = {(x, y): sorted(max(abs(x - a), abs(y - b)) for a, b in pts)[kth] for x, y in land}   # stay in the sand
      outer, scale = getattr(st, "basin_outer", 0.0), getattr(st, "basin_outer_scale", 10)   # extra noise far from the sites only:
      shape = fbm(rng, scale, 2) if outer else None                                      # the belt's shape varies, the core stays
      basin = [[far.get((x, y), 0) + noise * basin[y][x]
                + (outer * shape[y][x] * min(1.0, max(0.0, (far.get((x, y), 0) - 4) / 3)) if outer else 0.0)
                for x in range(W)] for y in range(H)]
    vals = sorted(basin[y][x] for x, y in land)
    bthr = vals[int((1 - st.basin) * (len(vals) - 1))] if vals and st.basin > 0 else 2.0
    near = dilate(set(self.fixed) | set(self.s.landings), 2)
    for x, y in land:
      cls[y][x] = DESERT if basin[y][x] >= bthr and (x, y) not in near else GRASS
    avoid = dilate(set(self.hubs()) | set(getattr(self, "clear", ())), 1)
    if not self.SEAMS:
      avoid |= dilate({p for p in land if cls[p[1]][p[0]] == DESERT}, 1)   # grass between ranges and sand (no seams to repair)
    if st.lakes > 0:
      self.range_worms(land, lambda x, y: WATER, max_open=2, length=(14, 34), gaps=(1, 2, 0), widths=(3, 3, 4),
                       budget=int(st.lakes * len(land)),
                       avoid=avoid | dilate({p for p, v in self.fixed.items() if v in (0x8B, 0x91, 0x90)}, 1))
      self.ridge.clear()
    pick = lambda x, y: max(st.weights, key=lambda b: bio[b][y][x] * st.weights[b] * self.bias(x, y, b))   # noqa: E731
    if getattr(st, "mass", False):                       # a solid core the corridors carve into a maze (Saharia)
      for x, y in land:
        if (x, y) not in avoid and cls[y][x] == GRASS and self.free((x, y)):
          cls[y][x] = pick(x, y)
    else:
      self.cell_ridges(land, pick, group=getattr(st, "group", 3), avoid=avoid)
      self.range_worms(land, pick, avoid=avoid)
    self.smooth_walls(1)
    self.close_walls(land - dilate(set(self.pin), 4))

  # -- the open sea (checker R14)
  def inlets(self, land):
    """Every dock bay reaches the open sea: the core's channel (3 wide, 2 cells from every site) where there is room, else
    the original map's own sea route from that dock to the map edge (the shortest one through the original's water,
    widened to the original water around it), which the originals prove fits between the sites. Returns the land without
    the channels; the channels join the protected water."""
    docks = self.s.docks
    sites = set(self.fixed) - set(docks)
    land = set(land) | (dilate(sites, 2) & {(x, y) for x in range(2, 62) for y in range(2, 62)})   # as shape_land will
    land -= self.keepw
    land -= {p for p, v in self.extra.items() if edge_family(v & 0x7F) == "W"}   # verbatim water stays water
    try:
      for dock in docks:
        self.s.docks = [dock]
        if dock in self.sea_cells(land):
          continue
        try:
          land = self.carve_inlets(land)
        except Fail:
          pass
        if dock not in self.sea_cells(land):
          route = self.original_route(dock)
          cut = (dilate(route, 1) & self.original_water()) - set(self.fixed) - set(self.s.landings)
          cut |= set(route) - set(self.fixed)
          self.keepw |= cut
          land = set(land) - cut
    finally:
      self.s.docks = docks
    sea = self.sea_cells(land)
    for dock in docks:                                   # protect each dock's route to the map edge (smoothing cannot close it)
      if dock not in sea:
        raise Fail(f"dock {dock} is not on the open sea")
      prev, queue, end = {dock: None}, [dock], None
      while queue and end is None:
        nxt = []
        for p in queue:
          if p[0] in (0, W - 1) or p[1] in (0, H - 1):
            end = p
            break
          for q in n4(*p):
            if q in sea and q not in prev:
              prev[q] = p
              nxt.append(q)
        queue = nxt
      route, p = [], end
      while p is not None:
        route.append(p)
        p = prev[p]
      self.keepw |= {q for q in dilate(route, 1) if q in sea and q not in self.fixed and q not in self.s.landings}
    return land

  def protect_sea(self):
    """After paint(): a water route from every dock to the arrival tile (through the class grid's water) and the cells next
    to it that are water become protected, so no later repair can cut a town's boat off the open sea (R14)."""
    water = lambda p: 0 <= p[0] < W and 0 <= p[1] < H and self.cls[p[1]][p[0]] == WATER   # noqa: E731
    start = self.s.arrival
    prev, queue = {start: None}, [start]
    while queue:
      nxt = []
      for p in queue:
        for q in n4(*p):
          if q not in prev and water(q):
            prev[q] = p
            nxt.append(q)
      queue = nxt
    for d in self.s.docks:
      if d not in prev:
        raise Fail(f"dock {d} is not on the arrival tile's sea")
      route, p = [], d
      while p is not None:
        route.append(p)
        p = prev[p]
      self.keepw |= {q for q in dilate(route, 1) if water(q) and q not in self.fixed}

  def original_water(self):
    orig = self.s.original
    return {(x, y) for y in range(H) for x in range(W) if 0x14 <= (orig[y * W + x] & 0x7F) <= 0x20}

  def original_route(self, dock):
    """Shortest 4-connected path through the original map's water from `dock` to a map-edge cell."""
    water = self.original_water()
    prev, queue = {dock: None}, [dock]
    while queue:
      nxt = []
      for p in queue:
        if p[0] in (0, W - 1) or p[1] in (0, H - 1):
          out = []
          while p is not None:
            out.append(p)
            p = prev[p]
          return out
        for q in n4(*p):
          if q in water and q not in prev:
            prev[q] = p
            nxt.append(q)
      queue = nxt
    raise Fail("the original has no sea route from a dock")

  # -- sites
  def clearings(self):
    """Only what must be grass: castle approaches and Town Gate landings (pockets are carved later). Returns all sites."""
    s = self.s
    sites = set(s.fixed) - set(s.docks)
    self.clear = ({(gx, gy - 1) for gx, gy in s.castles} | set(s.landings)) - self.keepw - set(self.extra)
    return sites

  def stamp_sites(self):
    super().stamp_sites()
    for (x, y), c in self.pin.items():
      if (x, y) not in self.keepw:
        self.cls[y][x] = c

  def blob(self, cx, cy, r):
    """Cells of a noisy disc of radius r around (cx, cy)."""
    out = set()
    R = int(math.ceil(r + 1))
    for dy in range(-R, R + 1):
      for dx in range(-R, R + 1):
        x, y = int(round(cx)) + dx, int(round(cy)) + dy
        if 0 <= x < W and 0 <= y < H and math.hypot(x - cx, y - cy) <= r + 0.5 * (self.jitter[y][x] - 0.5):
          out.add((x, y))
    return out

  def pockets(self):
    """Grass pockets: a noisy disc in front of every castle gate, one around every town (walls stay right up to the castle
    body, so the castle sits tucked into its range)."""
    s, rng = self.s, self.rng
    land = self.landset
    for gx, gy in s.castles:
      if (gx, gy) in self.extra:
        continue
      cx, cy = gx + rng.uniform(-0.8, 0.8), gy - 1 - rng.uniform(1.0, 1.8)
      for p in self.blob(cx, cy, rng.uniform(*self.POCKET_R)):
        if p in land and p[1] < gy:
          self.set_cls(p, self.PATH_CLASS)
    for tx, ty in s.towns:
      if (tx, ty) in self.extra:
        continue
      for p in self.blob(tx + rng.uniform(-0.5, 0.5), ty + rng.uniform(-0.5, 0.5), rng.uniform(*self.TOWN_R)):
        if p in land:
          self.set_cls(p, self.PATH_CLASS)

  # -- corridors
  def spot_penalty(self, p):
    """Extra cost of a corridor cell next to (Chebyshev <= 2) a spot that is not this path's own endpoint: corridors keep
    their distance from other spots, so neighbouring spots hang on different branches (checker R17)."""
    near = self.near_spots.get(p)
    if not near:
      return 0.0
    return self.SPOT_PENALTY * sum(1 for q in near if q not in self.endpoints)

  def step_cost(self, x, y, walk=0.5):
    p = (x, y)
    v = self.fixed.get(p)
    if v is not None:
      if v == 0x8B or (self.cutmode and v in self.CUT):
        return None                                      # chests are dead ends, never on a corridor (R13)
      if not self.is_walkable_fixed(v):
        return None
      return 0.15 + EVENT_COST.get(v & 0x7F, 0.0) + self.spot_penalty(p)
    c = self.cls[y][x]
    if p in self.pin and c not in (GRASS, DESERT):
      return None
    if c == GRASS:
      return 0.15 + 0.3 * self.spot_penalty(p)
    if c == WATER:
      if p in self.keepw or self.cutmode is None:
        return None
      return 7.0 + self.meander[y][x] * self.MEANDER     # a lake cell may be filled (rarely)
    ridge = self.RIDGE_COST if p in self.ridge else 0.0
    return WALL_COST.get(c, 1.0) + ridge + self.meander[y][x] * self.MEANDER + 0.3 * self.jitter[y][x] + self.spot_penalty(p)

  def carve(self, cells, desert_too=False):
    """Walls (and lake cells) of a path become PATH_CLASS; fixed, pinned and protected cells stay."""
    for x, y in cells:
      if self.free((x, y)) and self.cls[y][x] in (MOUNT, WOODS, WATER) + ((DESERT,) if desert_too else ()):
        self.cls[y][x] = self.PATH_CLASS

  def hubs(self):
    """Cells the corridor network joins: castle approaches, towns, Town Gate landings, signs, army spots, dwellings."""
    s = self.s
    out = [(gx, gy - 1) for gx, gy in s.castles] + list(s.towns) + list(s.landings)
    out += sorted(p for p, v in s.markers.items() if v in (0x8C, 0x8E))
    seen, res = set(), []
    for p in out:
      if p not in seen:
        seen.add(p)
        res.append(p)
    return res

  def network(self):
    """Prim over the hubs: each next hub (nearest to the network) joined by its cheapest path; then LOOPS extra corridors
    between hubs that are close as the crow flies but far apart on the network. A hub no path reaches is left to join()."""
    hubs = self.hubs()
    net = {hubs[0]}
    todo = hubs[1:]
    while todo:
      nxt = min(todo, key=lambda a: (min(abs(a[0] - b[0]) + abs(a[1] - b[1]) for b in net), a))
      todo.remove(nxt)
      if nxt in net:
        continue
      self.endpoints = {nxt}
      path = self.path({nxt}, net)
      if path is None:
        net.add(nxt)
        continue
      net |= set(path)
      self.carve(path)
    self.endpoints = set()
    for _ in range(self.LOOPS):
      a = self.rng.choice(hubs)
      near = [b for b in hubs if 5 <= abs(a[0] - b[0]) + abs(a[1] - b[1]) <= 14]
      if not near:
        continue
      b = self.rng.choice(near)
      path = self.path({a}, {b})
      if path:
        self.carve(path)
    self.leaves()

  def leaves(self):
    """Army spots and signs, in random order, each on its own branch to the walkable network (spot penalty on)."""
    leaves = sorted(p for p, v in self.s.markers.items() if v in (0x90, 0x91))
    self.rng.shuffle(leaves)
    self.attach(leaves)

  def attach(self, spots):
    for c in spots:
      if any(0 <= q[0] < W and 0 <= q[1] < H and self.walkable(q) and self.fixed.get(q) not in self.CUT for q in n4(*c)):
        continue
      targets = {(x, y) for y in range(H) for x in range(W) if self.walkable((x, y)) and self.fixed.get((x, y)) not in self.CUT
                 and (x, y) not in self.near_spots.get(c, ())}
      self.endpoints = {c}
      path = self.path({c}, targets)
      self.endpoints = set()
      if path:
        self.carve(path[1:])

  def spurs(self):
    """A dead-end spur from every chest to the walkable network (chests stay off the corridors: R13)."""
    chests = sorted(p for p, v in self.fixed.items() if v == 0x8B)
    self.rng.shuffle(chests)
    self.attach(chests)

  def glades(self):
    """GLADES small plus-shaped widenings at random corridor cells (valleys, not fields: plug_open() keeps them small)."""
    corridor = sorted(p for p in ((x, y) for y in range(H) for x in range(W)) if self.cls[p[1]][p[0]] == GRASS and p not in self.fixed)
    for _ in range(self.GLADES if corridor else 0):
      x, y = self.rng.choice(corridor)
      for q in ((x, y), (x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
        if q in self.landset:
          self.set_cls(q, self.PATH_CLASS) if self.cls[q[1]][q[0]] != WATER else None

  def coast_access(self):
    """Every walk piece that needs reaching but neither touches the sea nor joins the main network gets a corridor to the
    coast (a boat can land there; R09's model): islands and walled-off pockets of island themes."""
    sea = self.open_sea()
    for comp in [c for c in self.walk_components() if self.needs_reach(c)]:
      if any(q in sea for p in comp for q in n4(*p)):
        continue
      coast = {p for p in self.landset if any(q in sea for q in n4(*p)) and p not in self.fixed}
      path = self.path(comp, coast)
      if path:
        self.carve(path)

  # -- repair
  def bad_cells(self):
    """The core's shape problems plus notches (R15). For a notch: the diagonal cell if it is free terrain of another
    family (merged into the tile's family by heal()), else the notched tile itself (becomes grass)."""
    bad = list(super().bad_cells())
    t = self.tile_grid()
    tile = lambda x, y: t[y * W + x]   # noqa: E731
    have = set(bad)
    self.merge = {}
    for x, y, (dx, dy) in notch_cells(tile):
      if self.original_notch(x, y, tile):
        continue
      d = (x + dx, y + dy)
      own = self.cls[y][x]
      if (x, y) in have or d in have:
        continue
      if self.free(d) and own in TERRAIN and (self.cls[d[1]][d[0]] in TERRAIN or (x, y) not in self.free_set()):
        self.merge[d] = own                              # the diagonal joins the tile's family (a fixed, pinned or bay tile keeps its own)
        bad.append(d)
        have.add(d)
      elif self.free((x, y)) and own in TERRAIN:
        bad.append((x, y))
        have.add((x, y))
      elif any(self.free(q) for q in ((x + dx, y), (x, y + dy))):
        q = next(q for q in ((x + dx, y), (x, y + dy)) if self.free(q))   # open the corner next to the diagonal
        self.merge[q] = GRASS
        bad.append(q)
        have.add(q)
      elif (x, y) in self.pin or (x, y) in self.keepw:
        bad.append((x, y))
        have.add((x, y))
      else:
        raise Fail(f"notch on fixed or protected cells at {(x, y)}")
    return sorted(bad, key=lambda p: (p[1], p[0]))

  def original_notch(self, x, y, tile):
    """True for a notch the original map has, in a 3x3 that is fixed or pinned and keeps the original's families (the
    checker excuses it: Continentia (4,5) next to the verbatim King's valley)."""
    orig = self.s.original
    for b in range(y - 1, y + 2):
      for a in range(x - 1, x + 2):
        if not (0 <= a < W and 0 <= b < H):
          continue
        if (a, b) not in self.fixed and (a, b) not in self.pin:
          return False
        if edge_family(tile(a, b)) != edge_family(orig[b * W + a] & 0x7F):
          return False
    return True

  def free_set(self):
    return _FreeView(self)

  def heal(self, x, y, rnd):
    return getattr(self, "merge", {}).get((x, y), GRASS)

  def grow_pinned(self, cells):
    """Repair a pinned cell by growing its class over the free cells around it (those become pinned too)."""
    for x, y in cells:
      c = self.cls[y][x]
      room = [q for q in n8(x, y) if self.free(q)] if c != GRASS else []
      if not room:
        raise Fail(f"pinned or bay cell cannot be repaired at {(x, y)}")
      for a, b in room:
        self.cls[b][a] = c
        if (x, y) in self.pin:
          self.pin[(a, b)] = c
      self.grown = getattr(self, "grown", 0) + len(room)
    if self.grown > 120:
      raise Fail("pinned ring or bays grow too much")

  # -- local shape model on classes (family letter == class letter; fixed tiles by their value)
  def fam(self, x, y):
    if not (0 <= x < W and 0 <= y < H):
      return "G"
    v = self.fixed.get((x, y))
    return edge_family(v & 0x7F) if v is not None else self.cls[y][x]

  def bad_at(self, x, y):
    """True when the terrain cell (x, y) has a shape the tile art cannot draw: no art (opposite or three+ other sides), in no
    2x2 block of its family, a diagonal-only join (any family), or a notch (R15) the original does not have."""
    f = self.fam(x, y)
    if f == "G":
      return False
    fam = self.fam
    inb = lambda a, b: 0 <= a < W and 0 <= b < H   # noqa: E731
    oth = lambda dx, dy: inb(x + dx, y + dy) and fam(x + dx, y + dy) != f   # noqa: E731
    sides = [d for d in ((0, 1), (1, 0), (0, -1), (-1, 0)) if oth(*d)]
    if len(sides) >= 3 or (len(sides) == 2 and sides[0][0] == -sides[1][0] and sides[0][1] == -sides[1][1]):
      return True
    if not any(all(fam(x + ox + i, y + oy + j) == f or not inb(x + ox + i, y + oy + j) for i in (0, 1) for j in (0, 1))
               for ox in (-1, 0) for oy in (-1, 0)):
      return True
    for dx in (1, -1):
      for dy in (1, -1):
        if inb(x + dx, y + dy) and fam(x + dx, y + dy) == f and oth(dx, 0) and oth(0, dy):
          return True                                    # diagonal-only join
    diags = [(dx, dy) for dx in (1, -1) for dy in (1, -1) if oth(dx, dy)]
    if sides or len(diags) > 1:
      for dx, dy in diags:
        if not oth(dx, 0) and not oth(0, dy):
          return not self.original_notch(x, y, lambda a, b: self.tile_of(a, b))
    return False

  def tile_of(self, a, b):
    v = self.fixed.get((a, b))
    from .gencommon import SOLID
    return v & 0x7F if v is not None else SOLID[self.cls[b][a]]

  def bad_near(self, x, y, r=2):
    return sum(1 for b in range(y - r, y + r + 1) for a in range(x - r, x + r + 1) if 0 <= a < W and 0 <= b < H and self.bad_at(a, b))

  def all_bad(self):
    return [(x, y) for y in range(H) for x in range(W) if self.bad_at(x, y)]

  def safe_fill(self, p):
    """True when the grass cell p may become terrain without cutting a path: it holds no required clearing and its walkable
    4-neighbours stay connected through walkable cells of the 5x5 around p."""
    if p in self.clear:
      return False
    x, y = p
    walk = lambda q: 0 <= q[0] < W and 0 <= q[1] < H and self.walkable(q) and self.fixed.get(q) not in self.CUT   # noqa: E731
    if any(self.fixed.get(q) not in (None, 0x8B) and 0 <= q[0] < W and 0 <= q[1] < H and self.walkable(q) for q in n4(x, y)):
      return False                                       # the way onto a site stays open
    nb = [q for q in n4(x, y) if walk(q)]
    if len(nb) <= 1:
      return False
    win = {(a, b) for a in range(x - 2, x + 3) for b in range(y - 2, y + 3) if (a, b) != p and walk((a, b))}
    seen, stack = {nb[0]}, [nb[0]]
    while stack:
      for q in n4(*stack.pop()):
        if q in win and q not in seen:
          seen.add(q)
          stack.append(q)
    return all(q in seen for q in nb)

  def thicken(self, rounds=8):
    """Fill the grass the network does not need, in 2x2 blocks (each has art alone or grown onto a wall) then single cells:
    a block of free grass cells (no site, clearing or required neighbour) becomes the one wall class around it (none
    around: a ROCK class), where the walkable cells next to it stay connected through the window around it and the 7x7
    around it gets no new shape problem. Walls end thick and corridors narrow, like the originals (about 16% grass on
    Continentia). Returns the number of cells filled."""
    if not self.THICKEN:
      return 0
    cut = self.CUT
    self.CUT = frozenset(cut | {0x91, 0x8A, 0x85})       # army spots, towns, gates too: the tour bot walks across none
    try:
      return self.thicken_cells(rounds)
    finally:
      self.CUT = cut

  def thicken_cells(self, rounds):
    total = 0
    walk = lambda q: 0 <= q[0] < W and 0 <= q[1] < H and self.walkable(q) and self.fixed.get(q) not in self.CUT   # noqa: E731
    for _ in range(rounds):
      n = 0
      corners = [(x, y) for y in range(H - 1) for x in range(W - 1)]
      self.rng.shuffle(corners)
      for size in (2, 1):
        for x0, y0 in corners:
          block = [(x0 + i, y0 + j) for i in range(size) for j in range(size)]
          if not all(self.cls[b][a] == GRASS and self.free((a, b)) and (a, b) not in self.clear for a, b in block):
            continue
          bset = set(block)
          ring = {q for c in block for q in n8(*c)} - bset
          fams = {self.fam(*q) for q in ring if q not in self.fixed}
          walls = fams & set(self.ROCK)
          if (len(walls) > 1 and not self.SEAMS) or fams - walls - self.beside() or (size == 1 and not walls):
            continue
          side = {q for c in block for q in n4(*c)} - bset
          nb, cut = [q for q in side if walk(q)], False
          for q in side:                                 # a chest, sign or dwelling keeps a walkable side
            if self.fixed.get(q) in self.CUT:
              rest = [r for r in n4(*q) if r not in bset and walk(r)]
              if not rest:
                cut = True
                break
              nb.append(rest[0])
          if cut:
            continue
          if len(nb) > 1:
            win = {(a, b) for a in range(x0 - 3, x0 + size + 3) for b in range(y0 - 3, y0 + size + 3)
                   if (a, b) not in bset and walk((a, b))}
            seen, stack = {nb[0]}, [nb[0]]
            while stack:
              for q in n4(*stack.pop()):
                if q in win and q not in seen:
                  seen.add(q)
                  stack.append(q)
            if not all(q in seen for q in nb):
              continue
          if walls:
            ws = [self.fam(*q) for q in ring if q not in self.fixed and self.fam(*q) in walls]
            c = max(sorted(walls), key=ws.count)
          else:
            c = self.rng.choice(self.ROCK)
          base = self.bad_near(x0, y0, 3 + size)
          for a, b in block:
            self.cls[b][a] = c
          if self.bad_near(x0, y0, 3 + size) > base:
            for a, b in block:
              self.cls[b][a] = GRASS
            continue
          n += len(block)
      total += n
      if not n:
        break
    return total + self.break_loops()

  def break_loops(self):
    """While grass is above GRASS_TARGET of the land: fill single corridor cells (random order, same class rule as
    thicken) where every site, sign and spot stays in one walk network and every chest keeps a walkable side
    (required_groups does not grow): loops close, like the originals' tree-like paths. Returns the cells filled."""
    if not self.GRASS_TARGET:
      return 0
    land = [p for p in self.landset if p not in self.fixed]
    grass = sum(1 for x, y in land if self.cls[y][x] == GRASS)
    goal = self.GRASS_TARGET * len(land)
    if grass <= goal:
      return 0
    req = {p for p, v in self.fixed.items() if v in (0x8B, 0x91, 0x90)} | set(self.hubs())
    base = self.required_groups(req)
    pieces = self.reach_pieces() if self.JOIN_WALLS else 0
    cells = sorted(p for p in land if self.cls[p[1]][p[0]] == GRASS and self.free(p) and p not in self.clear)
    self.rng.shuffle(cells)
    n = 0
    for x, y in cells:
      if grass <= goal:
        break
      for plug in ([(x, y)], [(x, y), (x + 1, y)], [(x, y), (x, y + 1)]):   # a 1-wide corridor takes a plug 2 long
        if not all(self.cls[b][a] == GRASS and self.free((a, b)) and (a, b) not in self.clear for a, b in plug):
          continue
        if any(self.fixed.get(q) not in (None, 0x8B, 0x90, 0x91, 0x8C, 0x8E) for c in plug for q in n4(*c)):
          continue                                       # next to a castle or town: its way in stays as it is
        fams = {self.fam(*q) for c in plug for q in n8(*c) if q not in self.fixed and q not in plug}
        walls = fams & set(self.ROCK)
        if not walls or (len(walls) > 1 and not self.SEAMS) or fams - walls - self.beside():
          continue
        ws = [self.fam(*q) for c in plug for q in n8(*c) if q not in self.fixed and q not in plug]
        before = self.bad_near(x, y, 4)
        for a, b in plug:
          self.cls[b][a] = max(sorted(walls), key=ws.count)
        if (self.bad_near(x, y, 4) > before or self.required_groups(req) > base
            or (self.JOIN_WALLS and self.reach_pieces() > pieces)):
          for a, b in plug:
            self.cls[b][a] = GRASS
          continue
        grass -= len(plug)
        n += len(plug)
        break
    return n

  def bridge(self, p):
    """JOIN_WALLS themes: a wall cell with wall on two opposite sides (opening it may cut a mass in two)."""
    if not self.JOIN_WALLS:
      return False
    x, y = p
    wall = lambda a, b: 0 <= a < W and 0 <= b < H and self.cls[b][a] in (MOUNT, WOODS)   # noqa: E731
    return (wall(x - 1, y) and wall(x + 1, y)) or (wall(x, y - 1) and wall(x, y + 1))

  def shore(self):
    """Wall cells next to water (8-neighbours) become grass: the corridor network starts from the coast."""
    cells = [(x, y) for x, y in sorted(self.landset) if self.free((x, y)) and self.cls[y][x] in (MOUNT, WOODS)
             and any(0 <= a < W and 0 <= b < H and self.cls[b][a] == WATER for a, b in n8(x, y))]
    for x, y in cells:
      self.cls[y][x] = GRASS
    return len(cells)

  def join_walls(self):
    """JOIN_WALLS: fill 1- or 2-cell grass plugs that touch two different wall pieces (4-connected wall cells), where
    required_groups does not grow and no shape problem appears: corridors that cross a mass become dead ends and the
    mass stays one piece, like the originals' ranges (Saharia's core is one piece of about 800 tiles). Returns the
    cells filled."""
    if not self.JOIN_WALLS:
      return 0
    rock = set(self.ROCK)
    req = {p for p, v in self.fixed.items() if v in (0x8B, 0x91, 0x90)} | set(self.hubs())
    base, pieces = self.required_groups(req), self.reach_pieces()
    sea = self.JOIN_WALLS == "sea"                       # the water counts as a piece too: corridor mouths on the coast close

    def labels():
      cells = {(x, y) for y in range(H) for x in range(W) if self.cls[y][x] in rock}
      lab = {}
      for i, comp in enumerate(components(cells)):
        for q in comp:
          lab[q] = i
      if sea:
        for q in self.landset ^ {(x, y) for y in range(H) for x in range(W)}:
          if self.cls[q[1]][q[0]] == WATER and q not in self.fixed:
            lab[q] = -1
      return lab

    lab, n = labels(), 0
    for _ in range(6):                                   # repeat: a dead end peels one cell per pass
      got = self.join_walls_pass(lab, labels, req, base, pieces, rock)
      if not got:
        break
      n += got
      lab = labels()
    return n

  def join_walls_pass(self, lab, labels, req, base, pieces, rock):
    n = 0
    cells = sorted(p for p in self.landset if p not in self.fixed and self.cls[p[1]][p[0]] == GRASS and self.free(p) and p not in self.clear)
    self.rng.shuffle(cells)
    for x, y in cells:
      for plug in ([(x, y)], [(x, y), (x + 1, y)], [(x, y), (x, y + 1)]):
        if not all(self.cls[b][a] == GRASS and self.free((a, b)) and (a, b) not in self.clear and (a, b) not in self.fixed for a, b in plug):
          continue
        touch = {lab[q] for c in plug for q in n4(*c) if q in lab and q not in plug}
        if len(touch) < 2:
          continue
        if any(self.fixed.get(q) not in (None, 0x8B, 0x90, 0x91, 0x8C, 0x8E) for c in plug for q in n4(*c)):
          continue
        fams = {self.fam(*q) for c in plug for q in n8(*c) if q not in self.fixed and q not in plug}
        walls = fams & rock
        if not walls or (len(walls) > 1 and not self.SEAMS) or fams - walls - self.beside():
          continue
        ws = [self.fam(*q) for c in plug for q in n8(*c) if q not in self.fixed and q not in plug]
        before = self.bad_near(x, y, 4)
        for a, b in plug:
          self.cls[b][a] = max(sorted(walls), key=ws.count)
        if self.bad_near(x, y, 4) > before or self.required_groups(req) > base or self.reach_pieces() > pieces:
          for a, b in plug:
            self.cls[b][a] = GRASS
          continue
        n += len(plug)
        lab = labels()
        break
    return n

  def reach_pieces(self):
    """The walk pieces join() would connect (needs_reach): a plug that cuts off an empty corridor stub raises this, and
    join() would then carve a new corridor through the walls to it."""
    return sum(1 for c in self.walk_components() if self.needs_reach(c))

  def beside(self):
    """Classes a filled cell may touch besides its wall class: grass and water; sand too where wall classes mix (SEAMS)."""
    return {GRASS, WATER, DESERT} if self.SEAMS else {GRASS, WATER}

  def options(self, p):
    """Classes a free cell may take in repair: grass and its neighbours' terrain classes (never water for a land cell next
    to a site, never desert next to water)."""
    x, y = p
    opts = {GRASS}
    for q in n8(x, y):
      f = self.fam(*q)
      if f in (MOUNT, WOODS, DESERT, WATER):
        opts.add(f)
    if self.cls[y][x] != WATER and not any(q in self.keepw for q in n8(x, y)):
      opts.discard(WATER)
    return sorted(opts - {self.cls[y][x]})

  def fix_shapes(self):
    """Local search: for every bad cell, the change (the cell itself if free, else a free cell of its 3x3) to grass or a
    neighbouring class that leaves the fewest bad cells in the 5x5 around it; a bad pinned cell may grow its class over a
    free neighbour (which becomes pinned). Raises Fail when a bad cell has no improving change."""
    for rnd in range(120):
      self.beach()
      bad = self.all_bad()
      if not bad:
        return
      progress = False
      for x, y in bad:
        if not self.bad_at(x, y):
          continue
        cands = [(x, y)] if self.free((x, y)) else []
        cands += [q for q in n8(x, y) if self.free(q) and (self.cls[q[1]][q[0]] != GRASS or self.safe_fill(q))]
        base = self.bad_near(x, y, 3)
        best = None
        pairs0 = None
        for q in cands:
          old = self.cls[q[1]][q[0]]
          for c in self.options(q):
            self.cls[q[1]][q[0]] = c
            score = (self.bad_near(x, y, 3) + (0.3 if c != GRASS and old == GRASS else 0) + (0.45 if c == GRASS and old != GRASS else 0)
                     + (0.2 if q != (x, y) else 0) + (self.BRIDGE if c == GRASS and old != GRASS and self.bridge(q) else 0))
            if c in (GRASS, DESERT) and old not in (GRASS, DESERT) and (best is None or score < best[0]):
              if pairs0 is None:                         # opening a wall: count the spot pairs it brings within 6 steps
                self.cls[q[1]][q[0]] = old
                pairs0 = self.local_pairs(x, y)
                self.cls[q[1]][q[0]] = c
              score += 0.6 * max(0, self.local_pairs(x, y) - pairs0)
            if best is None or score < best[0]:
              best = (score, q, c)
          self.cls[q[1]][q[0]] = old
        if best is None or (best[0] >= base and rnd > 40):
          continue
        _, q, c = best
        self.cls[q[1]][q[0]] = c
        if (x, y) in self.pin and c == self.pin[(x, y)]:
          self.pin[q] = c
        progress = True
      if not progress:
        break
    for _ in range(60):                                  # fallback: the classic heal, bad free cells (or free neighbours) to grass
      self.beach()
      bad = self.all_bad()
      if not bad:
        return
      for x, y in bad:
        if self.free((x, y)):
          self.cls[y][x] = GRASS
        elif ((x, y) in self.pin or (x, y) in self.keepw) and self.fam(x, y) != GRASS:
          self.grow_pinned([(x, y)])
        else:
          f = self.fam(x, y)
          for q in n8(x, y):
            if self.free(q) and self.cls[q[1]][q[0]] != GRASS and self.cls[q[1]][q[0]] != f:
              self.cls[q[1]][q[0]] = GRASS
    bad = self.all_bad()
    if bad:
      raise Fail(f"shape repair does not converge: {bad[:4]}")

  def beach(self):
    changed = False
    for y in range(H):
      for x in range(W):
        if self.free((x, y)) and self.cls[y][x] == DESERT and any(
            0 <= x + a < W and 0 <= y + b < H and self.cls[y + b][x + a] == WATER for a in (-1, 0, 1) for b in (-1, 0, 1)):
          self.cls[y][x] = GRASS
          changed = True
    return changed

  def needs_reach(self, comp):
    return super().needs_reach(comp) and not (comp & self.islets)

  def joined(self):
    """True when every walk piece that needs reaching is one network (island themes: one per island)."""
    return len([c for c in self.walk_components() if self.needs_reach(c)]) <= 1

  def bias(self, x, y, b):
    """Theme hook: weight multiplier of range class `b` at (x, y) (Archipelia: per-island biomes)."""
    return 1.0

  def join(self):
    """The core's join; a piece no corridor can reach is left to the boat (coast_access, R09 decides)."""
    for _ in range(200):
      comps = [c for c in self.walk_components() if self.needs_reach(c)]
      if len(comps) <= 1:
        return
      comps.sort(key=lambda c: (-len(c), min(c)))
      path = self.path(comps[1], comps[0], walk=0.05)
      if path is None:
        self.islets |= comps[1]
        continue
      self.carve(path)
    raise Fail("join does not converge")

  def open_cell(self, x, y):
    """Open ground for the R18 measure: grass or a marker, not terrain and not a castle tile."""
    v = self.fixed.get((x, y))
    if v is not None:
      n = v & 0x7F
      return edge_family(n) == "G" and not 1 <= n <= 7
    return self.cls[y][x] == GRASS

  def plug_open(self):
    """While an open square is larger than OPEN_MAX: put a 2x2 rock (a ROCK class) where the 4x4 around it is all free
    open ground, so the rock has art (four outer corners) and cuts no path. Returns True when it changed anything."""
    changed = False
    for _ in range(40):
      size, x0, y0 = largest_open(self.open_cell)
      if size <= self.OPEN_MAX:
        return changed
      spots = []
      for y in range(y0, y0 + size - 1):
        for x in range(x0, x0 + size - 1):
          ring = [(x + i, y + j) for i in range(-1, 3) for j in range(-1, 3)]
          if all(0 <= a < W and 0 <= b < H and self.open_cell(a, b) for a, b in ring) and \
             all(self.free(c) for c in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1))):
            spots.append((abs(x + 0.5 - (x0 + size / 2 - 0.5)) + abs(y + 0.5 - (y0 + size / 2 - 0.5)), (x, y)))
      if not spots:                                      # no room for a free-standing rock: grow the nearest wall into it
        for y in range(y0, y0 + size - 1):
          for x in range(x0, x0 + size - 1):
            block = ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1))
            if all(self.free(c) and self.cls[c[1]][c[0]] == GRASS and c not in self.clear for c in block):
              walls = [self.fam(*q) for c in block for q in n8(*c) if self.fam(*q) in (MOUNT, WOODS)]
              # sorted: a tie between the wall classes must not follow str hash order (PYTHONHASHSEED)
              spots.append((-len(walls), (x, y), max(sorted(set(walls)), key=walls.count) if walls else None))
        if not spots:
          raise Fail("open square without room for a rock")
        _, (x, y), rock = min(spots)
        rock = rock or self.rng.choice(self.ROCK)
        for c in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)):
          self.cls[c[1]][c[0]] = rock
        changed = True
        continue
      x, y = min(spots)[1]
      rock = self.rng.choice(self.ROCK)
      for c in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)):
        self.cls[c[1]][c[0]] = rock
      changed = True
    raise Fail("open squares do not close")

  def monster_regions(self):
    """4-connected regions of tiles monsters may enter (0x00, plus the army spots they start on): [(cells, armies)]."""
    t = self.tile_grid()
    armies = {p for p, v in self.fixed.items() if v == 0x91}
    ok = {(x, y) for y in range(H) for x in range(W) if t[y * W + x] == 0 and self.fixed.get((x, y)) != 0x80} | armies
    return [(c, len(c & armies)) for c in components(ok)]

  def fords(self):
    """Split every monster region with more than REGION_TARGET army spots by a 2x2 sand ford on a one-cell corridor (the hero
    walks over desert, monsters do not). Picks the cut that best balances the armies. Returns True when it changed anything."""
    changed = False
    for _ in range(12):
      regions = [(c, n) for c, n in self.monster_regions() if n > self.REGION_TARGET]
      if not regions:
        return changed
      comp, n = max(regions, key=lambda r: r[1])
      if not self.place_ford(comp, n):
        raise Fail("crowded monster region cannot be split")
      changed = True
    raise Fail("fords do not converge")

  def ford_blocks(self, p):
    """2x2 blocks containing corridor cell p that can turn to desert: free cells, no water within one step."""
    x, y = p
    out = []
    for ox in (-1, 0):
      for oy in (-1, 0):
        cells = [(x + ox + i, y + oy + j) for i in (0, 1) for j in (0, 1)]
        if all(self.free(c) and c in self.landset and self.cls[c[1]][c[0]] in (GRASS, MOUNT, WOODS) for c in cells) and not any(
            0 <= a < W and 0 <= b < H and self.cls[b][a] == WATER for c in cells for a, b in n8(*c)):
          out.append(cells)
    return out

  def place_ford(self, comp, n):
    armies = {p for p, v in self.fixed.items() if v == 0x91}
    narrow = [p for p in sorted(comp) if p not in armies and p not in self.fixed and
              sum(q in comp for q in n4(*p)) == 2]
    self.rng.shuffle(narrow)
    best = None
    for p in narrow[:160]:
      rest = comp - {p}
      parts = components(rest)
      if len(parts) < 2:
        continue
      counts = sorted((len(c & armies) for c in parts), reverse=True)
      score = counts[0]
      if best is None or score < best[0]:
        best = (score, p)
    if best is None:
      return self.place_band(comp, n)
    cands = []
    for p in [best[1]] + narrow[:160]:
      for cells in self.ford_blocks(p):
        cands.append((p, cells))
      if len(cands) > 30:
        break
    for p, cells in cands:
      old = {c: self.cls[c[1]][c[0]] for c in cells}
      for c in cells:
        self.cls[c[1]][c[0]] = DESERT
      after = [m for c, m in self.monster_regions() if c & comp]
      if after and max(after) < n:
        return True
      for c, v in old.items():
        self.cls[c[1]][c[0]] = v
    return self.place_band(comp, n)

  def place_band(self, comp, n):
    """A sand band across a wide valley: the cells 2 thick at walking distance d from the region's farthest army, for the d
    that best balances the armies on both sides; every band cell must be free grass away from water. Returns True when the
    band splits the region."""
    armies = sorted(p for p, v in self.fixed.items() if v == 0x91 and p in comp)
    if not armies:
      return False
    def bfs(src):
      dist, dq = {src: 0}, [src]
      for p in dq:
        for q in n4(*p):
          if q in comp and q not in dist:
            dist[q] = dist[p] + 1
            dq.append(q)
      return dist
    d0 = bfs(armies[0])
    far = max(armies, key=lambda a: (d0.get(a, 0), a))
    dist = bfs(far)
    order = sorted(dist[a] for a in armies)
    tries = sorted(range(2, max(order)), key=lambda d: abs(sum(1 for o in order if o < d) - len(order) / 2))
    for d in tries[:14]:
      band = [p for p, v in dist.items() if d <= v <= d + 1]
      if not band or any(not self.free(p) or p in self.clear or self.cls[p[1]][p[0]] != GRASS or any(
          self.cls[b][a] == WATER for a, b in n8(*p) if 0 <= a < W and 0 <= b < H) for p in band):
        continue
      old = {p: self.cls[p[1]][p[0]] for p in band}
      for p in band:
        self.cls[p[1]][p[0]] = DESERT
      after = [m for c, m in self.monster_regions() if c & comp]
      if after and max(after) < n:
        return True
      for p, v in old.items():
        self.cls[p[1]][p[0]] = v
    return False

  # -- final tiles
  def tiles(self):
    """The core's tiles, but where one of the original's own notch tiles (checker R15's excused art) has the original's
    terrain families in its 3x3, those nine cells keep the original's bytes, so the excuse (an unchanged ring) holds."""
    out = bytearray(super().tiles())
    orig = self.s.original
    fam = lambda v: edge_family(v & 0x7F)   # noqa: E731
    for _, x, y in notches(lambda a, b: orig[b * W + a] & 0x7F):
      cells = [(x + dx, y + dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if 0 <= x + dx < W and 0 <= y + dy < H]
      if all(fam(out[b * W + a]) == fam(orig[b * W + a]) and (out[b * W + a] & 0x80) == (orig[b * W + a] & 0x80)
             for a, b in cells):
        for a, b in cells:
          out[b * W + a] = orig[b * W + a]
    return bytes(out)

  # -- spot spacing (checker R17)
  def spot_reach(self, a, steps=6):
    """Foot distances (4-connected over walkable cells) from a up to `steps`."""
    dist, dq = {a: 0}, [a]
    i = 0
    while i < len(dq):
      p = dq[i]
      i += 1
      if dist[p] >= steps:
        continue
      for q in n4(*p):
        if q not in dist and 0 <= q[0] < W and 0 <= q[1] < H and self.walkable(q):
          dist[q] = dist[p] + 1
          dq.append(q)
    return dist

  def density(self, spots):
    sset = set(spots)
    near = {a: [b for b in self.spot_reach(a) if b in sset and b != a] for a in spots}
    return sum(len(v) for v in near.values()) / max(1, len(spots)), near

  def local_pairs(self, x, y, r=8):
    """Spot pairs (chests, armies) within 6 foot steps, among the spots within r cells of (x, y)."""
    near = [p for p in self.spot_list if abs(p[0] - x) <= r and abs(p[1] - y) <= r]
    sset = set(self.spot_list)
    return sum(1 for a in near for b in self.spot_reach(a) if b in sset and b != a)

  def required_groups(self, req):
    """How broken the walk network is for `req` (sites, signs, army spots): the number of walk components (chests are
    not walked through: checker R13) they lie in, plus the chests with no walkable side in the first one's component."""
    cells = {(x, y) for y in range(H) for x in range(W) if self.walkable((x, y)) and self.fixed.get((x, y)) not in self.CUT}
    lab = {}
    for i, comp in enumerate(components(cells)):
      for p in comp:
        lab[p] = i
    reqs = sorted(p for p in req if self.fixed.get(p) not in self.CUT)
    main = lab.get(reqs[0]) if reqs else None
    lost = sum(1 for p, v in self.fixed.items() if v in self.CUT and not any(lab.get(q) == main and q in lab for q in n4(*p)))
    return len({lab.get(p) for p in reqs}) + lost

  def spread_spots(self):
    """Walls between crowded spots: while the mean number of other spots within 6 steps is above DENSITY_TARGET, put a
    2x2 block of the nearby wall class on the middle of the shortest walk between two close spots, where that keeps
    every site and spot reachable and lowers the mean (the originals keep their spots apart the same way)."""
    spots = sorted(p for p, v in self.fixed.items() if v in (0x8B, 0x91))
    if not spots:
      return
    req = set(spots) | set(self.hubs()) | {p for p, v in self.fixed.items() if v == 0x90}
    tried = set()
    for _ in range(300):
      dens, near = self.density(spots)
      if dens <= self.DENSITY_TARGET:
        return
      md = lambda ab: abs(ab[0][0] - ab[1][0]) + abs(ab[0][1] - ab[1][1])   # noqa: E731
      pairs = sorted((ab for ab in {(min(a, b), max(a, b)) for a in near for b in near[a]} - tried if md(ab) >= 3),
                     key=lambda ab: (-md(ab), ab))     # far pairs first: a wall between them makes the detour long
      if not pairs:
        return
      groups = self.required_groups(req)
      done = False
      for a, b in pairs:
        tried.add((a, b))
        path = self.walk_path(a, b)
        if not path or len(path) < 3:
          continue
        mid = len(path) // 2
        for c in sorted(path[1:-1], key=lambda q: abs(path.index(q) - mid)):
          shapes = [[(c[0] + ox + i, c[1] + oy + j) for i in (0, 1) for j in (0, 1)] for ox in (-1, 0) for oy in (-1, 0)]
          shapes += [[c], [c, (c[0] + 1, c[1])], [c, (c[0] - 1, c[1])], [c, (c[0], c[1] + 1)], [c, (c[0], c[1] - 1)]]
          for blk in shapes:
            if not all(self.free(q) and self.cls[q[1]][q[0]] in self.OPEN and q not in self.clear for q in blk):
              continue
            if any(self.fixed.get(r) is not None and self.fixed[r] not in (0x8B, 0x91, 0x90)
                   for q in blk for r in n4(*q)):
              continue
            cnt = {}
            for q in blk:
              for r in n8(*q):
                if 0 <= r[0] < W and 0 <= r[1] < H and r not in self.fixed and self.cls[r[1]][r[0]] in self.ROCK:
                  cnt[self.cls[r[1]][r[0]]] = cnt.get(self.cls[r[1]][r[0]], 0) + 1
            k = max(sorted(cnt), key=lambda z: cnt[z]) if cnt else self.rng.choice(self.ROCK)
            bad0 = self.bad_near(c[0], c[1], 3)
            under = [self.cls[y][x] for x, y in blk]
            for x, y in blk:
              self.cls[y][x] = k
            if (self.bad_near(c[0], c[1], 3) <= bad0 and self.required_groups(req) <= groups
                    and self.density(spots)[0] < dens):
              done = True
              break
            for (x, y), u in zip(blk, under):
              self.cls[y][x] = u
          if done:
            break
        if done:
          break
      if not done:
        return

  def walk_path(self, a, b):
    prev, dq = {a: None}, [a]
    i = 0
    while i < len(dq):
      p = dq[i]
      i += 1
      if p == b:
        out = []
        while p is not None:
          out.append(p)
          p = prev[p]
        return out[::-1]
      for q in n4(*p):
        if q not in prev and 0 <= q[0] < W and 0 <= q[1] < H and self.walkable(q):
          prev[q] = p
          dq.append(q)
    return None

  def repair(self):
    """Shape repair, joins, R13 bypasses, open-square rocks and monster fords, until nothing changes."""
    for _ in range(12):
      before = self.snapshot()
      self.fix_shapes()
      if self.JOIN:
        self.join()
        self.fix_shapes()
      self.coast_access()
      self.fix_shapes()
      self.reward_repair()
      self.plug_open()
      self.spread_spots()
      self.fix_shapes()
      self.fords()
      self.fix_shapes()
      if self.JOIN:
        self.join()                                       # end every pass joined (a later step may have cut a corridor)
      self.reward_repair()                                # and with every chest bypassable (R13)
      if self.snapshot() == before and (not self.JOIN or self.joined()):
        return
    raise Fail("repair loop does not settle")

  def build(self):
    self.water_zones()
    self.land()
    self.paint()
    self.stamp_sites()
    self.protect_sea()
    self.pockets()
    if self.SHORE:
      self.shore()
    self.network()
    self.spurs()
    self.glades()
    self.stamp_sites()
    self.repair()
    if self.thicken():
      self.repair()
    if self.join_walls():
      self.repair()
