"""Free disk before a tour: delete the frames and states of past tour rounds, keep their logs.

    python prune_runs.py RUNDIR.. [--refs FILE..] [--yes]

Run it before every new tour round on the run dirs of rounds already reviewed (e.g. work/qa/cover/tour_r4),
not once at the end of the project: one round of frame dumps is many GB and the next run can die on a full disk.
Keeps every text file (.txt .log .tsv .json .md .csv .lua), so textcover.py and qa_gate.py init --cover still read
the old rounds' logs. Deletes everything else (frame PNGs, sheets, savestates); a later re-tour makes new ones.
--refs: notes that cite evidence (docs/status.md, work/qa/verdicts/*.tsv, bug notes); a file whose path, or a
directory below RUNDIR on its path, appears in one of them is kept. Without --yes, only lists what it would delete.
Keep the round you will compare against (the last one) out of RUNDIR.
"""
import argparse, glob, os, re, shutil, sys

TEXT = {".txt", ".log", ".tsv", ".json", ".md", ".csv", ".lua"}


def posix(p):
    return os.path.relpath(p).replace("\\", "/")


def citations(refs):
    """Every path-like token in refs, with each of its '/'-suffixes (so absolute paths match relative ones)."""
    out = set()
    for tok in re.findall(r"[\w./:-]+", refs):
        tok = tok.rstrip(".:")
        parts = tok.split("/")
        out.update("/".join(parts[i:]) for i in range(len(parts)))
    return out


def cited(path, rundir, cites):
    """True when cites name path, or a directory between rundir (exclusive) and path."""
    p, stop = posix(path), posix(rundir)
    while p and p != stop and len(p) > len(stop):
        if p in cites:
            return True
        p = os.path.dirname(p)
    return False


def plan(rundirs, refs=""):
    """(files to delete, bytes, files kept because cited)."""
    drop, size, kept = [], 0, 0
    refs = citations(refs) if refs else None
    for d in rundirs:
        for root, _, files in os.walk(d):
            for f in files:
                path = os.path.join(root, f)
                if os.path.splitext(f)[1].lower() in TEXT:
                    continue
                if refs and cited(path, d, refs):
                    kept += 1
                    continue
                drop.append(path)
                size += os.path.getsize(path)
    return drop, size, kept


def prune_empty(d):
    for root, dirs, files in os.walk(d, topdown=False):
        if root != d and not os.listdir(root):
            os.rmdir(root)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("rundirs", nargs="+", help="run dirs of past rounds (globs allowed)")
    ap.add_argument("--refs", nargs="*", default=[], help="notes whose cited paths are kept (globs allowed)")
    ap.add_argument("--yes", action="store_true", help="delete; without it, only list")
    a = ap.parse_args(argv)
    rundirs = sorted({d for g in a.rundirs for d in (glob.glob(g) or [g]) if os.path.isdir(d)})
    if not rundirs:
        sys.exit("no run dirs found")
    refs = ""
    for g in a.refs:
        for f in glob.glob(g, recursive=True):
            with open(f, encoding="utf-8", errors="replace") as fh:
                refs += fh.read().replace("\\", "/") + "\n"
    drop, size, kept = plan(rundirs, refs)
    for d in rundirs:
        n = sum(1 for p in drop if p.startswith(os.path.join(d, "")))
        print(f"{posix(d)}: {n} files")
    print(f"{'deleting' if a.yes else 'would delete'} {len(drop)} files, {size / 2**30:.2f} GiB; "
          f"{kept} cited files kept; logs kept")
    if a.yes:
        for p in drop:
            os.remove(p)
        for d in rundirs:
            prune_empty(d)
    return 0


if __name__ == "__main__":
    sys.exit(main())
