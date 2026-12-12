-- Dump video memory with L.dump_ppu at frame DUMP_AT (default: the run's last frame), and on frames that are multiples
-- of DUMP_EVERY (120: 120, 240..., never 780; add DUMP_AT=780 for that one):
-- <out>/ppu_<frame>.vram.bin / .pal.bin / .oam.bin (+ .ppu.txt SNES, .io.bin GBA/NDS) for the tile tools.
--   emu.py ... --frames 900 --script probes/ppudump.lua [--var DUMP_AT=850] [--var DUMP_EVERY=120]
local at = DUMP_AT or (FRAMES and FRAMES - 1)
local last = not at and not DUMP_EVERY  -- a --route-only run ends when the route does
L.on_frame(function(f)
  if f == at or (DUMP_EVERY and f % DUMP_EVERY == 0) or (last and L.route_done()) then
    last = false
    L.dump_ppu(string.format("ppu_%06d", f))
  end
end)
