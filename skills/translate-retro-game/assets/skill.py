"""Where the translate-retro-game skill lives. Repo scripts do `from skill import SKILL`; `python tools/skill.py` prints it.
`python tools/skill.py qa_gate.py check ...` runs a skill script: docs/status.json checks use it, since "$SKILL/..." is
no real variable and cmd.exe expands neither it nor $(...).

Copied into a game repo's tools/ at setup. Env TRANSLATE_SKILL overrides the default (a non-plugin install).
"""
import os, subprocess, sys

SKILL = os.environ.get("TRANSLATE_SKILL") or os.path.expanduser(
    "~/.claude/plugins/marketplaces/retro-translation/skills/translate-retro-game")
if not os.path.isfile(os.path.join(SKILL, "SKILL.md")):
    sys.exit(f"translate-retro-game skill not found at {SKILL}: install the plugin, or set TRANSLATE_SKILL to its folder")
SCRIPTS = os.path.join(SKILL, "scripts")
try:  # a harness may start a check with a dead stdin handle: redirected subprocess calls then die with WinError 6
    os.fstat(0)
except OSError:
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)

if __name__ == "__main__":
    if sys.argv[1:]:
        sys.exit(subprocess.run([sys.executable, "-X", "utf8", os.path.join(SCRIPTS, sys.argv[1]), *sys.argv[2:]]).returncode)
    print(SKILL.replace("\\", "/"))
