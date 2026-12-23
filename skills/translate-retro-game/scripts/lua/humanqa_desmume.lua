-- Human QA backend for the DeSmuME QA fork (NDS): after desmume_lib.lua and humanqa_core.lua (format there). Needs
-- the fork's path savestates; ring states are files in RINGDIR (humanqa.py copies the chosen one). The hotkey is
-- a keyboard key as input.get() names it (default "pagedown"). Touches are recorded as "tX,Y" route steps.
if not gui.savepng then error("humanqa needs the DeSmuME QA fork (path savestates): fetch_emu.py desmume", 0) end
local NAMES = { A = "a", B = "b", X = "x", Y = "y", L = "l", R = "r", start = "start", select = "select",
                up = "up", down = "down", left = "left", right = "right" }
local ORDER = { "A", "B", "X", "Y", "L", "R", "start", "select", "up", "down", "left", "right" }
local HOT = (HOTKEY or "pagedown"):lower():gsub(" ", "")

-- Before frame n + 1 (L.frame = n): the pad and stylus the player holds for it. emu.py's driver applies a route
-- step after --state-in two frames later than this sees it (savestate.load runs inside registerafter), hence the
-- default INPUT_SHIFT -2: measured on beet_en.nds, a touch (window 2 frames wide) and 2-frame A presses replay exact
-- at -2; -3 broke the presses, -1..+1 broke the touch.
L.on_before(function()
  local j, on = joypad.get(1) or {}, {}
  for _, k in ipairs(ORDER) do if j[k] then on[#on + 1] = NAMES[k] end end
  local s = stylus.get() or {}
  if s.touch then on[#on + 1] = string.format("t%d,%d", s.x or 0, s.y or 0) end
  HQ.input(L.frame + (INPUT_SHIFT or -2), table.concat(on, "+"))
end)

HQ.start({
  ext = "dst",
  hint = "press " .. HOT .. " to report",
  ring = function(s, cb)
    local path = string.format("%sring%d.dst", RINGDIR, s)
    savestate.save(path)
    cb(path)
  end,
  rewind = function(path) return path end,
  now = function(id, cb) savestate.save(OUT .. id .. ".now.dst"); cb() end,
  key = function()
    local k = input.get() or {}
    return k[HOT] == true
  end,
  save_ram = function() return nil end,  -- humanqa.py copies the session's .dsv
  notify = function(msg) print(msg) end,
})
