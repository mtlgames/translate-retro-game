# Playing a build for QA: quick start

You play the translated game normally. When something looks wrong, press one key and say what's wrong. The agent
gets a screenshot, a replay of the last few seconds and the line of text on screen, fixes it, and asks you to check.

## 1. Start

- **In Orca:** ask the agent to open the Human QA tab. Pick a build in the header and click **Start session**.
- **Without Orca:** ask the agent to start a play session; the emulator window opens by itself.

- **By hand (no agent needed):** see *Start it yourself* at the end.

The game opens in its emulator with your usual controls. A small script window opens beside it (Mesen and
DeSmuME: a Lua window; PS1: a "Human QA" panel). **Leave it open**: closing it stops reporting. PS2 has no second
window: the title bar of the game shows the report key.

## 2. Report a problem

1. Press **Page Down** when you see it (keep the problem on screen if you can).
2. A note window shows the frame you captured and the game pauses. Type what's wrong, e.g. "name cut off",
   "sounds too formal", "still Japanese", "game froze after this".
   - Or click **Speak** (or press **F2**) and say it; stop talking for 2 seconds to end. Fix any misheard words.
     (Windows only; it runs offline, nothing is sent anywhere. Names and game terms often come out wrong.)
3. **Enter** files it. **Esc** files it with no note. **Discard** drops it (pressed by accident).

The game carries on when the note window closes. On PS1 you can also click **Report issue** in the Human QA panel.

Good notes say *what* is wrong, not where: the agent already knows the screen and the line. If you want a change
everywhere in the game ("never use 'thou'", "call him Captain, not Boss"), say so, or tick
**Make this a rule for the whole game** in the tab.

## 3. Check the fixes (Orca tab)

- **Agent fixes as I play** (header): the agent fixes reports while you keep playing.
  **Agent fixes after I stop**: it waits until you close the game, then fixes everything at once. Better for
  long sessions.
- When fixes are ready, **Review N fixes** appears. For each one, compare *what you saw* with the agent's replay on
  the new build, then:
  - **Looks good** (key **G**): done. That frame is remembered so later builds can't quietly break it again.
  - **Still wrong** (key **S** to start typing): say what's still wrong; it goes back to the agent.
  - **Play it on the new build**: opens the game a few seconds before that spot, on the fixed build.
  - **J** / **K**: next / previous report.
- On any report you can drag a box on the frame to point at the exact spot, and edit your note.
- **Delete** (bottom of a report) removes it and its files for good.
- The **seen N/M strings** pill in the header shows which parts of the script nobody has played yet. Head
  there next.

## Good to know

- Your key bindings are copied from the emulator; change them there, not in the tab.
- Each session starts from the build's beginning unless the agent sets up a save. To pick up where you stopped,
  ask the agent to continue from your last session's save.
- "Maybe the same problem as #N" on a report is a hint; the agent decides.
- Close the emulator to end the session. Reports you filed are kept even if you close it with the note window open.

## Start it yourself

Everything above is one script, `humanqa.py`, in the skill's `scripts/` folder (written `SKILL/` below). Run it
from the game project's folder (the one with `build/` and `tools/`).

Open the tab, then use **Start session** there (drop `--orca` to get a link for any browser):

```
python -X utf8 SKILL/humanqa.py serve --orca --play-arg=--strings=build/strings.tsv
```

Or play straight from a terminal, without the tab:

```
python -X utf8 SKILL/humanqa.py play build/GAME.sfc --strings build/strings.tsv
```

- The build's own file: `.sfc` (SNES), `.gba`, `.nds`, or the `.cue` or `.iso` of a PS1 or PS2 disc.
- `--sav FILE`: start from a save. Each session's save is kept in `work/qa/human/_run/<session>/`; pass it to
  continue where you stopped. PS1 needs a memory card: `--sav card.mcd`. PS2 starts with an empty
  one, or `--sav card.ps2`.
- `--report N`: start a few seconds before report N (to check its fix).
- Games whose text needs the project's own hook (most NDS, PS1 and PS2 projects) need it here too, or reports won't name
  the line; ask the agent once for the exact flags, e.g. `--hook tools/lua/textlog.lua --text-convert
  tools/textcov.py:convert`.
- With the tab, put those flags in `--play-arg=` (one per flag) so every session started there uses them.

See your reports without the tab: `python -X utf8 SKILL/humanqa.py list --open`, then `show N` for one.

Starting by hand only collects reports in `work/qa/human/`. Nothing is fixed until an agent picks them up: play
first, then tell the agent "fix the open human QA reports".
