#!/usr/bin/env python3
"""Static map checker CLI.

  tools/check_maps.py                      # the four original maps (read from the original ROM)
  tools/check_maps.py --dir DIR            # DIR/{continentia,forestria,archipelia,saharia}.bin
  tools/check_maps.py --rom ROM            # maps at 0x1AA8E of any ROM image (e.g. a built test ROM)
  options: --strict-edges (even the original maps' own edge-tile exceptions become errors), -v (list every finding in full)
Edge-tile mismatches the original maps already have are warnings; any new mismatch is an error (EDGE_TILE).

Exit status 0 = no errors (warnings allowed), 1 = errors. Prints at most ~20 lines.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kb import mapcheck  # noqa: E402
from kb.rom import Rom  # noqa: E402


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--dir", help="folder with the four continent .bin files")
  ap.add_argument("--rom", help="read the maps from this ROM image instead of the original")
  ap.add_argument("--strict-edges", action="store_true")
  ap.add_argument("-v", action="store_true")
  args = ap.parse_args()

  original = bytes(Rom.load().data)
  if args.dir:
    maps, label = mapcheck.MapSet.from_dir(args.dir), args.dir
  elif args.rom:
    maps, label = mapcheck.MapSet.from_rom(Path(args.rom).read_bytes()), args.rom
  else:
    maps, label = mapcheck.MapSet.from_rom(original), "original ROM"
  findings = mapcheck.check(maps, original, strict_edges=args.strict_edges)
  errs = mapcheck.errors(findings)
  limit = None if args.v else 12
  for f in (errs + [f for f in findings if f.severity == "warn"])[:limit]:
    print(f)
  more = len(errs) + len([f for f in findings if f.severity == "warn"]) - (limit or 10**6)
  if more > 0:
    print(f"... {more} more (use -v)")
  for f in findings:
    if f.severity == "info" and not args.v:
      print(f)
  codes = sorted({f.code for f in errs})
  print(f"{'FAIL' if errs else 'PASS'}  {label} [{maps.digest()}]: {len(errs)} errors{' (' + ', '.join(codes) + ')' if codes else ''}, "
        f"{len(findings) - len(errs)} warnings")
  return 1 if errs else 0


if __name__ == "__main__":
  sys.exit(main())
