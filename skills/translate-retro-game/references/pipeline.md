# Pipeline reference

Read only the section you are in.

## Contents
- Repo layout and text format
- Recon
- Identity build
- Extract
- Marker build and engine spike (incl. the width gate)
- Checks
- Pitfalls that reached a user's playtest
- Building on an earlier patch
- Release
- Publish

## Repo layout and text format

- In git: `tbl/` (jp and en tables), `asm/` or `patch/`, `docs/re/`, `glossary.md`, `tools/` Python code. `setup_repo.py` writes the ignore lines for the rest.
- **Target language is a parameter from day one**, even with only English planned. Per language: the text field (`en`, `vi`), the encoder (a fixed table, or codes allocated from the characters the script uses), the glyph source, `glossary_<lang>.md`, the build output name, the release name and the lint. Hardcoding `en` made the second language touch about 12 files. Font code space is shared between text glyphs and any pre-rendered menu cells, so count both against the engine's limit.
- One entry point: `build.py <cmd>` or `make build|check|release`. Use a single command per job, not a sequence the agent has to remember.
- **Text format:** JSON, one file per bank/block/scene, `indent=1`, `ensure_ascii=False`.
  - Fields: `id` (stable, address-based), `ptr`/`slots`, `jp`, `en`, `max` (bytes or px), `box`/`speaker`, `status`, `notes`.
  - Keeping `jp` beside `en` makes diffs reviewable.
  - CSV works too, but watch for a UTF-8 BOM: read with `utf-8-sig`.
- **Dump never clobbers English.** `dump` writes only missing files, or refuses without `--force`.
- **Dedupe repeated strings** with a translation memory keyed by line id, with per-id overrides. Keying by the JP string merges short fragments like 「この / の across scenes.

## Recon

1. **Look for prior work first:**
   - an older fan patch (diff it against the original to map text and code regions, or build on it);
   - community tools for the game or engine (decompressors, table files, disassemblies);
   - partial or foreign-language patches and their notes (a Korean or Spanish patch often documents formats).
   - a patch that ships its source (`.asm`, script, `Data/*.bin`) is a free RE map: `grep -nE '^\s*(org|incbin)'` lists every hook site and replaced graphic, usually labelled. Clone it into a scratch dir and don't run its binaries. Verify each address in the emulator before relying on it (revision and copier-header offsets differ), then copy the useful ones into `docs/re/`.
2. **Header and map:** mapping mode, size, checksum, free-space *candidates* (runs of 0x00/0xFF at bank ends). A run of 0x00 or 0xFF is a candidate, not free space: zero-filled ranges have turned out to hold live tables, and code with no direct calls was reached through a pointer. Before using one, fill it with a trap byte (0xFF, or an opcode that crashes visibly) and tour the game, and search code for addresses that point into it. A tour with no hit covers only the routes it took. Space you add past the original ROM end, in banks the mapper reaches, is free.
3. **Compression:** look for game LZ variants and BIOS LZ77/Huffman (GBA). Write a decompressor plus a recompressor, and test the pair byte-for-byte on real blocks. Blocks stored back to back are found in seconds by chaining "this block's end = next block's start". Any brute-force scan needs a guard against a block whose back-references point at itself, or it loops forever.
4. **Text encoding:**
   - find a known on-screen string by relative search (the difference pattern between kana);
   - or log the string-draw routine in the emulator (`references/emulator-qa.md` §Hooks);
   - build `tbl/jp.tbl`;
   - list control codes with their argument counts. A wrong argument count desyncs everything after it.
   - **Confirm the font by hooking the draw call**, not by how glyphs look: games carry several fonts and tables. A table built by eye needs a cross-check against a decoded known string; after fixing it, regenerate every `jp` field from the ROM, diff the old and new `jp` per id, and re-queue every changed id that already has a translation: those were written from the wrong text.
   - Note the text orientation: vertical text, or a handheld game played sideways, changes the whole font and box plan.
   - **Code = font cell, in no standard order** (no Shift-JIS anywhere, relative search finds nothing): look for a charset or name-entry table, then read zoomed cell sheets labelled with both code and proposed character, with script context. System-font matching is only a first guess and fails badly on bold, outlined or antialiased glyphs; cross-check the decoded script for look-alike swaps (大/太). Duplicate glyphs need noncanonical codes escaped to preserve `encode(decode())`. Render the symbol cells too: a cell labelled ♥ was a bold あ, which the leftover-Japanese check must count.
5. **Pointers:** find the tables and the format (16-bit + bank, 24-bit, GBA `0x08000000|off`). Note which code reads them.
6. **Graphics text:** survey tile-drawn Japanese (`references/graphics.md` §Survey).
7. Record everything in `docs/re/*.md`, one file per subsystem, with an index line in AGENTS.md/CLAUDE.md. Mark each finding **verified** (with how: decoded known string, corrupt-and-boot, breakpoint on the draw path, roundtrip test) or **guess** (with why), and promote a guess before code depends on it.
8. RE helpers: `relsearch.py`, `dis65816.py`, `disasm.py dis|xref`, and the Lua probes (`emulator-qa.md` §Hooks). Copy one into `tools/` once you start adapting it.

## Identity build

Unpack → repack with no edits → compare bytes. Make this the first test in the repo and keep it green forever. It proves the compressor, the pointer writer and the image rebuilder before any English exists. Typical forms: an ISO sha1 test for a disc, a byte-identical archive (PAK/NARC) repack, `make verify` printing "identical", a `roundtrip` command over every text block. For LZ, try plain greedy longest-nearest matching before settling for decompress-equal (it matched all 749 blocks of one game; `bytes.rfind` packs 2.7 MB in 4 s); exact output may still need never-read look-ahead bytes copied from the dump, and gaps between blocks can hold data.

## Extract

- Decode every string through the table codec (`scripts/tbl.py`). Unknown bytes become `[XX]` so they roundtrip. A game can store one kana two ways (1-byte hiragana in the scenario, Shift-JIS in the EXE; ー as `B0` or `815B`): `tbl.py` escapes the non-canonical form as `[XX]` (896 escapes in one game), so give each source its own table variant.
- **Roundtrip test:** `encode(decode(bytes)) == bytes` for every string.
- **Bytecode can jump inside text pools:** split at call/goto/jump-table targets, and inspect every pointer landing inside an extracted string before relocating it; delimiter splitting alone misses these entry points. A bytecode walker must reach every command table: count the extracted text bytes against the files' text-like runs before trusting it.
- **A string the code skips with a fixed `strlen`/length** (an inline name after an opcode) keeps its byte length: pad or truncate it there, never relocate.
- **Coverage test, run against the ORIGINAL ROM:** the text ranges are fully covered, with no unexplained gaps. A gap is usually text you missed, or data you are about to corrupt.
  - Dump every pointer target, including strings referenced from the EXE, arm9/overlays or code banks, not only the script banks.
  - An unknown control code must not end a string: decode it as `[XX]` and keep going, then check the next bytes still decode. Strings silently cut at the first unknown code left the rest Japanese.
  - Punctuation-only lines (`……`, `！！！`, `・・・！`) are text: the game draws them in Japanese punctuation. Filters that skip lines starting with punctuation left 170 of them in one game.
  - Don't assume pointer alignment: an extractor that took only 4-aligned pointers skipped event messages at 2-aligned offsets.
  - Strings glued to data with no terminator (name lists, records ending in a name) slip past a clean-kana filter, and a scan that skipped "covered" ranges hid a whole text range. Scan the data pieces and every unpacked block too, unmasked, for kana runs and each known name's bytes (with its pads): a scan of text blocks only missed fixed-width name fields in 142 LZ data blocks and a second hero table.
  - Code can reach strings with no pointer of their own: base + immediate (`adds rX,#imm`, a literal offset added to a table base), or glyph codes built as instruction immediates (`LDA #tile` / `STA buf,x` chains; `mov rX,#code` before a store). The marker build shows these as the Japanese that stays; grep code for the codes as immediates.
- **Leading and trailing spaces are part of the text.** A fullwidth `　` indent made room for a cursor (the English sat under it), and a trailing space joined "Level rose to " to a number. Parsers must not strip, and the lint checks that EN keeps every leading/trailing blank the JP has.
- **Space-padded fixed-length strings** (names, item fields) get re-padded to their length on insert; the game may compare or centre them by length.
- **Mark non-text explicitly.** Data that decodes as text, translated by mistake, has broken games repeatedly:
  - portrait data dumped as "text" gave miscoloured portraits;
  - a kinsoku (line-break rule) table;
  - font-map runs;
  - magic and signature strings (save-file headers, file IDs) that code compares byte for byte.
  - One project ended up flagging 354 entries as `data`; expect a few hundred.

## Marker build and engine spike

- **Marker build:** replace every untranslated line with `[id] The quick brown fox...` at full box width.
  - Boot it and tour the game with `emu.py`. Every box shows its id, overflow and paging show up at once, and anything still Japanese is text you haven't extracted.
  - Lines whose marker shows up somewhere odd (or nowhere) are non-text or reused buffers.
- **Engine spike:** decide the font early and prove it in-game. Options:
  - half-width;
  - VWF;
  - tiny 2-letters-per-tile font;
  - digraph glyphs when the renderer ignores advance widths. Each letter gets half the cell, so no letter may be wider than half the cell minus any shadow or outline the game adds (12 px cell + 1 px shadow: 5 px). A wider letter runs into its neighbour (a 7 px M made "Ma" read "Mb"). Assert the width in the encoder self-test. Names and variables the game inserts at runtime have odd lengths too: an odd-length name leaves a half-cell gap after it ("Doggy  defeated!", "Hiyuu -kun"). Give the encoder a half-width pad glyph, or join the halves where strings are concatenated, and put odd-length default names in the marker build.
  - If you build a glyph cache (English cells loaded on demand into a screen's tile area), it must turn itself off whenever a plain (uncached) charset loads at the same tiles. Otherwise a screen redrawn after a cached sub-screen reads its tile indices as glyph codes and shows garbage.
- Try paths in order of cost and boot each one. A black-screen-after-logo bug once came from a font patch that was never booted.
- Users usually prefer engine work to abbreviation, so budget for the bigger change: widen boxes, add lines or pages, move to free space. When bytes run short and the ROM can't expand (or the text must stay in its bank), add dictionary codes to the text engine (`platform-snes.md` §Engine patching).

### Width gate (before any translator dispatch)

Translators write to the limits you give them; a guessed limit means a re-fit pass over every batch. Measure each box variant in-game with the marker build or a stress build (`--qa ID=text`-style override of single lines), and record px/chars and lines per variant in the project's window data.

**Start from the text, not from the screens you happened to see.** Export every string with the box it lands in (`id, group, jp, en`; a group is a table column, a window type, a menu field) and keep `docs/boxes.tsv`, one row per group: how it wraps, its line budget, and a measured shot. `scripts/boxes.py TEXT.tsv docs/boxes.tsv` fails on any group with no row or no shot, so an unmeasured box can't hide behind a byte rule (a mail body opened from a list, never toured, once shipped broken mid-word in most mails). `boxes.py ... --widest N` picks the widest strings per group for the measuring line.

**Boxes that wrap by themselves.** Some boxes break every N cells with no word logic: fine for Japanese, mid-word in English ("regist|ered"), and the last cell often draws past the frame. The sign is in the JP itself: lines longer than the box with no stored break. `boxes.py` flags any group whose JP lines run past its budget unless it is marked `self`; store that group's English pre-wrapped under the longest line that draws inside the box. When one such box turns up, run the check over every group before closing the bug: the same engine had a second one.

Variants to cover:
- portrait box vs no-portrait box;
- name tag (also try the longest glossary name);
- narration;
- choices;
- the last line, where the page-wait arrow takes space (a VWF that keeps the cell cursor drew it over a half-filled cell, "(en▼": test a short line ending mid-cell before a page code too);
- menus, labels, item and skill names;
- detail views opened from a list (a mail, a quest, an item or card description, a log entry): each is its own box.

Measure the limit from pixels, not from the engine's cell count: in a zoomed shot, find the last column where a glyph still shows (one game's boxes showed one cell less than the width variable said). Test with a line that fills each box to the computed limit exactly, and long multi-page strings to the limit too (a bubble capped the bytes of the whole string, across pages). A box x measured once can follow the player: re-measure with the player moved.

Then boot a **glyph torture line**: all printable ASCII plus double spaces, so missing glyphs and wrong widths show at once. When the marker build hangs, bisect by tables (half the lines marked, half original) until one entry is left; compare same-length and grown markers to separate buffer limits from relocation bugs.

Measure every game fresh; limits from another game, even the same engine, have been wrong. The lint warns on any line whose box variant has no measured budget yet.
Calibrate the fit lint on the original JP first (zero unexplained errors), including inter-glyph spacing, page resets and the last-line cursor. Trace every glyph-draw path: credits, furigana and overlays may bypass the dialogue VWF.

Never derive a limit from the Japanese length: guessed limits shipped overflow in three games. How to measure:
- **List fields** (items, skills, names in a menu row): the budget is the x of the next thing drawn on the row (count, price, cost, a divider) minus the field's x, read off a shot showing the longest name.
- **One string, several screens:** it takes the smallest budget among them (a name in the menu, the shop and the battle window), rows too: a newline in a string some window draws on 1 row wrote past its cell array (garbage, then a crash). More lines than the original is an error even for an unmeasured window.
- **No newline in the original** may mean per-item break tables (cell indices) or hand-placed cells wrap it: a `\n` then hides the rest; write the break table from the English.
- **Windows the script opens or resizes** (an open-window opcode with a size argument): scan the script for those opcodes and give their lines per-entry limits. A 20-character box once got the default 30. Before ruling one too narrow, try the op's always-zero arguments: one turned on the game's screen-edge clamp.
- **Scrolling and paged views** (encyclopedia, help, logs): scroll the longest marker to its last line. The scroll or page limit is often a separate table sized from the Japanese line counts; one article stopped scrolling before its end.
- **Buffers sized for the Japanese** cut or crash English that fits its box: a fixed-length copy (`memcpy` of 42 bytes), a name `strncpy`'d into a stack buffer below saved registers (a long name clobbered `$s0`: wrong plate, then a crash), a 64 KB script-load arena, a per-object glyph pool. Build a stress marker at 2–2.5× the JP bytes before the gate, disassemble each string's reader for fixed-count copies, and warp a line with each name code (`{px}`) in the real English build: marker builds replace those codes.
- **A group is one box per screen layout**, not per file: one pack drawn in upright and sideways boxes, measured as one group, let lint pass lines 5–15 px over. Split groups by a runtime signal (a rotation flag in the text log).
- Tag each limit in the window data as measured (with the shot) or guess. A LONG line against a guessed limit means measure it, not abbreviate.

**Done when** `boxes.py` exits 0 (every text group has a measured budget and a shot) and the torture line renders correctly.

## Checks

Wire all of these into the one-command check (Step 0) so the pre-commit hook runs them.

- **Text lint:** `tools/batches.py lint` (copied from `assets/batches.py`) checks control codes, printf conversions (only where the JP has them: elsewhere an English `%` is text), encodability, glossary terms and Avoid spellings, ordinals after variables, honorifics, leading/trailing blanks, stub last lines (a multi-line paragraph ending on under ~6 characters), Japanese left in `en`, and non-empty `jp` with empty `en` unless `script/keep_jp.txt` lists the id with a reason. Per game, fill its ADAPTER: pixel width from the font's width table (`width()`), lines per page, and:
  - **row width counts what the engine adds at run time:** cursor-advance codes at their cell count, and each variable (a name, a number, a called sub-string) at its **longest** English value, from a table of variable widths. A row exactly as wide as the box, followed by an explicit newline, wraps twice: the engine wraps on its own at the edge, and the newline then skips a row. Fail it like an overflow. One ceremony line was 27 cells as typed, but the longest spirit name made it 28, so its next line drew over it.
- **Box gate:** `scripts/boxes.py` over the exported text and `docs/boxes.tsv` (§Width gate): every group measured, every English line under its box's budget, no undetected self-wrapping box. A fix for one column (a special case, a per-column limit) means re-running it over every group, not closing the bug at that column.
- **Blind spot:** the checks above skip entries marked data. A script with odd-sized opcode arguments flips its text to odd offsets, dumps as garbage, and gets marked data: one game shipped its level-up talk in Japanese this way. `jp_left.py` over the whole text regions (both byte phases), with an honest known list (§Leftover Japanese), catches it.
- **Tests build their own ROM.** Build into a temp path inside the test (a module-scope fixture per language) instead of reading `build/*.sfc`: a stale artifact passes while the source is broken, and a missing one makes the test skip silently.
- **Keep output quiet.** Print errors and a count, and roll known-OK warnings into one summary line: thousands of warnings get grepped away, real ones included.
- **ROM-level checks:**
  - `scripts/romdiff.py` with an allowed-ranges file: nothing written outside text banks, pointer slots and free space. This catches writes that wipe flag bytes or graphics. Asm hook ranges come from the asm: assemble it onto an all-00 and an all-FF image and allow every byte either run changed.
  - **Log every write with the bytes it expects to replace** and pass the log as `romdiff.py ORIG NEW --writes build/writes.txt`. It then also fails when the original doesn't hold the expected bytes (wrong revision, stale address, a shift computed on an already-patched buffer), when a later write overwrote an earlier one, when two writes overlap, and when a changed byte has no write behind it. Route every write through one function, checksum and pointer fixes included:
    ```python
    def put(rom, off, data, by, orig=ORIG, log=WRITES):   # ORIG: the clean original's bytes, never the work buffer
        log.append("%X %s %s %s" % (off, orig[off:off + len(data)].ljust(len(data), b"\xff").hex(), data.hex(), by))
        rom[off:off + len(data)] = data
    ```
    For a fixed hook site, also assert the original bytes before writing (`assert ORIG[off:off+4] == bytes.fromhex("...")`), so a different revision fails at build time rather than in game.
  - **Every repointed pointer lands on a block header.** For each word in the original ROM that points at a moved block (script, string bank), assert the built ROM's word points at that block's magic (`PAC3`, a length header, whatever the format has). Search with flag bits masked: tables often keep flags in the top bits of the pointer (one GBA game's map tables: `0x88xxxxxx` NPC talk, `0x18xxxxxx` door scripts, read as `& 0x0FFFFFFF`), so a repointer that matches exact `0x08xxxxxx` words misses them. Keep the flag bits when writing the new address. There this missed 74 NPC/door events: talking to one NPC gave a permanent black screen, and the script tour never saw it because it starts scripts directly. Search every data range for them, not only the code literal pools; these tables sat just past the range the build scanned.
  - **Every text pointer slot holds its string's address, in the original ROM.** Before writing a slot, decode its original bytes and assert they give the address the string was extracted from, for every pointer form the extractor knows. One pattern took the address one byte early at 12 sites: the build overwrote an `LDA` opcode and every special attack froze. A write log can't catch this, because its expected bytes come from the same wrong offset.
  - **Every table the build writes, writes all its entries:** assert per table that the count written equals the entries with English. One insert step skipped a whole table (its field was named differently) and only a playtest found it.
  - **A code hook doesn't swallow a branch target.** For each overwritten code span, disassemble ±4 KB around it and fail if any branch or call (B/Bcc/BL, JMP/JSR/BRA, `j`/`jal`/`b*`) lands strictly inside the span: the game still jumps there into your hook's middle. A menu hook over E5A4–E5B1 ate the newline branch's target at E5AA, and every multi-line menu string lost its later lines.
  - **Relocated strings leave no reader behind:** after moving strings, scan the original ROM's code for references to each vacated address (16/24-bit literals, split bank + offset immediates like 65816 `LDA #bank` / `LDY #ptr`, ARM literal pools, MIPS `lui`/`addiu` pairs; `disasm.py xref` finds the ARM and MIPS forms) and fail on any the build didn't rewrite. A stale `LDA #$85` left one game's Load screen black.
  - Free-space overflow raises an error instead of silently wrapping. Assembler blocks can collide too: with asar, end each free-space block with `warnpc <next block's start>` (a new `org` silently overwrote the VWF width table and froze the game).
  - Graphics chunks stay inside the windows the code can reach.
  - For recompressed archives or relaid discs, compare decoded leaves as well: same leaf set, only intended leaves changed. A raw diff cannot identify which compressed resource was corrupted.
- **Leftover Japanese:**
  - text side: `batches.py lint`;
  - ROM side: `scripts/jp_left.py`. Best: `--slots FILE` listing every pointer slot your insert step writes, so only text a pointer reaches is reported (on one game 185 `--gba-ptrs` hits became 0 real ones); `--known FILE` lists intended-Japanese offsets to skip. On GBA without a slot list, run `--gba-ptrs` **without** `--orig`. Relocation leaves the old Japanese unreferenced, and broken pointers can land mid-line in it; `--orig` hides that case, because the bytes the pointer lands on differ from what was at that offset originally. Add `--halfwidth` for debug and system text, then triage, since it is noisier. With a one-byte-per-character table, `--tbl` over a whole ROM is all noise (any byte decodes): check only what a pointer, or the code that sets the text pointer, reaches;
  - runtime side: `drawlog.lua` + `jp_left.py --log` (`emulator-qa.md` §Hooks).
  - Text pre-rendered per string (built bytes are that string's own cell numbers): no byte scan applies to the build. Walk each slot's string and compare the cells it draws with the font's kana cells.
  - **A known-runs list (`--known`) needs a reason per run, never per location.** Never whitelist a run because it sits inside an extracted region, a translated block or a table. A run inside an extracted entry counts as known only when that entry has English and the old bytes are shown to be unreachable: relocated, with every caller repointed. A run inside an untranslated, data or keep-listed entry fails, unless the keep list names that exact entry. Regenerating the list must never accept new runs wholesale: print new runs, and add each one only after reading it (a baseline labelled by region once buried live level-up text).
  - A text-side check alone once passed with 3 Japanese lines still reachable behind a pointer table.
  - Run `jp_left.py` on the marker build too (phase 5), not only at release: what it finds there is text the extractor missed, found before translation instead of after.
  - Run it on each program file by itself (EXE, overlays, `arm9.bin`), not only on the ROM or disc image: `--sjis` also finds text stored one character per script record, but only in files up to 4 MB (bigger ones are too noisy, it says so on stderr). Expect noise in image and sound files; hits that read as words are real.
  - Scan decompressed text too (`jp_left.py` cannot see inside packed blocks), and once with `--kanji-runs --min 2`: the default needs kana in a run, so kanji-only names (castles, items, places) pass unseen; generate `--slots` from the built image's actual pointer locations.
- **Release gate:** `tools/release.py` (§Release) runs the whole chain, stopping at the first failure, so a release can't skip a step.

## Pitfalls that reached a user's playtest

Check for these before handing a build over:
- A menu froze when a description hit the wrap column.
- The VWF buffer was wiped by a window clear or map scroll, giving a black bar.
- A second copy of a string sat glued to a data table and showed garbage like "zb". **Search all copies of a string.**
- Text overflowed a fixed load buffer and showed garbage like "j)". Enforce buffer sizes in the build, including `sprintf` targets: an English `%s` argument longer than the Japanese overran a stack buffer and crashed.
- Names stored in save files showed the old names on old saves. Fix on load.
- Timed cutscenes cleared the page before English (2× the glyphs) finished typing. Measure display time per page, then halve the waits or speed up typing.
- Greedy wrap left one-word widows (or a word alone on an extra page) in ~40% of one game's sheets. Use balanced wrap: the narrowest width that keeps the row count (binary search). Settle it before the first tour: a wrap change re-tours everything.
- A fix applied to only one of two duplicate justify routines ("Sa ve").
- A moved string kept one stale pointer: strings can have several (MIPS `lui`/`addiu` pairs, ARM literal pools, a second table). Find all before relocating.
- A player-entered or renamed name broke after save → reload. Test the round trip for any name the game saves.
- Name entry: the letter grid and the confirmed name can come from different assets (a pre-rendered grid image, the font for the name). Changing one left the other Japanese or mismatched. Check the grid, editing, the confirmed name, its later redisplay in dialogue and menus, and the default name when the player confirms an empty entry.
- Headers and labels sat off-centre, and grey-out (disabled item) spans covered the wrong letters: both come from per-label tables sized for Japanese. Re-centre and regenerate the span tables from the English widths.
- Timers, counters and other digits the code draws were "translated". Keep native digits the code writes; translate only the text around them.
- Code that centres or steps by glyph count × a fixed cell width breaks with VWF or digraph text: choice rows computed `x = box + 40 − 6 × cells` (options off-centre or missing, 3 user reports), and a name-entry cursor moved in 12 px steps over proportional letters. Hook the shared routine to use pixel widths. Keep a fullwidth space the cursor sits in at its original width.
- Japanese reached a player through a green release gate three ways in one game: a byte-phase script misread as data, a known-runs list that whitelisted runs by region, and post-map screens no scene reached. See §Checks (blind spots, known-runs list) and `emulator-qa.md` §Text coverage (flow checklist).
- A box line fit with every value but the longest name, then overlapped when a player picked that name. Lint rows with variables at their longest value (§Checks).
- A format string sized for a Japanese label (`%s    %02d:%02d`, a 3-tile label) shifted the rest of the row: pad the English label to the same tile count, or change the format.
- An encoder that dropped empty lines changed the box height the game blits, so an old line stayed on screen: keep the source's line count.
- A string's end taken from its last byte (`FF`) ran into the next string when `FF` was a code argument (`{speed:FF}`): find the end from the decoded text's end code.
- "Free" RAM picked from dumps where it never changed was a buffer tail the game refills with the same bytes: upload records there crashed at random. Prove free RAM with a write watch (`watch.lua --var SPAN=1`) on the original across the whole scene tour.

Tool-side pitfalls:
- JSON written on Windows got CRLF and churned every diff: open writers with `newline='\n'`.
- Pillow text rendering differs between machines: use `layout_engine=ImageFont.Layout.BASIC`.
- Windows-reserved file names (`CON`, `AUX`, `NUL`, `PRN`, `COM1`) as scene or file ids break checkout; prefix them.

## Building on an earlier patch

When an older fan patch exists and the user wants to build on it:
- Apply the old patch to a clean original and use that as the base ROM; record both hashes. The identity test runs against the patched base.
- Diff base vs original (`romdiff.py`) to map what the old patch touched: text, relocated blocks, code hooks.
- Relocated text leaves its old Japanese orphaned. Once no pointer reaches it (`jp_left.py --gba-ptrs`-style check, or your pointer dump), that space is free for reuse.
- Ship one combined patch against the clean original, or document the apply order; credit the earlier authors.

## Release

- **Patch only, no ROM data:**
  - BPS for SNES (`scripts/bps.py make`, which re-applies, verifies, and refuses a patch carrying original ROM data; `bps.py audit ORIG PATCH` checks any BPS);
  - xdelta3 for disc images, NDS and >16 MiB GBA, with `-B <image size>` (by default it only matches within 64 MB, and moved archives made one patch 994 MB instead of 8 MB);
  - IPS only for ≤16 MiB legacy.
  - `scripts/patchaudit.py ORIG PATCH` (release.py runs it on every patch) fails a patch that carries original data: verbatim, or moved and then re-encrypted or re-encoded, which no byte compare sees (over `MAX_CARRY_MB`, 16 by default), and a plain-ELF PSP EBOOT. It names the files the bytes land in. Shipped examples: gloria v1.0 carried 427 MB (DATA.DNS re-encrypted at new offsets, plus the decrypted EBOOT); guardian v1.2 carries 124 + 169 MB of re-encoded FMV. Raising the limit is the owner's ruling, in `docs/decisions.md`. A few 512-byte blocks "carried verbatim" in redrawn graphics (tilemaps and tiles that also exist elsewhere in the original) can be xdelta's default `-9` storing a block it did not match, not moved data: `assets/release.py` encodes with `-W 67108864 -I 0` (no such block left in 15 games, 3 s to 2.5 min; the deeper `-C 8,1,4,65536,...` search ran out of memory on discs). Re-encode with it before anything else; do not raise `--max-carry` or skip the audit for it.
- **Player-visible waivers go to the user before `tools/release.py`:** collect them from `docs/polish.md`, `docs/bugs.md`, the textcover and `jp_left.py` waiver lists and what the QA briefs call intentional. Ask about each one `docs/decisions.md` has no ruling on, with what fixing it would take. Record the rulings there and list the accepted ones under known issues in both READMEs. No script checks this.
- Fix the SNES checksum in the release step (`bps.py snes-checksum`), not in the build, so the identity build stays byte-identical.
- **README** (the repo's `README.md`, filled in from the template, and the zip's):
  - a "Translation status" table (template has it): each part of the game (dialogue, menus, graphics, name entry, songs/credits) and whether it is translated or left in Japanese, from `jp_left.py` and `docs/status.md`, not memory;
  - base ROM name, size, CRC32/MD5/SHA-1 (No-Intro name for carts, Redump link for discs);
  - patched CRC32 (in the zip's README, write `{BASE}` / `{PATCHED}` / `{VERSION}`: `release.py` fills them per version);
  - which emulator it was tested in;
  - a cold-boot note;
  - known issues, credits (respect prior patch authors), AI-assistance disclosure;
  - "unofficial, no pre-patched ROMs".
- **`tools/release.py`:** copy `$SKILL/assets/release.py` (a repo that already has one: merge the missing gates into it, don't overwrite) and fill its CONFIG (build, tests incl. `batches.py lint`, smoke, `jp_left.py`, `textcover.py`, `boxes.py`, debug-off check, SNES checksum as `finalize`). `python -X utf8 tools/release.py --version X.Y` then runs them plus the built-in checks (every `work/qa/**/manifest.tsv` through `qa_gate.py check`, the page screenshots below, `docs/polish.md` and `docs/bugs.md` ticked (fixed or `waived: reason`), the NDS menu title, for `.nds` builds the `nullread` and `melonds` steps (`platform-nds.md` §Console-only freezes), no README placeholders, original matches `rom.sha1`), makes the patch, re-applies it to a clean original and compares, and zips. Keep the playable patched image in `build/` (the user tests from it); the zip holds only the patch.
- Release dirs stay local and gitignored. Publishing is the user's call.
- **Free the disk after a release:** `python -X utf8 $SKILL/scripts/clean.py .` lists, `--yes` deletes; not a game's own older `tools/clean.py`, which also deletes what the next release's gates read. A project's own gate keeps its record as a text file under `work/qa/` (not `.log` or `.lua`), or the clean deletes it.
- Retire a superseded QA round by renaming its `manifest.tsv` to `manifest.tsv.retired`: release.py and the guard check every `manifest.tsv` under `work/qa/`, archive folders included.

## Page screenshots

mtlgames.org shows the first 4 images by name in `docs/screenshots/`. Once `qa_gate.py check` passes, copy 4 full frames (title, dialogue, play, menu) of the final English build from `work/states/` or the QA run dirs to `01-title.png`, `02-dialogue.png`..; look at each and commit them. `release.py` and the guard (`gh release create`) stop without 4. An unattended run picks them itself.

**A released game that has none, already cleaned:** don't rebuild, and don't run the full check. Of several games, do those that need no emulator first: slots can be busy.

1. Look first: `clean.py` keeps `work/states/`, where `scene_states.py` leaves a PNG per scene, and the images the QA manifests and `boxes.tsv` name (`work/qa/tour/<scene>/final.png`, sheets). Use one only if no later commit changed its text or art: `git log -p --since="<PNG date>" -- script gfx fonts tools` (this repo's folders). A sheet of native-size frames will do: cells sit w+2 by h+2 apart; cut the frame at exactly w by h (`sheet.py --crop` output has a 2 px border). No emulator needed if 4 are good.
2. For the missing ones, patch the user's own dump with the released patch (after `fetch_emu.py` for the emulator and, for discs, `xdelta3`): `xdelta3 -d -B <dump size in bytes> -s rom/<dump> release/<patch>.xdelta build/<name>`, with the `<name>` the repo's `.cue` or AGENTS.md uses, or `bps.py apply rom/<dump> release/<patch>.bps build/<name>`. One disc is enough. Capture a scene from its kept savestate (`emu.py --state-in work/states/<scene>.<ext> --frames 60`, seconds) only if the state is newer than the last text or art change, since it holds text already loaded; else with the Warp line in AGENTS.md, taking the scene's frames and memory card, if listed, from `tools/debug/scenes.*` (columns can be empty).
3. Commit the images only, without the hook, whose check needs the build and proof shots the clean deleted (the owner allows `--no-verify` for a commit of page images alone, nothing else): `git add docs/screenshots && git commit --no-verify -m "Add page screenshots" -- docs/screenshots`. `git show --stat` must list only images.

## Publish (only when the user asks)

1. Owner: the account the user names. If they named none, use the owner of the sibling game repos (the template's), and confirm before creating anything: one repo was created under the wrong account. Push with that account's token (`GH_TOKEN=$(gh auth token --user <owner>)`, or `git -c credential.helper='!gh auth git-credential' push`) when the SSH key belongs to another account.
2. Repo `<game-slug>-en`, public, with topics `fan-translation` and the platform (lowercase, e.g. `gba`), its genre (below; no others) and description `English fan translation of <Game title> (<platform>)`: the real game title, never the repo slug (the localization site and its cover bot read the title from it). LICENSE and `.github/FUNDING.yml` come from the template. So does `README.md`, with placeholders to fill in from `docs/` before anything goes public; the guard blocks a release or a switch to public until they are gone.
   **Genre topic, required:** it is the only place mtlgames.org gets the genre from; without it the game shows none. `gh repo edit <owner>/<repo> --add-topic <genre>` (keeps the topics already there, safe to rerun). Pick one, or two if the game clearly is both, from what the script and brief show, never from the title. Spelled exactly: `rpg`, `tactical-rpg` (grid or squad RPG battles), `strategy`, `adventure-visual-novel` (menu-driven adventures, visual novels), `simulation` (includes raising and dating sims with schedules or stats), `action` (includes platformers, beat-em-ups, action adventures), `fighting`, `shooter`, `puzzle`, `board-card-party` (includes minigame collections), `music`, `racing-sports`. If none fits, set none and write "Genre: none fits" with the reason in the release report.
3. History holds no ROM, save, savestate or disc image: `git log --all --stat` and check the extensions.
4. `git fetch` and rebase before pushing.
5. First `gh repo view <owner>/<repo> --json repositoryTopics`: stop unless it lists a genre from step 2 or the release report says none fits. Then `gh release create vX.Y <zip> --title ... --notes-file notes.md`, notes with the base ROM hashes and the patch SHA-1. The guard blocks it until `qa_gate.py check` passes and the 4 page screenshots are committed. If the user runs it themselves, give the command as one line.
