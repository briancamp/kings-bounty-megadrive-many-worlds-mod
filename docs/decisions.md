# Design decisions

These set the scope of the mod.

## Goal

Every new game uses a fresh combination of four continent maps, each guaranteed completable. Maps are generated
and checked outside the Genesis and stored in the ROM as a pool (20 per continent in the release, plus the
original). The game picks one per continent at new game. Generating maps inside the ROM is not a goal: a pool lets
every map be checked before it ships.

## Decisions

| Topic | Decision |
|---|---|
| Target | Any mainline Genesis emulator that maps a linear 4 MB ROM. Tested in MAME and ClownMDEmu. **No emulator-specific tricks.** |
| ROM size | Up to 4 MB, linear, no bank-switching mapper and no SRAM. Raw maps (4 KB each) fit without compression. |
| Saving | **The password system is replaced by a world code.** Progress is kept with emulator save states, so everything the game needs (including the chosen maps) must live in RAM. |
| Castles, towns, docks | Keep the original coordinates (the game's code has them in fixed tables). Moving them is a possible later step. |
| Map feel | Only the high-level theme is kept (Saharia is desert, Forestria is forest, Archipelia is islands, Continentia is mixed). Shapes and layout vary freely. |
| "Completable" | The day limit is ignored. The goal is to defeat every contracted villain and collect every puzzle piece. The checker does not rely on the Bridge spell or flying troops, although the game allows them. |
| Difficulty | Not changed: each continent's monster armies come from the game's own per-continent roll. |
| Monsters | Keep the original wandering-monster behaviour and armies. |
| Safe start | **The King's castle valley must stay safe.** The original walls it in with mountains, forest and sea, plugs its three openings with barrier tiles (0x80 at (7,8), (17,6), (17,7)), and puts no monster spot inside. Every Continentia map keeps this start area, barriers included, and no monster may get in. |
| Signposts | Rewrite them: generic text, never wrong directions. |
| Testing | Problems must be caught by automated checks (see [qa-strategy.md](qa-strategy.md)). |
| Distribution | Never commit ROMs or data copied from the ROM; ship as a patch file (BPS, also IPS) plus build instructions. Generated maps are committed as recipes (seed and attempt), rebuilt from the user's own ROM. |
