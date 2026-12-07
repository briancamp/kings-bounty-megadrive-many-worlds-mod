# P3 pool pipeline and generic signs

## tools/pool.py (library kb/pool.py)
Per continent NAME (`saharia|forestria|archipelia|continentia`); pools in `build/pool/NAME/` (`KB_POOL_DIR` moves the root, tests use a temp
folder). Seeds: `1:100` is inclusive, lists `1,5,10:12` work. Every subcommand prints at most ~20 lines.

| Command | What it does |
|---|---|
| `tools/pool.py gen NAME --seeds A:B [-j 12] [--resume]` | `tools/gen_continent.py --continent NAME --seed N --out build/gen/NAME-sN` in a process pool, then the checker on the 4-map set (all rules, R10 strict on the new continent, the other three maps equal the originals). Passing seeds: `all/sN.bin` (written from the checked bytes, failing seeds are removed) and `meta.json` (`passed`, `codes`, `attempts` = attempts used, `digest`, `seconds`). Rerunning a seed with the same digest keeps its tour record. |
| `tools/pool.py tour NAME [--seeds ..] [-j 12] [--force] [--retry-failed] [--timeout 600]` | `tools/tour.py --maps build/gen/NAME-sN --continent K --name pool-NAME-sN --repeat 1` for every passing seed; at most `-j` MAME runs; each in its own process group, killed on timeout. `meta.json` `tour`: `ok`, `targets`, `passed`, `skipped_boat`, `skipped_events`, `digest`, `failures`, `seconds`. Resumable: a seed already toured on the same digest is skipped. A pass deletes the ROM (512 KB), snapshots and RAM dump and keeps `build/tour/pool-NAME-sN/result.json`, steps and log; a failure keeps everything. |
| `tools/pool.py complete NAME [--seeds ..] [-j 8] [--force] [--retry-errors] [--no-require-tour] [--stage full] [--timeout 900]` | The completion run as the third filter. For every seed that passed the checker and the tour (current digest; `--no-require-tour` drops the tour condition): builds a 4 MB slot-1 ROM (`KB_GEN_DIR=build/gen/NAME-sN python3 build.py --size 4M gen-slot1 --out build/pool-rom/NAME-sN.md`; the gen folder's digest must equal the recorded one), in batches of 16 runs `tools/completion/batch.py ROM... --jobs N --stage full --tsv build/pool/NAME/completion-STAMP-bK.tsv` (all villains, artifacts, sceptre dug in the real game, about 85 s per map alone), records `completion: {ok, result PASS/FAIL/ERROR, reason, digest, frames, seconds, dir[, retried]}` in `meta.json` and deletes the batch's ROMs. FAIL = the game ran and a completion check failed (a possible map defect: read `reason` and the run dir `dir`); ERROR = harness/emulator trouble (timeout, crash, build failure): retried once automatically (`retried`), listed apart, never a map verdict; recorded ERRORs are skipped on reruns unless `--retry-errors`. Resumable: a seed with a record on the same digest is skipped (`--force` redoes). Ctrl-C/SIGTERM stops batch.py (it kills its MAME runs); finished results stay. Exit 0 = all pass. |
| `tools/pool.py select NAME [--n 100] [--no-completion]` | Farthest-point pick among seeds that passed checker AND tour AND completion (all on the current digest; `--no-completion` ignores the third) -> `pick.json` (seeds in pick order, the distance at which each was picked, `filters`). Library helpers: `kb.pool.toured_ok`, `kb.pool.completed_ok(meta)` (checker + completion), `kb.pool.selectable(meta, completion=True)`. |
| `tools/pool.py report [NAME ...] [--out docs/p3-report.md]` | Markdown statistics and diversity report (aggregates only). |
| `tools/pool.py export NAME` | Writes the committed pick list `picks/NAME.json` from `pick.json`: per picked map its seed, the generator attempt that was accepted (`meta.json` `attempts` - 1) and the map's SHA-1. `tools/release.py` regenerates each map from the user's ROM with `kb.gencommon.generate_attempt` (that attempt only, no search) and checks the SHA-1 (`kb/picks.py`), so no map bytes are committed. |

### Features and selection (kb/pool.py)
Terrain classes from the normalized tile: water, grass, desert, mountains, woods. Fixed site tiles (every other tile value, every raw
bit-7 marker) are masked; on Continentia the King's valley with its walls (flood + 8-neighbourhood) is masked as well, so shared content
never counts as similarity. Vector, each group z-scored per column and scaled to equal weight (`GROUP_WEIGHTS`): `mix` (5 class
fractions), `grid` (8x8 coarse class-fraction grid = 320), `comp` (per class: component count and largest share; land and water bodies),
`coast` (water/land edge length), `paths` (mean foot steps to towns, to castle gates, longest, targets not reachable on foot). Foot
paths = breadth-first on the checker's foot model from the tour's start tile (Continentia (11,5), else next to the sailable water nearest
the arrival tile: the same rule as `tools/tour.py start_tile`). Selection: start from the map farthest from the centroid, then always the
one farthest from the picked set; ties go to the lowest seed; independent of input order.

### Report
Per continent: generation pass rate and failures by code, attempts and seconds per seed, tour pass rate and seconds, skipped targets, completion pass rate / seconds / ERROR count / failure reasons;
then picks against the original (terrain share, coast length, foot path lengths, targets needing a boat, required tiles outside the strict
model = flying need (the originals have a known vault; generated maps must show 0), bridge tiles, marker counts equal, valley bytes for
Continentia) and similarity (fraction of equal terrain-class cells with sites masked): mean / median / max over pick pairs, the five
most similar pairs, and each pick against the original.

Tests: `python3 -m unittest tests/py/test_pool.py` (about 20 s, includes two real tours; class `Completion` = fake batches for record parsing, resume, ERROR retry accounting and the select filter; `Pipeline` also runs a real completion batch of 2 seeds).

## Generic signs (kb/signs.py, patch `generic-signs`)
The sign table (docs/engine.md "Sign texts") is overwritten at every used index with neutral text (12 pairs of lines, at most 28 ASCII
characters from the set the original texts use; no directions, names or distances; pair chosen by `(index * 7 + 5) % 12`, so neighbours
differ). Used indexes come from the sign counts of the original maps (22 / 21 / 15 / 13): Continentia 0-21, Forestria 22-42, Archipelia
44-58, Saharia 66-78. Index 43, 59 ("testing version" easter egg) and 60-65 are never asked for (counts); 79 on is other game text. The
patch asserts that the entries are still the original's (against `rom.original`) and that they lie inside the table.
`python3 build.py generic-signs` (not part of the default build). Helper `kb.signs.sign_text(rom_bytes, continent, index)`.
Sign code `Sign` 0xA520 (disassembled): index = `continent * 0x16` + counter of signs passed, as in engine.md.

MAME check (`tests/py/test_signs.py`, ~8 s): the hero steps onto Saharia's first sign (6,5) of the original maps; the window shows
"Saharia is a volcano / surrounded by a desert." on the unpatched ROM and "Adventure awaits the brave." on the patched one; the
screenshots differ and the patched one is identical in two runs. The text is not copied to work RAM (the RAM dumps are identical), so the
screenshot is the evidence.

## First full Saharia run (seeds 1-200, `-j 12`)
`gen`: 200/200 pass the checker (8 s wall). `tour`: 183/200 pass (about 4.5 min wall at `-j 12`, 15 s per tour); the 17 failures are
deterministic (`--retry-failed` at `-j 6` fails the same seeds) and all are `WALK-TIMEOUT`, e.g. seed 14 turning right at (28,34), and
seeds 97/106 on the one-step walk (7,2) -> town (7,3) even though seed 1 has the same tiles there and passes: so some failures look like
bot state after the previous target, not map defects (tools/tour.py's job to analyse). `select` only uses seeds whose tour passed.
Do not run two `tools/pool.py` commands on one continent at once (an exclusive lock refuses the second).
