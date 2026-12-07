"""Assemble 68000 source (GNU binutils for m68k-elf: m68k-elf-as, -ld, -objcopy) at a fixed origin into a flat binary.

The tools are found on PATH (Homebrew: `brew install m68k-elf-binutils`); set KB_BINUTILS=DIR to use another folder.
"""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "build/asm"


def tool(name):
  """Path of a binutils program: $KB_BINUTILS/name, else name on PATH, else Homebrew's /opt/homebrew/bin/name."""
  d = os.environ.get("KB_BINUTILS")
  found = str(Path(d) / name) if d else shutil.which(name) or shutil.which(name, path="/opt/homebrew/bin:/usr/local/bin")
  if not found:
    raise SystemExit(f"{name} not found: install binutils for m68k-elf (e.g. `brew install m68k-elf-binutils`) or set KB_BINUTILS")
  return found


def _run(cmd):
  p = subprocess.run(cmd, capture_output=True, text=True)
  if p.returncode != 0:
    raise SystemExit(f"{' '.join(map(str, cmd))} failed:\n{p.stdout}{p.stderr}")
  if p.stderr.strip():  # assembler warnings count as errors: they hide wrong addressing modes
    raise SystemExit(f"assembler warnings for {cmd[-1]}:\n{p.stderr}")


def assemble(src, org, defsyms=None, tag=None):
  """Assemble the file `src` for address `org`; defsyms maps symbol names to ints. Returns the bytes."""
  src = Path(src)
  tag = tag or src.stem
  WORK.mkdir(parents=True, exist_ok=True)
  obj, elf, binf = (WORK / f"{tag}.{e}" for e in ("o", "elf", "bin"))
  cmd = [tool("m68k-elf-as"), "-m68000"]
  for name, value in (defsyms or {}).items():
    cmd.append(f"--defsym={name}={value:#x}")
  _run(cmd + ["-o", obj, src])
  _run([tool("m68k-elf-ld"), f"-Ttext={org:#x}", f"--entry={org:#x}", "-o", elf, obj])
  _run([tool("m68k-elf-objcopy"), "-O", "binary", elf, binf])
  return binf.read_bytes()
