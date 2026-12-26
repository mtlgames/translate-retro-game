-- PCSX-Redux (PS1) driver library, LuaJIT. emu.py prepends globals: OUT, ERRFILE, ROUTE_STEPS, FRAMES, SHOT_EVERY,
-- SHOTS, STATE_IN, STATE_OUT, MASH, MASH_KEY, and passes this file with -dofile. A user script (--script) is
-- appended after the driver and may use L.*. Screenshots are written as .psx (5-byte header + raw 16/24-bit
-- pixels); emu.py converts them to PNG. Files go through Support.File (PCSX-Redux's own file API).
L = { frame = 0 }

-- QA runs: no audio, and no SPU-paced speed limit (Speed 0 = unbounded; 8x had runs waiting on the audio device).
-- The QA fork's -headless has no audio device at all.
-- Not LIVE: humanqa.py's sessions are a person playing at real speed with sound.
if not LIVE then pcall(function() PCSX.settings.spu.Mute = true; PCSX.settings.spu.Speed = 0 end) end

local logf = Support.File.open(OUT .. "log.txt", "TRUNCATE")
local quitting = false
function L.log(s) if not quitting then logf:write(tostring(s) .. "\n") end end  -- hooks can fire after quit
function L.shot(name)
  name = name:gsub("%.png$", "") .. ".png"
  -- the QA fork writes the PNG itself (same pixels as emu.py's .psx conversion, a fraction of the CPU).
  -- Not LIVE: fork qa-1 leaves that file open, its last 4 KB unwritten until the emulator exits; a QA run exits
  -- before anyone reads it, a play session doesn't (humanqa.py filed truncated shots).
  if PCSX.GPU.writeScreenShotPNG and not LIVE then
    if not PCSX.GPU.writeScreenShotPNG(OUT .. name) then error("can't write " .. OUT .. name, 0) end
    return
  end
  local s = PCSX.GPU.takeScreenShot()
  local f = Support.File.open(OUT .. (name:gsub("%.png$", ".psx")), "TRUNCATE")
  f:write(string.char(s.width % 256, math.floor(s.width / 256), s.height % 256, math.floor(s.height / 256),
                      tonumber(s.bpp)))
  f:write(s.data); f:close()
end
function L.finish(code) if not quitting then quitting = true; logf:close(); PCSX.quit(code or 0) end end
function L.fail(msg)
  local f = Support.File.open(ERRFILE, "TRUNCATE"); f:write(tostring(msg) .. "\n"); f:close()
  if not LIVE then L.finish(2) end  -- a person is playing: report it (humanqa.py prints it), keep the game
end
-- Errors inside event listeners only reach the log: wrap every callback so errors exit 2.
function L.safe(fn) return function(...) local ok, e = pcall(fn, ...); if not ok then L.fail(e) end end end
-- A game exception pauses PCSX-Redux with no UI: vsync stops and the run would end in a silent timeout. Breakpoint
-- hits pause too, so under --debugger only a pause flagged as an exception fails the run.
PAUSED = PCSX.Events.createEventListener("ExecutionFlow::Pause", function(ev)
  if not quitting and not LIVE and (not DEBUGGER or (ev and ev.exception)) then  -- LIVE: the player paused
    L.fail(string.format("emulator paused at frame %d, pc %08X (a game exception?)", L.frame, PCSX.getRegisters().pc % 2^32))
  end
end)
-- Breakpoints need emu.py --debugger (stock: the interpreter; the QA fork: the dynarec). Keep the returned objects
-- alive. The invoker resumes the emulator (a hit pauses it) and returns true to keep the breakpoint: false removes it
-- after one hit (tested: a hook on 0x80000080 fired once in 400 frames with false, 1102 times with true).
local bps = {}
local function bp(addr, kind, width, fn)
  if not DEBUGGER then error("L.on_exec/on_read/on_write require emu.py --debugger", 0) end
  if kind == "Exec" and L.frame > 0 then error("Register PCSX exec hooks at script load, before L.on_frame runs", 0) end
  local cb = L.safe(fn)
  bps[#bps + 1] = PCSX.addBreakpoint(addr, kind, width, "emu.py",
                                     function(...) cb(...); PCSX.resumeEmulator(); return true end)
end
function L.on_exec(addr, fn) bp(addr, "Exec", 4, fn) end
function L.on_read(lo, hi, fn) bp(lo, "Read", hi - lo + 1, fn) end   -- fn(addr, width, cause)
function L.on_write(lo, hi, fn) bp(lo, "Write", hi - lo + 1, fn) end
function L.pc() return PCSX.getRegisters().pc end
function L.save_state(path)
  local f = Support.File.open(path, "TRUNCATE"); f:writeMoveSlice(PCSX.createSaveState()); f:close()
end
local function outpath(p) return (p:match("^%a:") or p:match("^/")) and p or OUT .. p end
function L.write_file(path, data) local f = Support.File.open(outpath(path), "TRUNCATE"); f:write(data); f:close() end
-- <prefix>.vram.bin: GPU VRAM, 1 MB = 1024x512 16-bit pixels; CLUTs (palettes) live inside it. PS1 has no OAM.
-- A relative prefix lands in --out.
-- getVRAM() is 2 MB on nightly 32338 (2nd MB 0xFF filler): keep the real 1 MB
function L.dump_ppu(prefix) L.write_file((prefix or "ppu") .. ".vram.bin", tostring(PCSX.GPU.getVRAM()):sub(1, 0x100000)) end
function L.dump_ram(path) L.write_file(path, require("ffi").string(PCSX.getMemPtr(), 0x200000)) end -- 2 MB main RAM

local B = PCSX.CONSTS.PAD.BUTTON
local KEYS = { cross = B.CROSS, circle = B.CIRCLE, square = B.SQUARE, triangle = B.TRIANGLE, l1 = B.L1, r1 = B.R1,
               l2 = B.L2, r2 = B.R2, start = B.START, select = B.SELECT, up = B.UP, down = B.DOWN, left = B.LEFT,
               right = B.RIGHT }
local function parse(spec)
  local p = {}
  if spec ~= "-" then
    for name in spec:gmatch("[^+]+") do p[KEYS[name:lower()] or error("unknown PS1 key: " .. name)] = true end
  end
  return p
end

local queue = {}
function L.press(spec, frames) queue[#queue + 1] = { p = parse(spec), frames = frames } end
function L.route_done() return #queue == 0 end
for _, s in ipairs(ROUTE_STEPS or {}) do L.press(s[2], s[1]) end
local mashAt, mashN = -math.huge, 0  -- gaps cycle MASH..MASH+3: a fixed period can alias with the game's input poll
local function mashing(n)
  if n - mashAt >= MASH + mashN % 4 then mashAt, mashN = n, mashN + 1 end
  return n - mashAt < (MASH_HOLD or 6)
end

local pad = PCSX.SIO0.slots[1].pads[1]
local held = {}
local function apply(p)
  for _, b in pairs(KEYS) do
    if p[b] and not held[b] then pad.setOverride(b) elseif held[b] and not p[b] then pad.clearOverride(b) end
  end
  held = p
end

local frameFns = {}
function L.on_frame(fn) frameFns[#frameFns + 1] = fn end
local stopNow = false
function L.stop() stopNow = true end  -- end the run normally (final shot, STATE_OUT) at this frame, route left unplayed

local shotset = {}
for _, f in ipairs(SHOTS or {}) do shotset[f] = true end
local NONE = {}
local mashPad = (MASH or 0) > 0 and parse(MASH_KEY or "cross") or NONE
VSYNC = PCSX.Events.createEventListener("GPU::Vsync", L.safe(function()
  if quitting then return end
  if L.frame == 0 and STATE_IN then PCSX.loadSaveState(Support.File.open(STATE_IN)) end
  L.frame = L.frame + 1
  local n = L.frame
  local q = queue[1]
  if q then
    apply(q.p)
    q.frames = q.frames - 1
    if q.frames <= 0 then table.remove(queue, 1) end
  elseif (MASH or 0) > 0 and mashing(n) then apply(mashPad)
  else apply(NONE) end
  if ((SHOT_EVERY or 0) > 0 and n % SHOT_EVERY == 0) or shotset[n] then L.shot(string.format("f%06d.png", n)) end
  if (STATE_EVERY or 0) > 0 and n % STATE_EVERY == 0 then L.save_state(string.format("%ss%06d.sstate", OUT, n)) end
  for _, fn in ipairs(frameFns) do fn(n) end
  if quitting or LIVE then return end  -- LIVE (humanqa.py): the player ends the session by closing the window
  if stopNow or FRAMES and n >= FRAMES or (not FRAMES and L.route_done()) then
    L.shot("final.png")
    L.log("final frame " .. n)
    if STATE_OUT then L.save_state(STATE_OUT) end
    L.finish(0)
  end
end))
