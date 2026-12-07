#!/usr/bin/env python3
"""Run tools/tour.py on a P4a ROM with a forced map tuple (tour.py itself is not touched).

  tools/tour_forced.py --force-maps a,b,c,d  [tour.py arguments: --rom ROM --plan-from DIR --continent C --name N ...]

The tour bot boots from tests/mame/tour/boot.steps and cannot poke RAM before the new game. This wrapper imports tour.py, wraps its
`steps_text` so the boot include becomes a copy of boot.steps with `poke8 $FF5624..7` (the chosen index per continent) and
`poke8 $FF5628 A5` (use the poked indexes) right after the first `wait 1200` (title screen, before Start), and runs tour.main().
--plan-from must hold the maps of that tuple (folder with continentia.bin ... saharia.bin). The copy is written to
build/p4a/boot-force-A-B-C-D.steps. Exit status and output are tour.py's.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
from kb import offsets  # noqa: E402
import tour  # noqa: E402

BOOT = ROOT / "tests/mame/tour/boot.steps"
RAM_IDX, RAM_FORCE, FORCE_MAGIC = offsets.RAM_MAP_IDX, offsets.RAM_MAP_FORCE, 0xA5


def forced_boot(tuple_):
  """Path of a boot step file = tests/mame/tour/boot.steps + the pokes after its first `wait 1200`."""
  assert len(tuple_) == 4 and all(0 <= i <= 254 for i in tuple_)
  lines, out, done = BOOT.read_text().splitlines(), [], False
  for line in lines:
    out.append(line)
    if not done and line.strip() == "wait 1200":
      out += [f"poke8 {RAM_IDX + k:X} {i:02X}" for k, i in enumerate(tuple_)] + [f"poke8 {RAM_FORCE:X} {FORCE_MAGIC:X}"]
      done = True
  assert done, "boot.steps has no `wait 1200`"
  path = ROOT / f"build/p4a/boot-force-{'-'.join(map(str, tuple_))}.steps"
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text("\n".join(out) + "\n")
  return path


def main():
  argv = sys.argv[1:]
  if "--force-maps" not in argv:
    sys.exit("usage: tour_forced.py --force-maps a,b,c,d [tour.py arguments]")
  i = argv.index("--force-maps")
  tuple_ = tuple(int(v) for v in argv[i + 1].split(","))
  del argv[i:i + 2]
  boot = forced_boot(tuple_)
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
