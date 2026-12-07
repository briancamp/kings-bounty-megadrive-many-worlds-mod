#!/usr/bin/env python3
"""Disassemble what ships in a patched ROM: the hook at 0x2750-0x2770 and the selector routine.

  python3 tools/disasm_patched.py build/selector.md   # prints, and writes build/disasm/patched.txt
The routine's length is taken from the assembled size of asm/selector.s.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kb import offsets  # noqa: E402
from kb.asm import tool  # noqa: E402
from kb.patches import selector_code  # noqa: E402

OBJDUMP = tool("m68k-elf-objdump")


def disasm(data, start, end):
  """Disassemble data[start:end] as 68000 code with addresses shown as in the ROM."""
  with tempfile.NamedTemporaryFile(suffix=".bin") as f:
    f.write(data[start:end])
    f.flush()
    p = subprocess.run([OBJDUMP, "-D", "-b", "binary", "-m", "m68k:68000", f"--adjust-vma={start:#x}", f.name],
                       capture_output=True, text=True, check=True)
  return [l for l in p.stdout.splitlines() if l[:1].isspace() or l.startswith(("0", "Disassembly"))][1:]


def main():
  data = Path(sys.argv[1]).read_bytes()
  org = offsets.SELECTOR_ORG
  ranges = [("hook in SetupGame", 0x2750, 0x2770), ("selector routine", org, org + len(selector_code()))]
  out = []
  for name, a, b in ranges:
    out.append(f"; {name} {a:#x}-{b - 1:#x}")
    out += disasm(data, a, b)
  text = "\n".join(out) + "\n"
  dest = ROOT / "build/disasm/patched.txt"
  dest.parent.mkdir(parents=True, exist_ok=True)
  dest.write_text(text)
  print(text, end="")


if __name__ == "__main__":
  main()
