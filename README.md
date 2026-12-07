# King's Bounty: Many Worlds Mod

An unofficial mod for the Sega Genesis / Mega Drive game *King's Bounty: The Conqueror's Quest* (USA, 1991).
Every new game is played on a different world: each of the four continents is picked from a pool of
generated maps, while the castles, towns and the story stay where you know them.

<p align="center"><img src="docs/images/title.png" width="640" alt="Title screen with the Many Worlds Mod subtitle"></p>

The mod ships as a patch for your own copy of the game. No ROM and no game data are included in this repository.

## What's different from the original

- **A new world every game.** Each continent (Continentia, Forestria, Archipelia, Saharia) is picked from 20
  generated maps, so there are 20<sup>4</sup> (160,000) different worlds. Castles, towns, boat docks, the King's
  valley and every story element stay at their original places; the terrain between them is new.
- **Maps designed to feel natural.** The generators build thick mountain, forest and water walls, tuck every
  castle, town and site into a pocket behind them, and join the pockets with narrow passes and valleys. An automated
  checker enforces rules measured on the original maps, for example:
  - every town's boat dock is on the open sea that reaches the map edge, so a rented boat can always leave;
  - monster and treasure spots are spaced like the originals, with no crowds in one field;
  - no open field larger than the original's largest;
  - no square mountain or forest corners (tile combinations the game's art has no picture for).
- **Random Map or Classic Map.** The hero screen has a second line: **Random Map** (default) or **Classic Map**
  (the four original maps). Switch with Up/Down; Left/Right still changes the hero.
- **World codes instead of passwords.** The in-game menu shows a 10-character **World code**. Typing it at
  *Enter a World Code* on the start menu restarts the same world (map picks and random seed) from day one.
- **Cheat code: five Dragons.** On the *Enter a World Code* screen type **`ARECH`** (the first letters of the dragon
  lord Arech Dragonbreath; leave the remaining slots empty) and press Start. You start a random world as Sir Crimsaun
  the Knight on Easy with an army of **five Dragons** and enough leadership to control them. Press **B** on the map
  to fly. Handy for exploring a new world quickly.
- **New intro screens.** "Many Worlds Mod" in the logo's gold lettering on the title screen, and the mod's name in
  the hero box before you press Start.

Everything else (troops, spells, villains, artifacts, battles, the economy) is the original game.

## Screenshots

| Title | Before Start | Random or Classic |
|---|---|---|
| ![Title](docs/images/title.png) | ![Heroes picture with the mod's name](docs/images/heroes.png) | ![Hero screen with Random Map](docs/images/start-choice.png) |

**The same continent, three worlds.** The original map next to two of the generated ones; castles and towns are
in the same places, the land around them is new.

![Continentia: original and two generated maps](docs/images/worlds-continentia.png)
![Forestria: original and two generated maps](docs/images/worlds-forestria.png)
![Archipelia: original and two generated maps](docs/images/worlds-archipelia.png)
![Saharia: original and two generated maps](docs/images/worlds-saharia.png)

**In the game.** The same castle at the same moment of an automated run, on three different worlds:

![The same castle on three worlds](docs/images/ingame-castle.png)

**The dragon code:**

![ARECH typed on the world code screen, and the hero flying with five Dragons](docs/images/cheat-arech.png)

## Playing it

1. You need your own copy of *King's Bounty - The Conqueror's Quest (USA)* as a raw binary ROM (`.md` / `.bin`,
   not interleaved `.smd`), 524,288 bytes, SHA-1 `32f90806f44a0bd1d65d84ceeb644681b9cee967`.
2. Download the patch from the [Releases](https://github.com/briancamp/kings-bounty-megadrive-many-worlds-mod/releases)
   page. Use the **BPS** patch if your patcher supports it (it checks the source and result), IPS otherwise.
3. Apply it with [Floating IPS (Flips)](https://github.com/Alcaro/Flips) or the web-based
   [ROM Patcher JS](https://www.marcrobledo.com/RomPatcher.js/), and compare the result with `SHA1SUMS`.
4. The patched ROM is 4 MB. Play it in an emulator that maps the full 4 MB cartridge space; it has been tested in
   MAME and ClownMDEmu. Real hardware and flash carts are untested.

A world code is not a save: it restarts the same world from day one. Use your emulator's save states to keep a
game in progress.

## Building from source

Requirements: Python 3 (standard library only), GNU binutils for m68k-elf (for example
`brew install m68k-elf-binutils`), and your own ROM as above.

```bash
python3 tools/release.py --rom "path/to/King's Bounty - The Conqueror's Quest (USA).md"
```

The ROM can also be given as `$KB_ROM` or placed in `roms/` (git-ignored). The build regenerates the 80 picked maps
from the committed pick lists (`picks/`), assembles the 68000 patches (`asm/`), writes the ROM and both patches to
`build/release/`, and self-tests them. The original ROM is only ever read.

Tests: `python3 tests/py/run.py` runs the unit tests (about 30 minutes). The release gates in `tools/gate.sh`
(P0.6 to P5) also run the game in [MAME](https://www.mamedev.org/) headless; see [docs/qa-strategy.md](docs/qa-strategy.md).

## How it works

- **Map pools.** Per-continent generators (`kb/gen*.py`, shared art core `kb/genart.py`) build candidate maps around
  the fixed sites. The checker (`kb/mapcheck.py`, rules in `rules.json`) rejects any map that breaks a rule measured on
  the originals: reachability of every site on foot or by boat, boat docks on the open sea, wall and pocket shapes,
  monster spacing, open-field size and tile art. Maps that pass are driven by a tour bot and a full completion run in
  the emulator; the 20 per continent were then picked by eye from rendered contact sheets.
- **ROM layout.** The patched ROM is 4 MB. The pools sit in the expansion space; a small 68000 routine
  (`asm/select4.s`) picks one map per continent at a new game and redirects the game's map reads to it. The world code
  (`asm/worldcode.s`) replaces the password system and encodes the four map numbers plus a random seed.
- **Intro screens.** `kb/intro.py` and `asm/intro.s` add the subtitle tiles (our own pixel art in `assets/`) to the
  game's title picture at run time and draw the mod's name with the game's own box and font routines.
- Technical reference: [docs/engine.md](docs/engine.md). Changes and test evidence per release:
  [CHANGELOG.md](CHANGELOG.md).

## Testing

All testing is automated. For the current release:

- a full completion run (all 17 villains captured, all 8 artifacts found, the sceptre dug up) on **every one of the
  80 picked maps**, plus completion runs on random worlds started by new game and by world code;
- endurance runs of 40 in-game weeks on several worlds with wandering monsters active, checking that no monster
  ever enters the King's valley and that the game never crashes or hangs;
- pixel-exact checks of the intro screens, round trips of world codes, the dragon code and Classic Map;
- the original game's behaviour preserved where the mod doesn't change it (RAM equivalence against the unpatched
  game on scripted runs).

## How this was made

This project was largely driven by Claude (Anthropic's Claude Code, with Claude Opus models): the reverse
engineering of the 68000 code, the patches, the map generators and checker, the test harnesses and emulator bots,
and the documentation were written by Claude agents working from the project owner's direction and design
decisions. The agent roles used are in [.claude/agents/](.claude/agents/). Commits carry a `Co-Authored-By: Claude`
trailer.

## Legal

*King's Bounty* is a trademark of its respective owners. This is an unofficial fan project, not affiliated with or
endorsed by them. No ROM or original game data is included or distributed; you need your own legally obtained copy.
The screenshots in `docs/images/` show the game running with the mod, for illustration.

The code and the mod's own assets are released under the [MIT License](LICENSE). See also [NOTICE](NOTICE).
