"""clean.py: free disk space in a published project by deleting what can be rebuilt or downloaded again.

Deletes build/, out/, output*/, .pytest_cache/, .venv/, __pycache__/, emulator downloads and work/, except what the next
release's gates read: KEEP, every text file under work/qa/ but .log and .lua (a project gate keeps its record there), and
the files that a QA manifest or a committed .tsv names (sheets, boxes.tsv's proof shots). An emulator download is a
tools/ subdirectory with an .exe or .dll at its top; one holding a BIOS or Firmware folder is kept. Only paths git
ignores and doesn't track. rom/ and release/ are never touched.
Skips a project with no git tag, local or on origin (not published), unless --force. Dry run unless --yes.

    python -X utf8 $SKILL/scripts/clean.py                      # the project in the current folder, dry run
    python -X utf8 $SKILL/scripts/clean.py H:/translation/* --yes"""
import argparse
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import nostdin

KEEP = ("states", "saves", "tl", "exe", "review", "qa/verdicts", "qa/story", "qa/review", "qa/plog2")
NOT_RECORDS = {".log", ".lua", ".png", ".bmp", ".jpg"}  # emulator logs (1.5 GB in one game), generated scripts, frames
SAVES = {".sav", ".srm", ".state", ".mss", ".sstate", ".ppst", *(f".ds{i}" for i in range(10))}  # as in .gitignore


def git(repo, *args, **kw):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, encoding="utf-8", **kw)


def is_emulator(d):
    names = {p.name.lower() for p in d.iterdir()}
    if names & {"bios", "firmware"}:
        return False  # user-supplied BIOS lives here; not downloadable
    return any(n.endswith((".exe", ".dll")) for n in names)


def is_record(p):
    if p.suffix.lower() in NOT_RECORDS:
        return False
    try:
        with open(p, "rb") as f:
            return not re.search(rb"[\0\xff]", f.read(4096))  # no text has FF; a blank PS2 memory card is FF
    except OSError:
        return True  # can't tell: keep it


def kept(repo, tracked):
    """Paths under work/ to keep: (what can't be rebuilt and the QA manifests' sheets, what the other gates read)."""
    keep, records, manifests = {repo / "work" / k for k in KEEP}, set(), []
    for d, _, files in os.walk(repo / "work/qa"):  # not rglob: it can follow a junction out of the project
        records |= {p for p in (Path(d, f) for f in files) if is_record(p)}
        manifests += [Path(d, f) for f in files if f == "manifest.tsv"]
    for m in manifests:
        keep |= {repo / ln.split("\t")[1] for ln in m.read_text(encoding="utf-8").splitlines() if "\t" in ln}
    for t in (repo / t for t in tracked if t.endswith(".tsv")):
        cells = re.split(r"[\t\r\n]+", t.read_text(encoding="utf-8", errors="replace")) if t.is_file() else []
        records |= {repo / c for c in cells if c.startswith("work/") and os.path.isfile(repo / c)}
    return {p.resolve() for p in keep}, {p.resolve() for p in records}


def expand(d, keep, holders, save_dirs):
    """Children of d to delete: a kept path is skipped, a folder holding one is opened up. Saves stay in save_dirs only:
    a run folder opened for its log held 4.9 GB of savestates in one game."""
    out, saves = [], d.resolve() in save_dirs
    for p in d.iterdir():
        r = p.resolve()
        if r in keep or saves and p.suffix in SAVES or p.is_dir() and (p.is_symlink() or p.is_junction()):
            continue  # a linked folder's files live elsewhere
        out += expand(p, keep, holders, save_dirs) if p.is_dir() and r in holders else [p]
    return out


def candidates(repo):
    tracked = git(repo, "ls-files", "-z").stdout.split("\0")[:-1]
    picked = [repo / n for n in ("build", "out", ".pytest_cache", ".venv")] + list(repo.glob("output*"))
    if (repo / "work").is_dir():
        keep, records = kept(repo, tracked)
        save_dirs = {a for k in keep for a in k.parents}
        picked += expand(repo / "work", keep | records, save_dirs.union(*(k.parents for k in records)), save_dirs)
    if (repo / "tools").is_dir():
        picked += [p for p in (repo / "tools").iterdir() if p.is_dir() and is_emulator(p)]
    skip = set(picked) | {repo / ".git", repo / "rom"}
    for dirpath, dirs, _ in os.walk(repo):
        if "__pycache__" in dirs and Path(dirpath, "__pycache__") not in skip:
            picked.append(Path(dirpath, "__pycache__"))
        dirs[:] = [d for d in dirs if d != "__pycache__" and Path(dirpath, d) not in skip]
    # one git call for all: opened folders give thousands of paths
    rel = {p.relative_to(repo).as_posix(): p for p in picked if p.exists()}
    ignored = set(git(repo, "check-ignore", "-z", "--stdin", input="\0".join(rel)).stdout.split("\0"))
    in_git = {a.as_posix() for t in tracked for a in (Path(t), *Path(t).parents)}
    return [p for r, p in rel.items() if r in ignored and r not in in_git]


def size(p):
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def make_writable(func, path, _):  # git objects in nested clones are read-only on Windows
    os.chmod(path, stat.S_IWRITE)
    func(path)


def clean(repo, yes, force):
    if not (repo / ".git").exists():
        print(f"{repo}: not a git repo, skipped")
        return 0
    published = git(repo, "tag").stdout.strip() or git(repo, "ls-remote", "--tags", "origin").stdout.strip()
    if not published and not force:
        print(f"{repo}: no git tag here or on origin (not published?), skipped; --force to clean anyway")
        return 0
    print(repo)
    total, lines = 0, {}
    for p in candidates(repo):
        n = size(p)
        total += n
        lines.setdefault(Path(*p.relative_to(repo).parts[:3]), []).append(n)  # work/qa/<run>: one line, not its frames
        if yes:
            shutil.rmtree(p, onexc=make_writable) if p.is_dir() else make_writable(os.unlink, p, None)
    for name, ns in lines.items():
        print(f"  {sum(ns) / 2**20:9.1f} MB  {name}" + (f"  ({len(ns)} items in it)" if len(ns) > 1 else ""))
    print(f"  {total / 2**20:.1f} MB {'freed' if yes else 'to free (dry run; --yes to delete)'}")
    return total


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("repos", nargs="*", type=Path, default=[Path()], help="project directories (default: this one)")
    ap.add_argument("--yes", action="store_true", help="delete; without it, only list")
    ap.add_argument("--force", action="store_true", help="clean projects with no git tag too")
    args = ap.parse_args()
    total = sum(clean(r.resolve(), args.yes, args.force) for r in args.repos if r.is_dir())
    if len(args.repos) > 1:
        print(f"total: {total / 2**30:.2f} GB")
