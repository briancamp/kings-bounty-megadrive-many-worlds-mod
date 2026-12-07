#!/usr/bin/env python3
"""Keep the generated tables in docs/engine.md equal to kb/offsets.py and rules.json.

  python3 tools/sync_engine_doc.py          # rewrite the generated blocks
  python3 tools/sync_engine_doc.py --check  # exit 1 if any block is out of date (used by the gate)

A block is the text between `<!-- BEGIN generated:NAME -->` and `<!-- END generated:NAME -->`.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kb import offsets, rules as rules_mod  # noqa: E402

DOC = Path(__file__).resolve().parent.parent / "docs/engine.md"


def h(v):
  return f"0x{v:02X}" if isinstance(v, int) else str(v)


def render_offsets(_rules):
  rows = ["| Name | Value |", "|---|---|"]
  for name in sorted(vars(offsets)):
    v = getattr(offsets, name)
    if name.isupper() and isinstance(v, (int, tuple)):
      val = ", ".join(f"0x{x:X}" for x in v) if isinstance(v, tuple) else f"0x{v:X}"
      rows.append(f"| `{name}` | {val} |")
  return "\n".join(rows)


def yn(v):
  return {True: "yes", False: "no", None: "-"}.get(v, str(v))


def render_passability(rules):
  rows = ["| Tiles | Name | Foot | Boat | Flying | Fly landing | Monsters |", "|---|---|---|---|---|---|---|"]
  for r in rules["passability"]:
    lo, hi = r["tiles"]
    span = h(lo) if lo == hi else f"{h(lo)}-{h(hi)}"
    rows.append(f"| {span} | {r['name']} | {yn(r['foot'])} | {r['boat']} | {yn(r['fly'])} | {yn(r['land'])} | {yn(r['monster'])} |")
  return "\n".join(rows)


def render_events(rules):
  rows = ["| Tile | Handler | Address | Measured result |", "|---|---|---|---|"]
  for e in rules["events"]:
    rows.append(f"| {e['tiles']} | {e['handler']} | {e['addr']} | {e['result']} |")
  return "\n".join(rows)


def render_fixed(rules):
  rows = ["| Rule | Value |", "|---|---|"]
  for k, v in rules["fixed"].items():
    rows.append(f"| `{k}` | {v} |")
  return "\n".join(rows)


RENDERERS = {
  "offsets": render_offsets,
  "passability": render_passability,
  "events": render_events,
  "fixed": render_fixed,
}


def sync(text, rules):
  def repl(m):
    name = m.group(1)
    if name not in RENDERERS:
      raise SystemExit(f"unknown generated block {name}")
    return f"<!-- BEGIN generated:{name} -->\n{RENDERERS[name](rules)}\n<!-- END generated:{name} -->"
  return re.sub(r"<!-- BEGIN generated:(\w+) -->.*?<!-- END generated:\1 -->", repl, text, flags=re.S)


def main():
  rules = rules_mod.load()
  text = DOC.read_text()
  new = sync(text, rules)
  blocks = re.findall(r"<!-- BEGIN generated:(\w+) -->", text)
  if "--check" in sys.argv:
    if new != text:
      print("docs/engine.md generated tables are out of date: run tools/sync_engine_doc.py")
      sys.exit(1)
    print(f"docs/engine.md in sync ({', '.join(blocks)}); rules.json v{rules['version']} {rules['hash'][:12]}")
  else:
    DOC.write_text(new)
    print(f"synced {', '.join(blocks)}")


if __name__ == "__main__":
  main()
