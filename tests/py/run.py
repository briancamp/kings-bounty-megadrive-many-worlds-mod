#!/usr/bin/env python3
"""Run the Python test suites in tests/py from anywhere: python3 tests/py/run.py [-v] [NAME ...]

Prints one summary line (failures in full). Exit status 0 = all pass.
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE))


def main(argv):
  verbose = "-v" in argv
  names = [a for a in argv if not a.startswith("-")]
  loader = unittest.TestLoader()
  suite = loader.loadTestsFromNames(names) if names else loader.discover(str(HERE), pattern="test_*.py", top_level_dir=str(HERE))
  result = unittest.TextTestRunner(verbosity=2 if verbose else 0, stream=sys.stdout if verbose else open("/dev/null", "w")).run(suite)
  for _, tb in result.failures + result.errors:
    print(tb)
  print(f"{'PASS' if result.wasSuccessful() else 'FAIL'}  {result.testsRun} tests, {len(result.failures)} failures, "
        f"{len(result.errors)} errors")
  return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
