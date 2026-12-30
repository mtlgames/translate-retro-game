"""Regenerate the savestate library from the scene list, each state proven by a RAM flag; boot-check edited saves.

    python scene_states.py regen SCENES.tsv --rom BUILT --warp tools/debug/warp.lua --out work/states [--jobs N] [--resume]
                     [--frames 1800] [--debugger] [--var GOD=1].. [--sav-cases "work/saves/stress_*.srm" [--sav-route STR]
                     [--sav-flag ADDR=VAL]]

SCENES.tsv: "scene<TAB>addr=val" per line, both hex (7E1F80=03; "#" comments): the RAM byte that equals val once the scene is reached
(ch3_castle<TAB>0x7E0F12=0x03), then optionally the scene's own run length in frames (tybo's ran 900 to 32000: one
--frames left the title in its attract demo and cut the ending short). Each scene is its own cold boot: emu.py --script WARP (assets/warp.lua.template)
--var SCENE='<scene>' SCENE_FLAG=addr SCENE_VAL=val --frames N --smoke. WARP logs SCENE_OK/SCENE_FAIL whenever the
flag check flips; a scene passes when the last of those is SCENE_OK and the final frame isn't blank. A pass writes
OUT/<scene>.<state ext> (the state at the last frame) and OUT/<scene>.png (its proof shot); a miss writes no state.
Run dirs: OUT/_run/<scene>.
--sav-cases: each matching save boots cold with --sav, plays --sav-route (title > Continue > slot; else --frames idle)
and fails on a blank final frame, or with --sav-flag when that field flag isn't reached at the end (a "data
corrupted" message never reaches the field). Run dirs and proof shots: OUT/_sav/<save name>/final.png.
Exit 1 listing every miss. Paths may be Git Bash style (/c/...).
"""
import argparse, glob, os, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import emu, play  # noqa: E402


def emu_run(rom, out, *args):
    """One emu.py process per run, so --jobs runs in parallel. Returns (exit code, its output)."""
    for _ in range(3):
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "emu.py"), rom, "--out", out, *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != emu.DLL_INIT_FAILED:  # python itself failed to start under load: prints nothing
            break
        time.sleep(10)
    return r.returncode, r.stdout + r.stderr


def pool(fn, items, jobs):
    """fn's results in item order; each prints as it lands, so one hung run doesn't hide the finished ones."""
    with ThreadPoolExecutor(max(1, jobs)) as ex:
        futs = {ex.submit(fn, x): i for i, x in enumerate(items)}
        res = [None] * len(items)
        for n, f in enumerate(as_completed(futs), 1):
            res[futs[f]] = f.result()
            print(f"[{n}/{len(items)}] {res[futs[f]] or 'ok'}", flush=True)
        return res


def flag(s):
    addr, val = s.split("=")
    return int(addr, 16), int(val, 16)  # hex, as RE notes write them; a 0x prefix is fine too


def read_scenes(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if line:
            try:
                name, f, *n = line.split()
                if len(n) > 1:
                    raise ValueError
                rows.append((name, *flag(f), int(n[0]) if n else None))
            except ValueError:
                sys.exit(f"{path}: bad line {line!r}: want scene<TAB>addr=val[<TAB>frames]")
    return rows


def last_mark(out):
    """The last SCENE_OK/SCENE_FAIL word WARP logged, or None."""
    log = os.path.join(out, "log.txt")
    marks = [ln.split()[0] for ln in open(log, encoding="utf-8", errors="replace")
             if ln.startswith(("SCENE_OK", "SCENE_FAIL"))] if os.path.exists(log) else []
    return marks[-1] if marks else None


def why(rc, text, out, want_flag=True):
    if rc == 3:
        return "blank final frame"
    if rc:
        return f"emu.py exit {rc}: " + " | ".join(text.strip().splitlines()[-2:])
    mark = last_mark(out)
    if want_flag and mark is None:
        return "no SCENE_OK/SCENE_FAIL in log.txt (the warp script must log them: assets/warp.lua.template)"
    if want_flag and mark != "SCENE_OK":
        return "flag not set at the end of the run"


def filename(scene):
    """The scene's file and folder name: "dom1:script" is none on Windows (WinError 267 on every such scene)."""
    return re.sub(r'[<>:"/\\|?*]', lambda m: f"%{ord(m[0]):02X}", scene)


def regen(a, ext, row):
    name, addr, val, frames = row
    file = filename(name)
    done = os.path.join(a.out, f"{file}.{ext}")
    out = os.path.join(a.out, "_run", file)
    stamp = os.path.join(out, "scene.txt")  # the row it was proven with
    if (a.resume and os.path.exists(done) and os.path.getmtime(done) >= max(map(os.path.getmtime, (a.rom, a.warp)))
            and os.path.exists(stamp) and open(stamp, encoding="utf-8").read() == repr(row)):
        return None  # made from this build, warp script and row by a run that was killed later
    state = os.path.join(out, f"{file}.{ext}")
    rc, text = emu_run(a.rom, out, "--script", a.warp, "--var", f"SCENE={emu.lua_value(name)}",
                       "--var", f"SCENE_FLAG={addr}", "--var", f"SCENE_VAL={val}", "--frames", str(frames or a.frames),
                       "--state-out", state, "--smoke", *(["--debugger"] if a.debugger else []), *[x for v in a.var or [] for x in ("--var", v)])
    miss = why(rc, text, out) or (None if os.path.exists(state) else "no state written")
    if miss:
        return f"{name}: {miss} ({out})"
    shutil.move(state, done)
    shutil.copy(os.path.join(out, "final.png"), os.path.join(a.out, f"{file}.png"))
    with open(stamp, "w", encoding="utf-8") as f:
        f.write(repr(row))


def same_picture(out, rows):
    """Groups of scenes whose proof shots are identical: often a flag that was already true on an earlier screen."""
    by = {}
    for name, *_ in rows:
        p = os.path.join(out, f"{filename(name)}.png")
        if os.path.exists(p):
            with open(p, "rb") as f:
                by.setdefault(f.read(), []).append(name)
    return [g for g in by.values() if len(g) > 1]


def sav_case(a, path):
    out = os.path.join(a.out, "_sav", os.path.splitext(os.path.basename(path))[0])
    args = ["--sav", path, "--smoke"] + (["--route-str", a.sav_route] if a.sav_route else ["--frames", str(a.frames)])
    args += ["--debugger"] if a.debugger else []
    if a.sav_flag:
        addr, val = flag(a.sav_flag)
        args += ["--script", a.warp, "--var", f"SCENE_FLAG={addr}", "--var", f"SCENE_VAL={val}"]
    rc, text = emu_run(a.rom, out, *args)
    miss = why(rc, text, out, bool(a.sav_flag))
    return miss and f"{path}: {miss} ({out})"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["regen"])
    ap.add_argument("scenes")
    ap.add_argument("--rom", required=True)
    ap.add_argument("--warp", required=True, help="the project's warp script (from assets/warp.lua.template)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=1, help="parallel emu.py runs (stock DeSmuME: 1)")
    ap.add_argument("--frames", type=int, default=1800, help="frames per run for scenes without their own; the state is saved at the last one")
    ap.add_argument("--var", action="append", help="NAME=LUA passed to every run (GOD=1, NOENC=1, FAST=1)")
    ap.add_argument("--debugger", action="store_true",
                    help="pass --debugger to emu.py: a warp script with L.on_exec needs it on PS1, and on NDS to miss no call")
    ap.add_argument("--resume", action="store_true",
                    help="skip scenes already proven with this --rom, --warp and scene row (a killed run goes on where it died)")
    ap.add_argument("--sav-cases", help="glob of edited saves to boot-check")
    ap.add_argument("--sav-route", help="route that loads the save in game (title > Continue > slot)")
    ap.add_argument("--sav-flag", help="ADDR=VAL that holds once the loaded save reaches the field")
    a = ap.parse_args(argv)
    for k in ("scenes", "rom", "warp", "out", "sav_cases"):
        setattr(a, k, emu.winpath(getattr(a, k)))
    a.out, a.warp = os.path.abspath(a.out), os.path.abspath(a.warp)
    ext = play.state_ext(a.rom)
    if ext == "ppst":
        sys.exit("PSP: PPSSPP has no Lua for the warp script; poke RAM over psp.py's WebSocket instead")
    rows = read_scenes(a.scenes)
    os.makedirs(a.out, exist_ok=True)
    misses = pool(lambda r: regen(a, ext, r), rows, a.jobs)
    saves = sorted(glob.glob(a.sav_cases)) if a.sav_cases else []
    if a.sav_cases and not saves:
        sys.exit(f"--sav-cases {a.sav_cases}: no files")
    misses += pool(lambda p: sav_case(a, p), saves, a.jobs)
    misses = [m for m in misses if m]
    print(f"{len(rows) + len(saves) - len(misses)}/{len(rows) + len(saves)} ok: {len(rows)} scenes -> {a.out}"
          + (f", {len(saves)} saves" if saves else ""))
    for m in misses:
        print("MISS", m)
    for g in same_picture(a.out, rows):
        print("SAME PICTURE", *g, "- open one: is it the right screen for each?")
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())
