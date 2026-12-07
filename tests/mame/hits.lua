-- Function-hit logger: which code addresses executed, per feature tag.
-- Needs MAME's debugger enabled without any UI: pass `-debug -debugger none` as extra args of tools/mame-headless.sh
-- (video stays the SDL dummy driver, so no window opens). Load with KB_EXTRA=tests/mame/hits.lua (before the harness). Env:
--   KB_TRACE_NAME   output name -> build/trace/NAME.hits.tsv (default "trace")
--   KB_HITS_FILE    optional file with extra addresses to watch: one per line, "HEXADDR [name]" ('#' comments)
--   KB_HITS_NONE=1  watch only KB_HITS_FILE (default: every function start of build/disasm/functions.txt too)
-- Each breakpoint logs once and disables itself (cheap on hot loops); every tag change re-enables all of them, so a
-- function appears once per tag in which it ran. Rows: tag, frame (harness frame in which the hit was noticed), address, name.
-- Reads _G.KB_TAG / _G.KB_FRAME from the harness; the harness calls _G.KB_ON_TAG() before it changes the tag.
local dbg = manager.machine.debugger
local cpu = manager.machine.devices[":maincpu"]
local name = os.getenv("KB_TRACE_NAME") or "trace"
if not dbg then
  print("HITS-ERROR no debugger: run MAME with -debug -debugger none")
  return
end

local watch = {}   -- {addr, name}

local function load_functions(path)
  local f = io.open(path, "r")
  if not f then return end
  for line in f:lines() do
    local first, fname = line:match("^(%x+)%-%x+%s+(%S+)")
    if first then watch[#watch + 1] = {tonumber(first, 16), fname} end
  end
  f:close()
end

local function load_extra(path)
  local f = io.open(path, "r")
  if not f then return end
  for line in f:lines() do
    line = line:gsub("#.*", "")
    local a, n = line:match("^%s*(%x+)%s*(%S*)")
    if a then watch[#watch + 1] = {tonumber(a, 16), n ~= "" and n or string.format("x%s", a)} end
  end
  f:close()
end

if os.getenv("KB_HITS_NONE") ~= "1" then load_functions("../disasm/functions.txt") end
if os.getenv("KB_HITS_FILE") then load_extra(os.getenv("KB_HITS_FILE")) end

local names = {}
for n, w in ipairs(watch) do
  names[w[1]] = w[2]
  -- the action needs its own breakpoint number; numbers are handed out 1, 2, 3 ... in order
  local idx = cpu.debug:bpset(w[1], "", string.format('printf "H,%06X"; bpdisable %X; g', w[1], n))
  if idx ~= n then print("HITS-ERROR breakpoint number " .. tostring(idx) .. " expected " .. n); return end
end

local rows = {}        -- {tag, frame, addr}
local seen_total = {}  -- addr -> true over the whole run
local read_upto = 0

local function drain()
  local log = dbg.consolelog
  for i = read_upto + 1, #log do
    local a = log[i]:match("^H,(%x+)")
    if a then
      local addr = tonumber(a, 16)
      rows[#rows + 1] = {_G.KB_TAG, _G.KB_FRAME, addr}
      seen_total[addr] = true
    end
  end
  read_upto = #log
end

_G.KB_ON_TAG = function()
  drain()
  dbg:command("bpenable")
  read_upto = #dbg.consolelog
end

frame_sub = emu.add_machine_frame_notifier(drain)

local function finish()
  drain()
  local f = assert(io.open((os.getenv("KB_TRACE_DIR") or "../trace") .. "/" .. name .. ".hits.tsv", "w"))
  f:write("tag\tframe\taddr\tname\n")
  for _, r in ipairs(rows) do
    f:write(string.format("%s\t%d\t%06X\t%s\n", r[1], r[2], r[3], names[r[3]] or "?"))
  end
  f:close()
  local total = 0
  for _ in pairs(seen_total) do total = total + 1 end
  print(string.format("HITS %s: %d of %d watched addresses ran, %d tag/function rows -> build/trace/%s.hits.tsv",
    name, total, #watch, #rows, name))
end
stop_sub2 = emu.add_machine_stop_notifier(finish)
if _G.KB_FINISH_CBS then table.insert(_G.KB_FINISH_CBS, finish) end

dbg:command("go")   -- with -debug the machine starts stopped
