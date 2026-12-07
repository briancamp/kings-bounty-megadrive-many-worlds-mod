# P2 tour bot and boot smoke test (track C)

## tools/tour.py
- `--continent C` (default 0 = unchanged: King's start (11,5), King's castle included; the step file for continent 0 is byte-identical
  to the P1 one). Other continents: the hero is teleported (`teleport X Y C`) to a start tile chosen by `start_tile`: the quiet,
  foot-walkable land tile 4-adjacent to the water tile nearest (sailing steps) to the continent's arrival tile
  (`CONTINENT_ENTRY_X/Y`), ties lowest y then x; fallback: the first Town Gate landing. Saharia: (9,4) (arrival (9,1), water (9,3)).
- Targets = town squares (0x0A) and castle gates (0x05) in the checker's foot flood (`Checker.foot`, 4-connected) from that start, with
  a route over quiet tiles. Others are listed `SKIPPED (boat)` (outside the flood) or `SKIPPED (events)` (inside, no quiet route);
  both are in result.json `skipped` and the summary. Continentia: 5 targets, 18 skipped (boat). Saharia: 6 targets, 0 skipped.
- Desert (0x2E-0x3A) is slower to walk (about 47 frames per tile measured on Saharia): walk timeouts use 90 frames per desert tile.
  Segments are now `(dir, x, y, length, frames)`.
- The result checks the hero's continent too. `result.json` records `rom`, `rom_sha1`, `continent`, `start`, `skipped`.
- `--rom PATH --plan-from SRC`: run an existing ROM as is (never rewritten); SRC = `orig`, a folder, a ROM, or `ROM@1` (pool slot 1).
  `build/gen-slot1.md` with the generated maps: `tools/tour.py --rom build/gen-slot1.md --plan-from build/gen/saharia --continent 3 --name p2tour-gen`
  (plan from the generated folder; the other three continents come from the original ROM, so use `--plan-from build/gen-slot1.md@1`
  if the folder lacks them).
- Rerun: `tools/tour.py --maps orig --continent 3 --name p2tour-sah --repeat 2` (about 30 s).

## tools/boot_smoke.py
`tools/boot_smoke.py ROM [--expect-slot1 DIR]` (ClownMDEmu, about 2 s). The emulator harness has no wait-for-RAM step: the step file
polls every 60 frames (25 times). `$FFE4EA` (VBlank counter in engine.md) stays 0 in the overworld in both emulators, so the
hang check uses the u16 at `$FFE4EC` (advances one per frame while the main loop runs; found by diffing RAM dumps, not yet in engine.md).
`--expect-slot1 DIR`: map RAM at `$FF9C52` vs the four maps of DIR with bit 7 cleared, ignoring the 3 barrier bytes and the chest spots.
