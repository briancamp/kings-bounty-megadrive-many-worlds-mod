#!/usr/bin/env python3
"""Tour bot (P1, docs/qa-strategy.md Layer 3): walk the real game to every town and castle gate and check it agrees.

  tools/tour.py --maps SRC [--plan-from SRC2] [--name NAME] [--repeat N] [--continent C]
  tools/tour.py --rom ROM --plan-from SRC2 [--name NAME] [--repeat N] [--continent C]

SRC = `orig` (the original ROM's maps), a folder with continentia.bin/forestria.bin/archipelia.bin/saharia.bin, or a
ROM image path. The ROM under test = original ROM + base patches + the SRC maps written at 0x1AA8E, built to
build/tour/NAME.md (the original is only read). Routes are planned on --plan-from (default SRC) with the checker's
foot model (4-connected moves through quiet tiles, from the King's start (11,5) on Continentia) to every town square
(0x0A) and castle gate (0x05, entered from the tile below it, moving north; the King's castle included) reachable that way,
then executed in MAME with real joypad input (harness `walkx` segments). The game must agree for every target:
  - the hero reaches the target tile (else FAIL: WALK-TIMEOUT / stuck, with expected and actual position),
  - the right handler runs (Town 0xAE1E for towns, CastleDoor 0xC318 for gates; hits.lua, one tag per target) and no other
    event handler does, and the overworld flag $FFE472 goes to 0 (an event screen is open).
--rom PATH runs an existing ROM as is (e.g. build/gen-slot1.md, the generated maps in pool slot 1; the original is never
modified; no maps are written) and records its SHA-1; --plan-from then supplies the maps for planning (a folder, `orig`, or a
ROM image, `ROM@N` = pool slot N of a 4 MB selector ROM, e.g. build/gen-slot1.md@1).
--continent C (default 0 = the King's start (11,5) on Continentia, King's castle included) tours continent C: the hero is
teleported (harness `teleport X Y C`) to a land start tile the planner picks deterministically (start_tile): the land tile next to
the water body that holds the continent's arrival tile (tables CONTINENT_ENTRY_X/Y; the game arrives there by boat), namely a
quiet foot-walkable tile 4-adjacent to the water tile nearest (by sailing steps) to the arrival tile, lowest y then x; if there is
none, the first Town Gate landing (plain grass) of the continent. Targets = every town square and castle gate of C inside the
checker's foot flood (kb/mapcheck.py Checker.foot) from that start. A target outside the flood is listed `SKIPPED (boat)`; one
inside the flood but with no route over quiet tiles (signs, chests in the way) is listed `SKIPPED (events)`: neither is dropped
silently. The game must agree for every non-skipped target (a route the checker allows but the game blocks fails the tour).
Calibration: plan from `orig`, run on maps with a walled-in town -> FAIL; unbroken maps -> PASS.
Boats (P3, docs/notes/p3-tour-boat.md; `--boats` is the default, `--no-boats` gives the behaviour above with boat targets skipped): targets
outside the foot flood are planned by boat_search (the checker's R09 reach model as a route: walk to a town square, rent a boat in the Town
screen, board at the dock BOAT_X/Y, sail, land on a quiet tile, walk on; signs and chests are crossed when they enclose a target) and executed
with the same joypad `walkx` runs. A target no route reaches is `unreachable`: the tour FAILS. Summary: targets on foot / by boat / failed / skipped.
--repeat 2 runs everything twice and compares result.json (minus wall-clock) and the final RAM dump's SHA-1.

Test-only helpers (RAM writes from the Lua harness, never shipped): all 160 monster slots emptied (no battle), gold raised,
days left reset before every segment (the end-of-week popup would block the hero).
Determinism: MAME replays identical input on the same ROM byte for byte (tested: --repeat 2 compares result.json, minus wall-clock,
and the SHA-1 of the final RAM dump). tools/golden.py's timing pins (tests/mame/golden.lua) are NOT used: they make the game hang
in the Town screen (Random never changes, so a loop that waits for a new value never ends), and they are only needed to
compare different ROMs (golden equivalence), not to rerun the same one. Details of a run: build/tour/NAME/
(result.json, tour.steps, mame.log, hits.tsv, final.bin RAM dump, one snapshot per target).
Output: at most ~20 lines. Exit status 0 = pass, 1 = fail.
"""

import argparse
import hashlib
import heapq
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kb import offsets  # noqa: E402
from kb.mapcheck import START, Checker, MapSet, Tables, n4  # noqa: E402
from kb.patches import BASE_PATCHES  # noqa: E402
from kb.rom import Rom  # noqa: E402

OUT = ROOT / "build/tour"
CONTINENT = 0
QUIET = {0x00, 0x01, 0x08, 0x09} | set(range(0x2E, 0x3B))   # foot-walkable tiles that trigger nothing (docs/engine.md, Events)
SPOT = 0x11      # army spot: walkable once its monster slot is empty (test helper); used only when no quiet route exists
SPOT_COST = 50
TOWN, GATE = 0x0A, 0x05
DIRS = {"Right": (1, 0), "Left": (-1, 0), "Up": (0, 1), "Down": (0, -1)}   # Up = y + 1 (row 0 is the bottom)
HANDLERS = {"Events": 0xA014, "Sign": 0xA520, "Chest": 0xA678, "Town": 0xAE1E, "Gen": 0xB9C2, "CastleDoor": 0xC318,
            "Artifact": 0xD8FE, "Sailnext": 0xDFE4, "Battle": 0xE1A4}   # Events runs on every step: not a screen
SCREENS = {n for n in HANDLERS if n != "Events"}
WANT = {TOWN: "Town", GATE: "CastleDoor"}
FRAMES_PER_TILE = 40      # walk segment timeout per tile: generous (measured speed is far below this), plus a fixed margin
DESERT_FRAMES_PER_TILE = 90   # desert (0x2E-0x3A) is slower: measured about 47 frames per tile on Saharia
SEG_MARGIN = 90
MAME_TIMEOUT = 900        # wall-clock seconds for one run (a tour takes ~5)
GOLD = 1000000                 # test-only helper: plenty of gold (u32 at $FFFF50)
# Days left, poked before every walk segment (the "Week of ..." popup blocks walking). The day tick (0x4572-0x4616: step counter
# $FFE854 counts 40 down, then days left is decremented) shows the popup when days % 5 == 0, tested frames AFTER the decrement.
# Two ways to hit it (P3: 17 of 200 Saharia seeds failed the tour): (1) the Lua poke lands between decrement and test, and a
# poked multiple of 5 opens the popup (seeds 97 and 106, one-step walk to town-7-3, depending only on the counter's phase);
# (2) a long run uses up the days: the counter drops about 4 per desert tile and 1.5 per other tile (measured), so 44 desert
# tiles are 4 ticks, 55 are 5 and the popup opens at 7000 - 5. So DAYS is 4 mod 5 (the poked value and the first 3 ticks are never
# multiples of 5) and `segments` cuts a straight run into chunks of at most CHUNK_COUNTS counter counts (<= 3 ticks; a pause
# between chunks is like a turn); every chunk starts with a fresh poke.
DAYS = 7004
CHUNK_COUNTS = 80          # step-counter counts per walk chunk (estimate: desert 4 per tile, others 2: above the measured rates)
DESERT_COUNTS, OTHER_COUNTS = 4, 2
# Hero sub-tile position (docs: Events 0xA014 reads $FFE804 = x phase 0-5, $FFE806 = y phase 0-4, 3 and 2 = tile centre): the
# committed tile changes at the tile edge, and a tile event fires only while the hero is inside the tile (x phase 1-4 and
# y phase 1-3). Releasing the key at the moment the tile changes leaves the hero on the edge, so the next perpendicular segment or
# the town square would never see an event. Every segment therefore keeps the key down 12 more frames (half a tile, to the
# centre), the final one 40 (a tile event starts and its screen opens).
TURN_EXTRA, FINAL_EXTRA = 12, 40
MONSTER_X, MONSTER_BYTES = 0xFFF14E, 160
# Boat mode (docs/notes/p3-tour-boat.md). A route's legs: foot segments, "rent" (the hero enters a town square, the Town screen opens,
# menu line RENT_LINE = "Rent boat", the boat appears at the town's dock BOAT_X/Y), board (step from land onto the dock tile), sail
# (water tiles 0x14-0x20 and bridges), land (step onto a quiet foot tile; the boat stays), then foot segments again.
RENT_LINE = 1
BOAT_STEP, BOAT_TURN, BOAT_RENT, BOAT_SPOT, BOAT_EVENT = 100, 1, 3000, 5000, 2000   # planner costs: a step, a turn, a rental, a spot, an event
EVENT_TILES = {0x10: "sign", 0x0B: "chest"}   # crossed (a screen opens, B closes it) only when nothing quiet leads on; some generated
                                               # maps enclose a gate or town behind them (the checker's reach model allows both)
RAM_TRAVEL_MODE, RAM_BOAT = offsets.RAM_TRAVEL_MODE, offsets.RAM_BOAT_CONTINENT


# ---- maps
def load_maps(src):
  """MapSet from `orig`, a folder of continent .bin files, or a ROM image path (`PATH@1` = pool slot 1 of a selector ROM)."""
  if isinstance(src, MapSet):
    return src
  if src == "orig":
    return MapSet.from_rom(bytes(Rom.load().data))
  slot = 0
  if re.search(r"@\d+$", str(src)):
    src, slot = str(src).rsplit("@", 1)
    slot = int(slot)
  p = Path(src)
  if p.is_dir():
    return MapSet.from_dir(p)
  if slot == 0:
    return MapSet.from_rom(p.read_bytes())
  if slot != 1:
    raise ValueError("only pool slots 0 and 1 exist (offsets.MAP_POOL_SLOT1)")
  return MapSet.from_rom(p.read_bytes(), offsets.MAP_POOL_SLOT1)


def build_rom(maps, name):
  """Original ROM + base patches + `maps` at 0x1AA8E -> build/tour/NAME.md (a new file; the original is only read)."""
  rom = Rom.load()
  for patch in BASE_PATCHES.values():
    patch(rom)
  for k, raw in enumerate(maps.raw):
    rom.data[offsets.MAP_ROM + k * offsets.MAP_SIZE: offsets.MAP_ROM + (k + 1) * offsets.MAP_SIZE] = raw
  rom.fix_checksum()
  path = OUT / f"{name}.md"
  rom.write(path)
  return path


# ---- planning
def plan_route(maps, target, k=CONTINENT, start=START):
  """Cheapest route (steps, then turns) from `start` to the tile `target` over quiet tiles; only the final step enters the
  target, from a quiet tile (a gate: from the tile below it, moving Up). Army spots (0x11) are crossed only when nothing
  else leads on (cost SPOT_COST each): the valley's exits are behind them, and the test helper empties every slot, so they
  trigger nothing (docs/engine.md, King's castle valley). Returns [(x, y)] or None."""
  tx, ty = target
  tile = lambda x, y: maps.tile(k, x, y)   # noqa: E731
  quiet = lambda x, y: 0 <= x < 64 and 0 <= y < 64 and (tile(x, y) in QUIET or tile(x, y) == SPOT)   # noqa: E731
  is_gate = tile(tx, ty) == GATE
  best, heap = {}, [(0, 0, start, None, None)]
  prev = {}
  while heap:
    steps, turns, pos, d, last = heapq.heappop(heap)
    if (pos, d) in best:
      continue
    best[(pos, d)] = (steps, turns)
    prev[(pos, d)] = last
    if pos == (tx, ty):
      path, state = [], (pos, d)
      while state is not None:
        path.append(state[0])
        state = prev[state]
      return path[::-1]
    for name, (dx, dy) in DIRS.items():
      q = (pos[0] + dx, pos[1] + dy)
      if q == (tx, ty):
        if pos != start and not quiet(*pos):
          continue
        if is_gate and name != "Up":
          continue
      elif not quiet(*q):
        continue
      heapq.heappush(heap, (steps + 1 + (SPOT_COST if tile(*q) == SPOT else 0), turns + (d is not None and d != name), q, name, (pos, d)))
  return None


def segments(path, cost=lambda x, y: FRAMES_PER_TILE, counts=lambda x, y: OTHER_COUNTS, max_counts=CHUNK_COUNTS):
  """Compress a path of tiles into [(direction, end_x, end_y, length, frames)] runs of the same direction; `frames` = the walk
  timeout budget of the run: cost(x, y) for every tile entered, plus SEG_MARGIN. A run is cut into chunks (each one a segment,
  so each gets a days poke) as soon as counts(x, y) summed over its tiles would pass max_counts (see CHUNK_COUNTS)."""
  out, used = [], 0
  for (x0, y0), (x1, y1) in zip(path, path[1:]):
    d = next(n for n, v in DIRS.items() if v == (x1 - x0, y1 - y0))
    used += counts(x1, y1)
    if out and out[-1][0] == d and used <= max_counts:
      out[-1] = (d, x1, y1, out[-1][3] + 1, out[-1][4] + cost(x1, y1))
    else:
      used = counts(x1, y1)
      out.append((d, x1, y1, 1, SEG_MARGIN + cost(x1, y1)))
  return out


def boat_search(maps, k, start, tables, checker, goals, loose=False):
  """Cheapest routes from `start` over quiet foot tiles AND boats (the checker's reach model, R09, as a route): Dijkstra over
  (tile, on foot / in the boat, the dock of the boat rented last, direction). Moves: foot over quiet tiles (army spots 0x11 cost
  extra: the test helper empties their slots); stepping on the town square of town i (its dock tile is water) opens the Town
  screen: renting makes the boat appear at dock i (a route may rent again: the earlier boat is dropped); from the town square or
  any land tile the dock is boarded by stepping onto it; the boat sails water and bridge tiles; landing = stepping onto a quiet
  foot tile (never onto a town, gate or event tile: boats trigger no events, so nothing would be tested). A goal (town square or
  castle gate, entered from a quiet tile, a gate moving Up) is only entered on foot. Signs and chests are crossed at a price
  (`event` row: the hero steps on, the Sign/Chest screen opens and is dismissed, the walk goes on).
  loose=True lets the hero cross every foot tile of the checker's model (signs, chests, dwellings): only used to tell 'a quiet route
  is missing' from 'no route at all'.
  goals: {(x, y)}. Returns {goal: [(x, y, act)]}, act in start|walk|event|rent|board|sail|land (a `rent` or `event` row is the town square or the sign/chest tile entered)."""
  tile = lambda x, y: maps.tile(k, x, y)   # noqa: E731
  inb = lambda x, y: 0 <= x < 64 and 0 <= y < 64   # noqa: E731
  quiet = lambda x, y: inb(x, y) and (tile(x, y) in QUIET or tile(x, y) == SPOT)   # noqa: E731
  if loose:
    quiet = lambda x, y: inb(x, y) and checker.foot(k, x, y) and tile(x, y) not in (TOWN, GATE)   # noqa: E731
  town_sq = {}   # town square -> dock, for the towns on k whose dock is water in these maps
  for i, (kk, x, y) in enumerate(tables.towns):
    if kk == k and tile(x, y) == TOWN and checker.sail(k, *tables.docks[i]):
      town_sq[(x, y)] = tables.docks[i]
  seq, heap, best, dist, prev, found = 0, [(0, 0, (start, 0, None, None))], {}, {}, {}, {}
  while heap:
    cost, _, state = heapq.heappop(heap)
    if state in best:
      continue
    best[state] = cost
    pos, boat, dock, d = state

    def push(c, nxt, act, state=state):
      nonlocal seq
      if nxt not in best and c < dist.get(nxt, 1 << 60):
        dist[nxt], prev[nxt] = c, (state, act)
        seq += 1
        heapq.heappush(heap, (c, seq, nxt))
    for name, (dx, dy) in DIRS.items():
      q = (pos[0] + dx, pos[1] + dy)
      if not inb(*q):
        continue
      c = cost + BOAT_STEP + (d is not None and d != name)
      if boat:
        if checker.sail(k, *q):
          push(c, (q, 1, None, name), "sail")
        elif quiet(*q) and tile(*q) != SPOT:
          push(c, (q, 0, None, name), "land")
        continue
      if not (quiet(*pos) or pos == start or (dock is not None and town_sq.get(pos) == dock) or tile(*pos) in EVENT_TILES):
        continue
      if tile(*q) in (TOWN, GATE):
        if tile(*q) == GATE and name != "Up":
          continue
        if q in goals and (q not in found or c < found[q][0]):
          found[q] = (c, state)
        if q in town_sq:   # the Town screen opens; rent a boat there
          push(c + BOAT_RENT, (q, 0, town_sq[q], name), "rent")
      elif dock is not None and q == dock and checker.sail(k, *q):
        push(c, (q, 1, None, name), "board")
      elif tile(*q) in EVENT_TILES and not loose:
        push(c + BOAT_EVENT, (q, 0, dock, name), "event")
      elif quiet(*q):
        push(c + (BOAT_SPOT if tile(*q) == SPOT else 0), (q, 0, dock, name), "walk")
  out = {}
  for g, (_, state) in found.items():
    rows = [(g[0], g[1], "walk")]
    while state in prev:
      rows.append((state[0][0], state[0][1], prev[state][1]))
      state = prev[state][0]
    rows.append((state[0][0], state[0][1], "start"))
    out[g] = rows[::-1]
  return out


def start_tile(maps, k, tables, checker):
  """Where the hero starts the tour of continent k. Continentia: the King's start. Other continents (the game arrives by boat at
  tables.arrival[k]): a quiet foot-walkable land tile 4-adjacent to the water tile nearest to the arrival tile (breadth-first over
  sailable water; ties: lowest y, then x). With no land next to the arrival water, the first Town Gate landing of the continent
  that is a quiet tile. Returns (x, y) or None."""
  if k == CONTINENT:
    return START
  ax, ay = tables.arrival[k]
  land = lambda x, y: checker.foot(k, x, y) and maps.tile(k, x, y) in QUIET   # noqa: E731
  layer, seen = [(ax, ay)], {(ax, ay)}
  while layer and checker.sail(k, ax, ay):
    cands = sorted({q for p in layer for q in n4(*p) if land(*q)}, key=lambda q: (q[1], q[0]))
    if cands:
      return cands[0]
    layer = sorted({q for p in layer for q in n4(*p) if q not in seen and checker.sail(k, *q)})
    seen.update(layer)
  for i, (kk, _, _) in enumerate(tables.towns):
    if kk == k and land(*tables.town_gates[i]):
      return tables.town_gates[i]
  return None


def foot_flood(checker, k, start):
  """Tiles the checker's foot model reaches from `start` on continent k (4-connected moves through foot-walkable tiles)."""
  seen, todo = {start}, [start]
  while todo:
    for q in n4(*todo.pop()):
      if q not in seen and checker.foot(k, *q):
        seen.add(q)
        todo.append(q)
  return seen


def tile_frames(tile):
  """Walk timeout budget in frames for entering a tile of this value."""
  return DESERT_FRAMES_PER_TILE if 0x2E <= tile <= 0x3A else FRAMES_PER_TILE


def tile_counts(tile):
  """Estimated step-counter counts used by entering a tile of this value (see CHUNK_COUNTS)."""
  return DESERT_COUNTS if 0x2E <= tile <= 0x3A else OTHER_COUNTS


def route_ops(maps, k, rows):
  """Rows of boat_search -> ops: ("seg", dir, x, y, length, frames, final) runs, ("rent", town name) after the segment that
  enters the town square and ("event", sign/chest name) after the one that enters such a tile. `final` = the run ends in a town square (rent) or the target: its key is held longer."""
  cost = lambda x, y: tile_frames(maps.tile(k, x, y))     # noqa: E731
  counts = lambda x, y: tile_counts(maps.tile(k, x, y))   # noqa: E731
  ops, chunk = [], [(rows[0][0], rows[0][1])]
  for n, (x, y, act) in enumerate(rows[1:], 1):
    chunk.append((x, y))
    if act in ("rent", "event") or n == len(rows) - 1:
      segs = segments(chunk, cost, counts)
      ops += [("seg", *sg, j == len(segs) - 1) for j, sg in enumerate(segs)]
      if act == "rent":
        ops.append(("rent", f"town-{x}-{y}"))
      elif act == "event":
        ops.append(("event", f"{EVENT_TILES[maps.tile(k, x, y)]}-{x}-{y}"))
      chunk = [(x, y)]
  return ops


def plan(maps, k=CONTINENT, start=None, tables=None, boats=False):
  """Targets on `maps`: every town square and castle gate of continent k inside the checker's foot flood from `start` (default:
  start_tile). Returns (targets, skipped): skipped = [{kind, x, y, name, why}], why = 'boat' (outside the flood) or 'events'
  (inside it, but no route over quiet tiles). With boats=True the targets outside the foot route are planned by boat_search
  (target 'via': 'boat', with 'ops' = foot runs, rentals, boarding, sailing, landing); what no route reaches is 'events' when a route
  exists that crosses signs, chests or dwellings (boat_search loose), else 'unreachable' (a failure of the tour: no route on foot
  or by boat, as in the checker's reach model R09 started from the tour's start)."""
  tables = tables or Tables(Rom.load().original)
  checker = Checker(maps, tables)
  start = start or start_tile(maps, k, tables, checker)
  if start is None:
    return [], []
  flood = foot_flood(checker, k, start)
  targets, skipped = [], []
  for kind, value in (("gate", GATE), ("town", TOWN)):
    for i, v in enumerate(maps.norm[k]):
      if v != value:
        continue
      x, y = i % 64, i // 64
      route = plan_route(maps, (x, y), k, start) if (x, y) in flood else None
      if route is None:
        skipped.append({"kind": kind, "x": x, "y": y, "name": f"{kind}-{x}-{y}", "why": "events" if (x, y) in flood else "boat",
                        "tile": value})
      else:
        targets.append({"kind": kind, "x": x, "y": y, "name": f"{kind}-{x}-{y}", "steps": len(route) - 1, "via": "foot",
                        "segments": segments(route, lambda x, y: tile_frames(maps.tile(k, x, y)), lambda x, y: tile_counts(maps.tile(k, x, y))),
                        "tile": value})
  if boats and skipped:
    routes = boat_search(maps, k, start, tables, checker, {(s["x"], s["y"]) for s in skipped})
    open_ = boat_search(maps, k, start, tables, checker, {(s["x"], s["y"]) for s in skipped if (s["x"], s["y"]) not in routes}, True)
    left = []
    for s in skipped:
      rows = routes.get((s["x"], s["y"]))
      if rows is None:
        left.append(dict(s, why="events" if (s["x"], s["y"]) in open_ else "unreachable"))
        continue
      ops = route_ops(maps, k, rows)
      targets.append({"kind": s["kind"], "x": s["x"], "y": s["y"], "name": s["name"], "steps": len(rows) - 1, "via": "boat" if any(r[2] == "sail" for r in rows) else "foot",
                      "segments": [o[1:6] for o in ops if o[0] == "seg"], "ops": ops, "tile": s["tile"],
                      "rents": [o[1] for o in ops if o[0] == "rent"], "events": [o[1] for o in ops if o[0] == "event"],
                      "sail_steps": sum(r[2] == "sail" for r in rows)})
    skipped = left
  for s in skipped:
    s.pop("tile", None)
  return targets, skipped


# ---- step file
def boat_lines(ops):
  """Step lines of a boat route: walkx per run (a fresh days poke before each), and per rental the Town screen sequence: wait for
  the screen, put the menu cursor on the Rent boat line (read off the screen), A, peek the boat RAM (continent, x, y), leave."""
  L = []
  for op in ops:
    if op[0] == "seg":
      _, d, x, y, length, frames, final = op
      L += [f"poke16 {offsets.RAM_DAYS_LEFT:X} {DAYS:X}", f"walkx {d} {x} {y} {frames} {FINAL_EXTRA if final else TURN_EXTRA}"]
    elif op[0] == "event":
      L += [f"# cross {op[1]}: its screen opens, B closes it", "trywait8 FFE472 0 150", "wait 30", "dismiss", "wait 10"]
    else:
      L += [f"# rent a boat at {op[1]}", "trywait8 FFE472 0 150", "wait 60", f"townselect {RENT_LINE}", "wait 90",
            f"peek8 {RAM_BOAT:X}", f"peek8 {offsets.RAM_BOAT_X:X}", f"peek8 {offsets.RAM_BOAT_Y:X}", "dismiss", "wait 10"]
  return L


def steps_text(targets, name, final_dump, continent=CONTINENT, start=START):
  """The step file: boot, test helpers, then one tagged route per target, then a final RAM dump."""
  L = [f"# tour bot {name}: generated by tools/tour.py", f"include {ROOT}/tests/mame/tour/boot.steps",
       "tag helpers", f"fill8 {MONSTER_X:X} {MONSTER_BYTES} 7F        # no wandering armies, no battles",
       f"poke32 {offsets.RAM_GOLD:X} {GOLD:X}", "wait 10"]
  for n, t in enumerate(targets):
    tag = f"t{n:02d}"
    L += [f"# {t['name']}: {t['steps']} steps in {len(t['segments'])} segments" + (f", rents {t['rents']}, crosses {t['events']}" if "ops" in t else ""),
          f"tag {tag}", "routereset"]
    if "ops" in t:   # test helper: no boat exists yet and the hero is on foot, whatever the previous target left
      L += [f"poke8 {RAM_TRAVEL_MODE:X} 0", f"poke8 {RAM_BOAT:X} FF"]
      for ev in t.get("events", []):   # an earlier target emptied the chest (0x0B -> 0x00 in the map RAM): put it back
        kind, x, y = ev.split("-")
        if kind == "chest":
          L.append(f"poke8 {offsets.MAP_RAM + continent * 0x1000 + int(y) * 64 + int(x):X} 0B")
    L += [f"teleport {start[0]} {start[1]} {continent}", "wait 20"]
    segs = t["segments"]
    if "ops" in t:
      L += boat_lines(t["ops"])
    for j, (d, x, y, length, frames) in enumerate(segs if "ops" not in t else []):
      last = j == len(segs) - 1
      L.append(f"poke16 {offsets.RAM_DAYS_LEFT:X} {DAYS:X}")
      L.append(f"walkx {d} {x} {y} {frames} {FINAL_EXTRA if last else TURN_EXTRA}")
    L += ["trywait8 FFE472 0 150", f"peek8 {offsets.RAM_HERO_X:X}", f"peek8 {offsets.RAM_HERO_Y:X}",
          f"peek8 {offsets.RAM_CONTINENT:X}", f"peek8 {offsets.RAM_OVERWORLD:X}", f"peek16 {offsets.RAM_DAYS_LEFT:X}"]
    if "ops" in t:
      L.append(f"peek8 {RAM_TRAVEL_MODE:X}")
    L += [f"snap tour-{name}-{tag}", "dismiss", "wait 10"]
  L += ["tag done", f"dumpram ../tour/{final_dump}", "exit"]
  return "\n".join(L) + "\n"


# ---- running MAME
def run_mame(rom, step_file, out_dir, tag):
  """Run the step file headless (pinned timing, hit logger); returns (log text, hits rows)."""
  out_dir.mkdir(parents=True, exist_ok=True)
  watch = out_dir / "hits-watch.txt"
  watch.write_text("".join(f"{a:06X} {n}\n" for n, a in HANDLERS.items()))
  env = dict(os.environ, KB_STEPS=str(step_file), KB_TRACE_NAME="hits", KB_TRACE_DIR=str(out_dir), KB_HITS_NONE="1",
             KB_HITS_FILE=str(watch), KB_EXTRA=f"{ROOT}/tests/mame/hits.lua:{ROOT}/tests/mame/tour/ops.lua")
  cmd = [str(ROOT / "tools/mame-headless.sh"), str(rom), "3600", str(ROOT / "tests/mame/harness.lua"), "-debug", "-debugger", "none"]
  try:
    p = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=MAME_TIMEOUT)
    text, rc = p.stdout + p.stderr, p.returncode
  except subprocess.TimeoutExpired as e:   # MAME hung: keep what it printed
    text, rc = (e.stdout or b"").decode(errors="replace") + "\nMAME-HUNG killed after %d s\n" % MAME_TIMEOUT, -9
  log = "\n".join(l for l in text.splitlines() if not l.startswith("MAME debugger"))
  (out_dir / "mame.log").write_text(log + "\n")
  hits = []
  hf = out_dir / "hits.hits.tsv"
  if hf.exists():
    hf.replace(out_dir / "hits.tsv")
  if (out_dir / "hits.tsv").exists():
    hits = [l.split("\t") for l in (out_dir / "hits.tsv").read_text().splitlines()[1:]]
  return log, hits, rc


def keep_snaps(name, out_dir):
  """Move the run's snapshots from MAME's shared snap folder into out_dir."""
  snap = ROOT / "build/mame/snap"
  for f in snap.glob(f"tour-{name}-t*.png"):
    shutil.move(str(f), out_dir / f.name.replace(f"tour-{name}-", ""))


# ---- judging
def parse_log(log):
  """Per tag: {'peek': {addr: value}, 'lines': [...]}."""
  tags, cur = {}, None
  for line in log.splitlines():
    f = line.split("\t")
    if f[0] == "tag" and len(f) > 1:
      cur = tags.setdefault(f[1], {"peek": {}, "lines": []})
    elif cur is not None:
      if f[0].startswith("peek") and len(f) >= 4:
        cur["peek"][f[1]] = int(f[3])
        if f[1] in (f"{RAM_BOAT:X}", f"{offsets.RAM_BOAT_X:X}", f"{offsets.RAM_BOAT_Y:X}"):   # one triple per rental, in order
          cur.setdefault("boat", []).append((f[1], int(f[3])))
      elif line.startswith(("WALK-TIMEOUT", "TRYWAIT-TIMEOUT", "DISMISS-FAILED", "WALKX-SKIP", "TOWNSELECT")):
        cur["lines"].append(line)
  return tags


def judge(target, n, tags, hits, continent=CONTINENT):
  """Verdict for one target: {'status': 'PASS'|'FAIL', 'reason': str, actual state}."""
  tag = f"t{n:02d}"
  info = tags.get(tag, {"peek": {}, "lines": []})
  pk = info["peek"]
  actual = {"x": pk.get("FFE800"), "y": pk.get("FFE802"), "continent": pk.get("FFE7FA"), "overworld": pk.get("FFE472"),
            "days_left": pk.get("FFFF3C")}
  ran = sorted({r[3] for r in hits if r[0] == tag and r[3] in SCREENS})
  want = WANT[target["tile"]]
  expect = f"{want} at ({target['x']},{target['y']})"
  where = f"hero at ({actual['x']},{actual['y']})"
  res = {"name": target["name"], "kind": target["kind"], "x": target["x"], "y": target["y"], "steps": target["steps"],
         "via": target.get("via", "foot"), "expected": expect, "actual": actual, "screens": ran}
  walk = [l for l in info["lines"] if l.startswith("WALK-TIMEOUT")]
  rents = [v for a, v in info.get("boat", []) if a == f"{RAM_BOAT:X}"]
  if "ops" in target:
    res["rents"], res["events"] = target.get("rents", []), target.get("events", [])
    res["boat_ram"] = [list(p) for p in info.get("boat", [])]
    actual["travel_mode"] = pk.get(f"{RAM_TRAVEL_MODE:X}")
  if any(v != continent for v in rents) or any(l.startswith("TOWNSELECT-FAILED") for l in info["lines"]):
    reason = (f"{target['name']}: RENT-FAILED, no boat after the rental at {', '.join(target.get('rents', []))} "
              f"(boat continent RAM {rents}, {[l for l in info['lines'] if l.startswith('TOWNSELECT-FAILED')]}); {where}")
  elif not pk:
    reason = f"{target['name']}: no result recorded (run ended early?), expected {expect}"
  elif walk:
    m = re.search(r"at (\d+),(\d+)", walk[0])
    reason = (f"{target['name']}: WALK-TIMEOUT {walk[0].split()[1]} blocked at ({m.group(1)},{m.group(2)}), "
              f"expected to reach ({target['x']},{target['y']}) ({expect})")
    if actual["overworld"] == 0:   # a popup (e.g. "Week of ...") was open: the hero is blocked by the harness state, not the map
      reason += f"; overworld flag $FFE472 is 0 (a popup blocks the hero, see {tag}.png)"
  elif (actual["x"], actual["y"]) != (target["x"], target["y"]):
    reason = f"{target['name']}: expected hero at ({target['x']},{target['y']}), actual ({actual['x']},{actual['y']}); screens {ran or 'none'}"
  elif actual["continent"] != continent:
    reason = f"{target['name']}: hero is on continent {actual['continent']}, expected {continent}; {where}"
  elif ran != sorted({want} | ({"Town"} if target.get("rents") else set()) | ({"Sign", "Chest"} & set(ran) if target.get("events") else set())):
    # a rental opens the Town screen on the way, a crossed sign or chest its own
    reason = f"{target['name']}: expected screen {want}, actual {', '.join(ran) or 'none'}; {where}"
  elif actual["overworld"] != 0:
    reason = f"{target['name']}: {want} ran but the overworld flag $FFE472 is still {actual['overworld']}; {where}"
  elif any(l.startswith("DISMISS-FAILED") for l in info["lines"]):
    reason = f"{target['name']}: {want} screen did not close (DISMISS-FAILED)"
  else:
    reason = ""
  res["status"] = "FAIL" if reason else "PASS"
  res["reason"] = reason
  return res


# ---- one tour
def tour_once(label, targets, skipped, name, out_dir, rom, continent=CONTINENT, start=START):
  """Run the tour once on `rom`; returns the result dict (no wall-clock inside; see run())."""
  out_dir.mkdir(parents=True, exist_ok=True)
  for f in out_dir.glob("*.png"):
    f.unlink()
  step_file = out_dir / "tour.steps"
  rel = out_dir.relative_to(OUT)
  step_file.write_text(steps_text(targets, name, f"{rel}/final.bin", continent, start))
  log, hits, rc = run_mame(rom, step_file, out_dir, name)
  keep_snaps(name, out_dir)
  tags = parse_log(log)
  results = [judge(t, n, tags, hits, continent) for n, t in enumerate(targets)]
  dump = out_dir / "final.bin"
  problems = []
  if not dump.exists():
    problems.append(f"no final RAM dump: MAME exit status {rc}, see {out_dir}/mame.log")
  if "MAME-HUNG" in log:
    problems.append(f"MAME hung (killed after {MAME_TIMEOUT} s), see {out_dir}/mame.log")
  if "HITS hits:" not in log:
    problems.append("hit logger produced no summary")
  if not targets:
    problems.append("no target is reachable on foot in the plan maps" if start else f"no start tile on continent {continent}")
  fails = [r for r in results if r["status"] == "FAIL"]
  lost = [f"{s['name']}: no route on foot or by boat in the plan maps (the checker's reach model, R09, agrees)" for s in skipped
          if s["why"] == "unreachable"]
  return {"name": name, "ok": not fails and not problems and not lost, "maps": label, "targets": results, "continent": continent,
          "start": list(start) if start else None, "skipped": skipped, "failures": lost + [r["reason"] for r in fails], "problems": problems,
          "ram_sha1": hashlib.sha1(dump.read_bytes()).hexdigest() if dump.exists() else None,
          "last_frame": max((int(m.group(1)) for m in re.finditer(r"frame\t(\d+)", log)), default=0)}


def strip_clock(res):
  return {k: v for k, v in res.items() if k not in ("wall_seconds", "determinism")}


def file_sha1(path):
  return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def run(maps_under_test, plan_maps=None, name="tour", repeat=1, continent=CONTINENT, rom=None, only=None, boats=False):
  """Run the tour: plan on `plan_maps` (default: the maps under test), execute on a ROM holding `maps_under_test`, or, with
  `rom` (a path, used as is: it is never rewritten), on that ROM (then `plan_maps` is required, the maps inside it are not read).
  Maps are MapSets, `orig`, a folder or a ROM path. `boats`: also tour the targets that need a boat (boat_search). Returns the result dict (also written to build/tour/NAME/result.json)."""
  t0 = time.time()
  OUT.mkdir(parents=True, exist_ok=True)
  if rom is None:
    maps = load_maps(maps_under_test)
    pmaps = maps if plan_maps is None else load_maps(plan_maps)
    rom = build_rom(maps, name)
    label = maps.digest()
  else:
    if plan_maps is None:
      raise ValueError("--rom needs --plan-from: the maps to plan the routes on")
    rom = Path(rom)
    pmaps = load_maps(plan_maps)
    label = "rom"
  tables = Tables(Rom.load().original)
  start = start_tile(pmaps, continent, tables, Checker(pmaps, tables))
  targets, skipped = plan(pmaps, continent, start, tables, boats)
  if only:   # debugging: tour just these targets (names like town-7-3)
    targets = [t for t in targets if t["name"] in only]
  runs = []
  for r in range(repeat):
    runs.append(tour_once(label, targets, skipped, name, OUT / name / ("" if r == 0 else f"rerun{r}"), rom, continent, start))
  res = runs[0]
  same = all(strip_clock(r) == strip_clock(res) for r in runs[1:])
  diff = [k for k in strip_clock(res) if any(strip_clock(r).get(k) != res[k] for r in runs[1:])]
  res["plan_maps"] = pmaps.digest()
  res["boats"] = boats
  res["repeat"] = repeat
  res["rom"] = str(rom.resolve().relative_to(ROOT)) if rom.resolve().is_relative_to(ROOT) else str(rom)
  res["rom_sha1"] = file_sha1(rom)
  if repeat > 1:
    res["determinism"] = {"identical": same, "ram_sha1": [r["ram_sha1"] for r in runs]}
    if not same:
      res["ok"] = False
      res["failures"] = [f"nondeterministic: runs differ in {', '.join(diff)}"] + res["failures"]
  res["wall_seconds"] = round(time.time() - t0, 1)
  (OUT / name / "result.json").write_text(json.dumps(res, indent=1) + "\n")
  return res


def summary(res):
  """At most ~20 lines."""
  t = res["targets"]
  ok = [r for r in t if r["status"] == "PASS"]
  by = lambda v: sum(1 for r in ok if r.get("via", "foot") == v)   # noqa: E731
  sk = res["skipped"]
  why = {}
  for s in sk:
    why[s["why"]] = why.get(s["why"], 0) + 1
  lost = why.get("unreachable", 0)
  lines = [f"{'PASS' if res['ok'] else 'FAIL'}  tour {res['name']}: {len(ok)}/{len(t)} targets reached and handled on continent "
           f"{res['continent']} ({offsets.CONTINENTS[res['continent']]}) from {tuple(res['start']) if res['start'] else None} "
           f"(maps {res['maps']}, plan {res['plan_maps']})",
           f"  on foot {by('foot')}, by boat {by('boat')}, failed {len(t) - len(ok) + lost}, skipped {len(sk) - lost}"
           + (" (" + ", ".join(f"{v} {k}" for k, v in sorted(why.items()) if k != "unreachable") + ")" if len(sk) - lost else "")
           + f"; boats {'on' if res.get('boats') else 'off'}",
           f"  rom {res['rom']} sha1 {res['rom_sha1'][:12]}"]
  lines += [f"  SKIPPED ({s['why']}) {s['name']}" for s in sk[:5]]
  if len(sk) > 5:
    lines.append(f"  ... {len(sk) - 5} more SKIPPED (result.json)")
  lines += [f"  FAIL {f[:230]}" for f in res["failures"][:5]]
  if len(res["failures"]) > 5:
    lines.append(f"  ... {len(res['failures']) - 5} more failures (result.json)")
  lines += [f"  PROBLEM {p}" for p in res["problems"]]
  if res["repeat"] > 1:
    d = res["determinism"]
    lines.append(f"  determinism: {'identical' if d['identical'] else 'NONDETERMINISTIC'} over {res['repeat']} runs, "
                 f"final RAM sha1 {d['ram_sha1'][0][:12] if d['ram_sha1'][0] else None}")
  lines.append(f"  {res['wall_seconds']} s; details build/tour/{res['name']}/result.json (steps, mame.log, hits.tsv, final.bin, PNGs)")
  return "\n".join(lines)


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--maps", help="orig | folder with the four continent .bin files | ROM image (builds the ROM under test)")
  ap.add_argument("--rom", help="run this ROM as is (needs --plan-from); the original is never modified")
  ap.add_argument("--plan-from", help="plan routes on these maps instead (same forms, `ROM@1` = slot 1; default = --maps)")
  ap.add_argument("--continent", type=int, default=CONTINENT, choices=range(4), help="continent to tour (default 0)")
  ap.add_argument("--only", help="debugging: comma-separated target names (e.g. town-7-3,gate-41-12); the rest are not toured")
  ap.add_argument("--boats", dest="boats", action="store_true", default=True,
                  help="also tour the targets only a boat reaches: rent at a town, sail, land, walk (the default)")
  ap.add_argument("--no-boats", dest="boats", action="store_false", help="foot targets only (the P1/P2 behaviour: boat targets are skipped)")
  ap.add_argument("--name", default="tour")
  ap.add_argument("--repeat", type=int, default=1, help="run N times and require identical results (default 1)")
  args = ap.parse_args()
  if bool(args.maps) == bool(args.rom):
    ap.error("give exactly one of --maps and --rom")
  if args.rom and not args.plan_from:
    ap.error("--rom needs --plan-from")
  res = run(args.maps, args.plan_from, args.name, args.repeat, args.continent, args.rom,
            args.only.split(",") if args.only else None, args.boats)
  print(summary(res))
  return 0 if res["ok"] else 1


if __name__ == "__main__":
  sys.exit(main())
