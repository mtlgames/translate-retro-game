-- PCSX2 QA fork (pcsx2-headless, PS2) driver library, Lua 5.4.
-- emu.py prepends globals: OUT, ROOT, ERRFILE, ROUTE_STEPS, FRAMES, SHOT_EVERY, SHOTS, STATE_IN, STATE_OUT,
-- STATE_EVERY, MASH, MASH_KEY, MASH_HOLD, SYSTEM, DEBUGGER, and passes this file with --lua.
-- A user script (--script) is appended after the driver and may use L.* and pcsx2.*.
L = { frame = 0 }

local logf = assert(io.open(OUT .. "log.txt", "wb"))
local quitting = false

function L.log(s)
  if not quitting then
    logf:write(tostring(s) .. "\n")
    logf:flush()
  end
end

local function outpath(p)
  return (p:match("^%a:") or p:match("^/")) and p or (OUT .. p)
end

function L.shot(name)
  name = name:gsub("%.png$", "") .. ".png"
  if not pcsx2.screenshot(outpath(name)) then
    error("can't write " .. outpath(name), 0)
  end
end

function L.finish(code)
  if not quitting then
    quitting = true
    logf:close()
    pcsx2.quit(code or 0)
  end
end

function L.fail(msg)
  local f = io.open(ERRFILE, "wb")
  if f then
    f:write(tostring(msg) .. "\n")
    f:close()
  end
  if not LIVE then L.finish(2) end  -- a person is playing: report it (humanqa.py prints it), keep the game
end

function L.safe(fn)
  return function(...)
    local ok, e = pcall(fn, ...)
    if not ok then L.fail(e) end
  end
end

-- Breakpoints & memory watchpoints fire directly under the EE/IOP dynarec (no --debugger penalty).
function L.on_exec(addr, fn, cpu)
  pcsx2.on_exec(addr, L.safe(fn), cpu)
end

function L.on_read(lo, hi, fn, cpu)
  pcsx2.on_read(lo, hi, L.safe(fn), cpu)
end

function L.on_write(lo, hi, fn, cpu)
  pcsx2.on_write(lo, hi, L.safe(fn), cpu)
end

function L.pc(cpu)
  return pcsx2.pc(cpu)
end

function L.save_state(path)
  pcsx2.save_state(outpath(path))
end

function L.load_state(path)
  pcsx2.load_state(outpath(path))
end

function L.write_file(path, data)
  local f = assert(io.open(outpath(path), "wb"))
  f:write(data)
  f:close()
end

-- <prefix>.vram.bin: GS local memory (4 MB).
function L.dump_ppu(prefix)
  pcsx2.dump_vram(outpath((prefix or "ppu") .. ".vram.bin"))
end

-- 32 MB EE main RAM.
function L.dump_ram(path)
  pcsx2.dump_ram(outpath(path))
end

local queue = {}
function L.press(spec, frames)
  queue[#queue + 1] = { spec = spec, frames = frames }
end

function L.route_done()
  return #queue == 0
end

for _, s in ipairs(ROUTE_STEPS or {}) do
  L.press(s[2], s[1])
end

local mashAt, mashN = -math.huge, 0
local function mashing(n)
  if n - mashAt >= MASH + mashN % 4 then
    mashAt, mashN = n, mashN + 1
  end
  return n - mashAt < (MASH_HOLD or 6)
end

local frameFns = {}
function L.on_frame(fn)
  frameFns[#frameFns + 1] = fn
end

local stopNow = false
function L.stop()
  stopNow = true
end

local shotset = {}
for _, f in ipairs(SHOTS or {}) do
  shotset[f] = true
end

local stateLoaded = false

pcsx2.on_frame(L.safe(function()
  if quitting then return end
  if not stateLoaded and STATE_IN then
    stateLoaded = true
    pcsx2.load_state(STATE_IN)
  end
  L.frame = L.frame + 1
  local n = L.frame
  local q = queue[1]
  if LIVE then  -- humanqa.py: the player's own pad (pcsx2-headless --play), never overridden
  elseif q then
    pcsx2.set_input(q.spec)
    q.frames = q.frames - 1
    if q.frames <= 0 then table.remove(queue, 1) end
  elseif (MASH or 0) > 0 and mashing(n) then
    pcsx2.set_input(MASH_KEY or "cross")
  else
    pcsx2.set_input("-")
  end

  if ((SHOT_EVERY or 0) > 0 and n % SHOT_EVERY == 0) or shotset[n] then
    L.shot(string.format("f%06d.png", n))
  end
  if (STATE_EVERY or 0) > 0 and n % STATE_EVERY == 0 then
    L.save_state(string.format("%ss%06d.p2s", OUT, n))
  end

  for _, fn in ipairs(frameFns) do
    fn(n)
  end

  if quitting or LIVE then return end  -- LIVE: the player ends the session by closing the window
  if stopNow or (FRAMES and n >= FRAMES) or (not FRAMES and L.route_done()) then
    L.shot("final.png")
    L.log("final frame " .. n)
    if STATE_OUT then L.save_state(STATE_OUT) end
    L.finish(0)
  end
end))
