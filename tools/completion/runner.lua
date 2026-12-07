-- Completion runner (P3 parallel item): a closed-loop bot that plays King's Bounty from power-on, one MAME autoboot script.
-- Run through tools/completion/run.py (env: KB_OUT = output dir, KB_NAME, KB_STAGE = 1 | boat | continent | full, KB_GOAL).
-- Loop: read RAM -> pick goal -> plan (Dijkstra over the RAM map: foot, boat, rent, sail) -> execute with real joypad input ->
-- verify via RAM -> log. Needs MAME's debugger without a window: -debug -debugger none (breakpoints confirm which handler ran).
-- Details and measured facts: tools/completion/NOTES.md.
local OUT, NAME, STAGE = os.getenv("KB_OUT"), os.getenv("KB_NAME") or "run", os.getenv("KB_STAGE") or "1"
local machine = manager.machine
local mem = machine.devices[":maincpu"].spaces["program"]
local pad = machine.ioport.ports[":ctrl1:mdpad:PAD"]
local screen = machine.screens[":megadriv"]
local dbg = machine.debugger
local cpu = machine.devices[":maincpu"]
local A = {cont = 0xFFE7FA, hx = 0xFFE800, hy = 0xFFE802, ow = 0xFFE472, mode = 0xFFE5B6, days = 0xFFFF3C, gold = 0xFFFF50,
  contract = 0xFFE7E8, villains = 0xFFE7B4, artifacts = 0xFFE7C6, castles = 0xFFE858, map = 0xFF9C52, monsters = 0xFFF14E,
  bx = 0xFFE818, by = 0xFFE81A, bc = 0xFFE81C, owned = 0xFFE7CE, menu = 0xFFE51A, sc = 0xFFE8A6, sx = 0xFFE8A8, sy = 0xFFE8AA}
local T = {castle_x = 0x2A8EC, castle_y = 0x2A907, castle_cont = 0x2A6FE, town_x = 0x2A4F8, town_y = 0x2A512,
  dock_x = 0x2A548, dock_y = 0x2A562, entry_x = 0x2A9AB, entry_y = 0x2A9AF}
local DIRS = {{"Right", 1, 0}, {"Left", -1, 0}, {"Up", 0, 1}, {"Down", 0, -1}}   -- Up = y + 1
local HANDLERS = {Town = 0xAE1E, CastleDoor = 0xC318, Artifact = 0xD8FE, Battle = 0xE1A4, Combat = 0xF660, Sailnext = 0xDFE4,
  Won = 0x775E, Lost = 0x7718, EndGame = 0x8BA8, Search = 0x75EE, Chest = 0xA678, Sign = 0xA520}
local FORCE_WIN_PC = 0xF77A   -- first Stillgame call in Combat: a breakpoint action writes 0xFF to the enemy types here
local DAYS_POKE = 7003        -- never a multiple of 5: no end-of-week popup
local frame, co = 0, nil
-- Endurance stage (tools/endurance.py): monsters stay active, the days counter runs down, a per-frame watcher checks the King's valley.
-- Every other stage behaves as before; KB_WEEKS, KB_RSEED, KB_MAX_FRAMES, KB_SELFTEST only matter for STAGE == "endurance".
local ENDURANCE = STAGE == "endurance"
local progress = {villains = {}, artifacts = {}, sceptre = false, frames = 0, stage = STAGE, failures = {}, helpers = {}, maps = {}}

-- ---- logging
local function jenc(v)
  if type(v) == "table" then
    local parts = {}
    if #v > 0 or next(v) == nil then for _, x in ipairs(v) do parts[#parts + 1] = jenc(x) end return "[" .. table.concat(parts, ",") .. "]" end
    local keys = {}
    for k in pairs(v) do keys[#keys + 1] = k end
    table.sort(keys)
    for _, k in ipairs(keys) do parts[#parts + 1] = string.format("%q:%s", k, jenc(v[k])) end
    return "{" .. table.concat(parts, ",") .. "}"
  elseif type(v) == "string" then return string.format("%q", v) end
  return tostring(v)
end
local evf = assert(io.open(OUT .. "/events.jsonl", "w"))
local function log(kind, t)
  t = t or {}
  t.event, t.frame = kind, frame
  evf:write(jenc(t) .. "\n"); evf:flush()
end
local function write_progress()
  progress.frames = frame
  local f = assert(io.open(OUT .. "/progress.json", "w")); f:write(jenc(progress) .. "\n"); f:close()
end
local function snap(label) screen:snapshot(string.format("completion-%s-%s.png", NAME, label)) end
local function dump_ram(file)
  local f = assert(io.open(OUT .. "/" .. file, "wb"))
  local b = {}
  for a = 0xFF0000, 0xFFFFFF do b[#b + 1] = string.char(mem:read_u8(a)) end
  f:write(table.concat(b)); f:close()
end
local function helper(name, t)   -- every test-only RAM write is logged and listed in progress.json
  t = t or {}; t.name = name
  log("helper", t)
  progress.helpers[name] = (progress.helpers[name] or 0) + 1
end

-- ---- RAM, tables, map
local function r8(a) return mem:read_u8(a) end
local function w8(a, v) mem:write_u8(a, v) end
local function tile(c, x, y)
  if x < 0 or x > 63 or y < 0 or y > 63 then return 0x48 end
  return r8(A.map + c * 0x1000 + y * 64 + x) & 0x7F
end
local function hero() return r8(A.hx), r8(A.hy), r8(A.cont) end
local function is_artifact(t) return t == 0x12 or t == 0x13 or (t >= 0x49 and t <= 0x4E) end

-- ---- driver
local function wait(n) for _ = 1, n do coroutine.yield() end end
local function waituntil(fn, timeout) for _ = 1, timeout do if fn() then return true end coroutine.yield() end return fn() end
local function btn(name, v) pad.fields["P1 " .. name]:set_value(v) end
local function press(name, n) btn(name, 1); wait(n or 4); btn(name, 0); wait(2) end
local function release_all() for _, b in ipairs{"Up", "Down", "Left", "Right", "Start", "A", "B", "C"} do btn(b, 0) end end

-- ---- debugger hits (which handler ran); drained from consolelog every frame
local hits, read_upto, bp = {}, 0, {}
local function setup_breakpoints()
  if not dbg then log("warning", {msg = "no debugger: handler hits and forced win unavailable"}); return end
  local names = {}
  for n, a in pairs(HANDLERS) do names[#names + 1] = {n, a} end
  table.sort(names, function(p, q) return p[2] < q[2] end)
  for _, p in ipairs(names) do cpu.debug:bpset(p[2], "", string.format('printf "H,%s"; g', p[1])) end
  -- forced win: the action writes the enemy unit types (slots 5-9 at $FFE635..) before the first Stillgame
  local act = 'printf "H,ForceWin"; do b@ffe635=ff; do b@ffe636=ff; do b@ffe637=ff; do b@ffe638=ff; do b@ffe639=ff; g'
  bp.force = cpu.debug:bpset(FORCE_WIN_PC, "", act)
  if not ENDURANCE then dbg:command("bpdisable " .. bp.force) end   -- endurance: every battle is won by the forced-win breakpoint
  dbg:command("go")
end
local function drain()
  if not dbg then return end
  local l = dbg.consolelog
  for i = read_upto + 1, #l do
    local n = l[i]:match("^H,(%w+)")
    if n then hits[n] = (hits[n] or 0) + 1; log("hit", {name = n}) end
  end
  read_upto = #l
end
local function hit(n) return hits[n] or 0 end

-- ---- map classes
local QUIET = {[0] = true, [1] = true, [8] = true, [9] = true, [0x11] = true}   -- foot tiles that trigger nothing (0x11: slots emptied)
for t = 0x2E, 0x3A do QUIET[t] = true end
local function sail_ok(t) return (t >= 0x14 and t <= 0x20) or t == 8 or t == 9 end

-- ---- planner: Dijkstra over (continent, x, y, mode, owner). mode 0 foot, 1 boat. owner = the boat the hero may board: 0 none,
-- 1 the boat in RAM ($FFE818/A/C), 2 + i the boat rented at town i (appears at its dock). Steps carry an action: "rent" (step onto a
-- town square), "sail" (step off the map edge: Sailnext menu). Boarding = stepping onto the boat tile, landing = stepping onto land.
local function enc(c, x, y, m, o) return ((((c * 64 + y) * 64 + x) * 2 + m) * 28 + o) end
local function dec(k)
  local o = k % 28; k = k // 28
  local m = k % 2; k = k // 2
  local x = k % 64; k = k // 64
  return k // 64, x, k % 64, m, o
end
local function heap_push(h, cost, key)
  local n = #h + 1
  h[n] = {cost, key}
  while n > 1 do
    local p = n // 2
    if h[p][1] <= h[n][1] then break end
    h[p], h[n] = h[n], h[p]; n = p
  end
end
local function heap_pop(h)
  local top, last = h[1], table.remove(h)
  if #h > 0 then
    h[1] = last
    local n = 1
    while true do
      local l, r, m = 2 * n, 2 * n + 1, n
      if l <= #h and h[l][1] < h[m][1] then m = l end
      if r <= #h and h[r][1] < h[m][1] then m = r end
      if m == n then break end
      h[m], h[n] = h[n], h[m]; n = m
    end
  end
  return top
end

local FOOT_COST, DESERT_COST, RENT_COST, SAIL_COST, EVENT_COST = 1, 2, 30, 10, 25
local EVENT = {[0x0B] = true, [0x10] = true}   -- chest, sign: harmless to cross when no other way leads on (a screen opens; settle)
-- goals: list of {c, x, y, gate = bool, tag = any}. opts.rent: allow renting boats. Returns steps, goal index, cost; or nil.
local function plan(goals, opts)
  opts = opts or {}
  local sx, sy, sc = hero()
  local mode = r8(A.mode) == 1 and 1 or 0
  local bc, bx, by = r8(A.bc), r8(A.bx), r8(A.by)
  local gl = {}
  for gi, g in ipairs(goals) do gl[g.c * 4096 + g.y * 64 + g.x] = gi end
  local towns = {}   -- town square -> index (rent edges); docks by town
  local dock = {}
  if opts.rent then
    for i = 0, 25 do
      local c = r8(T.castle_cont + i)
      towns[c * 4096 + r8(T.town_y + i) * 64 + r8(T.town_x + i)] = i
      dock[i] = {c, r8(T.dock_x + i), r8(T.dock_y + i)}
    end
  end
  local owner0 = (mode == 1 or bc ~= 0xFF) and 1 or 0
  local start = enc(sc, sx, sy, mode, owner0)
  local dist, prev, how, heap = {[start] = 0}, {}, {}, {}
  heap_push(heap, 0, start)
  local final, fgoal, fcost
  local function relax(from, cost, key, dir, act)
    if dist[key] == nil or cost < dist[key] then dist[key] = cost; prev[key] = from; how[key] = {dir = dir, act = act}; heap_push(heap, cost, key) end
  end
  while #heap > 0 do
    local top = heap_pop(heap)
    local cost, key = top[1], top[2]
    if key < 0 then final, fcost = key, cost; fgoal = -key; break end
    if cost <= dist[key] then
      local c, x, y, m, o = dec(key)
      for _, d in ipairs(DIRS) do
        local nx, ny = x + d[2], y + d[3]
        local inb = nx >= 0 and nx < 64 and ny >= 0 and ny < 64
        local gi = inb and gl[c * 4096 + ny * 64 + nx]
        local goal_ok = gi and (not goals[gi].gate or d[1] == "Up")
        if m == 0 then
          if inb then
            local t = tile(c, nx, ny)
            if goal_ok then
              local k2 = -gi
              if dist[k2] == nil or cost + 1 < dist[k2] then dist[k2] = cost + 1; prev[k2] = key; how[k2] = {dir = d[1]}; heap_push(heap, cost + 1, k2) end
            elseif QUIET[t] and not gi then
              relax(key, cost + ((t >= 0x2E and t <= 0x3A) and DESERT_COST or FOOT_COST), enc(c, nx, ny, 0, o), d[1])
            elseif EVENT[t] and not gi then
              relax(key, cost + EVENT_COST, enc(c, nx, ny, 0, o), d[1], {"event", t})
            elseif t == 0x0A and towns[c * 4096 + ny * 64 + nx] and not gi then
              local i = towns[c * 4096 + ny * 64 + nx]
              relax(key, cost + RENT_COST, enc(c, nx, ny, 0, 2 + i), d[1], {"rent", i})
            end
            if not gi or not goal_ok then
              if o == 1 and c == bc and nx == bx and ny == by then relax(key, cost + 1, enc(c, nx, ny, 1, 1), d[1], {"board"})
              elseif o >= 2 and c == dock[o - 2][1] and nx == dock[o - 2][2] and ny == dock[o - 2][3] then
                relax(key, cost + 1, enc(c, nx, ny, 1, o), d[1], {"board"})
              end
            end
          end
        else
          if not inb then
            for k = 0, 3 do
              if k ~= c and r8(A.owned + k) == 1 then relax(key, cost + SAIL_COST, enc(k, r8(T.entry_x + k), r8(T.entry_y + k), 1, o), d[1], {"sail", k}) end
            end
          else
            local t = tile(c, nx, ny)
            if goal_ok then
              local k2 = -gi
              if dist[k2] == nil or cost + 1 < dist[k2] then dist[k2] = cost + 1; prev[k2] = key; how[k2] = {dir = d[1], act = {"land"}}; heap_push(heap, cost + 1, k2) end
            elseif sail_ok(t) then relax(key, cost + 1, enc(c, nx, ny, 1, o), d[1])
            elseif QUIET[t] and not gi then relax(key, cost + 1, enc(c, nx, ny, 0, 0), d[1], {"land"}) end
          end
        end
      end
    end
  end
  if not final then return nil end
  local steps, k = {}, final
  while prev[k] do
    local pc, px, py = nil, nil, nil
    local h = how[k]
    local c, x, y, m
    if k < 0 then
      local g = goals[-k]; c, x, y = g.c, g.x, g.y
      local _, _, _, pm = dec(prev[k]); m = (h.act and h.act[1] == "land") and 0 or pm
    else c, x, y, m = dec(k) end
    steps[#steps + 1] = {c = c, x = x, y = y, m = m, dir = h.dir, act = h.act}
    k = prev[k]
  end
  local rev = {}
  for i = #steps, 1, -1 do rev[#rev + 1] = steps[i] end
  return rev, fgoal, fcost
end

-- ---- screens and menus
local settle
local function open_screen() return r8(A.ow) == 0 end
settle = function(tries)   -- dismiss dialogs until the overworld flag is 1
  local order = {"B", "C", "A", "Start"}
  for i = 1, tries or (ENDURANCE and 60 or 14) do
    if r8(A.ow) == 1 then wait(20); return true end
    if ENDURANCE and i >= 6 then log("settle", {i = i, key = order[(i - 1) % 4 + 1], mode = r8(A.mode), pos = {hero()}}) end
    press(order[(i - 1) % 4 + 1], 4); wait(40)
  end
  return r8(A.ow) == 1
end
-- town menu cursor: read off the screen (the yellow arrow, x 14-36, lines 8 px apart from y 171). Measured: RAM has no clean cursor
-- ($FFE503 is not one) and the game remembers the cursor between visits. The arrow blinks, so sample a few frames.
local function town_cursor()
  for _ = 1, 14 do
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
    wait(3)
  end
  return nil
end
local function arrow_y(x0, x1, y0, y1)   -- centre row of the yellow arrow in a menu region (nil if not seen)
  for _ = 1, 14 do
    local px, w = screen:pixels(), screen.width
    local sum, n = 0, 0
    for y = y0, y1 do
      for x = x0, x1 do
        local o = (y * w + x) * 4 + 1
        local b, g, r = px:byte(o), px:byte(o + 1), px:byte(o + 2)
        if r > 200 and g > 200 and b < 140 then sum = sum + y; n = n + 1 end
      end
    end
    if n >= 12 then return sum / n end
    wait(3)
  end
  return nil
end
local function town_select(n)   -- move the town menu cursor to line n (Down wraps), then press A
  for _ = 1, 8 do
    if town_cursor() == n then break end
    press("Down", 1); wait(12)
  end
  if town_cursor() ~= n then log("warning", {msg = "town cursor not at " .. n, at = town_cursor()}) end
  press("A", 2)
end
local function overworld_menu(idx)   -- overworld menu: A opens, cursor remembered in $FFE51A (9 + index), A picks idx
  local cur = (mem:read_u16(A.menu) - 9) % 11
  local n = (idx - cur) % 11
  press("A", 1); wait(30)
  for _ = 1, n do press("Down", 1); wait(12) end
  press("A", 1); wait(20)
end

-- ---- executor: real joypad input; the key stays down 12 frames after the tile changes (to the tile centre), 40 after the last
-- one (the tile event starts). Timeout per segment. Returns true when the hero is on the segment end.
local TURN_EXTRA, FINAL_EXTRA = 12, 40
local days_logged = false
local function poke_days()
  if ENDURANCE then return end
  if not days_logged then days_logged = true; helper("days left poked to 7003 every segment (day limit ignored; never a multiple of 5)") end
  mem:write_u16(A.days, DAYS_POKE)
end
-- Tile events fire only while the hero is inside the tile: x phase ($FFE804) 1-4 and y phase ($FFE806) 1-3 (docs/engine.md Events).
-- After a boat landing or a sail the perpendicular phase can be 0 (edge) for the whole straight run, so a town or artifact on that
-- line is walked over without any event (measured: Forestria town (3,37) from the arrival tile). Before the last segment, nudge the
-- hero across the axis that the segment does not use until its phase is inside the window.
local function centre_perpendicular(dir)
  local horizontal = dir == "Left" or dir == "Right"
  local addr, lo, hi = horizontal and 0xFFE806 or 0xFFE804, 1, horizontal and 3 or 4
  local ph = r8(addr)
  if ph >= lo and ph <= hi then return end
  local x0, y0 = hero()
  for _, nd in ipairs(horizontal and {"Up", "Down"} or {"Right", "Left"}) do
    btn(nd, 1)
    for _ = 1, 30 do
      coroutine.yield()
      ph = r8(addr)
      local x, y = hero()
      if x ~= x0 or y ~= y0 or (ph >= lo and ph <= hi) then break end
    end
    btn(nd, 0); wait(2)
    local x, y = hero()
    ph = r8(addr)
    if x == x0 and y == y0 and ph >= lo and ph <= hi then log("centred", {dir = nd, phase = ph}); return end
    if x ~= x0 or y ~= y0 then return end   -- moved a tile: the caller's checks and replan handle it
  end
end

local function walk_segment(seg, extra)
  if extra == FINAL_EXTRA then centre_perpendicular(seg.dir) end
  poke_days()
  btn(seg.dir, 1)
  local deadline, arrived, popups = 120 + 70 * seg.n, nil, 0
  for f = 1, deadline do
    coroutine.yield()
    if f % 20 == 0 and r8(A.ow) == 1 then poke_days() end
    local x, y, c = hero()
    local here = x == seg.x and y == seg.y and (seg.c == nil or c == seg.c)
    if r8(A.ow) == 0 and not here then   -- an unexpected popup: close it, then press on
      btn(seg.dir, 0); popups = popups + 1; log("popup", {at = {x, y}, days = mem:read_u16(A.days), n = popups}); progress.popups = (progress.popups or 0) + 1
      if not ENDURANCE then snap("popup") end
      if popups > (ENDURANCE and 8 or 3) or not settle() then
        if ENDURANCE then snap("stuck-" .. frame) end
        error(string.format("dialog does not close (popup %d at %d,%d on continent %d)", popups, x, y, c))
      end
      poke_days(); btn(seg.dir, 1)
    end
    if here then arrived = arrived or f end
    -- the key goes up `extra` frames after the end tile was first entered, wherever the hero is by then (a tile with no event
    -- would let him walk on); the caller checks the position
    if arrived and f >= arrived + extra then btn(seg.dir, 0); wait(2); return x == seg.x and y == seg.y end
  end
  btn(seg.dir, 0); wait(2)
  return false
end

local function helpers_continent()
  if ENDURANCE then return end
  for i = 0, 159 do w8(A.monsters + i, 0x7F) end
  helper("monster slots emptied")
end

local function rent_boat(i)
  -- on the town square: Town screen is open. Menu item 1 = Rent boat (fresh cursor)
  if not waituntil(function() return open_screen() and hit("Town") > 0 end, 200) then return false end
  wait(60)
  town_select(1); wait(90); snap("rent")
  log("rent", {town = i, boat = {r8(A.bx), r8(A.by), r8(A.bc)}})
  settle(); return r8(A.bc) ~= 0xFF
end

local function sail_to(k)
  -- Sailnext menu ("Sail to which continent?"): Continentia, Forestria, Archipelia, Saharia (owned only); the cursor starts on the current continent
  wait(60); snap("sailnext-" .. k)
  local cy = arrow_y(70, 100, 168, 212)
  log("sailmenu", {arrow_y = cy, continent = r8(A.cont), want = k})
  -- Sailnext (0xE028-0xE030) skips continents whose map is not owned ($FFE7CE[k] = 0): lines = owned continents only
  local lines, target, here = 0, 0, 0
  for j = 0, 3 do
    if r8(A.owned + j) == 1 then
      if j < k then target = target + 1 end
      if j < r8(A.cont) then here = here + 1 end
      lines = lines + 1
    end
  end
  local cur = cy and math.floor((cy - 178) / 8 + 0.5) or here
  for _ = 1, (target - cur) % lines do press("Down", 1); wait(10) end
  press("A", 2)
  waituntil(function() return r8(A.ow) == 1 end, 300)
  wait(40)
  return r8(A.cont) == k
end

local function do_act(step)
  local a = step.act
  if a[1] == "rent" then
    return rent_boat(a[2])
  elseif a[1] == "sail" then
    local before = hit("Sailnext")
    btn(step.dir, 1)
    waituntil(function() return open_screen() end, 300)
    btn(step.dir, 0); wait(2)
    if hit("Sailnext") == before then log("failure", {reason = "Sailnext did not run"}); return false end
    local ok = sail_to(a[2])
    wait(60)
    if not settle() then return false end
    log("continent", {to = a[2], arrived = {hero()}, mode = r8(A.mode), boat = {r8(A.bx), r8(A.by), r8(A.bc)}})
    helpers_continent()
    return ok
  end
  return true
end

-- follow a plan until an action (rent, sail) needs a replan; returns "done", "act" or "fail"
local function execute(steps, plain)
  local i = 1
  while i <= #steps do
    local s = steps[i]
    if s.act and (s.act[1] == "rent" or s.act[1] == "sail" or s.act[1] == "event") then
      if s.act[1] == "event" then
        local owned_before = {r8(A.owned), r8(A.owned + 1), r8(A.owned + 2), r8(A.owned + 3)}
        if not walk_segment({dir = s.dir, x = s.x, y = s.y, n = 1, c = s.c}, FINAL_EXTRA) then return "fail" end
        local n = hit("Chest") + hit("Sign")
        waituntil(open_screen, 100); wait(30); snap("event-" .. s.act[2]); settle(20)
        for k = 1, 3 do   -- a chest crossed on the way can be a map chest (Archipelia (7,57) gives Saharia)
          if owned_before[k + 1] == 0 and r8(A.owned + k) == 1 then
            progress.maps[#progress.maps + 1] = {continent = k, chest = {s.c, s.x, s.y}}
            log("map", {continent = k, chest = {s.c, s.x, s.y}, flag_addr = string.format("%X", A.owned + k), via = "chest crossed on a route"})
            write_progress()
          end
        end
        log("event", {tile = s.act[2], at = {s.x, s.y}, tile_after = tile(s.c, s.x, s.y), handler_hits = hit("Chest") + hit("Sign") - n})
        return "act"
      end
      if s.act[1] == "rent" then
        if not walk_segment({dir = s.dir, x = s.x, y = s.y, n = 1, c = s.c}, FINAL_EXTRA) then return "fail" end
      end
      return do_act(s) and "act" or "fail"
    end
    local j = i
    while j < #steps and steps[j + 1].dir == s.dir and steps[j + 1].c == s.c and steps[j + 1].m == s.m
      and not steps[j + 1].act and not s.act do j = j + 1 end
    local last = j == #steps and not plain
    local seg = {dir = s.dir, x = steps[j].x, y = steps[j].y, n = j - i + 1, c = s.c}
    if not walk_segment(seg, last and FINAL_EXTRA or TURN_EXTRA) then
      local hx, hy, hc = hero()
      log("segfail", {dir = s.dir, to = {seg.x, seg.y}, at = {hx, hy}, cont = hc, mode = r8(A.mode), phase = {r8(0xFFE804), r8(0xFFE806)}})
      return "fail"
    end
    i = j + 1
  end
  return "done"
end

-- go to one of the goals (nearest by plan cost); returns the goal index reached, or nil
local function goto_goal(goals, why)
  for attempt = 1, 12 do
    local steps, gi, cost = plan(goals, {rent = r8(A.bc) == 0xFF})
    if not steps then steps, gi, cost = plan(goals, {rent = true}) end
    if not steps then log("failure", {reason = "no path", goal = why}); return nil end
    local x, y, c = hero()
    log("plan", {goal = why, length = #steps, cost = cost, attempt = attempt, from = {x, y, c}, to = {goals[gi].x, goals[gi].y, goals[gi].c},
      acts = #steps > 0 and (function() local n = 0 for _, s in ipairs(steps) do if s.act then n = n + 1 end end return n end)() or 0})
    local r = execute(steps, goals[gi].plain)
    local hx, hy, hc = hero()
    local g = goals[gi]
    if r == "done" and hx == g.x and hy == g.y and hc == g.c then return gi end
    log("replan", {at = {hx, hy, hc}, result = r})
  end
  return nil
end

-- ---- game-level goals
-- offsets.RAM_MAP_IDX / RAM_MAP_FORCE, passed in by run.py (env KB_MAP_IDX / KB_MAP_FORCE)
local IDX, FORCE = tonumber(os.getenv("KB_MAP_IDX") or "0xFF5624"), tonumber(os.getenv("KB_MAP_FORCE") or "0xFF5628")
local function boot()
  wait(1200)
  -- P4a: KB_FORCE_MAPS "a,b,c,d" pokes the map indexes ($FF5624..7) and $FF5628 = 0xA5 (use them) at the title screen, before the new game
  local force = os.getenv("KB_FORCE_MAPS")
  if force then
    local k = 0
    for v in force:gmatch("%d+") do w8(IDX + k, tonumber(v)); k = k + 1 end
    if k ~= 4 then error("KB_FORCE_MAPS needs four indexes a,b,c,d") end
    w8(FORCE, 0xA5)
  end
  local code = os.getenv("KB_WORLD_CODE")
  if code then   -- P4b: Start, Start (start menu), Right x4 to entry 4 (world code), Start, type the 10 symbols with the grid, Start
    press("Start", 4); wait(120); press("Start", 4); wait(120)
    for _ = 1, 4 do press("Right", 2); wait(24) end
    press("Start", 4); wait(60)
    local ALPHA, cx, cy = "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890", 0, 0
    local function walk(from, to, n, inc, dec)
      local fwd = (to - from) % n
      local key, cnt = inc, fwd
      if fwd > n - fwd then key, cnt = dec, n - fwd end
      for _ = 1, cnt do press(key, 2); wait(8) end
    end
    for c in code:gmatch(".") do
      local i = ALPHA:find(c, 1, true)
      if not i then error("world code symbol " .. c) end
      i = i - 1
      walk(cx, i % 8, 8, "Right", "Left"); walk(cy, i // 8, 5, "Down", "Up")
      cx, cy = i % 8, i // 8
      press("A", 2); wait(14)
    end
    press("Start", 4); wait(300)
  else
    for _, w in ipairs{120, 120, 120, 180, 240} do press("Start", 4); wait(w) end
  end
  if not waituntil(function() return r8(A.ow) == 1 end, 600) then
    -- a friendly army (reward spot next to the valley, e.g. (8,3)) can walk up to the hero before the first frame: "Some Peasants ... Accept/Decline"
    log("warning", {msg = "overworld not up after the new game: closing a popup (friendly army joining?)"})
    if not settle(30) then error("boot: overworld never appeared") end
  end
  progress.map_idx = {r8(IDX), r8(IDX + 1), r8(IDX + 2), r8(IDX + 3)}   -- the tuple the new game used (all 0 on a ROM without the pool)
  wait(10)
end

local function fail(reason)
  log("failure", {reason = reason})
  progress.failures[#progress.failures + 1] = reason
  snap("fail"); dump_ram("final.bin"); write_progress()
  return false
end

local function all_towns()
  local g = {}
  for i = 0, 25 do g[#g + 1] = {c = r8(T.castle_cont + i), x = r8(T.town_x + i), y = r8(T.town_y + i), tag = i} end
  return g
end
local function castle_of(v)
  for i = 0, 25 do
    local o = r8(A.castles + i)
    if o ~= 0x7F and o ~= 0xFF and (o & 0x1F) == v then return i end
  end
end
local function gate_goal(ci) return {c = r8(T.castle_cont + ci), x = r8(T.castle_x + ci), y = r8(T.castle_y + ci), gate = true, tag = ci} end
local function artifact_goals(scope)
  local g = {}
  for c = 0, 3 do for i = 0, 4095 do
    if scope ~= nil and c ~= scope then goto continue end
    if is_artifact(r8(A.map + c * 0x1000 + i) & 0x7F) then g[#g + 1] = {c = c, x = i % 64, y = i // 64, tag = "artifact"} end
    ::continue::
  end end
  return g
end
local function count_flags(base, n) local k = 0 for i = 0, n - 1 do if r8(base + i) == 1 then k = k + 1 end end return k end

local function get_contract(want)
  -- Town screen open, fresh cursor: A = Get New Contract (cycles the first five uncaught villains), B closes the contract screen
  for _ = 1, 8 do
    press("A", 2); waituntil(function() return r8(A.contract) ~= 0xFF end, 200); wait(40)
    local v = r8(A.contract)
    press("B", 2); wait(40)
    if want == nil or v == want then return v end
  end
  return r8(A.contract)
end

local function siege_owned() return r8(0xFFE7E6) ~= 0 end   -- measured: 0 -> 1 when "Buy siege weapons" is bought
local function buy_siege_weapons_once()
  -- last line of the town menu; fresh cursor at the top: Up wraps to the last line (measured, NOTES.md)
  for _ = 1, 8 do if town_cursor() == 0 then break end press("Down", 1); wait(12) end
  press("Up", 1); wait(12); snap("siege-menu")
  press("A", 2); wait(120)
  press("B", 2); wait(60)
end

local bought_siege = false
local function take_contract(want)
  local gi = goto_goal(all_towns(), "town")
  if not gi then return nil, "could not reach a town" end
  if not waituntil(function() return open_screen() end, 150) or hit("Town") == 0 then return nil, "Town screen did not open" end
  wait(60)
  for _ = 1, 8 do if town_cursor() == 0 then break end press("Down", 1); wait(12) end
  local v = get_contract(want)
  if v == 0xFF or v > 16 then return nil, "no contract after Get New Contract" end
  log("contract", {villain = v, want = want})
  if not siege_owned() then
    buy_siege_weapons_once()
    log("siege_weapons", {owned = siege_owned()})
  end
  if not settle() then return nil, "town screen did not close" end
  return v
end

local function lay_siege(v, ci)
  if not waituntil(function() return open_screen() end, 150) or hit("CastleDoor") == 0 then return fail("CastleDoor did not run for villain " .. v) end
  wait(60); snap("gate")
  dbg:command("bpenable " .. bp.force)      -- forced win (b): the enemy types are cleared before the first Stillgame
  press("A", 2)                              -- Lay siege
  if not waituntil(function() return r8(A.villains + v) == 1 end, 1500) then return fail("villain " .. v .. " not captured") end
  dbg:command("bpdisable " .. bp.force)
  helper("forced win via breakpoint at 0xF77A")
  settle(20); wait(20)
  progress.villains[#progress.villains + 1] = v
  log("capture", {villain = v, castle = ci, flag = r8(A.villains + v), occupant = r8(A.castles + ci), contract = r8(A.contract),
    combat_hits = hit("Combat"), forcewin_hits = hit("ForceWin")})
  snap("capture-" .. v); write_progress()
  return true
end

local function pick_artifact(g, before)
  if not waituntil(function() return open_screen() end, 150) or hit("Artifact") == 0 then return fail("Artifact did not run at " .. g.x .. "," .. g.y) end
  wait(60); snap("artifact"); settle(20); wait(20)
  local after = count_flags(A.artifacts, 8)
  if after ~= before + 1 then return fail("artifact flag count " .. before .. " -> " .. after) end
  progress.artifacts[#progress.artifacts + 1] = {g.c, g.x, g.y}
  log("artifact", {continent = g.c, x = g.x, y = g.y, flags = after})
  write_progress()
  return true
end

local function prepare()
  local sites = {}   -- artifact sites as the loaded map (RAM) has them: the verdict compares the pickups with these
  for _, g in ipairs(artifact_goals(nil)) do sites[#sites + 1] = {g.c, g.x, g.y} end
  progress.artifact_sites = sites
  local sv = {}   -- villains whose castle is on Continentia: castle-continent table (ROM) + occupants $FFE858 (RAM), as the game has them
  for ci = 0, 25 do
    local o = r8(A.castles + ci)
    if r8(T.castle_cont + ci) == 0 and o ~= 0x7F and o ~= 0xFF then sv[#sv + 1] = o & 0x1F end
  end
  table.sort(sv)
  progress.scope_villains = sv
  log("sites", {artifacts = sites, sceptre = {r8(A.sc), r8(A.sx), r8(A.sy)}})
  helpers_continent()
  mem:write_u32(A.gold, 1000000)
  helper("gold 1000000")
end

local function uncaught_window()   -- the first five uncaught villains (what Get New Contract cycles through)
  local w = {}
  for v = 0, 16 do if r8(A.villains + v) == 0 and #w < 5 then w[#w + 1] = v end end
  return w
end

-- Continent maps are earned, not poked. Chest handler 0xA678 (A6C4-A70E): when the hero stands on (x, y) = ($FFF12E[c], $FFF132[c]) on
-- continent c, it sets $FFE7CF[c] = 1, i.e. the map of continent c + 1 ($FFE7CE[c + 1]; $FFE7CE[0] is set at a new game, 0x1A8A).
-- Sailnext (0xE028-0xE030) lists only continents whose flag is 1. Chain: Continentia chest -> Forestria, Forestria chest -> Archipelia,
-- Archipelia chest -> Saharia. The spots are RAM tables (a chest tile on that continent), read at run time.
local function acquire_next_map()
  for k = 0, 2 do
    if r8(A.owned + k) == 1 and r8(A.owned + k + 1) == 0 then
      local x, y = r8(0xFFF12E + k), r8(0xFFF132 + k)
      log("goal", {kind = "map chest", continent = k, x = x, y = y, tile = tile(k, x, y), gives = k + 1})
      if not goto_goal({{c = k, x = x, y = y, tag = "mapchest"}}, "map chest " .. k) then return fail("could not reach the map chest on continent " .. k) end
      waituntil(open_screen, 150); wait(60); snap("map-" .. (k + 1)); settle(20); wait(20)
      if r8(A.owned + k + 1) ~= 1 then return fail("chest at " .. x .. "," .. y .. " on continent " .. k .. " did not give a map") end
      progress.maps[#progress.maps + 1] = {continent = k + 1, chest = {k, x, y}}
      log("map", {continent = k + 1, chest = {k, x, y}, flag_addr = string.format("%X", A.owned + k + 1), owned = {r8(A.owned), r8(A.owned + 1), r8(A.owned + 2), r8(A.owned + 3)}})
      write_progress()
      return true
    end
  end
  return nil   -- every map is owned
end

local function plan_any(goals)
  local steps, gi, cost = plan(goals, {rent = r8(A.bc) == 0xFF})
  if not steps then steps, gi, cost = plan(goals, {rent = true}) end
  return steps, gi, cost
end

local function window_gates(scope)
  local goals = {}
  for _, v in ipairs(uncaught_window()) do
    local ci = castle_of(v)
    if ci and (scope == nil or r8(T.castle_cont + ci) == scope) then
      local g = gate_goal(ci); g.v = v; goals[#goals + 1] = g
    end
  end
  return goals
end

-- one villain: the nearest castle of the window (scope = a continent, or nil for all); contract at the nearest town first
local function villain_round(goals)
  local _, gi = plan_any(goals)
  if not gi then return fail("no route to any window castle") end
  local g = goals[gi]
  log("goal", {kind = "villain", villain = g.v, castle = g.tag, x = g.x, y = g.y, continent = g.c})
  local v, why = take_contract(g.v)
  if not v then return fail(why) end
  if v ~= g.v then return fail("contract " .. v .. " does not match wanted " .. g.v) end
  if not goto_goal({g}, "castle") then return fail("could not reach the castle gate of villain " .. v) end
  return lay_siege(v, g.tag)
end

local function artifact_round(goals)
  local before = count_flags(A.artifacts, 8)
  local gi = goto_goal(goals, "artifact")
  if not gi then return fail("could not reach an artifact") end
  return pick_artifact(goals[gi], before)
end

-- greedy sweep: the cheaper of the next villain and the next artifact; when neither is reachable (their continent's map is not owned
-- yet), the next map chest first. Until the scope is done.
local function sweep(scope)
  local function cost_of(goals)
    if #goals == 0 then return nil end
    local steps, _, cost = plan_any(goals)
    return steps and cost or nil
  end
  for _ = 1, 80 do
    local gates, arts = window_gates(scope), artifact_goals(scope)
    local unfinished = false
    for v = 0, 16 do if r8(A.villains + v) == 0 then
      local ci = castle_of(v)
      if ci and (scope == nil or r8(T.castle_cont + ci) == scope) then unfinished = true end
    end end
    if not unfinished and #arts == 0 then return true end
    local cg, ca = cost_of(gates), cost_of(arts)
    local ok
    if cg == nil and ca == nil then
      ok = acquire_next_map()
      if ok == nil then return fail("nothing reachable and every map is owned") end
    elseif ca ~= nil and (cg == nil or ca < cg) then ok = artifact_round(arts)
    else ok = villain_round(gates) end
    if not ok then return false end
  end
  return fail("sweep did not finish in 80 rounds")
end

-- the sceptre: walk to its spot ($FFE8A6/A8/AA), menu item 7 (Search), confirm; success = Won (0x775E) hit
local function dig_sceptre()
  local c, x, y = r8(A.sc), r8(A.sx), r8(A.sy)
  log("goal", {kind = "sceptre", continent = c, x = x, y = y})
  if not goto_goal({{c = c, x = x, y = y, tag = "sceptre", plain = true}}, "sceptre") then return fail("could not reach the sceptre spot") end
  wait(30); overworld_menu(7); wait(60); snap("search")
  press("Down", 1); wait(15); snap("search-yes")   -- "Search...? No / Yes": the cursor starts on No
  press("A", 2); wait(120)
  for _ = 1, 10 do
    if hit("Won") > 0 or hit("Lost") > 0 then break end
    press("A", 2); wait(90)
  end
  wait(120); snap("end")
  if hit("Won") == 0 then return fail("Won (0x775E) did not run; Lost hits " .. hit("Lost")) end
  progress.sceptre = true
  log("sceptre", {found = true, won_hits = hit("Won"), endgame_hits = hit("EndGame")})
  return true
end

local function stage1()
  local x, y, c = hero()
  if not villain_round(window_gates(0)) then return end
  dump_ram("final.bin"); write_progress()
end

-- probe: go to the goal in env KB_GOAL "c,x,y[,gate]" (boat, rent, sail test)
local function stage_boat()
  local c, x, y = (os.getenv("KB_GOAL") or ""):match("(%d+),(%d+),(%d+)")
  if not c then error("stage boat needs KB_GOAL=c,x,y") end
  local g = {c = tonumber(c), x = tonumber(x), y = tonumber(y), tag = "probe"}
  while r8(A.owned + g.c) == 0 do
    if not acquire_next_map() then return fail("cannot earn the map of continent " .. g.c) end
  end
  local gi = goto_goal({g}, "probe")
  if not gi then return fail("probe goal not reached") end
  local hx, hy, hc = hero()
  log("arrived", {at = {hx, hy, hc}, mode = r8(A.mode), boat = {r8(A.bx), r8(A.by), r8(A.bc)}})
  if is_artifact(tile(g.c, g.x, g.y)) or open_screen() then wait(60); snap("goal") end
  dump_ram("final.bin"); write_progress()
end


-- ---- endurance stage (tools/endurance.py). Monsters stay active; days run down; the watcher below checks every frame that no
-- wandering monster of Continentia stands in the King's valley, that the PC stays in ROM code and that the game keeps changing state.
-- Valley = 8-connected flood over RAM-map tiles == 0x00 from the hero's start tile (11,5) (what monsters can walk on: engine.md "King's
-- castle valley"); the three barrier tiles (0x11) count as forbidden too. Taken from the RAM map at the first overworld frame.
local BARRIER = {{7, 8}, {17, 7}, {17, 6}}
local E = {viol = {}, nviol = 0, tile_viol = 0, checks = 0, moves = 0, near = 0, pc_samples = 0, pc_bad = 0, days_c0 = 0, monster_days = 0,
  px = {}, py = {}, pending = {}, respawn = os.getenv("KB_RESPAWN") ~= "0", sig = nil, sig_frame = 0, hang = false, stop = false, valley = nil, forbidden = {}, battles0 = 0}
local function friendly_on(x, y)   -- a friendly army (slots 35-39) stands here: its tile reads 0x11, the floor under it is 0x00
  for i = 35, 39 do if r8(A.monsters + i) == x and r8(0xFFF1EE + i) == y then return true end end
  return false
end
local function compute_valley(sx, sy)
  local seen, q, i = {[sy * 64 + sx] = true}, {{sx, sy}}, 1
  while i <= #q and #q < 400 do
    local x, y = q[i][1], q[i][2]; i = i + 1
    for dx = -1, 1 do for dy = -1, 1 do
      local nx, ny = x + dx, y + dy
      if nx >= 0 and nx < 64 and ny >= 0 and ny < 64 and not seen[ny * 64 + nx] and (tile(0, nx, ny) == 0 or friendly_on(nx, ny)) then
        seen[ny * 64 + nx] = true; q[#q + 1] = {nx, ny}
      end
    end end
  end
  return q
end
local function start_watch()
  local sx, sy = hero()
  E.valley = compute_valley(sx, sy)
  for _, c in ipairs(E.valley) do E.forbidden[c[2] * 64 + c[1]] = true end
  E.fstart, E.pocket = {}, {}   -- pocket: the valley and the cells 8-adjacent to it (on every map that is only the reward spot (8,3) beyond the valley)
  for _, c in ipairs(E.valley) do for dx = -1, 1 do for dy = -1, 1 do E.pocket[(c[2] + dy) * 64 + c[1] + dx] = true end end end
  for _, b in ipairs(BARRIER) do E.forbidden[b[2] * 64 + b[1]] = true end
  E.days_prev = mem:read_u16(A.days)
  log("valley", {size = #E.valley, start = {sx, sy}, cells = E.valley})
end
local function watch()
  if not E.valley then return end
  local hx, hy, hc = hero()
  local alive = 0
  E.checks = E.checks + 1
  for i = 0, 39 do
    local x, y = r8(A.monsters + i), r8(0xFFF1EE + i)
    if x ~= 0x7F then
      alive = alive + 1
      if i >= 35 and not E.fstart[i] then E.fstart[i] = y * 64 + x end   -- where this friendly army was first seen
      if E.forbidden[y * 64 + x] then
        if i < 35 then   -- hostile wandering monsters (slots 0-34): a violation
          E.nviol = E.nviol + 1
          if #E.viol < 20 then E.viol[#E.viol + 1] = {frame = frame, slot = i, at = {x, y}, hero = {hx, hy, hc}} end
        elseif E.fstart[i] and E.pocket[E.fstart[i]] then   -- friendly army (slots 35-39) that started in the valley's pocket: the reward
          E.friendly_in_valley = (E.friendly_in_valley or 0) + 1   -- spot (8,3) is walled by water and opens only onto the valley (original game too)
        else   -- a friendly army that came in from outside: the valley is not sealed
          E.nviol = E.nviol + 1
          if #E.viol < 20 then E.viol[#E.viol + 1] = {frame = frame, slot = i, at = {x, y}, friendly_from = E.fstart[i], hero = {hx, hy, hc}} end
        end
      end
      if E.px[i] and (E.px[i] ~= x or E.py[i] ~= y) then E.moves = E.moves + 1 end
      E.px[i], E.py[i] = x, y
      if hc == 0 and math.max(math.abs(x - hx), math.abs(y - hy)) <= 4 then E.near = E.near + 1 end
    else
      if E.px[i] and i < 35 then E.pending[#E.pending + 1] = i end   -- a battle killed this wandering monster
      E.px[i] = nil
    end
  end
  E.alive = alive
  if #E.pending > 0 and hc == 0 and r8(A.ow) == 1 and E.respawn then   -- helper: a replacement appears 3-5 tiles from the hero, outside the valley
    for _ = 1, #E.pending do
      local i = table.remove(E.pending)
      for _ = 1, 200 do
        local nx, ny = hx + math.random(-5, 5), hy + math.random(-5, 5)
        if math.max(math.abs(nx - hx), math.abs(ny - hy)) >= 3 and nx >= 0 and nx < 64 and ny >= 0 and ny < 64 and tile(0, nx, ny) == 0
          and not E.forbidden[ny * 64 + nx] then
          w8(A.monsters + i, nx); w8(0xFFF1EE + i, ny); w8(A.map + ny * 64 + nx, 0x11)
          E.px[i], E.py[i] = nx, ny
          E.respawned = (E.respawned or 0) + 1
          break
        end
      end
    end
  end
  local fat = {}   -- cells a friendly army stands on now (it writes 0x11 there, 0x00 when it leaves)
  for i = 35, 39 do if r8(A.monsters + i) ~= 0x7F then fat[r8(0xFFF1EE + i) * 64 + r8(A.monsters + i)] = true end end
  for _, c in ipairs(E.valley) do
    -- a monster entering writes 0x11 to its tile: the valley's 0x00 cells must stay 0x00 (except under a pocket friendly army)
    if tile(0, c[1], c[2]) ~= 0 and not fat[c[2] * 64 + c[1]] then E.tile_viol = E.tile_viol + 1; if #E.viol < 20 then E.viol[#E.viol + 1] = {frame = frame, tile_at = c, tile = tile(0, c[1], c[2])} end end
  end
  local d = mem:read_u16(A.days)
  if d < E.days_prev then
    local n = E.days_prev - d
    if hc == 0 then E.days_c0 = E.days_c0 + n; E.monster_days = E.monster_days + n * alive end
    E.days_prev = d
  end
  if d <= (E.days_min or 65535) and d < 7000 then E.days_min = d end   -- lowest days-left value seen (a game over restarts with fresh days)
  if frame % 60 == 0 then   -- watchdog: PC in ROM code (0 .. 0x3FFFFF), game state keeps changing
    E.pc_samples = E.pc_samples + 1
    local pc = cpu.state["PC"].value
    if pc >= 0x400000 or pc % 2 == 1 then E.pc_bad = E.pc_bad + 1; E.pc_last_bad = pc end
  end
  local sig = hx + 64 * hy + 4096 * hc + 16384 * d + 1e7 * r8(A.ow) + 1e8 * mem:read_u16(0xFFE4EC)
  if sig ~= E.sig then E.sig, E.sig_frame = sig, frame
  elseif frame - E.sig_frame > 3000 then E.hang = true end
end

local END_WEEKS = tonumber(os.getenv("KB_WEEKS") or "20")
local END_MAXFRAMES = tonumber(os.getenv("KB_MAX_FRAMES") or "2000000")
local function end_report(why)
  local days = mem:read_u16(A.days)
  local rep = {why = why, frames = frame, days0 = E.days0, days_left = days, weeks = (E.days0 - math.min(days, E.days_min or days)) // 5, battles = hit("Battle"), combats = hit("Combat"),
    forcewin = hit("ForceWin"), lost = hit("Lost"), popups = progress.popups or 0, checks = E.checks, violations = E.nviol, tile_violations = E.tile_viol,
    violation_list = E.viol, valley_size = E.valley and #E.valley or 0, monster_moves = E.moves, monster_near_frames = E.near, days_on_c0 = E.days_c0,
    monster_days = E.monster_days, friendly_in_valley_frames = E.friendly_in_valley or 0, monsters_alive = E.alive, respawned = E.respawned or 0, pc_samples = E.pc_samples, pc_bad = E.pc_bad, pc_last_bad = E.pc_last_bad, hang = E.hang,
    rounds = E.rounds or 0, round_errors = E.errors or 0, unreachable = E.unreachable or 0, continents = E.continents or {}, selftest = E.selftest, hero = {hero()}}
  local f = assert(io.open(OUT .. "/endurance.json", "w")); f:write(jenc(rep) .. "\n"); f:close()
  write_progress()
end

local function rand_tile(c, pred)   -- random RAM-map tile of continent c with pred(x, y, t); nil if none
  local n, pick = 0, nil
  for i = 0, 4095 do
    local x, y = i % 64, i // 64
    if pred(x, y, tile(c, x, y)) then n = n + 1; if math.random(n) == 1 then pick = {c = c, x = x, y = y} end end
  end
  return pick
end
local function near_valley(x, y)   -- outside the valley, 2..6 tiles from one of its cells
  if E.forbidden[y * 64 + x] then return false end
  for _, c in ipairs(E.valley) do if math.max(math.abs(c[1] - x), math.abs(c[2] - y)) <= 6 then return true end end
  return false
end
local function pick_goal()
  local owned = {}
  for k = 0, 3 do if r8(A.owned + k) == 1 then owned[#owned + 1] = k end end
  local r = math.random()
  if r < 0.30 then return rand_tile(0, function(x, y, t) return t == 0 and E.forbidden[y * 64 + x] and x ~= 7 end), "valley"
  elseif r < 0.65 then return rand_tile(0, function(x, y, t) return t == 0 and near_valley(x, y) end), "ring"
  elseif r < 0.85 then
    local i = math.random(0, 25)
    local c = r8(T.castle_cont + i)
    if r8(A.owned + c) == 1 then return {c = c, x = r8(T.town_x + i), y = r8(T.town_y + i), tag = i}, "town" end
  end
  local c = owned[math.random(#owned)]
  return rand_tile(c, function(x, y, t) return t == 0 end), "far"
end

local function stage_endurance()
  helper("gold 1000000 (boat rental)")
  if E.respawn then helper("monsters killed by a forced win are respawned 3-5 tiles from the hero (slot, x, y, map tile 0x11)") end
  mem:write_u32(A.gold, 1000000)
  if not E.valley then start_watch() end
  E.days0 = mem:read_u16(A.days)
  log("endurance", {weeks = END_WEEKS, days0 = E.days0, valley = #E.valley})
  E.continents = {}
  local why = "weeks"
  while true do
    local weeks = (E.days0 - math.min(mem:read_u16(A.days), E.days_min or 65535)) // 5
    if weeks >= END_WEEKS then break end
    -- the game ends at days 0 (EndGame): it then restarts with fresh days, which the days counter alone can no longer show
    if hit("Lost") > 0 or hit("EndGame") > 0 or mem:read_u16(A.days) == 0 then why = "days ran out (game over)"; break end
    if E.hang then why = "hang"; break end
    if frame > END_MAXFRAMES then why = "frame budget"; break end
    E.rounds = (E.rounds or 0) + 1
    mem:write_u32(A.gold, 1000000)
    if E.rounds % 7 == 0 then   -- every few rounds earn the next continent map (chest), so that the walks also cover the other continents
      local n = progress.maps and #progress.maps or 0
      if acquire_next_map() == nil then E.rounds = E.rounds + 0 end
      settle()
    end
    local g, kind = pick_goal()
    if g then
      g.plain = kind ~= "town"   -- stop 12 frames after the last tile: no overshoot into the King's castle gate (11,7) and the like
      local ok, gi = pcall(goto_goal, {g}, "endurance " .. kind)   -- a stuck dialog or blocked route is counted, the run goes on
      if not ok then log("round_error", {message = tostring(gi)}); E.errors = (E.errors or 0) + 1; release_all(); settle(60); gi = nil end
      if not gi then E.unreachable = (E.unreachable or 0) + 1 end
      if r8(A.ow) == 0 then settle(60) end
      E.continents[tostring(r8(A.cont))] = (E.continents[tostring(r8(A.cont))] or 0) + 1
    end
    if E.rounds % 10 == 0 then end_report("running") end
  end
  end_report(why)
  dump_ram("final.bin")
  snap("end")
end

-- selftest: poke a monster into the valley and confirm that the watcher flags it (the check CAN fail)
local function stage_selftest()
  if not E.valley then start_watch() end
  wait(5)
  local before = E.nviol
  local c
  for _, v in ipairs(E.valley) do local hx, hy = hero(); if v[1] ~= hx or v[2] ~= hy then c = v; break end end
  local ox, oy = r8(A.monsters), r8(0xFFF1EE)
  w8(A.monsters, c[1]); w8(0xFFF1EE, c[2])
  wait(3)
  local after = E.nviol
  w8(A.monsters, ox); w8(0xFFF1EE, oy)
  E.selftest = {before = before, after = after, poked = c, flagged = after > before}
  E.days0 = mem:read_u16(A.days)
  end_report("selftest")
end

local function run_stage()
  if STAGE == "endurance" then
    if os.getenv("KB_SELFTEST") then stage_selftest() else stage_endurance() end
    return
  end
  prepare()
  if STAGE == "1" then stage1()
  elseif STAGE == "boat" then stage_boat()
  elseif STAGE == "continent" then
    if sweep(0) then dump_ram("final.bin"); write_progress() end
  elseif STAGE == "full" then
    if sweep(nil) and dig_sceptre() then dump_ram("final.bin"); write_progress() end
  else error("stage " .. STAGE .. " not implemented yet") end
end

co = coroutine.create(function()
  local ok, err = pcall(function()
    setup_breakpoints()
    log("start", {stage = STAGE})
    boot()
    if ENDURANCE then start_watch(); math.randomseed(tonumber(os.getenv("KB_RSEED") or "1")) end
    run_stage()
  end)
  if not ok then
    release_all(); log("error", {message = tostring(err)}); progress.failures[#progress.failures + 1] = tostring(err)
    pcall(function() snap("error"); dump_ram("final.bin") end)
  end
  progress.done = true; write_progress(); evf:close(); io.stdout:flush()
  machine:exit()
end)
sub = emu.add_machine_frame_notifier(function()
  frame = frame + 1
  drain()
  if ENDURANCE then watch() end
  if coroutine.status(co) == "suspended" then
    local ok, err = coroutine.resume(co)
    if not ok then print("DRIVER ERROR: " .. tostring(err)); machine:exit() end
  end
end)
