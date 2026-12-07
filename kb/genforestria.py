"""Forestria theme (continent 1), iteration 2: the layout-first core kb/genart.py.

A forest continent: long woods belts with mountain ranges between them, lakes and sea arms, the sea around the island.
Every castle and town sits in a pocket of the walls, one-cell valleys wind between them, chests sit at the end of short
dead ends (genart.ArtPlan). Sites keep their original coordinates and counts; every town's boat dock is on the open sea
(genart.ArtPlan.inlets, checker R14).

  python -m kb.genforestria --seed 1 [--out DIR] [--ascii]      (same as tools/gen_continent.py --continent forestria)
"""

import random
import sys
from dataclasses import dataclass, field

from .genart import ArtPlan
from .gencommon import MOUNT, WOODS, ATTEMPTS, generate as _generate, generate_map, main as _main, register

K = 1                      # Forestria's continent index
DEFAULT_SEED = 1
COASTS = ("round", "blobby", "long_x", "long_y", "squarish")


@dataclass
class Style:
  """Per-seed layout choices (drawn from random.Random(seed) only, so every attempt of a seed shares them)."""
  weights: dict = field(default_factory=dict)   # range class -> weight in the biome mix
  basin: float = 0.0          # share of the land in a desert basin (none in the forest)
  scale: int = 10             # biome noise scale
  lakes: float = 0.12         # share of the land in lakes and sea arms
  bays: int = 2               # sea bites from the coast
  group: int = 3              # spots per neighbourhood (genart.cell_ridges)
  coast_kind: str = "round"
  coast: dict = field(default_factory=dict)
  meander: float = 1.8
  loops: int = 3

  @classmethod
  def draw(cls, seed):
    r = random.Random(seed * 7919 + 1)
    st = cls()
    st.weights = {WOODS: r.uniform(1.05, 1.4), MOUNT: r.uniform(0.85, 1.15)}
    st.scale = r.choice((14, 18, 24))
    st.lakes = r.uniform(0.06, 0.18)
    st.bays = r.choice((0, 1, 2, 3))
    st.group = r.choice((3, 3, 4))
    st.coast_kind = r.choice(COASTS)
    rx = ry = 31 * r.uniform(0.9, 1.0)
    power = r.uniform(3.0, 6.0)
    if st.coast_kind == "long_x":
      rx, ry = 31, 31 * r.uniform(0.74, 0.86)
    elif st.coast_kind == "long_y":
      rx, ry = 31 * r.uniform(0.76, 0.88), 31
    elif st.coast_kind == "squarish":
      power = r.uniform(6.0, 9.0)
    elif st.coast_kind == "round":
      power = r.uniform(2.2, 3.2)
    blobby = st.coast_kind == "blobby"
    st.coast = dict(power=power, weight=r.uniform(1.8, 3.0) if blobby else r.uniform(0.7, 1.6),
                    scale=r.choice((10, 14)) if blobby else r.choice((16, 20, 28)),
                    octaves=r.choice((3, 4)) if blobby else r.choice((2, 3)), thresh=r.uniform(-0.16, 0.05), rx=rx, ry=ry,
                    cx=31.5 + r.uniform(-2.0, 2.0), cy=31.5 + r.uniform(-2.0, 2.0), smooth=r.choice((1, 2, 2, 3)))
    st.meander = r.uniform(1.2, 2.6)
    st.loops = r.choice((2, 3, 4, 5))
    return st


@register
class ForestriaPlan(ArtPlan):
  NAME = "forestria"
  K = K
  DEFAULT_SEED = DEFAULT_SEED
  REGION_TARGET = 10          # checker R16 limit 15 (the original's largest region)
  DENSITY_TARGET = 0.92       # checker R17 limit 1.0 (the original 0.82)
  SEAMS = 0.02                # woods and mountain ranges share one wall mass, touching

  def __init__(self, sites, rng, seed=0):
    super().__init__(sites, rng, seed)
    st = self.style = Style.draw(seed)
    self.MEANDER = st.meander
    self.LOOPS = st.loops


# ---- driver
def generate_forestria(rom_data, seed, sites=None, attempts=ATTEMPTS):
  """(Forestria map bytes, attempt number) for `seed`; raises GenerationError when no attempt passes the checker."""
  return generate_map(ForestriaPlan, rom_data, seed, sites=sites, attempts=attempts)


def generate(rom_data, seed):
  """The four raw maps [Continentia, Forestria, Archipelia, Saharia] as bytes, and the attempt number used."""
  return _generate(rom_data, ForestriaPlan, seed)


def main(argv=None):
  return _main(argv, default_continent="forestria")


if __name__ == "__main__":
  sys.exit(main())
