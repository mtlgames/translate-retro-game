-- Human QA backend for PCSX-Redux (PS1): after pcsx_lib.lua and humanqa_core.lua (format there). Ring states are
-- files in RINGDIR (humanqa.py copies the chosen one); the report trigger is a small "Human QA" ImGui window with a
-- button, plus HOTKEY (default PageDown) in the game window.
local BT = PCSX.CONSTS.PAD.BUTTON
local KEYS = { { "cross", BT.CROSS }, { "circle", BT.CIRCLE }, { "square", BT.SQUARE }, { "triangle", BT.TRIANGLE },
               { "l1", BT.L1 }, { "r1", BT.R1 }, { "l2", BT.L2 }, { "r2", BT.R2 }, { "start", BT.START },
               { "select", BT.SELECT }, { "up", BT.UP }, { "down", BT.DOWN }, { "left", BT.LEFT }, { "right", BT.RIGHT } }
local pad = PCSX.SIO0.slots[1].pads[1]
local function pressed()
  local p = {}
  for _, k in ipairs(KEYS) do if pad.getButton(k[2]) then p[#p + 1] = k[1] end end
  return table.concat(p, "+")
end
local function save(path) local f = Support.File.open(path, "TRUNCATE"); f:writeMoveSlice(PCSX.createSaveState()); f:close() end

local clicked = false
-- The hotkey: PCSX's "Keyboard" Lua event (SDL scancodes; its imgui binding has no IsKeyDown/IsKeyPressed).
local SCAN = { insert = 73, pause = 72, home = 74, pageup = 75, delete = 76, ["end"] = 77, pagedown = 78 }
for i = 1, 12 do SCAN["f" .. i] = 57 + i end
local hot = (HOTKEY or "PageDown"):lower():gsub(" ", "")
local HOTSCAN = SCAN[hot] or tonumber(hot) or error("HOTKEY " .. hot .. ": use PageDown, Insert, Home, Pause, F1-F12 or an SDL scancode", 0)
local status = "press Report (or " .. (HOTKEY or "PageDown") .. ") on anything wrong"
HQ_KEY_LISTENER = PCSX.Events.createEventListener("Keyboard", function(ev)  -- global: a dropped listener is collected
  if ev.scancode == HOTSCAN and ev.action == 1 then clicked = true end
end)
-- Drawn by PCSX-Redux every UI frame. pcall: a binding difference must not take the game down with it.
function DrawImguiFrame()
  pcall(function()
    -- ImGuiCond_Appearing: once per session (imgui.ini keeps the size from any earlier run, a 1024x512 default)
    imgui.SetNextWindowSize(320, 70, 8)
    if imgui.Begin("Human QA") then
      if imgui.Button("Report issue") then clicked = true end
      imgui.TextUnformatted(status)
    end
    imgui.End()
  end)
end

-- Pad as read at vsync n: what was held during the frame that just ended. INPUT_SHIFT aligns it with the frame
-- emu.py's driver applies a route step to after --state-in. -1 measured on gekka_en.cue: menu presses replay exact.
L.on_frame(function(n) HQ.input(n + (INPUT_SHIFT or -1), pressed()) end)

HQ.start({
  ext = "sstate",
  -- the frame shot at vsync p is the one emu.py's replay shows after p - rewind + 1 frames: measured on gekka_en.cue,
  -- a 60 Hz camera pan (five reports at different frames all matched only at +1)
  shot_lag = SHOT_LAG or 1,
  hint = "Report button in the Human QA window (or " .. (HOTKEY or "PageDown") .. ")",
  ring = function(s, cb)
    local path = string.format("%sring%d.sstate", RINGDIR, s)
    save(path)
    cb(path)
  end,
  rewind = function(path) return path end,
  now = function(id, cb) save(OUT .. id .. ".now.sstate"); cb() end,
  key = function() local c = clicked; clicked = false; return c end,
  save_ram = function() return nil end,  -- humanqa.py copies the session's memory card
  notify = function(msg) status = msg end,
})
