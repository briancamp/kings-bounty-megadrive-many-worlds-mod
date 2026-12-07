#!/usr/bin/env python3
"""P1 gate (minimum tooling): tools/gate.sh P1 [--quick]. One line per check, at most ~20 lines.
--quick skips the MAME tour runs (control, walled-in town, determinism)."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from kb import rules as rules_mod  # noqa: E402
import repo_scan  # noqa: E402

QUICK = "--quick" in sys.argv
PY = sys.executable
results = []


def check(name, ok, detail=""):
  results.append(ok)
  print(f"{'PASS' if ok else 'FAIL'}  {name}{': ' + detail if detail else ''}")


def run(cmd, timeout=1800):
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
  return p.returncode, p.stdout + p.stderr


def unittest_summary(out):
  m = re.search(r"Ran (\d+) tests? in [\d.]+s\s+(OK|FAILED[^\n]*)", out)
  return (m.group(1), m.group(2)) if m else ("0", "no result")


def main():
  try:
    r = rules_mod.load()
    check("rules.json hash", True, f"v{r['version']} {r['hash'][:12]}")
  except SystemExit as e:
    check("rules.json hash", False, str(e))
  code, out = run(f"{PY} tools/sync_engine_doc.py --check")
  check("engine.md tables match offsets.py/rules.json", code == 0, out.strip().splitlines()[-1])

  code, out = run(f"{PY} tools/check_maps.py")
  check("checker passes the four original maps", code == 0, out.strip().splitlines()[-1])

  code, out = run(f"{PY} -m unittest discover -s tests/py -p test_mapcheck.py 2>&1")
  n, verdict = unittest_summary(out)
  check("checker calibration: each broken map fails with exactly its error; rules cite engine.md", code == 0, f"{n} tests {verdict}")

  bad = repo_scan.rom_derived_files()
  check("no ROM-derived data in git", not bad, ", ".join(bad))

  if QUICK:
    print("SKIP  tour bot: control pass, walled-in town fail, determinism (--quick)")
  else:
    code, out = run(f"{PY} -m unittest discover -s tests/py -p test_tour.py -v 2>&1")
    n, verdict = unittest_summary(out)
    check("tour bot: control passes, walled-in town fails, reruns identical", code == 0, f"{n} tests {verdict}")
  print(f"P1 gate: {sum(results)}/{len(results)} checks pass")
  sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
  main()
