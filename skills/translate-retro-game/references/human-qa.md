# Human QA: the user plays, presses a key on each problem, you fix it

SNES on Mesen (MesenCE or Mesen2) for now. `scripts/humanqa.py` (`--help` for every flag) opens the build in the Mesen
window with `lua/humanqa.lua` running. Each press of **Insert** (Mesen binds every F-key) files a report the user can
annotate in one line; you pick it up, fix it, and show a before/after without the user replaying anything.

## The Orca tab (start here when the user is in Orca)

```
python -X utf8 $SKILL/scripts/humanqa.py serve --orca --play-arg=--strings=build/strings.tsv
```

Run it as a background task from the repo root. It serves `http://127.0.0.1:8765/` (next free port if taken) and
opens it as an Orca browser tab split to the right (without `--orca`, give the user the URL). In the tab the user:

- starts a play session on any `build/*.sfc` (newest first; `--rom` sets the default) and stops it; the session's
  output is under Log. `--play-arg` flags go to every session started there (`--hook`, `--var`, `--sav`...).
- sees reports arrive, filtered by Needs you (`fixed`), Open (`open`, `fixing`), Done, All;
- per report: the shot (drag to box the problem), the note (editable), the strings read, your newest repro's
  before/after, the history;
- on a `fixed` report: **Looks good** (`verified`), **Still wrong** with a reason (back to `open`), or **Play it on
  the new build** (a session from the report's rewind point on its newest repro build, else the newest build).
  Mesen is raised over Orca when it opens.

Every user action is a history entry with `by: user`; `humanqa.py watch` prints them for you: `REPORT` (new),
`REOPENED` (still wrong: the line carries their reason), `VERIFIED`, `USER` (note edited, box drawn: `show` prints the
box as a `sheet.py --crop` argument). Keep `watch` running for the session and act on each line.

Status flow, and what the tab shows for each: `open` → `fixing` (set it when you start, so the user sees you're on
it) → `fixed` (only after `repro --rom NEW` so the tab has a before/after; the note says what changed and the build)
→ `verified` by the user, or `open` again with their reason. `wontfix` / `dup` need a reason in the note.

## Start a session from the CLI

```
python -X utf8 $SKILL/scripts/humanqa.py play build/GAME.sfc --strings build/strings.tsv [--sav save.srm]
```

- `--strings`: `id<TAB>hex address` per string, the file `textcover.py` reads (`emulator-qa.md` §Text coverage). With CPU
  addresses in it, the text ROM ranges are hooked from its address clusters and every report names the strings the game
  read last. Override with `--ranges 'C3AA38-C3BE32 ...'`.
- Compressed or RAM-buffered text, or keys that aren't addresses: pass the project's text hook with `--hook` and its
  globals with `--var` (`--var "RANGES='...'"`). Any `TEXT <hex>` line it logs counts, or it can call `L.text(key)`.
  A hook that logs each key only once (a `seen` table, as coverage probes do) gives only the first read of each string
  in the session: a line shown again later is not named again. Prefer one that calls `L.text` on every read.
- Run it as a background task: it prints `REPORT NNN ...` per report and exits when the user closes Mesen.
- Tell the user: play normally, press Insert on anything wrong, type a line, Enter (Esc = no note, Discard = pressed
  by accident). Keep Mesen's script window open: closing it stops capture. The game pauses while the note window has
  focus.
- Key mappings come from the project Mesen's `settings.json`. The session's battery save is kept as
  `work/qa/human/_run/<session>/<rom>.srm` (the next session's `--sav`).

## Pick up reports

`humanqa.py watch` prints one line per new open report (under Monitor, or as a background task's output), `list --open`
lists the backlog. Per report, `humanqa.py show N` gives the note, the build, and the strings read just before the press,
newest first, with their script rows (`script/**/*.tsv|csv|json`, matched on `id`). Then read `INBOX/NNN/shot.png`.

A report is a pointer, not a diagnosis:
- The first string listed is usually the one on screen; check it against the shot. Several strings in one frame
  (menu + dialogue): the note decides. No string listed: the text is outside the hooked ranges or drawn as graphics:
  find it from the shot (`jp_left.py`, `vramtext.py`, `references/graphics.md`).
- Sort by cause before fixing: wording or tone (script edit), overflow or clipping (shorten, or the box's width rule:
  `boxes.py`), untranslated graphics (graphics pass), wrong or missing glyph (font/table), crash or softlock
  (engineering: replay it first). Several reports with the same cause get one fix.
- A wording note is a ruling: record it in `docs/decisions.md` (or the glossary for a name) so later batches follow it.

## Reproduce and verify

```
humanqa.py repro N                    # replays rewind.mss + route.txt on the reported build: "exact" expected
humanqa.py repro N --rom build/NEW.sfc   # same input on the fixed build: repro/<rom>/compare.png, left = what the player saw
```

- `exact` on the reported build means the bundle replays to the press frame bit for bit (tested on a live GUI session).
  `drifted` means the scene didn't replay: fall back to the debug tool's warp, or play from `now.mss`.
- On the new build the state can still hold the old build's text pointers and decoded buffers. Garbled or unchanged
  text after a fix is not proof the fix failed: a text box opened *after* the rewind point (2-10 s before the press)
  redraws from the new ROM. When the box was already open at the rewind point, verify from a cold boot with the
  report's `sram.srm` (`emu.py --sav`) or a warp.
- Read `compare.png` yourself. Then `humanqa.py status N fixed --note "what changed, build sha1"` (or `wontfix` /
  `dup` with the reason). Rebuild and smoke as for any fix (SKILL.md: user-reported bugs). `fixed` asks the user to
  check: never set `verified` yourself.
- Ask the user to check a fix in place: `humanqa.py play build/NEW.sfc --report N` starts from that report's rewind
  state (it warns when the state comes from another build).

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

`INBOX` = `work/qa/human/` (`--inbox`). Per report `NNN/`: `shot.png`, `now.mss`, `rewind.mss`, `route.txt` (emu.py
route format from `rewind.mss` to the press), `sram.srm`, `text.txt` (raw reads, newest first), `report.json` (note,
status, history, build sha1, resolved text, the hooks and vars to replay with). `inbox.jsonl` logs filings in order.
States are big (~120 KB each): `work/qa/human/` belongs in `.gitignore`; commit only the rulings and fixes.
