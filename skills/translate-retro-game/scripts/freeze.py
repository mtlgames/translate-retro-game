"""Freeze check over a savestate library: load each state, play a short route, and fail when the screen never
changes (stuck cursor, hung menu) or ends blank (black screen).

    python freeze.py work/states --rom build/game.sfc --route-str "8 up;30 -;8 a;60 -" --out work/qa/freeze [--jobs N]

Every STATES_DIR/*.<the ROM's state ext> runs as its own emu.py --state-in (idle 10 frames, 160 on NDS for the JIT
grey screen, then the route); OUT/<state name>/ keeps a shot before the route and final.png after it. Frozen: the two
are identical (sheet.diff 0). Exit 1 listing frozen, blank and failed states. Paths may be Git Bash style (/c/...).
"""
import argparse, glob, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import emu, play, scene_states as scenes, sheet  # noqa: E402


def check(a, state):
    name = os.path.splitext(os.path.basename(state))[0]
    out = os.path.join(a.out, name)
    idle = 160 if state.endswith(".dst") else 10  # DeSmuME QA fork can show grey ~125 frames after a state load
    rc, text = scenes.emu_run(a.rom, out, "--state-in", state, "--route-str", f"{idle} -;{a.route_str}",
                              "--shots", str(idle - 2), "--smoke")
    if rc == 3:
        return f"{name}: BLANK final frame ({out})"
    if rc:
        return f"{name}: emu.py exit {rc}: " + " | ".join(text.strip().splitlines()[-2:])
    shots = sorted(glob.glob(os.path.join(out, "f[0-9]*.png")))
    if not shots:
        return f"{name}: no shot before the route ({out})"
    if sheet.diff(sheet.read_png(shots[0]), sheet.read_png(os.path.join(out, "final.png"))) == 0:
        return f"{name}: FROZEN, the screen didn't change over the route ({out})"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("states")
    ap.add_argument("--rom", required=True)
    ap.add_argument("--route-str", required=True, help='presses that must change the screen, e.g. "8 up;30 -;8 a;60 -"')
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args(argv)
    a.states, a.rom, a.out = (emu.winpath(p) for p in (a.states, a.rom, a.out))
    a.out = os.path.abspath(a.out)
    states = sorted(glob.glob(os.path.join(a.states, "*." + play.state_ext(a.rom))))
    if not states:
        sys.exit(f"no *.{play.state_ext(a.rom)} states in {a.states}")
    bad = [m for m in scenes.pool(lambda s: check(a, s), states, a.jobs) if m]
    print(f"{len(states) - len(bad)}/{len(states)} states respond to the route")
    for m in bad:
        print("FAIL", m)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
