-- Human QA backend for the PCSX2 QA fork (PS2): after pcsx2_lib.lua and humanqa_core.lua (format there), in
-- pcsx2-headless --play (qa-2). Ring states are files in RINGDIR (humanqa.py copies the chosen one), each with the
-- memory card of that moment beside it: PCSX2 pulls the card out for a second when a state meets another card.
local HOT = (HOTKEY or "PageDown"):gsub(" ", "")
pcsx2.key(HOT)  -- an unknown name fails here, not at the first report
pcsx2.set_title("Human QA: press " .. HOT .. " on anything wrong")

-- --play applies the host pad once per frame, rounded to route precision, before on_frame: frame n's input is known at
-- n, and emu.py's driver applies a route step at the same point.
L.on_frame(function(n) HQ.input(n + (INPUT_SHIFT or 0), pcsx2.input()) end)

HQ.start({
  ext = "p2s",
  shot_lag = SHOT_LAG or 1,
  hint = "press " .. HOT .. " to report",
  ring = function(s, cb)
    local path = string.format("%sring%d.p2s", RINGDIR, s)
    pcsx2.copy_memcard(path .. ".card")
    pcsx2.save_state(path, true)  -- zipped on a thread: no hitch while playing
    cb(path)
  end,
  rewind = function(path) return path end,
  now = function(id, cb) pcsx2.save_state(OUT .. id .. ".now.p2s"); cb() end,  -- waits for the ring's writes too
  key = function() return pcsx2.key(HOT) end,
  save_ram = function() return nil end,  -- humanqa.py copies the session's memcard1.ps2
  notify = function(msg) pcsx2.set_title("Human QA: " .. msg .. " (" .. HOT .. " for the next one)") end,
})
