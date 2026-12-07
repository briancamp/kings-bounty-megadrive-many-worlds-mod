-- Extra harness ops for the tour bot's boat mode (load with KB_EXTRA=...:tests/mame/tour/ops.lua; the harness calls
-- _G.KB_OPS[op](words) and runs the returned steps next).
--   townselect N [TRIES]   Town screen menu: move the cursor to line N (0 = first line; 1 = "Rent boat") and press A. The cursor
--                          is remembered by the game between visits and has no RAM cell (tools/completion/NOTES.md), so it is read
--                          off the screen: the yellow arrow at x 14-36, lines 8 px apart from y 171. Prints TOWNSELECT-FAILED
--                          if the arrow never appears or never reaches the line.
local screen = manager.machine.screens[":megadriv"]
local mem = manager.machine.devices[":maincpu"].spaces["program"]
_G.KB_OPS = _G.KB_OPS or {}

local function arrow_line()   -- town menu line of the yellow arrow, or nil; the arrow blinks, so look at the current frame only
  local px, w = screen:pixels(), screen.width
  local sum, n = 0, 0
  for y = 160, 214 do
    for x = 14, 36 do
      local o = (y * w + x) * 4 + 1
      local b, g, r = px:byte(o), px:byte(o + 1), px:byte(o + 2)
      if r > 200 and g > 200 and b < 140 then sum = sum + y; n = n + 1 end
    end
  end
  if n >= 12 then return math.floor((sum / n - 171) / 8 + 0.5) end
  return nil
end

_G.KB_OPS.townselect = function(s)
  local want, tries = tonumber(s[2]), tonumber(s[3] or "24")
  if mem:read_u8(0xFFE472) ~= 0 then   -- no event screen is open (the route failed earlier): never press A on the overworld
    print("TOWNSELECT-SKIP no screen open tag=" .. _G.KB_TAG)
    return {}
  end
  local cur = arrow_line()
  if cur == want then return {{"press", "A", "2"}} end
  if tries <= 0 then
    print("TOWNSELECT-FAILED want " .. want .. " at " .. tostring(cur) .. " tag=" .. _G.KB_TAG)
    return {}
  end
  if cur == nil then return {{"wait", "3"}, {"townselect", s[2], tostring(tries - 1)}} end   -- the arrow blinks
  return {{"press", "Down", "1"}, {"wait", "12"}, {"townselect", s[2], tostring(tries - 1)}}
end
