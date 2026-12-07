"""Calibration tests for the static map checker (kb/mapcheck.py): the originals pass, every broken variant of
kb/brokenmaps.py fails with exactly its expected error codes, and every rule cites a heading in docs/engine.md.

  python3 tests/py/run.py                       # or: python3 -m unittest tests.py.test_mapcheck
"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from kb import brokenmaps, mapcheck  # noqa: E402
from kb.rom import Rom  # noqa: E402

DOC = ROOT / "docs" / "engine.md"
SECTION = "Checker rules (P1)"
ROM = None


def setUpModule():
  global ROM
  try:
    ROM = bytes(Rom.load().data)
  except SystemExit as e:      # a missing or wrong ROM must fail the suite, not skip it
    raise RuntimeError(f"original ROM not available: {e}")


def headings(text):
  return [m.group(1).strip() for m in re.finditer(r"^## (.+)$", text, re.M)]


def section(text, title):
  """Body of the `## title` section of a Markdown text."""
  m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
  return m.group(1) if m else ""


class TestOriginals(unittest.TestCase):
  def setUp(self):
    self.findings = mapcheck.check(mapcheck.MapSet.from_rom(ROM), ROM)

  def test_no_errors(self):
    self.assertEqual([str(f) for f in mapcheck.errors(self.findings)], [])

  def test_edge_exceptions_are_the_documented_ones(self):
    counts = [len(f.xy) for f in sorted((f for f in self.findings if f.rule == "R10"), key=lambda f: f.continent)]
    self.assertEqual(counts, [231, 30, 7, 12])
    self.assertTrue(all(f.severity == "warn" for f in self.findings if f.rule == "R10"))

  def test_other_variant_at_an_exception_tile_is_an_error(self):
    """The baseline pins the tile value: a different wrong edge variant at an original exception tile fails."""
    original = bytes(Rom.load().data)
    raw = [bytearray(m) for m in mapcheck.MapSet.from_rom(original).raw]
    raw[0][2 * 64 + 40] += 1   # Continentia (40,2) is an original exception with value 0x19
    errs = mapcheck.errors(mapcheck.check(mapcheck.MapSet(raw), original))
    self.assertEqual({f.code for f in errs}, {"EDGE_TILE"})

  def test_strict_edges_turns_the_exceptions_into_errors(self):
    strict = mapcheck.check(mapcheck.MapSet.from_rom(ROM), ROM, strict_edges=True)
    errs = mapcheck.errors(strict)
    self.assertEqual({f.code for f in errs}, {"EDGE_TILE"})
    self.assertEqual([len(f.xy) for f in sorted(errs, key=lambda f: f.continent)], [231, 30, 7, 12])

  def test_cli_strict_edges_fails(self):
    p = subprocess.run([sys.executable, str(ROOT / "tools/check_maps.py"), "--strict-edges"], capture_output=True, text=True, cwd=ROOT)
    self.assertEqual(p.returncode, 1, p.stdout)
    self.assertIn("EDGE_TILE", p.stdout)

  def test_reward_cuts_are_the_documented_baseline(self):
    """R13: the originals' own 19 cut tiles (per continent 1 / 1 / 13 / 4) are warnings only."""
    cuts = sorted((f.continent, len(f.xy)) for f in self.findings if f.rule == "R13")
    self.assertEqual([(k, sum(n for kk, n in cuts if kk == k)) for k in range(4)], [(0, 1), (1, 1), (2, 13), (3, 4)])
    self.assertTrue(all(f.severity == "warn" for f in self.findings if f.rule == "R13"))

  def test_strict_reward_turns_the_cuts_into_errors(self):
    strict = mapcheck.check(mapcheck.MapSet.from_rom(ROM), ROM, strict_reward=True)
    errs = mapcheck.errors(strict)
    self.assertEqual({f.code for f in errs}, {"REWARD_CUT"})
    self.assertEqual(sum(len(f.xy) for f in errs), 19)

  def test_baseline_excuses_only_edited_originals(self):
    """A continent that shares under 75% of its tiles with the original gets no R13 excuse."""
    base = mapcheck.reward_baseline(ROM)
    orig = mapcheck.MapSet.from_rom(ROM)
    other = bytes([0x20]) * mapcheck.N   # an open sea shares only its water tiles with the original
    changed = mapcheck.MapSet([orig.raw[0], orig.raw[1], orig.raw[2], other])
    kept = mapcheck.edited_originals(changed, ROM, base)
    self.assertEqual({b[0] for b in kept}, {0, 1, 2})
    self.assertEqual({b[0] for b in mapcheck.edited_originals(orig, ROM, base)}, {0, 1, 2, 3})

  def test_notches_are_the_documented_baseline(self):
    """R15: the originals' own 5 notch tiles (Continentia 3, Archipelia 2) are warnings only."""
    notch = sorted((f.continent, len(f.xy)) for f in self.findings if f.rule == "R15")
    self.assertEqual(notch, [(0, 3), (2, 2)])
    self.assertTrue(all(f.severity == "warn" for f in self.findings if f.rule == "R15"))
    maps = mapcheck.MapSet.from_rom(ROM)
    self.assertEqual(mapcheck.notch_tiles(maps, 0), [(47, 4), (4, 5), (28, 25)])

  def test_strict_art_excuses_a_notch_only_with_the_original_surroundings(self):
    """Under strict_art a baseline notch tile stays a warning while its 3x3 ring is unchanged, an error once it changes."""
    orig = mapcheck.MapSet.from_rom(ROM)
    strict = mapcheck.check(orig, ROM, strict_art=True)
    self.assertEqual(mapcheck.errors(strict), [])
    raw = [bytearray(m) for m in orig.raw]
    raw[0][4 * 64 + 5] = 0x00   # next to Continentia (4,5): its ring changes
    errs = mapcheck.errors(mapcheck.check(mapcheck.MapSet(raw), ROM, strict_art=True))
    self.assertIn("NOTCH", {f.code for f in errs})

  def test_only_the_saharia_vault_needs_flying(self):
    vault = [f for f in self.findings if f.severity == "info"]
    self.assertEqual([(f.continent, sorted(f.xy)) for f in vault], [(3, [(11, 52), (12, 52)])])

  def test_cli_passes(self):
    p = subprocess.run([sys.executable, str(ROOT / "tools/check_maps.py")], capture_output=True, text=True, cwd=ROOT)
    self.assertEqual(p.returncode, 0, p.stdout)
    self.assertIn("PASS", p.stdout)


class TestRulesProvenance(unittest.TestCase):
  """rules.json's "checker" section holds facts measured on the original maps: recompute them from the ROM."""

  def test_checker_section_matches_the_rom(self):
    from kb import rules as rules_mod
    r = rules_mod.load()
    c = r["checker"]
    counts, alphabet = mapcheck.reference_counts(ROM)
    self.assertEqual((c["counts"], c["alphabet_raw"]), (counts, alphabet))
    self.assertEqual(c["vaults"], json.loads(json.dumps(mapcheck.reference_vaults(ROM))))   # tuples as JSON lists
    for k, v in mapcheck.reference_limits(ROM, r["passability"]).items():
      self.assertEqual(c[k], v, k)
    maps = mapcheck.MapSet.from_rom(ROM)
    seen, todo = {(11, 5)}, [(11, 5)]
    while todo:
      for q in mapcheck.n8(*todo.pop()):
        if mapcheck.inb(*q) and q not in seen and q not in mapcheck.BARRIERS and maps.tile(0, *q) == 0:
          seen.add(q)
          todo.append(q)
    xs, ys = [q[0] for q in seen], [q[1] for q in seen]
    self.assertEqual((c["valley_box"], c["valley_tiles"]), ([min(xs), max(xs), min(ys), max(ys)], len(seen)))


class TestVariantSuite(unittest.TestCase):
  def test_names_unique(self):
    names = [v.name for v in brokenmaps.VARIANTS]
    self.assertEqual(len(names), len(set(names)))

  def test_every_rule_is_seen_failing(self):
    """A check never seen failing is not trusted: each rule's error code is expected by at least one variant."""
    seen = set().union(*(v.codes for v in brokenmaps.VARIANTS))
    self.assertEqual({code for code, _, _ in mapcheck.RULES.values()} - seen, set())

  def test_variants_are_deterministic(self):
    for v in brokenmaps.VARIANTS[:12]:
      a = brokenmaps.build(v, ROM)[0]
      b = brokenmaps.build(v, ROM)[0]
      self.assertEqual(a.digest(), b.digest(), v.name)

  def test_variants_differ_from_the_originals(self):
    base = mapcheck.MapSet.from_rom(ROM).digest()
    for v in brokenmaps.VARIANTS:
      if v.name not in ("original", "dock_not_boardable", "boat_only_via_unreachable_town", "dock_in_desert_pond", "dock_in_lake"):   # these edit tables, not maps
        self.assertNotEqual(brokenmaps.build(v, ROM)[0].digest(), base, v.name)


def make_variant_test(variant):
  def test(self):
    self.assertEqual(brokenmaps.verdict(variant, ROM), [], variant.why)
  test.__doc__ = f"{variant.name}: {variant.why}"
  return test


for _v in brokenmaps.VARIANTS:
  setattr(TestVariantSuite, f"test_variant_{_v.name}", make_variant_test(_v))


class TestVaultExemption(unittest.TestCase):
  """The Saharia vault is exempt only for its two original tiles."""

  def test_exempt_tiles_are_exactly_the_original_ones(self):
    chk = mapcheck.Checker(mapcheck.MapSet.from_rom(ROM), mapcheck.Tables(ROM))
    self.assertEqual(chk.vaults, {(3, 11, 52), (3, 12, 52)})

  def test_a_third_tile_beside_the_vault_is_an_error(self):
    v = next(v for v in brokenmaps.VARIANTS if v.name == "vault_extended")
    _, _, errs, _ = brokenmaps.evaluate(v, ROM)
    unreachable = [f for f in errs if f.code == "UNREACHABLE"]   # (the other finding is the woods strip it leaves, EDGE_TILE)
    self.assertEqual(brokenmaps.points_of(unreachable), {(3, 13, 52)})


class TestDocCitations(unittest.TestCase):
  def setUp(self):
    self.text = DOC.read_text()

  def test_cited_headings_exist(self):
    """Each rule cites a real source section, not the section that holds the rules table itself."""
    have = set(headings(self.text))
    for rule, (_, heading, _) in mapcheck.RULES.items():
      self.assertIn(heading, have, f"{rule} cites a heading that docs/engine.md does not have")
      self.assertNotEqual(heading, SECTION, f"{rule} must cite an existing source section, not '{SECTION}'")

  def test_rules_section_lists_every_rule(self):
    body = section(self.text, SECTION)
    self.assertTrue(body, f"docs/engine.md has no '## {SECTION}' section")
    for rule, (code, _, _) in mapcheck.RULES.items():
      row = next((l for l in body.splitlines() if l.startswith(f"| {rule} |")), None)
      self.assertIsNotNone(row, f"{rule} has no table row")
      self.assertIn(f"`{code}`", row, f"{rule} row lacks its error code")

  def test_rules_section_names_each_cited_heading(self):
    """The evidence column of a rule's row mentions the section the rule cites."""
    body = section(self.text, SECTION)
    for rule, (_, heading, _) in mapcheck.RULES.items():
      row = next(l for l in body.splitlines() if l.startswith(f"| {rule} |"))
      self.assertIn(heading.split(" (")[0], row, f"{rule} row does not name '{heading}'")

  def test_rules_section_precedes_fixed_rules(self):
    hs = headings(self.text)
    self.assertLess(hs.index(SECTION), hs.index("Fixed rules (generated from rules.json)"))

  def test_generated_tables_in_sync(self):
    p = subprocess.run([sys.executable, str(ROOT / "tools/sync_engine_doc.py"), "--check"], capture_output=True, text=True, cwd=ROOT)
    self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
  unittest.main()
