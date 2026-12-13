"""Claude Code PostToolUse hook for Edit and Write: flags a .tsv row with fewer columns than its first line.

The file tools drop a tab at the end of a line or of an edit string, so an empty last column vanished or two columns
merged (7 times in 3 repos, Dec 2026) despite the ground rule. Exit 2 + stderr shows the rows to the agent.
"""
import json, sys

path = json.load(sys.stdin).get("tool_input", {}).get("file_path", "")
if not path.lower().endswith(".tsv"):
    sys.exit(0)
try:
    lines = open(path, encoding="utf-8", errors="replace", newline="").read().replace("\r\n", "\n").split("\n")
except OSError:
    sys.exit(0)
want = lines[0].count("\t")
short = [f"line {n} has {l.count(chr(9)) + 1}" for n, l in enumerate(lines, 1)
         if l and not l.startswith("#") and l.count("\t") < want]
if short:
    print(f"{path}: line 1 has {want + 1} columns, but {'; '.join(short[:8])}{' ...' if len(short) > 8 else ''}. "
          "Edit/Write drop a trailing tab: rewrite those rows so a non-empty column ends the line or the edit.",
          file=sys.stderr)
    sys.exit(2)
