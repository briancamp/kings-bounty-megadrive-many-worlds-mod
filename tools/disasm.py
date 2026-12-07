#!/usr/bin/env python3
"""Disassemble the original ROM: disasm.py START [LENGTH] (hex)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import capstone
from kb.rom import Rom
rom = Rom.load()
start = int(sys.argv[1], 16)
length = int(sys.argv[2], 16) if len(sys.argv) > 2 else 0x80
md = capstone.Cs(capstone.CS_ARCH_M68K, capstone.CS_MODE_M68K_000)
md.skipdata = True
for ins in md.disasm(bytes(rom.data[start:start + length]), start):
  print("%06X  %-20s %s %s" % (ins.address, ins.bytes.hex(), ins.mnemonic, ins.op_str))
