"""Pool pipeline (P3): features, farthest-point selection, report, and the gen/tour/complete/select/report CLI on a tiny Saharia pool.

  python3 -m unittest tests/py/test_pool.py -v     (about 2 min: 8 generated seeds, 2 real MAME tours, 2 real completion runs)
  The completion logic (TSV parsing, resume, ERROR retry, select filter) is also tested with fake batches (class Completion, seconds).

The CLI tests run in a temp pool folder (KB_POOL_DIR) with seeds 9001-9008, so a real pool in build/pool is never touched.
"""

import json
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import pool  # noqa: E402
from kb.mapcheck import START  # noqa: E402

PY = sys.executable
SEEDS = "9001:9008"


class Library(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.ctx = pool.Context()

  def test_parse_seeds(self):
    self.assertEqual(pool.parse_seeds("1:3"), [1, 2, 3])
    self.assertEqual(pool.parse_seeds("5,1,3:4,4"), [1, 3, 4, 5])

  def test_class_grid_masks_sites_and_the_valley(self):
    raw = self.ctx.orig.raw[0]
    grid = pool.class_grid(raw, self.ctx.mask(0))
    for i, v in enumerate(raw):
      if v & 0x80 or i in self.ctx.valley:
        self.assertEqual(grid[i], -1)
    self.assertTrue(all(grid[y * 64 + x] == -1 for x, y in [START, (7, 8), (17, 7)]))     # start tile and a barrier tile
    self.assertEqual(set(grid) - {-1}, {0, 1, 2, 3, 4})
    self.assertEqual(pool.class_grid(self.ctx.orig.raw[3])[0], 0)                          # Saharia's corner is sea
    # a map with another valley interior has the same mask: the valley never counts toward similarity
    self.assertGreater(len(self.ctx.valley), 30)

  def test_valley_identity(self):
    raw = bytearray(self.ctx.orig.raw[0])
    self.assertTrue(pool.valley_identical(self.ctx, raw))
    raw[5 * 64 + 12] ^= 1
    self.assertFalse(pool.valley_identical(self.ctx, raw))

  def test_start_and_paths_on_the_originals(self):
    self.assertEqual(pool.start_tile(self.ctx, self.ctx.orig.raw[0], 0), START)
    self.assertEqual(pool.start_tile(self.ctx, self.ctx.orig.raw[3], 3), (9, 4))            # same tile as the tour bot's
    ps = pool.path_stats(self.ctx, self.ctx.orig.raw[3], 3)
    self.assertEqual((len(ps["towns"]), len(ps["castles"]), ps["boat"]), (3, 3, 0))
    self.assertTrue(all(s > 0 for s in ps["towns"] + ps["castles"]))
    c0 = pool.path_stats(self.ctx, self.ctx.orig.raw[0], 0)
    self.assertGreater(c0["boat"], 10)                                                      # most of Continentia needs a boat

  def test_features_are_deterministic_and_finite(self):
    a = pool.feature_groups(self.ctx, self.ctx.orig.raw[3], 3)
    b = pool.feature_groups(self.ctx, self.ctx.orig.raw[3], 3)
    self.assertEqual(a, b)
    self.assertEqual({g: len(v) for g, v in a.items()}, {"mix": 5, "grid": 320, "comp": 14, "coast": 1, "paths": 4})
    self.assertTrue(all(math.isfinite(x) for v in a.values() for x in v))
    self.assertAlmostEqual(sum(a["mix"]), 1.0)

  def test_similarity(self):
    grid = pool.class_grid(self.ctx.orig.raw[3])
    other = pool.class_grid(self.ctx.orig.raw[1])
    a, b = pool.class_bitsets(grid), pool.class_bitsets(other)
    self.assertEqual(pool.similarity(a, a), 1.0)
    self.assertEqual(pool.similarity(a, b), pool.similarity(b, a))
    self.assertLess(pool.similarity(a, b), 0.8)

  def test_vectorize_equal_group_weight(self):
    groups = {s: {"mix": [s, 2 * s], "grid": [s % 3] * 8} for s in range(1, 7)}
    vec = pool.vectorize(groups)
    for g, cols in (("mix", slice(0, 2)), ("grid", slice(2, 10))):
      energy = sum(v[cols][0] ** 2 + sum(x * x for x in v[cols][1:]) for v in vec.values()) / len(vec)
      self.assertAlmostEqual(energy, 1.0, places=6)


class Selection(unittest.TestCase):
  def synthetic(self, seed=1):
    """6 tight clusters of 10 points in 3-D, seeds interleaved so that cluster = seed % 6."""
    rng = random.Random(seed)
    centres = [(0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 10), (10, 10, 0), (10, 0, 10)]
    return {s: [c + rng.uniform(-0.5, 0.5) for c in centres[s % 6]] for s in range(1, 61)}

  def test_deterministic(self):
    v = self.synthetic()
    a = pool.farthest_point(v, 12)
    self.assertEqual(a, pool.farthest_point(dict(reversed(list(v.items()))), 12))      # insertion order does not matter
    self.assertEqual(len(set(a[0])), 12)

  def test_diverse_picks_cover_every_cluster(self):
    v = self.synthetic()
    picked, dists = pool.farthest_point(v, 6)
    self.assertEqual({s % 6 for s in picked}, set(range(6)))
    first = list(range(1, 7))                                                                # a naive pick: the first six seeds
    mind = lambda ks: min(math.dist(v[a], v[b]) for i, a in enumerate(ks) for b in ks[i + 1:])   # noqa: E731
    self.assertGreater(mind(picked), 5.0)
    self.assertGreaterEqual(mind(picked), mind(first))
    self.assertEqual(len(dists), 6)

  def test_ties_take_the_lowest_seed(self):
    v = {s: [float(s % 2), 0.0] for s in range(1, 9)}                                         # only two distinct points
    picked, _ = pool.farthest_point(v, 2)
    self.assertEqual(sorted(picked), [1, 2])
    self.assertEqual(pool.farthest_point(v, 100)[0], list(range(1, 9)))                       # fewer candidates than picks: all


HEADER = "\t".join(pool.COMPLETION_COLUMNS)


def tsv_row(name, seed, result, reason="", frames="100", seconds="90.5"):
  return "\t".join([f"/x/{name}-s{seed}.md", "sha", result, reason, frames, seconds, f"build/completion/batch-{name}-s{seed}-ab-1"])


class Completion(unittest.TestCase):
  """Completion record parsing, resume, ERROR retry accounting and the select filter, with fake batches (no MAME)."""

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    sys.path.insert(0, str(ROOT / "tools"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("pool_cli", ROOT / "tools/pool.py")
    self.cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(self.cli)
    old = pool.POOL_DIR
    pool.POOL_DIR = Path(self.tmp.name)                                       # kb.pool is shared: restore it
    self.addCleanup(setattr, pool, "POOL_DIR", old)
    self.cli.ROM_DIR = Path(self.tmp.name) / "roms"
    self.meta = {"continent": "saharia", "seeds": {
      str(s): {"passed": True, "digest": f"d{s}", "tour": {"ok": s != 3, "digest": f"d{s}"}} for s in range(1, 7)}}
    self.meta["seeds"]["7"] = {"passed": False, "digest": "d7"}
    self.args = type("A", (), dict(jobs=2, stage="full", timeout=10, force=False, retry_errors=False, require_tour=True, seeds="1:7"))()
    self.runs = []

  def builder(self, name, seed, digest):
    path = self.cli.ROM_DIR / f"{name}-s{seed}.md"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"x")
    return path, ("build failed: boom" if seed == 6 else None)

  def fake_runner(self, script):
    """script: {(seed, call number): result}; writes a TSV like batch.py's."""
    calls = {}

    def runner(roms, tsv, jobs, stage, timeout):
      lines = [HEADER]
      self.runs.append([Path(r).name for r in roms])
      for r in roms:
        seed = int(Path(r).stem.split("-s")[1])
        calls[seed] = calls.get(seed, 0) + 1
        res = script.get((seed, calls[seed]), "PASS")
        lines.append(tsv_row("saharia", seed, res, "" if res == "PASS" else ("harness hang" if res == "ERROR" else "town 4 not reached")))
      Path(tsv).write_text("\n".join(lines) + "\n")
      return 1
    return runner

  def test_parse_and_record(self):
    text = HEADER + "\n" + tsv_row("saharia", 4, "PASS") + "\n" + tsv_row("forestria", 4, "PASS") + "\n" + tsv_row("saharia", 5, "FAIL", "no path") + "\n"
    rows = pool.parse_completion_tsv(text, "saharia")
    self.assertEqual(sorted(rows), [4, 5])                                   # the other continent's ROM is ignored
    rec = pool.completion_record(rows[5], "dg")
    self.assertEqual((rec["ok"], rec["result"], rec["reason"], rec["digest"], rec["frames"], rec["seconds"]), (False, "FAIL", "no path", "dg", 100, 90.5))
    self.assertTrue(pool.completion_record(rows[4], "dg")["ok"])
    self.assertEqual(pool.parse_completion_tsv("", "saharia"), {})
    with self.assertRaises(ValueError):
      pool.parse_completion_tsv("a\tb\n", "saharia")

  def test_todo_resume_and_force(self):
    self.assertEqual(self.cli.completion_todo(self.meta, [1, 2, 3, 4, 7], self.args), [1, 2, 4])          # 3: tour failed, 7: checker failed
    self.meta["seeds"]["1"]["completion"] = pool.completion_record({"result": "PASS"}, "d1")
    self.meta["seeds"]["2"]["completion"] = pool.completion_record({"result": "ERROR"}, "d2")
    self.meta["seeds"]["4"]["completion"] = pool.completion_record({"result": "FAIL"}, "old-digest")
    self.assertEqual(self.cli.completion_todo(self.meta, [1, 2, 4], self.args), [4])                       # stale digest redone, ERROR kept
    self.args.retry_errors = True
    self.assertEqual(self.cli.completion_todo(self.meta, [1, 2, 4], self.args), [2, 4])
    self.args.force = True
    self.assertEqual(self.cli.completion_todo(self.meta, [1, 2, 4], self.args), [1, 2, 4])
    self.args.require_tour = False
    self.assertEqual(self.cli.completion_todo(self.meta, [3], self.args), [3])

  def test_error_is_retried_once_and_counted_apart(self):
    script = {(1, 1): "ERROR", (1, 2): "PASS", (2, 1): "ERROR", (2, 2): "ERROR", (4, 1): "FAIL"}
    out = self.cli.complete_batch("saharia", self.meta, [1, 2, 4, 5, 6], "t", self.args, builder=self.builder, runner=self.fake_runner(script))
    self.assertEqual(self.runs, [["saharia-s1.md", "saharia-s2.md", "saharia-s4.md", "saharia-s5.md"], ["saharia-s1.md", "saharia-s2.md"]])
    self.assertEqual({s: r["result"] for s, r in out.items()}, {1: "PASS", 2: "ERROR", 4: "FAIL", 5: "PASS", 6: "ERROR"})
    self.assertTrue(out[1]["retried"] and out[2]["retried"] and "retried" not in out[4])
    self.assertIn("boom", out[6]["reason"])                                  # a build error is an ERROR, never a FAIL
    saved = pool.load_meta("saharia")
    self.assertEqual(saved["seeds"]["1"]["completion"]["result"], "PASS")
    self.assertEqual(sorted(pool.completed_ok(saved)), [1, 5])
    self.assertEqual(list(self.cli.ROM_DIR.glob("*.md")), [], "ROMs are deleted after the batch")
    self.assertEqual(len(list(pool.pool_path("saharia").glob("completion-t*.tsv"))), 2)                 # a fresh TSV per run
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
      self.assertEqual(self.cli.complete_summary("saharia", saved, [1, 2, 4, 5, 6], [1, 2, 4, 5, 6], [], 1.0, self.args), 1)
    self.assertIn("1 map FAIL, 2 harness ERROR", buf.getvalue())

  def test_completed_ok_needs_the_current_digest(self):
    self.meta["seeds"]["1"]["completion"] = pool.completion_record({"result": "PASS"}, "d1")
    self.meta["seeds"]["2"]["completion"] = pool.completion_record({"result": "PASS"}, "stale")
    self.meta["seeds"]["3"]["completion"] = pool.completion_record({"result": "PASS"}, "d3")      # tour failed
    self.meta["seeds"]["4"]["completion"] = pool.completion_record({"result": "ERROR"}, "d4")
    self.assertEqual(pool.completed_ok(self.meta), [1, 3])
    self.assertEqual(pool.selectable(self.meta), [1])                                             # checker AND tour AND completion
    self.assertEqual(pool.selectable(self.meta, completion=False), [1, 2, 4, 5, 6])

  def test_report_lines(self):
    self.meta["seeds"]["1"]["completion"] = pool.completion_record({"result": "PASS", "seconds": "80"}, "d1")
    self.meta["seeds"]["2"]["completion"] = pool.completion_record({"result": "FAIL", "reason": "Town 3 unreachable", "seconds": "60"}, "d2")
    lines = pool.completion_lines([r for r in self.meta["seeds"].values() if r["passed"]])
    self.assertIn("1 of 2 run seeds pass (50.0%)", lines[0])
    self.assertIn("FAIL: Town 3 unreachable x1", lines[1])


def cli(*args, env=None, timeout=900):
  p = subprocess.run([PY, str(ROOT / "tools/pool.py"), *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                     env=dict(os.environ, **(env or {})))
  return p.returncode, p.stdout + p.stderr


class Pipeline(unittest.TestCase):
  """gen -> tour (2 seeds, the real bot) -> select -> report, in a temp pool."""

  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    cls.env = {"KB_POOL_DIR": cls.tmp.name}
    cls.pool = Path(cls.tmp.name) / "saharia"

  @classmethod
  def tearDownClass(cls):
    cls.tmp.cleanup()

  def test_pipeline(self):
    rc, out = cli("gen", "saharia", "--seeds", SEEDS, "-j", "4", env=self.env)
    self.assertEqual(rc, 0, out)
    self.assertLessEqual(len(out.splitlines()), 20)
    meta = json.loads((self.pool / "meta.json").read_text())
    self.assertEqual(sorted(meta["seeds"]), [str(s) for s in range(9001, 9009)])
    for s, r in meta["seeds"].items():
      self.assertTrue(r["passed"], (s, r))
      self.assertEqual(len(r["digest"]), 12)
      self.assertTrue((self.pool / "all" / f"s{s}.bin").exists())
      self.assertEqual((self.pool / "all" / f"s{s}.bin").stat().st_size, 4096)
    self.assertEqual(sorted(p.name for p in (self.pool / "all").iterdir()), sorted(f"s{s}.bin" for s in meta["seeds"]))
    # deterministic: regenerating gives the same digests
    rc, out = cli("gen", "saharia", "--seeds", "9003", "-j", "1", env=self.env)
    self.assertEqual(json.loads((self.pool / "meta.json").read_text())["seeds"]["9003"]["digest"], meta["seeds"]["9003"]["digest"])

    rc, out = cli("tour", "saharia", "--seeds", "9001,9002", "-j", "2", env=self.env)
    self.assertEqual(rc, 0, out)
    self.assertLessEqual(len(out.splitlines()), 20)
    meta = json.loads((self.pool / "meta.json").read_text())
    for s in ("9001", "9002"):
      t = meta["seeds"][s]["tour"]
      self.assertTrue(t["ok"], t)
      self.assertEqual((t["passed"], t["targets"] > 0, t["digest"]), (t["targets"], True, meta["seeds"][s]["digest"]))
      self.assertFalse((ROOT / f"build/tour/pool-saharia-s{s}.md").exists(), "the ROM of a passed tour is deleted")
      self.assertTrue((ROOT / f"build/tour/pool-saharia-s{s}/result.json").exists())
    self.assertNotIn("tour", meta["seeds"]["9003"])
    rc, out = cli("tour", "saharia", "--seeds", "9001,9002", "-j", "2", env=self.env)           # resumable: nothing to do
    self.assertIn("ran 0, skipped 2", out)

    rc, out = cli("select", "saharia", "--n", "2", env=self.env)                                 # no completion run yet
    self.assertEqual(rc, 1, out)
    rc, out = cli("complete", "saharia", "--seeds", "9001:9003", "-j", "2", env=self.env)       # 9003 has no tour: not run
    self.assertEqual(rc, 0, out)
    self.assertLessEqual(len(out.splitlines()), 20)
    self.assertIn("skipped for lack of a passing tour", out)
    meta = json.loads((self.pool / "meta.json").read_text())
    for s in ("9001", "9002"):
      c = meta["seeds"][s]["completion"]
      self.assertTrue(c["ok"], c)
      self.assertEqual((c["result"], c["digest"]), ("PASS", meta["seeds"][s]["digest"]))
      self.assertGreater(c["frames"], 1000)
    self.assertNotIn("completion", meta["seeds"]["9003"])
    self.assertEqual(list((ROOT / "build/pool-rom").glob("saharia-s900*.md")), [], "the batch's ROMs are deleted")
    rc, out = cli("complete", "saharia", "--seeds", "9001,9002", env=self.env)                  # resumable: nothing to do
    self.assertIn("ran 0, 2 already done", out)

    rc, out = cli("select", "saharia", "--n", "2", env=self.env)
    self.assertEqual(rc, 0, out)
    pick = json.loads((self.pool / "pick.json").read_text())
    self.assertEqual(sorted(pick["seeds"]), [9001, 9002])                                      # only toured seeds are candidates
    self.assertEqual(pick["candidates"], 2)

    report = ROOT / "build/p3/test-pool-report.md"
    rc, out = cli("report", "saharia", "--out", str(report), env=self.env)
    self.assertEqual(rc, 0, out)
    text = report.read_text()
    for needle in ("## Saharia", "8 of 8 seeds pass the checker", "2 of 2 toured", "terrain water", "marker counts", "Between picks (1 pairs)",
                   "Five most similar pairs", "targets (towns + castle gates) needing a boat"):
      self.assertIn(needle, text)
    self.assertNotIn("0x", text.split("| Statistic")[0])                                          # no raw data in the prose part

  def test_second_run_on_a_locked_pool_is_refused(self):
    import fcntl
    (self.pool).mkdir(parents=True, exist_ok=True)
    with open(self.pool / ".lock", "w") as f:
      fcntl.flock(f, fcntl.LOCK_EX)
      rc, out = cli("tour", "saharia", "--seeds", "1", env=self.env)
    self.assertNotEqual(rc, 0)
    self.assertIn("another", out)

  def test_unknown_continent_is_rejected(self):
    rc, out = cli("gen", "nosuch", "--seeds", "1", env=self.env)
    self.assertNotEqual(rc, 0)

  def test_checker_failure_is_recorded_and_not_pooled(self):
    sys.path.insert(0, str(ROOT / "tools"))
    import pool as cli_module
    ctx = pool.Context()
    raw = bytearray(ctx.orig.raw[3])
    raw[raw.index(0x8B)] = 0x00                                   # one chest less: marker count differs from the originals
    folder = ROOT / "build/gen/saharia-s9998"
    folder.mkdir(parents=True, exist_ok=True)
    for k, n in enumerate(pool.NAMES):
      (folder / f"{n}.bin").write_bytes(bytes(raw) if k == 3 else ctx.orig.raw[k])
    ok, codes, digest = cli_module.check_set("saharia", 9998)
    self.assertFalse(ok)
    self.assertIn("COUNT", codes)
    (folder / "forestria.bin").write_bytes(bytes(ctx.orig.raw[1][:-1]) + b"\x00")            # another continent changed
    ok, codes, _ = cli_module.check_set("saharia", 9998)
    self.assertIn("OTHER_MAPS_CHANGED", codes)


if __name__ == "__main__":
  unittest.main()
