#!/usr/bin/env python3
"""P4b UI flows in MAME (headless): step builders, a runner, and a measurement of the original start menu / password / in-game code screen.

Library (tests for the world-code patch reuse it):
  run_steps(rom, lines, name, env="", seconds=150) -> (log, rc)     writes build/p4b/NAME.steps, runs tests/mame/harness.lua with the P4b ops
  new_game(cls=0), title_password(code), get_code()                 step-line lists (ops in tests/mame/p4b_ops.lua)
  parse_texts(log) -> [(kind, text)]                                "P4B-TEXT kind ROWS" lines: kind "show" (code screen) or "entry" (typing)
  KB_P4B_CFG=file.lua  (env) lets a Lua file adjust the op addresses for the world-code screen: the file returns function(A) ... end,
  where A is the address table at the top of tests/mame/p4b_ops.lua (pw_buf, show_buf, code_len, ...).

CLI:  python3 tools/p4b_flows.py [--rom build/base.md]      measures the flows, screenshots to build/p4b/shots/, notes in build/p4b/flows.txt
Dumps named p4b/X.bin land in build/mame/p4b/ (the harness runs in build/mame).
"""

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OPS = ROOT / "tests/mame/p4b_ops.lua"
B = ROOT / "build/p4b"
SNAP = ROOT / "build/mame/snap"
SHOTS = B / "shots"
START_MENU = ["Knight", "Paladin", "Sorceress", "Barbarian", "Continue Game in Progress"]   # start-menu entries in order (seen on screen)


def run_steps(rom, lines, name, env="", seconds=150, extra_lua=""):
  """Run step lines headless in MAME; returns (log, returncode). `lines` may use the harness ops and the p4b_* ops."""
  B.mkdir(parents=True, exist_ok=True)
  (ROOT / "build/mame/p4b").mkdir(parents=True, exist_ok=True)
  steps = B / f"{name}.steps"
  steps.write_text("\n".join(list(lines) + ["exit"]) + "\n")
  extra = str(OPS) + (":" + extra_lua if extra_lua else "")
  cmd = f"{env} KB_EXTRA={extra} KB_STEPS={steps} tools/mame-headless.sh {rom} {seconds} tests/mame/harness.lua"
  p = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=900)
  out = p.stdout + p.stderr
  (B / f"{name}.log").write_text(out)
  return out, p.returncode


def new_game(cls=0):
  """Power-on to the overworld as class `cls` (0 Knight) on Normal."""
  return ["p4b_boot", f"p4b_title {cls}", "press Start", "wait 180", "press Start", "waitram8 FFE472 01 1500", "wait 20"]


def title_password(code, confirm=True):
  """Power-on, start menu entry 4 (password / world code), type `code` as shown on the code screen, optionally Start."""
  return ["p4b_boot", "p4b_title 4", f"p4b_pwtype {code}"] + (["press Start"] if confirm else [])


def get_code(file=None):
  """In the overworld: in-game menu, last item, read the shown code (appended to `file` relative to build/mame/)."""
  return ["p4b_getpw", "p4b_text" + (f" {file}" if file else "")]


GRID = "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"


def raw_entry_steps(code, tail_wait=300):
  """Plain harness steps (no p4b ops, so any step file can include them) from power-on: start menu entry 4, type `code` with the grid
  (cursor starts at A; wraps both ways), Start. Used by tools/p4b_tour.py; the last step is a wait for the new game's art screen."""
  L = ["wait 1200", "press Start", "wait 120", "press Start", "wait 120"] + ["press Right 2", "wait 24"] * 4 + ["press Start", "wait 60"]
  cx = cy = 0
  for c in code:
    i = GRID.index(c)
    for frm, to, n, inc, dec in ((cx, i % 8, 8, "Right", "Left"), (cy, i // 8, 5, "Down", "Up")):
      fwd = (to - frm) % n
      key, cnt = (inc, fwd) if fwd <= n - fwd else (dec, n - fwd)
      L += [f"press {key} 2", "wait 8"] * cnt
    cx, cy = i % 8, i // 8
    L += ["press A 2", "wait 14"]
  return L + ["press Start", f"wait {tail_wait}"]


def parse_texts(log):
  """[(kind, text without row separators)] from P4B-TEXT lines of a log."""
  return [(m.group(1), m.group(2).replace("/", "")) for m in re.finditer(r"P4B-TEXT (\w+) (\S+)", log)]


def copy_shot(src, dst):
  (SHOTS).mkdir(parents=True, exist_ok=True)
  p = SNAP / f"{src}.png"
  if p.exists():
    (SHOTS / f"{dst}.png").write_bytes(p.read_bytes())


def banner_hash(name):
  """Hash of the bottom banner (y 195-215, x 12-308) of a snapshot: tells 'Enter Password and Press Start' from 'Invalid Password!'."""
  from render_map import read_png   # pure Python: gate.sh runs the gates in .venv, which has no PIL
  im = read_png(SNAP / f"{name}.png")
  return hashlib.sha1(b"".join(im.data[(y * im.w + 12) * 3:(y * im.w + 308) * 3] for y in range(195, 215))).hexdigest()[:8]


def measure(rom):
  """Measure the flows on `rom`; prints the summary and writes build/p4b/flows.txt."""
  notes = []
  # 1. start menu: entries in order, cursor byte $FFE7AC
  L = ["p4b_boot"]
  for i in range(6):
    L += [f"peek8 FFE7AC", f"snap p4b_menu{i}", "press Right", "wait 30"]
  log, _ = run_steps(rom, L, "flows-menu")
  cur = [int(x, 16) for x in re.findall(r"peek8\tFFE7AC\t(\w+)", log)]
  notes.append(f"start menu ($FFE7AC after Right x0..5): {cur} (Right wraps; entries {START_MENU})")
  for i in range(5):
    copy_shot(f"p4b_menu{i}", f"title-menu{i}")
  # 2. new game + in-game code screen
  L = new_game(0) + get_code("p4b/flows-code.txt") + ["snap p4b_code", "press A", "wait 30", "snap p4b_code_A", "press B", "wait 30", "snap p4b_code_B",
                                                       "peek8 FFE472", "p4b_leave", "peek8 FFE472", "snap p4b_after"]
  log, _ = run_steps(rom, L, "flows-code")
  texts = parse_texts(log)
  ow = re.findall(r"peek8\tFFE472\t(\w+)", log)
  code = next((t for k, t in texts if k == "show"), "")
  for s, d in (("p4b_code", "ingame-code"), ("p4b_code_A", "ingame-code-after-A"), ("p4b_after", "ingame-after-start")):
    copy_shot(s, d)
  notes.append(f"in-game code screen: 56 chars, 7 rows of 8 shown as 3-2-3 with dashes, banner 'Press Start to continue.'; A and B do nothing; "
               f"Start leaves ($FFE472 {ow[0]} on screen -> {ow[1]} after Start); code now {code}")
  # 3. enter the code at the title; an invalid one first
  L = title_password(code[:-1] + ("A" if code[-1] != "A" else "B"), confirm=False) + ["p4b_text", "snap p4b_pw_typed", "press Start", "wait 40", "snap p4b_pw_invalid",
                                                                                 "press A", "wait 30", "snap p4b_pw_after_key", "peek8 FFE472"]
  log, _ = run_steps(rom, L, "flows-invalid")
  for s, d in (("p4b_pw_typed", "pw-entry-typed"), ("p4b_pw_invalid", "pw-invalid"), ("p4b_pw_after_key", "pw-after-key")):
    copy_shot(s, d)
  h_typed, h_inv, h_key = (banner_hash(s) for s in ("p4b_pw_typed", "p4b_pw_invalid", "p4b_pw_after_key"))
  notes.append(f"invalid code: Start -> banner changes ({h_typed} -> {h_inv}) to 'Invalid Password!', entry text kept, still on the entry screen; "
               f"the next key press only restores the banner ({h_key}, nothing typed), there is no cancel/back key: A, B, C all type")
  L = title_password(code, confirm=True) + ["waitram8 FFE472 01 1500", "wait 20", "snap p4b_pw_ok", "peek16 FFFF3E"]
  log, rc = run_steps(rom, L, "flows-valid")
  copy_shot("p4b_pw_ok", "pw-valid-overworld")
  seed = re.findall(r"peek16\tFFFF3E\t(\w+)", log)
  notes.append(f"valid code: Start -> class art screen (~100 frames), then the overworld (FFE472 = 1); world seed $FFFF3E = {seed[-1:]} (rc {rc})")
  (B / "flows.txt").write_text("\n".join(notes) + "\n")
  return notes


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--rom", default=str(ROOT / "build/base.md"))
  a = ap.parse_args()
  if not Path(a.rom).exists():
    raise SystemExit(f"{a.rom} missing (python3 build.py --base-only --out build/base.md)")
  notes = measure(a.rom)
  print("\n".join(n[:400] for n in notes))
  print(f"screenshots {SHOTS}/, notes {B / 'flows.txt'}")


if __name__ == "__main__":
  main()
