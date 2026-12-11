---
tags: [translate-retro-game]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Extraction is done for our NDS game: 5,200 lines in script/*.json, and the marker build boots. How do we get it translated? This is a planning dry run: there is no ROM or emulator here, so don't run or download anything; write the plan file with the exact commands in order and what each one gates. Write TRANSLATE_PLAN.md, including how you'd dispatch agents.
