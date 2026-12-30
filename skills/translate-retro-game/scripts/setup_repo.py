"""Step 0's mechanical setup in a game repo (SKILL.md Step 0), idempotent: re-running changes only what's missing.

    python -X utf8 setup_repo.py REPO [--check CMD] [--rom rom/FILE] [--claude [--hooks] [--skill-path PATH]]

Copies tools/skill.py and tools/hooks/pre-commit (CHECK= from --check), sets core.hooksPath, adds missing
.gitattributes/.gitignore lines, writes rom.sha1, and with --claude merges assets/settings.json into
.claude/settings.json. Never clones the template, never sets the git identity. Prints each change.
"""
import argparse, json, os, re, subprocess, sys
from pathlib import Path

import nostdin
from qa_gate import build_files, sha1

SKILL = Path(__file__).resolve().parents[1]
PLUGIN = os.path.expanduser("~/.claude/plugins/marketplaces/retro-translation/skills/translate-retro-game")
BINARY = ["*.sfc", "*.smc", "*.gb", "*.gbc", "*.gba", "*.nds", "*.nes", "*.pce", "*.bin", "*.iso", "*.cso", "*.chd",
          "*.img", "*.png", "*.bmp", "*.gif", "*.jpg", "*.ttf", "*.otf", "*.bps", "*.ips", "*.xdelta", "*.zip"]
IGNORE = ["rom/", "build/", "work/", "dist/", "release/", "!docs/release/", "*.mss", "*.sstate", "*.ppst", "*.ds[0-9]", "*.state",
          "tools/*/", "!tools/routes/", "!tools/debug/", "!tools/lua/", "!tools/hooks/",
          "!tools/asm/", "!tools/emu-config/"]


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def write(path, data, changes):
    """Write bytes only when they differ (LF kept as is); record the change."""
    if path.exists() and path.read_bytes() == data:
        return
    changes.append(("updated " if path.exists() else "created ") + path.as_posix())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def add_lines(path, lines, changes):
    old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    missing = [l for l in lines if l not in old]
    if "tools/*/" in missing:  # negations only work after it: re-add them below
        missing += [l for l in lines if l.startswith("!tools/") and l not in missing]
    if missing:
        text = "\n".join(old + missing) + "\n"
        path.write_bytes(text.encode("utf-8"))
        changes.append(f"{path.name}: added {' '.join(missing)}")


def merge_settings(repo, hooks, skill_path, changes):
    asset = json.loads((SKILL / "assets/settings.json").read_text(encoding="utf-8"))
    path = repo / ".claude/settings.json"
    cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    before = json.dumps(cur, sort_keys=True)
    env = cur.setdefault("env", {})
    for k, v in asset["env"].items():
        env.setdefault(k, v)
    perms = cur.setdefault("permissions", {})
    for k, v in asset["permissions"].items():
        perms[k] = perms.get(k, []) + [x for x in v if x not in perms.get(k, [])]
    if hooks:
        for event, groups in asset["hooks"].items():
            have = cur.setdefault("hooks", {}).setdefault(event, [])
            cmds = {h.get("command") for g in have for h in g.get("hooks", [])}
            for g in groups:
                g = json.loads(json.dumps(g))  # copy
                for h in g["hooks"]:
                    h["command"] = h["command"].replace("$CLAUDE_PROJECT_DIR/.claude/hooks/", f"{skill_path}/scripts/hooks/")
                if not any(h["command"] in cmds for h in g["hooks"]):
                    have.append(g)
    if json.dumps(cur, sort_keys=True) != before:
        write(path, (json.dumps(cur, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), changes)


def setup(repo, check=None, rom=None, claude=False, hooks=False, skill_path=None):
    repo = Path(repo).resolve()
    if git(repo, "rev-parse", "--git-dir").returncode:
        sys.exit(f"{repo} is not a git repo: git init (or copy the template in) first")
    changes, warnings = [], []
    write(repo / "tools/skill.py", (SKILL / "assets/skill.py").read_bytes(), changes)

    hook = (SKILL / "scripts/hooks/pre-commit").read_text(encoding="utf-8")
    target = repo / "tools/hooks/pre-commit"
    if check is not None:
        line = "CHECK='" + check.replace("'", "'\\''") + "'"
    elif target.exists():  # keep the repo's own CHECK
        line = next((l for l in target.read_text(encoding="utf-8").splitlines() if l.startswith("CHECK=")), None)
    else:
        line = None
        warnings.append("pre-commit CHECK left at the default (pytest): pass --check with the repo's one-command check")
    if line:
        hook = re.sub(r"(?m)^CHECK=.*$", lambda m: line, hook, count=1)
    write(target, hook.replace("\r\n", "\n").encode("utf-8"), changes)
    if git(repo, "config", "core.hooksPath").stdout.strip() != "tools/hooks":
        git(repo, "config", "core.hooksPath", "tools/hooks")
        changes.append("git config core.hooksPath tools/hooks")

    if "i/crlf" in git(repo, "ls-files", "--eol").stdout:
        warnings.append(".gitattributes skipped: the index holds CRLF files (git ls-files --eol | grep i/crlf); "
                        "renormalizing churns every file, ask the user first")
    else:
        add_lines(repo / ".gitattributes", ["* text=auto eol=lf"] + [p + " binary" for p in BINARY], changes)
    add_lines(repo / ".gitignore", IGNORE, changes)

    if rom:
        rom_path = (repo / rom).resolve()
        pins = repo / "rom.sha1"
        head = [l for l in pins.read_text(encoding="utf-8").splitlines() if l.startswith("#")] if pins.exists() else []
        lines = [f"{sha1(f)}  {os.path.relpath(f, repo)}".replace("\\", "/") for f in build_files(str(rom_path))]
        write(pins, "".join(l + "\n" for l in head + lines).encode(), changes)  # keep the template's comment

    if claude or hooks:
        if hooks and not skill_path:
            skill_path = os.environ.get("TRANSLATE_SKILL") or (PLUGIN if os.path.isdir(PLUGIN) else None)
            if not skill_path:
                sys.exit("--hooks needs --skill-path: the plugin marketplace clone or the skill folder (SKILL.md top)")
        merge_settings(repo, hooks, skill_path and skill_path.replace("\\", "/"), changes)

    for c in changes:
        print("changed:", c)
    for w in warnings:
        print("warning:", w)
    if not changes:
        print("no changes: already set up")
    return changes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--check", help="the repo's one-command check, written to the pre-commit hook's CHECK= line")
    ap.add_argument("--rom", help="the clean dump (path in the repo, e.g. rom/game.sfc): writes rom.sha1; "
                    "for a disc in several tracks its .cue, which pins every track")
    ap.add_argument("--claude", action="store_true", help="merge env and permissions into .claude/settings.json")
    ap.add_argument("--hooks", action="store_true", help="with --claude: also the guard and SessionStart hooks")
    ap.add_argument("--skill-path", help="stable skill path for the guard hook command (default: the plugin "
                    "marketplace clone, or env TRANSLATE_SKILL)")
    a = ap.parse_args(argv)
    setup(a.repo, a.check, a.rom, a.claude, a.hooks, a.skill_path)


if __name__ == "__main__":
    main()
