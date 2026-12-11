# PSP notes

Written from a rhythm game whose text was almost all pictures; a text-heavy game also needs the text pipeline in `pipeline.md`. Tools below are in `$SKILL/scripts/`.

- **Image:** a UMD `.iso` (ISO9660; decompress a `.cso` with `maxcso --decompress` first).
  - `iso9660.py list|x ISO ...`; `iso9660.patch(iso_in, iso_out, {path: bytes})` swaps files in place, moving a file that no longer fits to the end of the image. Identity test: patch with unmodified bytes, `cmp` against the original.
  - `PSP_GAME/PARAM.SFO` holds the XMB title (`sfo.py FILE TITLE=...`; 128-byte UTF-8 slot). `ICON0.PNG` (144×80) and `PIC1.PNG` (480×272) carry text as pictures too.
- **EBOOT.BIN is encrypted** (`~PSP` header). Don't hunt for a decrypter: set `DumpFileTypes = 7` under `[General]` in `memstick/PSP/SYSTEM/ppsspp.ini`, boot the game in PPSSPP, take `memstick/PSP/SYSTEM/DUMP/<ID>_EBOOT.BIN`, set it back to 0. Patch strings in place, each inside its NUL-terminated slot plus the zero padding after it; check the encoding per string (UTF-8 and Shift-JIS occur in one binary; `jpscan.py`, real strings read as sentences). **Never ship the plain dump:** only PPSSPP boots a decrypted ELF. Re-sign the patched ELF into a `~PSP` EBOOT (`sign_np -elf` or PRXEncrypter), check it starts with `~PSP`, and QA that signed file.
  - Format strings (`%d`, `%4d`) must keep their count and order. A `\n` inside a string is a line break the game honours.
  - The plain EBOOT.ELF is relocatable: its jump-to-function words are stored before relocation, so a patch must keep one in each of those slots. Data pointers with `R_MIPS_32` relocations can be repointed to another in-module address; preserve the relocation and check split-immediate and mid-string references too.
- **Containers:** CRI `.cpk` (`cpk.py list|info|rebuild`; keeps 2048-byte alignment, patches the TOC; identity-test a rebuild with no edits), `.acb/.awb` audio, `.pmf` video. Inside a CPK expect game-specific wrappers (here `ARC\0` + per-file zlib): identify by header, try `zlib.decompressobj` at each `78 9c`; reuse the original compressed block for unchanged files and recompress edited ones at the original's level (find it by recompressing an unchanged file).
  - UI layout files carry sprite names, positions, sizes and UV rects (here `MNUF`: fixed-stride object table, floats): read them for each sprite's on-screen box before redrawing.
- **Graphics are GIM (`MIG.00.1PSP`)**, embedded at arbitrary offsets in unpacked files. Chain:
  1. `gim.py scan work/unpacked --out work/gim`: one file per unique image (md5); `index.tsv` lists every copy, and the build must write the replacement to each (the same texture sits in every song/level archive).
  2. `gim.py roundtrip work/gim` before editing: exit 1 on any FAIL.
  3. `showgim.py sheet.png '<glob>'` to contact-sheet every unique GIM; look at them (don't guess from names) and classify text / art / numbers.
  4. Redraw text with `typeset.py` into `gfx/<ID>.png` (graphics.md §When the text is a texture).
  5. `showgim.py check.png <IDs> --new` (original left, replacement right), rebuild the ISO, look at the in-game shot.
  - The encoder writes the same byte count, so nothing else in the container moves. Indexed images keep their palette when the new colours fit, else get a median-cut palette of the same size; fully transparent entries sit at fixed palette indices, so a text-in-palette trick (glow, outline) may need `repalette=True`.
- **Text drawn by sceFont / libfont:** a few strings may come from a table in the EBOOT or data files, rendered with the system font. Scan decompressed data for Shift-JIS and UTF-16 runs before concluding everything is graphics.
- **Video (`.pmf`)** is H.264 in a PSMF wrapper (`ffprobe` reads it). Titles burned into movies can't be fixed by editing images; re-muxing PSMF is its own project. List them in the graphics survey and ask the user whether to leave them.
- **Save data:** the game's own save prompts are GIMs; the system save dialog is the firmware's and follows the console language. emu.py gives each run a fresh memstick; `--sav <save folder>` starts from a save (`emulator-qa.md` §PPSSPP).
- **Real hardware, not just PPSSPP.** PPSSPP's HD-play extras make a patch work there and nowhere else, and most patch authors have no hardware:
  - QA on a clean config: no texture replacement (translated images go into the GIMs in the ISO), no cheats (CWCheat only as QA probes), no compat hacks or unsafe speedups, PSP-1000 (32 MB) unless the game needs 2000+. `psp.py` applies `assets/ppsspp-hw.ini` (headless never reads `ppsspp.ini`); for a 2000+-only game pass a copy with `PSPModel = 1` via `--emu-arg --appendconfig=FILE`.
  - Everything the patch changes lives in the ISO: signed EBOOT, rebuilt archives, PARAM.SFO. Nothing in a memstick folder, plugin or emulator setting.
  - Code changes must hold on real MIPS: aligned loads/stores, no reads past a buffer's end, an instruction-cache flush after writing code at run time. PPSSPP forgives all three.
  - Before release, ask the user to boot the patched ISO on a PSP or Vita (Adrenaline) through every screen the patch touched; if no one can, say "tested in PPSSPP only" in the README.
- **Release:** xdelta3 against the original ISO (`tools/release.py` adds `-B`; if the player's tool can't take the result, patch per file). README lists the base ISO hash and says the patch needs an unmodified dump.
