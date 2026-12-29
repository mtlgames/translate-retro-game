"""NDS release gate: null-pointer accesses only the translation makes. A console freezes on one; DeSmuME plays on.

    python -X utf8 nullread.py ORIGINAL.nds BUILT.nds "tools/tour.py --rom {rom} --out {out}" ["CMD" ...] [--out work/nullread]

CMD is any command that plays the game through this skill's emu.py: the project's own tours, `{scripts}/scene_states.py
regen ...`, or `{scripts}/emu.py {rom} --out {out} --route ...` for a cold boot. It must take the ROM and a fresh output
folder. A CMD starting with a .py file runs under this Python. Each runs on BUILT with lua/probes/nullread.lua loaded
(emu.py, env NULLREAD; interpreter, ~4x slower). Many Japanese games read address 0 themselves, so a CMD with hits runs
again on ORIGINAL, and only hits that the same run (same folder below {out}) doesn't make there fail the gate.

Exit 0: no such hit (kept in OUT/passed.txt: the same build and commands aren't played twice). 1: hits listed. 2: a CMD
failed, or none of its emu.py runs was an NDS run, so nothing is proven. Not covered: scenes no CMD plays, and wild
pointers that land in real memory.
"""
import argparse
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBE = HERE / "lua/probes/nullread.lua"
HIT = re.compile(r"(NULL\w+) (\d+) (\w+) pc=(\w+) lr=(\w+)")


def play(cmd, rom, folder):
    """Run CMD on ROM: (exit code, {run folder below {out}: {(kind, pc, lr): log line}})."""
    shutil.rmtree(folder, ignore_errors=True)
    logs, out = folder / "logs", folder / "out"
    logs.mkdir(parents=True)
    words = [w.replace("{rom}", str(rom)).replace("{out}", str(out)).replace("{scripts}", str(HERE))
             for w in shlex.split(cmd)]
    if words[0].endswith(".py"):
        words = [sys.executable, "-X", "utf8", *words]
    code = subprocess.run(words, env={**os.environ, "NULLREAD": str(logs)}, stdin=subprocess.DEVNULL).returncode
    return code, collect(logs, out)


def collect(logs, out):
    runs = {}
    for log in sorted(logs.glob("*.txt")):
        first, *lines = log.read_text(encoding="utf-8").splitlines()
        run = runs.setdefault(os.path.relpath(first.split("\t", 1)[1], out).replace("\\", "/"), {})
        for m in map(HIT.match, lines):
            run.setdefault((m[1], m[4], m[5]), m[0])
    return runs


def only_new(built, original):
    """[(run, log line)] of the hits BUILT makes and ORIGINAL doesn't in the same run."""
    return [(run, line) for run, hits in built.items() for key, line in hits.items() if key not in original.get(run, {})]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("original", type=Path)
    ap.add_argument("built", type=Path)
    ap.add_argument("cmd", nargs="+")
    ap.add_argument("--out", type=Path, default=Path("work/nullread"))
    ap.add_argument("--allow", action="append", default=[], metavar="PC",
                    help="ignore hits at this instruction (as logged), once traced and shown not to come from the "
                    "translation; write the reason in docs/decisions.md")
    a = ap.parse_args(argv)
    if any("{rom}" not in c or "{out}" not in c for c in a.cmd):
        sys.exit("nullread.py: each CMD needs {rom} and {out}")
    out, passed = a.out.resolve(), a.out / "passed.txt"
    h = hashlib.sha1(PROBE.read_bytes() + "\n".join(a.cmd + a.allow).encode())
    for rom in (a.original, a.built):
        h.update(rom.read_bytes())
    if passed.is_file() and passed.read_text(encoding="utf-8") == h.hexdigest():
        print(f"nullread.py: {a.built.name} passed before with these commands ({passed})")
        return 0
    bad, count, unproven = [], 0, []
    for n, cmd in enumerate(a.cmd):
        print(f"nullread.py: {a.built.name}: {cmd}", flush=True)
        code, runs = play(cmd, a.built.resolve(), out / f"built{n}")
        count += len(runs)
        if code or not runs:
            unproven.append(f"nullread.py: exit {code}, {len(runs)} NDS runs with the probe, nothing proven: {cmd}")
        if any(runs.values()):
            print(f"nullread.py: {sum(map(bool, runs.values()))} runs with hits, the same on {a.original.name}", flush=True)
            code, twins = play(cmd, a.original.resolve(), out / f"original{n}")
            bad += [(run, line) for run, line in only_new(runs, twins) if HIT.match(line)[4] not in a.allow]
            if code:
                print(f"nullread.py: exit {code} on {a.original.name}: a run it didn't finish shows its hits as new")
    for run, line in bad:
        print(f"{run}\t{line}")
    if bad:
        print(f"nullread.py: FAIL, {len(bad)} null accesses the original doesn't make: a console freezes there")
        return 1
    if unproven:
        print("\n".join(unproven))
        return 2
    passed.write_text(h.hexdigest(), encoding="utf-8")
    print(f"nullread.py: ok, no null access of its own in {count} runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
