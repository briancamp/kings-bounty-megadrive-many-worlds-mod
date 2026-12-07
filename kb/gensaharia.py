"""Saharia theme (continent 3), iteration 2: the layout-first core kb/genart.py.

A desert continent: wide sand basins crossed by long mountain ranges, a few woods, lakes and sea arms, the sea around the
island. Ranges grow over grass and sand alike (OPEN), so the basins hold ranges too. Every castle and town sits in a pocket
of the walls, valleys wind between them, chests sit at the end of short dead ends (genart.ArtPlan). Sites keep their
original coordinates and counts; every town's boat dock is on the open sea (checker R14).

  python -m kb.gensaharia --seed 1 [--out DIR] [--ascii]        (same as tools/gen_continent.py --continent saharia)
"""

import random
import sys
from dataclasses import dataclass, field

from .genart import ArtPlan
from .gencommon import NAMES, write_maps  # noqa: F401  (used through this module by tests)
from .gencommon import MOUNT, WOODS, ATTEMPTS, generate as _generate, generate_map, main as _main, register

K = 3                      # Saharia's continent index
DEFAULT_SEED = 7           # seed whose maps are copied to build/gen/saharia


@dataclass
class Style:
  """Per-seed layout choices (drawn from random.Random(seed) only, so every attempt of a seed shares them)."""
  weights: dict = field(default_factory=dict)   # range class -> weight in the biome mix
  basin: float = 0.5          # share of the land in sand basins
  scale: int = 12             # biome noise scale
  lakes: float = 0.06         # share of the land in lakes and sea arms
  bays: int = 1
  group: int = 2              # spots per neighbourhood (genart.cell_ridges)
  basin_far: bool = True      # the sand lies where the spots are not
  basin_k: int = 6            # distance to the 6th nearest site: lone coast sites stay in the sand, the core stays whole
  basin_noise: float = 1.5    # noise on that distance (4.0 let sand strips cut the mountain core into stubs)
  mass: bool = True           # a solid mountain core, carved into a maze by the corridors
  coast: dict = field(default_factory=dict)
  meander: float = 1.8
  loops: int = 3

  @classmethod
  def draw(cls, seed):
    r = random.Random(seed)
    st = cls()
    st.weights = {MOUNT: r.uniform(1.3, 1.8), WOODS: r.uniform(0.3, 0.7)}
    st.basin = r.uniform(0.55, 0.65)
    st.scale = r.choice((10, 14, 18))
    st.lakes = r.uniform(0.01, 0.03)          # water worms cut the core: the original has 4 small lakes in it
    st.bays = r.choice((0, 1, 2, 3))
    st.group = r.choice((1, 1, 2))
    st.coast = dict(power=r.uniform(2.4, 6.0), weight=r.uniform(0.7, 2.4), scale=r.choice((12, 16, 20, 28)),
                    octaves=r.choice((2, 3, 4)), thresh=r.uniform(-0.05, 0.07), rx=31 * r.uniform(0.9, 1.0),
                    ry=31 * r.uniform(0.9, 1.0), cx=31.5 + r.uniform(-2.5, 2.5), cy=31.5 + r.uniform(-2.5, 2.5),
                    smooth=r.choice((2, 2, 3, 3)))
    st.meander = r.uniform(1.2, 2.6)
    st.loops = r.choice((2, 3, 4, 5))
    return st


@register
class SahariaPlan(ArtPlan):
  NAME = "saharia"
  K = K
  DEFAULT_SEED = DEFAULT_SEED
  ROCK = (MOUNT,)
  REGION_TARGET = 8           # checker R16: Saharia's original holds at most 8 armies in one region
  DENSITY_TARGET = 1.22       # checker R17 limit 1.3 (the original 1.17)
  JOIN_WALLS = True           # one mountain core like the original's (wall pieces of ~780 tiles), not a maze of stubs
  # SEAMS stays 0: with walls touching the sand, spots end up too close on foot (R17 density 1.4-1.6, 2026-12-04)

  def __init__(self, sites, rng, seed=0):
    super().__init__(sites, rng, seed)
    st = self.style = Style.draw(seed)
    self.MEANDER = st.meander
    self.LOOPS = st.loops


# ---- driver (kept API: generate(rom, seed), generate_saharia)
def generate_saharia(rom_data, seed, sites=None, attempts=ATTEMPTS, rom_tables=None):
  """(Saharia map bytes, attempt number) for `seed`; raises GenerationError when no attempt passes the checker."""
  return generate_map(SahariaPlan, rom_data, seed, sites=sites, attempts=attempts)


def generate(rom_data, seed):
  """The four raw maps [Continentia, Forestria, Archipelia, Saharia] as bytes, and the attempt number used."""
  return _generate(rom_data, SahariaPlan, seed)


def main(argv=None):
  return _main(argv, default_continent="saharia")


if __name__ == "__main__":
  sys.exit(main())
