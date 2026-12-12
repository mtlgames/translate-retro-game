# NDS notes

- **Filesystem:** NitroFS via ndspy. Prove a byte-identical identity rebuild first, nested archive (PAK/NARC) parsers included.
- **Compression:** LZ10/LZ11. Literal-only encoding is a valid first step (bigger but always correct). Write the real compressor when space demands it. Check archive size fields: a compact PAK format may not hold files over 0xFFFF bytes.
- **Code:** arm9.bin and overlays. Check whether overlays are compressed before patching.
- **ndspy `save()` is not byte-exact:** it writes a size word into the zero gap at 0x1000, trims the 0xFF cart padding, and zero-pads the last file to 0x20 (header 0x80 rounded up). Build with `scripts/ndsrom.py` `save(rom, orig)` (copy into `tools/`); `ndsrom.py dump.nds` is the identity test (two retail dumps pass). Archives can also keep garbage in their alignment padding: keep it per file for the identity repack.
- **Reserve hook RAM through autoload and the arena bounds.** Zero ITCM after an autoload block can be the OS ITCM arena (`OS_GetInitArenaLo`), later used by movies. Add a resident autoload block at the main arena start and raise its arena-lo literal; crt0 `do_autoload` flushes caches per block. Module params come from the `2106C0DE` footer (`ndspy` `arm9PostData`).
  - If extending a block with BSS, materialise its BSS as zeros before appending hooks and set BSS size to 0; update autoload pointers and reserve the new end in that arena's bounds too.
- **Assembling hooks:** keystone (`pip install keystone-engine`) has no numeric local labels (`1:`/`1b`): name every label. Encode B/BL to fixed sites by hand and disassemble the blob with capstone before use.
- **Fonts (NFTR):**
  - If the renderer ignores advance widths, English can use digraph glyphs: two 6 px letters per 12 px cell, placed on unused JIS level-2 codes.
  - New codes must sit inside the owning CMAP block.
  - Saves may store typed names as glyph or pair codes: pin those allocations across builds, then test save → reload.
- **Text hooks:** game strings can use plain ASCII letters as control codes, even when no font maps them. A hook that rewrites strings (on the Shift-JIS→UTF-16 converter, say) must touch only what you put there: mark your own runs with a byte the game never uses (0x7F) and leave other ASCII alone (folding every ASCII letter into pair codes freezes such games).
- **2D-looking UI may use 3D textures** (NTFT/NTFP/NTFI), so BG/OBJ dumps can miss it. Games displaying 3D on both screens can alternate engine A and display capture: dump both frame parities. Find the texture with `L.on_write` on LCDC VRAM 0x06800000+ (fires for DMA; DMA3SAD 0x040000D4 holds the source) and match the source bytes against the unpacked files.
- **Emulator:** `emu.py game.nds` drives DeSmuME (`emulator-qa.md` §DeSmuME); routes take `t128,96` for touch. melonDS needs window focus for synthetic keys: fine for users' playtests, not scripted QA.
- **Release:** xdelta.
