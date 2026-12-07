#!/usr/bin/env python3
"""Build a test ROM (and matching IPS patch) from the original with the named development patches.

  python3 build.py --base-only --out build/base.md                 # original + base patches (integrity check off)
  python3 build.py --size 4M selector-slot1 --out build/sel.md     # 4 MB, the one-slot selector loading slot 1
  python3 build.py --size 4M gen-slot1 --out build/gen-slot1.md    # slot 1 = the maps in $KB_GEN_DIR (default build/gen/saharia)
  python3 build.py --rom PATH ...                                  # original ROM (default: $KB_ROM, else roms/)

These are the test builds the gates and tools use; the release ROM is built by tools/release.py.
The original ROM is only read. Output goes to build/ (git-ignored).
"""

import argparse
from pathlib import Path

from kb.patches import BASE_PATCHES, PATCHES
from kb.rom import Rom

ROOT = Path(__file__).resolve().parent


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("patches", nargs="*", help=f"patches to apply: {', '.join(PATCHES)}")
  parser.add_argument("--rom", help="original ROM (default: $KB_ROM, else the one ROM file in roms/)")
  parser.add_argument("--out", required=True, type=Path)
  parser.add_argument("--base-only", action="store_true", help="apply only the base patches (e.g. build/base.md)")
  parser.add_argument("--size", help="pad the ROM to this size (e.g. 4M) and update the header's ROM end address")
  args = parser.parse_args()

  names = [] if args.base_only else args.patches
  if not names and not args.base_only:
    parser.error("name at least one patch, or --base-only")
  unknown = [n for n in names if n not in PATCHES]
  if unknown:
    parser.error(f"unknown patch(es): {', '.join(unknown)}")

  rom = Rom.load(args.rom)
  if args.size:
    size = int(args.size[:-1]) * (1 << 20) if args.size.upper().endswith("M") else int(args.size, 0)
    rom.pad(size)
    print(f"padded to {size // 1024} KB, header ROM end {rom.u32(0x1A4):#010x}")
  for name, patch in BASE_PATCHES.items():
    patch(rom)
    print(f"applied {name} (base)")
  for name in names:
    PATCHES[name](rom)
    print(f"applied {name}")
  rom.fix_checksum()
  rom.write(args.out)
  ips = args.out.with_suffix(".ips")
  rom.write_ips(ips)
  changed = sum(len(c) for _, c in rom.changes())
  print(f"wrote {args.out} ({changed} bytes changed, checksum {rom.u16(0x18E):04X})")
  print(f"wrote {ips}")


if __name__ == "__main__":
  main()
