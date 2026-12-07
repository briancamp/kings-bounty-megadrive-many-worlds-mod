"""Repository scan shared by the gates: files that could be committed and share a 32-byte run with the original ROM."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def rom_derived_files():
  """Files in git (tracked, or untracked and not ignored) that share a 32-byte run (at least 5 distinct byte values) with the ROM."""
  from kb.rom import Rom
  rom = bytes(Rom.load().data)
  windows = {rom[i:i + 32] for i in range(0, len(rom) - 32, 16) if len(set(rom[i:i + 32])) > 4}
  names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.split()
  bad = []
  for name in names:
    path = ROOT / name
    if not path.is_file():
      continue
    data = path.read_bytes()
    if any(data[i:i + 32] in windows for i in range(0, max(0, len(data) - 31))):
      bad.append(name)
  return bad
