# Translation workflow reference

How to turn extracted Japanese into reviewed English with parallel agents (subagents where your harness has them; otherwise separate sessions given the same one-line dispatch). Templates live in `$SKILL/assets/`.

## Contents
- Before the first batch
- Batch design
- Translator dispatch
- Validation and merge
- Review
- Second language on a finished repo
- Fitting text
- Voiced FMV
- Glossary upkeep
- Models

## Before the first batch

1. **Settle the policy questions** (SKILL.md §Translation defaults) with the user and write the answers at the top of `glossary.md` (template: `assets/glossary.md`).
2. **Pilot:** translate one short slice yourself (a prologue, ~10 scripts, one bank), insert it, boot it, and let the user approve it in-game. Turn the approved lines into `docs/style-reference.md`: a voice table per character plus paired JP/EN examples, including one corrected example. Each row names the JP markers and the English devices that carry them (`じゃ/のう → "eh?", "my boy"`), not an adjective: rows like "plain, friendly" leave old-man and rough speech neutral.
3. **Seed the glossary** from what already exists: an earlier patch's English, the game's item/skill/name tables, official localizations of the series, and the pilot. Translate name/item/skill tables as wave 0 and fit each term to its tightest field before dialogue batches.
4. **Terms pass before wave 1:** `python -X utf8 tools/batches.py terms` lists names and term families in 2+ batches that the glossary lacks. Give each one translation in the glossary now, with the family rule ("S/M/L tiers: 1/2/3"), or parallel batches drift apart. It is advisory: kanji compounds and "all"/team forms still need a look.
5. **Write `docs/synopsis.md` for a story game:** the plot by chapter, routes and branches, who is who, relationship changes and late reveals (a disguised character, a traitor, a twist on a name), from guides, wikis and a read of the extracted script. It is on the translator brief's read list: a translator who sees one batch can't otherwise know the friendly merchant is the villain. Guides give order and who is who; the extracted script decides the wording. Record each character's sex from descriptions (item, music, profile text), not from ボク or 兄貴: a ボク-speaking 兄貴 was a girl. Under each chapter's `## heading`, a `scripts: GLOB ..` line (globs under `script/`, story order) feeds `batches.py chapters` (§Review).

## Batch design

- `cp $SKILL/assets/batches.py tools/` and fill its ADAPTER section. Script files may be JSON or CSV/TSV: set `COLUMNS` to the CSV header names (files without the id and jp columns are skipped), `NEWLINE`, `WIDTH_UNIT` (`bytes` for a byte budget), `TABLES` (the .tbl files whose glyphs are encodable), `FREE` (layout codes; `"{pause:"` frees every argument), `PADS` (codes that draw a blank cell); ids repeated across files become `file:id` on their own. Then code only what config can't say: which entries need English, `width`/`lines` per box (pixels for VWF), `HONORIFICS` (the glossary ruling), `dup` groups for fragments of one sentence, `story` for chapters, `LISTS` for boxes whose line breaks separate records (a reflow joined place lists and blanked 8 records). Rows too short for a far code must fit in place: measure those in bytes. Put the JP font's symbols (★, ♥, button icons) in a table or `FREE`, or translators swap in ASCII. `--help` lists the subcommands.
- `python -X utf8 tools/batches.py split` writes `work/tl/bNNN.tsv` and `build/terms_bNNN.txt` (only the glossary rows that batch uses), numbering on from the last bNNN. Its default size keeps a batch to one Read; bigger batches get re-read and hit the token cap.
- Give the speaker as a name, not a portrait slot number. Context lines that carry no English yet are pure cost; already-translated neighbours are worth including.

## Translator dispatch

- Copy `assets/translator-brief.md` to `docs/translator-brief.md` and fill it in. The dispatch is one line: "Read docs/translator-brief.md and follow it for batches b017 b018 b019."
- Add each new reviewer lesson to the brief's mistakes list for later batches. Merge `NEW TERM` reports into the glossary between waves.
- **Isolation:** don't edit `tools/` while agents run (or give each its own git worktree).
- Use the translator agent type, not general-purpose (Claude Code: `translate-retro-game:translator`; Codex: `.codex/agents/translator.toml`; opencode: `.opencode/agents/translator.md`): it starts with a fraction of the context.
- **Fewer, longer agents:** 3–5 batches per agent, each batch one Read. Send a batch's fixes (check failures, Critical/Important findings) to the agent that translated it with SendMessage where the harness has it, not to a new agent.

## Validation and merge

`python -X utf8 tools/batches.py check bNNN` is the gate (ids, control codes, encoding, width, glossary and Avoid spellings, honorifics after a glossary name, printf conversions, ordinal after a variable, stub last line, Japanese left); `merge bNNN ..` re-checks and writes only passing batches; `lint` checks the whole script for release. The build stays the hard gate.

**No bulk rewrites of translated prose without the user's approval** of the rule, the lines it touches and a before/after sample. A regex over free text breaks puns, words containing the term and lines that only fit because of the old wording. Lint may flag such lines; translator or fit-pass agents fix them line by line. Control codes, escapes and serialization are not prose. Lines that still overflow go to a **fit pass**: an agent given the check command, iterating until clean, reporting `LONG: id - what was dropped or still long`.

## Review

- **Reviewer agent** (template: `assets/reviewer-brief.md`), read-only, one pairs file per dispatch: `python -X utf8 tools/batches.py pairs b017 b018 --out work/review/b017.txt`. After the last batch, and again after the story pass, `pairs --rest --out work/review/rest.txt` gives the reviewer each different text whose English of today is in no pairs file and in no story chapter with a current verdict: menus and tables in no batch, lines changed since. It can't tell whether a pairs file got its review.
- A subagent can't write files: it returns its report as its final message. Dispatch only models the harness offers, and say which model ran.
- **No subagents** (e.g. an Orca worker): run the review agent named in `docs/decisions.md` with `$SKILL/scripts/review_agent.py` (see `--help`) for reviewer, story or visual-QA runs. It can't start processes or write files, so put the brief, batch and terms in the prompt and write verdict files yourself from its output.
- Fix Critical and Important per batch, as a separate step from the read-only review (no Minor cap: a reviewer that also writes its fixes files findings as Minor). Fixes across batches go in one `id<TAB>English` file: `batches.py fix FILE --dry` checks it, `fix FILE` writes it. Name the file after the pairs file reviewed (`fix_b012.tsv` for `work/review/b012.txt`), or pass `--since work/review/bNNN.txt`: a fix then never lands on a line edited after the review, and those rows are skipped and listed for re-review (`--since none` writes them anyway).
- **Defer Minors to one polish pass:** collect them in `docs/polish.md` as `- [ ] id - note`; the pass ticks each `[x]` (fixed or `waived: reason`; one the player can see also needs the user's ruling before release, `references/pipeline.md` §Release). Run it before phase 8's first sheet review: one project left 2,632 notes for release day, and applying them re-opened 510 of 693 passed sheets and every story chapter. Polish fixes go through `batches.py fix` too, each row started from the translator's output form: stored text holds the fitter's line and page breaks, which a fix would turn into hard ones. `qa_gate.py check ... --polish docs/polish.md` and the release script fail while any line is unticked.
- **Story pass, every chapter, at the end of phase 6** (template: `assets/story-reviewer-brief.md`). Run each chapter as soon as its batches pass, before insert and emulator QA: its fixes are retranslations, and after phase 8 each re-opens width, screen-tour and graphics checks. One read-only reviewer reads a whole chapter in story order and judges what per-batch review can't see: continuity, setups and callbacks, voice drift, emotional beats.
  1. `python -X utf8 tools/batches.py chapters` (from the synopsis; exits 1 if a JP entry is in no chapter), then `qa_gate.py init work/qa/story/manifest.tsv work/qa/story/chapters --glob "*.txt"`. Regenerate after every script edit. For branching stories, label alternative lines so reviewers don't read them as one sequence.
  2. `qa_gate.py todo work/qa/story/manifest.tsv work/qa/story/verdicts --size 1`: one reviewer per chapter, up to 4 at a time.
  3. `qa_gate.py verdict REPORT.md work/qa/story/verdicts/<chapter>.tsv --polish docs/polish.md` records the Assessment and files the Minors.
  4. Fix Critical/Important, regenerate and re-run `init`; a changed chapter loses its verdict and is reviewed again. The release gate checks every `work/qa/**/manifest.tsv`.

## Second language on a finished repo

Cloning English into another language (Vietnamese on top of English, same engine) went smoothly except for what was copied selectively:
- **Copy the style, not just the terms.** Copy the whole `glossary.md` (its Style rules, e.g. register per scene) and the reviewer brief, then translate the terms.
- **Pair the new language with the old one:** `batches.py pairs ... --lang2 FIELD` lists the existing translation beside JP and the new lines, so the reviewer judges against the source and flags calques.
- **Author paragraphs, generate lines.** Keep the translation as `{id: [paragraph, ...]}` and let a wrap tool make the fixed-width lines: glossary terms and names never split, no paragraph ends on a stub ("vũ / trụ."). The wrap tool is per-project (`tools/wrap.py`, written for this engine's boxes); edit the paragraphs, not its output.
- Lint reads the glossary of the language it checks (`glossary_<lang>.md`); a JP term that is a substring of another ("ガンダムチーム" inside "Ｇガンダムチーム") needs every form the longer text uses in its row.
- The engine needs the language as a parameter (`pipeline.md` §Repo layout), or each new language touches a dozen files.

## Diacritic-heavy targets (Vietnamese and similar)

- **One table code per precomposed letter+tone.** Check the font cell height first: stacked tone marks need a taller cell than an 8 px font has, and a clipped mark (top of the line buffer) is the classic failure of a patch nobody zoomed into. If the cell can't grow, compose base + mark at draw time (`platform-snes.md` §Engine patching).
- **Capitals with marks only where the text uses them.** Scan the translation and glossary for capitalised word starts, add the missing glyphs on demand, and make the lint flag any character outside the table.
- **Two glyph budgets when the engine loads glyphs on demand:** the total set (every distinct letter in script, glossary and names, against code space and ROM storage) and the per-screen set (letters in VRAM at once, including those still on screen from the previous page or a menu behind the box, against the VRAM slots). Lint both. A page can fit its slots and still corrupt the previous page's letters when slots are reused before that page is gone. With fixed one-glyph-per-code slots the two budgets are the same.
- **Fold the space into punctuation** (`, ` `. ` `! ` `... ` as single codes) to save a code and a width entry per use; the encoder must take the longest match.
- **Torture line for the width gate:** the tallest stack (`Ấ`, `ẳ`, `ỗ`, `Ộ`, `Ự`) on the first and last line of every window type, menus and battle text included; read a zoomed shot.

## Fitting text

- Leave the edge pixel free: a 216 px box with auto-wrap needed a 208 px limit.
- If a full box waits for a key press before it scrolls, the line count is a hard limit wherever text plays without input (attract demos, auto-advancing scenes).
- Translators get a **soft** target (~85–95 chars per box) and a dry run, `python -X utf8 tools/batches.py fit "text\nmore" --box GROUP`; `check` is the hard gate.
- **Overflow-only fit loop.** When `check` fails only on width, don't re-run the batch: `batches.py check bNNN --overflow-out work/tl/over.tsv` writes just the lines over their box (id, limit, problem, JP, English). A fit agent shortens those, keeping meaning and codes, using `fit --id`, and returns id<TAB>English; `batches.py fix FILE` applies it. Repeat until the file is empty.
- Placeholders (`@I`, `@E`, `[name]`): no suffixes glued on, singular-safe pronouns, no a/an right before them.

## Voiced FMV

Every movie with spoken lines gets English subtitles; silent ones need nothing. Platform mechanics (burn-in, re-insert, runtime drawing) are in the platform file, e.g. `platform-ps1.md` §FMV subtitles.

- **Transcribe and time, always with two runs:** `scripts/fmv_asr.py OUTDIR MOVIE_OR_AUDIO..` runs faster-whisper on each movie with voice detection (VAD) on and again with it off, and writes both transcripts plus `NAME.diff.tsv`: every line only one run has, or that reads clearly differently in the other. Neither run is enough alone. Guardian Recall: VAD on dropped the 夢 ("dream") a player heard in the opening movie, VAD off turned the first 25 s of another movie into one wrong line, and 夢 most likely got lost when the two drafts were merged by hand. A second voice detector, FireRedVAD, then checks both drafts and adds its findings to the same list, in the `voice` column.
  - Fill in the `decision` column of every row before writing any subtitle: the Japanese to use, or why it is dropped. `fmv_asr.py --check OUTDIR` must exit 0 first.
  - `voice` = `none`: no voice heard under this line, so it may be invented. `voice` = `no line`: a voice where neither run has a line (`start` to `end`): listen and write the line, or note what it is (a breath, a shout, an effect). FireRedVAD only marks and lists, it removes nothing, and it is sometimes wrong: never drop a line on its mark alone. Measured on 69 clips of PS1 and PSP games: it marked 33 of the 37 lines invented in clips without speech, but 7 of its 17 marks in voiced movies were on real lines, most of them short (何者だ!?, でも…, 先生…). `no line` came up 8 times in 23 minutes of movies, 5 times in 10 minutes of songs and 17 times in 12 minutes without speech. It added no row for the 5 test lines both runs had missed: an empty list does not mean a complete transcript.
  - A line from one run is a candidate, not a fact: recognition invents text over music, effects and silence (ご視聴ありがとうございました, credits, song-like lyrics). Decide by listening, with the frame and the scene; can't tell: mark it `?` in the subtitle sheet for the story reviewer.
  - Then fix the whole transcript by ear before translating: both runs can mishear the same name or miss the same overlapped line, and the list can't show that.
  - **Songs (openings, endings, insert songs): draft from `NAME.novad.tsv`.** The VAD-on run drops singing: on 59 lines of 5 game songs it missed 50, the run with VAD off 2. Even that draft had 17 % of the kana wrong, so correct every line by ear, or against the published lyric cut to the verses the game plays. Almost every line lands in the diff, since the other run is empty there.
- **Name the speaker of every line** from the frames (who is on screen, whose mouth moves, the shot cut) and the voice (pitch, age, sex, matched against voiced lines elsewhere in the game). `scripts/subframes.py MOVIE SUBS.srt|.ass|.tsv OUTDIR` (Whisper TSV in ms or seconds, one movie's rows from a multi-movie TSV by id prefix, PS1 .str as is) grabs a frame at each line's midpoint and writes `lines.tsv` with an empty speaker column; look at each frame and fill it in. Off-screen or unclear: judge from the voice and the scene, and mark it `?` in the subtitle sheet for the story reviewer.
- **Translate in that speaker's voice** from `docs/style-reference.md` and the glossary, like any dialogue batch: the FMV lines go to translators with the speaker column filled, not as a bare transcript.
- **Readable, no background box:** white (or the game's text colour) with a dark outline of 2+ px and a soft shadow, a size readable at native resolution (≥ 1/15 of frame height), bottom-centred inside the title-safe area, at most 2 lines of ~40 chars. ASS: `BorderStyle=1`, `Outline=2`, `Shadow=1` (`BorderStyle=3` is the opaque box: never). Keep each line on screen ≥ 1 s and ~15 chars/s; split long lines at the speaker's pauses, never mid-phrase. Two speakers at once: one line each, prefixed with a dash.
- **Check in-game**, not in the player: the frame at each subtitle must be readable on bright and dark shots alike, and the text must leave with the voice.

## Glossary upkeep

Merge `NEW TERM` reports between waves and put every term in a table row, so `check` enforces it instead of reviewers.

## Models

- Avoid the smallest models for anything that writes escapes; they mangled them.
- With many batches, pilot a cheaper model on 3 batches and review them before committing the rest to it. Judge the pilot blinded: `$SKILL/scripts/ab.py ballot` the same batches from both arms (cheap vs current, or prompt change vs not), give `ballot.md` to a judge (subagent or `review_agent.py`), `ab.py score` it. Arms that tie on most scenes: take the cheaper one. ~7k input tokens per judge for 10 scenes of 12 lines.
