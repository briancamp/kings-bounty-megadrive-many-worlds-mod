-- Drive King's Bounty from power-on with a plain-text step file, named by $KB_STEPS.
-- One step per line ('#' starts a comment):
--   wait N              let N frames pass
--   press BUTTON [N]    hold pad-1 button(s) N frames (default 4), then release. BUTTON may be
--                       combined, e.g. A+Up. Buttons: Start, A, B, C, Up, Down, Left, Right
--   hold BUTTON N       same as press (N required)
--   snap NAME           save build/mame/snap/NAME.png
--   peek8/16/32 ADDR    print a 68000 memory value (hex address, e.g. FF1234)
--   poke8/16/32 ADDR VAL  write RAM (hex). Test helper only.
--   waitram8/16 ADDR VAL TIMEOUT   wait until RAM equals VAL (hex); after TIMEOUT frames print
--                       "TIMEOUT ..." and exit with status 3
--   tag NAME            set the feature label KB_TAG (read by tracers); printed
--   dumpram FILE        write the 64 KB of work RAM (FF0000-FFFFFF) to FILE (relative to build/mame/); prints SP
--   (no dumpvram: MAME's genesis driver does not expose VDP VRAM to Lua)
--   savestate NAME / loadstate NAME   MAME save states (complete at end of frame; the harness waits 3 frames)
--   teleport X Y [C]    test helper: set hero x,y (decimal; in-game, candidate and previous copies, all bytes) and
--                       optionally the continent byte $FFE7FA
--   menu IDX            overworld menu: open with A, move the cursor to item IDX (0 army, 1 character, 2 continent map,
--                       3 magic, 4 contract, 5 wait, 6 puzzle, 7 search, 8 dismiss, 9 controls, 10 password), press A.
--                       The game remembers the last choice ($FFE51A = 9 + index), so the Down count is computed from it.
--   walk DIR X Y [T] [EXTRA]  hold DIR (Left/Right/Up/Down; Up = y+1) until the hero is on tile X,Y (decimal; $FFE800/$FFE802),
--                       then EXTRA more frames (default 8, lets the tile event start). After T frames (default 240) it
--                       prints "WALK-TIMEOUT ..." and goes on (blocked path, interrupted by an event).
--   settle [N]          dismiss dialogs: press a button every 40 frames until the overworld flag $FFE472 is 1 (cycles B, C, A, Start; at most N tries,
--                       default 12); prints "SETTLE-FAILED" and goes on if it never is
--   fill8 ADDR N VAL    test helper: write VAL (hex) to N (decimal) consecutive bytes from ADDR (hex)
--   walkx DIR X Y [T] [EXTRA]  like walk, for tour-bot routes: skipped while the route has failed; a timeout (blocked hero)
--                       prints "WALK-TIMEOUT ..." and marks the route failed until routereset
--   routereset          clear the failed-route mark (start of the next tour target)
--   trywait8 ADDR VAL T  like waitram8 but never exits: after T frames prints "TRYWAIT-TIMEOUT ..." and goes on
--   dismiss [N]         like settle, for the tour bot, but B first and never A (A would pick "Lay siege" or "Recruit Soldiers"):
--                       cycles B, C, B, Start until $FFE472 is 1; prints "DISMISS-FAILED" and goes on after N tries (default 12)
--   include FILE        splice in another step file (path relative to the including file)
--   exit                stop MAME
-- Globals for extra scripts: KB_TAG (string), KB_FRAME (frame counter).
-- Optional extra Lua files to run first (watchpoints, tracers): $KB_EXTRA, colon-separated.
_G.KB_TAG = "none"   -- _G explicitly: the script env differs from the one dofile() chunks see
_G.KB_FRAME = 0
_G.KB_FINISH_CBS = {}   -- tracers register their flush/write functions here; run before a failing exit (os.exit skips stop notifiers)
for extra in (os.getenv("KB_EXTRA") or ""):gmatch("[^:]+") do dofile(extra) end

local steps = {}
local function load_steps(path)
  local dir = path:match("^(.*)/[^/]*$") or "."
  for line in io.lines(path) do
    line = line:gsub("#.*", ""):match("^%s*(.-)%s*$")
    if line ~= "" then
      local words = {}
      for w in line:gmatch("%S+") do words[#words + 1] = w end
      if words[1] == "include" then
        load_steps(words[2]:sub(1, 1) == "/" and words[2] or (dir .. "/" .. words[2]))
      else
        steps[#steps + 1] = words
      end
    end
  end
end
load_steps(os.getenv("KB_STEPS"))

local pad = manager.machine.ioport.ports[":ctrl1:mdpad:PAD"]
local mem = manager.machine.devices[":maincpu"].spaces["program"]
local screen = manager.machine.screens[":megadriv"]

local i, wait_until, release_fields, release_at = 1, 0, {}, 0
local pending = nil   -- {fn = function() -> done, deadline = frame, desc = string}
local frame = 0
local route_failed = false   -- walkx: set by a walk timeout, cleared by routereset

local function press(spec, n)
  for name in spec:gmatch("[^+]+") do
    local field = pad.fields["P1 " .. name]
    assert(field, "no button " .. name)
    field:set_value(1)
    release_fields[#release_fields + 1] = field
  end
  release_at = frame + n
  wait_until = release_at + 2
end

local function fail(msg)
  print(msg)
  for _, cb in ipairs(_G.KB_FINISH_CBS) do pcall(cb) end
  io.stdout:flush()
  os.exit(3)
end

local function wait_ram(width, s)
  local addr, want, timeout = tonumber(s[2], 16), tonumber(s[3], 16), tonumber(s[4] or "600")
  local read = width == 8 and function() return mem:read_u8(addr) end or function() return mem:read_u16(addr) end
  pending = {
    fn = function() return read() == want end,
    deadline = frame + timeout,
    desc = string.format("waitram%d %X want %X got %%X after %d frames", width, addr, want, timeout),
    got = read,
  }
end

local function dump_region(space, first, last, file)
  local f = assert(io.open(file, "wb"))
  local bytes = {}
  for a = first, last do bytes[#bytes + 1] = string.char(space:read_u8(a)) end
  f:write(table.concat(bytes))
  f:close()
end

local function run_step(s)
  local op = s[1]
  if op == "wait" then
    wait_until = frame + tonumber(s[2])
  elseif op == "press" then
    press(s[2], tonumber(s[3] or 4))
  elseif op == "hold" then
    press(s[2], tonumber(s[3]))
  elseif op == "snap" then
    screen:snapshot(s[2] .. ".png")
    print("snap", s[2], "frame", frame)
  elseif op == "peek8" or op == "peek16" or op == "peek32" then
    local addr = tonumber(s[2], 16)
    local v = (op == "peek8" and mem:read_u8(addr)) or (op == "peek16" and mem:read_u16(addr)) or mem:read_u32(addr)
    print(op, s[2], string.format("%X", v), v)
  elseif op == "poke8" or op == "poke16" or op == "poke32" then
    local addr, v = tonumber(s[2], 16), tonumber(s[3], 16)
    if op == "poke8" then mem:write_u8(addr, v) elseif op == "poke16" then mem:write_u16(addr, v) else mem:write_u32(addr, v) end
    print(op, s[2], s[3])
  elseif op == "walk" then
    local field = pad.fields["P1 " .. s[2]]
    assert(field, "no button " .. s[2])
    local x, y, timeout, extra = tonumber(s[3]), tonumber(s[4]), tonumber(s[5] or "240"), tonumber(s[6] or "12")
    local here = function() return mem:read_u8(0xFFE800) == x and mem:read_u8(0xFFE802) == y end
    field:set_value(1)
    local deadline, arrived = frame + timeout, nil
    pending = {
      fn = function()
        if here() then
          arrived = arrived or frame
          if frame >= arrived + extra then field:set_value(0); wait_until = frame + 2; return true end
        end
        if frame >= deadline then
          field:set_value(0); wait_until = frame + 2
          print(string.format("WALK-TIMEOUT %s to %d,%d at %d,%d tag=%s", s[2], x, y,
            mem:read_u8(0xFFE800), mem:read_u8(0xFFE802), _G.KB_TAG))
          return true
        end
        return false
      end,
      deadline = math.huge, desc = "walk", got = function() return 0 end,
    }
  elseif op == "walkx" then
    -- same as walk, but a failed route skips the remaining segments (tour bot: stuck in front of a wall)
    if route_failed then
      print("WALKX-SKIP", s[2], s[3], s[4], "tag=" .. _G.KB_TAG)
    else
      local field = pad.fields["P1 " .. s[2]]
      assert(field, "no button " .. s[2])
      local x, y, timeout, extra = tonumber(s[3]), tonumber(s[4]), tonumber(s[5] or "240"), tonumber(s[6] or "12")
      local here = function() return mem:read_u8(0xFFE800) == x and mem:read_u8(0xFFE802) == y end
      field:set_value(1)
      local deadline, arrived = frame + timeout, nil
      pending = {
        fn = function()
          if here() then
            arrived = arrived or frame
            if frame >= arrived + extra then field:set_value(0); wait_until = frame + 2; return true end
          end
          if frame >= deadline then
            field:set_value(0); wait_until = frame + 2
            route_failed = true
            print(string.format("WALK-TIMEOUT %s to %d,%d at %d,%d tag=%s", s[2], x, y,
              mem:read_u8(0xFFE800), mem:read_u8(0xFFE802), _G.KB_TAG))
            return true
          end
          return false
        end,
        deadline = math.huge, desc = "walkx", got = function() return 0 end,
      }
    end
  elseif op == "routereset" then
    route_failed = false
  elseif op == "fill8" then
    local addr, n, v = tonumber(s[2], 16), tonumber(s[3]), tonumber(s[4], 16)
    for a = addr, addr + n - 1 do mem:write_u8(a, v) end
    print("fill8", s[2], s[3], s[4])
  elseif op == "trywait8" then
    local addr, want, timeout = tonumber(s[2], 16), tonumber(s[3], 16), tonumber(s[4] or "600")
    local deadline = frame + timeout
    pending = {
      fn = function()
        if mem:read_u8(addr) == want then return true end
        if frame >= deadline then
          print(string.format("TRYWAIT-TIMEOUT %X want %X got %X after %d frames tag=%s", addr, want, mem:read_u8(addr), timeout, _G.KB_TAG))
          return true
        end
        return false
      end,
      deadline = math.huge, desc = "trywait8", got = function() return 0 end,
    }
  elseif op == "settle" then
    local tries = tonumber(s[2] or "12")
    if mem:read_u8(0xFFE472) ~= 1 then
      if tries <= 0 then
        print("SETTLE-FAILED tag=" .. _G.KB_TAG)
      else
        local btn = ({[0] = "Start", "B", "C", "A"})[tries % 4]   -- cycle B, C, A, Start (some prompts only take one of them)
        for k, st in ipairs{{"press", btn, "4"}, {"wait", "40"}, {"settle", tostring(tries - 1)}} do
          table.insert(steps, i - 1 + k, st)
        end
      end
    else
      wait_until = frame + 20   -- let the screen finish drawing
    end
  elseif op == "dismiss" then
    local tries = tonumber(s[2] or "12")
    if mem:read_u8(0xFFE472) ~= 1 then
      if tries <= 0 then
        print("DISMISS-FAILED tag=" .. _G.KB_TAG)
      else
        local btn = ({[0] = "B", "Start", "B", "C"})[tries % 4]
        for k, st in ipairs{{"press", btn, "4"}, {"wait", "40"}, {"dismiss", tostring(tries - 1)}} do
          table.insert(steps, i - 1 + k, st)
        end
      end
    else
      wait_until = frame + 20   -- let the screen finish drawing
    end
  elseif op == "menu" then
    local cur = (mem:read_u16(0xFFE51A) - 9) % 11
    local n = (tonumber(s[2]) - cur) % 11
    local exp = {{"press", "A", "1"}, {"wait", "30"}}
    for _ = 1, n do exp[#exp + 1] = {"press", "Down", "1"}; exp[#exp + 1] = {"wait", "12"} end
    exp[#exp + 1] = {"press", "A", "1"}; exp[#exp + 1] = {"wait", "20"}
    for k, st in ipairs(exp) do table.insert(steps, i - 1 + k, st) end
    print("menu", s[2], "from", cur)
  elseif op == "teleport" then
    local x, y = tonumber(s[2]), tonumber(s[3])
    for _, base in ipairs{0xFFE7FC, 0xFFE800, 0xFFE80C} do   -- candidate, hero, previous
      mem:write_u8(base, x); mem:write_u8(base + 2, y)
    end
    if s[4] then mem:write_u8(0xFFE7FA, tonumber(s[4])) end
    print("teleport", x, y, s[4] or "")
  elseif op == "waitram8" then
    wait_ram(8, s)
  elseif op == "waitram16" then
    wait_ram(16, s)
  elseif op == "tag" then
    if _G.KB_ON_TAG then _G.KB_ON_TAG() end   -- tracers flush the old tag first
    _G.KB_TAG = s[2]
    print("tag", s[2], "frame", frame)
  elseif op == "dumpram" then
    dump_region(mem, 0xFF0000, 0xFFFFFF, s[2])
    -- SP (A7) at the dump: RAM below it is dead stack (golden.py uses it to classify timing-only differences).
    print("dumpram", s[2], "frame", frame, "sp", string.format("%06X", manager.machine.devices[":maincpu"].state["SP"].value & 0xFFFFFF))
  elseif op == "savestate" then
    manager.machine:save(s[2]); wait_until = frame + 3
    print("savestate", s[2], "frame", frame)
  elseif op == "loadstate" then
    manager.machine:load(s[2]); wait_until = frame + 3
    print("loadstate", s[2], "frame", frame)
  elseif op == "exit" then
    manager.machine:exit()
  elseif _G.KB_OPS and _G.KB_OPS[op] then
    -- extra ops from a $KB_EXTRA file (tests/mame/tour/ops.lua): the function gets the step words and returns a list of
    -- step word-lists that run next (like settle/menu expand themselves)
    for k, st in ipairs(_G.KB_OPS[op](s)) do table.insert(steps, i - 1 + k, st) end
  else
    error("unknown step: " .. op)
  end
end

sub = emu.add_machine_frame_notifier(function()
  frame = frame + 1
  _G.KB_FRAME = frame
  if #release_fields > 0 and frame >= release_at then
    for _, f in ipairs(release_fields) do f:set_value(0) end
    release_fields = {}
  end
  if pending then
    if pending.fn() then
      pending = nil
    elseif frame >= pending.deadline then
      fail("TIMEOUT " .. string.format(pending.desc, pending.got()) .. " tag=" .. _G.KB_TAG)
    else
      return
    end
  end
  while frame >= wait_until and not pending and i <= #steps do
    local s = steps[i]
    i = i + 1
    run_step(s)
  end
  if i > #steps and not pending and frame >= wait_until then manager.machine:exit() end
end)
