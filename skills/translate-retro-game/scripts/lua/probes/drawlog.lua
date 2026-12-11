-- Mesen (SNES, GBA): log each distinct string the game's draw routine is handed, for the runtime leftover-Japanese
-- scan (jp_left.py --log) and for coverage (textcover.py reads the same "TEXT <hex address>" lines).
--   emu.py ... --mash 40 --frames 30000 --script probes/drawlog.lua --var DRAW_PC=0xC21E51 [--var "PTR='dbr:x'"]
--              [--var EOS=0x00] [--var MAX=64]
--   python -X utf8 jp_left.py --log OUT/log.txt --tbl jp.tbl
-- DRAW_PC: entry of the routine that takes a whole string (from your RE notes). A routine called once per character
-- works too: a position inside one of the last 8 logged strings, with the same bytes, isn't logged again.
-- PTR: Mesen state keys without "cpu.", high part first, each step shifting 16 bits: 'dbr:x' = (cpu.dbr << 16) |
--   cpu.x (default), 'dbr:y', 'k:pc'; '@HEX' is a 16-bit word in WRAM, e.g. 'dbr:@0F07' hooked after the routine
--   sets DBR; or a number: the RAM address of a little-endian pointer (3 bytes SNES, 4 GBA),
--   for a pointer kept in a task slot.
-- JUMP (SNES): in-string "continue at" codes your patch adds for overflow text, e.g. "JUMP='F3=A0,F2'": F3 lo hi
--   continues at $A0:hilo, F2 lo hi bk at bk:hilo. Without it a build that moved its English logs only the stub.
-- Logs "TEXT <address> f<frame> <hex bytes before EOS, at most MAX>", once per distinct (address, bytes).
local pc = assert(DRAW_PC, "set --var DRAW_PC=0x...")
local spec, eos, max = PTR or "dbr:x", EOS or 0, MAX or 64
local mem, width = emu.memType.snesMemory, 3
if SYSTEM == "gba" then mem, width = emu.memType.gbaMemory, 4 end
local jumps = {}  -- code -> fixed bank, or false: the bank is the token's third byte
for code, bank in (JUMP or ""):gmatch("(%x%x)=?(%x*)") do jumps[tonumber(code, 16)] = tonumber(bank, 16) or false end
local seen, recent = {}, {}  -- recent: the last 8 logged {start, bytes}
local function pointer()
  local p = 0
  if type(spec) == "number" then
    for i = width - 1, 0, -1 do p = (p << 8) | emu.read(spec + i, mem) end
    return p
  end
  local s = emu.getState()
  for key in spec:gmatch("[^:]+") do
    local ram = key:match("^@(%x+)$")  -- @0F07: a 16-bit word in RAM (bank 7E), e.g. a pointer the routine reads later
    local v = ram and (emu.read(0x7E0000 + tonumber(ram, 16), mem) | (emu.read(0x7E0001 + tonumber(ram, 16), mem) << 8))
              or assert(s["cpu." .. key], "no state key cpu." .. key)
    p = (p << 16) | v
  end
  return p
end
L.on_exec(pc, pc, function()
  local start, t = pointer(), {}
  local p = start
  for _ = 1, max + 16 do  -- +16: room for jump tokens, and a cap on a jump loop
    if #t >= max then break end
    local b = emu.read(p, mem)
    if b == eos then break end
    local bank = jumps[b]
    if bank ~= nil then
      bank = bank or emu.read(p + 3, mem)
      p = (bank << 16) | (emu.read(p + 2, mem) << 8) | emu.read(p + 1, mem)
    else
      t[#t + 1] = string.format("%02X", b)
      p = p + 1
    end
  end
  local bytes = table.concat(t)
  local key = start .. " " .. bytes
  if seen[key] then return end
  seen[key] = true
  for _, r in ipairs(recent) do  -- a later position of a string just logged: a per-character routine (tybo $C2:1421)
    local k = (start - r[1]) * 2
    if k > 0 and k < #r[2] and r[2]:sub(k + 1) == bytes:sub(1, #r[2] - k) then return end
  end
  table.insert(recent, 1, { start, bytes })
  recent[9] = nil
  L.log(string.format("TEXT %X f%d %s", start, L.frame, bytes))
end)
