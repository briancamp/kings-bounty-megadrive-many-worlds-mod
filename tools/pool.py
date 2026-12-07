#!/usr/bin/env python3
"""Batch pipeline for generated continents (P3): generate, tour, select, report. One continent NAME at a time
(saharia|forestria|archipelia|continentia), all deterministic. Pools live in build/pool/NAME/ (git-ignored).

  tools/pool.py gen NAME --seeds 1:200 [-j 12] [--resume]   generate seeds (tools/gen_continent.py --continent NAME --seed N --out build/gen/NAME-sN),
                                                            check each 4-map set; passing seeds stay in build/pool/NAME/all/sN.bin;
                                                            meta.json: seed -> passed, error codes, attempts, digest, seconds
  tools/pool.py tour NAME [--seeds ...] [-j 12] [--force] [--retry-failed] [--timeout 600]
                                                            tools/tour.py on every passing seed (build/gen/NAME-sN, name pool-NAME-sN,
                                                            at most -j MAME runs at once); resumable: seeds toured on the same map digest
                                                            are skipped; a passed run keeps only result.json
  tools/pool.py complete NAME [--seeds ...] [-j 8] [--force] [--retry-errors] [--no-require-tour] [--stage full]
                                                            build a 4 MB slot-1 ROM per seed (the generated continent + the three originals,
                                                            patch gen-slot1), run tools/completion/batch.py on batches of 16 (all villains,
                                                            artifacts, sceptre in the real game, ~90 s per map), record `completion` in meta.json;
                                                            ERROR results (harness) are retried once and reported apart from map failures
  tools/pool.py select NAME [--n 100] [--no-completion] [--exclude 3,17]
                                                            farthest-point pick among seeds that passed checker AND tour AND completion
                                                            (minus seeds rejected on sight) -> pick.json
  tools/pool.py report [NAME ...] [--out docs/p3-report.md] statistics and diversity report (markdown, aggregates only)
  tools/pool.py export NAME                                 pick.json -> picks/NAME.json (seed, accepted attempt and SHA-1 per picked
                                                            map: the committed recipe tools/release.py rebuilds the maps from)

Seeds: `1:100` (inclusive), `5`, or a list `1,4,10:12`. Every subcommand prints at most ~20 lines; details are in build/pool/NAME/.
"""

import argparse
import contextlib
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kb import picks, pool  # noqa: E402
from kb.mapcheck import MapSet, check, edge_mismatches, errors  # noqa: E402

GEN_DIR = ROOT / "build/gen"
TOUR_DIR = ROOT / "build/tour"
GEN_TIMEOUT = 300
TOUR_TIMEOUT = 600
DEFAULT_JOBS = 12
COMPLETE_JOBS = 8
COMPLETE_BATCH = 16                     # ROMs are 4 MB each: build this many, run them, delete them
COMPLETE_TIMEOUT = 900
ROM_DIR = ROOT / "build/pool-rom"
BATCH_PY = ROOT / "tools/completion/batch.py"
_CTX = None


def context():
  """Per-process cache of the original ROM's data."""
  global _CTX
  if _CTX is None:
    _CTX = pool.Context()
  return _CTX


def run_group(cmd, timeout):
  """Run `cmd` in its own process group (so a hung emulator dies with it); returns (returncode, output); -9 on timeout."""
  p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
  try:
    out, _ = p.communicate(timeout=timeout)
    return p.returncode, out
  except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGKILL)
    out, _ = p.communicate()
    return -9, (out or "") + f"\nTIMEOUT after {timeout} s\n"


@contextlib.contextmanager
def locked(name):
  """One gen/tour run per continent at a time (both rewrite meta.json and the tour folders): an exclusive lock on the pool folder."""
  pool.pool_path(name).mkdir(parents=True, exist_ok=True)
  with open(pool.pool_path(name) / ".lock", "w") as f:
    try:
      fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
      raise SystemExit(f"error: another `tools/pool.py` run on {name} is active ({pool.pool_path(name) / '.lock'})") from None
    yield


# ---- gen
def check_set(name, seed):
  """Check the four maps in build/gen/NAME-sN like the generator does: all rules (R13 and R15 strict), strict edges on the new continent, and the other
  three maps must be the original ones. Returns (ok, error codes, digest)."""
  ctx = context()
  k = pool.continent_index(name)
  maps = MapSet.from_dir(GEN_DIR / f"{name}-s{seed}")
  codes = sorted({f.code for f in errors(check(maps, ctx.rom, tables=ctx.tables, strict_reward={k}, strict_art={k}))})
  if edge_mismatches(maps)[k]:
    codes.append("EDGE_TILE_STRICT")
  if any(maps.raw[j] != ctx.orig.raw[j] for j in range(4) if j != k):
    codes.append("OTHER_MAPS_CHANGED")
  return not codes, codes, maps.digest()


def gen_one(name, seed):
  """Generate and check one seed (runs in a worker process). Returns (seed, record); `fatal` is set if the CLI itself cannot run.
  The CLI's own --single file is not used: this writes build/pool/NAME/all/sN.bin from the checked bytes (KB_POOL_DIR moves the pool)."""
  t0 = time.time()
  out = GEN_DIR / f"{name}-s{seed}"
  single = pool.pool_path(name) / "all" / f"s{seed}.bin"
  cmd = [sys.executable, str(ROOT / "tools/gen_continent.py"), "--continent", name, "--seed", str(seed), "--out", str(out)]
  rc, text = run_group(cmd, GEN_TIMEOUT)
  rec = {"passed": False, "codes": [], "attempts": None, "digest": None}
  m = re.search(r"attempt (\d+)", text)
  rec["attempts"] = int(m.group(1)) + 1 if m else None     # attempts used = last attempt index + 1
  if rc != 0:
    rec["codes"] = ["GENERATOR"]
    rec["error"] = (text.strip().splitlines() or ["no output"])[-1][:200]
    rec["fatal"] = rc == 2
    single.unlink(missing_ok=True)
  else:
    ok, codes, digest = check_set(name, seed)
    rec.update(passed=ok, codes=codes, digest=digest)
    if ok:
      single.parent.mkdir(parents=True, exist_ok=True)
      single.write_bytes((out / f"{name}.bin").read_bytes())       # the pool keeps passing seeds only
    else:
      single.unlink(missing_ok=True)
  rec["seconds"] = round(time.time() - t0, 2)
  return seed, rec


def pmap(fn, jobs_args, jobs):
  """Run fn(*args) for every args tuple in a process pool; yields results as they finish."""
  with ProcessPoolExecutor(max_workers=jobs) as ex:
    futs = [ex.submit(fn, *a) for a in jobs_args]
    for f in as_completed(futs):
      yield f.result()


def cmd_gen(args):
  name = args.name.lower()
  pool.continent_index(name)
  with locked(name):
    return gen_locked(args, name)


def gen_locked(args, name):
  meta = pool.load_meta(name)
  seeds = pool.parse_seeds(args.seeds)
  if args.resume:
    seeds = [s for s in seeds if not (meta["seeds"].get(str(s), {}).get("passed") and (pool.pool_path(name) / "all" / f"s{s}.bin").exists())]
  t0, done = time.time(), 0
  for seed, rec in pmap(gen_one, [(name, s) for s in seeds], args.jobs):
    old = meta["seeds"].get(str(seed), {})
    for key in ("tour", "completion"):
      if key in old and old.get("digest") == rec.get("digest"):
        rec[key] = old[key]                                # same maps: the recorded tour / completion run still applies
    meta["seeds"][str(seed)] = rec
    done += 1
    if rec.get("fatal"):
      print(rec["error"] if rec["error"].startswith("error:") else f"error: {rec['error']}")
      return 2
    if done % 25 == 0:
      pool.save_meta(name, meta)
  pool.save_meta(name, meta)
  recs = [meta["seeds"][str(s)] for s in seeds]
  ok = [r for r in recs if r["passed"]]
  bad = {}
  for r in recs:
    for c in () if r["passed"] else r["codes"]:
      bad[c] = bad.get(c, 0) + 1
  att = [r["attempts"] for r in ok if r["attempts"]]
  secs = [r["seconds"] for r in recs]
  print(f"gen {name}: {len(ok)}/{len(recs)} seeds pass the checker ({100 * len(ok) / max(1, len(recs)):.1f}%), wall {time.time() - t0:.1f} s, "
        f"-j {args.jobs}")
  print(f"  per seed {sum(secs) / max(1, len(secs)):.2f} s mean, {max(secs, default=0):.2f} s max; attempts mean "
        f"{sum(att) / max(1, len(att)):.2f}, max {max(att, default=0)}")
  if bad:
    print("  failures by code: " + ", ".join(f"{c} x{n}" for c, n in sorted(bad.items())))
    first = next((s for s in seeds if not meta["seeds"][str(s)]["passed"]), None)
    print(f"  first failing seed {first}: {meta['seeds'][str(first)].get('error') or meta['seeds'][str(first)]['codes']}")
  print(f"  pool {pool.pool_path(name) / 'all'}; meta {pool.meta_path(name)}")
  return 0


# ---- tour
def clean_tour(name):
  """After a pass: drop the ROM, snapshots and RAM dump of build/tour/NAME (keep result.json, tour.steps, mame.log)."""
  (TOUR_DIR / f"{name}.md").unlink(missing_ok=True)
  d = TOUR_DIR / name
  for f in list(d.glob("*.png")) + [d / "final.bin"]:
    f.unlink(missing_ok=True)


def tour_one(name, seed, k, timeout, digest=None):
  """tools/tour.py on the generated set of one seed (worker). Returns (seed, record). With `digest` (the seed's map digest in
  meta.json) the gen folder must hold that map before the run and the tour must report it after: a stale folder fails."""
  t0 = time.time()
  tname = f"pool-{name}-s{seed}"
  if digest is not None:
    try:
      have = MapSet.from_dir(GEN_DIR / f"{name}-s{seed}").digest()
    except (OSError, AssertionError, ValueError) as e:
      have = f"unreadable ({e})"
    if have != digest:
      return seed, {"ok": False, "targets": 0, "passed": 0, "skipped_boat": 0, "skipped_events": 0, "digest": None, "rc": None,
                    "seconds": 0.0, "failures": [f"gen folder {name}-s{seed} holds {have}, meta has {digest} (regenerate with `gen`)"]}
  res_file = TOUR_DIR / tname / "result.json"
  res_file.unlink(missing_ok=True)
  cmd = [sys.executable, str(ROOT / "tools/tour.py"), "--maps", str(GEN_DIR / f"{name}-s{seed}"), "--continent", str(k), "--name", tname, "--repeat", "1"]
  rc, text = run_group(cmd, timeout)
  rec = {"ok": False, "targets": 0, "passed": 0, "skipped_boat": 0, "skipped_events": 0, "digest": None, "rc": rc}
  if res_file.exists():
    res = json.loads(res_file.read_text())
    sk = res.get("skipped", [])
    rec.update(ok=bool(res["ok"]) and rc == 0, targets=len(res["targets"]), passed=sum(1 for t in res["targets"] if t["status"] == "PASS"),
               skipped_boat=sum(1 for s in sk if s["why"] == "boat"), skipped_events=sum(1 for s in sk if s["why"] == "events"),
               digest=res.get("maps"), failures=(res.get("failures") or []) + (res.get("problems") or []))
    rec["failures"] = rec["failures"][:3]
  else:
    rec["failures"] = [(text.strip().splitlines() or ["no output"])[-1][:200]]
  if rc == -9:
    rec["failures"].insert(0, f"timeout after {timeout} s")
  if digest is not None and rec["ok"] and rec["digest"] != digest:
    rec["ok"] = False
    rec["failures"].insert(0, f"tour ran maps {rec['digest']}, meta has {digest}")
  rec["seconds"] = round(time.time() - t0, 1)
  if rec["ok"]:
    clean_tour(tname)
  return seed, rec


def cmd_tour(args):
  name = args.name.lower()
  pool.continent_index(name)
  with locked(name):
    return tour_locked(args, name)


def tour_locked(args, name):
  k = pool.continent_index(name)
  meta = pool.load_meta(name)
  seeds = pool.parse_seeds(args.seeds) if args.seeds else pool.passing(meta)
  seeds = [s for s in seeds if meta["seeds"].get(str(s), {}).get("passed")]
  todo = []
  for s in seeds:
    r = meta["seeds"][str(s)]
    t = r.get("tour")
    done = t is not None and t.get("digest") == r["digest"] and (t["ok"] or not args.retry_failed)
    if args.force or not done:
      todo.append(s)
  t0 = time.time()
  n = 0
  for seed, rec in pmap(tour_one, [(name, s, k, args.timeout, meta["seeds"][str(s)]["digest"]) for s in todo], args.jobs):
    meta["seeds"][str(seed)]["tour"] = rec
    n += 1
    if n % 10 == 0:
      pool.save_meta(name, meta)
  pool.save_meta(name, meta)
  tours = [meta["seeds"][str(s)]["tour"] for s in seeds if "tour" in meta["seeds"][str(s)]]
  ok = [t for t in tours if t["ok"]]
  print(f"tour {name}: ran {len(todo)}, skipped {len(seeds) - len(todo)} already toured; {len(ok)}/{len(tours)} toured seeds pass "
        f"({len(seeds) - len(tours)} of {len(seeds)} passing seeds untoured), wall {time.time() - t0:.1f} s, -j {args.jobs}")
  if tours:
    print(f"  per tour {sum(t['seconds'] for t in tours) / len(tours):.1f} s mean, {max(t['seconds'] for t in tours):.1f} s max; skipped targets "
          f"(mean) boat {sum(t['skipped_boat'] for t in tours) / len(tours):.1f}, events {sum(t['skipped_events'] for t in tours) / len(tours):.1f}")
  bad = [(s, meta["seeds"][str(s)]["tour"]) for s in seeds if "tour" in meta["seeds"][str(s)] and not meta["seeds"][str(s)]["tour"]["ok"]]
  for s, t in bad[:8]:
    print(f"  FAIL seed {s}: {(t['failures'] or ['?'])[0][:150]}")
  if len(bad) > 8:
    print(f"  ... {len(bad) - 8} more failing seeds (meta.json)")
  print(f"  meta {pool.meta_path(name)}; per-run details build/tour/pool-{name}-sN/result.json")
  return 0 if not bad else 1


# ---- complete
def build_rom(name, seed, digest):
  """4 MB slot-1 ROM with continent NAME from build/gen/NAME-sN and the three originals (`build.py --size 4M gen-slot1`) in
  build/pool-rom/NAME-sN.md. Returns (path, error): error is a string (the ROM is not built) or None. The gen folder must still hold
  the maps of the recorded digest."""
  d = GEN_DIR / f"{name}-s{seed}"
  try:
    have = MapSet.from_dir(d).digest()
  except (OSError, AssertionError, ValueError) as e:
    return None, f"gen folder {d.name} unreadable: {e}"
  if have != digest:
    return None, f"gen folder {d.name} holds digest {have}, meta has {digest} (regenerate with `gen`)"
  ROM_DIR.mkdir(parents=True, exist_ok=True)
  out = ROM_DIR / f"{name}-s{seed}.md"
  cmd = [sys.executable, str(ROOT / "build.py"), "--size", "4M", "gen-slot1", "--out", str(out)]
  p = subprocess.run(cmd, cwd=ROOT, env=dict(os.environ, KB_GEN_DIR=str(d)), capture_output=True, text=True)
  if p.returncode != 0 or not out.exists():
    return None, "build failed: " + ((p.stdout + p.stderr).strip().splitlines() or ["no output"])[-1][:150]
  return out, None


def remove_rom(path):
  """Delete a built ROM and the .ips build.py writes next to it."""
  for f in (path, Path(path).with_suffix(".ips")):
    Path(f).unlink(missing_ok=True)


def run_batch(roms, tsv, jobs, stage, timeout):
  """tools/completion/batch.py on `roms` with a fresh `tsv`; returns the exit status (0 all pass, 1 some FAIL/ERROR, 130 interrupted).
  Ctrl-C/SIGTERM of this process is forwarded to batch.py, which kills its runs and their MAME."""
  Path(tsv).unlink(missing_ok=True)
  cmd = [sys.executable, str(BATCH_PY), *map(str, roms), "--jobs", str(jobs), "--stage", stage, "--timeout", str(timeout), "--tsv", str(tsv)]
  log = open(Path(tsv).with_suffix(".log"), "w")
  p = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
  try:
    return p.wait()
  except KeyboardInterrupt:
    p.send_signal(signal.SIGTERM)
    p.wait()
    raise
  finally:
    log.close()


def read_rows(tsv, name):
  """{seed: row} of a batch TSV; {} if the batch wrote none."""
  p = Path(tsv)
  return pool.parse_completion_tsv(p.read_text(), name) if p.exists() else {}


def complete_batch(name, meta, seeds, tag, args, builder=build_rom, runner=run_batch):
  """One batch of seeds: build the ROMs, run them, record `completion` in `meta`; seeds that end in ERROR are rebuilt and run once more
  (record `retried`). ROMs are deleted at the end. Returns {seed: record} for this batch."""
  tsv_dir = pool.pool_path(name)
  tsv_dir.mkdir(parents=True, exist_ok=True)
  out, roms = {}, {}
  for s in seeds:
    path, err = builder(name, s, meta["seeds"][str(s)]["digest"])
    if err:
      out[s] = pool.completion_record({"result": "ERROR", "reason": err}, meta["seeds"][str(s)]["digest"])
    else:
      roms[s] = path
  try:
    for attempt in (0, 1):
      if not roms:
        break
      tsv = tsv_dir / f"completion-{tag}{'-retry' if attempt else ''}.tsv"
      try:
        runner(list(roms.values()), tsv, args.jobs, args.stage, args.timeout)
      except KeyboardInterrupt:
        for s, row in read_rows(tsv, name).items():                       # keep what finished before the interrupt
          if row["result"] != "ERROR":
            out[s] = pool.completion_record(row, meta["seeds"][str(s)]["digest"], retried=bool(attempt))
        raise
      rows = read_rows(tsv, name)
      again = {}
      for s, path in roms.items():
        row = rows.get(s) or {"result": "ERROR", "reason": "no row in the batch TSV (batch.py died)"}
        out[s] = pool.completion_record(row, meta["seeds"][str(s)]["digest"], retried=bool(attempt))
        if row["result"] == "ERROR" and attempt == 0:
          again[s] = path
      roms = again
  finally:
    for s in seeds:
      remove_rom(ROM_DIR / f"{name}-s{s}.md")
    for s, rec in out.items():
      meta["seeds"][str(s)]["completion"] = rec
    pool.save_meta(name, meta)
  return out


def completion_todo(meta, seeds, args):
  """Seeds to run: passed the checker (and the tour on the current digest unless --no-require-tour), no completion record on the
  current digest (ERROR records only with --retry-errors; everything with --force)."""
  tour_ok = set(pool.toured_ok(meta))
  todo = []
  for s in seeds:
    r = meta["seeds"].get(str(s), {})
    if not r.get("passed") or (args.require_tour and s not in tour_ok):
      continue
    c = r.get("completion")
    done = c is not None and c.get("digest") == r["digest"] and (c["result"] != "ERROR" or not args.retry_errors)
    if args.force or not done:
      todo.append(s)
  return todo


def cmd_complete(args):
  name = args.name.lower()
  pool.continent_index(name)
  with locked(name):
    return complete_locked(args, name)


def _raise_interrupt(*_):
  raise KeyboardInterrupt


def complete_locked(args, name, **hooks):
  meta = pool.load_meta(name)
  seeds = pool.parse_seeds(args.seeds) if args.seeds else pool.passing(meta)
  todo = completion_todo(meta, seeds, args)
  skipped_tour = [s for s in seeds if meta["seeds"].get(str(s), {}).get("passed") and s not in todo and args.require_tour
                  and s not in pool.toured_ok(meta) and "completion" not in meta["seeds"][str(s)]]
  t0, tag0 = time.time(), time.strftime("%Y%m%d-%H%M%S")
  signal.signal(signal.SIGTERM, _raise_interrupt)
  try:
    for i in range(0, len(todo), COMPLETE_BATCH):
      chunk = todo[i:i + COMPLETE_BATCH]
      res = complete_batch(name, meta, chunk, f"{tag0}-b{i // COMPLETE_BATCH + 1}", args, **hooks)
      print(f"  batch {i // COMPLETE_BATCH + 1}: " + " ".join(f"s{s}={r['result']}" for s, r in sorted(res.items())), flush=True)
  except KeyboardInterrupt:
    print(f"interrupted: finished results are saved in {pool.meta_path(name)}; rerun to resume")
    return 130
  return complete_summary(name, meta, seeds, todo, skipped_tour, time.time() - t0, args)


def complete_summary(name, meta, seeds, todo, skipped_tour, wall, args):
  """Print the summary (<= 20 lines); exit 0 if no run failed or errored, 1 otherwise."""
  runs = {s: meta["seeds"][str(s)]["completion"] for s in seeds
          if "completion" in meta["seeds"].get(str(s), {}) and meta["seeds"][str(s)]["completion"].get("digest") == meta["seeds"][str(s)].get("digest")}
  ok = [s for s, c in runs.items() if c["ok"]]
  errs = [s for s, c in runs.items() if c["result"] == "ERROR"]
  fails = [s for s, c in runs.items() if c["result"] == "FAIL"]
  secs = [c["seconds"] for c in runs.values() if c.get("seconds")]
  print(f"complete {name}: ran {len(todo)}, {len(runs) - len(todo)} already done; {len(ok)}/{len(runs)} pass the completion run, "
        f"{len(fails)} map FAIL, {len(errs)} harness ERROR; wall {wall:.0f} s, -j {args.jobs}")
  if secs:
    print(f"  per run {sum(secs) / len(secs):.0f} s mean, {max(secs):.0f} s max")
  if skipped_tour:
    print(f"  {len(skipped_tour)} checker-passing seeds skipped for lack of a passing tour (--no-require-tour to run them): {skipped_tour[:10]}")
  for s in fails[:8]:
    c = runs[s]
    print(f"  FAIL seed {s}: {c['reason'][:140]}  [{c.get('dir', '')}]")
  for s in errs[:6]:
    c = runs[s]
    print(f"  ERROR (not a map verdict) seed {s}: {c['reason'][:120]}  [{c.get('dir', '')}]")
  if len(fails) + len(errs) > 14:
    print(f"  ... more failures in {pool.meta_path(name)}")
  print(f"  meta {pool.meta_path(name)}; TSVs {pool.pool_path(name)}/completion-*.tsv; run dirs build/completion/")
  return 0 if not fails and not errs else 1


# ---- select
def cmd_select(args):
  name = args.name.lower()
  meta = pool.load_meta(name)
  seeds = pool.selectable(meta, completion=not args.no_completion)
  rejected = sorted({int(s) for s in args.exclude.split(",")} if args.exclude else set())
  seeds = [s for s in seeds if s not in rejected]
  filters = "checker and tour" + ("" if args.no_completion else " and completion") + (" and not rejected on sight" if rejected else "")
  if args.by_similarity and len(seeds) > args.n:         # greedy: each next seed adds the least terrain similarity to the set
    ctx0 = pool.Context()
    masked = ctx0.mask(pool.continent_index(name))
    bits = {s: pool.class_bitsets(pool.class_grid(pool.load_pool_map(name, s), masked)) for s in seeds}
    sim = lambda a, b: pool.similarity(bits[a], bits[b])   # noqa: E731
    chosen = [min(seeds, key=lambda a: (sum(sim(a, b) for b in seeds if b != a), a))]
    while len(chosen) < args.n:
      chosen.append(min((a for a in seeds if a not in chosen), key=lambda a: (sum(sim(a, b) for b in chosen), a)))
    seeds = chosen
    filters += f", the {args.n} picked greedily for the lowest pairwise terrain similarity"
  if args.by_walls:                                      # the seeds with the largest wall pieces (pool.wall_pieces) first
    seeds = sorted(seeds, key=lambda s: (-pool.wall_pieces(pool.load_pool_map(name, s)), s))[:args.n]
    filters += f", the {args.n} with the largest wall pieces"
  if not seeds:
    print(f"select {name}: no seed passed {filters} yet (run gen, tour, complete)")
    return 1
  t0 = time.time()
  res = pool.select(pool.Context(), name, seeds, args.n)
  res["filters"] = filters
  res["rejected"] = rejected
  (pool.pool_path(name) / "pick.json").write_text(json.dumps(res, indent=1) + "\n")
  d = res["min_dist"]
  print(f"select {name}: {res['n']} of {res['candidates']} candidates ({filters} pass), farthest-point on terrain features, {time.time() - t0:.1f} s")
  print(f"  pick distance (to the set when picked): first {d[1] if len(d) > 1 else 0:.3f}, last {d[-1]:.3f}")
  print(f"  seeds {res['seeds'][:12]}{' ...' if res['n'] > 12 else ''}")
  print(f"  wrote {pool.pool_path(name) / 'pick.json'}")
  if res["n"] < args.n:
    print(f"  WARNING: only {res['n']} candidates for {args.n} picks")
    return 1
  return 0


# ---- report
def cmd_report(args):
  names = [n.lower() for n in args.names] or [n for n in pool.NAMES if pool.meta_path(n).exists()]
  if not names:
    print("report: no pools in build/pool")
    return 1
  t0 = time.time()
  text = pool.report_markdown(pool.Context(), names)
  out = Path(args.out)
  out = out if out.is_absolute() else ROOT / out
  out.parent.mkdir(parents=True, exist_ok=True)
  out.write_text(text)
  print(f"report: {', '.join(names)}; {len(text.splitlines())} lines, {time.time() - t0:.1f} s -> {out}")
  for ln in text.splitlines():
    if ln.startswith(("- Generation", "- Tour bot", "- Completion", "- Picks", "- Between picks")):
      print("  " + ln[:150])
  return 0


# ---- export
def cmd_export(args):
  name = args.name.lower()
  pool.continent_index(name)
  out = picks.export_pick(name, pool.POOL_DIR)
  print(f"export {name}: {len(picks.load(name)['maps'])} maps -> {out}")
  return 0


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="cmd", required=True)
  g = sub.add_parser("gen", help="generate and check seeds")
  g.add_argument("name")
  g.add_argument("--seeds", required=True, help="1:100 (inclusive), 5, or 1,4,10:12")
  g.add_argument("-j", "--jobs", type=int, default=DEFAULT_JOBS)
  g.add_argument("--resume", action="store_true", help="skip seeds that already passed and have their pool file")
  g.set_defaults(fn=cmd_gen)
  t = sub.add_parser("tour", help="tour every passing seed with tools/tour.py")
  t.add_argument("name")
  t.add_argument("--seeds", help="only these seeds (default: every passing seed)")
  t.add_argument("-j", "--jobs", type=int, default=DEFAULT_JOBS, help="parallel MAME runs (default 12)")
  t.add_argument("--timeout", type=int, default=TOUR_TIMEOUT, help="seconds per tour run")
  t.add_argument("--force", action="store_true", help="tour again even if the same maps were toured")
  t.add_argument("--retry-failed", action="store_true", help="tour again the seeds whose recorded tour failed")
  t.set_defaults(fn=cmd_tour)
  c = sub.add_parser("complete", help="completion run (batch.py, stage full) on every seed that passed checker and tour")
  c.add_argument("name")
  c.add_argument("--seeds", help="only these seeds (default: every passing seed)")
  c.add_argument("-j", "--jobs", type=int, default=COMPLETE_JOBS, help="parallel MAME runs (default 8)")
  c.add_argument("--timeout", type=int, default=COMPLETE_TIMEOUT, help="seconds per run")
  c.add_argument("--stage", default="full", choices=["1", "continent", "full"])
  c.add_argument("--force", action="store_true", help="run again even if the same maps have a completion record")
  c.add_argument("--retry-errors", action="store_true", help="run again the seeds whose recorded result is ERROR")
  c.add_argument("--no-require-tour", dest="require_tour", action="store_false", help="also run seeds without a passing tour")
  c.set_defaults(fn=cmd_complete)
  s = sub.add_parser("select", help="farthest-point pick of seeds that passed checker and tour")
  s.add_argument("name")
  s.add_argument("--n", type=int, default=100)
  s.add_argument("--no-completion", action="store_true", help="do not require a passing completion run")
  s.add_argument("--exclude", help="seeds rejected on sight (comma list; recorded in pick.json as `rejected`)")
  s.add_argument("--by-walls", action="store_true", help="only the N candidates with the largest wall pieces (Archipelia)")
  s.add_argument("--by-similarity", action="store_true", help="N candidates picked greedily for the lowest pairwise similarity (Saharia)")
  s.set_defaults(fn=cmd_select)
  r = sub.add_parser("report", help="statistics and diversity report")
  r.add_argument("names", nargs="*")
  r.add_argument("--out", default="docs/p3-report.md")
  r.set_defaults(fn=cmd_report)
  e = sub.add_parser("export", help="write picks/NAME.json (the committed pick list) from pick.json")
  e.add_argument("name")
  e.set_defaults(fn=cmd_export)
  args = ap.parse_args(argv)
  return args.fn(args)


if __name__ == "__main__":
  sys.exit(main())
