-- P4b harness ops: drive the title start menu, the password / world-code entry screen and the in-game menu.
-- Load with KB_EXTRA=tests/mame/p4b_ops.lua (colon-separated with other extras); the ops run inside tests/mame/harness.lua.
-- Every address and key sequence below was measured on the original ROM in MAME (tests/mame/p4b_flows.txt).
--
--   p4b_boot                     power-on to the start menu: Start (title -> art), Start (art -> menu; clears the demo flag $FFE56E, waited on).
--   p4b_title N                  start menu: move the cursor to entry N (0 Knight, 1 Paladin, 2 Sorceress, 3 Barbarian, 4 "Continue Game in
--                                Progress" = password entry; cursor $FFE7AC, Right wraps) and press Start. Prints P4B-TITLE-FAILED on timeout.
--   p4b_titlesel N               same without the final Start.
--   p4b_pwtype TEXT              entry screen: type TEXT (A-Z 0-9; '-' and ' ' ignored; < > ^ _ press the arrow cells = move the text cursor), one character per recursion, moving the grid cursor
--                                (wraps both ways) and pressing A; waits for the typed-count byte to advance.
--   p4b_menu N                   overworld: open the in-game menu and pick item N (0-10; 10 = "Get password"); safe to call repeatedly.
--   p4b_getpw                    overworld: open the in-game menu, pick the last item ("Get password"), wait until the code is on screen.
--   p4b_leave                    leave the code screen (Start) and wait for the overworld flag $FFE472 = 1.
--   p4b_text [FILE]              read the text the screen shows from the display routine's RAM buffer (no OCR); prints
--                                "P4B-TEXT kind rows" (rows of 8 separated by '/') and appends it to FILE (relative to build/mame/).
--                                kind "show" = code screen ($FF9B78), "entry" = typing ($FF9B64).
-- Buffers (stack locals): GetCode's entry buffer $FF9B64 holds the grid cell index typed (0-25 = A-Z, 26-34 = 1-9, 35 = 0, 36 = empty);
-- Showpassword's $FF9B78 holds 5-bit values 0-31, shown through the ROM table at 0x2AAE2 ("ABCDEFGH1JKLMN0PQR5T7VWXYZ823496": the code
-- has no I, O, S, U on screen). p4b_pwtype takes the characters as shown on the code screen (it types '1', not 'I').
-- The harness runs with cwd build/mame/, so relative file names land there.
local mem = manager.machine.devices[":maincpu"].spaces["program"]
_G.KB_OPS = _G.KB_OPS or {}
local OPS = _G.KB_OPS

local A = {
  menu_cursor = 0xFFE7AC,
  pw_x = 0xFF9A9F, pw_y = 0xFF9AA7, pw_count = 0xFF9A9B, pw_buf = 0xFF9B64, show_buf = 0xFF9B78, code_len = 56,
}
-- World-code ROMs (P4b patch: 10-slot entry at 0x20A0 = `moveq #10,d1`) are detected here: 10 symbols, count wraps at 10, the code screen's
-- symbols live in $FF562C and its first display row ($FF5636, ASCII) is poked to 0 before the screen opens and is non-zero once drawn.
A.entry_len = 56
if mem:read_u16(0x20A0) == 0x720A then
  A.entry_len, A.code_len, A.show_buf, A.show_ready_byte = 10, 10, 0xFF562C, 0xFF5636
end
local cfg = os.getenv("KB_P4B_CFG")   -- optional Lua file returning function(A): adjust the addresses above for the world-code screen
if cfg then dofile(cfg)(A) end
local ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890^_<>"   -- grid cells row by row, 8 per row; 36-39 = the arrow cells ^ _ < > (up, down, left, right)

local function r8(a) return mem:read_u8(a) end

local SHOW_TABLE = 0x2AAE2   -- ROM: 32 display characters; the code screen shows SHOW_TABLE[value] for each 5-bit value (8 -> '1', 14 -> '0', ...)

local function decode(addr, n, show)
  local t = {}
  for k = 0, n - 1 do
    local v = r8(addr + k)
    if show then
      t[#t + 1] = v < 32 and string.char(mem:read_u8(SHOW_TABLE + v)) or "?"
    else
      t[#t + 1] = v < 36 and ALPHABET:sub(v + 1, v + 1) or (v == 36 and "." or "?")
    end
  end
  return table.concat(t)
end

local function group(s)   -- as the code screen shows it: 8 per row
  local rows = {}
  for k = 1, #s, 8 do rows[#rows + 1] = s:sub(k, k + 7) end
  return table.concat(rows, "/")
end

local function show_ready()   -- the code screen's buffer holds a full valid code
  if A.show_ready_byte then return r8(A.show_ready_byte) ~= 0 end
  for k = 0, A.code_len - 1 do if r8(A.show_buf + k) >= 32 then return false end end
  return true
end

-- Steps that move the grid cursor along one wrapping axis of n cells, the short way round.
local function moves(from, to, n, inc, dec)
  local fwd = (to - from) % n
  local key, cnt = inc, fwd
  if fwd > n - fwd then key, cnt = dec, n - fwd end
  local out = {}
  for _ = 1, cnt do out[#out + 1] = {"press", key, "2"}; out[#out + 1] = {"wait", "8"} end
  return out
end

OPS.p4b_boot = function(s)
  return {{"wait", "1200"}, {"press", "Start"}, {"wait", "120"}, {"press", "Start"}, {"waitram8", "FFE56E", "00", "600"}, {"wait", "90"}}
end

local function titlesel(s, press_start)
  local want, tries = tonumber(s[2]), tonumber(s[3] or "12")
  local cur = r8(A.menu_cursor)
  if cur == want then
    if press_start then return {{"press", "Start"}, {"wait", "60"}} end
    return {}
  end
  if tries <= 0 then print("P4B-TITLE-FAILED want " .. want .. " at " .. cur); return {} end
  return {{"press", "Right", "2"}, {"wait", "24"}, {s[1], s[2], tostring(tries - 1)}}
end
OPS.p4b_title = function(s) return titlesel(s, true) end
OPS.p4b_titlesel = function(s) return titlesel(s, false) end

OPS.p4b_pwtype = function(s)
  local text = (s[2] or ""):upper():gsub("[%- ]", "")
  if text == "" then return {} end
  local idx = ALPHABET:find(text:sub(1, 1), 1, true)
  if not idx then print("P4B-PWTYPE-FAILED bad char " .. text:sub(1, 1)); return {} end
  idx = idx - 1
  local cx, cy = (r8(A.pw_x) - 8) // 3, r8(A.pw_y) - 17
  local steps = moves(cx, idx % 8, 8, "Right", "Left")
  for _, st in ipairs(moves(cy, idx // 8, 5, "Down", "Up")) do steps[#steps + 1] = st end
  local before = r8(A.pw_count)
  steps[#steps + 1] = {"press", "A", "2"}
  if idx >= 36 then   -- arrow cells move the text cursor (< -1, > +1, ^ -8, _ +8 slots; count byte = cursor), nothing is typed
    steps[#steps + 1] = {"wait", "12"}
  else
    steps[#steps + 1] = {"trywait8", "FF9A9B", string.format("%02X", (before + 1) % A.entry_len), "30"}
    steps[#steps + 1] = {"wait", "6"}
  end
  if #text > 1 then steps[#steps + 1] = {"p4b_pwtype", text:sub(2)} end
  return steps
end

-- Overworld (A) menu: 11 items (0 army ... 9 game controls, 10 "Get password"; a blank row sits between 9 and 10). The game remembers the
-- last pick in $FFE51A = 9 + screen row, so item 10 reads 20 (harness `menu` assumes 9 + index and mis-reads this); open with A, Down to
-- the item (the cursor wraps 10 -> 0), A.
local function ow_item(v)
  local row = v - 9
  return row >= 11 and row - 1 or row
end

OPS.p4b_menu = function(s)
  local n = (tonumber(s[2]) - ow_item(mem:read_u16(0xFFE51A))) % 11
  local steps = {{"press", "A", "2"}, {"wait", "30"}}
  for _ = 1, n do steps[#steps + 1] = {"press", "Down", "2"}; steps[#steps + 1] = {"wait", "12"} end
  steps[#steps + 1] = {"press", "A", "2"}
  steps[#steps + 1] = {"wait", "20"}
  return steps
end

OPS.p4b_getpw = function(s)
  local pre = A.show_ready_byte and {{"poke8", string.format("%X", A.show_ready_byte), "00"}} or {}
  pre[#pre + 1] = {"p4b_menu", "10"}
  pre[#pre + 1] = {"p4b_waitshow", "300"}
  return pre
end
OPS.p4b_waitshow = function(s)
  local left = tonumber(s[2])
  if show_ready() then return {{"wait", "10"}} end
  if left <= 0 then print("P4B-GETPW-FAILED no code in $FF9B78"); return {} end
  return {{"wait", "5"}, {"p4b_waitshow", tostring(left - 5)}}
end

OPS.p4b_leave = function(s)
  return {{"press", "Start", "4"}, {"trywait8", "FFE472", "01", "300"}, {"wait", "10"}}
end

OPS.p4b_text = function(s)
  local kind, buf = "show", A.show_buf
  if not show_ready() then kind, buf = "entry", A.pw_buf end
  local line = string.format("P4B-TEXT %s %s", kind, group(decode(buf, A.code_len, kind == "show")))
  print(line)
  if s[2] then
    local f = assert(io.open(s[2], "a"))
    f:write(line .. "\n"); f:close()
  end
  return {}
end
