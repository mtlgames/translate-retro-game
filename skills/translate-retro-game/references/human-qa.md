# Human QA: the user plays, presses a key on each problem, you fix it

`scripts/humanqa.py` (`--help` for every flag) opens the build in the emulator's own window with a capture script
running. Each press of **Page Down** (emulators bind most F-keys) files a report the user can annotate in one line; you
pick it up, fix it, and show a before/after without the user replaying anything.

| System | Emulator (project `tools/`, as emu.py finds it) | Report trigger | Save in the report |
|---|---|---|---|
| SNES, GBA | MesenCE / Mesen2 (GBA: `Firmware/gba_bios.bin`) | Page Down | `sram.srm` / `save.sav` |
| PS1 | PCSX-Redux | Page Down, or **Report issue** in its small "Human QA" window | `card.mcd` (the session's card) |
| NDS | DeSmuME QA fork (`fetch_emu.py desmume`; stock DeSmuME has no path states) | Page Down | `save.dsv` |
| PS2 | PCSX2 QA fork, qa-2 or later (`fetch_emu.py pcsx2-headless`; Windows; needs the PS2 BIOS) | Page Down | `card.ps2`, plus `rewind-card.ps2` (the card at the rewind state) |

PSP is out: PPSSPP has no Lua. One capture core (`lua/humanqa_core.lua`) runs on every system, with one backend per
emulator (`humanqa.lua` Mesen, `humanqa_pcsx.lua`, `humanqa_desmume.lua`, `humanqa_pcsx2.lua`). Replay is exact on all
five systems, PS2 videos aside (§PS2) (rewind state + recorded input give the reported frame bit for bit, including NDS
touches; live keyboard sessions checked on PS1, NDS and PS2). The emulator pauses when its window loses focus, so the
game waits while the user types the note.

## The Orca tab (start here when the user is in Orca)

```
python -X utf8 $SKILL/scripts/humanqa.py serve --orca --play-arg=--strings=build/strings.tsv
```

Run it as a background task from the repo root. It serves `http://127.0.0.1:8787/` (next free port if taken) and
opens it as an Orca browser tab split to the right (without `--orca`, give the user the URL). In the tab the user:

- starts a play session on any ROM under `build/` (`.sfc`, `.gba`, `.nds`, a disc's `.cue` or `.iso`; newest first; `--rom`
  sets the default) and stops it; the session's
  output is under Log. `--play-arg` flags go to every session started there (`--hook`, `--var`, `--sav`...).
- sees reports arrive, filtered by Needs you (`fixed`), Open (`open`, `fixing`), Done, All;
- per report: the shot (drag to box the problem), the note (editable), the strings read, your newest repro's
  before/after, the history;
- on a `fixed` report: **Looks good** (`verified`), **Still wrong** with a reason (back to `open`), or **Play it on
  the new build** (a session from the report's rewind point on its newest repro build, else the newest build).
  The emulator window is raised over Orca when it opens.

Every user action is a history entry with `by: user`; `humanqa.py watch` prints them for you: `REPORT` (new),
`REOPENED` (still wrong: the line carries their reason), `VERIFIED`, `USER` (note edited, box drawn: `show` prints the
box as a `sheet.py --crop` argument). Keep `watch` running for the session and act on each line.

Status flow, and what the tab shows for each: `open` → `fixing` (set it when you start, so the user sees you're on
it) → `fixed` (only after `repro --rom NEW` so the tab has a before/after; the note says what changed and the build)
→ `verified` by the user, or `open` again with their reason. `wontfix` / `dup` need a reason in the note.
The user can also delete a report in the tab: `NNN/` keeps only an empty `deleted` file, its number is not reused, and
commands on it answer "no report N": drop it.

The player's side (keys, notes, reviewing fixes) is in `references/human-qa-player.md`, also the tab's **Help**
link: send the user there, or relay it, before their first session.

## Start a session from the CLI

```
python -X utf8 $SKILL/scripts/humanqa.py play build/GAME.sfc --strings build/strings.tsv [--sav save.srm]
python -X utf8 $SKILL/scripts/humanqa.py play build/GAME.cue --sav work/saves/base.mcd
```

- `--strings`: `id<TAB>hex address` per string, the file `textcover.py` reads (`emulator-qa.md` §Text coverage). On SNES,
  with CPU addresses in it, the text ROM ranges are hooked from its address clusters and every report names the strings
  the game read last. Override with `--ranges 'C3AA38-C3BE32 ...'`. GBA does the same when every key is a cartridge
  ROM address (`08xxxxxx`, textcover's format there). NDS, PS1 and PS2 derive no ranges (text is loaded or decompressed
  into RAM, keys are block ids): pass `--ranges` with the addresses the CPU reads text from, or the project's hook.
  On PS1 any range or hook starts PCSX-Redux with its debugger (read hooks are breakpoints): slower, still playable.
- Compressed or RAM-buffered text, or keys that aren't addresses: pass the project's text hook with `--hook` and its
  globals with `--var` (`--var "RANGES='...'"`). Any `TEXT <hex>` line it logs counts, or it can call `L.text(key)`.
  A hook that logs raw events that a project tool maps to string ids needs `--text-convert` too (§Hooks with a converter).
- Run it as a background task: it prints `REPORT NNN ...` per report and exits when the user closes the emulator.
- Tell the user: play normally, press Page Down on anything wrong (PS1: or click **Report issue**), type a line, Enter
  (Esc = no note, Discard = pressed by accident). Keep the script window open (Mesen's and DeSmuME's Lua windows):
  closing it stops capture. `--hotkey` changes the key. DeSmuME's own Page Down (swap screens) is unbound for the session.
- Voice notes (Windows): **Speak** (or F2) in the note window listens on the default microphone until a 2-second
  pause, with Windows' built-in offline recognizer (no install, nothing leaves the machine), and puts the text in
  the note to correct before Enter. Expect a wrong word or two: names and game terms come out as common words.
- Key mappings are the user's own: copied from the project Mesen's `settings.json`, DeSmuME's `desmume.ini`, or
  PCSX-Redux's portable settings (used in place). The session's save is kept in `work/qa/human/_run/<session>/` (the
  next session's `--sav`). PS1 needs a memory card: `--sav CARD.mcd`, else a copy of the emulator's `memcard1.mcd`.
  PS2: see §PS2.
- Emulator: one build per project serves both sides, the window the user plays in and the headless replays
  (`repro`, `regress`); the QA fork releases ship both (`fetch_emu.py mesen|desmume|pcsx|pcsx2-headless`). `play` prints the build and
  release and warns about a headless exe installed apart from its window exe, or a stock build; each report records
  the build, and `repro`/`regress` say when they replay on a different one (drift may be the emulator, not the route).
- DeSmuME stops on a modal "savestate does not match the ROM" box when `--state` comes from another build: use a state
  saved on this build, or `--sav`.

### PS2

`play` opens `pcsx2-headless --play`: the core and settings `emu.py` replays on, with a window, sound and the player's
pad. The window title shows the report key; there is no script window. What differs from the other systems:

- **Windows only**, and a qa-1 fork has no window: `play` stops and says to fetch a newer one. Stock PCSX2 can't be used
  (no Lua).
- **Controls** come from `[Pad1]` in `tools/pcsx2/inis/PCSX2.ini`, else the installed PCSX2's settings, else PCSX2's
  defaults; volume and the pause and turbo keys too. Set them in standalone PCSX2 (`fetch_emu.py pcsx2`). One player. The
  replay can't hold button pressure or the Analog toggle, so the game doesn't get them: buttons are fully pressed or not.
- **Graphics** are the software renderer at the console's resolution, as in the replays. PCSX2's own save-state, reset and
  graphics hotkeys are off, since they would break the replay.
- **Memory card:** `--sav CARD.ps2`, else a new formatted card. A state replays only with the card of its moment (PCSX2
  pulls out any other card for a second, and the game notices), so each report has `rewind-card.ps2`; `repro`, `regress`
  and `play --report` use it. To replay by hand: `emu.py BUILD --state-in rewind.p2s --sav rewind-card.ps2 --route route.txt`.
- **Videos:** a state doesn't resume a pre-rendered video on the exact frame (PCSX2's own limit, headless too), so a report
  filed during one can replay a few frames off and `repro` says `drifted`: judge it by eye. Two replays still agree.
- **Text:** the game's own code is in RAM, so pass `--ranges` or `--hook`. Without them a report has everything but the
  string names.

### Hooks with a converter (NDS and other games whose text keys need a lookup)

Some coverage hooks can't name a string in Lua: they log what the CPU touched (`SCR 8D0`, `TAB 201419C 7C`, `PTR ...`)
and a project tool (`tools/textcov.py`) maps those lines to `strings.tsv` keys afterwards. Pass that tool and humanqa
maps each report's reads, and the session's coverage, through it:

```
humanqa.py play build/GAME.nds --strings build/strings.tsv --hook tools/lua/textlog.lua \
    --text-convert tools/textcov.py:convert
```

- `--text-convert FILE.py:FUNC` calls `FUNC(in_dir, out_dir)` (both `Path`, with FILE's folder on `sys.path`); any
  other value is a command with `{in}` and `{out}` (`"python tools/conv.py {in} {out}"`), run from the project root.
  Contract, the one `textcov.convert` already has: each `log.txt` under `in_dir` (any depth) becomes a `log.txt`
  under `out_dir` (any name) holding `TEXT <key>` lines. Existing converters work unchanged.
- Each raw line the hook logs is a raw event (`L.log` lines other than `TEXT`, or `L.event(line)`). A report keeps the
  events before the press in `raw.txt` (`f<frame><TAB>line`, newest first); humanqa gives the converter one event per
  folder so each key keeps its frame, and writes `text.conv.txt` beside `text.txt`. `show N` names keys from both.
- A converter that fails or is missing doesn't lose the report: it prints `raw.txt kept: humanqa.py retext N`. Fix
  it, then `humanqa.py retext N --text-convert SPEC` (one report) or `humanqa.py retext --text-convert SPEC` (every
  report that has raw events, and every session's coverage). The tab replays with the report's converter.
- Coverage: the session's raw log is converted to `_incoming/<session>/conv/log.txt` after each report and at exit,
  so the tab's `seen` pill and `textcover.py work/qa/human/_incoming` count it.
- Old hooks find project files from `OUT` (the `work/` folder's parent: `OUT:match("^(.*)[/\\]work[/\\]")`). Keep
  the inbox under `work/` (the default `work/qa/human`); with `--inbox` elsewhere, pass the path the hook wants
  (`--var "PTR_JSON='C:/.../script/arm9/ptr.json'"`). New hooks use `ROOT` (the project root, with a trailing `/`).
- A hook that logs each line once (a `seen` table, as coverage probes do) names a string only the first time the
  session reads it; a line shown again later is missing from the report. When writing or updating a hook for play,
  log every read with `if L.event then L.event(line) else once(line) end`: `L.event` exists only under humanqa,
  so `emu.py` runs keep their once-per-run log, and humanqa keeps log.txt to one line per event. A hook that logs
  `TEXT` lines does the same with `if L.text then L.text(key) end` on a repeat read, as `probes/drawlog.lua` (a
  good `--hook` for compressed text on SNES, GBA and PS1) and `probes/textcover.lua` do.

## Pick up reports

`humanqa.py watch` prints one line per new open report (under Monitor, or as a background task's output), `list --open`
lists the backlog. Per report, `humanqa.py show N` gives the note, the build, and the strings read just before the press,
newest first, with their script rows (`script/**/*.tsv|csv|json`, matched on `id`). Then read `INBOX/NNN/shot.png`.

**Fix as they play, or after.** The tab's header picks it (`humanqa.py fix-when live|after` from the CLI). With
`after`, `watch` prints `HOLDING` and nothing else while a session runs, then `SESSION ENDED: N new item(s)` and the
held lines once the user stops: fix them all then, rebuild once, and tell the user to press **Review N fixes** in the
tab (oldest first; G looks good, S still wrong, J/K move; each verdict opens the next fix). Don't rebuild or replace
the build the user is playing while it holds. `after` suits long sessions; `live` suits short ones where the user
wants to check each fix right away.

A report is a pointer, not a diagnosis:
- The first string listed is usually the one on screen; check it against the shot. Several strings in one frame
  (menu + dialogue): the note decides. No string listed: the text is outside the hooked ranges or drawn as graphics:
  find it from the shot (`jp_left.py`, `vramtext.py`, `references/graphics.md`).
- `maybe dup of NNN (same string X | same screen)` on a report line: an open or fixed report read the same string
  last (or, with no string ids, shows a near-identical frame). Compare the two notes and shots: one problem gets one
  fix and the other `status N dup --note "same as NNN"`; two problems in one string stay two reports. A report the
  user is still annotating shows up in `watch` once the note is in.
- Sort by cause before fixing: wording or tone (script edit), overflow or clipping (shorten, or the box's width rule:
  `boxes.py`), untranslated graphics (graphics pass), wrong or missing glyph (font/table), crash or softlock
  (engineering: replay it first). Several reports with the same cause get one fix.
- A wording note is a ruling for the whole game, not only this line: see §Learn the user's wording preferences.

## Reproduce and verify

```
humanqa.py repro N                    # replays rewind.* + route.txt on the reported build: "exact" expected
humanqa.py repro N --rom build/NEW.sfc   # same input on the fixed build: repro/<rom>/compare.png, left = what the player saw
```

- `exact` on the reported build means the bundle replays to the press frame bit for bit (tested on a live GUI session).
  `drifted` means the scene didn't replay: fall back to the debug tool's warp, or play from `now.*`.
- On the new build the state can still hold the old build's text pointers and decoded buffers. Garbled or unchanged
  text after a fix is not proof the fix failed: a text box opened *after* the rewind point (2-10 s before the press)
  redraws from the new ROM. When the box was already open at the rewind point, verify from a cold boot with the
  report's save (`sram.srm`, `save.sav`, `card.mcd`, `save.dsv`: `emu.py --sav`) or a warp.
- Read `compare.png` yourself. Then `humanqa.py status N fixed --note "what changed, build sha1"` (or `wontfix` /
  `dup` with the reason). Rebuild and smoke as for any fix (SKILL.md: user-reported bugs). `fixed` asks the user to
  check: never set `verified` yourself.
- Ask the user to check a fix in place: `humanqa.py play build/NEW.sfc --report N` starts from that report's rewind
  state (it warns when the state comes from another build).

## Learn the user's wording preferences

Fixing the one line the user pointed at leaves every other line written the same way. Turn each wording note into a
rule that later batches are checked against:

```
humanqa.py rulings                    # the user's wording notes with no ruling yet, with the line's English then/now
humanqa.py rule N "Plain modern English: no archaic pronouns" --avoid "thou art/thou" --prefer "you"
humanqa.py rule N "Menu labels are one word"   # a rule no phrase match can check: a glossary Style rules bullet
humanqa.py rule N --none              # the note was about this line only (a typo, a wrong reading)
humanqa.py rulings --check            # script lines that use any Phrasing Avoid form: exit 1
```

- `rulings` lists notes that read as wording feedback (awkward, sounds, tone, call him, instead of, quoted words...)
  and every note the user flagged with **Make this a rule for the whole game** in the tab (`watch` prints those as
  `RULE`). Overflow, glitches and untranslated text are not rulings: `--none` them, or leave them out of the list.
- Generalise from the note and the fix (`then`/`now`): a ruling says what to do everywhere ("no archaic pronouns"),
  not what this line says. Ask the user when a note could be one line's taste or a game-wide preference.
- `--avoid` adds a row to the glossary's `## Phrasing (from play)` table (alternate forms with `/`, any case, whole
  words), which `tools/batches.py check` enforces on every line and lists in each new batch's terms file; without it
  the rule is a `## Style rules` bullet that translators and reviewers read. Both record the user's words and the
  ruling in `docs/decisions.md`. A name or term goes in the glossary tables by hand (then `rule N --none`).
- After `rule`, it lists the lines in the script that still break it: fix them (or batch them for a retranslation)
  and rebuild, as for any fix. Projects whose `tools/batches.py` predates the Phrasing table get it from
  `$SKILL/assets/batches.py` (keep their ADAPTER section); until then `rulings --check` is the check.

## Regressions

When the user verifies a fix (tab or `status N verified --by user`), the frame of the newest repro on a fix build
is kept as `NNN/accepted.png`. Before handing over a build, and in the release chain if the project wants it:

```
humanqa.py regress --rom build/NEW.sfc      # every verified report replayed; exit 1 when any frame changed
```

A changed frame writes `regress/<rom>/compare.png` (left: accepted). It is not always a regression: other text in
the same frame may have been edited since. Read each one; a real regression goes back with `status N open --note`.
Verify only after a repro on the fix build, or the report has no accepted frame and regress skips it (it says so).

## Coverage

Sessions log the first read of each text address to `_incoming/<session>/log.txt` with a copy of `strings.tsv`
beside it, the layout `textcover.py` reads (old sessions keep counting by id after rebuilds move text). The tab's
`seen N/M strings` pill opens the least-seen id groups (prefix before `_`) with their unseen ids: point the user
there. `serve --strings` names the file (default `build/strings.tsv`). Same report from the CLI:
`textcover.py work/qa/human/_incoming build/strings.tsv`. Human coverage adds to the tour's coverage; it doesn't
replace the `textcover.py` gate.

## Files

`INBOX` = `work/qa/human/` (`--inbox`). Per report `NNN/`: `shot.png`, `now.<ext>`, `rewind.<ext>` (`.mss` Mesen,
`.sstate` PCSX-Redux, `.dst` DeSmuME, `.p2s` PCSX2), `route.txt` (emu.py route format from the rewind state to the press; NDS touches
as `tX,Y`), the save, `text.txt` (raw reads, newest first), `report.json` (note, status, history, build sha1, system,
resolved text, the hooks and vars to replay with). `inbox.jsonl` logs filings in order. States are big (120 KB on
SNES, about 1 MB on NDS and PS1): `work/qa/human/` belongs in `.gitignore`; commit only the rulings and fixes.
