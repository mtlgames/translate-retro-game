# GBA notes

- **Pointers:** u32 `0x08000000 | offset`, 4-byte aligned. **Repoint only inside known pointer tables.** A whole-ROM scan for matching values once hit compressed graphics and corrupted a resource. Never patch words that merely equal an offset; decode the structure that owns them.
- **Compression:** BIOS LZ77 (type 0x10) and 4-bit Huffman; roundtrip-test both on real blocks. If EWRAM scene buffers are too small for English, a loader patch can run scripts uncompressed straight from ROM.
- **Size:**
  - Stay ≤16 MiB when the game uses EEPROM saves and you ship IPS.
  - Going to 32 MiB means xdelta, and you must check the save type still works.
- **Text** is often Shift-JIS, so `jp_left.py --sjis` works directly. Tables of kana in code order (font maps) and kinsoku (line-break rule) tables decode as "text"; exclude them.
- **Older fan patches** sometimes left pointers aimed mid-line into old Japanese or at blank slots. `jp_left.py --gba-ptrs` (without `--orig`) finds them; fix them in a repair table written by the insert step.
- **Assembling:** armips, or keystone from Python. keystone mis-encodes conditional `bl`; check the bytes. Thumb BL reaches only about ±4 MiB: use an `ldr`/`bx` veneer beyond that. Prefix assembly includes literal pools, so it cannot reliably measure label offsets.
- **Fonts:** a VWF hook plus a width table in the wrap code (e.g. box 2×224 px, choices ≤45 chars). A tile-allocating blitter must reuse or free columns it redraws; otherwise VWF exhausts VRAM despite fitting the box.
- **Tile bases:** take each block's VRAM base from a dump, never from another screen: a title block shipped its own blank tile 0, so the staff roll's +1 scrambled it.
- **Player saves:** an EEPROM `.sav` from another emulator can be 8-byte-word reversed against Mesen's ("SEED" reads "DEES"), and Mesen boots it as a blank save without error: reverse each 8-byte block before `--sav` and check a known string lines up.
- **Video registers:** BG scroll registers are write-only; raw I/O dumps cannot recover them. Check DISPCNT before trusting a layer's stale BG registers, and patch the game's shadow copy if VBlank overwrites Lua I/O writes.
- **Release:** IPS ≤16 MiB (building on an earlier IPS patch means shipping a combined patch or documenting the order). Otherwise xdelta. BPS also works for ≤16 MiB.
