# Emulator QA reference

`scripts/emu.py` boots a ROM headless (SNES/GBA: Mesen, NDS: DeSmuME, PS1: PCSX-Redux, PSP: PPSSPP), plays a route, shoots and exits with a real code. Run `emu.py --help` for flags, route format, buttons per system, save locations, exit codes and emulator lookup. Once per new emulator: `emu.py ROM --out work/qa/selfcheck --selfcheck`.

## QA order (cheapest first)

1. **Text side:** the lint and leftover-Japanese regex in the build check. Free; catches most overflow. Then text the extractor never listed, which no check in the build can see: `python -X utf8 $SKILL/scripts/jp_left.py ORIGINAL --outside RANGES.txt (--sjis | --tbl jp.tbl) --limit 0` (§Text nobody extracted).
2. **Smoke** after every build you hand over.
3. **Stress saves for all menu text** (§Stress saves): one route per save opens every menu. Only failed screens go to the eye.
4. **Targeted routes:** one per changed dialogue scene, from a debug-tool state near it, shots every 30–120 frames, `--sheet`, read the **one** sheet.
5. **Broad tour:** only after layout/wrap/engine changes, against a baseline (page counts or band-diff hashes per scene). `qa_gate.py scope` lists the scenes a rebuild needs re-toured.
6. **Agent playtest** (§Agent playtest): phase 9 needs one pass over every chapter on the release candidate. It reaches what warps don't (level-ups, name tokens after name entry, chapter-end credits).
7. **The user's playtest** last, only for feel and pacing.

## Debug tool (phase 2, one per game)

Before translating, build `tools/debug/`: one entry point that boots cold and lands on any scene, menu, shop, battle or ending by name. Copy `$SKILL/assets/warp.lua.template` to `tools/debug/warp.lua` and fill its `PROJECT` blocks.

```
python -X utf8 $SKILL/scripts/emu.py rom/game.sfc --out work/qa/warp --script tools/debug/warp.lua --var "SCENE='ch3_castle'" --frames 900 --sheet
```

- **The scene list** (warp.lua's `SCENES` table: the RAM writes per scene; `tools/debug/scenes.tsv`: the flag proving each is reached, and its frame budget when it differs from `--frames`; give the English build headroom, its longer text arrives later). Cover every chapter, every menu and submenu (config and controller screens too), every shop and battle type, every special attack or skill family, every minigame and casino, every ending and the credits: players found bugs in exactly these while tours stayed green. **Every list screen gets a scene that opens an entry** (mail, quest, item or card description, log or bestiary page), the longest one. Grow it whenever a bug report names a place it can't reach. Chapter entries enter the way the game does (story select, or flags then finishing the previous chapter's last event) so the chapter card and intro play.
- **warp.lua** waits for a safe screen by a RAM flag, not a frame count. When poking the state byte does nothing (a handler that never returns to the dispatcher), write it from an `L.on_exec` hook on the dispatcher, or inject the event script's own jump op at the interpreter's PC (check the reader's argument byte order first). Text that looks like a broken font after a warp can be a state value the chapter's tables don't define: dump those tables before debugging the text path. A boss's defeat needs no win: force the state a lost fight enters, on the object whose state log then advances (not always the one holding the boss type). Shoot from the warp on (`--shot-every`): an end screen "still showing" may have scrolled past. A row that "does nothing" may open an empty list (built from save bits a warp never set) or sit behind a story flag: check the count and set the flag. A script-triggered overlay (event banner): hook its handler's call and rewrite the id register on any scene that shows one (47 banners from one stage). Opt-in `GOD` (pin HP or a timer so `--mash` routes survive fights), `NOENC`, `FAST` (instant text, max stats, all items).
- **String viewer** (build it with the warps, not in phase 8): from an exec hook where the game opens a text box, swap in any string id (pointer register or the script op's argument), page through it, then the next id, so one cold boot per block shows every string through the game's own box, logged for `textcover.py` and shot for the sheets. Coverage then is one run plus warps for what it can't show (flow screens, graphics, menus built in code). Across 25 games coverage was a quarter of phase-8 time, closed by warping scene after scene (one game: 1,843 unshown strings over 15 worker sessions); 10 projects ended up writing a viewer late (`textforce`, `msgforce`, `msgview`).
- **Find the values:** GameFAQs and cheat databases first (never tcrf.net): existing codes often are the addresses, and many Japanese games keep a debug menu, level select or sound test. Then `ramsearch.py` over `ramdump.lua` dumps, `watch.lua` for who reads them, the disassembly for the event-flag array. A debug menu re-enabled by a ROM patch goes in a debug build only.
- **No Lua (PPSSPP):** a Python script imports `psp.py` (`sys.path.append`: SKILL.md) and pokes RAM over its WebSocket (`memory.write`), or CWCheat codes go in `memstick/PSP/Cheats/<GAME_ID>.ini`. `scene_states.py` doesn't cover PSP.
- **State library:** `python -X utf8 $SKILL/scripts/scene_states.py regen tools/debug/scenes.tsv --rom build/game.sfc --warp tools/debug/warp.lua --out work/states --jobs 3` after engine, font or graphics changes. Each state is proven by its scene flag: a title menu whose default depends on existing saves once made every state of a route silently wrong. To stop a pool, kill its python first (killed emulators only make it start the next scenes), and never point two pools at the same `--out`.
- **Save fixtures:** warp to a save point, save in game (a warp straight into the save menu can draw it and never write), keep the save the game wrote as `work/saves/<scene>.<ext>` (where it lands: `emu.py --help`). It holds no ROM pointers, so it survives rebuilds that break savestates; boot it with `--sav`.
- **Save editor (`tools/debug/save.py`):** sets stage/chapter, story flags, inventory, money, levels and names, then fixes the checksum. Use it for stages a warp can't reach and for §Stress saves. Map the layout by diffing two game-written saves that differ by one known change (buy an item, gain gold, rename, clear a chapter); find the checksum in the game's save routine (`watch.lua` on the SRAM/card write; PS1 cards also need the frame XOR). Start every edit from a game-written base, never zeros. Prove each edited save loads to the field: `scene_states.py regen tools/debug/scenes.tsv ... --sav-cases "work/saves/*.srm" --sav-route "<title > Continue > slot>" --sav-flag ADDR=VAL`. Keep the field map in `tools/debug/save_layout.*`.
- **Done when** `scene_states.py regen` exits 0 for the whole list (each scene with its proof shot), and the command is in the instructions file so a fresh session uses it instead of asking the user for saves.

User saves, memory cards and states still help (ask once at project start), as does `--state-every N` along a long route. Neither replaces the debug tool.

## Stress saves (phase 8)

A normal playthrough never fills every slot with the longest names. One save per case, `work/saves/stress_<case>.<ext>`, from the save editor (or `FAST`-style RAM writes until there is one):
- **Longest text:** `boxes.py TEXT.tsv BOXES.tsv --widest 3 --widths W.tsv` picks the widest strings per group by rendered width; put them in every inventory/equipment/skill/spell slot, plus the widest key items and status effects. If the widest fits, the rest fit; the width lint covers the others.
- **Full lists:** every item, spell, party member, full bestiary/journal (scroll arrows, page counts, last row).
- **Max numbers:** max money, quantities (99/999), level, HP/MP, stats, play time; also 0 and 1 for singular/plural lines ("1 potions").
- **Names:** max-length names in the widest glyphs (`WWWWWWWW`) and an empty or 1-letter name, then dialogue that inserts them.
- **Stage:** one save per chapter or flag set that changes menus, shop stock or party.

**Vary the state, not only the screen.** A screen that passed in one state is unchecked in the others. For each screen that shows a name, a stat or a list, write down what it reads and give each value its own case (one change at a time; no need for every combination):
- a premade name and a typed one;
- each job, class or playable character, on every page that names it;
- the first and the last record of each table it shows;
- 0, 1, 2 and the most allies or party members;
- the same screen again after each other page that opens from it or over it was opened and closed: a page can leave its tiles, font or buffers behind.

Route each through every menu, shop, status, equip and save/load screen (the load screen shows names, place and time too), shoot, and send the sheets to the visual-QA gate with every name or number field as a zoomed crop (`sheet.py --crop --zoom 2`): reviewers of whole sheets passed 10/10 while a 12-letter name ran over a Lv label. Add a case whenever a bug report names a menu state these miss.

- Boot cases with `--sav`, not savestates: no regen between text-only builds, and cases run as parallel cold boots. `scene_states.py regen ... --sav-cases "work/saves/stress_*"` proves they still load.
- Machine check first: `vramtext.py` (§Screen tour) and `textcover.lua`. Only failing screens plus one sheet per menu go to visual QA.
- After a fix, re-run only `textcover.py work/qa/stress <that run's strings.tsv> --runs-for ID,ID`; the full set after font, VWF or menu-code changes.

## Screen tour (the debug tool plus a text check)

A project `tools/tour.py` forces every screen of every case, then **reads the text back from video memory** instead of trusting screenshots.
- **Force, don't play:** an `on_exec` hook where the game picks its string writes the selector (team, mission, ending flags) first. Each case is its own cold boot, so cases run in parallel.
- **Dump when the writer finishes** (or a fixed number of frames after it): typed, scrolled or faded text is never whole at one frame, and a window can open seconds after its text is drawn (save a state at the draw and step from it). Dump with `ppudump.lua` / `L.dump_ppu`, then `python -X utf8 $SKILL/scripts/vramtext.py DUMPDIR --text TEXT.tsv --sheet` (SNES; without `--text` it lists the map rows to write `TEXT.tsv`). Every text id must also be shown once (§Text coverage).
- **Which string was shown:** log the writer's pointer register at its entry (Mesen keys `cpu.dbr`, `cpu.x`, `cpu.y`) rather than a copy in a task slot, and map it to an id from the build's own layout.
- Keep screenshots per case; the tour exits non-zero on any failed case so the release gate can use it.

## Making long tours and string-viewer runs faster

Measured on a 20-thread machine, 12 viewer blocks (cold boot per block), unthrottled DeSmuME:
- Emulator count is the lever: 3 parallel took 1988 s, 10 took 1202 s. Time is spent inside the emulator, so a faster launcher script (Rust, etc.) gains nothing.
- SNES/GBA: `mesen-headless` (beside Mesen.exe) halved an 8-parallel tour block (52 s to 26 s, 831 MB to 237 MB). `--script`/`--var` runs start Mesen's debugger for the Lua hooks and cost ~10-45% more CPU than plain route runs: keep probes off tour runs that only need shots.
- NDS: `desmume-headless` (beside DeSmuME.exe) cut 8-parallel runs from 31 s to 5 s (3,000 frames, shot every 300) and from 61 s to 18.5 s (2,930-frame route, shot every 60), 2.2 GB to 1.35 GB. Route runs skip drawing frames nobody shoots; `--script`/`--var` runs also auto-skip unshot frames via `emu.skipframe()` whenever the script doesn't shoot/save/stop dynamically (override with `--var SKIP_RENDER=1`/`0` or `L.skip_render(bool)`).
- An adaptive count (ramp up while CPU is idle, back off when busy) took 1295 s: no better than a fixed 8-10. Don't build one.
- DeSmuME.exe's frameskip setting changed neither the shots (byte-identical) nor the time. Don't bother (desmume-headless skips by itself).
- Past ~10 parallel emulators some runs hang. Give every block a timeout and one automatic retry of just that block, and make a hung emulator's log and dir safe to delete (kill it first; Windows holds the log open).
- **Taming CPU spikes (Windows):** `emu.py` and `psp.py` launch emulators at `IDLE_PRIORITY_CLASS` (yields immediately to foreground apps). Lower `EMU_SLOTS` (e.g. `3`–`4`) to cut concurrent load with a small wall-time hit, or set `EMU_CPU_CAP=50` (`1..99`; `0`/`100` = uncapped) to hard-cap combined headless emulator CPU usage across all parallel runs via a shared Windows Job Object.

`scripts/pool.py` enforces the first and last points: `run_pool(...)` caps workers (min(10, cores/2)), `run_cmd` kills a hung emulator's process tree at the timeout (time queued for an emulator slot doesn't count), failed jobs retry once alone, and a job whose `marker` holds the same `key` is skipped. Build every tour or viewer runner on it instead of a hand-rolled pool. Make `key` the hash of that job's own strings plus the font, engine and build code, never the whole build, so a one-line text fix re-runs one or two blocks (the skip logic is selftested; its time saving is not yet measured).

Untested ideas, worth trying before a big tour round and keeping only if timed:
- **Resume from a savestate** taken at each scene or block start instead of cold-booting and warping every time (regenerate after any font, graphics or code edit).
- **Advance when the text box finishes** (a writer-done flag or a pixel-stable check) instead of holding a fixed frame count.
- **Drop repeat shots** (same hash as the previous shot) before they enter contact sheets: it shortens review, not emulator time.

## Text coverage (phase 8, a release gate)

A tour proves only the screens it visits. Coverage lists the text it never reached, which becomes new scene-list entries. Run the string viewer (§Debug tool) first: it reaches most strings in one pass, so the misses left are the screens it can't draw.

1. Every build writes `build/strings.tsv` (`id<TAB>hex address`) from its own layout. Copy it into each coverage run's dir: addresses go stale after edits, and `textcover.py` reads each log with the nearest copy above it, so older runs keep counting by id.
2. Log reads on every warp or tour run, one `--out` per run under one directory:
   - Mesen: `--script $SKILL/scripts/lua/probes/textcover.lua --var "RANGES='83AA38-83BE32'"` (reads through any bank mirror log inside the range). Hold text on screen long enough to read (raise the warp's hold). `drawlog.lua` (§Hooks) logs the same lines.
   - Other emulators: log `TEXT <hex address>` from the project's text hook. Compressed or RAM-buffer text: log ids from the decompressor or writer (`TEXT <hex id>`) and list those ids in `strings.tsv`.
3. `python -X utf8 $SKILL/scripts/textcover.py work/qa/cover build/strings.tsv --waive docs/text_unshown.tsv --mask 0x7FFFFF` until it exits 0.
4. Add a scene per group of missing ids and re-run. Event lines a warp never plays through (it stalls on maps and travel screens): from an exec hook, rewind the event interpreter at its next-op read and step the message op over every slot of the loaded block, each line through the real box. Waive only what you can show is unreachable, with the reason. **No blanket waiver for tables or the executable** ("loaded at boot, menu tours show them" waived a mail table no tour opened). When per-string reads can't be logged, each text group still needs a shot: `docs/boxes.tsv` + `boxes.py` (`pipeline.md` §Width gate).

A first-byte read proves a string was reached, not drawn correctly; the sheets judge that.

**Coverage only lists what `strings.tsv` lists.** Text marked data, text drawn as graphics and screens shown only after an event are missing from it. Three more gates:
- **Text nobody extracted** (next section).
- **Flow checklist.** Warps skip the screens the game shows *between* scenes. Give the scene list one scene per routine event, played out to the end rather than warped past: battle or map won and lost, level up (every stat line, a spell or skill learnt), item obtained, results or score screen, game over, save and load, shop and inn, chapter cards, ending and credits. Where a real event is out of reach, force it: write the event's RAM values (stat deltas, flags) from the hook and call the event script, so every branch draws.
- **Graphics on every flow screen.** Compare each checklist shot with the original's (§Visual QA, JP reference tour): Japanese drawn as tiles shows only there. Trace each with `vramfind.py` and add it to the graphics list. PPSSPP has no Lua, so a PSP project needs another log source or a waiver for this gate.

## Text nobody extracted

A line the extractor never listed stays in Japanese, and no build gate, coverage run or width check can name it. Run this at the start of QA: it reads files only and takes seconds. Don't write your own scanner.

1. One `lo-hi` hex line per extracted string (offsets in the file you scan), from the extractor or the repo's text files: `RANGES.txt`.
2. On the ORIGINAL dump and on each unpacked file, with that file's own ranges:

   ```
   python -X utf8 $SKILL/scripts/jp_left.py ORIGINAL --outside RANGES.txt --tbl jp.tbl --limit 0
   python -X utf8 $SKILL/scripts/jp_left.py ORIGINAL --outside RANGES.txt --sjis --limit 0
   ```

3. Read every line above `less likely`, skim the rest. Dots-only and one-kana lines count: `・・・` is a line someone says.
4. Strings the game drew, where a Lua hook exists: run the JP reference tour (§Visual QA) and a long `--mash` run on the ORIGINAL with `drawlog.lua` (§Hooks), then the same command with `--log DIR` in place of `ORIGINAL`.
5. Each real line: shoot one in the build to confirm it is still Japanese, then report the whole table it sits in. The rest get a reason in `--known FILE`.

## emu.py

What `--help` doesn't tell you:
- Hold a press 4–6 frames; a 1-frame tap is often missed. Some menus drop presses closer than ~40 frames: space cursor moves (`8 right;45 -`).
- Wait on the screen you need, not a frame count: a rebuild or another emulator shifts fixed counts. (emu.py zeroes SNES RAM at power-on, so one route on one build replays the same game state; a shot can still land a frame early or late, since Mesen screenshots asynchronously.) Bisect the same way: test a pixel or RAM flag at each step, and read each FAIL's shot: English text timing shifts RNG, so a route that plays can fail elsewhere (an enemy cut-in).
- **Fades and scrolls:** shoot every 1–2 frames through the transition; a 60-frame cadence skips the half-drawn box or wrong tile.
- `--mash` needs `--frames`; leave release frames between presses. Some games advance on B, not A.
- `--var` globals are shared by every `--script`: give each probe's variables distinct names (one probe's `FROM` overwrote another's).
- Redirect emu.py and build output to a file, never `| tail`: the pipe hides the exit code (a failed build left the old ROM in `build/` and it got tested).

**Savestates:**
- **States keep the old VRAM and code:** after font, graphics or code edits, regenerate them from a cold boot (`scene_states.py regen`). On games that load from a file table (disc, NDS filesystem), a state can hang after a rebuild moves files: regenerate rather than debug the build.
- User-made states are the fastest reproduction: ask for them with a bug report.
- **A player's Snes9x/RetroArch state (SNES)** runs in Mesen: `s9x_state.py PLAYER.state work/p`, then `--script probes/s9x_load.lua --var "BASE=[[abs/base.mss]]" --var "S9X=[[abs/work/p]]"` (no `--state-in`), where `BASE` is your own Mesen state in the same game mode (battle, map, menu). Game logic runs true, so trace the text lookup with `L.on_exec`. PPU/DMA registers, CGRAM, OAM and the APU aren't copied, so the picture can go black after a mode change the base wasn't in. A state saved at NMI entry works.

## Hooks (`--script`)

The `L.*` API is in `emu.py --help`; dump file layouts are above `L.dump_ppu` in each `lua/*_lib.lua`. Quirks:
- `L.on_read/on_write(lo, hi, fn(addr, ...))`: Mesen passes the value; DeSmuME passes (addr, size) and fires for DMA too; PS1 needs `--debugger`.
- `L.dump_ppu(prefix)`: SNES adds `.ppu.txt`, GBA/NDS `.io.bin`; PS1 writes only `.vram.bin` (palettes live in it). A relative prefix lands in `--out`. `L.dump_ram`: SNES WRAM 128 KB, GBA EWRAM+IWRAM, NDS 4 MB, PS1 2 MB.
- **Mesen:** `L.on_exec(lo, hi, fn)`, `L.rom_off` (any mapping), `L.save_state/load_state(path, done)`. SNES ROM, WRAM, SRAM and I/O hooks fire through every bank mirror and pass `fn` the address inside `lo..hi`; a read/write `fn` that returns a number replaces the value. Raw `emu.addMemoryCallback` on the CPU bus misses mirrors. Mesen's working folder is its own: `dofile(ROOT .. "tools/debug/x.lua")` (`ROOT` = emu.py's cwd).
- **DeSmuME:** `L.on_exec(addr, fn)` (stock needs `--debugger`; the QA fork fires under JIT but can miss, §DeSmuME); registers via `memory.getregister("arm9.r0")`/`setregister`; Lua 5.1 (no `//`, no `goto`); QA fork only: `L.save_state/load_state(path)` from `L.on_frame`.
- **PCSX-Redux:** `L.on_exec(addr, fn)` needs `--debugger` (stock: the interpreter, ~8x slower; QA fork: near full speed) and must be registered at script load, not from `L.on_frame`. RAM via `PCSX.getMemPtr()[addr & 0x1FFFFF]`, registers via `PCSX.getRegisters()` (writable in an exec hook, before the instruction runs: `GPR.n.s3 = 59` forces a switch case no scene reaches). A Lua write to code that has already run does nothing until `PCSX.invalidateCache()` (the CPU keeps the compiled or cached copy, `--debugger` or not).

**Probes** (`$SKILL/scripts/lua/probes/`, usage in each header): `watch.lua` (PCs touching `WATCH_LO..WATCH_HI`; each PC logs once per burst of frames, so a copy loop looks like one byte: `--var SPAN=1` logs each PC's address range), `ramdump.lua` (for `ramsearch.py`; confirm a hit by poking it and watching the screen), `ppudump.lua`, `snes_romreads.lua` (text, font and graphics readers; also one line per PC), `snes_dmalog.lua` (a ROM source means raw tiles, a WRAM source means decompressed first), `textcover.lua`, `drawlog.lua`, `nullread.lua` (NDS, through `nullread.py`: `platform-nds.md` §Console-only freezes).

**Runtime leftover-Japanese scan** (Mesen SNES/GBA; PCSX-Redux with `--debugger` and `PTR` naming the string register, e.g. `'a2'`): `emu.py BUILT --out D --mash 40 --frames 30000 --script $SKILL/scripts/lua/probes/drawlog.lua --var DRAW_PC=0x...`, then `jp_left.py --log D (--tbl T | --sjis)`: exit 1 lists Japanese actually drawn, exit 2 when no string was logged at all. `T` is the table the build draws with (an English font remaps codes: tybo's `jp.tbl` read its English as 1456 lines of kana). Hook the routine the RE notes name (one called per character logs each string once); set `PTR`/`EOS` to its pointer and terminator. A patch that moves English behind a "continue at" code needs `--var "JUMP='F3=A0'"`, or only the stub is logged and the scan passes blind. Give the table's control codes their argument counts (`F9={pause:1}`), or arguments read as kana.

**Freeze check:** `python -X utf8 $SKILL/scripts/freeze.py work/states --rom BUILT --route-str "8 up;30 -;8 a;60 -" --out work/qa/freeze --jobs 3` (stuck cursors, black screens unit tests miss).

## Reading screenshots economically

- **The controller doesn't review sheets; reviewers do** (`vqa.py`, §Visual QA). Over 25 games, images were 45% of the phase-8 controller's context (8,327 sheet reads, ~24 a session); sessions filled ~200k tokens in ~25 minutes and 62% ended on the context limit, 14 restarts a game. Read verdict text; open a crop (`sheet.py SHOT --crop x,y,w,h --zoom 2`) only for the issue you are fixing, and a proof shot only to confirm a warp landed.
- Read the sheet, `--div 1` for small-text verdicts; open a full frame only when a tile shows a problem.
- Open a PNG only after the command that writes it has finished, never in the same parallel batch.

## Long runs (tours, warps, coverage, verdicts)

93 of 347 phase-8 sessions lost a run to low memory or a full disk, most restarted from zero.
- Claude Code reaps `run_in_background` shells under memory pressure (a 534-scene warp batch, twice; verdict runs while idle), and an Orca or agent job kills its children when it ends. Start anything over ~10 minutes detached: `Start-Process python -ArgumentList '-X','utf8',... -WindowStyle Hidden -RedirectStandardOutput work/qa/run.log` (Windows) or `setsid nohup ... > log 2>&1 &`, note its PID (`-PassThru` and `.Id`; `$!`) to stop it by, then watch its log.
- Make it resumable: one output per item, skip items whose output is newer than the build (`scene_states.py regen --resume`; a project tour does the same), so a killed run goes on where it died.
- Free disk before a long run: old `_run/` dirs, states of past builds, frame dumps already made into sheets.
- **Before every tour round** (not at the end of the project; one round's frames ran to 12 GB): `prune_runs.py work/qa/cover/<past rounds>.. --refs docs/status.md "work/qa/verdicts/*.tsv" --yes`. It deletes their frames, sheets and states and keeps every log, so `textcover.py` and `qa_gate.py init --cover` still read them. Paths cited in `--refs` stay. Leave the last reviewed round out of the list as the baseline to compare against.

## Visual QA (phase 8: reviewers read the sheets, a gate counts them)

The implementer skims under context pressure, so read-only reviewer subagents read the sheets and `qa_gate.py` makes "done" countable.

1. After every tour: `qa_gate.py init work/qa/manifest.tsv work/qa/tour --build build/game.sfc --text-src "script/**" --export build/text.tsv --cover work/qa/cover --strings build/strings.tsv` (`--glob "*.png"` when sheets aren't `*sheet*`). Always pass `--build`, naming the file the release ships (release.py's `BUILT`), never a copy: without it, or with a frozen `tour12.sfc`, unchanged sheets pass on a build nobody looked at.
   - **Scoped re-tours:** after a rebuild, `qa_gate.py scope work/qa/manifest.tsv` lists what to re-tour; re-tour those (`tour.py NAME..`), init, review. Never judge a build "text-only" by hand.
   - **Readable sheets:** dialogue as text-box crops (`sheet.py DIR --crop BOX --zoom 2 --cols 2`), menus full frames at `--div 1`. Reviewers pass half-size sheets they can't read.
2. **JP reference tour:** run the same tour on the original ROM into `work/qa/tour_jp` once, so reviewers can tell the game's own behaviour from a translation bug. Pair each sheet with its JP twin (`sheet.py --compare`): a name one row high passed four phases of sheets read alone. Name the ROM in every tour command (emu.py prints it): a tour defaulting to the original ran "English" tours on Japanese and passed.
3. `qa_gate.py todo work/qa/manifest.tsv work/qa/verdicts --out-dir work/qa/chunks`, then `vqa.py <review agent> work/qa/chunks/chunk_<round>_*.txt --verdicts work/qa/verdicts --brief docs/visual-qa-brief.md --glossary glossary.md --jp work/qa/tour_jp` (brief: `$SKILL/assets/visual-qa-brief.md` copied to `docs/` with the game's standing non-bugs). It sends 8 sheets per reviewer call, 3 calls at a time, each paired with its JP twin and zoomed when small, retries skipped ids and writes one verdict file per chunk; 13 of 25 projects had written this loop themselves. On 175 labeled sheets from 23 games it found 68-78% of confirmed defects where 30-sheet chunks found 59-68%; reviewers miss at random, so the release-candidate round runs `--passes 2` (78-85%, false alarms 10% -> 15%). Subagents (Claude Code with no harness) can take a chunk each instead; turn a report into verdicts with `qa_gate.py verdict REPORT.md VERDICTS.tsv --polish docs/polish.md`. Re-tours cost little review: a sheet whose pixels match one that already passed is carried (`qa_gate.py` help).
   - **One chunk per screen group first** (dialogue, moves, menus..): when the same defect shows on half or more of a group's first chunk, hold that group's other chunks until the fix is built, since the fix redraws them all; send every other group now. Two rounds in one project re-read 550 dialogue sheets for one label on a shared panel. Held sheets keep no verdict, so `check` still wants them all.
   - **Dialogue re-reviews without images** (one window at a fixed place, solid ink colour): for re-reviews only, after one full image round of the game; the first review stays with images. `boxcmp.py` checks each raw frame against the current translation glyph by glyph; build the sheets from the frames it doesn't call `ok` or `typing`. All of these must hold:
     - After any change to the font, letter spacing or name plates, images again for every box type and name plate, and the font sheet at 3x: the script's table comes from the game's own font and spacing, so a bad glyph or gap matches itself.
     - Text and plate positions come from the original's frames or a stated rule ("centred"), never measured from the English frames: that makes the fault the expected result.
     - LINES.tsv comes from `script/` as it is now, never from the build: that is what catches a stale string.
     - Only lines whose text or wrap changed are read as text: `id, speaker, JP, EN` with the breaks as drawn, **two** independent passes (one pass missed 5 of 27 accepted defects, two missed none), and for changed text **one more for meaning only**, rows in play order, told to ignore breaks. Count a break flag only for a fault the project accepts (its brief and polish notes); the rest is noise.
     - Everything outside the text area (window frame, plates, HUD, art) still goes through sheets, and a line NOT SHOWN anywhere stays open (§Text coverage).
     - **Two trials against image review** (dialogue only, new tokens):

       | | Re-reviews: images | Re-reviews: script | Setup | What the script missed |
       |---|---|---|---|---|
       | PS1 game | 6.0M (two rounds) | ~0.6M (leftover sheets estimated) | 0.12M | portraits behind a widened plate, pieces of older plates on 98 sheets, 3 wrong lines (the meaning pass, added afterwards, caught 2) |
       | PSP game | 1.94M (one round) | 0.09M | 0.05M | too tight a space before "j", chatter plates off centre |

       On the PSP game 328 of the 351 breaks both passes flagged were not faults the project accepted; of the 24 that were, they flagged 22 and image review 2.
   - **Don't thin re-reviews to a sample:** a wrong caption passed seven looks and was caught on the eighth.
4. Fix each `issue`, re-run its route (named lines: `--shots` at the frames the text log gives them; a fixed cadence missed short lines), look at the new sheet, and add `id<TAB>fixed<TAB>note` in a newer file (`verdicts/recheck_<n>.tsv`; later files override). A new release round or manifest: `qa_gate.py init ... --new-round`, or old verdicts count for the new rows.
5. **Measure every choice box and centred menu box** (sheets can't show a few pixels): warp there, `inkbox.py SHOT.png x,y,w,h ..` with each rect inside one box's border; `--ink R,G,B --diff N` on gradient or illustrated backgrounds. Check the original's shot when unsure the box is meant centred.
6. `qa_gate.py check work/qa/manifest.tsv work/qa/verdicts --polish docs/polish.md` gates the release script; the guard blocks `gh release create` while it fails (keep `verdicts/` beside each `work/qa/**/manifest.tsv`). Stale sheets after a rebuild: re-tour what `scope` lists. On GBA a build that only moves packed blocks shifts unpack timing and changes most sheets (90 of 108): finish fixes before the verdict round. `qa_gate.py waive` only for a build whose scenes were re-checked another way, with the reason.

## Agent playtest (a subagent plays turn by turn)

A playtester finds what routes don't: a choice whose answer doesn't fit, a menu label that lies, a place a player gets stuck. Dispatch with `assets/playtester-brief.md` (copy to `docs/`, fill in controls as learned): ROM, its own session dir, a goal, a turn budget. Calls: `play.py --help`; run from the game repo.
- **Budget:** ~60 calls cover a prologue; start deeper goals from `--state` or `--sav`. Per call: PSP ~1.5 s, PS1 ~2 s, GBA ~5 s.
- **Savestates go stale when a rebuild moves text:** RAM keeps pointers into ROM text and data written by the older build, so on a newer ROM they show garbled, duplicated or Japanese text and frozen boxes that playtesters report as bugs. Start from an in-game save (`--sav`, title > Continue) or a state made on the same build; re-check bugs seen only in an old state on a fresh one. Don't rebuild the ROM a playtester is using: build to another path until it reports.
- **Check each start before dispatch:** one `play.py` call per start state or save, and read the shot (a save that wasn't a Continue save cost one playtester ~23 calls).
- **Reports:** the brief has the playtester append to `SESSION/report.md`. Some harnesses block subagent file writes: then save its final message there yourself, and file with `play.py SESSION --export SESSION/report.md`. Tick `- [x] (fixed in <build>)` after re-checking from the cited state.
- **Cheats:** `play.py SESSION --rom R --script tools/lua/cheat.lua --var GOD=1` (new session only) when the playtester can't win fights by mashing. Tell it the cheat is on; re-check cheat-only bugs without it.
- **Writing a fight cheat:** find HP with `ramsearch.py` across a fight, poke each candidate and watch the bar. The HUD often keeps its own copy that follows the real value: poking it drains the bar but never KOs; `watch.lua` shows which one the damage code writes first. HP 0 usually does nothing (the KO happens inside the damage code): hold the opponent just above the KO threshold. To force a win or game over, lower HP every frame but never pin it: a pin also undoes the battle's own write-back of 0. Write only slots you checked: an assumed fixed stride hit fight-state variables and froze the controls.
- **Replay on another build:** `play.py SESSION --route [N]` → `emu.py OTHER_ROM --route-str "<it>"` with the session's `--sav`/`--state`, then `sheet.py --compare`. An English savestate on the Japanese ROM fails (it carries English VRAM). Presses drift when text lengths differ: check the shots line up.
- PS1: a game that stays black on OpenBIOS needs `--bios` on the new session.

## Per-emulator facts and gotchas

**Mesen / MesenCE (SNES, GBA):**
- GBA hooks take bus addresses (ROM `0x08000000`, EWRAM `0x02000000`, IWRAM `0x03000000`); `L.rom_off` strips the ROM base.
- Set input in the `inputPolled` event. Headless has no player 2 (`emu.setInput(x, 1)` lands on player 1): for 2-player screens write the game's own player-2 joypad copy in RAM right after it reads the controller.
- Savestate create/load only works inside an exec memory callback (the driver queues them). `emu.setState` there changes registers but not PC: the hooked opcode is already fetched and still runs.
- ~150 fps headless (900 frames ~6 s); parallel runs need separate `--out` dirs. Hooks cost speed (per-byte RE probes: 7x slower; `textcover.lua` 1.5x): keep RE probes out of tour commands.
- Upstream MesenCE with any Lua script commits ~52 bytes per ROM byte per run (1.1 GB for an 18 MB GBA ROM, times parallel runs); the QA fork (`fetch_emu.py mesen [--force]`) doesn't.
- A state from another Mesen version loads black; emu.py re-stamps a copy and warns. If it still fails, run the user's Mesen with `--emu`.
- A savestate carries battery RAM: with `--state-in`, `--sav` is overridden. To test a save file, boot cold with `--sav` and load it in game.

**DeSmuME (NDS):**
- **QA fork** (preferred): headless, parallel, path states, exec hooks under JIT; 900 frames ~4 s. JIT exec hooks can still miss (a hook on a string renderer's entry never fired while hooks inside it did; a whole Switch opcode's methods never fired), and `L.on_read` caught almost no CPU reads: run every must-fire hook (text viewers, draw logs, branch forcing, read probes) with `--debugger` (~4x slower; 13k frames in 39 s), and check a hook fires before trusting "never called". `gui.getpixel` doesn't return the game screen: wait on RAM state or a fixed delay.
- **Long parallel tours** (QA fork, Windows): a run can hang at an early frame for hours. emu.py stops one that uses no CPU for 180 s (Windows); for one that spins, `--timeout` scales with `--frames`: pass `--stall 300` with `--shot-every`. Above ~2 jobs, DeSmuME.exe processes fail to start with 0xC0000142 (desktop heap, no output; desmume-headless opens no window and started 16 at once); emu.py, `scene_states.py` and `review_agent.py` retry it, your own wrappers must too. A tour started by an agent dies with that agent's process job: launch it outside (`Invoke-CimMethod Win32_Process -MethodName Create`).
- **Stock 0.9.13+** (fallback): needs the 64-bit `lua51.dll` beside the exe (`setup.md`); a window opens; one instance at a time; "Loaded from 9 slot" shows in shots for ~2 s.
- Both: shots are both screens stacked (256×384). The driver redraws before every shot: without that, shots in the first ~0.5 s after a boot or state load were a stale greyed frame (a custom shot path must call `emu.redraw()` too). `os.exit(n)` returns n.
- Without Lua: a `.dsm` movie (`--play-movie`); every frame line needs the mic field `|0|RLDUTSBAYXWEG xxx yyy t 000|` or parsing drifts.

**PCSX-Redux (PS1):**
- emu.py runs `pcsx-redux.main` with the SPU muted and no speed limit (6,000 frames ~11 s stock, ~4.5 s on the QA fork's `-headless`, `setup.md`) and kills the process tree on timeout.
- OpenBIOS is fine for a smoke test; use the real BIOS (`fetch_emu.py psx-bios`, SCPH-5500 for Japanese games) when checking a scene.
- Shot size follows the game mode (320×240, 640×480); display off = 0×0, stored as one black pixel. `sheet.py` handles mixed sizes.
- States are ~21 MB. **Take them on a quiet screen** (title, field, menu): a state taken during boot or an FMV hung on black after the next input. In one game every `--state-in` run froze (exit 124) at its first CD read after the load: drive QA from cold-boot warps there.
- Each run plays a copy of the card (`--sav`, else the one beside the exe, so a title menu may open on LOAD GAME); the game's writes land in `DIR/memcard1.mcd`.
- A breakpoint hit pauses the emulator, and an invoker returning `false` deletes the breakpoint. In a raw `PCSX.addBreakpoint`, call `PCSX.resumeEmulator()` and return `true` (the `L.on_*` hooks do). A game exception pauses it too: emu.py then exits 2 naming the pc (under `--debugger` only if PCSX flags it an exception; else a silent 124).
- Stock `--debugger` can stall CD loads (a battle hung on "Now Loading" only with it), three stock `--debugger` runs at once ran a 16 GB host out of memory (`--jobs 1`-2; the QA fork's debugger tables cost only what is touched), and range hooks on hot RAM (the stack, tables read every frame) slow a run 4–100×: hook the code that uses them instead. For a draw log over many scenes, have a debug build's hook append (caller, glyph) to a RAM ring buffer and read it from `L.on_frame` with `getMemPtr`: no debugger, full speed.
- Lua bit operations are signed 32-bit: `x & 0xFFE00000 ~= 0x80000000` is always true. Shift down and compare small values.
- After a state load, "Checking the Memory Card" can stay ~2,000 frames: slow, not hung. Wait on the slot screen.
- Japanese games confirm with **circle**: pass `--mash-key circle`.
- Voiced games can hang headless waiting on XA/SPU voice (a status bit never clears; the original hangs too): build a QA variant with the voice commands stripped, or clear the bit from a Lua watchdog after N frames, instead of tuning SPU settings.
- DuckStation states can't be loaded: ask for the memory card (`.mcd`, `--sav`) or a screenshot and the menu path.

**PCSX2 QA fork (`pcsx2-headless`, PS2):**
- emu.py detects PS2 discs automatically from `SYSTEM.CNF` (`BOOT2 =`, both `.cue`/`.bin` CDs and `.iso` DVDs) and drives `pcsx2-headless` (`fetch_emu.py pcsx2-headless`, `QA-FORK.md`): Qt-free, windowless (`Surfaceless`), `Null` SPU2 backend (fast path skips ADPCM decode, Gaussian interp and reverb DSP), unlimited speed. Default renderer is Software GS (`sw`, accurate + full 4 MB `L.dump_ppu` VRAM); set env `EMU_PS2_RENDERER=dx11` (or `dx12`/`vulkan`) or `--emu-arg=--renderer --emu-arg=dx11` for headless GPU rendering (1.7–3.2× less CPU while still windowless; keep `sw` when dumping VRAM or if a game has HW renderer quirks).
- Needs a real PS2 BIOS (`fetch_emu.py ps2-bios` → `tools/bios/ps2-0230j-20080220.bin`, or `--bios` / env `PS2_BIOS`).
- Plain route runs (no `--script`/`--var`) run natively without Lua; `--script`/`--var` runs embedded Lua 5.4 (`pcsx2_lib.lua` + `pcsx2.*`), with EE/IOP exec breakpoints (`L.on_exec`) and read/write watchpoints (`L.on_read`/`L.on_write`) firing directly under the dynarec.
- `L.dump_ram` writes 32 MB EE main RAM; `L.dump_ppu` writes `<prefix>.vram.bin` (4 MB GS VRAM); `pcsx2.dump_iop_ram` writes 2 MB IOP RAM; `pcsx2.get_reg`/`set_reg` read/write EE (or IOP) registers.
- Savestates are standard upstream PCSX2 `.p2s` files (~5–6 MB), interchangeable with standalone PCSX2 (`fetch_emu.py pcsx2`). Memory cards are isolated per run at `DIR/memcard1.ps2` (seeded from `--sav`, or a newly formatted 8 MB card). A state made with another card replays with the card pulled out for a second: pass the card of that moment as `--sav`. `--play` (qa-2) opens a window for `humanqa.py` (`human-qa.md` §PS2). Japanese games typically confirm with **circle** (`--mash-key circle`).

**PPSSPP (PSP; Windows):**
- emu.py hands an ISO with `PSP_GAME` (or `.cso`) to `psp.py`, which runs **PPSSPPHeadless** from the QA fork (`QA-FORK.md`). **One install per machine** in `%LOCALAPPDATA%\translate-retro-game\ppsspp-headless\` (`fetch_emu.py ppsspp-headless`): Windows Firewall asks once per exe path. A build from before fork qa-1 (2026-10-29) draws PSP system dialogs as empty boxes, and one before qa-4 (2026-12-20) waits up to 1/60 s at every route stop and ~35 ms per shot (a route with a shot a second ran 1.7x slower): `--force` to update. Its output is in `<out>/ppsspp.log`. **No Lua**: hooks, `scene_states.py`, `drawlog.lua` and `textcover.lua` don't apply.
- Control is the WebSocket debugger API (needs PPSSPP master of 2026-10-19 or later): `cpu.runUntilTime` to each press edge, so routes land on the same frames every run. For your own client loop, `psp.py`'s client sends any call: it uses `input.buttons.send`, `gpu.buffer.screenshot`, `game.state.load/save` and `memory.read` (base64); the API also has `memory.write`, `hle.module.list`, `cpu.getAllRegs` and breakpoints. User RAM starts at `0x08800000`. Software rendering by default; `--emu-arg=--graphics=vulkan` for the GPU path. `cpu.setReg` takes `name=`; a write breakpoint (`memory.breakpoint.add`, `write=True`) on a cell a hook found names its writer (heap addresses differ per boot, so not one from a state).
- `STOPPED: the game crashed` (exit 2): PPSSPP stopped 1,000 times on a bad read, write or jump inside one frame. Repeating the same steps crashes again: read the first SIGSEGV and its MIPS stack at the top of `<out>/ppsspp.log`, then fix the build or start from another state. `STOPPED: PPSSPP froze` (exit 124) is 180 s without the emulated clock moving.
- A closed or reset socket (EOFError, ConnectionResetError) is the game dying (or a full disk): rerun with `--emu-arg=--log --emu-arg=--memread=break --emu-arg=--memwrite=break` and `<out>/ppsspp.log` ends with the SIGSEGV pc and MIPS stack (an English sprintf overrunning a stack buffer, found in one run); an empty log after a forced screen means it read data the warp never set (an empty party). The 0xC0000142 start failures above hit PPSSPPHeadless too: one tour at a time, `--jobs 4`.
- `cpu.runUntilTime` can overshoot and never send `cpu.stepping` while every game thread waits (a text box waiting for a button): it looks like a game hang, and bisecting text edits then blames an innocent string. A game repo's own breakpoint loop must call `psp.Run.wait_stop`, which stops the CPU itself. `Run.run_to` steps over breakpoints (it re-issues `runUntilTime` after each stop; resuming doesn't re-hit one); its first `cpu.stepping` can be a stale one, so check `cpu.status` pc before calling a stop a hit. A breakpoint on a branch delay slot kills the emulator (break on the jump), and `gpu.buffer.screenshot` fails while the CPU is stopped.
- Many Japanese games map OK to **circle**. Menu-walking routes are fragile: after the first walk, save a state at the screen you test and start there.
- **In-game saves are per test:** each run gets a fresh, empty memstick; seed it with `--sav DIR` (keep the saves a test needs in the repo, e.g. `tests/saves/after-chapter1/`; the folder is named from its PARAM.SFO, as the game looks it up). A harness passing its own memstick must wipe it per run, or the last build's save and title show. A "create save data?" prompt shows only while `PSP/SAVEDATA` is empty.
- A pass in PPSSPP is not a pass on hardware: test the build as shipped (signed EBOOT, no texture pack, no cheats, default settings) and keep the hardware check in `platform-psp.md` §Real hardware.
- The windowed app is for people, not QA: hotkeys need its window in the foreground, OSD toasts land in every shot, and it runs in real time.

## Record a playthrough once, replay it after every build (PS1 / PCSX-Redux)

Record the costly part (a person reaching the late scenes) once, then replay it headless on every build:

```
python -X utf8 $SKILL/scripts/record.py game.cue --out work/rec/intro --card save.mcd --watch map=0x800A1234:4
python -X utf8 $SKILL/scripts/replay.py work/rec/intro --out work/qa/intro build/game.cue --sheet
```

- `--watch` stable game variables (map id, story flag, party HP); with none there is no resync check.
- A different text length can push a press onto another page; the first `DIVERGED` frame says where. Re-record from there, or record on the build under test.
- Run the project's checks over `<out>/*.sstate` and `<out>/f*.png`.
- A `pcsx_lib` script must not assign the global `VSYNC` (the driver's listener owns it).
