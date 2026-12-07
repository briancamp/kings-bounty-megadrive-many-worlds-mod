#!/usr/bin/env python3
"""Generate a continent and write the four continent maps (P2 track A, P3 shared core).

  tools/gen_continent.py [--continent saharia|forestria|archipelia|continentia] [--seed N] [--out DIR] [--ascii] [--single]
    DIR defaults to build/gen/NAME-sN; the theme's default seed (saharia: kb/gensaharia.py DEFAULT_SEED) also fills build/gen/NAME.
    DIR/{continentia,forestria,archipelia,saharia}.bin: the three other maps are copied from the original ROM at run time.
    --single also writes the generated continent alone (4096 bytes) to build/pool/NAME/all/sN.bin.
  then: python3 tools/check_maps.py --dir DIR   and   python3 build.py --size 4M gen-slot1 --out build/gen-slot1.md

Same (continent, seed), same bytes. Outputs are ROM-derived: keep them in build/ (git-ignored).
Themes: kb/gen<name>.py on kb/gencommon.py (extension API in its docstring).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kb.gencommon import main  # noqa: E402

if __name__ == "__main__":
  sys.exit(main())
