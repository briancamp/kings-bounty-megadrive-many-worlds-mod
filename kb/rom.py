"""Load the original King's Bounty ROM read-only, patch a copy in memory, write it out."""

import hashlib
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROM_DIR = ROOT / "roms"       # default place for the user's own ROM (git-ignored); $KB_ROM overrides it
# King's Bounty - The Conqueror's Quest (USA), 512 KB, raw (non-interleaved) binary.
EXPECTED_SHA1 = "32f90806f44a0bd1d65d84ceeb644681b9cee967"

CHECKSUM_OFFSET = 0x18E
CHECKSUM_START = 0x200
ROM_END_OFFSET = 0x1A4   # header: u32 address of the last ROM byte
SRAM_HEADER = 0x1B0      # header: "RA" here would declare SRAM; this game has none
PAD_BYTE = 0xFF          # the original ROM's unused tail is 0xFF
ROM_SIZE = 0x80000       # 512 KB


def rom_path():
  """The original ROM: $KB_ROM if set, else the file in roms/ whose SHA-1 is EXPECTED_SHA1 (any name)."""
  env = os.environ.get("KB_ROM")
  if env:
    return Path(env)
  found = sorted(f for f in ROM_DIR.glob("*") if f.is_file() and f.stat().st_size == ROM_SIZE
                 and hashlib.sha1(f.read_bytes()).hexdigest() == EXPECTED_SHA1) if ROM_DIR.is_dir() else []
  if not found:
    raise SystemExit(f"original ROM not found: put your copy of King's Bounty - The Conqueror's Quest (USA), raw binary, SHA-1 "
                     f"{EXPECTED_SHA1}, in {ROM_DIR}/ or set KB_ROM=/path/to/rom")
  return found[0]


class Rom:
  def __init__(self, data, source=None):
    self.data = bytearray(data)
    self.original = bytes(data)
    self.source = source

  @classmethod
  def load(cls, path=None):
    path = Path(path or rom_path())
    data = path.read_bytes()
    sha1 = hashlib.sha1(data).hexdigest()
    if sha1 != EXPECTED_SHA1:
      raise SystemExit(f"{path}: SHA-1 {sha1} is not the expected ROM ({EXPECTED_SHA1})")
    return cls(data, source=path.resolve())

  # Big-endian accessors, as the 68000 uses.
  def u8(self, off):
    return self.data[off]

  def u16(self, off):
    return int.from_bytes(self.data[off:off + 2], "big")

  def set_u8(self, off, value):
    self.data[off] = value

  def set_u16(self, off, value):
    if not 0 <= value <= 0xFFFF:
      raise ValueError(f"{value} does not fit in 16 bits")
    self.data[off:off + 2] = value.to_bytes(2, "big")

  def u32(self, off):
    return int.from_bytes(self.data[off:off + 4], "big")

  def set_u32(self, off, value):
    self.data[off:off + 4] = value.to_bytes(4, "big")

  def pad(self, size):
    """Grow the ROM to `size` bytes with 0xFF and set the header's ROM end address (linear, no mapper)."""
    if size < len(self.data) or size % 0x20000 or size > 0x400000:
      raise SystemExit(f"cannot pad to {size:#x}: must be >= {len(self.data):#x}, a multiple of 128 KB, at most 4 MB")
    assert self.data[SRAM_HEADER:SRAM_HEADER + 2] != b"RA", "unexpected SRAM header"
    self.data += bytes([PAD_BYTE]) * (size - len(self.data))
    self.set_u32(ROM_END_OFFSET, size - 1)

  def checksum(self):
    d = self.data
    return sum(int.from_bytes(d[i:i + 2], "big") for i in range(CHECKSUM_START, len(d), 2)) & 0xFFFF

  def fix_checksum(self):
    self.set_u16(CHECKSUM_OFFSET, self.checksum())

  def changes(self):
    """Yield (offset, new_bytes) runs that differ from the original."""
    d, o = self.data, self.original
    i, n = 0, min(len(d), len(o))
    while i < n:
      if d[i] != o[i]:
        j = i
        while j < n and d[j] != o[j]:
          j += 1
        yield i, bytes(d[i:j])
        i = j
      else:
        i += 1
    if len(d) > len(o):
      yield len(o), bytes(d[len(o):])

  def write(self, out_path):
    out_path = Path(out_path)
    if self.source and out_path.resolve() == self.source:
      raise SystemExit("refusing to overwrite the original ROM")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(self.data)

  def write_ips(self, out_path):
    """Write an IPS patch (records of at most 0xFFFF bytes, offsets below 16 MB)."""
    out = bytearray(b"PATCH")
    for off, chunk in self.changes():
      for k in range(0, len(chunk), 0xFFFF):
        part = chunk[k:k + 0xFFFF]
        pos = off + k
        if pos == 0x454F46:  # "EOF" as an offset would end the patch early
          raise SystemExit("IPS cannot encode a change at offset 0x454F46")
        if len(part) > 8 and part.count(part[0]) == len(part):
          # RLE record: size 0, then run length and the byte (keeps the 4 MB padding small).
          out += pos.to_bytes(3, "big") + b"\0\0" + len(part).to_bytes(2, "big") + part[:1]
        else:
          out += pos.to_bytes(3, "big") + len(part).to_bytes(2, "big") + part
    out += b"EOF"
    Path(out_path).write_bytes(out)
