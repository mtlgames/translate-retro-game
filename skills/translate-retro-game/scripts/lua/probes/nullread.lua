-- NDS: ARM9 reads and writes through a null pointer (0 to 0xfffff). No memory lies there: a console stops with a data
-- abort, DeSmuME reads zeros and plays on. nullread.py loads this into every run of a tour; by hand it needs --debugger.
-- NULLREAD|NULLWRITE <frame> <address> pc=<instruction> lr=<lr>, each instruction and lr once.
-- The ARM7 has its BIOS there and fires the same hook: a hit counts only when the instruction the ARM9 is at (ARM or
-- Thumb, main RAM or ITCM) loads or stores near this address, and never at 0x18-0x37, the ARM7's interrupt code.
local seen = {}
local function R(n) return memory.getregister("arm9.r" .. n) end
local function bits(w, low, count) return math.floor(w / 2 ^ low) % 2 ^ count end
local function near(a, b) return math.abs(a - b) <= 0x1000 end
local function code(at) return at >= 0x01ff8000 and at < 0x02400000 end

local function arm(at, addr)
  if not code(at) or at % 4 ~= 0 then return false end
  local w = memory.readdword(at)
  if bits(w, 28, 4) == 15 then return false end
  local class = bits(w, 25, 3)
  -- 2, 3: ldr/str; 4: ldm/stm; 0 with bits 7 and 4 set: ldrh, ldrsb, ldrsh, ldrd and their stores
  local half = class == 0 and bits(w, 7, 1) == 1 and bits(w, 4, 1) == 1 and bits(w, 5, 2) > 0
  if not (class == 2 or class == 3 and bits(w, 4, 1) == 0 or class == 4 or half) then return false end
  local n = bits(w, 16, 4)
  if n >= 15 then return false end
  local base = R(n)
  if near(base, addr) then return true end
  if (class == 3 or half and bits(w, 22, 1) == 0) and bits(w, 0, 4) < 15 then   -- null base, index in a register
    local index = R(bits(w, 0, 4)) * (class == 3 and 2 ^ bits(w, 7, 5) or 1)
    return base < 0x1000 and near((base + index) % 2 ^ 32, addr)
  end
  return false
end

local function thumb(at, addr)
  if not code(at) or at % 2 ~= 0 then return false end
  local w = memory.readword(at)
  local top, base = bits(w, 12, 4), R(bits(w, 3, 3))
  if top == 5 then
    return near((base + R(bits(w, 6, 3))) % 2 ^ 32, addr) and (base < 0x1000 or near(base, addr))
  elseif top == 6 or top == 7 or top == 8 then return near(base, addr)
  elseif top == 12 then return near(R(bits(w, 8, 3)), addr) end
  return false
end

local function hit(kind)
  return function(addr)
    addr = addr or 0
    if addr >= 0x18 and addr < 0x38 then return end
    local pc, lr = R(15), R(14)
    local t = bits(memory.getregister("arm9.cpsr") or 0, 5, 1) == 1
    local step = t and 2 or 4
    for back = step, step * 3, step do     -- how far r15 is ahead depends on when the hook fires
      if (t and thumb or not t and arm)(pc - back, addr) then
        local key = kind .. pc .. ":" .. lr
        if not seen[key] then
          seen[key] = true
          L.log(string.format("%s %d %08x pc=%08x lr=%08x", kind, L.frame, addr, pc - back, lr))
        end
        return
      end
    end
  end
end
L.on_read(0x00000000, 0x000fffff, hit("NULLREAD"))
L.on_write(0x00000000, 0x000fffff, hit("NULLWRITE"))
