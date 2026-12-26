-- Mesen2 / MesenCE (SNES, GBA) driver library. emu.py prepends globals: SYSTEM, OUT, ROOT, ERRFILE, ROUTE, FRAMES,
-- SHOT_EVERY, SHOTS, STATE_IN, STATE_OUT, STATE_EVERY, MASH, MASH_KEY. A user script (--script) is appended after
-- the driver and may use L.*.
L = { frame = 0 }
local gba = SYSTEM == "gba"
local snes, cpuMem = emu.cpuType.snes, emu.memType.snesMemory
if gba then snes, cpuMem = emu.cpuType.gba, emu.memType.gbaMemory end
local ALL = gba and 0x0FFFFFFF or 0xFFFFFF  -- whole bus; a GBA range ending at 0xFFFFFFFF never fires
-- Each run starts in a private OUT/_mesen copy; repo scripts open "../debug/x" relative to the Mesen folder itself
if MESEN_HOME then
  local function home(p) return (type(p) ~= "string" or p:match("^%a:") or p:match("^[/\\]")) and p or MESEN_HOME .. p end
  local df, lf, open, lines = dofile, loadfile, io.open, io.lines
  dofile = function(p) return df(home(p)) end
  loadfile = function(p, ...) return lf(home(p), ...) end
  io.open = function(p, ...) return open(home(p), ...) end
  io.lines = function(p, ...) return lines(home(p), ...) end
end

local logf = assert(io.open(OUT .. "log.txt", "w"))
function L.log(s) logf:write(tostring(s) .. "\n"); logf:flush() end
local function outpath(p) return (p:match("^%a:") or p:match("^/")) and p or OUT .. p end
function L.write_file(path, data) local f = assert(io.open(outpath(path), "wb")); f:write(data); f:close() end
function L.read_file(path) local f = assert(io.open(path, "rb")); local d = f:read("a"); f:close(); return d end
-- The frame the PPU just finished, as raw ARGB (.mraw; emu.py writes the PNG). takeScreenshot reads the video
-- decoder's async copy, a frame early or late at random, so two identical runs gave different shots.
function L.shot(name)
  name = name:gsub("%.png$", "") .. ".png"
  local b, sz = emu.getScreenBuffer(), emu.getScreenSize()
  local parts = { string.pack("<I2I2", sz.width, sz.height) }
  for i = 1, #b, 1024 do
    local j = math.min(i + 1023, #b)
    parts[#parts + 1] = string.pack("<" .. string.rep("I4", j - i + 1), table.unpack(b, i, j))
  end
  L.write_file(OUT .. name:gsub("%.png$", ".mraw"), table.concat(parts))
end
function L.finish(code) logf:flush(); emu.stop(code or 0) end  -- callbacks still fire until the stop lands
function L.fail(msg)
  local f = io.open(ERRFILE, "a"); f:write(tostring(msg) .. "\n"); f:close()
  if not LIVE then emu.stop(2) end  -- a person is playing: report the error (humanqa.py prints it), keep the game
end
-- Mesen swallows Lua errors and idles until timeout: wrap every callback so errors stop the run with exit 2.
-- Return values pass through: a read/write callback that returns a number replaces the value.
local function pass(ok, ...) if not ok then L.fail(...) return end return ... end
function L.safe(fn) return function(...) return pass(pcall(fn, ...)) end end
-- CPU address -> file offset, any SNES mapping (LoROM, HiROM, ExHiROM); GBA strips the ROM base.
function L.rom_off(a) return gba and (a & 0x1FFFFFF) or emu.convertAddress(a, cpuMem).address end
-- SNES ROM, WRAM, SRAM and I/O ranges are hooked on the memory itself, so every bank mirror fires: games run $C2
-- code through $82 or $02 and reach low WRAM and I/O from any system bank. Mesen hands the callback the CPU
-- address used ($82:0480 for $7E:0480); fn gets it back inside lo..hi. GBA: plain CPU addresses (ROM 0x08000000,
-- EWRAM 0x02000000, IWRAM 0x03000000).
local ABS = gba and {} or { [emu.memType.snesPrgRom] = true, [emu.memType.snesWorkRam] = true,
  [emu.memType.snesSaveRam] = true, [emu.memType.snesRegister] = true }
local function hook(kind, lo, hi, fn)
  local cb = L.safe(fn)
  local a, b = emu.convertAddress(lo, cpuMem), emu.convertAddress(hi, cpuMem)
  if a.address >= 0 and ABS[a.memType] and b.memType == a.memType and b.address - a.address == hi - lo then
    -- MesenCE passes the offset inside the memory type for these (ScriptingContext.cpp: absAddr.Address), not the
    -- CPU address: converting it again as a CPU address put ROM reads in another bank (an $84 range logged $82:824A
    -- for ROM offset 0x2024A). An address outside the offset range is taken as a CPU address (older builds).
    return emu.addMemoryCallback(function(x, v)
      local off = (x >= a.address and x <= b.address) and x or emu.convertAddress(x, cpuMem).address
      return cb(lo + off - a.address, v)
    end, kind, a.address, b.address, snes, a.memType)
  end
  return emu.addMemoryCallback(cb, kind, lo, hi, snes, cpuMem)
end
function L.on_exec(lo, hi, fn) return hook(emu.callbackType.exec, lo, hi, fn) end
function L.on_read(lo, hi, fn) return hook(emu.callbackType.read, lo, hi, fn) end   -- fn(addr, value)
function L.on_write(lo, hi, fn) return hook(emu.callbackType.write, lo, hi, fn) end -- fn(addr, value)
function L.pc()
  local s = emu.getState()
  if gba then return s["cpu.pipeline.execute.address"] end  -- r15 runs two instructions ahead
  return (s["cpu.k"] << 16) | s["cpu.pc"]
end
local function grab(mt, n)
  local t = {}
  for a = 0, n - 1 do t[#t + 1] = string.char(emu.read(a, mt)) end
  return table.concat(t)
end
-- SNES: <prefix>.vram.bin (64 KB), .pal.bin (CGRAM 512 B), .oam.bin (544 B), .ppu.txt (PPU registers: BG mode,
-- layer tilemap/chr addresses). GBA: .vram.bin (96 KB), .pal.bin (1 KB), .oam.bin (1 KB), .io.bin (0x04000000,
-- 1 KB: DISPCNT, BGxCNT...). A relative prefix lands in --out.
function L.dump_ppu(prefix)
  prefix = prefix or "ppu"
  if gba then
    L.write_file(prefix .. ".vram.bin", grab(emu.memType.gbaVideoRam, 0x18000))
    L.write_file(prefix .. ".pal.bin", grab(emu.memType.gbaPaletteRam, 0x400))
    L.write_file(prefix .. ".oam.bin", grab(emu.memType.gbaSpriteRam, 0x400))
    local t = {}
    for a = 0x04000000, 0x040003FF do t[#t + 1] = string.char(emu.read(a, cpuMem)) end
    L.write_file(prefix .. ".io.bin", table.concat(t))
    return
  end
  L.write_file(prefix .. ".vram.bin", grab(emu.memType.snesVideoRam, 0x10000))
  L.write_file(prefix .. ".pal.bin", grab(emu.memType.snesCgRam, 0x200))
  L.write_file(prefix .. ".oam.bin", grab(emu.memType.snesSpriteRam, 0x220))
  local s, keys = emu.getState(), {}
  for k, v in pairs(s) do if k:find("^ppu") then keys[#keys + 1] = k .. "=" .. tostring(v) end end
  table.sort(keys)
  L.write_file(prefix .. ".ppu.txt", table.concat(keys, "\n") .. "\n")
end
function L.dump_ram(path)  -- SNES WRAM $7E0000-$7FFFFF; GBA EWRAM (256 KB) then IWRAM (32 KB)
  if gba then
    L.write_file(path, grab(emu.memType.gbaExtWorkRam, 0x40000) .. grab(emu.memType.gbaIntWorkRam, 0x8000))
  else
    L.write_file(path, grab(emu.memType.snesWorkRam, 0x20000))
  end
end

-- Savestates only work inside an exec callback: queue jobs, run them on the next instruction.
local jobs, execId = {}, nil
local function service()
  local job = table.remove(jobs, 1)
  if not job then return end
  if job.op == "save" then L.write_file(job.path, emu.createSavestate())
  elseif job.op == "mem" then job.fn(emu.createSavestate())
  else emu.loadSavestate(L.read_file(job.path)) end
  if #jobs == 0 then
    emu.removeMemoryCallback(execId, emu.callbackType.exec, 0, ALL, snes, cpuMem)
    execId = nil
  end
  if job.done then job.done() end
end
local function schedule(job)
  jobs[#jobs + 1] = job
  if not execId then execId = L.on_exec(0, ALL, service) end
end
function L.save_state(path, done) schedule({ op = "save", path = path, done = done }) end
function L.load_state(path, done) schedule({ op = "load", path = path, done = done }) end
function L.capture_state(fn) schedule({ op = "mem", fn = fn }) end  -- fn(state bytes), kept in memory

-- Input queue: {buttons, frames}. spec "-" (nothing) or "a+start+up".
local queue = {}
function L.press(spec, frames)
  local b = {}
  if spec ~= "-" then for name in spec:gmatch("[^+]+") do b[name] = true end end
  queue[#queue + 1] = { buttons = b, frames = frames }
end
function L.load_route(path)
  for line in io.lines(path) do
    local l = line:gsub("#.*", ""):match("^%s*(.-)%s*$")
    if l ~= "" then
      local n, spec = l:match("^(%d+)%s+(%S+)$")
      if not n then error("bad route line: " .. line) end
      L.press(spec, tonumber(n))
    end
  end
end
function L.route_done() return #queue == 0 end
-- --mash gaps cycle MASH..MASH+3 frames: a fixed period stayed out of phase with a prompt that samples input every
-- 10 frames and missed every press (tybo, --mash 30).
local mashAt, mashN = -math.huge, 0
local function mashing(n)
  if n - mashAt >= MASH + mashN % 4 then mashAt, mashN = n, mashN + 1 end
  return n - mashAt < (MASH_HOLD or 6)
end
emu.addEventCallback(L.safe(function()
  local q = queue[1]
  if q then emu.setInput(q.buttons, 0)
  elseif (MASH or 0) > 0 and mashing(L.frame) then emu.setInput({ [MASH_KEY or "a"] = true }, 0) end
end), emu.eventType.inputPolled)

local frameFns = {}
function L.on_frame(fn) frameFns[#frameFns + 1] = fn end
function L.stop() L.stopped = true end  -- the driver ends the run (final shot, STATE_OUT) at its next frame check
emu.addEventCallback(L.safe(function()
  L.frame = L.frame + 1
  local q = queue[1]
  if q then q.frames = q.frames - 1; if q.frames <= 0 then table.remove(queue, 1) end end
  for _, fn in ipairs(frameFns) do fn(L.frame) end
end), emu.eventType.endFrame)

-- Driver: optional state load, play ROUTE, screenshots, stop at FRAMES (or when the route ends), optional state save.
local shotset = {}
for _, f in ipairs(SHOTS or {}) do shotset[f] = true end
local function begin()
  if ROUTE then L.load_route(ROUTE) end
  local start, ending = L.frame, false
  L.on_frame(function(f)
    local n = f - start
    if ((SHOT_EVERY or 0) > 0 and n % SHOT_EVERY == 0) or shotset[n] then L.shot(string.format("f%06d.png", n)) end
    if (STATE_EVERY or 0) > 0 and n > 0 and n % STATE_EVERY == 0 then L.save_state(string.format("%ss%06d.mss", OUT, n)) end
    local stop = L.stopped or FRAMES and n >= FRAMES or (not FRAMES and L.route_done())
    if stop and not ending then
      ending = true
      L.shot("final.png")
      L.log("final frame " .. n)
      if STATE_OUT then L.save_state(STATE_OUT, function() L.finish(0) end) else L.finish(0) end
    end
  end)
end
if LIVE then  -- humanqa.py: a person plays in the GUI; no route, no stop, the appended script does the rest
  if STATE_IN then L.load_state(STATE_IN) end
elseif STATE_IN then L.load_state(STATE_IN, begin) else begin() end
