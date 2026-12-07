-- Golden-equivalence helper (load via KB_EXTRA with tests/mame/harness.lua). Env:
--   KB_HV   hex word returned for VDP H/V counter reads ($C00008-$C00009) made from inside Random (0x13B0C-0x13BBC);
--           unset = no pinning. Pinning makes Random (and the world seed from CreateCode) independent of timing.
--   KB_PIN_WANDER  if set: also pin H/V reads made by monster movement (0x15000-0x15FFF)
--   KB_PIN_FRAME  hex word: also pin reads of the frame counter (u32 at $FFE4EA-$FFE4ED, both words) made inside
--           Random to this value. Random reads it as a long (andl, lsrl #16), so both words matter.
-- Also taps writes to $FF5624 (the map-slot byte): the game must never write it. Prints
--   GOLDEN-HV n=COUNT        at exit: how many H/V reads were pinned
--   GOLDEN-SLOT-WRITE pc=.. data=..   for each write
local cpu = manager.machine.devices[":maincpu"]
local mem = cpu.spaces["program"]
local curpc = cpu.state["CURPC"]
local RANDOM_LO, RANDOM_HI = 0x13B0C, 0x13BBC
local hv = tonumber(os.getenv("KB_HV") or "", 16)
local fc = tonumber(os.getenv("KB_PIN_FRAME") or "", 16)
local pinned, writes = 0, 0

-- Monster movement (Wanderi and its helpers) polls the VDP V counter as a time budget (cmpil #$8C00 at 0x151B4, 0x15294,
-- 0x15322, 0x15EC2): a timing input, pinned when KB_PIN_WANDER is set.
local WANDER_LO, WANDER_HI = 0x15000, 0x15FFF
local pin_wander = os.getenv("KB_PIN_WANDER") ~= nil

local function in_random() local pc = curpc.value; return pc >= RANDOM_LO and pc <= RANDOM_HI end
local function in_hv_reader()
  local pc = curpc.value
  return (pc >= RANDOM_LO and pc <= RANDOM_HI) or (pin_wander and pc >= WANDER_LO and pc <= WANDER_HI)
end

if hv then
  golden_hv_tap = mem:install_read_tap(0xC00008, 0xC00009, "golden_hv", function(offset, data, mask)
    if in_hv_reader() then pinned = pinned + 1; return hv end
    return data
  end)
end
if fc then
  golden_fc_tap = mem:install_read_tap(0xFFE4EA, 0xFFE4ED, "golden_fc", function(offset, data, mask)
    if in_random() then return fc end
    return data
  end)
end
golden_slot_tap = mem:install_write_tap(0xFF5624, 0xFF5625, "golden_slot", function(offset, data, mask)
  if mask & 0xFF00 == 0 then return end   -- only the high byte (even address $FF5624) is the slot byte
  if curpc.value < 0x400 then return end   -- boot code clears all RAM (clear loop at 0x25C): not the game writing it
  writes = writes + 1
  print(string.format("GOLDEN-SLOT-WRITE pc=%06X data=%04X frame=%d", curpc.value, data, _G.KB_FRAME))
end)
golden_stop = emu.add_machine_stop_notifier(function()
  print(string.format("GOLDEN-HV n=%d slot_writes=%d", pinned, writes))
end)
