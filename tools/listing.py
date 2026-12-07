#!/usr/bin/env python3
"""Regenerate the labelled 68000 listing of the original ROM into build/disasm/ (git-ignored).

  python3 tools/listing.py

Writes:
  names.txt      MacsBug symbols: address of the 0x80|len byte after each `rts`, name
  jumptable.txt  A5 jump table at 0x312 + 6k (`jmp abs.l`): JT $off(a5) entry -> target
  functions.txt  START-END name; START = first `link a6` after the previous symbol, END = symbol address
  full.txt       whole ROM 0x200-0x80000 split at function boundaries; jsr/bsr/jmp targets labelled
                 (`; Name+off`, A5 calls `; -> Name`)
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import capstone  # noqa: E402
from kb.rom import Rom  # noqa: E402

OUT = ROOT / "build" / "disasm"
A5 = 0x312
END = 0x80000


def macsbug_names(d):
  out = []
  for i in range(0x200, len(d) - 2):
    if d[i] == 0x4E and d[i + 1] == 0x75 and 0x81 <= d[i + 2] <= 0x9F:
      s = d[i + 3:i + 3 + (d[i + 2] & 0x7F)]
      if all(32 < c < 127 for c in s):
        out.append((i + 2, s.decode()))
  return out


def jump_table(d):
  jt = []
  k = A5
  while d[k] == 0x4E and d[k + 1] == 0xF9:
    jt.append((k - A5, k, int.from_bytes(d[k + 2:k + 6], "big")))
    k += 6
  return jt


def functions(d, names):
  funcs, prev = [], 0x200
  for a, n in names:
    i = d.find(b"\x4e\x56", prev, a)   # link a6
    funcs.append((i if i >= 0 else prev, a, n))
    prev = (a + 1 + (d[a] & 0x7F) + 1) & ~1
  return funcs


def main():
  d = bytes(Rom.load().data)
  OUT.mkdir(parents=True, exist_ok=True)
  names = macsbug_names(d)
  jt = jump_table(d)
  funcs = functions(d, names)
  (OUT / "names.txt").write_text("".join("%06X %s\n" % (a, n) for a, n in names))
  (OUT / "jumptable.txt").write_text("".join("JT $%x(a5) %06X -> %06X\n" % e for e in jt))
  (OUT / "functions.txt").write_text("".join("%06X-%06X %s\n" % f for f in funcs))
  jtmap = {"$%x(a5)" % off: t for off, _, t in jt}

  def fname(x):
    for a, b, n in funcs:
      if a <= x < b:
        return n + ("" if x == a else "+%X" % (x - a))
    return "?"

  segs, pos = [], 0x200
  for a, b, n in funcs:
    if a > pos:
      segs.append((pos, a, None))
    segs.append((a, b, n))
    pos = (b + 1 + (d[b] & 0x7F) + 1) & ~1
  segs.append((pos, END, None))
  md = capstone.Cs(capstone.CS_ARCH_M68K, capstone.CS_MODE_M68K_000)
  md.skipdata = True
  with open(OUT / "full.txt", "w") as out:
    for a, b, n in segs:
      out.write("\n; ======== %s %06X-%06X ========\n" % (n or "unnamed", a, b))
      for ins in md.disasm(d[a:b], a):
        s = "%06X  %-20s %s %s" % (ins.address, ins.bytes.hex(), ins.mnemonic, ins.op_str)
        m = re.search(r"jsr (\$[0-9a-f]+\(a5\))", s)
        if m and m.group(1) in jtmap:
          s += "   ; -> %s" % fname(jtmap[m.group(1)])
        m = re.search(r"(?:jsr|bsr\.[bw]|jmp) \$([0-9a-f]+)(?:\(pc\)|\.l)?$", s)
        if m:
          s += "   ; %s" % fname(int(m.group(1), 16))
        out.write(s.rstrip() + "\n")
  print("listing: %d names, %d jump-table entries, %d functions -> %s" % (len(names), len(jt), len(funcs), OUT))


if __name__ == "__main__":
  main()
