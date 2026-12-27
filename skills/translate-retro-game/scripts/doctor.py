"""Check a game repo against Step 0's done-when (SKILL.md): one PASS/FAIL line each, exit 1 on any FAIL.

    python -X utf8 doctor.py REPO [--guard] [--smoke CMD] [--canary tests/test_doctor_canary.py]

Checks core.hooksPath, the committed pre-commit hook (and that it rejects a staged failing test), rom.sha1 against
the dump, tools/skill.py, the instructions file's build/check/smoke/release lines, and git user.name.
--guard runs the guard script on the sed canary (proves the script works, not that the session loaded it).
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

import nostdin

SKILL = Path(__file__).resolve().parents[1]
CANARY = """import unittest


class DoctorCanary(unittest.TestCase):
    def test_canary(self):
        self.fail("doctor.py canary: the pre-commit hook must reject this commit")
"""
PLACEHOLDER = re.compile(r"<[^<>\s][^<>\n]*>")


def git(repo, *args, **kw):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, **kw)


def hooks_path(repo):
    v = git(repo, "config", "core.hooksPath").stdout.strip()
    return v == "tools/hooks", f"core.hooksPath = {v or '(unset)'}"


def hook_committed(repo):
    ok = git(repo, "cat-file", "-e", "HEAD:tools/hooks/pre-commit").returncode == 0
    return ok, "tools/hooks/pre-commit in HEAD" if ok else "tools/hooks/pre-commit not committed"


def hook_rejects(repo, canary):
    """Stage a failing test in a throwaway index copy and run the hook through git (so core.hooksPath counts too).
    The repo's index and HEAD are untouched; the canary file is removed afterwards."""
    path = repo / canary
    if path.exists():
        return False, f"{canary} already exists: remove it or pass --canary"
    created = [d for d in reversed(path.parents) if not d.exists()]
    index = Path(repo, git(repo, "rev-parse", "--git-path", "index").stdout.strip())
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"))
        if index.exists():
            shutil.copy(index, env["GIT_INDEX_FILE"])
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(CANARY, encoding="utf-8")
            git(repo, "add", "-f", canary, env=env)
            r = subprocess.run(["git", "hook", "run", "pre-commit"], cwd=repo, env=env, capture_output=True, text=True)
        finally:
            path.unlink(missing_ok=True)
            for pyc in path.parent.glob(f"__pycache__/{path.stem}.*.pyc"):
                pyc.unlink()
            for d in reversed(created):
                shutil.rmtree(d, ignore_errors=True)
    out = (r.stdout + r.stderr).strip()
    if r.returncode and "check failed" in out:
        return True, "a staged failing test is rejected"
    if r.returncode:
        return False, "hook failed, but not on the check: " + out.splitlines()[-1] if out else "hook failed silently"
    return False, f"hook passed a staged failing test ({canary}): does CHECK= run it?"


def rom_sha1(repo):
    f = repo / "rom.sha1"
    if not f.exists():
        return False, "no rom.sha1"
    bad = []
    for line in f.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):  # the template's rom.sha1 has a comment header
            continue
        want, name = line.split(None, 1)
        p = repo / name.lstrip("*")
        if not p.exists():
            bad.append(f"{name}: missing")
        elif hashlib.sha1(p.read_bytes()).hexdigest() != want.lower():
            bad.append(f"{name}: sha1 differs")
    return not bad, "; ".join(bad) or "dump matches rom.sha1"


def skill_py(repo):
    r = subprocess.run([sys.executable, "tools/skill.py"], cwd=repo, capture_output=True, text=True)
    out = r.stdout.strip()
    return r.returncode == 0 and os.path.isdir(out), out or (r.stderr.strip() or "tools/skill.py failed")


def instructions(repo):
    text = ""
    for name in ("AGENTS.md", "CLAUDE.md"):
        if (repo / name).exists():
            text += (repo / name).read_text(encoding="utf-8") + "\n"
    if not text:
        return False, "no AGENTS.md or CLAUDE.md"
    bad = []
    for word in ("build", "check", "smoke", "release"):
        lines = re.findall(rf"(?im)^\s*[-*]\s*\**{word}\**\s*:(.*)$", text)
        if not any("`" in l and not PLACEHOLDER.search(l) for l in lines):
            bad.append(f"{word}: " + ("placeholder left" if lines else "no '- " + word.capitalize() + ":' line"))
    # guardian: Smoke/Warp ran "$SKILL/scripts/emu.py" with SKILL never set, so the shell opened /scripts/emu.py
    if re.search(r"\$\{?SKILL\b", text) and not re.search(r"(?m)^\s*(export\s+)?SKILL=", text):
        bad.append('$SKILL used but never set: write "$(python tools/skill.py)/scripts/..."')
    return not bad, "; ".join(bad) or "build, check, smoke, release commands named"


def user_name(repo):
    v = git(repo, "config", "user.name").stdout.strip()
    return bool(v), f"user.name = {v}" if v else "git user.name unset: ask the user which identity to commit as"


def guard(repo):
    script = repo / ".claude/hooks/guard_bash.py"
    script = script if script.exists() else SKILL / "scripts/hooks/guard_bash.py"
    payload = json.dumps({"tool_input": {"command": "sed -i s/a/a/ hook-canary.py"}, "cwd": str(repo)})
    r = subprocess.run([sys.executable, str(script)], input=payload, capture_output=True, text=True)
    return r.returncode == 2, (f"{script.name} blocks the canary" if r.returncode == 2 else f"exit {r.returncode}") + \
        " (script only: the in-session canary proves the hook is loaded)"


def copies(repo):
    """tools/X.py that is an old copy of the skill's scripts/X.py: the copy keeps the bugs the skill fixed since
    (tybo shipped three patches with original ROM data through a copied bps.py)."""
    def text(p):  # an autocrlf checkout of either side is not a stale copy
        return p.read_bytes().replace(b"\r\n", b"\n")
    stale = [p.name for p in sorted((repo / "tools").glob("*.py"))
             if (SKILL / "scripts" / p.name).exists() and text(p) != text(SKILL / "scripts" / p.name)]
    # SKILL.md has the build keep its own tbl/bps/romdiff copies: those get re-copied, the rest called through $SKILL
    kept = [n for n in stale if n in ("tbl.py", "bps.py", "romdiff.py")]
    fix = "; ".join(s for s in (kept and f"re-copy {', '.join(kept)} from $SKILL/scripts/",
                                len(kept) < len(stale) and "call the others as $SKILL/scripts/<name>") if s)
    return not stale, (f"differ from the skill's scripts/: {', '.join(stale)} ({fix}; rename a game-specific fork)"
                       if stale else "no stale copies of skill scripts in tools/")


def smoke(repo, cmd):
    # Windows shell=True is cmd.exe, which leaves the documented "$(python tools/skill.py)" unexpanded: use git's sh
    sh = git(repo, "var", "GIT_SHELL_PATH").stdout.strip() if os.name == "nt" else ""
    r = subprocess.run([sh, "-c", cmd] if sh else cmd, shell=not sh, cwd=repo)
    return r.returncode == 0, f"exit {r.returncode}: {cmd}"


def doctor(repo, use_guard=False, smoke_cmd=None, canary="tests/test_doctor_canary.py"):
    repo = Path(repo).resolve()
    checks = [("hooksPath", lambda: hooks_path(repo)), ("hook committed", lambda: hook_committed(repo)),
              ("hook rejects", lambda: hook_rejects(repo, canary)), ("rom.sha1", lambda: rom_sha1(repo)),
              ("skill.py", lambda: skill_py(repo)), ("instructions", lambda: instructions(repo)),
              ("user.name", lambda: user_name(repo)), ("skill copies", lambda: copies(repo))]
    if use_guard:
        checks.append(("guard", lambda: guard(repo)))
    if smoke_cmd:
        checks.append(("smoke", lambda: smoke(repo, smoke_cmd)))
    failed = 0
    for name, fn in checks:
        try:
            ok, msg = fn()
        except Exception as e:  # one broken check must not hide the others
            ok, msg = False, f"{type(e).__name__}: {e}"
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:15s} {msg}")
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--guard", action="store_true", help="run the guard hook script on the sed -i canary")
    ap.add_argument("--smoke", help="the repo's smoke command (run through the shell from REPO)")
    ap.add_argument("--canary", default="tests/test_doctor_canary.py",
                    help="where the failing test goes; must be a path the hook's CHECK runs")
    a = ap.parse_args(argv)
    sys.exit(doctor(a.repo, a.guard, a.smoke, a.canary))


if __name__ == "__main__":
    main()
