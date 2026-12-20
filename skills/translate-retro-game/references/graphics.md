# Graphics text reference

Title logos, menu labels, battle banners, name plates and signs are often tiles, not strings. They are **in scope by default** (users asked for them in most past projects, and each costs hours when found late), so survey them in recon.

## Survey (recon, phase 1)

Tour the game with `emu.py` and list every screen whose Japanese did not change in the marker build. For each: screen name, savestate, BG layer or sprite, and a first guess at the source (raw tiles, compressed block, font-drawn into VRAM at runtime). Record the list in `docs/re/graphics.md`.

Warp (debug tool) to the mid-game-only screens, the ones that get missed: chapter and title cards (one per chapter, not only chapter 1), area-name banners, "To be continued", game over, ending, credits. List them even if they look like plain text: `jp_left.py` can't see tiles.

A tour only sees what it visits, so also run a **static sweep**: `tiles.py sweep ROM [BLOCKDIR ..] --fmt snes4,gba4 --out work/sweep` (BLOCKDIR = decompressed blocks or unpacked image files). Keep a linear format (`gba4`/`gba8`) in `--fmt` even on planar hardware: some games store linear 4bpp and convert after decompression, and those blocks look like noise in planar sheets. Give the sheets in chunks to read-only reviewer subagents that list every Japanese cell (`index.tsv` gives each cell's offset), and read `skipped.tsv`. Tour-only surveys missed sprite tags (`Ⓑ➔もどる`), result labels and name-entry keyboards; sweeps miss sprite lettering (1D OBJ tiles lie in sprite order, never reading as a word) and deduplicated stage tilesets (render their room maps with `tiles.py map`). From a player's screenshot alone: downsample it to native size and match its 8×8 tiles by colour pattern.

**OCR backstop (optional, zero tokens):** `$SKILL/scripts/ocr_jp.py DIR..` flags tour frames and sweep/texture PNGs that still read as Japanese (local rapidocr on CPU, ~0.5-1.5 s a frame; without it, it says so and only drops blank frames). Measured: 81 of 87 Japanese frames flagged across SNES/PS1/NDS, 0 of 67 English frames. It misses short pure-kana lines, so it narrows the reviewers' list, never replaces them. Run it on the phase-8 tour too: any flagged English-build frame is Japanese left in graphics.

**Done when** every Japanese-on-screen element from the marker tour and the static sweep is either a known string or a row in that list.

## Find the source

1. **Dump the video state** on the screen: `emu.py ... --script $SKILL/scripts/lua/probes/ppudump.lua --var DUMP_AT=<frame>` (or `L.dump_ppu("title")` from your own hook) writes `title.vram.bin`, `.pal.bin`, `.oam.bin` (layouts: `emulator-qa.md` §Hooks). `snes_dmalog.lua` shows which ROM or WRAM source fed the tiles.
2. **Render it:** `tiles.py render` (format from the layer; SNES BG mode gives the bpp), `tiles.py map` for a BG layer as the screen shows it; sprites: rebuild each from OAM (size, tile, 8bpp flag). Look at the render, not the emulator shot, to see which tiles carry the text. NDS: files come in groups (RGCN tiles, RLCN palette, RCSN screen, RECN cells), the palette may be shared or come after the tiles; an RGCN with the linear flag (0x101) is row-major, not 8×8 tiles, and sprite sheets often ship a tiled and a linear twin: edit both.
3. **Match it to the ROM:** `vramfind.py` (unflipped tiles only). Confirm with two or more distinct tiles: a repeated tile matches its first copy. No raw match ⇒ decompress every block you can (`docs/re/` compression notes) and pass the directory. Still nothing ⇒ before calling it drawn at runtime from the font (text work), render the raw tile/palette/map `.bin` sets beside the screen's files with `tiles.py` and `jpscan.py` every leaf file of its module (vramfind missed a raw 4bpp panel; a music player kept its own SJIS table next to its NCGRs). Labels can also be records of tile numbers into a small sheet (`W H tile..`), which relative search misses: search the ROM for the BG map's tile run (or brute-scan code banks for W H + tiles in the sheet's range), then log the blit.
4. **Confirm before editing:** `vramfind.py VRAM SRC.. --poison DIR` writes one copy per matched run filled with 0xFF; boot each (a block goes back through the build first) and shoot the screen. The copy whose text breaks is the source.

## Edit and re-import

- **Fixed palette indices.** `tiles.py render` with the palette dump, draw in those colours only, re-import with the `tiles.py import` command it prints (RGB PNG, no dithering or smoothing). When the tiles are shared across palettes, check each one.
- **Pixel font, drawn or traced per glyph** (or reused from the game's own English art); a downscaled TrueType font turns to mush at 8 px. Check every letter zoomed in (`sheet.py --zoom 4`) at the final display scale, since downscaling can erase single-pixel strokes.
- **Shared tiles** (`vramfind.py --others other.vram.bin` marks them `shared`; `dup:N` = several ROM copies) must not be edited in place: allocate new tiles and point this screen's tilemap at them. Inside one deduplicated banner (repeated and flipped tiles), flatten tiles and map to one picture, draw, then dedupe again.
- **Tilemaps can be record streams** (run-length, per-row headers), not flat arrays. Decode the format before moving tiles, and roundtrip-test it like text.
- **More tiles than the original:** free VRAM slots exist only if no other scene loads there. Check with dumps from neighbouring screens before claiming a slot. Loaders can have fixed buffers too (a block grown from 474 to 538 tiles drew black): keep the tile count, reusing the tiles the old text freed.
- Recompress and write through the same block writer as text, so `romdiff.py` ranges and free-space checks cover graphics too.
- **Every copy:** after a redraw, search every ROM region and unpacked file for the original pixel bytes (a texture also embedded in a scene file, identical files under two names): often only one copy got the English.
- **Change only what you meant to:** `rectcover.py ORIG.png x,y,w,h.. --new EN.png` fails on any pixel changed outside the declared rects (lost logo art, rings round the text).
- **Preview under every palette and scale** that uses the image: a selected/highlighted state uses another palette, and a stroke invisible in the normal one can show as a strike-through; a sprite the game shrinks (an unselected menu disc at ~2/3) drops pixel rows, so 8 px "Off" read "Utt": use doubled capitals.
- **Glyphs use the font's colour indices:** new text tiles take the ink and shadow indices of the ROM font they sit beside.
- **Glyph sets look like strings:** "PLAYERSCT" drawn one letter per cell, with a tilemap picking cells (PLAYER SELECT reuses E and L), showed junk once a VWF packed it. Keep one glyph per cell for strings whose letters a nearby tilemap reuses.

## Lettering (redrawn labels, logos, banners)

- **Open-licence fonts, committed in the repo:** the patch ships the pixels, so draw only with OFL (or similarly free) fonts under `fonts/` with their licence files, listed in `docs/fonts.md`, never `C:/Windows/Fonts` (`typeset.py` reads `fonts/`). Free stand-ins: Liberation Sans/Serif/Mono for Arial/Times/Courier, Liberation Sans Narrow (1.07.x; 2.x dropped it, take the release on github.com/liberationfonts) for Arial Narrow, Anton for Impact, TeX Gyre Pagella for Palatino.
- **One font, size and fill index per label class** (menu tab, banner, button), chosen before drawing; mixed fonts and per-row fills copied from the Japanese read as sloppy.
- At 11 px and below, render without antialiasing (or trace per glyph): smoothed small text turns to mush in 4- and 16-colour palettes.
- **Pixel TrueType fonts only at their native size or a whole multiple** (native px = unitsPerEm / the font's pixel unit, the gcd of its advance widths; Jersey 10 is 1400/75 = 18.67, not 20). Off-grid, some pixel columns double and others don't.
- **Slanted, outlined display fonts (Bangers) garble below ~18 px** once a 1 px outline closes the counters; use a plain bold sans (Liberation Sans Bold 14) for small bars and buttons. Compare candidates on the real art (`typeset` into the original), not on a flat colour.
- **Every clear rect must cover the whole original glyph** (dakuten, tails, edges) and fill with the paper colour you name (a rect's commonest colour is the ink on heavy lettering): `rectcover.py ORIGINAL.png x,y,w,h..` reports how far text runs past each rect and the rect that covers it; run it on every row in the project check. Packed atlases flag neighbours touching the rect (a bracket, an end bar): look once and keep a waiver list with the reason.

**When:** redraw in phase 6, beside the script batches, from the phase-1 survey, and re-import in phase 7, so emulator QA (phase 8) only checks them; redraws left to QA took 15% of its time across 25 past projects.

**Done when** each row in `docs/re/graphics.md` is English in a cold-boot shot you have looked at zoomed in, or is marked "kept Japanese" with the user's agreement.

## Parallel redraws
On texture-heavy games graphics text is the longest phase, and most of it is repetitive: give it to parallel agents on a mid-tier model when about 20 or more rows remain after the pilot, in groups that share no tiles, VRAM slots or compressed blocks (usually PSP/NDS, or a large static set on tile hardware such as credits from one known block). Otherwise, as on most SNES/GBA games, redraw rows in the main thread one by one.
1. **Main thread builds the pipeline and one pilot group** end to end: find the source, a generator (`tools/gfx.py`-style) that reads a translation tsv and writes the images, re-import through the build, a zoomed cold-boot shot. Then freeze the shared generator and the build, as for translators.
2. **Split the remaining rows into groups** that share no source file or texture (credits, chapter cards, banners, plates, menu sheets, story pages). Per group write `work/gfx/<group>.txt`: rows, source paths, sizes, palette or font class, and the pilot to copy.
3. **Dispatch graphics agents with `docs/graphics-brief.md`** (template: `assets/graphics-brief.md`), 3–5 groups per agent ("Read docs/graphics-brief.md and follow it for groups credits banners plates"), up to 4 at a time. Claude Code: the `translate-retro-game:graphics` agent type (sonnet); Codex/opencode: the template's `.codex/agents/graphics.toml` / `.opencode/agents/graphics.md`. Each agent writes only `gfx/<group>.tsv`, `tools/gfx_<group>.py` if needed, and `gfx/out/<group>/`; never the build, the emulator, `glossary.md` or the shared generator. It reports new terms and helpers it needs.
4. **Agents check offline:** `sheet.py --compare` (original beside English) and `rectcover.py ORIG.png RECTS.. --new EN.png` per image; they return finished rows and what they couldn't do.
5. **Main thread merges between waves:** glossary terms, build, cold-boot shots by warping, shots in chunks to visual-QA subagents. Send each fix back to the agent that drew the group (SendMessage), not a new agent.

## When the text is a texture (PSP, 3D-era handhelds)

No tiles or VRAM dumps to chase: images are stored whole (PSP: GIM) inside archives. Find them by unpacking the game, redraw the Japanese ones at the same pixel size, and let the build write them back byte-compatible (tool chain: `platform-psp.md`). Rules:
- Survey: dedupe on the whole pixels (a first-bytes hash merged every texture with a blank top), look at sheets at 1:1 (thumbnails of 512 px atlases hide text), and composite thin noise strips: band-packed atlases read only after placing the bands.
- Which texture holds a visible word: slide a ~14×12 opaque patch of the shot over every decoded texture the scene loaded (diff 0 = exact; gloria-union-en `tools/find_tex.py`). Which part a sprite shows: overwrite the band with a numbered ruler, build, shoot. One region can feed several sprites (a cut-in line doubling as a HUD header): check every UV rect into it before clearing part of it.
- A loader may rewrite the palette at load (magenta → alpha 0): a new texture must be stored in the file's form, not the loaded one; diff a loaded texture in RAM against its file before writing an encoder.
- A resize (Lanczos) leaves faint alpha specks that quantizing makes visible dots: zero alpha below ~48 after it.
- Match the original's look: its colour (`typeset.dominant`), width (condensed fonts + `xscale`), glow or outline. Read the layout file for the sprite's real size and anchor.
  - Donor-region textures can swap circle/cross icons or pack the atlas differently: transplant single labels and check them against the Japanese layout in game.
- Remove old text over artwork with `typeset.inpaint`, then draw; a flat clear leaves a hole.
- Keep each redraw script in the repo (`tools/gen_gfx.py`-style, one section per screen, translations in a tsv beside it under the shared glossary): rerunning it regenerates every PNG. Row-wise bands (`bands()`/`segments()` helpers) find the original text rows to redraw in place.
- Check every replacement next to the original, then once in the emulator.
