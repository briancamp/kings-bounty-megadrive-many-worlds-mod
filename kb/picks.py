"""The committed pick lists: which generated maps the release ROM carries, as recipes rather than map bytes.

  picks/NAME.json   {"continent": NAME, "selection": how the maps were picked,
                     "maps": [{"seed": S, "attempt": A, "sha1": H}, ...]}      (list order = map index 1, 2, ...)

A generated map keeps the original's sites, so its bytes are partly ROM-derived and are never committed. The build
regenerates each map from the user's ROM: attempt A of seed S (kb.gencommon.generate_attempt, the RNG stream the
generator accepted for that seed) must give bytes whose SHA-1 is H. Regenerated maps are cached in the pool folder
(build/pool/NAME/all/sS.bin, git-ignored), the same files tools/pool.py writes, so a pool run and a release build share them.
`export_pick(name)` writes picks/NAME.json from a pool's pick.json and meta.json (tools/pool.py export NAME).
"""

import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import offsets

ROOT = Path(__file__).resolve().parent.parent
PICKS_DIR = ROOT / "picks"
NAMES = [n.lower() for n in offsets.CONTINENTS]


def sha1(data):
  return hashlib.sha1(data).hexdigest()


def pick_file(name, picks_dir=PICKS_DIR):
  return Path(picks_dir) / f"{name}.json"


def load(name, picks_dir=PICKS_DIR):
  """The pick list of continent `name`; SystemExit if it is missing or malformed."""
  f = pick_file(name, picks_dir)
  if not f.is_file():
    raise SystemExit(f"missing {f} (tools/pool.py export {name} writes it from a pool)")
  pick = json.loads(f.read_text())
  maps = pick.get("maps") or []
  seeds = [m.get("seed") for m in maps]
  ok = pick.get("continent") == name and maps and len(set(seeds)) == len(seeds) and all(
    isinstance(m.get("seed"), int) and isinstance(m.get("attempt"), int) and len(m.get("sha1", "")) == 40 for m in maps)
  if not ok:
    raise SystemExit(f"{f}: continent, seeds, attempts or sha1s malformed")
  return pick


def _regenerate(name, seed, attempt, rom_path):
  """Worker: the map of (name, seed, attempt) generated from the ROM at rom_path."""
  from .gencommon import generate_attempt, load_themes
  from .rom import Rom
  load_themes()
  return bytes(generate_attempt(name, bytes(Rom.load(rom_path).data), seed, attempt))


def maps(picks, pool_dir, rom_path, jobs=None, log=print):
  """{name: [map bytes in pick order]} for {name: pick}: cached pool files whose SHA-1 matches are reused, the others are
  regenerated (in parallel) and cached. SystemExit if a regenerated map does not have its recorded SHA-1."""
  out, todo = {}, []
  for name, pick in picks.items():
    out[name] = [None] * len(pick["maps"])
    for i, m in enumerate(pick["maps"]):
      f = Path(pool_dir) / name / "all" / f"s{m['seed']}.bin"
      if f.is_file() and sha1(f.read_bytes()) == m["sha1"]:
        out[name][i] = f.read_bytes()
      else:
        todo.append((name, i, m))
  if todo:
    log(f"regenerating {len(todo)} picked maps from the ROM (cached in {pool_dir})")
    with ProcessPoolExecutor(max_workers=jobs) as ex:
      futs = [(name, i, m, ex.submit(_regenerate, name, m["seed"], m["attempt"], str(rom_path))) for name, i, m in todo]
      for name, i, m, fut in futs:
        data = fut.result()
        if len(data) != offsets.MAP_SIZE or sha1(data) != m["sha1"]:
          raise SystemExit(f"{name} seed {m['seed']} attempt {m['attempt']}: regenerated map SHA-1 {sha1(data)} is not the "
                           f"recorded {m['sha1']} (generator code changed?)")
        f = Path(pool_dir) / name / "all" / f"s{m['seed']}.bin"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        out[name][i] = data
  return out


def export_pick(name, pool_dir, picks_dir=PICKS_DIR):
  """Write picks/NAME.json from build/pool/NAME/{pick,meta}.json and the pool maps; returns the path."""
  base = Path(pool_dir) / name
  pick = json.loads((base / "pick.json").read_text())
  meta = json.loads((base / "meta.json").read_text())["seeds"]
  rows = []
  for s in pick["seeds"]:
    rec = meta[str(s)]
    data = (base / "all" / f"s{s}.bin").read_bytes()
    rows.append({"seed": s, "attempt": rec["attempts"] - 1, "sha1": sha1(data)})   # meta counts attempts used (index + 1)
  out = pick_file(name, picks_dir)
  out.parent.mkdir(parents=True, exist_ok=True)
  lines = ",\n".join("  " + json.dumps(r) for r in rows)
  out.write_text(f'{{\n "continent": {json.dumps(name)},\n "selection": {json.dumps(pick.get("filters", ""))},\n "maps": [\n{lines}\n ]\n}}\n')
  return out
