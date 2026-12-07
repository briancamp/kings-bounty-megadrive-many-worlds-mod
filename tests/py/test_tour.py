"""Tour bot calibration (P1 gate): the bot passes the unbroken maps, fails on a walled-in town, reruns are identical.

  python3 -m unittest tests/py/test_tour.py -v     (about two minutes: a dozen MAME runs, headless)

Routes are planned on the original maps, then executed on ROMs holding the maps under test (tools/tour.py `run`). P2 adds
Saharia (continent 3: start tile, control, walled-in town) and the --rom mode (an existing ROM run as is).
"""

import hashlib
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb.mapcheck import MapSet  # noqa: E402
import boot_smoke  # noqa: E402
import tour  # noqa: E402

TOWN = (29, 12)      # a town the bot reaches on foot in the original maps (town-29-12)
SAHARIA = 3
SAH_TOWN = (7, 3)    # Saharia: a town the bot reaches on foot from the start tile (9,4)
SAH_START = (9, 4)
MOUNTAIN = 0x3F
GRASS = 0x00


def edit(maps, changes, k=0):
  """New MapSet from `maps` with {(x, y): raw value} changed on continent k (default Continentia)."""
  raw = [bytearray(m) for m in maps.raw]
  for (x, y), v in changes.items():
    raw[k][y * 64 + x] = v
  return MapSet(raw)


def walled_in_town(maps, town=TOWN, k=0):
  """The four neighbours of a town square become mountains (the town square can no longer be entered on foot)."""
  x, y = town
  return edit(maps, {q: MOUNTAIN for q in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))}, k)


class TourBot(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.orig = tour.load_maps("orig")

  def test_planner_finds_the_foot_reachable_targets(self):
    targets, unreachable = tour.plan(self.orig)
    names = {t["name"] for t in targets}
    self.assertIn("gate-11-7", names)          # the King's castle
    self.assertIn("town-29-12", names)
    self.assertTrue(unreachable)               # most of Continentia needs a boat
    for t in targets:                          # segments are straight runs ending on the target
      self.assertEqual((t["segments"][-1][1], t["segments"][-1][2]), (t["x"], t["y"]))
    gate = next(t for t in targets if t["name"] == "gate-40-5")
    self.assertEqual(gate["segments"][-1][0], "Up")   # a castle gate is entered from below, moving north

  def test_days_poke_never_hits_the_week_popup(self):
    """The day tick tests days % 5 == 0 frames after decrementing, so a poke between the two must not be a multiple of 5
    (P3: Saharia seeds 97 and 106 failed on this); nor may the value after the first tick."""
    self.assertEqual(tour.DAYS % 5, 4)

  def test_judge_names_a_blocking_popup(self):
    target = {"name": "town-7-3", "kind": "town", "x": 7, "y": 3, "steps": 1, "tile": tour.TOWN}
    tags = {"t00": {"peek": {"FFE800": 7, "FFE802": 2, "FFE7FA": 3, "FFE472": 0, "FFFF3C": 7000},
                    "lines": ["WALK-TIMEOUT Up to 7,3 at 7,2 tag=t00"]}}
    res = tour.judge(target, 0, tags, [], 3)
    self.assertEqual(res["status"], "FAIL")
    self.assertIn("popup blocks the hero", res["reason"])
    tags["t00"]["peek"]["FFE472"] = 1
    self.assertNotIn("popup", tour.judge(target, 0, tags, [], 3)["reason"])

  def test_control_passes_and_is_deterministic(self):
    res = tour.run(self.orig, self.orig, "test-tour-control", repeat=2)
    self.assertTrue(res["ok"], tour.summary(res))
    self.assertGreaterEqual(len(res["targets"]), 5)
    self.assertTrue(all(t["status"] == "PASS" for t in res["targets"]))
    self.assertTrue(res["determinism"]["identical"])
    self.assertEqual(len(set(res["determinism"]["ram_sha1"])), 1)
    self.assertEqual(len(res["determinism"]["ram_sha1"]), 2)

  def test_walled_in_town_fails(self):
    res = tour.run(walled_in_town(self.orig), self.orig, "test-tour-walled", repeat=2)
    self.assertFalse(res["ok"], tour.summary(res))
    town = next(t for t in res["targets"] if t["name"] == "town-29-12")
    self.assertEqual(town["status"], "FAIL")
    self.assertIn("WALK-TIMEOUT", town["reason"])
    self.assertIn("expected to reach (29,12)", town["reason"])
    self.assertRegex(town["reason"], r"blocked at \(\d+,\d+\)")
    others = [t for t in res["targets"] if t["name"] != "town-29-12"]
    self.assertTrue(all(t["status"] == "PASS" for t in others), tour.summary(res))   # only the walled-in town fails
    self.assertTrue(res["determinism"]["identical"], "a failing tour must replay identically too")

  def test_town_without_event_fails_with_the_wrong_screen(self):
    """The hero reaches the square, but it is plain grass in the maps under test: no Town screen opens."""
    res = tour.run(edit(self.orig, {TOWN: GRASS}), self.orig, "test-tour-nofunction")
    town = next(t for t in res["targets"] if t["name"] == "town-29-12")
    self.assertEqual(town["status"], "FAIL")
    self.assertIn("expected screen Town, actual none", town["reason"])
    self.assertIn("hero at (29,12)", town["reason"])


class TourSaharia(unittest.TestCase):
  """--continent 3: the hero starts on a land tile next to the water where the boat arrives."""

  @classmethod
  def setUpClass(cls):
    cls.orig = tour.load_maps("orig")

  def test_planner_start_targets_and_skips(self):
    targets, skipped = tour.plan(self.orig, SAHARIA)
    self.assertEqual({t["name"] for t in targets}, {"gate-17-39", "gate-41-12", "gate-46-43", "town-7-3", "town-9-60", "town-58-48"})
    self.assertEqual(skipped, [])
    tb = tour.Tables(tour.Rom.load().original)
    self.assertEqual(tour.start_tile(self.orig, SAHARIA, tb, tour.Checker(self.orig, tb)), SAH_START)
    self.assertEqual(tour.start_tile(self.orig, 0, tb, tour.Checker(self.orig, tb)), (11, 5))
    t0, s0 = tour.plan(self.orig, 0)          # Continentia: boat targets are listed, never dropped
    self.assertEqual(len(t0) + len(s0), 23)
    self.assertTrue(s0 and all(s["why"] == "boat" for s in s0))

  def test_control_passes_and_is_deterministic(self):
    res = tour.run(self.orig, self.orig, "test-tour-sah-control", repeat=2, continent=SAHARIA)
    self.assertTrue(res["ok"], tour.summary(res))
    self.assertEqual(len(res["targets"]), 6)
    self.assertEqual(res["start"], list(SAH_START))
    self.assertTrue(all(t["status"] == "PASS" for t in res["targets"]))
    self.assertTrue(res["determinism"]["identical"])
    self.assertEqual(len(set(res["determinism"]["ram_sha1"])), 1)

  def test_walled_in_town_fails(self):
    res = tour.run(walled_in_town(self.orig, SAH_TOWN, SAHARIA), self.orig, "test-tour-sah-walled", continent=SAHARIA)
    self.assertFalse(res["ok"], tour.summary(res))
    town = next(t for t in res["targets"] if t["name"] == "town-7-3")
    self.assertEqual(town["status"], "FAIL")
    self.assertIn("WALK-TIMEOUT", town["reason"])
    self.assertIn("expected to reach (7,3)", town["reason"])
    others = [t for t in res["targets"] if t["name"] != "town-7-3"]
    self.assertTrue(all(t["status"] == "PASS" for t in others), tour.summary(res))


ARCHIPELIA = 2
DOCK = (14, 60)          # Archipelia: the dock of town-13-60, where the first boat appears (BOAT_X/Y)
BOAT_SAMPLE = ["gate-11-46", "town-5-50", "town-9-39"]   # three boat-only targets of the original Archipelia (24-37 steps)


class TourBoat(unittest.TestCase):
  """--boats: targets only a boat reaches are toured too (rent at a town, board at the dock, sail, land, walk)."""

  @classmethod
  def setUpClass(cls):
    cls.orig = tour.load_maps("orig")

  def test_planner_routes_boat_targets(self):
    targets, skipped = tour.plan(self.orig, ARCHIPELIA, boats=True)
    self.assertEqual(skipped, [])
    boat = [t for t in targets if t["via"] == "boat"]
    self.assertEqual((len(targets), len(boat)), (12, 11))
    for t in boat:
      kinds = [o[0] for o in t["ops"]]
      self.assertIn("rent", kinds)
      self.assertEqual(t["rents"], ["town-13-60"])
      self.assertGreater(t["sail_steps"], 5)
      self.assertEqual(kinds[kinds.index("rent") - 1], "seg")                  # the run before it enters the town square
      self.assertTrue(t["ops"][kinds.index("rent") - 1][-1])                    # and is final (key held, the Town screen opens)
      self.assertEqual((t["segments"][-1][1], t["segments"][-1][2]), (t["x"], t["y"]))
    t0, s0 = tour.plan(self.orig, 0, boats=True)   # Continentia: 5 on foot, the 18 others by boat
    self.assertEqual(sorted(t["via"] for t in t0).count("boat"), 18)
    self.assertEqual(s0, [])

  def test_boats_off_keeps_the_old_plan_and_steps(self):
    t0, s0 = tour.plan(self.orig, 0)
    self.assertEqual((len(t0), len(s0)), (5, 18))
    self.assertTrue(all(s["why"] == "boat" for s in s0))
    text = tour.steps_text(t0, "x", "x/final.bin")
    for word in ("townselect", "FFE81C", "FFE5B6"):
      self.assertNotIn(word, text)
    t1, _ = tour.plan(self.orig, 0, boats=True)
    self.assertEqual([t for t in t1 if t["via"] == "foot"], t0 and [dict(t, via="foot") for t in t0])   # foot targets unchanged

  def test_planner_flags_blocked_docks_and_sealed_water(self):
    for label, changes in (("dock turned into a mountain", {DOCK: MOUNTAIN}),
                           ("dock walled in by mountains", {(15, 60): MOUNTAIN, (14, 61): MOUNTAIN})):
      targets, skipped = tour.plan(edit(self.orig, changes, ARCHIPELIA), ARCHIPELIA, boats=True)
      self.assertEqual(len(targets), 1, label)
      self.assertEqual({s["why"] for s in skipped}, {"unreachable"}, label)
      self.assertEqual(len(skipped), 11, label)

  def test_unreachable_target_fails_the_tour_without_running_it_blind(self):
    maps = edit(self.orig, {DOCK: MOUNTAIN}, ARCHIPELIA)
    res = tour.run(maps, maps, "test-tour-boat-nodock", continent=ARCHIPELIA, boats=True)
    self.assertFalse(res["ok"], tour.summary(res))
    self.assertEqual(len([f for f in res["failures"] if "no route" in f]), 11)
    self.assertIn("failed 11", tour.summary(res))

  def test_boat_targets_pass_in_the_game_and_replay_identically(self):
    res = tour.run(self.orig, self.orig, "test-tour-boat-control", continent=ARCHIPELIA, boats=True, repeat=2, only=BOAT_SAMPLE)
    self.assertTrue(res["ok"], tour.summary(res))
    self.assertEqual([t["via"] for t in res["targets"]], ["boat"] * 3)
    for t in res["targets"]:
      self.assertEqual(t["boat_ram"], [["FFE81C", 2], ["FFE818", 14], ["FFE81A", 60]])   # rented: boat at the dock of town-13-60
      self.assertEqual(t["actual"]["travel_mode"], 0)                                  # landed, on foot at the target
    self.assertTrue(res["determinism"]["identical"])

  def test_walled_sea_fails_in_the_game(self):
    """Plan on the original, run where the dock's only water neighbours are mountains: the boat cannot leave the dock."""
    bad = edit(self.orig, {(15, 60): MOUNTAIN, (14, 61): MOUNTAIN}, ARCHIPELIA)
    res = tour.run(bad, self.orig, "test-tour-boat-walled", continent=ARCHIPELIA, boats=True, only=BOAT_SAMPLE)
    self.assertFalse(res["ok"], tour.summary(res))
    self.assertEqual([t["status"] for t in res["targets"]], ["FAIL"] * 3)
    for t in res["targets"]:
      self.assertIn("WALK-TIMEOUT", t["reason"])
      self.assertIn(f"blocked at ({DOCK[0]},{DOCK[1]})", t["reason"])

  def test_dock_on_a_mountain_fails_in_the_game(self):
    """Plan on the original, run where the dock tile is a mountain: the boat appears on it and cannot be boarded."""
    bad = edit(self.orig, {DOCK: MOUNTAIN}, ARCHIPELIA)
    res = tour.run(bad, self.orig, "test-tour-boat-nodock-game", continent=ARCHIPELIA, boats=True, only=BOAT_SAMPLE)
    self.assertFalse(res["ok"], tour.summary(res))
    self.assertEqual([t["status"] for t in res["targets"]], ["FAIL"] * 3)
    self.assertTrue(all("WALK-TIMEOUT" in t["reason"] for t in res["targets"]))


class TourRomMode(unittest.TestCase):
  """--rom: an existing ROM (here the selector ROM with slot 1 active) is run as is, its SHA-1 recorded."""

  @classmethod
  def setUpClass(cls):
    cls.rom = ROOT / "build/p2tour-slot1.md"
    cmd = [sys.executable, "build.py", "--size", "4M", "selector-slot1", "--out", str(cls.rom)]
    subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True)
    cls.sha1 = hashlib.sha1(cls.rom.read_bytes()).hexdigest()

  def test_saharia_on_slot1_rom_planned_on_the_originals(self):
    """Slot 1 differs from the originals by a few marker tiles (not on any route): the original-map plan holds."""
    res = tour.run(None, "orig", "test-tour-rom-sah", repeat=2, continent=SAHARIA, rom=self.rom)
    self.assertTrue(res["ok"], tour.summary(res))
    self.assertEqual(len(res["targets"]), 6)
    self.assertEqual(res["rom_sha1"], self.sha1)
    self.assertTrue(res["determinism"]["identical"])
    self.assertEqual(hashlib.sha1(self.rom.read_bytes()).hexdigest(), self.sha1)   # used as is, not rewritten

  def test_continentia_on_slot1_rom_planned_on_slot1(self):
    res = tour.run(None, f"{self.rom}@1", "test-tour-rom-con", rom=self.rom)
    self.assertTrue(res["ok"], tour.summary(res))
    self.assertEqual(len(res["targets"]), 5)
    self.assertEqual(res["rom_sha1"], self.sha1)

  def test_load_maps_slot_suffix(self):
    """`ROM@1` reads pool slot 1; the originals differ from it by a few tiles only."""
    orig, slot1 = tour.load_maps("orig"), tour.load_maps(f"{self.rom}@1")
    self.assertEqual([len(m) for m in slot1.raw], [4096] * 4)
    self.assertNotEqual(slot1.digest(), orig.digest())
    self.assertLess(sum(a != b for k in range(4) for a, b in zip(orig.raw[k], slot1.raw[k])), 20)

  def test_rom_needs_plan_maps(self):
    with self.assertRaises(ValueError):
      tour.run(None, None, "test-tour-rom-none", rom=self.rom)


class BootSmoke(unittest.TestCase):
  """tools/boot_smoke.py (ClownMDEmu, about 2 s a run): passes on a good ROM, fails on a wrong map, a dead ROM."""

  @classmethod
  def setUpClass(cls):
    cls.rom = ROOT / "build/p2tour-slot1.md"
    subprocess.run([sys.executable, "build.py", "--size", "4M", "selector-slot1", "--out", str(cls.rom)],
                   cwd=ROOT, check=True, capture_output=True)
    base = ROOT / "build/test-boot-maps"
    cls.slot1, cls.orig = base / "slot1", base / "orig"
    for d, src in ((cls.slot1, f"{cls.rom}@1"), (cls.orig, "orig")):
      d.mkdir(parents=True, exist_ok=True)
      for n, raw in zip(("continentia", "forestria", "archipelia", "saharia"), tour.load_maps(src).raw):
        (d / f"{n}.bin").write_bytes(raw)

  def test_slot1_rom_passes_with_its_maps(self):
    res = boot_smoke.smoke(self.rom, "p2boot-test-pass", self.slot1)
    self.assertTrue(res["ok"], boot_smoke.summary(res))
    self.assertEqual(res["facts"]["hero"], [11, 5, 0])
    self.assertEqual(res["facts"]["map_bytes_differ"], 0)

  def test_wrong_expected_maps_fail(self):
    res = boot_smoke.smoke(self.rom, "p2boot-test-wrongmaps", self.orig)   # slot 1 differs from the originals
    self.assertFalse(res["ok"])
    self.assertGreater(res["facts"]["map_bytes_differ"], 0)

  def test_dead_rom_fails(self):
    dead = ROOT / "build/test-boot-dead.md"
    dead.write_bytes(bytes(0x400000))
    res = boot_smoke.smoke(dead, "p2boot-test-dead")
    self.assertFalse(res["ok"])
    self.assertIn("never became 1", " ".join(res["problems"]))

  def test_judge_boot_detects_hero_and_hang(self):
    n = len(boot_smoke.WATCH)
    poll = lambda ow, x=11, y=5, c=0: [(boot_smoke.WATCH[0], ow), (boot_smoke.WATCH[1], x), (boot_smoke.WATCH[2], y), (boot_smoke.WATCH[3], c)]   # noqa: E731
    def seq(hero=(11, 5, 0), clocks=(10, 20, 30, 40)):
      p = [q for i in range(boot_smoke.POLLS) for q in poll(int(i >= 2), *hero)]
      p.append((boot_smoke.CLOCK, clocks[0]))
      for c in clocks[1:]:
        p += [(boot_smoke.CLOCK, c)] + poll(1, *hero)
      return p
    self.assertEqual(boot_smoke.judge_boot(seq())[0], [])
    self.assertIn("hero at (12,5)", boot_smoke.judge_boot(seq(hero=(12, 5, 0)))[0][0])
    self.assertIn("stopped counting", boot_smoke.judge_boot(seq(clocks=(10, 20, 20, 30)))[0][0])
    self.assertIn("ended early", boot_smoke.judge_boot(seq()[:n * 3])[0][0])


if __name__ == "__main__":
  unittest.main()
