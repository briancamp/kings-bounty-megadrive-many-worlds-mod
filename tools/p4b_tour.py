#!/usr/bin/env python3
"""P4b: run tools/tour.py on a world-code ROM; the new game starts from a typed world code (tour.py itself is not touched).

  tools/p4b_tour.py --world-code CODE  [tour.py arguments: --rom ROM --plan-from DIR --continent C --name N ...]

Like tools/tour_forced.py, but the boot include becomes a generated step file: start menu entry 4, the 10 symbols typed on the grid, Start
(tools/p4b_flows.raw_entry_steps), then `waitram8 FFE472 1 600`. --plan-from must hold the maps of the code's tuple. Exit status and output are tour.py's.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
import p4b_flows  # noqa: E402
import tour  # noqa: E402

BOOT = ROOT / "tests/mame/tour/boot.steps"


def code_boot(code):
  """Path of a boot step file that types `code` at the title."""
  lines = ["tag boot"] + p4b_flows.raw_entry_steps(code, 120) + ["waitram8 FFE472 1 900", "tag start"]
  path = ROOT / f"build/p4b/boot-code-{code}.steps"
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text("\n".join(lines) + "\n")
  return path


def main():
  argv = sys.argv[1:]
  if "--world-code" not in argv:
    sys.exit("usage: p4b_tour.py --world-code CODE [tour.py arguments]")
  i = argv.index("--world-code")
  boot = code_boot(argv[i + 1])
  del argv[i:i + 2]
  original = tour.steps_text

  def steps_text(*a, **kw):
    text = original(*a, **kw)
    old = f"include {BOOT}"
    assert old in text, "tour.py no longer includes tests/mame/tour/boot.steps"
    return text.replace(old, f"include {boot}")
  tour.steps_text = steps_text
  sys.argv = [sys.argv[0]] + argv
  return tour.main()


if __name__ == "__main__":
  sys.exit(main())
