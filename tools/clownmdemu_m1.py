#!/usr/bin/env python3
"""ClownMDEmu as the second emulator for the release ROM (P5).

  python3 tools/clownmdemu_m1.py [--rom build/release/m1.bin] [--only boot|roundtrip|invalid|popup|tour|dragon]

Drives tools/clownmdemu/harness.c in its interactive mode (steps on stdin, `ok` after each; no window, no audio) from Python. Checks:
  boot       power on, title, start menu, new game (Knight, Normal) on two worlds - one natural (the selector picks the maps) and one with a
             forced tuple of non-original maps - reach the overworld; RAM map ($FF9C52, 16 KB) == kb.p4a.expected_ram_map for the indexes
             in $FF5624-7 (chest spots may hold any reward tile, monsters that already moved write 0x00/0x11; at most 16 such tiles).
             A "Some Peasants ... Accept/Decline" popup (a friendly army from the reward spot (8,3) next to the valley walks up to the hero
             at once) is dismissed like a player would.
  roundtrip  game A: read the world code from the in-game menu (symbols at $FF562C), compare with kb.m1.encode(tuple, seed $FFFF3E);
             power on again (new process), type the code at the title, game B: tuple, seed, class, difficulty and every seeded field
             (tools/p4b_world.py FIELDS: map RAM, castle occupants, sceptre, map chests, orb, monster slots, seed) equal.
  invalid    a code with a wrong check symbol is rejected (the banner changes, the game does not start).
  tour       the hero walks from the start over Continentia (planner = BFS over the RAM map, the harness's `walk` step holds the key until
             the position is reached), battles are won by `autowin` (the forced win of tools/completion/runner.lua, as a per-frame RAM
             write because ClownMDEmu has no breakpoints), enters towns and the Continentia map chest (earns the Forestria map).
  dragon     (iteration 2) the code ARECH starts a random world as Knight with Dragons x5 and the hero can fly (B -> $FFE5B6 = 2); Classic Map
             (Up on the start menu) gives maps 0000.
Output: PASS/FAIL lines (<= 20); details and screenshots in build/p5/clownmdemu/ and build/clownmdemu/snap/p5-*.png.
Library: run(rom=None, only=None) -> (ok, lines).
"""
import argparse
import collections
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import m1, offsets, p4a  # noqa: E402
from kb.rom import Rom  # noqa: E402
import check_slot1  # noqa: E402
import p4b_flows  # noqa: E402
import p4b_world  # noqa: E402

OUT = ROOT / "build/p5/clownmdemu"
SNAPDIR = ROOT / "build/clownmdemu/snap"
RELEASE = ROOT / "build/release/m1.bin"
HARD_TIMEOUT = 900          # wall seconds per emulator process
START = (11, 5)
DIRS = {"Right": (1, 0), "Left": (-1, 0), "Up": (0, 1), "Down": (0, -1)}   # Up = y + 1
QUIET = {0, 1, 8, 9, *range(0x2E, 0x3B)}


class Clown:
  """One interactive harness process (a power-on)."""

  def __init__(self, rom, tag):
    self.tag = tag
    self.p = subprocess.Popen([str(ROOT / "tools/clownmdemu.sh"), str(rom), "-"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, bufsize=1)
    self.timer = threading.Timer(HARD_TIMEOUT, self.p.kill)
    self.timer.start()
    self.log = []

  def cmd(self, line):
    """Send one step; returns its output lines (without the final ok)."""
    self.p.stdin.write(line + "\n")
    self.p.stdin.flush()
    out = []
    while True:
      l = self.p.stdout.readline()
      if not l:
        raise RuntimeError(f"emulator exited during `{line}`: {out}")
      l = l.rstrip("\n")
      if l == "ok":
        return out
      out.append(l)
      if l.startswith("TIMEOUT"):
        raise RuntimeError(f"`{line}` timed out: {l}")

  def wait(self, n):
    self.cmd(f"wait {n}")

  def press(self, b, n=4, after=0):
    self.cmd(f"press {b} {n}")
    if after:
      self.wait(after)

  def read(self, addr, n):
    return bytes.fromhex(self.cmd(f"readram {addr:X} {n}")[0].split("\t")[2])

  def u8(self, addr):
    return self.read(addr, 1)[0]

  def u16(self, addr):
    return int.from_bytes(self.read(addr, 2), "big")

  def ram(self):
    return self.read(0xFF0000, 0x10000)

  def poke8(self, addr, v):
    self.cmd(f"poke8 {addr:X} {v:X}")

  def snap(self, name):
    self.cmd(f"snap {self.tag}-{name}")
    return SNAPDIR / f"{self.tag}-{name}.png"

  def until(self, addr, val, frames, step=10):
    """Run until the byte at addr == val (checked every `step` frames); False after `frames`."""
    for _ in range(frames // step + 1):
      if self.u8(addr) == val:
        return True
      self.wait(step)
    return self.u8(addr) == val

  def close(self):
    self.timer.cancel()
    try:
      self.p.stdin.close()
      self.p.wait(timeout=10)
    except Exception:
      self.p.kill()

  # ---- game flows (same inputs as tests/mame/p4b_ops.lua, measured on MAME)
  def boot(self):
    """Power-on to the start menu."""
    self.wait(1200)
    self.press("Start", 4, 120)
    self.press("Start", 4)
    self.until(offsets.RAM_DEMO, 0, 600)
    self.wait(90)

  def title(self, n):
    """Start menu: cursor to entry n (0-3 classes, 4 = world code), Start."""
    for _ in range(12):
      if self.u8(offsets.RAM_CLASS) == n:
        break
      self.press("Right", 2, 24)
    self.press("Start", 4, 60)

  def settle(self, tries=40):
    """Dismiss dialogs / popups until the overworld flag is 1 (B first: it also closes the overworld menu)."""
    for i in range(tries):
      if i == 0 and self.u8(offsets.RAM_OVERWORLD) == 0:
        self.dialogs = getattr(self, "dialogs", 0) + 1
      if self.u8(offsets.RAM_OVERWORLD) == 1:
        self.wait(20)
        return True
      self.press(["B", "C", "A", "Start"][i % 4], 4, 40)
    return self.u8(offsets.RAM_OVERWORLD) == 1

  def new_game(self, cls=0, force=None):
    """Power-on to the overworld; `force` = map tuple poked before the new game. Returns True when the overworld is up."""
    self.boot()
    if force:
      for k, i in enumerate(force):
        self.poke8(offsets.RAM_MAP_IDX + k, i)
      self.poke8(offsets.RAM_MAP_FORCE, p4a.FORCE_MAGIC)
    self.title(cls)
    self.press("Start", 4, 180)
    self.press("Start", 4)
    if not self.until(offsets.RAM_OVERWORLD, 1, 1500, step=1):
      self.snap("popup")
      if not self.settle():
        return False
    self.first_ram = self.ram()   # the first overworld frame: monsters near the start (a friendly army) have not moved yet
    self.wait(20)
    return True


def enter_code(c, code, start=True):
  """From power-on: start menu entry 4, type `code` (grid cursor), optionally Start. Uses the plain steps of tools/p4b_flows.py."""
  lines = p4b_flows.raw_entry_steps(code, 0)[:-2]   # up to the last symbol typed; the last two lines are Start + wait
  for l in lines:
    c.cmd(l)
  if start:
    c.press("Start", 4)


def menu_code(c):
  """In the overworld: in-game menu, last item (World code), read the ten symbols from $FF562C; leaves the screen. Returns the code."""
  c.poke8(0xFF5636, 0)
  cur = c.u16(offsets.RAM_OVERWORLD_MENU)
  row = cur - 9
  cur_item = row - 1 if row >= 11 else row
  c.press("A", 2, 30)
  for _ in range((10 - cur_item) % 11):
    c.press("Down", 2, 12)
  c.press("A", 2, 20)
  for _ in range(60):
    if c.u8(0xFF5636) != 0:
      break
    c.wait(5)
  c.wait(10)
  vals = c.read(0xFF562C, 10)
  c.snap("code")
  code = "".join(m1.ALPHA[v] if v < 32 else "?" for v in vals)
  c.press("Start", 4)
  c.until(offsets.RAM_OVERWORLD, 1, 300)
  return code


def wtuple(rom_bytes, want=(3, 5, 7, 11)):
  """A map tuple inside the ROM's pool (counts per continent from its header)."""
  return tuple(max(0, min(c - 1, v)) for c, v in zip(p4a.read_header(rom_bytes)[0], want))


def tup(ram):
  return tuple(ram[offsets.RAM_MAP_IDX - 0xFF0000:offsets.RAM_MAP_IDX - 0xFF0000 + 4])


def seed_of(ram):
  return int.from_bytes(ram[offsets.RAM_WORLD_SEED - 0xFF0000:offsets.RAM_WORLD_SEED - 0xFF0000 + 2], "big")


def map_vs_expected(ram, rom_bytes, original, idx):
  """(bad tiles, tolerated tiles): RAM map against kb.p4a.expected_ram_map. Tolerated: reward spots re-rolled by the game, and 0x00/0x11 swaps
  (a monster that moved before the dump)."""
  exp = p4a.expected_ram_map(rom_bytes, original, idx)
  base = offsets.MAP_RAM - 0xFF0000
  got = ram[base:base + len(exp)]
  bad, rerolled, moved = [], 0, 0
  for i in range(len(exp)):
    if got[i] == exp[i]:
      continue
    if exp[i] == check_slot1.CHEST_SPOT and (got[i] in check_slot1.REWARD_VALUES or got[i] == 0):   # re-rolled, or a leftover chest removed
      rerolled += 1
    elif exp[i] in (0, 0x11) and got[i] in (0, 0x11):
      moved += 1
    else:
      bad.append((i // offsets.MAP_SIZE, i % 64, (i % offsets.MAP_SIZE) // 64, exp[i], got[i]))
  return bad, (rerolled, moved)


# ---- checks
def check_boot(rom, rom_bytes, original):
  """New games: natural and forced tuple; RAM map equals what p4a expects."""
  counts = list(p4a.read_header(rom_bytes)[0])
  forced = tuple(min(c - 1, 1 + k) for k, c in enumerate(counts))
  lines, ok = [], True
  for name, force in (("natural", None), ("forced", forced)):
    c = Clown(rom, f"p5-boot-{name}")
    try:
      up = c.new_game(0, force)
      ram = c.first_ram if up else c.ram()
      png = c.snap("overworld")
    finally:
      c.close()
    idx = tup(ram)
    bad, tolerated = map_vs_expected(ram, rom_bytes, original, idx) if up else ([], (0, 0))
    hero = (ram[0xE800], ram[0xE802], ram[0xE7FA])
    good = up and hero == (*START, 0) and not bad and tolerated[1] <= 16 and all(i < max(n, 1) for i, n in zip(idx, counts)) \
      and (force is None or idx == force)
    ok &= good
    lines.append(f"{'PASS' if good else 'FAIL'}  boot {name}: new game -> overworld {up}, hero {hero}, maps {idx} seed {seed_of(ram):04X}; "
                 f"RAM map == expected_ram_map ({len(bad)} bad tiles, {tolerated[0]} reward spots re-rolled, {tolerated[1]} monster moves)" + (f"; first bad {bad[:3]}" if bad else ""))
  return ok, lines


def check_roundtrip(rom, rom_bytes, original):
  """World-code round trip A -> code -> power on -> type -> B."""
  a = Clown(rom, "p5-rt-a")
  try:
    if not a.new_game(0, wtuple(rom_bytes)):
      return False, ["FAIL  roundtrip: game A did not start"]
    ram_a = a.first_ram
    shown = menu_code(a)
  finally:
    a.close()
  want = m1.encode(tup(ram_a), seed_of(ram_a))
  b = Clown(rom, "p5-rt-b")
  try:
    enter_code(b, shown)
    up = b.until(offsets.RAM_OVERWORLD, 1, 1500, step=1)
    ram_b = b.ram()
    if not up:
      b.snap("popup")
      up = b.settle()
    b.wait(20)
    b.snap("overworld")
  finally:
    b.close()
  res = p4b_world.compare(ram_a, ram_b)
  res["map RAM"] = p4b_world.map_diff_nonchest(ram_a, ram_b)
  same = all(not res[k] for k in p4b_world.FIELDS) and not res["artifact positions"]
  # the world seed word is carried with 14 bits; the game sets it from the code, so B's seed is the decoded one
  dec = m1.decode(shown)
  meta = up and dec is not None and dec[0] == tup(ram_b) and dec[1] == seed_of(ram_b) and tup(ram_b) == tup(ram_a) \
    and ram_b[0xE7AC] == ram_a[0xE7AC] and ram_b[0xE7F2] == ram_a[0xE7F2]
  ok = shown == want and same and meta
  diff = {k: v for k, v in res.items() if v and k != "other RAM"}
  return ok, [f"{'PASS' if ok else 'FAIL'}  roundtrip: tuple {tup(ram_a)} seed {seed_of(ram_a):04X}; in-game code {shown} "
              f"{'==' if shown == want else '!='} encode() {want}; typed at the title -> world B equal in {len(p4b_world.FIELDS)} seeded fields"
              f"{'' if same else ' DIFF ' + str(diff)}{'' if meta else ' (tuple/seed/class/difficulty differ)'}"]


def banner_hash(png):
  """Hash of the bottom banner (y 195-215, x 12-308) of a screenshot; pure Python (tools/render_map.read_png), no PIL needed."""
  import hashlib
  from render_map import read_png
  im = read_png(png)
  rows = b"".join(im.data[(y * im.w + 12) * 3:(y * im.w + 308) * 3] for y in range(195, 215))
  return hashlib.sha1(rows).hexdigest()[:8]


def check_invalid(rom, rom_bytes, original):
  """A code with a wrong check symbol: the banner changes to 'Invalid World Code!' and the game does not start."""
  good = m1.encode(wtuple(rom_bytes), 0x0123)
  bad = good[:-1] + ("A" if good[-1] != "A" else "B")
  assert m1.decode(bad) is None
  c = Clown(rom, "p5-invalid")
  try:
    enter_code(c, bad, start=False)
    typed = c.snap("typed")
    c.press("Start", 4, 60)
    after = c.snap("rejected")
    c.wait(600)
    ow, cls_screen = c.u8(offsets.RAM_OVERWORLD), c.snap("later")
  finally:
    c.close()
  changed = banner_hash(typed) != banner_hash(after)
  ok = ow == 0 and changed and banner_hash(after) == banner_hash(cls_screen)
  return ok, [f"{'PASS' if ok else 'FAIL'}  invalid code {bad}: rejected (banner {'changed' if changed else 'UNCHANGED'}, still on the entry screen after 600 frames, "
              f"overworld flag {ow})"]


def check_popup(rom, rom_bytes, original):
  """Known world (release pools: tuple 67,59,8,78, seed 0x5A3): the reward spot (8,3) next to the valley rolls into a friendly army, which walks up
  to the hero at once: 'Some Peasants ... Accept/Decline' appears about 100 frames after the overworld (tools/boot_smoke.py polls every 60 frames, only presses
  Start, and sees the flag at 0 afterwards). The game is right; a player answers. Here: the popup comes up, dismissing it reaches the overworld.
  INFORMATIONAL (never fails the run): the world was found on one pool build; regenerated pools put other maps at these indexes."""
  idx = (67, 59, 8, 78)
  counts = p4a.read_header(rom_bytes)[0]
  if any(i >= n for i, n in zip(idx, counts)):
    return True, ["INFO  popup world: not run (the ROM's pool is smaller than the pool it was found on)"]
  c = Clown(rom, "p5-popup")
  try:
    enter_code(c, m1.encode(idx, 0x5A3))
    c.until(offsets.RAM_OVERWORLD, 1, 600, step=1)
    first = c.until(offsets.RAM_OVERWORLD, 0, 600, step=1)   # the overworld appears, then the army reaches the hero within ~100 frames
    c.snap("popup")
    start = (c.u8(0xFFF14E + 36), c.u8(0xFFF1EE + 36))
    dismissed = c.settle()
    c.wait(60)
    slot = (c.u8(0xFFF14E + 36), c.u8(0xFFF1EE + 36))
  finally:
    c.close()
  ok = first and dismissed and slot[1] <= 4
  return True, [f"INFO  popup world {idx} seed 05A3 ({'reproduced' if ok else 'not reproduced on this pool: informational only'}): friendly army slot 36 at {start} when the popup is up; "
              f"popup appears after the overworld (flag back to 0): {first}; dismissed -> overworld {dismissed}, slot 36 then {slot}"]


# ---- tour
def plan(tiles, start, goals, barrier, spots=False):
  """BFS over foot tiles of one continent; returns the list of (dir, x, y) steps to the nearest goal, or None. `tiles` = 4096 bytes (bit 7 clear).
  spots=True also crosses army spots (0x11; battles are won by autowin) and reward tiles (their dialogs are settled): the iteration-2 maps
  join pockets by one-tile corridors that can hold a spot, as tools/tour.py's SPOT_COST route does."""
  goalset = set(goals)
  prev = {start: None}
  q = collections.deque([start])
  while q:
    cur = q.popleft()
    if cur in goalset and cur != start:
      path = []
      while prev[cur]:
        p, d = prev[cur]
        path.append((d, cur[0], cur[1]))
        cur = p
      return path[::-1]
    for d, (dx, dy) in DIRS.items():
      n = (cur[0] + dx, cur[1] + dy)
      if not (0 <= n[0] < 64 and 0 <= n[1] < 64) or n in prev:
        continue
      t = tiles[n[1] * 64 + n[0]] & 0x7F
      if n in goalset or t in QUIET or (t == 0x11 and (spots or n in barrier)) or (spots and t in check_slot1.REWARD_VALUES):
        prev[n] = (cur, d)
        q.append(n)
  return None


def walk_to(c, goals, final_extra=40, report=None):
  """Walk to the nearest goal (list of (x, y)); returns (reached goal or None, tile steps). Battles: autowin; popups: settle."""
  steps_done = 0
  barrier = {(7, 8), (17, 7), (17, 6)}
  for attempt in range(25):
    x, y = c.u8(offsets.RAM_HERO_X), c.u8(offsets.RAM_HERO_Y)
    if (x, y) in goals and c.u8(offsets.RAM_OVERWORLD) == 0:
      return (x, y), steps_done
    if c.u8(offsets.RAM_OVERWORLD) == 0:
      c.settle()
      x, y = c.u8(offsets.RAM_HERO_X), c.u8(offsets.RAM_HERO_Y)
    tiles = c.read(offsets.MAP_RAM, offsets.MAP_SIZE)
    path = plan(tiles, (x, y), goals, barrier) or plan(tiles, (x, y), goals, barrier, spots=True)
    if not path:
      return None, steps_done
    i = 0
    while i < len(path):
      j = i
      while j + 1 < len(path) and path[j + 1][0] == path[i][0]:
        j += 1
      d, tx, ty = path[j]
      last = j == len(path) - 1
      n = j - i + 1
      out = c.cmd(f"walk {d} {tx} {ty} {120 + 70 * n} {final_extra if last else 12}")
      steps_done += n
      here = (c.u8(offsets.RAM_HERO_X), c.u8(offsets.RAM_HERO_Y))
      if here != (tx, ty) or (c.u8(offsets.RAM_OVERWORLD) == 0 and not last):
        break
      i = j + 1
    else:
      here = (c.u8(offsets.RAM_HERO_X), c.u8(offsets.RAM_HERO_Y))
      if here in goals:
        return here, steps_done
  return None, steps_done


def check_tour(rom, rom_bytes, original):
  """Walk the hero over Continentia: nearest town, a second town, the map chest."""
  c = Clown(rom, "p5-tour")
  facts = []
  try:
    if not c.new_game(0, wtuple(rom_bytes)):
      return False, ["FAIL  tour: new game did not start"]
    c.cmd("autowin 1")
    towns = [(rom_bytes[offsets.TOWN_X + i], rom_bytes[offsets.TOWN_Y + i]) for i in range(26) if rom_bytes[offsets.CASTLE_CONTINENT[0] + i] == 0]
    total, entered, popups = 0, [], 0
    visited = set()
    for k in range(len(towns)):
      goals = [t for t in towns if t not in visited]
      at, n = walk_to(c, goals)
      total += n
      if not at:
        facts.append(f"town {k + 1}: no route/arrival after {n} steps")
        break
      scr = c.snap(f"town{k + 1}")
      in_town = c.u8(offsets.RAM_OVERWORLD) == 0
      visited.add(at)
      entered.append((at, in_town))
      c.settle()
    chest = (c.u8(offsets.RAM_MAP_CHEST_X), c.u8(offsets.RAM_MAP_CHEST_Y))
    flag_before = c.u8(0xFFE7CF)
    at, n = walk_to(c, [chest], final_extra=40)
    total += n
    c.until(offsets.RAM_OVERWORLD, 0, 120)
    c.settle()
    flag_after = c.u8(0xFFE7CF)
    c.snap("end")
    dialogs = getattr(c, "dialogs", 0)
  finally:
    c.close()
  ok = len(entered) >= 4 and all(e[1] for e in entered) and flag_before == 0 and flag_after == 1 and total >= 300
  return ok, [f"{'PASS' if ok else 'FAIL'}  tour (Continentia, autowin on): {total} tile steps, towns entered {len(entered)} {[e[0] for e in entered]}, map chest {chest}: "
              f"{dialogs} dialogs/battles closed on the way; Forestria map flag {flag_before} -> {flag_after}" + ("; " + "; ".join(facts) if facts else "")]


def check_dragon(rom, rom_bytes, original):
  """ARECH at the world-code screen: Dragons x5, leadership 1000, the hero flies on B; Up on the start menu = Classic Map (tuple 0000)."""
  d = Clown(rom, "p5-dragon")
  try:
    enter_code(d, "ARECH")
    up = d.until(offsets.RAM_OVERWORLD, 1, 1500, step=1)
    if not up:
      d.snap("popup")
      up = d.settle()
    d.wait(20)
    ram = d.ram()
    d.press("B", 4, 60)
    fly = d.u8(offsets.RAM_TRAVEL_MODE)
    d.snap("fly")
  finally:
    d.close()
  ta, ca, la = (a & 0xFFFF for a in (m1.RAM_ARMY_TYPE, m1.RAM_ARMY_COUNT, m1.RAM_LEAD))
  types, counts = list(ram[ta:ta + 5]), [int.from_bytes(ram[ca + 2 * k:ca + 2 * k + 2], "big") for k in range(5)]
  lead = int.from_bytes(ram[la:la + 2], "big")
  good = up and types == [24, 0xFF, 0xFF, 0xFF, 0xFF] and counts == [5, 0, 0, 0, 0] and lead == 1000 and ram[0xE7AC] == 0 and fly == 2
  c = Clown(rom, "p5-classic")
  try:
    c.boot()
    c.press("Up", 2, 20)
    c.title(0)
    c.press("Start", 4, 180)
    c.press("Start", 4)
    cup = c.until(offsets.RAM_OVERWORLD, 1, 1500, step=1) or c.settle()
    cram = c.ram()
  finally:
    c.close()
  classic = cup and tup(cram) == (0, 0, 0, 0)
  ok = good and classic
  return ok, [f"{'PASS' if good else 'FAIL'}  dragon code ARECH: started {up}, army {types} x {counts}, leadership {lead}, class {ram[0xE7AC]}, B -> travel mode {fly} (2 = flying)",
              f"{'PASS' if classic else 'FAIL'}  Classic Map (Up on the start menu): started {cup}, tuple {tup(cram)} (want 0000)"]


def run(rom=None, only=None):
  """All checks; returns (ok, lines). `rom` default build/release/m1.bin (else an M1 ROM built into build/p5/)."""
  OUT.mkdir(parents=True, exist_ok=True)
  if rom is None:
    if RELEASE.exists():
      rom = RELEASE
    else:
      import endurance
      rom = endurance.build_m1(ROOT / "build/p5/m1-clown.md")
  rom = Path(rom)
  rom_bytes, original = rom.read_bytes(), bytes(Rom.load().original)
  checks = [("boot", check_boot), ("roundtrip", check_roundtrip), ("invalid", check_invalid), ("popup", check_popup), ("tour", check_tour), ("dragon", check_dragon)]
  lines, ok, t0 = [f"ClownMDEmu on {rom}"], True, time.time()
  for name, fn in checks:
    if only and name not in only:
      continue
    t = time.time()
    try:
      good, ls = fn(rom, rom_bytes, original)
    except Exception as e:   # a crash of the harness is a failure, not a pass
      good, ls = False, [f"FAIL  {name}: {type(e).__name__}: {e}"[:300]]
    ok &= good
    lines += [l + f" [{time.time() - t:.0f} s]" if i == len(ls) - 1 else l for i, l in enumerate(ls)]
  lines.append(f"{'PASS' if ok else 'FAIL'}  clownmdemu_m1: {round(time.time() - t0)} s")
  (OUT / "last-summary.txt").write_text("\n".join(lines) + "\n")
  return ok, lines


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--rom", default=None, help="M1 ROM (default build/release/m1.bin, else a placeholder-pool M1 built into build/p5/)")
  ap.add_argument("--only", action="append", choices=["boot", "roundtrip", "invalid", "popup", "tour", "dragon"])
  a = ap.parse_args()
  ok, lines = run(a.rom, a.only)
  print("\n".join(lines))
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
