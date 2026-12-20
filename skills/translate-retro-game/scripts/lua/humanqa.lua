-- Human QA (Mesen, SNES): appended after mesen_lib.lua by humanqa.py with LIVE = true while a person plays in the GUI.
-- Press HOTKEY (default Insert; Mesen binds every F-key) to file a report. OUT gets, per report <id>:
--   <id>.mraw         the frame on screen at the press (humanqa.py writes the PNG)
--   <id>.now.mss      savestate at the press
--   <id>.rewind.mss   savestate from at least MIN_BACK frames earlier (ring of in-memory states, one per RING_EVERY)
--   <id>.route.txt    the inputs from the rewind state to the press, emu.py route format: --state-in rewind --route
--                     replays to the press on any build
--   <id>.text.txt     "TEXT <hex addr> f<frame>" for each address in QA_RANGES (and each TEXT line a project hook logs)
--                     read in the last TEXT_BACK frames, newest first
--   <id>.srm          battery RAM at the press (a state from an old build can hold stale text pointers; the save
--                     can't)
--   <id>.json         written last: the signal humanqa.py waits for
local HOT = HOTKEY or "Insert"
local EVERY, KEEP, BACK = RING_EVERY or 300, RING_KEEP or 6, MIN_BACK or 120
local TBACK = TEXT_BACK or 3600
local ORDER = { "a", "b", "x", "y", "l", "r", "start", "select", "up", "down", "left", "right" }

local ring, inputs, textLast = {}, {}, {}
local polled, was, busy = -1, false, false

-- Inputs the game saw, keyed by L.frame during the frame (the frame that ends with L.frame + 1). A state captured at
-- L.frame = r replays with inputs[r], inputs[r + 1]...: the same order emu.py's driver feeds a route after --state-in.
emu.addEventCallback(L.safe(function()
  if polled == L.frame then return end
  polled = L.frame
  local inp, on = emu.getInput(0), {}
  for _, k in ipairs(ORDER) do if inp[k] then on[#on + 1] = k end end
  inputs[L.frame] = #on > 0 and table.concat(on, "+") or nil
end), emu.eventType.inputPolled)

local log0 = L.log
-- First read of each address this session also goes to log.txt as textcover.py reads it ("TEXT <hex> f<frame>"):
-- the Orca tab's coverage counts what people have seen across sessions.
local function note_text(addr)
  if not textLast[addr] then log0(string.format("TEXT %X f%d", addr, L.frame)) end
  textLast[addr] = L.frame
end
L.text = note_text  -- a project text hook (compressed or RAM-buffered text) may call L.text(id) directly
function L.log(s)  -- probes and project hooks log "TEXT <hex>": keep the recency, not the line
  local a = tostring(s):match("^TEXT (%x+)")
  if a then note_text(tonumber(a, 16)) else log0(s) end
end
for lo, hi in string.gmatch(QA_RANGES or "", "(%x+)-(%x+)") do L.on_read(tonumber(lo, 16), tonumber(hi, 16), note_text) end

local function route(from, to)  -- inputs[from .. to - 1], run-length encoded
  local out, cur, n = {}, nil, 0
  for f = from, to - 1 do
    local s = inputs[f] or "-"
    if s == cur then n = n + 1 else
      if cur then out[#out + 1] = n .. " " .. cur end
      cur, n = s, 1
    end
  end
  if cur then out[#out + 1] = n .. " " .. cur end
  return table.concat(out, "\n") .. "\n"
end

local function sram()
  local mt = emu.memType.snesSaveRam
  local n = emu.getMemorySize(mt)
  if n <= 0 then return nil end
  local t = {}
  for a = 0, n - 1 do t[#t + 1] = string.char(emu.read(a, mt)) end
  return table.concat(t)
end

local function report(p)
  busy = true
  local id = string.format("%s_f%07d", SESSION or "s", p)
  L.shot(id .. ".png")
  local rw
  for i = #ring, 1, -1 do if ring[i].frame <= p - BACK then rw = ring[i]; break end end
  rw = rw or ring[1]
  local texts = {}
  for a, f in pairs(textLast) do if p - f <= TBACK then texts[#texts + 1] = { a, f } end end
  table.sort(texts, function(x, y) return x[2] > y[2] or (x[2] == y[2] and x[1] < y[1]) end)
  local lines = {}
  for i = 1, math.min(#texts, 4000) do lines[i] = string.format("TEXT %X f%d", texts[i][1], texts[i][2]) end
  L.capture_state(function(now)
    L.write_file(id .. ".now.mss", now)
    if rw then
      L.write_file(id .. ".rewind.mss", rw.state)
      L.write_file(id .. ".route.txt", route(rw.frame, p))
    end
    L.write_file(id .. ".text.txt", table.concat(lines, "\n") .. "\n")
    local s = sram()
    if s then L.write_file(id .. ".srm", s) end
    L.write_file(id .. ".json", string.format('{"id": "%s", "frame": %d, "rewind_frame": %s, "rom": "%s"}\n',
      id, p, rw and rw.frame or "null", ((emu.getRomInfo() or {}).name or ""):gsub('[\\"]', "")))
    emu.displayMessage("QA", "report saved: " .. id)
    busy = false
  end)
end

L.on_frame(function(f)
  if f % EVERY == 0 then
    L.capture_state(function(s)
      ring[#ring + 1] = { frame = L.frame, state = s }
      while #ring > KEEP do table.remove(ring, 1) end
      for k in pairs(inputs) do if k < ring[1].frame then inputs[k] = nil end end
    end)
  end
  local down = (HOT and emu.isKeyPressed(HOT)) or (REPORT_AT and REPORT_AT[f])  -- REPORT_AT {[frame]=true}: tests
  if down and not was and not busy then report(f) end
  was = down
end)
-- --testRunner has no keyboard (every key name is "invalid"): only REPORT_AT fires there
if not pcall(emu.isKeyPressed, HOT) then
  if LIVE then error("HOTKEY " .. HOT .. " is not a Mesen key name (try Insert, Home, Pause, Scroll Lock)") end
  HOT = nil
end
L.log("humanqa ready: " .. (HOT and ("press " .. HOT .. " to report") or "no keyboard, REPORT_AT only"))
if HOT then emu.displayMessage("QA", "press " .. HOT .. " to report an issue") end
