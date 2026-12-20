# Playing a build for QA: quick start

You play the translated game normally. When something looks wrong, press one key and say what's wrong. The agent
gets a screenshot, a replay of the last few seconds and the line of text on screen, fixes it, and asks you to check.

## 1. Start

- **In Orca:** ask the agent to open the Human QA tab. Pick a build in the header and click **Start session**.
- **Without Orca:** ask the agent to start a play session; the emulator window opens by itself.

The game opens in its emulator with your usual controls. A small script window opens beside it (Mesen and
DeSmuME: a Lua window; PS1: a "Human QA" panel). **Leave it open**: closing it stops reporting.

## 2. Report a problem

1. Press **Insert** when you see it (keep the problem on screen if you can).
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
- The **seen N/M strings** pill in the header shows which parts of the script nobody has played yet. Head
  there next.

## Good to know

- Your key bindings are copied from the emulator; change them there, not in the tab.
- Each session starts from the build's beginning unless the agent sets up a save. To pick up where you stopped,
  ask the agent to continue from your last session's save.
- "Maybe the same problem as #N" on a report is a hint; the agent decides.
- Close the emulator to end the session. Reports you filed are kept even if you close it with the note window open.
