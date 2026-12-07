"""Map pools (P3): terrain features, farthest-point selection and statistics for pools of generated continents.

A pool is `build/pool/NAME/all/sN.bin` (one raw 4096-byte map per seed) plus `build/pool/NAME/meta.json`; the CLI is tools/pool.py.
Everything here works on a single raw map of a continent k and the ORIGINAL ROM (kb.rom, read at run time; nothing is stored).

Terrain classes (index order CLASSES): water, grass, desert, mountains, woods, from the normalized tile value (the game's view, bit 7
cleared). Every other tile (castle bodies, towns, chests, signs, army spots, bridges, ...) and every raw marker is a fixed site tile
and is MASKED (class -1); on Continentia the King's valley with its walls is masked too (byte-identical in every map). So feature
distances and similarity are about terrain only, not about the shared sites.

Feature vector, in groups (each group is z-scored per column over the candidates and scaled by 1/sqrt(columns) x weight, so every
group counts about equally): `mix` (5 class fractions), `grid` (8x8 downsampled class-fraction grid, 320), `comp` (component
counts and largest sizes per class, land and water bodies), `coast` (water/land edge length), `paths` (foot path lengths from the
continent's start to the towns and castle gates). Selection = farthest-point traversal with deterministic tie-breaks (lowest seed).
"""

import json
import math
import os
import re
import statistics
from collections import deque
from pathlib import Path

from . import offsets, rules as rules_mod
from .mapcheck import BARRIERS, MARKERS, START, Checker, MapSet, N, Tables, W, n4, n8
from .rom import Rom

ROOT = Path(__file__).resolve().parent.parent
POOL_DIR = Path(os.environ.get("KB_POOL_DIR") or ROOT / "build/pool")      # KB_POOL_DIR: tests use a temp folder
NAMES = [n.lower() for n in offsets.CONTINENTS]
CLASSES = ("water", "grass", "desert", "mountains", "woods")
SIGN = 0x90
GRID = 8                                   # coarse grid is GRID x GRID blocks of (64 / GRID)^2 cells
BLOCK = W // GRID
QUIET = {0x00, 0x01, 0x08, 0x09} | set(range(0x2E, 0x3B))   # tools/tour.py: foot-walkable tiles that trigger nothing
TOWN, GATE = 0x0A, 0x05
GROUP_WEIGHTS = {"mix": 1.0, "grid": 1.0, "comp": 1.0, "coast": 0.5, "paths": 1.0}


def continent_index(name):
  """0-3 for a continent name (any case)."""
  try:
    return NAMES.index(name.lower())
  except ValueError:
    raise SystemExit(f"unknown continent {name!r}: use {'|'.join(NAMES)}") from None


# ---- terrain classes
def _class_table():
  tab = [-1] * 128
  tab[0] = 1
  for t in range(0x14, 0x21):
    tab[t] = 0
  for t in range(0x21, 0x2E):
    tab[t] = 4
  for t in range(0x2E, 0x3B):
    tab[t] = 2
  for t in range(0x3B, 0x48):
    tab[t] = 3
  return tab


CLASS_OF = _class_table()


def valley_region(raw0):
  """Cells of Continentia's King's valley (the 0x00 flood from the start, 8-connected, stopping at the barriers) and its
  8-neighbourhood: the walls. `raw0` = raw map bytes of Continentia. Returns a set of cell indexes."""
  norm = [t & 0x7F for t in raw0]
  seen, dq = {START}, deque([START])
  while dq:
    for q in n8(*dq.popleft()):
      if 0 <= q[0] < W and 0 <= q[1] < W and q not in seen and q not in BARRIERS and norm[q[1] * W + q[0]] == 0:
        seen.add(q)
        dq.append(q)
  region = set(seen) | set(BARRIERS)
  for p in list(region):
    region.update(q for q in n8(*p) if 0 <= q[0] < W and 0 <= q[1] < W)
  return {y * W + x for x, y in region}


def class_grid(raw, mask=()):
  """List of 4096 class indexes (CLASSES order), -1 where masked: bit-7 markers, non-terrain tiles and the cells in `mask`."""
  out = [-1 if v & 0x80 else CLASS_OF[v] for v in raw]
  for i in mask:
    out[i] = -1
  return out


def components(grid, same):
  """4-connected components of cells for which `same(grid[i])` holds: list of sizes, largest first."""
  seen, sizes = bytearray(N), []
  for i0 in range(N):
    if seen[i0] or not same(grid[i0]):
      continue
    seen[i0] = 1
    todo, size = [i0], 0
    while todo:
      i = todo.pop()
      size += 1
      x, y = i % W, i // W
      for qx, qy in n4(x, y):
        if 0 <= qx < W and 0 <= qy < W:
          j = qy * W + qx
          if not seen[j] and same(grid[j]):
            seen[j] = 1
            todo.append(j)
    sizes.append(size)
  return sorted(sizes, reverse=True)


# ---- context: the original ROM's data
class Context:
  """The original ROM's maps, tables and the passability sets, loaded once (read-only)."""

  def __init__(self, rom_data=None):
    self.rom = bytes(Rom.load().data) if rom_data is None else bytes(rom_data)
    self.orig = MapSet.from_rom(self.rom)
    self.tables = Tables(self.rom)
    self.rules = rules_mod.load()
    ck = Checker(self.orig, self.tables, self.rules)
    self.foot_ok, self.sail_ok = ck.foot_ok, ck.sail_ok
    self.valley = valley_region(self.orig.raw[0])
    self.valley_box = self.rules["checker"]["valley_box"]

  def mask(self, k):
    return self.valley if k == 0 else ()

  def maps_with(self, k, raw):
    """A MapSet of the original maps with continent k replaced by `raw`."""
    raws = list(self.orig.raw)
    raws[k] = bytes(raw)
    return MapSet(raws)

  def classes(self, k, raw):
    return class_grid(raw, self.mask(k))


# ---- paths on foot
def start_tile(ctx, raw, k):
  """Where the hero starts on continent k (same rule as tools/tour.py `start_tile`): Continentia (11,5); else the quiet land tile
  next to the sailable water nearest to the arrival tile (ties lowest y then x); else the first Town Gate landing. None if neither."""
  if k == 0:
    return START
  norm = [t & 0x7F for t in raw]
  def tile(x, y):
    return norm[y * W + x] if 0 <= x < W and 0 <= y < W else 0x48
  land = lambda x, y: tile(x, y) in ctx.foot_ok and tile(x, y) in QUIET   # noqa: E731
  ax, ay = ctx.tables.arrival[k]
  layer, seen = [(ax, ay)], {(ax, ay)}
  while layer and tile(ax, ay) in ctx.sail_ok:
    cands = sorted({q for p in layer for q in n4(*p) if land(*q)}, key=lambda q: (q[1], q[0]))
    if cands:
      return cands[0]
    layer = sorted({q for p in layer for q in n4(*p) if q not in seen and tile(*q) in ctx.sail_ok})
    seen.update(layer)
  for i, (kk, _, _) in enumerate(ctx.tables.towns):
    if kk == k and land(*ctx.tables.town_gates[i]):
      return ctx.tables.town_gates[i]
  return None


def foot_distances(ctx, raw, start):
  """Breadth-first steps on foot (4-connected, tiles the checker's foot model allows) from `start`: {cell index: steps}."""
  norm = [t & 0x7F for t in raw]
  dist, dq = {start[1] * W + start[0]: 0}, deque([start])
  while dq:
    p = dq.popleft()
    d = dist[p[1] * W + p[0]]
    for q in n4(*p):
      if 0 <= q[0] < W and 0 <= q[1] < W and q[1] * W + q[0] not in dist and norm[q[1] * W + q[0]] in ctx.foot_ok:
        dist[q[1] * W + q[0]] = d + 1
        dq.append(q)
  return dist


def path_stats(ctx, raw, k):
  """{start, towns: [steps], castles: [steps], boat: number of towns and castle gates not reachable on foot from the start}.
  Steps are listed in scan order of the target tiles."""
  start = start_tile(ctx, raw, k)
  out = {"start": start, "towns": [], "castles": [], "boat": 0}
  if start is None:
    out["boat"] = sum(1 for v in raw if v & 0x7F in (TOWN, GATE))
    return out
  dist = foot_distances(ctx, raw, start)
  for i, v in enumerate(raw):
    kind = {TOWN: "towns", GATE: "castles"}.get(v & 0x7F)
    if kind is None:
      continue
    if i in dist:
      out[kind].append(dist[i])
    else:
      out["boat"] += 1
  return out


# ---- features
def class_fractions(grid):
  """The 5 class fractions over the unmasked cells."""
  n = [0] * 5
  for c in grid:
    if c >= 0:
      n[c] += 1
  total = max(1, sum(n))
  return [v / total for v in n]


def coast_length(raw):
  """4-adjacent pairs of a water tile and a non-water tile (map edge excluded)."""
  water = [0x14 <= (t & 0x7F) <= 0x20 for t in raw]
  n = 0
  for y in range(W):
    for x in range(W):
      if x + 1 < W and water[y * W + x] != water[y * W + x + 1]:
        n += 1
      if y + 1 < W and water[y * W + x] != water[(y + 1) * W + x]:
        n += 1
  return n


def feature_groups(ctx, raw, k):
  """{group: [floats]} for one map (see the module doc)."""
  grid = ctx.classes(k, raw)
  mix = class_fractions(grid)
  coarse = []
  for by in range(GRID):
    for bx in range(GRID):
      cnt = [0] * 5
      for y in range(by * BLOCK, (by + 1) * BLOCK):
        for c in grid[y * W + bx * BLOCK:y * W + (bx + 1) * BLOCK]:
          if c >= 0:
            cnt[c] += 1
      coarse += [v / (BLOCK * BLOCK) for v in cnt]
  comp = []
  for c in range(5):
    sizes = components(grid, lambda v, c=c: v == c)
    comp += [len(sizes), sizes[0] / N if sizes else 0.0]
  norm = [t & 0x7F for t in raw]
  land = components(norm, lambda t: not 0x14 <= t <= 0x20)
  water = components(norm, lambda t: 0x14 <= t <= 0x20)
  comp += [len(land), land[0] / N if land else 0.0, len(water), water[0] / N if water else 0.0]
  ps = path_stats(ctx, raw, k)
  allp = ps["towns"] + ps["castles"]
  mean = lambda xs: sum(xs) / len(xs) if xs else 0.0   # noqa: E731
  return {"mix": mix, "grid": coarse, "comp": comp, "coast": [coast_length(raw) / 100.0],
          "paths": [mean(ps["towns"]), mean(ps["castles"]), max(allp, default=0), float(ps["boat"])]}


def vectorize(groups_by_seed):
  """{seed: [floats]}: z-score every column over the seeds, then scale each group by weight / sqrt(columns)."""
  seeds = sorted(groups_by_seed)
  if not seeds:
    return {}
  out = {s: [] for s in seeds}
  for g in next(iter(groups_by_seed.values())):
    cols = len(groups_by_seed[seeds[0]][g])
    scale = GROUP_WEIGHTS.get(g, 1.0) / math.sqrt(cols)
    for c in range(cols):
      col = [groups_by_seed[s][g][c] for s in seeds]
      mu = sum(col) / len(col)
      sd = math.sqrt(sum((v - mu) ** 2 for v in col) / len(col)) or 1.0
      for s, v in zip(seeds, col):
        out[s].append((v - mu) / sd * scale)
  return out


# ---- selection
def farthest_point(vectors, n):
  """Pick `n` keys of {key: vector} by farthest-point traversal. Start: the key farthest from the centroid; then always the key
  whose distance to the picked set is largest. Ties: lowest key (keys sortable). Deterministic. Returns (keys in pick order,
  the min distances at which they were picked, the first being the distance to the centroid)."""
  keys = sorted(vectors)
  if n >= len(keys):
    return list(keys), [0.0] * len(keys)
  dim = len(vectors[keys[0]])
  centroid = [sum(vectors[s][i] for s in keys) / len(keys) for i in range(dim)]
  first = max(keys, key=lambda s: (round(math.dist(vectors[s], centroid), 9), -s if isinstance(s, int) else 0))
  picked, dists = [first], [math.dist(vectors[first], centroid)]
  nearest = {s: math.dist(vectors[s], vectors[first]) for s in keys}
  chosen = {first}
  while len(picked) < n:
    best = max((s for s in keys if s not in chosen), key=lambda s: (round(nearest[s], 9), -s if isinstance(s, int) else 0))
    picked.append(best)
    dists.append(nearest[best])
    chosen.add(best)
    vb = vectors[best]
    for s in keys:
      if s not in chosen:
        d = math.dist(vectors[s], vb)
        if d < nearest[s]:
          nearest[s] = d
  return picked, dists


# ---- similarity
def wall_pieces(raw):
  """Tile-weighted mean size of the 4-connected wall pieces (woods and mountain tiles): the size of the piece an average
  wall tile lies in. The originals: Continentia 151, Forestria 461, Archipelia 529, Saharia 780 (a maze of stubs is ~50)."""
  wall = [0x21 <= (v & 0x7F) <= 0x2D or 0x3B <= (v & 0x7F) <= 0x47 for v in raw]
  seen, sq, total = set(), 0, 0
  for i in range(N):
    if i in seen or not wall[i]:
      continue
    stack, n = [i], 0
    seen.add(i)
    while stack:
      j = stack.pop()
      n += 1
      for qx, qy in n4(j % W, j // W):
        q = qy * W + qx
        if 0 <= qx < W and 0 <= qy < 64 and q not in seen and wall[q]:
          seen.add(q)
          stack.append(q)
    sq, total = sq + n * n, total + n
  return sq / total if total else 0.0


def class_bitsets(grid):
  """(valid bitset, [bitset per class]) of a class grid as Python ints, for fast pairwise comparison."""
  valid, per = 0, [0] * 5
  for i, c in enumerate(grid):
    if c >= 0:
      valid |= 1 << i
      per[c] |= 1 << i
  return valid, per


def similarity(a, b):
  """Fraction of cells with equal terrain class among the cells unmasked in both (bitsets from class_bitsets)."""
  both = (a[0] & b[0]).bit_count()
  return sum((x & y).bit_count() for x, y in zip(a[1], b[1])) / both if both else 0.0


def pairwise_similarity(bitsets):
  """{(seed_a, seed_b): similarity} for every pair of {seed: bitsets}, a < b."""
  seeds = sorted(bitsets)
  return {(a, b): similarity(bitsets[a], bitsets[b]) for i, a in enumerate(seeds) for b in seeds[i + 1:]}


# ---- per-map statistics
def marker_counts(raw):
  return {f"0x{v:02X}": sum(1 for t in raw if t == v) for v in sorted(MARKERS + (SIGN,))}


def valley_identical(ctx, raw):
  """True if every byte (bit 7 included) of the King's valley and its walls equals the original Continentia's."""
  return all(raw[i] == ctx.orig.raw[0][i] for i in ctx.valley)


def map_stats(ctx, raw, k):
  """Numbers for the report, one map: terrain mix, markers, foot paths, boat need, flying need, bridges, valley."""
  grid = ctx.classes(k, raw)
  ps = path_stats(ctx, raw, k)
  allp = ps["towns"] + ps["castles"]
  unreach, _ = Checker(ctx.maps_with(k, raw), ctx.tables, ctx.rules).unreachable()
  need_flying = sum(len(p) for by in unreach.get(k, {}).values() for p in by)
  return {"mix": class_fractions(grid), "markers": marker_counts(raw), "start": ps["start"],
          "path_mean": sum(allp) / len(allp) if allp else 0.0, "path_min": min(allp, default=0), "path_max": max(allp, default=0),
          "town_mean": sum(ps["towns"]) / len(ps["towns"]) if ps["towns"] else 0.0,
          "castle_mean": sum(ps["castles"]) / len(ps["castles"]) if ps["castles"] else 0.0,
          "targets": len(allp) + ps["boat"], "boat": ps["boat"], "need_flying_tiles": need_flying,
          "bridge_tiles": sum(1 for t in raw if t & 0x7F in (8, 9)), "valley_identical": valley_identical(ctx, raw) if k == 0 else None,
          "coast": coast_length(raw), "walls": wall_pieces(raw), **land_pieces(raw)}


def land_pieces(raw):
  """Number of 4-connected land pieces (every non-water tile) and the largest one's share of the land."""
  land = [not (0x14 <= (v & 0x7F) <= 0x20) for v in raw]
  seen, sizes = set(), []
  for i in range(N):
    if i in seen or not land[i]:
      continue
    stack, n = [i], 0
    seen.add(i)
    while stack:
      j = stack.pop()
      n += 1
      for qx, qy in n4(j % W, j // W):
        q = qy * W + qx
        if 0 <= qx < W and 0 <= qy < 64 and q not in seen and land[q]:
          seen.add(q)
          stack.append(q)
    sizes.append(n)
  return {"islands": len(sizes), "main": max(sizes) / sum(sizes) if sizes else 0.0}


def spread(values):
  """(mean, min, max) of a list, zeros for an empty one."""
  return (statistics.fmean(values), min(values), max(values)) if values else (0.0, 0.0, 0.0)


def fmt3(values, digits=1):
  m, lo, hi = spread(values)
  return f"{m:.{digits}f} / {lo:.{digits}f} / {hi:.{digits}f}"


# ---- the pool on disk
def pool_path(name):
  return Path(POOL_DIR) / name


def meta_path(name):
  return pool_path(name) / "meta.json"


def load_meta(name):
  """{"continent": name, "seeds": {str(seed): record}} (empty structure if none yet)."""
  p = meta_path(name)
  if p.exists():
    return json.loads(p.read_text())
  return {"continent": name, "seeds": {}}


def save_meta(name, meta):
  """Atomic write of meta.json."""
  p = meta_path(name)
  p.parent.mkdir(parents=True, exist_ok=True)
  tmp = p.with_suffix(".tmp")
  tmp.write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n")
  os.replace(tmp, p)


def passing(meta):
  """Seeds (ints, sorted) that passed the checker."""
  return sorted(int(s) for s, r in meta["seeds"].items() if r.get("passed"))


def toured_ok(meta):
  """Seeds that passed the checker and whose recorded tour passed on the current map digest."""
  return sorted(int(s) for s, r in meta["seeds"].items()
                if r.get("passed") and r.get("tour", {}).get("ok") and r["tour"].get("digest") == r.get("digest"))


def completed_ok(meta):
  """Seeds that passed the checker and whose recorded completion run (tools/completion/batch.py, stage full) passed on the current
  map digest. ERROR results (harness/emulator trouble) never count as a pass."""
  return sorted(int(s) for s, r in meta["seeds"].items()
                if r.get("passed") and r.get("completion", {}).get("ok") and r["completion"].get("digest") == r.get("digest"))


def selectable(meta, completion=True):
  """Seeds eligible for `select`: checker AND tour (current digest) AND, unless `completion` is False, the completion run."""
  seeds = set(toured_ok(meta))
  return sorted(seeds & set(completed_ok(meta)) if completion else seeds)


COMPLETION_COLUMNS = ["rom", "sha1", "result", "reason", "frames", "seconds", "dir"]


def parse_completion_tsv(text, name):
  """Rows of a tools/completion/batch.py TSV -> {seed: row dict} for ROMs named NAME-sN.md (last row of a ROM wins; other ROMs and
  malformed lines are ignored). Raises ValueError if the header is not the one this parser knows."""
  lines = [l for l in text.splitlines() if l.strip()]
  if not lines:
    return {}
  if lines[0].split("\t") != COMPLETION_COLUMNS:
    raise ValueError(f"unexpected completion TSV header: {lines[0][:80]!r}")
  out = {}
  for l in lines[1:]:
    f = l.split("\t")
    if len(f) < len(COMPLETION_COLUMNS):
      f += [""] * (len(COMPLETION_COLUMNS) - len(f))
    row = dict(zip(COMPLETION_COLUMNS, f))
    m = re.fullmatch(rf"{re.escape(name)}-s(\d+)\.md", Path(row["rom"]).name)
    if m:
      out[int(m.group(1))] = row
  return out


def completion_record(row, digest, retried=False):
  """meta.json `completion` record from one TSV row: ok (PASS), result (PASS/FAIL/ERROR), reason, digest (of the map), frames, seconds."""
  num = lambda v, conv: conv(v) if str(v).strip() not in ("", "None") else None   # noqa: E731
  rec = {"ok": row["result"] == "PASS", "result": row["result"], "reason": row.get("reason", ""), "digest": digest,
         "frames": num(row.get("frames", ""), int), "seconds": num(row.get("seconds", ""), float), "dir": row.get("dir", "")}
  if retried:
    rec["retried"] = True
  return rec


def load_pool_map(name, seed):
  return (pool_path(name) / "all" / f"s{seed}.bin").read_bytes()


def parse_seeds(text):
  """'1:100' (inclusive), '5', '1,4,10:12' -> sorted list of ints."""
  out = set()
  for part in text.split(","):
    if ":" in part:
      a, b = part.split(":")
      out.update(range(int(a), int(b) + 1))
    elif part.strip():
      out.add(int(part))
  return sorted(out)


def compute_vectors(ctx, name, seeds):
  """{seed: vector} for seeds of the pool (maps read from build/pool/NAME/all)."""
  k = continent_index(name)
  return vectorize({s: feature_groups(ctx, load_pool_map(name, s), k) for s in seeds})


def select(ctx, name, seeds, n):
  """Pick `n` of `seeds`: {"seeds": [...], "dist": [...], "candidates": len(seeds)}."""
  vec = compute_vectors(ctx, name, seeds)
  picked, dists = farthest_point(vec, n)
  return {"continent": name, "n": len(picked), "candidates": len(seeds), "seeds": picked, "min_dist": [round(d, 4) for d in dists]}


# ---- report
def percentile(values, q):
  """Nearest-rank percentile (q in 0..100) of a list; 0 for an empty one."""
  if not values:
    return 0.0
  v = sorted(values)
  return v[min(len(v) - 1, max(0, math.ceil(q / 100 * len(v)) - 1))]


NOTES = {   # per-continent notes in the report: documented exceptions and open follow-ups
  "archipelia": [
    "- **Exception (Archipelia only): wall-piece floor 0.25x, not 0.5x.** The P3 gate asks every continent's picks for a",
    "  mean wall-piece size of at least half the original's (`tools/gate_p3.py` WALL_FLOOR). Archipelia's floor is the share",
    "  its picks reach instead: 134 against the original's 529. The 20 picks are the seeds with the largest wall pieces",
    "  among those of 120 that passed when looked at. The measurement is the same as on the other continents.",
    "  Reason: the corridors between the sites on the main island cut its walls apart. A coast ring the network hangs off",
    "  (`SHORE`), plugs that join wall pieces and seal unused coast (`JOIN_WALLS = \"sea\"`) and a shape-repair penalty",
    "  on opening wall bridges (`BRIDGE`) measured only about 2x (old picks 58).",
    "- **Looked at:** every seed down to the 20th pick by wall-piece size; 20 were rejected on sight: outer islands of open",
    "  grass with wall crumbs and spots on them, castles in the open, or a fragmented main island. Kept as borderline: seeds",
    "  30, 32 and 56 (mountain crumbs on the narrow west strip, the other islands solid). The picks still have more small",
    "  wall bits (6 tiles or less) than the original: about 7-18 against 5.",
    "- **Possible follow-up:** a network whose corridors leave the coast in dead ends",
    "  into the main island, so its walls stay one piece like the original's.",
  ],
}


def continent_report(ctx, name, picks, meta, info=None):
  """Markdown lines for one continent: pool pass rates and timings, picks vs the original (aggregates only), similarity."""
  k = continent_index(name)
  recs = meta["seeds"]
  gen_all = list(recs.values())
  passed = [r for r in gen_all if r.get("passed")]
  toured = [r for r in passed if "tour" in r]
  tour_ok = [r for r in toured if r["tour"].get("ok")]
  L = [f"## {offsets.CONTINENTS[k]}", ""]
  L.append(f"- Generation: {len(passed)} of {len(gen_all)} seeds pass the checker"
           + (f" ({100 * len(passed) / len(gen_all):.1f}%)" if gen_all else "")
           + f"; checker failures by code: {_codes(gen_all) or 'none'}.")
  if passed:
    att = [r["attempts"] for r in passed if r.get("attempts") is not None]
    L.append(f"- Generator attempts per passing seed (mean / min / max): {fmt3(att, 2)}.")
  L.append(f"- Tour bot: {len(tour_ok)} of {len(toured)} toured passing seeds pass"
           + (f" ({100 * len(tour_ok) / len(toured):.1f}%)." if toured else "; no tours yet."))
  L += completion_lines(passed)
  if toured:
    L.append(f"- Tour targets per run (mean): {statistics.fmean(r['tour']['targets'] for r in toured):.1f} walked, "
             f"{statistics.fmean(r['tour']['skipped_boat'] for r in toured):.1f} skipped as boat-only, "
             f"{statistics.fmean(r['tour']['skipped_events'] for r in toured):.1f} skipped as blocked by events.")
  if not picks:
    return L + ["", "No picks yet (run `tools/pool.py select`).", ""]
  stats = {s: map_stats(ctx, load_pool_map(name, s), k) for s in picks}
  orig = map_stats(ctx, ctx.orig.raw[k], k)
  filters = info.get('filters', 'checker and tour') if info else 'checker and tour'
  how = ("" if "largest wall" in filters or "greedily" in filters
         else f"farthest-point selection among {info.get('candidates', '?') if info else '?'} that pass ")
  L += [f"- Picks: {len(picks)} seeds, {how or 'chosen from the seeds that pass '}{filters}.", *NOTES.get(name, []), "",
        "| Statistic | Original | Picks mean / min / max |", "|---|---|---|"]
  for i, c in enumerate(CLASSES):
    L.append(f"| terrain {c} (share of terrain cells, sites masked) | {100 * orig['mix'][i]:.1f}% | "
             + " / ".join(f"{100 * v:.1f}%" for v in spread([s['mix'][i] for s in stats.values()])) + " |")
  rows = [("coast length (water/land edges)", "coast", 0), ("foot steps from the start to a town or castle gate, per-map mean", "path_mean", 1),
          ("  towns only", "town_mean", 1), ("  castle gates only", "castle_mean", 1), ("longest foot path from the start", "path_max", 0),
          ("targets (towns + castle gates) needing a boat", "boat", 1), ("required tiles outside the strict model (flying needed)", "need_flying_tiles", 1),
          ("bridge tiles", "bridge_tiles", 1), ("wall pieces: tile-weighted mean size (woods and mountains, 4-connected)", "walls", 0),
          ("land pieces (islands)", "islands", 1), ("largest land piece, share of the land", "main", 2)]
  for label, key, dig in rows:
    L.append(f"| {label} | {orig[key]:.{dig}f} | {fmt3([s[key] for s in stats.values()], dig)} |")
  same = sum(1 for s in stats.values() if s["markers"] == orig["markers"])
  L.append(f"| marker counts {'/'.join(orig['markers'])} equal to the original | {'/'.join(f'{v}' for v in orig['markers'].values())} | "
           f"{same} of {len(stats)} picks equal |")
  start = {str(s["start"]) for s in stats.values()}
  L.append(f"| tour start tile | {orig['start']} | {', '.join(sorted(start))} |")
  if k == 0:
    L.append(f"| King's valley bytes identical | yes | {sum(1 for s in stats.values() if s['valley_identical'])} of {len(stats)} picks |")
  masked = ctx.mask(k)
  bits = {s: class_bitsets(class_grid(load_pool_map(name, s), masked)) for s in picks}
  pairs = pairwise_similarity(bits)
  sims = list(pairs.values())
  ob = class_bitsets(class_grid(ctx.orig.raw[k], masked))
  to_orig = [similarity(b, ob) for b in bits.values()]
  L += ["", "Similarity = fraction of equal terrain-class cells with the site tiles masked"
        + (" (the King's valley too)" if k == 0 else "") + ".", ""]
  if sims:
    top = sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    L += [f"- Between picks ({len(sims)} pairs): mean {statistics.fmean(sims):.3f}, median {statistics.median(sims):.3f}, max {max(sims):.3f}.",
          "- Five most similar pairs (seed, seed, similarity): " + "; ".join(f"{a}-{b} {v:.3f}" for (a, b), v in top) + "."]
  L.append(f"- Each pick against the original map: mean {statistics.fmean(to_orig):.3f}, max {max(to_orig):.3f}.")
  return L + [""]


def completion_lines(passed):
  """Report lines about the completion runs of the checker-passing seeds: pass rate, seconds, failure reasons, ERROR count."""
  ran = [r["completion"] for r in passed if "completion" in r]
  if not ran:
    return ["- Completion run: none yet (run `tools/pool.py complete`)."]
  ok = [c for c in ran if c["ok"]]
  err = [c for c in ran if c["result"] == "ERROR"]
  L = [f"- Completion run (all villains, artifacts, sceptre): {len(ok)} of {len(ran)} run seeds pass ({100 * len(ok) / len(ran):.1f}%), "
       f"{len(err)} harness ERROR (wall-clock times are not reported: they would make the report change on every rerun)."]
  reasons = {}
  for c in ran:
    if not c["ok"]:
      key = f"{c['result']}: {c.get('reason', '')[:90]}"
      reasons[key] = reasons.get(key, 0) + 1
  if reasons:
    L.append("- Completion failures by reason: " + "; ".join(f"{k} x{n}" for k, n in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))) + ".")
  return L


def _codes(recs):
  codes = {}
  for r in recs:
    if not r.get("passed"):
      for c in r.get("codes") or ["GENERATOR"]:
        codes[c] = codes.get(c, 0) + 1
  return ", ".join(f"{c} x{n}" for c, n in sorted(codes.items()))


def report_markdown(ctx, names):
  """The whole report as one markdown string; picks come from build/pool/NAME/pick.json, the pool from meta.json."""
  L = ["# P3 pool report", "",
       "Generated by `tools/pool.py report` from `build/pool/NAME/{meta,pick}.json` and the pool maps. Aggregate numbers only (no map data).",
       "Terrain shares are over the cells that are not fixed sites; `/` columns are mean / min / max.", ""]
  for name in names:
    pick_file = pool_path(name) / "pick.json"
    info = json.loads(pick_file.read_text()) if pick_file.exists() else {}
    L += continent_report(ctx, name, info.get("seeds", []), load_meta(name), info)
  return "\n".join(L).rstrip() + "\n"
