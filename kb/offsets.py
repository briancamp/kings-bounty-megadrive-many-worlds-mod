"""Known locations in King's Bounty (USA). Each entry was confirmed against the ROM."""

CLASSES = ["Knight", "Paladin", "Sorceress", "Barbarian"]

# Per-class tables: 4 entries, in CLASSES order.
CLASS_LEADERSHIP = 0x2A57C     # u8 x4: 100, 80, 60, 100
CLASS_MAX_SPELLS = 0x2A580     # u8 x4: 2, 3, 5, 2
CLASS_SPELL_POWER = 0x2A584    # u8 x4: 1, 1, 2, 0
CLASS_START_GOLD = 0x2A588     # u16 x4: 7500, 10000, 10000, 7500
CLASS_COMMISSION = 0x2A590     # u16 x4: 1000, 1000, 3000, 2000

# Days allowed per difficulty: Easy, Normal, Hard, Impossible.
DIFFICULTY_DAYS = 0x2A5B0      # u16 x4: 900, 600, 400, 200

# World maps: 4 continents of 64x64 tiles, one byte per tile, row-major, row 0 at the
# bottom (the in-game map shows Y=0 at the bottom). Stored raw, not compressed.
# Tiles with bit 7 set mark object spots; a new game clears or replaces them in the RAM copy.
CONTINENTS = ["Continentia", "Forestria", "Archipelia", "Saharia"]
MAP_ROM = 0x1AA8E              # continent k at MAP_ROM + k * MAP_SIZE
MAP_W = MAP_H = 64
MAP_SIZE = MAP_W * MAP_H
MAP_RAM = 0xFF9C52             # the game's unpacked copy of all four continents
TILE_WATER = 0x20
TILE_GRASS = 0x00

# Coordinate tables, same shape as DOS KB.EXE: all X bytes, then all Y bytes.
# Index = castle order (A=Azram ... Z=Zyzzarzaz); town k belongs to castle k.
TOWN_X, TOWN_Y = 0x2A4F8, 0x2A512             # 26 each: town square
BOAT_X, BOAT_Y = 0x2A548, 0x2A562             # 26 each: where a rented boat appears
CASTLE_X, CASTLE_Y = 0x2A8EC, 0x2A907         # 27 each: castle gate tile; entry 26 = King Maximus (11,7)
CASTLE_CONTINENT = (0x2A6FE, 0x2AA28, 0x2AA76)  # 26 each, three identical copies (as in DOS)
TOWNGATE_X, TOWNGATE_Y = 0x2AA42, 0x2AA5C     # 26 each: where the Town Gate spell lands
TOWN_LETTER_TO_CASTLE = 0x2AA90               # 26: town in alphabetical order -> castle index
CONTINENT_ENTRY_X = 0x2A9AB                   # 4: 11, 1, 14, 9 (Sailnext 0xDFE4; measured in tour-sail)
CONTINENT_ENTRY_Y = 0x2A9AF                   # 4: 1, 37, 63, 1 (measured in tour-sail)
CONTINENT_ENTRY_DIR = 0x2A9B3                 # 4: sail direction bits 1 (N), 8 (E), 2 (S), 1 (N)
SIGN_TEXT = 0x20EED                           # 2 lines x 29 bytes per sign; index = continent * 22 + scan order
SIGN_LINE_LEN = 29
SIGNS_PER_CONTINENT = 22
FREE_ROM = (0x7FA7C, 0x7FFFF)                 # 0xFF fill after the integrity routine (static); plus all padding above 512 KB

# Code locations (68000 addresses). The game is C with an A5 world: A5 = $312, so d16(a5) with d16 < 0 is
# RAM $FF0000 | ((0x312 + d16) & 0xFFFF) and d16 >= 0 is ROM 0x312 + d16 (a jump table of jmp abs.l).
A5 = 0x312
CODE_MAP_COPY_PUSH = 0x275A                   # move.l #$1AA8E,(a7): the only reference to the map ROM's address
CODE_MAP_MEMCPY = 0x18F46                     # memcpy byte loop that reads the map ROM at new game
SELECTOR_HOOK = CODE_MAP_COPY_PUSH            # P0.6: the 6-byte `move.l #$1AA8E,(a7)`, replaced by `jsr SELECTOR_ORG.l`
SELECTOR_ORG = 0x7FA80                        # P0.6: the selector routine, in the free ROM hole
MAP_POOL_SLOT1 = 0x80000                      # P0.6: pool slot 1 (4 maps, 16 KB), first bytes of the 4 MB padding
# P4a: per-continent map pool (asm/select4.s, kb/p4a.py). Replaces the P0.6 slot-1 layout in P4a builds.
SELECT4_ORG = 0x7FA80                         # P4a: select4 routine (same hole and hook as P0.6)
POOL_HEADER = 0x80000                         # P4a: 'KBP4', u8 count[4] (index 0 included), u32 base[4] (ROM addr of index 1)
POOL_MAPS = 0x81000                           # P4a: first pool map; map i >= 1 of continent k at base[k] + (i - 1) * MAP_SIZE
CODE_CLEAR_BIT7 = 0x2778                      # andi.b #$7f over the RAM map
CODE_BARRIER_WRITES = (0x3F36, 0x3F3C, 0x3F42)  # Play: 0x11 to Continentia (7,8), (17,7), (17,6) at absolute RAM
CODE_START_POS = 0x2814                       # SetupGame: hero at Continentia (11,5)

# Handlers used by the completion runner (tools/completion/); entry points confirmed by MAME breakpoints.
CODE_TOWN = 0xAE1E                            # town menu; Get New Contract 0xB276-0xB2E2, Rent boat 0xB2EA
CODE_CASTLE_DOOR = 0xC318                     # castle gate (Lay siege / Venture on)
CODE_ARTIFACT = 0xD8FE                        # artifact pickup (sets RAM_ARTIFACTS[i])
CODE_BATTLE = 0xE1A4
CODE_COMBAT = 0xF660                          # calls Stillgame before every unit turn (0xF77A, 0xF7EA); returns Stillgame - 1
CODE_STILLGAME = 0x118B8                      # 1 = lost, 0 = continue, 2 = won
CODE_FORCE_WIN_BP = 0xF77A                    # completion runner: breakpoint here writes 0xFF to the enemy unit types
CODE_SAILNEXT = 0xDFE4                        # sail menu; 0xE028-0xE030 skips continents whose RAM_CONTINENT_MAPS[k] == 0
CODE_CHEST = 0xA678                           # 0xA6C4-0xA70E: hero on (RAM_MAP_CHEST_X[c], _Y[c]) sets RAM_CONTINENT_MAPS[c + 1]
CODE_SIGN = 0xA520
CODE_SEARCH = 0x75EE                          # Search (menu item 7)
CODE_SEARCH_WON = 0x775E                      # jsr EndGame after the sceptre continent/x/y compares (0x7720-0x7750)
CODE_SEARCH_LOST = 0x7718                     # jsr EndGame when the days ran out
CODE_ENDGAME = 0x8BA8
CODE_NEW_GAME_MAP0 = 0x1A8A                   # sets RAM_CONTINENT_MAPS[0] at a new game

# RAM (68000 addresses) confirmed in MAME.
RAM_GOLD = 0xFFFF50            # u32
RAM_DAYS_LEFT = 0xFFFF3C       # u16 (600 on Normal at start)
RAM_WORLD_SEED = 0xFFFF3E      # u16, set by CreateCode / GetCode; seeds Prandom
RAM_PRANDOM_STATE = 0xFFFF40   # 3 x u16, deterministic generator (Prandom 0x13A78)
RAM_RANDOM_STATE = 0xFFFF46    # 3 x u16, mixed with the VDP H/V counter (Random 0x13B0C)
RAM_FRAME_COUNTER = 0xFFE4EA   # u32, incremented by the VBlank handler (addq.l at 0x2A088)
RAM_OVERWORLD = 0xFFE472       # u8: 1 while the overworld is shown
RAM_CONTINENT = 0xFFE7FA       # u8: 0..3, CONTINENTS order
RAM_HERO_X = 0xFFE800          # u8 committed position; candidate at 0xFFE7FC/0xFFE7FE, previous at 0xFFE80C/0xFFE80E
RAM_HERO_Y = 0xFFE802
RAM_TRAVEL_MODE = 0xFFE5B6     # u8: 0 foot, 1 boat, 2 flying
RAM_BOAT_X = 0xFFE818          # boat x, y, continent (-1 = no boat)
RAM_BOAT_Y = 0xFFE81A
RAM_BOAT_CONTINENT = 0xFFE81C
RAM_CONTINENT_MAPS = 0xFFE7CE  # u8 x4: continent maps owned
RAM_MONSTER_X = 0xFFF14E       # u8 [continent * 40 + slot]; 0x7F = empty; slots 35-39 are friendly armies
RAM_MONSTER_Y = 0xFFF1EE
RAM_ORB_X = 0xFFF136           # u8 x4 per continent: orb spot (a chest tile), set by SetupGame 0x2DEC
RAM_ORB_Y = 0xFFF13A
RAM_CLASS = 0xFFE7AC           # u8: start-menu entry 0-3 (CLASSES order); 4 = password / world code (-$1b66(a5); was
                               #   listed as 0xFFE49A, the raw displacement word, until P4b)
RAM_DIFFICULTY = 0xFFE7F2      # u8: 0-3 (-$1b20(a5), CreateCode 0x1B10)
RAM_DEMO = 0xFFE56E            # u8: attract/demo mode flag (0 in a real game)
RAM_CASTLE_VISITED = 0xFFE872  # u8 x26: needed by Castle Gate
RAM_TOWN_VISITED = 0xFFE88C    # u8 x26: needed by Town Gate
RAM_VILLAINS_CAUGHT = 0xFFE7B4  # u8 x17: villain captured (index = villain 0-16)
RAM_ARTIFACTS = 0xFFE7C6       # u8 x8: artifact found
RAM_SIEGE_WEAPONS = 0xFFE7E6   # u8: nonzero once siege weapons are bought
RAM_CONTRACT = 0xFFE7E8        # u8: contracted villain, 0xFF (> 16) = none
RAM_CASTLE_OCCUPANT = 0xFFE858  # u8 x27: low 5 bits villain, 0x7F empty, 0xFF taken by the hero; bit 0x40 = location known
RAM_SCEPTRE = (0xFFE8A6, 0xFFE8A8, 0xFFE8AA)  # u8 each (even addresses): continent, x, y
RAM_MAP_CHEST_X = 0xFFF12E     # u8 x4 per continent: chest that grants the next continent's map (CODE_CHEST)
RAM_MAP_CHEST_Y = 0xFFF132
RAM_OVERWORLD_MENU = 0xFFE51A  # u16: overworld (A) menu cursor, remembered between openings, = 9 + item index
RAM_BATTLE_TYPE = 0xFFE630     # u8 x10: slots 0-4 player, 5-9 enemy; 0xFF = empty or dead
RAM_BATTLE_COUNT = 0xFFE644    # u16 x10
RAM_BATTLE_SIDE = 0xFFE66C     # u8 x10: 0 player, 2 enemy
RAM_MAP_IDX = 0xFF5624         # P4a: u8 x4, chosen pool index per continent (0 = original map)
RAM_MAP_FORCE = 0xFF5628       # P4a: u8; 0xA5 at new game = use the indexes already in RAM_MAP_IDX (test override)
RAM_MAP_SLOT = 0xFF5624        # P0.6: u8 map pool slot chosen for the next new game (first byte of RAM_FREE)
RAM_FREE = (0xFF5624, 0xFF8311)  # never used in 9 MAME runs, no static reference, below A5's reach (engine survey, docs/engine.md "Free ROM and RAM")


# Wandering-army troops (docs/troop-odds.md; static analysis + MAME tally)
CODE_SETUP_GAME = 0x2738       # SetupGame: scans each continent's map for army spots (0x91), row 0 first
CODE_RND_TYPE2 = 0x16AEC       # RndType2(c): troop type, column Random(11)>>2, tier from Random(100) vs per-continent thresholds
CODE_RND_MON = 0x16C20         # RndMon(c, t): troop count base + Random(base/8) + Random(2)
CODE_RANDOM = 0x13B0C          # Random(n): VDP H/V counter mixed with the frame counter
RAM_ARMY_TYPES = 0xFFF50E      # troop types of the army slots (docs/troop-odds.md)
RAM_ARMY_COUNTS = 0xFFF7CA     # troop counts of the army slots
