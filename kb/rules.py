"""rules.json: the measured game rules the checker uses. Every load verifies the version hash.

The hash is SHA-256 over the canonical JSON (sorted keys, no whitespace) of everything except the
"hash" field itself, so any edit without `python3 -m kb.rules --rehash` makes loading fail.
"""

import hashlib
import json
import sys
from pathlib import Path

RULES_PATH = Path(__file__).resolve().parent.parent / "rules.json"


def content_hash(rules):
  body = {k: v for k, v in rules.items() if k != "hash"}
  return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load(path=RULES_PATH):
  rules = json.loads(Path(path).read_text())
  if "version" not in rules or "hash" not in rules:
    raise SystemExit(f"{path}: missing version or hash")
  if rules["hash"] != content_hash(rules):
    raise SystemExit(f"{path}: hash mismatch (edited without --rehash?)")
  return rules


def rehash(path=RULES_PATH):
  path = Path(path)
  rules = json.loads(path.read_text())
  rules["hash"] = content_hash(rules)
  path.write_text(json.dumps(rules, indent=1) + "\n")
  return rules["hash"]


if __name__ == "__main__":
  if "--rehash" in sys.argv:
    print("rules.json hash", rehash())
  else:
    r = load()
    print(f"rules.json version {r['version']} hash {r['hash'][:12]} OK")
