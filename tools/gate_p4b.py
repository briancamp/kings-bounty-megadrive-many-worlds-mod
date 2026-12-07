#!/usr/bin/env python3
"""P4b gate (World code, asm/worldcode.s + kb/m1.py): python3 tools/gate_p4b.py [--quick] [--skip-earlier] [--only static|ui|i2|golden|completion] [--i2-rom ROM]

Builds the M1 + world-code ROMs from the P4a placeholder pool (build/p4b/gate/m1.md, m1-counts1.md, m1-copy1.md; 3 maps per continent; and
m1-nointro.md = m1.md without the intro screens, the reference for 8c), then
 1 static: original bytes at every patched site, routine in free ROM, pool bound, <= 128 maps, generic signs, the 13 strings; intro sites and blobs
 2 menus: start-menu entry 4 = world-code screen (10 slots), in-game last item "World code", 10-char code, Start leaves
 3 encoder agreement: code shown in game == kb.m1.encode(RAM tuple, RAM seed) for 5 worlds (forced tuple, class, difficulty, timing); stable on a 2nd call
 4 round trip: power on, type the code at the title: tuple, seed, class, difficulty, world state (tools/p4b_world.py) equal
 5 invalid codes rejected with the game's banner; a corrected retry works
 6 normal new game as P4a: gate_p4a golden (3 variants x 3 seeds), timing variety, force override, save-state round trip on the M1 build
 7 completion runner, full stage, on 2 codes (tools/completion/batch.py --world-code)
 8 tour bot on a code-started world, continent 0 (tools/p4b_tour.py)
 8b i2 (--only i2): Random/Classic map line on the title, Classic = maps 0000, plain game stays random, ARECH dragon code (+ round trip,
   rejected variants ARECHA / AREC / ARECX)
 8c intro screens (part of --only i2, kb/intro.py): the title equals kb.intro.expected_title (composed from the ROM + assets/subtitle-many-worlds-mod.png)
   pixel for pixel; the heroes picture before Start equals m1-nointro.md's screen at the same frame plus the box and both lines (kb.intro.expected_heroes);
   the hero-select screen after Start equals m1-nointro.md's pixel for pixel
 9 earlier gates P4a (full, --skip-earlier) and P2, read only
Details and dumps: build/p4b/gate/, build/p4b/. Exit status 0 = every check passes. --quick = static only.
"""

import argparse
import concurrent.futures as cf
import contextlib
import io
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import intro, m1, offsets, p4a, signs  # noqa: E402
from kb.asm import assemble  # noqa: E402
from kb.rom import Rom  # noqa: E402
import gate_p4a  # noqa: E402
import p4b_flows  # noqa: E402
import p4b_world  # noqa: E402

PY = sys.executable
G = ROOT / "build/p4b/gate"
GEN_ROM = ROOT / "build/gen-slot1.md"
NAMES = gate_p4a.NAMES
# (name, forced tuple, class, difficulty, extra frames before power-on input)
WORLDS = [("w1", (1, 2, 1, 2), 0, 1, 0), ("w2", (2, 1, 2, 1), 1, 2, 13), ("w3", (1, 1, 1, 1), 2, 0, 37), ("w4", (0, 0, 0, 1), 3, 3, 29),
          ("w5", (2, 2, 0, 0), 0, 1, 53)]
COMPLETION = {"C1": ((1, 1, 1, 1), 0x0493), "C2": ((2, 1, 2, 0), 0x1537)}     # world codes for the completion runs (class 0 Normal, class 1 Hard)
TOUR = ((1, 1, 1, 1), 0x0493)
results, t_start = [], time.time()


def check(name, ok, detail=""):
  results.append(bool(ok))
  print(f"{'PASS' if ok else 'FAIL'}  {name}{(': ' + detail) if detail else ''}"[:330], flush=True)


def sh(cmd, timeout=7200):
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
  return p.returncode, p.stdout + p.stderr


def mame(rom, name, lines, seconds=150):
  return p4b_flows.run_steps(rom, lines, name, seconds=seconds)


def dump(name):
  p = ROOT / f"build/mame/p4b/{name}.bin"
  return p.read_bytes() if p.exists() else b""


def u16(ram, a):
  return int.from_bytes(ram[a - 0xFF0000:a - 0xFF0000 + 2], "big")


def tup(ram):
  return tuple(ram[0x5624:0x5628])


# ---- builds
def build(orig):
  G.mkdir(parents=True, exist_ok=True)
  pool = p4a.placeholder_pool(orig, 3, GEN_ROM)
  info = m1.build_m1(G / "m1.md", pool, "normal")
  m1.build_m1(G / "m1-counts1.md", pool, "counts1")
  copies = [[orig[offsets.MAP_ROM + k * p4a.MAP:offsets.MAP_ROM + (k + 1) * p4a.MAP]] for k in range(4)]
  m1.build_m1(G / "m1-copy1.md", copies, "normal")
  m1.build_m1(G / "m1-nointro.md", pool, "normal", apply_intro=False)
  for a, b in (("m1.md", "p4a.md"), ("m1-counts1.md", "p4a-counts1.md"), ("m1-copy1.md", "p4a-copy1.md")):   # names gate_p4a's checks expect
    (G / b).write_bytes((G / a).read_bytes())
  return pool, info


# ---- 1 static
def check_static(orig, pool, info):
  rom = (G / "m1.md").read_bytes()
  sites = all(rom[a:a + len(n)] == n and orig[a:a + len(o)] == o for a, o, n in m1.SITES + m1.TEXTS)
  code = assemble(m1.WORLDCODE_SRC, m1.WC_ORG, m1.WC_SYMS, tag="worldcode-gate")
  lo, hi = m1.WC_ORG, m1.WC_ORG + len(code)
  free = (len(orig) <= lo or set(orig[lo:hi]) == {0xFF}) and rom[lo:hi] == code and offsets.FREE_ROM[1] < lo
  counts, bases = p4a.read_header(rom)
  bound = info["pool_end"] <= m1.WC_ORG and all(c <= 128 for c in counts)
  texts = m1.sign_texts(rom)
  sg = all(texts[(k, i)] == signs.generic_text(k, i) for (k, i) in texts)
  check(f"static: {len(m1.SITES)} code sites + {len(m1.TEXTS)} strings = originals asserted and patched; routine {len(code)} B at {lo:#x} free; pool end {info['pool_end']:#x} <= {lo:#x}; "
        f"counts {counts} <= 128; generic signs ({len(texts)})", sites and free and bound and sg,
        f"sites {sites} free {free} bound {bound} signs {sg}")
  before = len(gate_p4a.results)
  gate_p4a.B = G
  with contextlib.redirect_stdout(io.StringIO()):
    gate_p4a.check_static(orig, pool, info, info)
    gate_p4a.check_readers()
  new = gate_p4a.results[before:]
  check("static: gate_p4a hook/pool/readers/checker logic holds for the M1 + world-code ROM", len(new) == 3 and all(new), f"{sum(new)}/{len(new)}")
  (name, ok, detail), = intro.verify(rom, orig)
  check(f"static: intro screens: {detail}", ok)
  ok = all(m1.decode(m1.encode(t, s)) == (t, s & 0x3FFF) for t, s in (((1, 2, 1, 2), 0x0495), ((127, 0, 5, 99), 0x3FFF), ((0, 0, 0, 0), 0)))
  check("static: Python encode/decode agree (note example (1,1,1,0), 0x0492 -> A1CAQAJEQT)", ok and m1.encode((1, 1, 1, 0), 0x0492) == "A1CAQAJEQT")


# ---- 2-5 UI runs
def world_steps(name, tuple_, cls, diff, wait):
  L = ([f"wait {wait}"] if wait else []) + ["p4b_boot"]
  L += [f"poke8 {offsets.RAM_MAP_IDX + k:X} {i:02X}" for k, i in enumerate(tuple_)] + [f"poke8 {offsets.RAM_MAP_FORCE:X} {p4a.FORCE_MAGIC:X}"]
  L += [f"p4b_title {cls}"]
  L += (["press Up 2", "wait 12"] if diff == 0 else ["press Down 2", "wait 12"] * (diff - 1))
  L += ["press Start", "wait 180", "press Start", "waitram8 FFE472 01 1500", "wait 20", f"dumpram p4b/{name}-a.bin",
        "p4b_getpw", f"p4b_text p4b/{name}-codes.txt", f"snap g-{name}-code", "p4b_leave", "peek8 FFE472",
        "p4b_getpw", f"p4b_text p4b/{name}-codes.txt", "p4b_leave", "peek8 FFE472", f"dumpram p4b/{name}-b.bin"]
  return L


def roundtrip_steps(name, code):
  return ["p4b_boot", "p4b_title 4", f"p4b_pwtype {code}", "press Start", "waitram8 FFE472 01 1500", "wait 20", f"dumpram p4b/{name}.bin"]


def run_ui(rom):
  """All UI runs in parallel; returns {key: (log, rc)}."""
  (ROOT / "build/mame/p4b").mkdir(parents=True, exist_ok=True)
  for f in (ROOT / "build/mame/p4b").glob("w*-codes.txt"):
    f.unlink()
  jobs = {}
  with cf.ThreadPoolExecutor(8) as ex:
    for n, t, c, d, w in WORLDS:
      jobs[n] = ex.submit(mame, rom, f"g-{n}", world_steps(n, t, c, d, w))
    menu = ["p4b_boot", "p4b_title 4", "snap g-m1-entry", "p4b_pwtype AAAAAAAAAA", "p4b_text", "peek8 FF9A9B", "snap g-m1-typed"]
    jobs["menu"] = ex.submit(mame, rom, "g-menu", menu)
    jobs["menu-ow"] = ex.submit(mame, rom, "g-menu-ow", p4b_flows.new_game(0) + ["press A", "wait 30", "snap g-m1-ow"])
    base = str(ROOT / "build/base.md")
    jobs["base"] = ex.submit(mame, base, "g-base", ["p4b_boot", "p4b_title 4", "snap g-base-entry"])
    jobs["base-ow"] = ex.submit(mame, base, "g-base-ow", p4b_flows.new_game(0) + ["press A", "wait 30", "snap g-base-ow"])
    res = {k: f.result() for k, f in jobs.items()}
  return res


def png_diff_box(a, b, skip=None):
  """Bounding box (x0, y0, x1, y1), exclusive ends as PIL's getbbox, of the pixels that differ; None if equal. Pure Python (no PIL in .venv).
  skip = (x0, y0, x1, y1): ignore that box, exclusive ends (e.g. the in-game menu's animated cursor arrow)."""
  from render_map import read_png
  A, B = (read_png(p4b_flows.SNAP / f"{n}.png") for n in (a, b))
  if (A.w, A.h) != (B.w, B.h):
    return (0, 0, max(A.w, B.w), max(A.h, B.h))
  xs, ys = [], []
  for y in range(A.h):
    ra, rb = A.data[y * A.w * 3:(y + 1) * A.w * 3], B.data[y * B.w * 3:(y + 1) * B.w * 3]
    if ra != rb:
      d = [x for x in range(A.w) if ra[3 * x:3 * x + 3] != rb[3 * x:3 * x + 3] and not (skip and skip[0] <= x < skip[2] and skip[1] <= y < skip[3])]
      if d:
        xs += [d[0], d[-1]]
        ys.append(y)
  return (min(xs), ys[0], max(xs) + 1, ys[-1] + 1) if ys else None


def check_menus(res):
  log = res["menu"][0]
  entry_diff = png_diff_box("g-m1-entry", "g-base-entry")
  typed = p4b_flows.parse_texts(log)
  pos = re.findall(r"peek8\tFF9A9B\t(\w+)", log)
  ok_entry = bool(typed) and typed[0][1][:10] == "A" * 10 and set(typed[0][1][10:]) <= {"."}
  wrap = pos[:1] == ["0"]
  check("menus: start menu entry 4 = world-code screen (differs from the password screen; 10 slots: 10 typed symbols wrap the cursor to 0)",
        ok_entry and wrap and bool(entry_diff), f"entry screen differs in {entry_diff}; typed {typed[:1]}; cursor after 10 = {pos[:1]}")
  # the cursor arrow (x 32-47, on the first item: y 64-87) animates; its phase depends on the frame of the snap (the title screen's timing changed in iteration 2)
  ow = png_diff_box("g-m1-ow", "g-base-ow", skip=(32, 64, 48, 88))
  texts = [p4b_flows.parse_texts(res[n][0]) for n, *_ in WORLDS]
  ten = all(len(t) == 2 and all(k == "show" and len(c) == 10 for k, c in t) for t in texts)
  left = all("TRYWAIT-TIMEOUT" not in res[n][0] and re.findall(r"peek8\tFFE472\t(\w+)", res[n][0])[:2] == ["1", "1"] for n, *_ in WORLDS)
  # the in-game menu's last item (y ~ 160) is the only thing that differs; box region for the item row
  last_item = bool(ow) and ow[1] >= 150
  check('menus: in-game menu differs from the original only in the last item (now "World code"); code screen shows 10 symbols; Start leaves (overworld flag 1)',
        last_item and ten and left, f"menu diff box {ow}; ten-symbol screens {ten}; left with Start {left}")


def check_agreement(res):
  rows, ok = [], True
  for n, t, c, d, w in WORLDS:
    a, b = dump(f"{n}-a"), dump(f"{n}-b")
    texts = p4b_flows.parse_texts(res[n][0])
    if len(a) != 0x10000 or len(texts) != 2:
      ok = False
      rows.append(f"{n}: run failed")
      continue
    seed = u16(a, offsets.RAM_WORLD_SEED)
    want = m1.encode(tup(a), seed)
    good = tup(a) == t and a[0xE7AC] == c and a[0xE7F2] == d and texts[0][1] == want and texts[1][1] == texts[0][1] and tup(b) == tup(a)
    ok &= good
    rows.append(f"{n} {''.join(map(str, t))} c{c} d{d} seed {seed:04X} -> {want}{'' if good else ' MISMATCH shown ' + str([x[1] for x in texts]) + ' ram c%d d%d' % (a[0xE7AC], a[0xE7F2])}")
  check("encoder agreement: code shown in game == encode(RAM tuple, RAM seed), same code on a 2nd call, class/difficulty as chosen", ok, "; ".join(rows))
  return {n: m1.encode(tup(dump(f"{n}-a")), u16(dump(f"{n}-a"), offsets.RAM_WORLD_SEED)) for n, *_ in WORLDS if dump(f"{n}-a")}


def check_roundtrip(rom, codes):
  with cf.ThreadPoolExecutor(8) as ex:
    futs = {n: ex.submit(mame, rom, f"g-rt-{n}", roundtrip_steps(f"{n}-rt", codes[n])) for n in codes}
    logs = {n: f.result()[0] for n, f in futs.items()}
  rows, ok = [], True
  for n, t, c, d, w in WORLDS:
    a, b = dump(f"{n}-a"), dump(f"{n}-rt")
    if len(b) != 0x10000 or "TIMEOUT" in logs[n]:
      ok = False
      rows.append(f"{n}: did not start")
      continue
    res = p4b_world.compare(a, b)
    res["map RAM"] = p4b_world.map_diff_nonchest(a, b)
    same = [k for k in p4b_world.FIELDS if not res[k]]
    meta = tup(b) == tup(a) and u16(b, offsets.RAM_WORLD_SEED) == u16(a, offsets.RAM_WORLD_SEED) and b[0xE7AC] == c and b[0xE7F2] == d and res["artifact positions"] == 0
    good = meta and len(same) == len(p4b_world.FIELDS)
    ok &= good
    rows.append(f"{n} {codes[n]} {'ok' if good else 'DIFF ' + str({k: v for k, v in res.items() if v and k != 'other RAM'})}")
  check("round trip: code typed at the title starts the same world (tuple, seed, class, difficulty, map RAM minus chest re-rolls, castles, sceptre, chests, orb, monsters)", ok, "; ".join(rows))


def check_invalid(rom, codes):
  good = codes["w1"]
  sym = "A" if good[-1] != "A" else "B"
  typo = good[:-1] + sym
  assert m1.decode(typo) is None and m1.decode("AAAAAAAAAB") is None
  steps = (["p4b_boot", "p4b_title 4", f"p4b_pwtype {typo}", "snap g-inv-typed", "press Start", "wait 40", "snap g-inv-bad", "peek8 FFE472", "peek8 FF5629",
            "press Start", "wait 20", "snap g-inv-clear", f"p4b_pwtype {good}", "press Start", "waitram8 FFE472 01 1500", "wait 20", "dumpram p4b/g-inv.bin"])
  # also rejected by the patch: an index >= the pool count (AYAAAA1AAQ = index 3 with N = 3) and nonzero pad bits (AAAAAAAABR)
  extra = {"g-inv-range": "AYAAAA1AAQ", "g-inv-pad": "AAAAAAAABR"}
  with cf.ThreadPoolExecutor(5) as ex:
    fx = {n: ex.submit(mame, rom, n, ["p4b_boot", "p4b_title 4", f"p4b_pwtype {c}", "press Start", "wait 60", f"snap {n}", "peek8 FFE472"])
          for n, c in extra.items()}
    f1 = ex.submit(mame, rom, "g-inv", steps)
    f2 = ex.submit(mame, rom, "g-inv-aaab", ["p4b_boot", "p4b_title 4", "p4b_pwtype AAAAAAAAAB", "press Start", "wait 60", "snap g-inv-aaab", "peek8 FFE472"])
    f3 = ex.submit(mame, rom, "g-inv-allA", ["p4b_boot", "p4b_title 4", "p4b_pwtype AAAAAAAAAA", "press Start", "wait 400", "snap g-inv-allA", "peek8 FFE472", "peek8 FF5624"])
    (log, _), (log2, _), (log3, _) = f1.result(), f2.result(), f3.result()
  hs = [p4b_flows.banner_hash(n) for n in ("g-inv-typed", "g-inv-bad", "g-inv-clear")]
  flags = re.findall(r"peek8\t(?:FFE472|FF5629)\t(\w+)", log)
  r = dump("g-inv")
  retry = len(r) == 0x10000 and tup(r) == m1.decode(good)[0] and u16(r, offsets.RAM_WORLD_SEED) == m1.decode(good)[1]
  bad_ok = hs[0] != hs[1] and hs[0] == hs[2] and flags[:2] == ["0", "0"]
  h2 = (p4b_flows.banner_hash("g-inv-aaab") == hs[1]) and re.findall(r"peek8\tFFE472\t(\w+)", log2)[-1:] == ["0"]
  hx = {c: p4b_flows.banner_hash(n) == hs[1] and re.findall(r"peek8\tFFE472\t(\w+)", fx[n].result()[0])[-1:] == ["0"] for n, c in extra.items()}
  h2 = h2 and all(hx.values())
  ow3 = re.findall(r"peek8\tFFE472\t(\w+)", log3)[-1:]
  check("invalid codes: one-symbol typo, 'AAAAAAAAAB', an out-of-range index and nonzero pad bits show the game's banner and do not start; corrected retry starts the right world", bad_ok and h2 and retry,
        f"typo {typo}: banner changed {hs[0] != hs[1]}, started {flags[:1] == ['1']}; AAAAAAAAAB, index out of range, pad bits rejected {h2} {hx}; retry {retry}")
  allA = ow3 == ["1"]
  print(f"      all-'A' code (valid by the spec: check 0, pad 0, tuple 0000, seed 0): {'accepted, starts class 0 Easy on original maps' if allA else 'rejected'} "
        f"(overworld flag {ow3})", flush=True)


# ---- i2: Random/Classic start choice and the ARECH dragon code
MAP_MODE = m1.MAP_MODE   # u8: 1 = Classic Map on the title, else Random
ARMY_TYPES, ARMY_COUNTS, LEAD_BASE, LEAD_CUR = (a & 0xFFFF for a in (m1.RAM_ARMY_TYPE, m1.RAM_ARMY_COUNT, m1.RAM_LEAD, m1.RAM_LEAD_CUR))   # offsets into the 64 KB RAM dump
I2_REJECT = {"ARECHA": "g-i2-rej6", "AREC": "g-i2-rej4", "ARECX": "g-i2-rejx"}


def peeks(log, addr):
  """Values (hex strings) of every `peek8 addr` in a log, in order."""
  return re.findall(rf"peek8\t{addr}\t(\w+)", log)


def i2_title_steps():
  """Power-on, title: map line toggles with Up/Down (not on entry 4); Right/Left still cycle the class."""
  return ["p4b_boot", "peek8 FF5644", "snap g-i2-t0", "press Up 2", "wait 20", "peek8 FF5644", "snap g-i2-t1", "press Down 2", "wait 20", "peek8 FF5644",
          "snap g-i2-t2", "p4b_titlesel 2", "peek8 FFE7AC", "press Left 2", "wait 24", "peek8 FFE7AC", "p4b_titlesel 4", "peek8 FFE7AC",
          "press Up 2", "wait 20", "peek8 FF5644", "press Down 2", "wait 20", "peek8 FF5644"]


def i2_classic_steps():
  return ["p4b_boot", "press Up 2", "wait 20", "peek8 FF5644", "p4b_title 0", "press Start", "wait 180", "press Start", "waitram8 FFE472 01 1500", "wait 20",
          "dumpram p4b/i2-classic.bin", "p4b_getpw", "p4b_text", "p4b_leave", "peek8 FFE472"]


def i2_dragon_steps(name, wait, classic):
  """ARECH at the entry screen; `classic` toggles Classic Map on the title first (the dragon must ignore it)."""
  L = ([f"wait {wait}"] if wait else []) + ["p4b_boot"] + (["press Up 2", "wait 20", "peek8 FF5644"] if classic else [])
  return L + ["p4b_title 4", "p4b_pwtype ARECH", "press Start", "waitram8 FFE472 01 1500", "wait 20", f"dumpram p4b/{name}.bin", "p4b_getpw", "p4b_text",
              "p4b_leave", "press B 4", "trywait8 FFE5B6 02 300", "wait 10", "peek8 FFE5B6", f"snap {name}-fly"]


def i2_reject_steps(code, name):
  return ["p4b_boot", "p4b_title 4", f"p4b_pwtype {code}", f"snap {name}-typed", "press Start", "wait 40", f"snap {name}-bad", "peek8 FFE472"]


def map_bad(ram, rom_bytes, orig, idx):
  """Number of map RAM tiles that differ from p4a.expected_ram_map, judged as gate_p4a.map_matches does (re-rolled reward spots and an
  army that rolled on one and moved are allowed)."""
  return gate_p4a.map_matches(ram, p4a.expected_ram_map(rom_bytes, orig, idx))[1]


def army(ram):
  """(types, counts, base leadership, current leadership) from a RAM dump."""
  return (list(ram[ARMY_TYPES:ARMY_TYPES + 5]), [u16(ram, 0xFF0000 + ARMY_COUNTS + 2 * k) for k in range(5)],
          u16(ram, 0xFF0000 + LEAD_BASE), u16(ram, 0xFF0000 + LEAD_CUR))


def run_i2(rom):
  """All i2 runs in parallel; returns {key: log}."""
  jobs = {}
  with cf.ThreadPoolExecutor(8) as ex:
    jobs["title"] = ex.submit(mame, rom, "g-i2-title", i2_title_steps())
    jobs["classic"] = ex.submit(mame, rom, "g-i2-classic", i2_classic_steps())
    jobs["plain"] = ex.submit(mame, rom, "g-i2-plain", p4b_flows.new_game(0) + ["peek8 FF5628", "peek8 FF5644", "dumpram p4b/i2-plain.bin"])
    for n, w, c in (("i2-d1", 0, False), ("i2-d2", 37, False), ("i2-d3", 0, True)):
      jobs[n] = ex.submit(mame, rom, f"g-{n}", i2_dragon_steps(n, w, c))
    for code, n in I2_REJECT.items():
      jobs[n] = ex.submit(mame, rom, f"g-{n}", i2_reject_steps(code, n))
    return {k: f.result()[0] for k, f in jobs.items()}


def check_i2_title(logs):
  log = logs["title"]
  mm = peeks(log, "FF5644")
  cls = peeks(log, "FFE7AC")
  box, back = png_diff_box("g-i2-t0", "g-i2-t1"), png_diff_box("g-i2-t0", "g-i2-t2")
  toggled = mm[:3] == ["0", "1", "0"] and bool(box) and box[3] < 110 and back is None
  entry4 = mm[3:5] == ["0", "0"] and cls == ["2", "1", "4"]
  check("i2 title: map line visible (top box differs after Up, restored after Down), MAP_MODE 0 -> 1 -> 0; entry 4: Up/Down leave MAP_MODE; Right/Left cycle the class",
        toggled and entry4, f"MAP_MODE {mm}, class {cls}, diff box {box}, restored {back is None}")


def i2_rt_job(rom, code, name):
  return mame(rom, f"g-{name}", roundtrip_steps(name, code))[0]


def check_i2_classic(rom, rom_bytes, orig, logs):
  a = dump("i2-classic")
  texts = p4b_flows.parse_texts(logs["classic"])
  if len(a) != 0x10000 or not texts:
    check("i2 Classic: Up on the title, new game -> maps 0000", False, "run failed")
    return
  seed = u16(a, offsets.RAM_WORLD_SEED)
  want = m1.encode((0, 0, 0, 0), seed)
  bad = map_bad(a, rom_bytes, orig, (0, 0, 0, 0))
  state = tup(a) == (0, 0, 0, 0) and a[0x5628] == 0xA5 and a[0x5629] == 0x5A and a[0xE7F2] == 1 and a[0xE7AC] == 0
  code_ok = texts[0][1] == want and m1.decode(texts[0][1]) == ((0, 0, 0, 0), seed & 0x3FFF)
  _ = i2_rt_job(rom, want, "i2-classic-rt")
  b = dump("i2-classic-rt")
  rt = len(b) == 0x10000 and tup(b) == (0, 0, 0, 0) and u16(b, offsets.RAM_WORLD_SEED) == u16(a, offsets.RAM_WORLD_SEED)
  check("i2 Classic: Up on the title -> tuple 0000, force A5, state 5A, map RAM == expected_ram_map (0,0,0,0), in-game code == encode and decodes to 0000; typed at power-on restarts it",
        state and bad == 0 and code_ok and rt, f"tuple {tup(a)} force {a[0x5628]:02X} state {a[0x5629]:02X} seed {seed:04X} bad tiles {bad} code {texts[0][1]} want {want} round trip {rt}")


def check_i2_plain(rom_bytes, logs):
  r = dump("i2-plain")
  force, mode = peeks(logs["plain"], "FF5628"), peeks(logs["plain"], "FF5644")
  counts = p4a.read_header(rom_bytes)[0]
  ok = len(r) == 0x10000 and force[:1] != ["A5"] and mode[:1] == ["0"] and all(i < max(n, 1) for i, n in zip(tup(r), counts))
  check("i2 default: a plain new game stays on the random path (force byte != A5, MAP_MODE 0, tuple inside the pool)", ok, f"force {force} MAP_MODE {mode} tuple {tup(r) if r else None}")


def check_i2_dragon(rom, rom_bytes, logs):
  rows, ok, worlds, codes = [], True, {}, {}
  counts = p4a.read_header(rom_bytes)[0]
  for n in ("i2-d1", "i2-d2", "i2-d3"):
    a, log = dump(n), logs[n]
    texts = p4b_flows.parse_texts(log)
    if len(a) != 0x10000 or not texts:
      ok = False
      rows.append(f"{n}: run failed")
      continue
    seed = u16(a, offsets.RAM_WORLD_SEED)
    types, cnt, lead, cur = army(a)
    good = (types == [24, 0xFF, 0xFF, 0xFF, 0xFF] and cnt == [5, 0, 0, 0, 0] and lead == 1000 and cur == 1000 and a[0xE7AC] == 0 and a[0xE7F2] == 0
            and a[0x5628] == 0 and a[0x5629] == 0 and all(i < max(c, 1) for i, c in zip(tup(a), counts)) and (seed >> 10) == 0
            and texts[0][1] == m1.encode(tup(a), seed) and peeks(log, "FFE5B6")[-1:] == ["2"])
    if n == "i2-d3":
      good = good and peeks(log, "FF5644")[:1] == ["1"]   # Classic was on; the dragon still got a random world
    ok &= good
    worlds[n], codes[n] = (tup(a), seed), texts[0][1]
    rows.append(f"{n} {''.join(map(str, tup(a)))} seed {seed:04X} {texts[0][1]} {'ok' if good else 'BAD army %s %s lead %d/%d c%d d%d force %02X state %02X fly %s' % (types, cnt, lead, cur, a[0xE7AC], a[0xE7F2], a[0x5628], a[0x5629], peeks(log, 'FFE5B6'))}")
  differ = len({worlds.get("i2-d1"), worlds.get("i2-d2")}) == 2 and "i2-d1" in worlds and "i2-d2" in worlds
  check("i2 dragon: ARECH + Start starts a random world as Knight/Easy with Dragons x5, leadership 1000, force 0, state 0, indexes < pool, seed < 1024, code == encode, B flies ($FFE5B6 = 2); "
        "also with Classic on; two power-ons differ", ok and differ, "; ".join(rows) + f"; worlds differ {differ}")
  return codes


def check_i2_dragon_rt(rom, codes):
  with cf.ThreadPoolExecutor(4) as ex:
    futs = {n: ex.submit(i2_rt_job, rom, c, f"{n}-rt") for n, c in codes.items() if n in ("i2-d1", "i2-d2")}
    for f in futs.values():
      f.result()
  rows, ok = [], bool(futs)
  for n in futs:
    a, b = dump(n), dump(f"{n}-rt")
    if len(a) != 0x10000 or len(b) != 0x10000:
      ok = False
      rows.append(f"{n}: did not start")
      continue
    types, cnt, lead, cur = army(b)
    good = tup(a) == tup(b) and u16(a, offsets.RAM_WORLD_SEED) == u16(b, offsets.RAM_WORLD_SEED) and types[:2] == [2, 8] and cnt[:2] == [20, 2] and lead == 100
    ok &= good
    rows.append(f"{n} {codes[n]} {'ok' if good else 'BAD types %s counts %s lead %d tuple %s/%s' % (types, cnt, lead, tup(a), tup(b))}")
  check("i2 dragon code round trip: the shown code typed at power-on gives the same tuple and seed with the Knight's army (types 2, 8; counts 20, 2) and leadership 100", ok, "; ".join(rows))


def check_i2_reject(logs):
  rows, ok = [], True
  for code, n in I2_REJECT.items():
    typed, bad = p4b_flows.banner_hash(f"{n}-typed"), p4b_flows.banner_hash(f"{n}-bad")
    flag = peeks(logs[n], "FFE472")[-1:]
    good = typed != bad and flag == ["0"]
    ok &= good
    rows.append(f"{code} banner changed {typed != bad}, started {flag != ['0']}")
  check("i2 rejected: ARECHA, AREC and ARECX show the banner and do not start", ok, "; ".join(rows))


def check_i2(rom):
  rom_bytes, orig = Path(rom).read_bytes(), Rom.load().original
  logs = run_i2(rom)
  check_i2_title(logs)
  check_i2_classic(rom, rom_bytes, orig, logs)
  check_i2_plain(rom_bytes, logs)
  codes = check_i2_dragon(rom, rom_bytes, logs)
  check_i2_dragon_rt(rom, codes)
  check_i2_reject(logs)
  check_intro(rom)


# ---- 8c intro screens (kb/intro.py, asm/intro.s)
INTRO_STEPS = ["wait 1000", "snap {n}-title", "wait 300", "snap {n}-heroes", "press Start", "wait 40", "snap {n}-select"]


def pixel_diff(a, b, w=320):
  """(number of differing pixels, bounding box x0, y0, x1, y1 exclusive or None) of two RGB byte strings."""
  if a is None or b is None or len(a) != len(b):
    return -1, None
  d = [i // 3 for i in range(0, len(a), 3) if a[i:i + 3] != b[i:i + 3]]
  if not d:
    return 0, None
  xs, ys = [i % w for i in d], [i // w for i in d]
  return len(d), (min(xs), min(ys), max(xs) + 1, max(ys) + 1)


def check_intro(rom):
  """Title, heroes picture before Start, hero select after Start: rom vs the composed expectation and vs m1-nointro.md."""
  from render_map import read_png, write_png
  ref = str(G / "m1-nointro.md")
  with cf.ThreadPoolExecutor(2) as ex:
    jobs = [ex.submit(mame, r, n, [s.format(n=n) for s in INTRO_STEPS]) for r, n in ((rom, "g-intro-new"), (ref, "g-intro-ref"))]
    for j in jobs:
      j.result()

  def img(n):
    p = p4b_flows.SNAP / f"{n}.png"
    return read_png(p).data if p.exists() else None

  orig = Rom.load().original
  w, h, want = intro.expected_title(orig)
  write_png(G / "intro-title-expected.png", w, h, want)
  n, box = pixel_diff(img("g-intro-new-title"), want)
  n_ref, box_ref = pixel_diff(img("g-intro-ref-title"), want)
  check("intro title: snapshot == kb.intro.expected_title (original tiles + scepter one row lower + subtitle asset) pixel for pixel; the unpatched title differs",
        n == 0 and n_ref > 0, f"{n} px differ (bbox {box}); unpatched title differs in {n_ref} px, bbox {box_ref}")
  ref_h = img("g-intro-ref-heroes")
  want_h = intro.expected_heroes(orig, ref_h) if ref_h else None
  if want_h:
    write_png(G / "intro-heroes-expected.png", w, h, want_h)
  n, box = pixel_diff(img("g-intro-new-heroes"), want_h)
  n_ref, box_ref = pixel_diff(img("g-intro-new-heroes"), ref_h)
  check("intro heroes before Start: snapshot == unpatched screen + box (7,1,27,4) + \"King's Bounty:\" / \"Many Worlds Mod\" from the ROM font, pixel for pixel",
        n == 0 and box_ref is not None and box_ref[0] >= 56 and box_ref[1] >= 8 and box_ref[2] <= 272 and box_ref[3] <= 40,
        f"{n} px differ from the expectation (bbox {box}); {n_ref} px differ from the unpatched screen, bbox {box_ref} (box 56,8-272,40)")
  n, box = pixel_diff(img("g-intro-new-select"), img("g-intro-ref-select"))
  check("intro hero select after Start: identical to the ROM without the intro patch, pixel for pixel", n == 0, f"{n} px differ (bbox {box})")


# ---- 6 golden etc. (gate_p4a on the M1 build)
def run_p4a_checks(orig):
  gate_p4a.B = G
  gate_p4a.GOLDEN_VARIANTS["counts1"] = ("build/p4b/gate/m1-counts1.md", None, gate_p4a.GOLDEN_VARIANTS["counts1"][2])
  gate_p4a.GOLDEN_VARIANTS["force0"] = ("build/p4b/gate/m1.md", (0, 0, 0, 0), gate_p4a.GOLDEN_VARIANTS["force0"][2])
  gate_p4a.GOLDEN_VARIANTS["copy1"] = ("build/p4b/gate/m1-copy1.md", (1, 1, 1, 1), gate_p4a.GOLDEN_VARIANTS["copy1"][2])
  # Intro screens (kb/intro.py): the intro patch changes the title load's timing, so the VBlank that interrupted the original title
  # decompression with SP = $FF8AF8 (0x29E74 movem.l d0/a0-a1,-(a7), frame ~895: writes $FF8AEE-$FF8AF3) no longer lands that deep;
  # those 6 dead-stack bytes keep an older value (0x2A066, the publisher-logo intro). MEASURED with a write tap for the first intro
  # build (literal-only title blobs; build/intro/tap-intro.txt, tap-nointro.txt): m1.md vs m1-nointro.md differ only there (live RAM
  # identical). The current build (hooks 0x14DC/0x14E8 add ~2 frames of tile building) still shows dead-stack differences from
  # $FF8AEE (MEASURED, build/p4b/gate/p4a-golden.txt); that the same VBlank causes them is inferred. The M1 windows start 18 bytes
  # lower than gate_p4a's own (P4a builds have no intro patch, their calibration stays as it is).
  gate_p4a.DEAD_WINDOWS = {"base": [(0xFF8AEE, 0xFF8B6A)], "copy1": [(0xFF8AEE, 0xFF8B6A), (0xFF9A80, 0xFF9B6A)]}
  for name, fn in (("golden", gate_p4a.check_golden), ("timing", lambda: gate_p4a.check_timing(orig)), ("force", lambda: gate_p4a.check_force(orig)),
                   ("save state", lambda: gate_p4a.check_savestate(orig))):
    before = len(gate_p4a.results)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
      fn()
    new = gate_p4a.results[before:]
    lines = [l for l in buf.getvalue().splitlines() if l.startswith(("PASS", "FAIL"))]
    (G / f"p4a-{name.replace(' ', '-')}.txt").write_text(buf.getvalue())
    check(f"normal new game as P4a on the M1 build, {name}: {sum(new)}/{len(new)} gate_p4a checks pass", bool(new) and all(new),
          "; ".join(l[:110] for l in lines if l.startswith("FAIL")) or (lines[-1][:160] if lines else ""))


# ---- 7, 8
def run_completion_and_tour():
  t0 = time.time()
  procs = {}
  for k, (t, seed) in COMPLETION.items():
    code = m1.encode(t, seed)
    tsv = G / f"completion-{k}.tsv"
    cmd = f"{PY} tools/completion/batch.py build/p4b/gate/m1.md --stage full --jobs 1 --force --world-code {code} --tsv {tsv.relative_to(ROOT)}"
    procs[k] = (code, tsv, subprocess.Popen(cmd, shell=True, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
  d = gate_p4a.tuple_dir(TOUR[0])
  code_t = m1.encode(*TOUR)
  tour = subprocess.Popen(f"{PY} tools/p4b_tour.py --world-code {code_t} --rom build/p4b/gate/m1.md --plan-from {d.relative_to(ROOT)} --continent 0 --name p4btour-{code_t}",
                          shell=True, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
  rows = []
  for k, (code, tsv, p) in procs.items():
    out, _ = p.communicate()
    lines = tsv.read_text().splitlines() if tsv.exists() else []
    cols = lines[1].split("\t") if len(lines) > 1 else []
    rows.append((k, code, cols[2] if len(cols) > 2 else "NO ROW", cols[3][:70] if len(cols) > 3 else out[-100:], cols[4] if len(cols) > 4 else ""))
  check("completion runner (full: 17 villains, 8 artifacts, sceptre) on worlds started from a world code", all(r[2] == "PASS" for r in rows),
        "; ".join(f"{k} {c}: {res} {why} {fr} frames" for k, c, res, why, fr in rows) + f"; {round(time.time() - t0)} s")
  out, _ = tour.communicate()
  m = re.search(r"(\d+/\d+ targets)", out)
  check(f"tour bot on a code-started world ({code_t}, continent 0): every town and castle", tour.returncode == 0, (m.group(1) if m else out.strip().splitlines()[-1][:120]) + f"; {round(time.time() - t0)} s")


def check_earlier():
  t0 = time.time()
  code, out = sh(f"{PY} tools/gate_p4a.py --skip-earlier")
  m = re.search(r"P4a gate: (\d+)/(\d+) checks pass", out)
  check("earlier gate P4a (full, read only) still passes", code == 0 and bool(m) and m.group(1) == m.group(2), (m.group(0) if m else out.strip()[-100:]) + f"; {round(time.time() - t0)} s")
  code, out = sh("tools/gate.sh P2")
  m = re.search(r"P2 gate: (\d+)/(\d+) checks pass", out)
  check("earlier gate P2 (read only) still passes", code == 0 and bool(m) and m.group(1) == m.group(2), m.group(0) if m else out.strip()[-100:])


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--quick", action="store_true", help="static checks only")
  ap.add_argument("--skip-earlier", action="store_true")
  ap.add_argument("--only", choices=["static", "ui", "i2", "golden", "completion"])
  ap.add_argument("--i2-rom", help="run the i2 checks (start choice, dragon code) on this ROM instead of the gate's own M1 build, e.g. the release ROM")
  a = ap.parse_args()
  orig = Rom.load().original
  pool, info = build(orig)
  rom = str(G / "m1.md")
  check_static(orig, pool, info)
  if a.quick or a.only == "static":
    pass
  else:
    if a.only in (None, "ui"):
      res = run_ui(rom)
      check_menus(res)
      codes = check_agreement(res)
      if len(codes) == len(WORLDS):
        check_roundtrip(rom, codes)
        check_invalid(rom, codes)
    if a.only in (None, "i2"):
      check_i2(a.i2_rom or rom)
    if a.only in (None, "golden"):
      run_p4a_checks(orig)
    if a.only in (None, "completion"):
      run_completion_and_tour()
    if a.only is None and not a.skip_earlier:
      check_earlier()
  print(f"P4b gate: {sum(results)}/{len(results)} checks pass in {round(time.time() - t_start)} s")
  sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
  main()
