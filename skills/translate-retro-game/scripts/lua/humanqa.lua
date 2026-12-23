-- Human QA backend for Mesen (SNES, GBA): after mesen_lib.lua and humanqa_core.lua (format there). States stay in
-- memory (createSavestate); the hotkey is a Mesen key name (default Page Down: Mesen binds every F-key).
local GBA = SYSTEM == "gba"
local ORDER = { "a", "b", "x", "y", "l", "r", "start", "select", "up", "down", "left", "right" }
local HOT = (HOTKEY or "PageDown"):gsub("^Page(%u)", "Page %1")  -- Mesen: "Page Down"
-- --testRunner has no keyboard (every key name is "invalid"): only REPORT_AT fires there
if not pcall(emu.isKeyPressed, HOT) then
  if LIVE then error("HOTKEY " .. HOT .. " is not a Mesen key name (try Page Down, Insert, Home, Pause, Scroll Lock)") end
  HOT = nil
end

HQ.start({
  ext = "mss",
  hint = HOT and ("press " .. HOT .. " to report") or nil,
  ring = function(_, cb) L.capture_state(cb) end,
  rewind = function(state, id) L.write_file(id .. ".rewind.mss", state) end,
  now = function(id, cb) L.capture_state(function(s) L.write_file(id .. ".now.mss", s); cb() end) end,
  key = function() return HOT and emu.isKeyPressed(HOT) end,
  save_ram = function()
    local mt = GBA and emu.memType.gbaSaveRam or emu.memType.snesSaveRam
    local n = emu.getMemorySize(mt)
    if n <= 0 then return nil end
    local t = {}
    for a = 0, n - 1 do t[#t + 1] = string.char(emu.read(a, mt)) end
    return table.concat(t), GBA and "sav" or "srm"
  end,
  notify = function(msg) emu.displayMessage("QA", msg) end,
})

-- Inputs the game saw, keyed by L.frame during the frame (the frame that ends with L.frame + 1). A state captured at
-- L.frame = r replays with inputs[r], inputs[r + 1]...: the order emu.py's driver feeds a route after --state-in.
local polled = -1
emu.addEventCallback(L.safe(function()
  if polled == L.frame then return end
  polled = L.frame
  local inp, on = emu.getInput(0), {}
  for _, k in ipairs(ORDER) do if inp[k] then on[#on + 1] = k end end
  HQ.input(L.frame, table.concat(on, "+"))
end), emu.eventType.inputPolled)
if HOT then emu.displayMessage("QA", "press " .. HOT .. " to report an issue") end
