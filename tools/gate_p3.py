#!/usr/bin/env python3
"""P3 gate (art generators for all four continents, iteration 2: pools of 20): tools/gate.sh P3 [--quick].
--quick skips the emulator runs (re-touring a sample of picks) and runs only stage 1 of the completion runner (tools/completion)
instead of the full game.

The picks come from a pool run (build/pool/NAME/pick.json, written by `tools/pool.py select`). Without one (a fresh clone) the
gate checks the committed pick lists (picks/NAME.json; the maps are regenerated from the ROM by kb/picks.py into the same
build/pool/NAME/all/ cache) and skips the four checks that need the pool run's own records: the contact sheets, the recorded
tour and completion results, and docs/p3-report.md (statistics over every generated seed). Tours and completion runs on the
picked maps are also covered by the P4a and P5 gates."""

import re
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import mapcheck, pool  # noqa: E402
import repo_scan  # noqa: E402

QUICK = "--quick" in sys.argv
PY = sys.executable
NAMES = pool.NAMES                    # continentia, forestria, archipelia, saharia
PICKS = 20                            # iteration 2: 20 looked-at maps per continent
TOTAL = PICKS * len(NAMES)
SHEETS = ROOT / "build/p3"
WALL_FLOOR = {"continentia": 0.5, "forestria": 0.5, "archipelia": 0.25, "saharia": 0.5}   # wall pieces as ranges, not stubs (Archipelia: see CHANGELOG known limits)
# Archipelia only (documented exception, docs/engine.md "Wall pieces" and docs/p3-report.md): the share its 20 picks reach
# (best of 120 seeds by wall pieces, looked at), not 0.5x: its site-to-site corridors on the main island cut the walls apart.
# That floor guards against regressions only; Archipelia's quality bar is looking at the picks.
results = []
POOL_RUN = all((pool.pool_path(n) / "pick.json").exists() for n in NAMES)


def check(name, ok, detail=""):
  results.append(ok)
  print(f"{'PASS' if ok else 'FAIL'}  {name}{': ' + detail if detail else ''}")


def run(cmd, timeout=3600):
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
  return p.returncode, p.stdout + p.stderr


def unittest_summary(out):
  m = re.search(r"Ran (\d+) tests? in [\d.]+s\s+(OK|FAILED[^\n]*)", out)
  return (m.group(1), m.group(2)) if m else ("0", "no result")


def load_picks():
  """{name: [seeds]}: the pool run's picks, else the committed pick lists (their maps regenerated into the pool cache)."""
  import json
  if POOL_RUN:
    return {n: json.loads((pool.pool_path(n) / "pick.json").read_text())["seeds"] for n in NAMES}
  from kb import picks as picks_mod
  from kb.rom import rom_path
  lists = {n: picks_mod.load(n) for n in NAMES}
  picks_mod.maps(lists, pool.pool_path(NAMES[0]).parent, rom_path())
  return {n: [m["seed"] for m in lists[n]["maps"]] for n in NAMES}


def skip(name):
  print(f"SKIP  {name}: no pool run in build/pool (committed picks/NAME.json checked instead)")


def theme_ok(name, shares):
  """Per-continent theme test on the picks' mean terrain shares (water, grass, desert, mountains, woods; sites masked)."""
  w, g, d, m, f = shares
  if name == "saharia":                 # the original: desert 32%, mountains 22%
    return d >= 0.25 and d > max(m, f), f"desert {d:.0%} (largest terrain class), mountains {m:.0%}, grass {g:.0%}"
  if name == "forestria":
    return f >= 0.20 and f > max(d, m), f"woods {f:.0%} (largest terrain class besides grass and water), mountains {m:.0%}, grass {g:.0%}"
  if name == "archipelia":
    return w >= 0.50, f"water {w:.0%}"
  return min(m, f) >= 0.05 and g + d + m + f <= 0.75 and max(g, d, m, f) <= 0.60, f"mixed: grass {g:.0%} desert {d:.0%} mountains {m:.0%} woods {f:.0%}"


def main():
  ctx = pool.Context()
  orig_marks = {k: [i for i, t in enumerate(ctx.orig.raw[k]) if t & 0x80] for k in range(4)}
  orig_vals = {k: [ctx.orig.raw[k][i] for i in orig_marks[k]] for k in range(4)}
  picks = load_picks()

  tests = ["test_gencommon", "test_gensaharia", "test_genforestria", "test_genarchipelia", "test_gencontinentia"]
  code, out = run(f"{PY} tests/py/run.py {' '.join(tests)} 2>&1")
  n = re.search(r"(\d+) tests", out)
  check("generator tests (4 themes + core): determinism, sites, valley, seeds pass the checker", code == 0, (n.group(0) if n else out.strip()[-80:]))

  bad = []
  for name in NAMES:
    if len(picks[name]) != PICKS:
      bad.append(f"{name}: {len(picks[name])} picks")
  check(f"{PICKS} picks per continent ({'build/pool/NAME/pick.json' if POOL_RUN else 'picks/NAME.json'})", not bad, ", ".join(bad) or f"{TOTAL} maps")

  if POOL_RUN:
    bad = [n for n in NAMES if not (SHEETS / f"sheet-{n}.png").exists()
           or (SHEETS / f"sheet-{n}.png").stat().st_mtime < (pool.pool_path(n) / "pick.json").stat().st_mtime]
    check("contact sheet of the picks per continent, newer than the pick (build/p3/sheet-NAME.png: every pick rendered and looked at)",
          not bad, ", ".join(bad) or ", ".join(f"sheet-{n}.png" for n in NAMES))
  else:
    skip("contact sheets of the picks")

  errs, ncheck = [], 0
  digests_now = {}                       # (name, seed) -> digest recomputed from the map file, not read from meta.json
  for name in NAMES:
    k = pool.continent_index(name)
    digests = set()
    for s in picks[name]:
      raw = pool.load_pool_map(name, s)
      digests.add(raw)
      found = mapcheck.errors(mapcheck.check(ctx.maps_with(k, raw), ctx.rom, strict_reward={k}, strict_art={k}))
      ncheck += 1
      if found:
        errs.append(f"{name} s{s}: {sorted({f.code for f in found})}")
      digests_now[(name, s)] = ctx.maps_with(k, raw).digest()
    if len(digests) != len(picks[name]):
      errs.append(f"{name}: duplicate maps in the pick")
  check("every pick passes the checker (all rules incl. R09 reachability, R10 edges, R12 2x2, strict R13 reward-spot cuts, R14 boats on the "
        "open sea, strict R15 edge-art notches; per continent from its original: R16 monster regions, R17 spot density, R18 open fields, "
        "R19 castle and town pockets); picks are distinct",
        not errs and ncheck == TOTAL, f"{ncheck} maps; " + "; ".join(errs[:3]))

  bad = []
  for name in NAMES:
    k = pool.continent_index(name)
    for s in picks[name]:
      raw = pool.load_pool_map(name, s)
      marks = [i for i, t in enumerate(raw) if t & 0x80]
      if marks != orig_marks[k] or [raw[i] for i in marks] != orig_vals[k]:
        bad.append(f"{name} s{s}")
      if k == 0 and not pool.valley_identical(ctx, raw):
        bad.append(f"valley {name} s{s}")
  check("object spots (castles, towns, signs, rewards, army spots, alcove, barriers) at the original coordinates with the original raw values; "
        "Continentia's valley bytes identical", not bad, ", ".join(bad[:4]) or f"{TOTAL} maps")

  bad = []
  for name in NAMES if POOL_RUN else []:
    meta = pool.load_meta(name)
    for s in picks[name]:
      t = meta["seeds"].get(str(s), {}).get("tour", {})
      now = digests_now[(name, s)]
      if not (t.get("ok") and t.get("digest") == now and t.get("skipped_boat", 1) == 0 and t.get("skipped_events", 1) == 0):
        bad.append(f"{name} s{s}")
  if POOL_RUN:
    check("every pick's recorded tour passed on the current map file (digest recomputed): all towns and castles reached, none skipped (foot and boat)",
          not bad, ", ".join(bad[:4]) or f"{TOTAL} tours recorded")
  else:
    skip("recorded tours of the picks")

  bad = []
  for name in NAMES if POOL_RUN else []:
    meta = pool.load_meta(name)
    for s in picks[name]:
      c = meta["seeds"].get(str(s), {}).get("completion", {})
      if not (c.get("ok") and c.get("digest") == digests_now[(name, s)]):
        bad.append(f"{name} s{s}")
  if POOL_RUN:
    check("every pick's recorded full completion run (all villains, artifacts, sceptre) passed on the current map file", not bad,
          ", ".join(bad[:4]) or f"{TOTAL} completion runs recorded")
  else:
    skip("recorded completion runs of the picks")

  detail, ok_all = [], True
  for name in NAMES:
    k = pool.continent_index(name)
    shares = [0.0] * 5
    for s in picks[name]:
      f = pool.class_fractions(ctx.classes(k, pool.load_pool_map(name, s)))
      shares = [a + b / len(picks[name]) for a, b in zip(shares, f)]
    ok, text = theme_ok(name, shares)
    ok_all = ok_all and ok
    detail.append(f"{name[:4]} {text}")
  check("theme holds on the picks' mean terrain (desert / woods / islands / mixed)", ok_all, "; ".join(detail))

  detail, ok_all = [], True
  for name in NAMES:
    k = pool.continent_index(name)
    orig = pool.wall_pieces(ctx.orig.raw[k])
    mean = statistics.mean(pool.wall_pieces(pool.load_pool_map(name, s)) for s in picks[name])
    ok_all = ok_all and mean >= WALL_FLOOR[name] * orig
    detail.append(f"{name[:4]} {mean:.0f} (original {orig:.0f}, floor {WALL_FLOOR[name]:.2f}x)")
  check("joined walls: the picks' mean wall-piece size (tile-weighted, woods and mountains) reaches the floor share of the original's",
        ok_all, "; ".join(detail))

  detail, ok_all = [], True
  for name in NAMES:
    k = pool.continent_index(name)
    bs = {s: pool.class_bitsets(ctx.classes(k, pool.load_pool_map(name, s))) for s in picks[name]}
    sims = list(pool.pairwise_similarity(bs).values())
    mean, mx = statistics.mean(sims), max(sims)
    ok_all = ok_all and mean <= 0.65 and mx <= 0.85
    detail.append(f"{name[:4]} mean {mean:.2f} max {mx:.2f}")
  check("diversity: pairwise terrain similarity of picks (sites masked) mean <= 0.65, max <= 0.85", ok_all, "; ".join(detail))

  doc = ROOT / "docs/p3-report.md"
  if not POOL_RUN:
    skip("docs/p3-report.md equals a fresh `tools/pool.py report`")
  elif doc.exists():
    code, out = run(f"{PY} tools/pool.py report --out build/p3/report-gate.md")
    same = code == 0 and (ROOT / "build/p3/report-gate.md").read_text() == doc.read_text()
    check("docs/p3-report.md exists and equals a fresh `tools/pool.py report`", same, "stale: rerun tools/pool.py report --out docs/p3-report.md" if not same else "")
  else:
    check("docs/p3-report.md exists", False, "missing")

  code, out = run(f"{PY} tests/py/run.py test_signs test_pool 2>&1")
  n = re.search(r"(\d+) tests", out)
  check("generic signs patch and pool pipeline tests", code == 0, (n.group(0) if n else out.strip()[-80:]))

  bad = repo_scan.rom_derived_files()
  check("no ROM-derived data in git", not bad, ", ".join(bad))

  code, out = run("tools/gate.sh P2 --quick | tail -1; tools/gate.sh P1 --quick | tail -1; tools/gate.sh P0.6 --quick | tail -1")
  check("earlier gates (P2, P1, P0.6 --quick) still pass", all(x in out for x in ("P2 gate: 10/10", "P1 gate: 5/5", "P0.6 gate: 6/6")), " / ".join(out.strip().splitlines()))

  stage = "1" if QUICK else "full"
  code, out = run(f"{PY} tools/completion/check.py --stage {stage} --repeat {1 if QUICK else 2}", timeout=1800)
  check(f"completion runner on the original game (stage {stage}{'' if QUICK else ', 2 runs identical'})", code == 0, out.strip().splitlines()[-1][:120] if out.strip() else "")

  if QUICK:
    print("SKIP  live re-tour of sample picks (--quick)")
  else:
    sample = {n: picks[n][:3] for n in NAMES}
    fails = []
    for n in NAMES:
      args = ",".join(str(s) for s in sample[n])
      code, out = run(f"{PY} tools/pool.py tour {n} --seeds {args} --force -j 6 2>&1")
      if code != 0:
        fails.append(n)
    check("live re-tour of 3 picks per continent in the game (--force)", not fails, ", ".join(fails) or "12 tours")
  print(f"P3 gate: {sum(results)}/{len(results)} checks pass")
  sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
  main()
