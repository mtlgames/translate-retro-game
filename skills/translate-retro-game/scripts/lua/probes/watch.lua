-- Who reads or writes an address range? Logs one line per PC and burst (frames in a row with hits): frame, pc,
-- address, the hook's extra args.
--   emu.py ... --script probes/watch.lua --var WATCH_LO=0x7E1000 [--var WATCH_HI=0x7E10FF] [--var WATCH_MODE='"read"']
--              [--var FROM=600 --var TO=900] [--var SPAN=1]
-- SPAN=1: log the lowest and highest address each PC touches ("span pc=.. lo=.. hi=.."), re-logged at the end of a
-- frame whenever it widens; the last line per PC is its full range. A copy loop then shows the range it covers,
-- not just its first byte.
-- All emulators (PS1 needs --debugger). SNES catches every bank mirror; addr is reported inside WATCH_LO..HI.
local lo = assert(WATCH_LO, "set --var WATCH_LO=0x...")
local hi, mode, from, to = WATCH_HI or lo, WATCH_MODE or "write", FROM or 0, TO or math.huge
local last, span, dirty = {}, {}, {}  -- last: pc -> last frame it hit
local function hit(addr, ...)
  if L.frame < from or L.frame > to then return end
  local pc = L.pc()
  if SPAN then
    addr = addr or 0
    local s = span[pc]
    if not s then span[pc] = {lo = addr, hi = addr}; dirty[pc] = true
    elseif addr < s.lo then s.lo = addr; dirty[pc] = true
    elseif addr > s.hi then s.hi = addr; dirty[pc] = true end
    return
  end
  local prev = last[pc]  -- log again after a frame without hits: a decompressor rewriting the buffer later shows
  last[pc] = L.frame
  if prev and L.frame - prev <= 1 then return end
  local extra = {}
  for i = 1, select("#", ...) do extra[#extra + 1] = tostring((select(i, ...))) end
  L.log(string.format("f%d %s pc=%08X addr=%08X %s", L.frame, mode, pc, addr or 0, table.concat(extra, " ")))
end
if mode == "read" then L.on_read(lo, hi, hit) else L.on_write(lo, hi, hit) end
if SPAN then
  L.on_frame(function(f)
    for pc in pairs(dirty) do
      local s = span[pc]
      L.log(string.format("f%d %s span pc=%08X lo=%08X hi=%08X", f, mode, pc, s.lo, s.hi))
    end
    dirty = {}
  end)
end
