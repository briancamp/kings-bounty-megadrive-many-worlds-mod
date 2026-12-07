#!/usr/bin/env python3
"""Batch completion runs: the `full` stage (or another) on many ROMs in parallel, one TSV row per ROM.

  python3 tools/completion/batch.py ROM_OR_GLOB... [--list FILE] [--jobs N] [--timeout S] [--stage full] [--repeat 1]
                                    [--tsv build/completion/batch.tsv] [--resume | --force]

ROMs are given as paths or globs (resolved to absolute paths against the caller's cwd) and/or one per line in --list FILE ('#' comments).
Every ROM runs in its own process group (tools/completion/run.py, own directory build/completion/batch-STEM-HASH-PID/), so a crash or
hang of one run never stops the batch; a run that outlives --timeout is killed with its MAME and its snapshots are removed.
Rows are appended to the TSV and flushed as runs finish: rom (absolute path), sha1 (of the ROM, hashed before the run), result, reason,
frames, seconds, dir. result: PASS; FAIL = the game ran and a completion check failed (the reason is that check); ERROR = the harness or
emulator broke (timeout, crash, missing ROM, Lua error, boot never reached the overworld). --resume skips ROMs whose (path, sha1) has a
PASS or FAIL row and retries ERROR rows. An existing TSV is never overwritten: without --resume the batch refuses to start unless --force.
Ctrl-C (or SIGTERM) kills every live run with its MAME, cancels the queue and exits 130; rows already written stay.
--jobs defaults to half the cores (room for other MAME runs). The input ROMs are only read. Exit status 0 = every ROM passed.
Limit: sites (castles, towns, docks, artifacts, sceptre) are assumed at the original coordinates; only terrain may differ.
"""
import argparse
import concurrent.futures as cf
import glob
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RUN = ROOT / "tools/completion/run.py"
SNAP = ROOT / "build/mame/snap"
STOP = threading.Event()   # set on Ctrl-C/SIGTERM: no new run may start after the kill loop
HEADER = ["rom", "sha1", "result", "reason", "frames", "seconds", "dir"]
LIVE, LIVE_LOCK = {}, threading.Lock()   # pid -> Popen of runs in flight (for Ctrl-C)


def collect(args, list_file):
  """Resolve paths and globs (and the --list file) to absolute paths, de-duplicated, order kept. A missing path stays in the list."""
  items = []
  for a in args:
    hits = sorted(glob.glob(os.path.expanduser(a)))
    items += hits if hits else [a]
  if list_file:
    for line in Path(list_file).read_text().splitlines():
      line = line.split("#")[0].strip()
      if line:
        items.append(line)
  return list(dict.fromkeys(str(Path(os.path.expanduser(i)).resolve()) for i in items))


def sha1_of(path):
  try:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()
  except OSError:
    return ""


def clean(text):
  text = re.sub(r"\S*runner\.lua:\d+: ", "", str(text))   # drop the Lua source path of error messages
  return re.sub(r"\s+", " ", text).strip()[:300]


def clean_snaps(pid):
  """Remove the snapshots of the run whose run.py had this PID (killed runs leave them in MAME's shared snap folder)."""
  for f in SNAP.glob(f"completion-*-{pid}-r*.png"):
    f.unlink(missing_ok=True)


def kill_group(p):
  try:
    os.killpg(p.pid, signal.SIGKILL)
  except ProcessLookupError:
    pass


def run_one(rom, sha1, stage, repeat, timeout, tag, force_maps=None, world_code=None):
  """One ROM in its own process group. Returns a row dict; never raises."""
  t0 = time.time()
  row = {"rom": rom, "sha1": sha1, "result": "ERROR", "reason": "", "frames": "", "seconds": "", "dir": ""}
  pid = None
  try:
    if not Path(rom).is_file():
      row["reason"] = "ROM file not found"
      return finish(row, t0)
    cmd = [sys.executable, str(RUN), "--stage", stage, "--rom", rom, "--name", tag, "--repeat", str(repeat), "--no-copy"]
    if force_maps:
      cmd += ["--force-maps", force_maps]
    if world_code:
      cmd += ["--world-code", world_code]
    with LIVE_LOCK:   # start and register under the lock, so the kill loop sees every run started before STOP
      if STOP.is_set():
        row["reason"] = "batch interrupted before this run started"
        return finish(row, t0)
      p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
      pid = p.pid
      LIVE[pid] = p
    try:
      out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
      kill_group(p)
      p.communicate()
      row["reason"] = f"TIMEOUT after {timeout} s (run killed)"
      return finish(row, t0)
    finally:
      with LIVE_LOCK:
        LIVE.pop(pid, None)
    if p.returncode < 0:   # killed by a signal (Ctrl-C path)
      row["reason"] = f"run killed by signal {-p.returncode}"
      return finish(row, t0)
    m = re.search(r"details (\S+?)/ ", out)
    if m:
      row["dir"] = m.group(1)
      res = json.loads((ROOT / m.group(1) / "result.json").read_text())
      row["result"] = res.get("status", "PASS" if res["ok"] else "FAIL")
      row["reason"] = "" if res["ok"] else (res["problems"][0] if res["problems"] else "no reason recorded")
      row["frames"] = res.get("frames") or ""
    else:
      row["reason"] = f"run.py crashed (exit {p.returncode}): " + clean(out[-200:])
  except Exception as e:   # noqa: BLE001 - one bad run must never stop the batch
    row["reason"] = f"batch error: {type(e).__name__}: {e}"
  finally:
    if pid is not None:
      clean_snaps(pid)
  return finish(row, t0)


def finish(row, t0):
  row["seconds"] = round(time.time() - t0, 1)
  row["reason"] = clean(row["reason"])
  return row


def read_done(tsv):
  """(path, sha1) pairs that have a PASS or FAIL row (ERROR rows are retried)."""
  done = set()
  lines = tsv.read_text().splitlines()
  if not lines:
    return done
  if lines[0].split("\t") != HEADER:
    sys.exit(f"{tsv}: header differs from this batch.py's ({' '.join(HEADER)}); use a new --tsv")
  col = {h: i for i, h in enumerate(lines[0].split("\t"))}
  for l in lines[1:]:
    f = l.split("\t")
    if len(f) > max(col.get("rom", 0), col.get("sha1", 0), col.get("result", 0)) and f[col["result"]] in ("PASS", "FAIL"):
      done.add((f[col["rom"]], f[col["sha1"]]))
  return done


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("roms", nargs="*", help="ROM paths or globs")
  ap.add_argument("--list", help="file with one ROM path per line")
  ap.add_argument("--stage", default="full", choices=["1", "continent", "full"])
  ap.add_argument("--repeat", type=int, default=1, help="default 1: determinism is proven separately")
  ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2), help="parallel runs (default: half the cores)")
  ap.add_argument("--timeout", type=int, default=1500, help="wall-clock seconds per run (default 1500; a full run takes ~90 s alone)")
  ap.add_argument("--force-maps", default=None, help="P4a: poke map indexes a,b,c,d ($FF5624..7, $FF5628=0xA5) before the new game of every run "
                  "(one tuple per batch; use a separate --tsv per tuple)")
  ap.add_argument("--world-code", default=None, help="P4b: type this world code at the title in every run (instead of a new game)")
  ap.add_argument("--tsv", default=str(ROOT / "build/completion/batch.tsv"))
  g = ap.add_mutually_exclusive_group()
  g.add_argument("--resume", action="store_true", help="skip ROMs whose (path, sha1) already has a PASS/FAIL row; retry ERROR rows")
  g.add_argument("--force", action="store_true", help="overwrite an existing TSV")
  a = ap.parse_args()
  if a.force_maps and not re.fullmatch(r"\d+,\d+,\d+,\d+", a.force_maps):
    ap.error("--force-maps needs four numbers a,b,c,d")
  roms = collect(a.roms, a.list)
  if not roms:
    ap.error("no ROMs given")
  tsv = Path(a.tsv).resolve()
  tsv.parent.mkdir(parents=True, exist_ok=True)
  exists = tsv.exists() and tsv.stat().st_size > 0
  if exists and not (a.resume or a.force):
    ap.error(f"{tsv} exists: use --resume to continue it or --force to overwrite")
  jobs = [(r, sha1_of(r)) for r in roms]
  done = read_done(tsv) if (a.resume and exists) else set()
  todo = [j for j in jobs if j not in done]
  fresh = not (a.resume and exists)
  f = open(tsv, "w" if fresh else "a")
  if fresh:
    f.write("\t".join(HEADER) + "\n"); f.flush()
  counts, t0 = {"PASS": 0, "FAIL": 0, "ERROR": 0}, time.time()
  print(f"batch: {len(todo)} ROMs ({len(jobs) - len(todo)} skipped by --resume), stage {a.stage}, {a.jobs} jobs, timeout {a.timeout} s -> {tsv}", flush=True)

  def stop(*_):
    raise KeyboardInterrupt
  signal.signal(signal.SIGTERM, stop)
  signal.signal(signal.SIGINT, signal.default_int_handler)   # a batch started in the background inherits SIGINT = ignored
  ex = cf.ThreadPoolExecutor(max_workers=max(1, a.jobs))
  try:
    futs = [ex.submit(run_one, r, h, a.stage, a.repeat, a.timeout, f"batch-{Path(r).stem[:40]}", a.force_maps, a.world_code) for r, h in todo]
    for fut in cf.as_completed(futs):
      row = fut.result()
      f.write("\t".join(str(row[h]) for h in HEADER) + "\n"); f.flush()
      counts[row["result"]] += 1
      print(f"  {row['result']}  {row['rom']}  {row['frames']} frames  {row['seconds']} s  {row['reason'][:100]}", flush=True)
  except KeyboardInterrupt:
    print("interrupted: killing live runs", flush=True)
    STOP.set()
    ex.shutdown(wait=False, cancel_futures=True)
    with LIVE_LOCK:
      live = list(LIVE.values())
    for p in live:
      kill_group(p)
      clean_snaps(p.pid)
    f.close()
    print(f"stopped: {counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['ERROR']} ERROR so far; {tsv}")
    return 130
  ex.shutdown(wait=True)
  f.close()
  print(f"done: {counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['ERROR']} ERROR in {round(time.time() - t0)} s; {tsv}")
  return 0 if counts["FAIL"] + counts["ERROR"] == 0 else 1


if __name__ == "__main__":
  sys.exit(main())
