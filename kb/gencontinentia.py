"""Continentia theme (continent 0), iteration 2: the layout-first core kb/genart.py.

A MIXED continent like the original: mountain ranges, forests, a desert, lakes, the sea biting deep into the coast. Every
castle and town sits in a pocket carved out of the walls; one-cell corridors wind between them; chests sit at the end of
short dead ends. Sites keep their original coordinates and counts. The King's castle valley is copied VERBATIM from the
original (`extra_fixed()`, the box `valley_box()` computes) and stays sealed:

  - the box holds the valley's 8-connected 0x00 flood (26 tiles), the ring of non-0x00 tiles around it, the three
    barrier tiles with their outlets, the King's castle, the 2x2 decor blocks, the town, its dock and the arrival water
    down to the south edge (docs/engine.md "King's castle valley (MEASURED)"; checker R02, R06, R07, R11);
  - the cells around the box (and the cells their repair grows) are PINNED to the terrain family the original has there,
    so the box's own edge tiles still match their neighbours (R10, R12); the rest of the map is generated around it;
  - the barrier tiles count as walkable for the planner, so corridors leave the valley through them.

  python -m kb.gencontinentia --seed 1 [--out DIR] [--ascii]    (same as tools/gen_continent.py --continent continentia)
"""

import random
import sys
from collections import deque
from dataclasses import dataclass, field

from .genart import ArtPlan
from .gencommon import (DESERT, GRASS, H, MOUNT, W, WATER, WOODS, ATTEMPTS, generate as _generate, generate_map, dilate,
                        main as _main, register, walkable_fixed)
from .mapcheck import BARRIERS, START, edge_family, n4, n8

K = 0                      # Continentia's continent index
DEFAULT_SEED = 1
KING_GATE = (11, 7)        # the King's castle gate (castle table entry 26)
EXIT_LEN = 4               # how far the valley's open exits are pinned as grass beyond the box
PIN_RING = 4               # width of the pinned class ring around the box
VALLEY_BOX = (5, 18, 0, 10)            # x0, x1, y0, y1 of the verbatim box (proved by valley_cover())
FAMILY_CLASS = {"W": WATER, "F": WOODS, "D": DESERT, "M": MOUNT, "G": GRASS}


# ---- the King's valley box
def valley_cover(original):
  """{name: set of cells} the verbatim box must cover, computed from the original Continentia map (raw bytes).

  flood: the 8-connected 0x00 flood from the King's start without the barriers (what checker R06 counts); ring: its
  8-neighbours (the sealing tiles); barriers and outlets (their 4-neighbours); castle: the King's castle body, gate and
  approach; decor: 2x2 blocks (castle-like 02 06 / 03 07 and woods 21 23 / 22 24) that touch the flood or ring; town:
  the town, its dock and landing; arrival: the arrival tile down to the south edge."""
  norm = [v & 0x7F for v in original]
  tile = lambda p: norm[p[1] * W + p[0]] if 0 <= p[0] < W and 0 <= p[1] < H else 0x48   # noqa: E731
  flood, dq = {START}, deque([START])
  while dq:
    for q in n8(*dq.popleft()):
      if q not in flood and q not in BARRIERS and tile(q) == 0x00:
        flood.add(q)
        dq.append(q)
  ring = {q for p in flood for q in n8(*p)} - flood
  king = KING_GATE
  castle = {(king[0] + dx, king[1] + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
  near = flood | ring | castle
  decor = set()
  for (x, y) in sorted(near):                                  # 2x2 blocks with a corner cell in the sealed zone
    for ox in (-1, 0):
      for oy in (-1, 0):
        cells = [(x + ox + i, y + oy + j) for i in (0, 1) for j in (0, 1)]
        vals = [tile(c) for c in cells]
        if vals in ([2, 6, 3, 7], [0x21, 0x23, 0x22, 0x24]) or sorted(vals) == [2, 3, 6, 7] or sorted(vals) == [0x21, 0x22, 0x23, 0x24]:
          decor.update(cells)
  barriers = set(BARRIERS)
  outlets = {q for b in BARRIERS for q in n4(*b)} - flood
  out = {"flood": flood, "ring": ring, "barriers": barriers, "outlets": outlets, "castle": castle | {(11, 6)}, "decor": decor,
         "town": {(12, 3), (11, 3), (12, 4)}, "arrival": {(11, y) for y in range(0, 2)}}
  return out


def valley_box(original):
  """Smallest box (x0, x1, y0, y1) covering everything valley_cover() lists."""
  cells = set().union(*valley_cover(original).values())
  xs, ys = [c[0] for c in cells], [c[1] for c in cells]
  return (min(xs), max(xs), min(ys), max(ys))


def box_cells(box):
  x0, x1, y0, y1 = box
  return [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]



# ---- the style vector
@dataclass
class Style:
  """Per-seed layout choices (drawn from random.Random(seed) only, so every attempt of a seed shares them)."""
  weights: dict = field(default_factory=dict)       # ridge class -> weight in the biome mix
  spacing: float = 6.0        # ridge spacing (cells)
  regions: int = 5            # ripple regions (each its own direction)
  amp: float = 1.6            # ridge waviness
  rscale: int = 18            # ridge noise scale
  passes: float = 0.12        # share of ridge cells left open as passes
  basin: float = 0.06         # share of the land in a desert basin
  scale: int = 10             # biome noise scale
  lakes: float = 0.1          # share of the wall cells (away from sites) that become lakes
  bays: int = 2               # sea bites from the coast
  coast: dict = field(default_factory=dict)
  meander: float = 1.8
  loops: int = 3
  mass: bool = False          # walls everywhere, carved into a maze by the corridors
  meadow: float = 0.0         # mass mode when > 0: walls everywhere, this share of the land as meadows

  @classmethod
  def draw(cls, seed):
    r = random.Random(seed)
    st = cls()
    st.weights = {MOUNT: r.uniform(1.0, 1.4), WOODS: r.uniform(0.8, 1.2)}
    st.spacing = r.uniform(3.7, 4.6)                   # spacing..passes, meadow: unused, drawn so the seed stream stays
    st.regions = r.randint(3, 7)                       # the same (every map of a seed would change otherwise)
    st.amp = r.uniform(1.0, 2.4)
    st.rscale = r.choice((16, 20, 24))
    st.passes = r.uniform(0.06, 0.16)
    st.basin = r.choice((0.0, 0.04, 0.07, 0.1))
    st.scale = r.choice((7, 8, 10, 12, 14))
    st.lakes = r.uniform(0.1, 0.22)
    st.bays = r.choice((1, 2, 3, 4, 5))
    st.coast = dict(power=r.uniform(2.6, 5.0), weight=r.uniform(0.8, 2.2), scale=r.choice((10, 12, 16, 20)),
                    octaves=r.choice((2, 3, 4)), thresh=r.uniform(0.04, 0.18), rx=31 * r.uniform(0.86, 1.0),
                    ry=31 * r.uniform(0.86, 1.0), cx=31.5 + r.uniform(-2.0, 2.0), cy=31.5 + r.uniform(-2.0, 2.0),
                    smooth=r.choice((1, 2, 2)))
    st.meander = r.uniform(1.2, 2.6)
    st.loops = r.choice((2, 3, 4, 5))
    st.meadow = r.uniform(0.08, 0.18)
    st.mass = r.random() < 0.5                          # drawn for the seed stream; every map is now a solid mass (below)
    st.mass = True
    st.lakes = st.lakes * 0.25                          # few lakes: they cut the wall mass apart (originals: long ranges)
    return st


# ---- the plan
@register
class ContinentiaPlan(ArtPlan):
  NAME = "continentia"
  K = K
  DEFAULT_SEED = DEFAULT_SEED
  REGION_TARGET = 9           # checker R16: Continentia's original holds at most 9 armies in one region
  DENSITY_TARGET = 1.02       # checker R17 limit 1.1 (the original 0.96)

  def __init__(self, sites, rng, seed=0):
    super().__init__(sites, rng, seed)
    st = self.style = Style.draw(seed)
    self.MEANDER = st.meander
    self.SEAMS = 0.02                                   # one solid wall mass: woods and mountains touching
    self.LOOPS = st.loops
    self.box = valley_box(sites.original)
    self.pin = self.pinned_ring()

  # -- the valley
  def extra_fixed(self):
    """The valley box, byte for byte from the original (docs/engine.md "King's castle valley")."""
    orig = self.s.original
    return {(x, y): orig[y * W + x] for x, y in box_cells(valley_box(orig))}

  def is_walkable_fixed(self, v):
    return v == 0x80 or walkable_fixed(v)             # the three barrier tiles are 0x00 for the game: the valley's doors

  def pinned_ring(self):
    """Every cell next to the box (PIN_RING deep) keeps the original's class, so the box's raw edge tiles match their
    neighbours (R10); the valley's exits stay grass lanes EXIT_LEN long."""
    orig, fixed = self.s.original, self.fixed
    x0, x1, y0, y1 = self.box
    r = PIN_RING
    ring = {(x + dx, y + dy) for x, y in box_cells(self.box) for dx in range(-r, r + 1) for dy in range(-r, r + 1)
            if 0 <= x + dx < W and 0 <= y + dy < H and not (x0 <= x + dx <= x1 and y0 <= y + dy <= y1)}
    ring -= set(fixed)
    pin = {(x, y): FAMILY_CLASS[edge_family(orig[y * W + x] & 0x7F)] for x, y in sorted(ring)}
    for p in self.exit_cells():
      pin[p] = GRASS
    water = {(x, y) for y in range(H) for x in range(W) if edge_family(orig[y * W + x] & 0x7F) == "W"}
    sea = {p for p, c in pin.items() if c == WATER}
    for _ in range(4):                                  # the original's sea next to pinned water stays sea (no thin strips)
      sea |= {q for p in sea for q in n8(*p) if q in water and q not in fixed and not (x0 <= q[0] <= x1 and y0 <= q[1] <= y1)}
    for p in sea:
      pin[p] = WATER
    return pin

  def exit_cells(self):
    """Original walkable cells outside the box that join it, up to EXIT_LEN steps away (the barrier outlets and exits)."""
    orig = self.s.original
    walk = lambda p: (orig[p[1] * W + p[0]] & 0x7F) in (0x00, 0x0B, 0x10, 0x11, 0x0C, 0x0E)   # noqa: E731
    x0, x1, y0, y1 = self.box
    frontier = [(x, y) for x, y in box_cells(self.box) if walk((x, y))]
    seen, out = set(frontier), set()
    for _ in range(EXIT_LEN):
      nxt = []
      for p in frontier:
        for q in n4(*p):
          if 0 <= q[0] < W and 0 <= q[1] < H and q not in seen and walk(q):
            seen.add(q)
            nxt.append(q)
            if not (x0 <= q[0] <= x1 and y0 <= q[1] <= y1) and q not in self.fixed:
              out.add(q)
      frontier = nxt
    return out

  # -- land
  def land_extra(self, land):
    """The box's land and the pinned ring's land (its water stays water)."""
    land |= {p for p in self.fixed if p in self.extra and edge_family(self.extra[p] & 0x7F) != "W"}
    land |= set(self.pin) - {p for p, cl in self.pin.items() if cl == WATER}
    land -= {p for p in self.extra if edge_family(self.extra[p] & 0x7F) == "W"}
    land -= {p for p, cl in self.pin.items() if cl == WATER}
    return land

  # -- walls
  def paint(self):
    """The core's ranges (genart.ArtPlan.paint); then a soft margin: the original's classes go on 3 cells past the
    pinned ring, so the ring blends into the generated land."""
    super().paint()
    cls, orig = self.cls, self.s.original
    for x, y in sorted(dilate(set(self.pin), 3)):
      c = FAMILY_CLASS[edge_family(orig[y * W + x] & 0x7F)]
      if (x, y) not in self.fixed and (x, y) not in self.pin and (x, y) not in self.keepw and cls[y][x] != WATER and c != WATER:
        cls[y][x] = c
    land = {(x, y) for y in range(H) for x in range(W) if cls[y][x] != WATER and (x, y) not in self.fixed}
    self.close_walls(land - dilate(set(self.pin), 4))


def generate_continentia(rom_data, seed, sites=None, attempts=ATTEMPTS):
  """(Continentia map bytes, attempt number) for `seed`; raises GenerationError when no attempt passes the checker."""
  return generate_map(ContinentiaPlan, rom_data, seed, sites=sites, attempts=attempts)


def generate(rom_data, seed):
  """The four raw maps [Continentia, Forestria, Archipelia, Saharia] as bytes, and the attempt number used."""
  return _generate(rom_data, ContinentiaPlan, seed)


def main(argv=None):
  return _main(argv, default_continent="continentia")


if __name__ == "__main__":
  sys.exit(main())
