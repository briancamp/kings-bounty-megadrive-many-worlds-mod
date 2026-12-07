#!/usr/bin/env python3
"""Gate-style check of the completion runner: runs tools/completion/run.py for the requested stage (twice, to prove
determinism) and prints PASS/FAIL in at most 20 lines. Exit status 0 = pass.

  python3 tools/completion/check.py [--stage 1] [--repeat 2]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--stage", default="1", choices=["1", "continent", "full"])
  ap.add_argument("--repeat", type=int, default=2)
  ap.add_argument("--rom", default=None, help="ROM to run (default: original + base patches); copied, never modified")
  a = ap.parse_args()
  name = f"check-stage{a.stage}"
  res = run.run(a.stage, name, a.repeat, a.rom)
  print(run.summary(res, name))
  return 0 if res["ok"] else 1


if __name__ == "__main__":
  sys.exit(main())
