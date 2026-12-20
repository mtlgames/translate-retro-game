-- Human QA capture core, shared by every emulator. humanqa.py appends: driver lib, this file, the emulator's
-- humanqa_<emu>.lua backend (which calls HQ.start), then project hooks. Globals: OUT, SESSION, SYSTEM, LIVE, HOTKEY,
-- QA_RANGES, RING_EVERY, RING_KEEP, MIN_BACK, TEXT_BACK, REPORT_AT (tests: {[frame]=true}).
-- Per report <id>, written to OUT (the staging dir humanqa.py watches):
--   <id>.png|.mraw|.psx   the frame at the press (humanqa.py converts raw formats)
--   <id>.now.<ext>        savestate at the press
--   <id>.rewind.<ext>     savestate from >= MIN_BACK frames earlier (or "rewind_path" in the JSON: humanqa.py copies
--                         that ring file, for emulators whose states live on disk)
--   <id>.route.txt        inputs from the rewind state to the press (emu.py route format)
--   <id>.text.txt         "TEXT <hex> f<frame>" per text address read in the last TEXT_BACK frames, newest first
--   <id>.raw.txt          "f<frame><TAB><line>" per other line hooks logged in the last TEXT_BACK frames, newest
--                         first (only when there are any): humanqa.py --text-convert maps them to TEXT keys
--   <id>.<save ext>       battery RAM, when the backend can read it (else humanqa.py copies the save file)
--   <id>.json             written last: the signal
-- Every first read of a text address this session also goes to log.txt for textcover.py (human coverage).
HQ = {}
function HQ.start(B)
  -- B.ext: state file extension. B.ring(slot, cb): capture a state, cb(handle). B.rewind(handle, id): write
  -- <id>.rewind.<ext> or return a path to copy. B.now(id, cb): write <id>.now.<ext>, then cb(). B.key(): hotkey
  -- held (or clicked) this frame. B.save_ram(): data, ext | nil.
  local EVERY, KEEP, BACK = RING_EVERY or 300, RING_KEEP or 6, MIN_BACK or 120
  local TBACK = TEXT_BACK or 3600
  local ring, inputs, textLast = {}, {}, {}
  local was, busy, slot = false, false, 0

  function HQ.input(frame, spec) inputs[frame] = (spec ~= "-" and spec ~= "") and spec or nil end

  local log0 = L.log
  local rawLast = {}
  local function note_text(addr)
    if not textLast[addr] then log0(string.format("TEXT %X f%d", addr, L.frame)) end
    textLast[addr] = L.frame
  end
  -- Any other line a hook logs is a raw event (SCR <pc>, TAB <acc> <id>...): its newest frame goes in the report's
  -- raw.txt for the project's converter (humanqa.py --text-convert); log.txt gets its first time, as before.
  local function note_raw(s)
    s = tostring(s):gsub("[\r\n\t]", " ")
    if not rawLast[s] then log0(s) end
    rawLast[s] = L.frame
  end
  L.text = note_text  -- a project text hook (compressed or RAM-buffered text) may call L.text(key) directly
  -- New hooks: call L.event(line) on every read (not once per run) so a line shown again gets a fresh frame here;
  -- keep `if L.event then L.event(s) else once(s) end` for headless runs, where L.event is nil.
  L.event = note_raw
  function L.log(s)   -- probes and project hooks log "TEXT <hex>": keep the recency, not the line
    local a = tostring(s):match("^TEXT (%x+)")
    if a then note_text(tonumber(a, 16)) else note_raw(s) end
  end
  for lo, hi in string.gmatch(QA_RANGES or "", "(%x+)-(%x+)") do
    L.on_read(tonumber(lo, 16), tonumber(hi, 16), function(addr) note_text(addr) end)
  end

  local function route(from, to, lag)  -- inputs[from .. to - 1], run-length encoded; lag: frames past the press
    local out, cur, n = {}, nil, 0       -- the replay needs to show the shot (they hold the last input)
    for f = from, to - 1 + (lag or 0) do
      local s = inputs[math.min(f, to - 1)] or "-"
      if s == cur then n = n + 1 else
        if cur then out[#out + 1] = n .. " " .. cur end
        cur, n = s, 1
      end
    end
    if cur then out[#out + 1] = n .. " " .. cur end
    return table.concat(out, "\n") .. "\n"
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
    local raws, rlines = {}, {}
    for s, f in pairs(rawLast) do if p - f <= TBACK then raws[#raws + 1] = { s, f } end end
    table.sort(raws, function(x, y) return x[2] > y[2] or (x[2] == y[2] and x[1] < y[1]) end)
    for i = 1, math.min(#raws, 2000) do rlines[i] = string.format("f%d\t%s", raws[i][2], raws[i][1]) end
    B.now(id, function()
      local copy
      if rw then
        copy = B.rewind(rw.handle, id)
        L.write_file(id .. ".route.txt", route(rw.frame, p, B.shot_lag))
      end
      L.write_file(id .. ".text.txt", table.concat(lines, "\n") .. "\n")
      if #rlines > 0 then L.write_file(id .. ".raw.txt", table.concat(rlines, "\n") .. "\n") end
      local data, ext = B.save_ram()
      if data then L.write_file(id .. "." .. ext, data) end
      L.write_file(id .. ".json", string.format(
        '{"id": "%s", "frame": %d, "rewind_frame": %s, "system": "%s", "state_ext": "%s"%s}\n', id, p,
        rw and rw.frame or "null", SYSTEM or "", B.ext,
        copy and string.format(', "rewind_path": "%s"', copy:gsub("\\", "/")) or ""))
      if B.notify then B.notify("report saved: " .. id) end
      busy = false
    end)
  end

  L.on_frame(function(f)
    if f % EVERY == 0 then
      slot = slot + 1
      local s = slot % (KEEP + 1)  -- one spare slot: a disk ring never overwrites a state still in the ring
      B.ring(s, function(h)
        ring[#ring + 1] = { frame = f, handle = h }
        while #ring > KEEP do table.remove(ring, 1) end
        for k in pairs(inputs) do if k < ring[1].frame then inputs[k] = nil end end
      end)
    end
    local down = B.key() or (REPORT_AT and REPORT_AT[f])
    if down and not was and not busy then report(f) end
    was = down
  end)
  log0("humanqa ready: " .. (B.hint or "REPORT_AT only"))  -- log.txt only: not a raw event for converters
end
