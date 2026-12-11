# SNES notes

- **Mapping:** LoROM (file offset = `((addr & 0x7F0000) >> 1) | (addr & 0x7FFF)`) or HiROM (`addr & 0x3FFFFF`, banks `$C0+`). Mesen memory callbacks report CPU addresses, so convert them before comparing to file offsets.
- **ExHiROM (>4 MB):** banks `$C0–$FF` hold the first 4 MB (`addr & 0x3FFFFF`), `$40–$7D` the rest (`addr & 0x7FFFFF`); the header sits at `$40FFC0`. Set the assembler's `exhirom` mode and test an address from each half.
- **Expanding 2 → 4 MB:** set the header size byte (`$7FD7`/`$FFD7` = `$0C`). Expanded banks are 0xFF-filled; `romdiff.py` treats extra 0xFF bytes as unchanged.
- **Checksum:** complement at `+0x2C`, sum at `+0x2E` of the header (`$FFDC/$FFDE` HiROM, `$7FDC/$7FDE` LoROM). Fix it only in the release step (`bps.py snes-checksum`), so the identity build stays exact.
- **Pointers:**
  - 16-bit pointer pools must stay inside one 32 KB bank (LoROM).
  - The allocator must never cross a bank, and must stop before `$7E/$7F` (WRAM) mirrors.
  - Recompressed blocks that no longer fit go to the expanded area, still never crossing a bank.
- **Assemblers:**
  - asar: pass `--fix-checksum=off`, force operand size (`lda.w`) where it matters, parenthesise expressions (its precedence surprises). Branch and jump to labels, not numeric long targets (`bra $03CE2A` assembled to wrong bytes); disassemble every hook with `dis65816.py` after the build. Have the build delete the old ROM first, so a failed build (e.g. out-of-range branch) can't leave a stale one in `build/`. End each free-space block with `warnpc` (`pipeline.md` §Checks).
  - Text built in code: menus and battle commands can be `LDA #tile` / `STA buf,x` chains (`A9 tt 8D/9D lo hi`) with no string anywhere. Scan code for chains whose immediates decode to kana through the table.
  - A disassembler that emits WLA source: emit the header as data, never `.SNESHEADER`/`.BASE`, so the identity build stays exact.
- **Fonts:**
  - VWF on the kanji dynamic-tile path is the usual route.
  - A tiny 3×7 font, 2 letters per tile, works for names and long descriptions in small boxes.
  - **Pre-built screen-map text** (whole pages stored as tilemaps): the BG's 1,024-tile limit rules out a VWF drawn into shared tiles. Either use one tile column per letter with the space as a real glyph tile (never tile 0, which other screens clear with), or render each page offline in a proportional font and give the page its own tile sheet.
  - The VWF tile buffer gets wiped by window clears and map scroll (a black bar in-game), so test scrolling and menu reopening.
- **Text engines** often jump (`F2`/`F3`-style goto/call codes) into shared fragments. The extractor must follow jumps, and the encoder must keep fragment addresses valid, or one review fix breaks every jump (seen as "intro stuck at black screen").
- **BG tilemap words:** the tile number is the low 10 bits, so bits 0-1 of the high byte belong to it: `$3E16` is tile `$216`, palette 7, priority set. Reading it as tile `$16` sends you to the wrong VRAM. Mesen's state keys `ppu.layers[n].chrAddress` / `tilemapAddress` are word addresses (×2 for a byte offset into a VRAM dump). Layers whose bases change mid-frame (HDMA) report only the end-of-frame value. When a render shows nothing at the expected place, composite the map's tiles at each 8 KB-aligned base and see which one gives the image.
- **Graphics shown only during an effect** (cutscene sound effects, flashes): dump VRAM a few frames before and while it shows, then diff the dumps. Tile data is often loaded long before the effect, so the diff points at the tilemap rows that changed. Search the ROM for that map's word sequence to find the effect table.
- **Release:** BPS.

## Engine patching (what a full VWF patch needs)

- **Hook pattern:** overwrite the first instructions of the game's routine with `JML new` (4 bytes; pad a cut-in-half instruction with NOPs). `new` runs the displaced instructions, does the work, then `JML`s to the address after the hook. Return through the `$80+` mirror of the bank so execution stays FastROM. Keep one hook list (`org` + label + why) in `docs/re/`; a full patch has ~100.
- **FastROM:** set the map-mode byte `$FFD5` to `$30`; hook reset to write `$01` to `$420D` (MEMSEL) and clear `$4200/$420B/$420C` before jumping back; hook the NMI and IRQ entries the same way. Only `$80+` banks run fast. Do it when a VWF renderer eats frame time, and boot cold to check.
- **VRAM uploads go through the game's own NMI DMA dispatcher** (find it with `snes_dmalog.lua`: caller PC of the DMA). Hook it and add command ids that run queued `(src, size, vram, bank)` slots in WRAM. Writing VRAM outside vblank gives glitches that look random.
- **A NMI wrapper in expanded ROM** can gate the original NMI (return early in a custom mode, else `JML` into the original body after the pushes). Good for a title or intro screen you redraw yourself.
- **VWF data:** one advance-width byte per table code, in `.tbl` order, beside the font data. The renderer shifts each glyph by `cursor & 7` px into a WRAM tile buffer and DMAs the tiles. Make the lint parse the width rows from the asm source, so lint and engine never disagree.
- **Marks as an overlay layer (tone-mark languages):** when the cell or line buffer is too short for stacked marks, draw each accented letter as base glyph + mark glyph (separate font bank, own width row, offset above the x-height) ORed into a taller line buffer. The script keeps one precomposed code per letter; a table maps code → (base, mark): ~26 bases + ~15 marks instead of ~130 glyphs. Every text path (dialogue, menus, battle, name entry) has its own draw routine and line buffer: log the draw calls and hook each, or some screens stay clipped.
- **Glyph-slot indirection:** if the game maps text code → glyph slot through a table, remap that table instead of rewriting script bytes.
- **Several tables, one font:** dialogue, intro/ending crawl and item or menu text often use the same glyphs but different control codes (`<line> <scroll> <pause> <text_spd>+arg <name> <num>+arg <end> <force_end>`). Keep one `.tbl` per script type, with the shared glyph rows generated from one source.
- **Cutscene command streams are not text:** an ending script of `<move><n> <wait> <dialogue id> <palette> <fade>` bytes is a small VM. Extract it as data, translate nothing in it, but re-check its timing and dialogue ids when text length changes.
- **Debug build:** a `debug.asm` applied only to the debug build (start inventory/sword byte, NOP the damage and MP decrements) works in every emulator without Lua. Keep it out of the release asm; a `//`-commented cheat in the main patch is one keystroke from shipping.
