-- Mesen (SNES, GBA): log each distinct address the game reads in the text ranges, for scripts/textcover.py.
--   emu.py ... --script probes/textcover.lua --var "RANGES='C3AA38-C3BE32'"
-- SNES reads through any bank mirror ($83, $03) are logged at the address inside the range given.
local seen = {}
local function hook(addr)
  if seen[addr] then
    if L.text then L.text(addr) end  -- humanqa: name it on every read, log it once
    return
  end
  seen[addr] = true
  L.log(string.format("TEXT %X f%d", addr, L.frame))
end
for lo, hi in string.gmatch(RANGES, "(%x+)-(%x+)") do L.on_read(tonumber(lo, 16), tonumber(hi, 16), hook) end
