"""Headless emulator runs for translation QA: boot a ROM, play a route, screenshot, exit with a real code.

    python emu.py ROM --out DIR [--route FILE | --route-str "900 -;4 start;300 -"] [--frames N]
                  [--shot-every N] [--shots 120,600] [--state-in S] [--state-out S] [--state-every N]
                  [--sav FILE] [--mash N] [--mash-key KEY] [--script hooks.lua].. [--var NAME=LUA]..
                  [--emu EXE] [--bios BIN] [--debugger] [--timeout SEC] [--stall SEC] [--sheet] [--smoke]

System from the ROM extension:
  .sfc/.smc          -> Mesen: mesen-headless beside Mesen.exe when there (QA fork; no .NET, no threads, no debugger
                        unless --script/--var; ~40% less CPU, 11 MB vs ~85 MB), else Mesen.exe --testRunner
  .gba               -> Mesen (needs <Mesen dir>/Firmware/gba_bios.bin: fetch_emu.py gba-bios)
  .nds               -> DeSmuME: desmume-headless beside DeSmuME.exe when there (QA fork; no window, display or
                        sound, draws only shot/saved frames — including --script/--var runs unless the script shoots,
                        saves or stops dynamically; override with --var SKIP_RENDER=0/1; 3-6x faster, ~150 MB vs ~275 MB).
                        QA fork DeSmuME.exe (has --headless): no window, own ini per run, PNG shots, path states,
                        exec hooks under JIT. Stock: window opens, Lua via lua51.dll beside the exe, shared
                        desmume.ini edited then restored, slot states, --debugger needed for exec hooks
  .iso/.cso with /PSP_GAME -> PPSSPPHeadless via psp.py (no window, WebSocket debugger; --state-in/--state-out are
                        PPSSPP .ppst states; --sav is a save folder, each run a fresh memstick unless --memstick DIR;
                        --emu-arg=--appendconfig=F (with the '=') passes PPSSPPHeadless flags through)
  .cue/.bin/.iso with BOOT2 -> PCSX2 QA fork (pcsx2-headless: no window, no Qt, no audio, Software GS, Lua 5.4 +
                        JIT exec/read/write hooks, path .p2s states, isolated memcard1.ps2; --bios, env PS2_BIOS or
                        tools/bios/ps2-*.bin: fetch_emu.py ps2-bios)
  .cue/.bin/.iso/.chd -> PCSX-Redux (-no-ui; SPU muted, 8x speed; --bios, env PSX_BIOS or tools/bios/scph*.bin (fetch_emu.py psx-bios), else OpenBIOS)
Route: one step per line, "FRAMES BUTTONS" with BUTTONS "-" (none) or "a+start+up"; "#" starts a comment.
Button names per system and where saves land: the end of --help.
The run stops after --frames frames, or when the route ends. Writes DIR/f000120.png..., DIR/final.png, DIR/log.txt.
--smoke fails (exit 3) when final.png is a single flat colour: the black-screen boot check.
--sav copies a battery save (.srm/.sav/.dsv) or PS1 memory card (.mcd) into the run fresh each time; the original
is never written. --state-every N writes DIR/s<frame>.<ext> every N frames (not NDS).
--script (repeatable) appends Lua after the driver; --var NAME=LUA sets a global first (--var WATCH_LO=0x7E1000).
Lua API: L.on_frame(fn(n)), L.log(s), L.shot(name), L.on_exec(..), L.on_read/L.on_write(lo, hi, fn), L.pc(),
L.dump_ppu(prefix), L.dump_ram(path), L.stop() (end now as if --frames ran out: final shot, --state-out; the
rest of the route is dropped), plus the emulator's own API; ROOT is the cwd (dofile(ROOT .. "tools/x.lua")).
Ready-made probes: scripts/lua/probes/.

Exit codes: 0 ok, 2 Lua error (message printed), 3 smoke failed, 124 timeout, 134 failed PCSX2 check, other = emulator failure.
--timeout defaults to max(300, frames/50 + 60) s, frames from --frames or the route.
An emulator that hangs (180 s with no CPU used, Windows) or a PSP game that crashes in a loop is stopped before that: the
last two lines name the reason, the first error and the log (DIR/emulator.log, PSP DIR/ppsspp.log: first 16 MB + last 1 MB).
Emulator lookup: --emu, then tools/**/<exe> in the current repo (each project keeps its own downloaded copy), then env
MESEN / DESMUME / PCSX_REDUX / PPSSPP_HEADLESS.
Emulators run at idle priority, at most env EMU_SLOTS at once machine-wide (default half the cores; emu.py,
play.py, psp.py, scene_states.py share them): a run past the limit prints "waiting for a free emulator slot" and queues.
On Windows, env EMU_CPU_CAP=1..99 hard-caps combined headless emulator CPU usage to that percentage (0/100 = uncapped).
Env NULLREAD=DIR (set by nullread.py) loads probes/nullread.lua into every NDS run and writes its hits to DIR.
Paths may be Git Bash style (/c/Users/...): they are read as C:/Users/... on Windows.
--selfcheck (once per new emulator, before any edits): boots ROM twice to --frames (default 900), once pressing Start
(or --mash-key) there, and exits 1 unless both pass --smoke, the Start run's final frame differs from the idle one (input reaches the
game) and a --script probe's L.log line lands in log.txt (Lua runs; not PSP). Runs land in DIR/idle and DIR/start.
"""
EPILOG = """\
buttons (route steps, --mash-key, play.py presses; combine with +):
  SNES  a b x y l r start select up down left right
  GBA   a b l r start select up down left right
  NDS   a b x y l r start select up down left right lid, t<x>,<y> = touch the bottom screen (0-255, 0-191)
  PS1   cross circle square triangle l1 r1 l2 r2 start select up down left right
  PS2   cross circle square triangle l1 r1 l2 r2 l3 r3 start select up down left right (lx/ly/rx/ry=-1..1)
  PSP   cross circle square triangle ltrigger rtrigger start select up down left right (l/r are rejected),
        aup adown aleft aright = the analog stick
where the game's own save lands:
  Mesen (SNES/GBA)  always copied to DIR/<rom name>.srm (.sav on GBA); a killed run leaves it in DIR/saves-*/
  DeSmuME           with --sav: DIR/<rom name>.dsv
  PCSX-Redux        DIR/memcard1.mcd, a copy of --sav or else of the card beside the exe (never written)
  PCSX2 headless    DIR/memcard1.ps2, a copy of --sav or a fresh 8 MB card (original never written)
  PPSSPP            DIR/memstick/PSP/SAVEDATA (fresh each run), or the --memstick DIR you keep
"""
import argparse, configparser, glob, json, os, re, shutil, struct, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import nostdin  # noqa: E402,F401
import sheet as sheetmod  # noqa: E402

SYSTEMS = {".sfc": "snes", ".smc": "snes", ".gba": "gba", ".nds": "nds",
           ".cue": "psx", ".bin": "psx", ".iso": "psx", ".chd": "psx", ".cso": "psp"}
EXE = {"snes": ("MESEN", "Mesen.exe"), "gba": ("MESEN", "Mesen.exe"), "nds": ("DESMUME", "DeSmuME*.exe"),
       "melonds": ("MELONDS", "melonDS.exe"),  # melon.py
       "psx": ("PCSX_REDUX", "pcsx-redux.exe"),
       "ps2": ("PCSX2_HEADLESS", "pcsx2-headless" + (".exe" if os.name == "nt" else ""))}
LIB = {"snes": "mesen_lib.lua", "nds": "desmume_lib.lua", "psx": "pcsx_lib.lua", "ps2": "pcsx2_lib.lua"}
MASH_KEY = {"psx": "cross", "ps2": "cross"}
DS_SLOT_IN, DS_SLOT_OUT = 9, 8
DLL_INIT_FAILED = 0xC0000142  # Windows: a process failed to start (desktop heap full of parallel runs)


def find_emu(system, required=True):
    """Each project keeps its own emulator build in tools/; it wins over a shared one named by the env var."""
    env, name = EXE[system]
    hits = sorted(glob.glob(os.path.join("tools", "**", name), recursive=True))
    if hits:
        return os.path.abspath(hits[0])
    if os.environ.get(env):
        return os.environ[env]
    if required:
        sys.exit(f"{name} not found under tools/: run scripts/fetch_emu.py, or pass --emu")


def lua_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "{" + ",".join(lua_value(x) for x in v) + "}"
    return json.dumps(str(v).replace("\\", "/"))  # JSON string escapes are valid Lua


def read_route(path):
    steps = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if line:
            n, spec = line.split()
            steps.append([int(n), spec])
    return steps


def mesen_portable(exe):
    """settings.json beside Mesen.exe = portable mode (no first-run wizard) and Lua io access for screenshots.
    ConfigUpgrade 1 (FirstRun) makes the GUI fill in default key mappings on its next start; without it (0) the
    SNES/NES/GB pads stay unmapped and the user can't play the build in this Mesen."""
    path = os.path.join(os.path.dirname(exe), "settings.json")
    cfg = json.load(open(path, encoding="utf-8-sig")) if os.path.exists(path) else {}
    script = cfg.setdefault("Debug", {}).setdefault("ScriptWindow", {})
    # --testRunner never runs the GUI's FirstRun defaults: SNES port 1 stays unattached and emu.setInput is ignored
    port = cfg.setdefault("Snes", {}).setdefault("Port1", {})
    if script.get("AllowIoOsAccess") is True and "ConfigUpgrade" in cfg and port.get("Type"):
        return
    port.setdefault("Type", "SnesController")
    script["AllowIoOsAccess"] = True
    cfg.setdefault("ConfigUpgrade", 1)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def mesen_state(exe, state, out):
    """Mesen loads a state black when its header version ("MSS" + u32 at byte 3) differs from its own, e.g. one
    from the user's newer Mesen. Return the state, or a copy in out/ stamped with this exe's version."""
    d = open(state, "rb").read()
    exe_bytes = open(exe, "rb").read()
    i = exe_bytes.rfind(struct.pack("<I", 0xFEEF04BD))  # VS_FIXEDFILEINFO: FileVersion
    if d[:3] != b"MSS" or i < 0:
        return state
    ms, ls = struct.unpack("<II", exe_bytes[i + 8:i + 16])
    ver = struct.pack("<I", (ms >> 16) << 16 | (ms & 0xFFFF) << 8 | ls >> 16)
    if d[3:7] == ver:
        return state
    print(f"warning: {os.path.basename(state)} is from Mesen {d[5]}.{d[4]}.{d[3]}, this one is "
          f"{ver[2]}.{ver[1]}.{ver[0]}: loading a re-stamped copy; if it still loads black, pass that Mesen "
          "with --emu", file=sys.stderr)
    fixed = os.path.join(out, "_state_in.mss")
    open(fixed, "wb").write(d[:3] + ver + d[7:])
    return fixed


def mesen_cleanup(exe, sav, out, runtime=True):
    """After a Mesen run: keep the battery save as DIR/<rom>.srm, delete the run's saves-* folder (one was left per
    run, and play.py steps all run in one DIR) and its private Mesen (nothing reads it after the run)."""
    if os.path.exists(sav):
        shutil.copy(sav, os.path.join(out, os.path.basename(sav)))
    shutil.rmtree(os.path.dirname(sav), ignore_errors=True)
    if runtime:
        remove_runtime(os.path.dirname(exe))


def remove_runtime(runtime):
    """Delete a run's private Mesen (<out>/_mesen). NTFS caps a file at 1024 hard links, so keeping one per run
    made every run past ~1023 a full binary copy (300+ GB over a project's QA). Retried: a just-killed exe stays
    locked for a moment on Windows."""
    for _ in range(10):
        shutil.rmtree(runtime, ignore_errors=True)
        if not os.path.exists(runtime):
            return
        time.sleep(0.5)
    print(f"warning: could not delete {runtime}", file=sys.stderr)


def mesen_run(exe, out):
    """Private portable config: Mesen's CLI cannot override string-valued save paths."""
    source = os.path.dirname(os.path.abspath(exe))
    runtime = os.path.join(out, "_mesen")
    saves = tempfile.mkdtemp(prefix="saves-", dir=out)
    os.makedirs(runtime, exist_ok=True)
    # Share immutable binaries where possible; settings and saves belong only to this run.
    files = [exe] + [p for p in glob.glob(os.path.join(source, "*"))
                     if os.path.isfile(p) and p.lower().endswith((".dll", ".so", ".dylib"))]
    files += glob.glob(os.path.join(source, "Firmware", "*"))
    copied = 0
    for src in files:
        if not os.path.isfile(src):
            continue
        dst = os.path.join(runtime, os.path.relpath(os.path.abspath(src), source))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst):
            # a link left by a run whose cleanup failed: while any parallel run executes Mesen, Windows refuses to
            # delete every link to it, so removing it here crashed the next run in the same --out (play.py steps)
            if os.path.samefile(src, dst):
                continue
            os.remove(dst)
        try:
            os.link(src, dst)
        except OSError:  # other volume, or NTFS's 1024-links-per-file cap: run() deletes the copy when it ends
            shutil.copy2(src, dst)
            copied += os.path.getsize(dst)
    if copied:
        print(f"warning: copied {copied >> 20} MB of Mesen into {runtime} (hard link refused); look for leftover "
              "_mesen/ folders from killed runs", file=sys.stderr)
    config = os.path.join(source, "settings.json")
    cfg = {}
    if os.path.exists(config):
        with open(config, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    cfg.setdefault("Preferences", {}).update(OverrideSaveDataFolder=True, SaveDataFolder=saves)
    # Mesen's default fills WRAM/SRAM randomly at power-on: the same route then diverged run to run (tybo, frame 1800)
    # Forced, not defaults: a settings.json the GUI saved spells out Random / False / 1 (farland-story-2)
    cfg.setdefault("Snes", {})["RamPowerOnState"] = "AllZeros"
    # Unthrottled, Mesen skips rendering frames that finish within 10 ms of the last one, so a shot showed an older
    # frame at random (SnesPpu.cpp _skipRender): every frame must render for screenshots to repeat
    for system in ("Snes", "Gba"):
        cfg.setdefault(system, {})["DisableFrameSkipping"] = True
    # Stock Mesen 2.2.1 mixes each GBA frame with the one before (LCD ghosting, on by default), but getScreenBuffer
    # starts from an all-black "one before": every shot came out at half brightness (maer)
    cfg["Gba"]["BlendFrames"] = False
    # Mesen stops the script when one callback runs past ScriptTimeout s (default 1): under a parallel tour that
    # killed about 1 scene in 30 (Hachiemon), with no fault in the scene
    cfg.setdefault("Debug", {}).setdefault("ScriptWindow", {})["ScriptTimeout"] = 30
    with open(os.path.join(runtime, "settings.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    private_exe = os.path.join(runtime, os.path.basename(exe))
    mesen_portable(private_exe)
    return private_exe, saves


def desmume_ini(exe, out, battery):
    """DeSmuME has no Lua CLI flag: with [Scripting] AutoLoad=1 it runs <[PathSettings] Lua>/<rom name>.lua when the
    ROM loads. Point Lua and StateSlots (and Battery for --sav) at the run dir, keep emulating when unfocused, and
    run unthrottled (Lua speedmode alone stays at 60 fps). Returns the ini path and its old bytes."""
    if not os.path.exists(os.path.join(os.path.dirname(exe), "lua51.dll")):
        sys.exit("lua51.dll must sit beside the DeSmuME exe: LuaBinaries lua-5.1.5_Win64_dll17_lib.zip, "
                 "rename lua5.1.dll to lua51.dll (references/setup.md)")
    path = os.path.join(os.path.dirname(exe), "desmume.ini")
    old = open(path, "rb").read() if os.path.exists(path) else None
    c = configparser.RawConfigParser(strict=False)
    c.optionxform = str
    if old:
        c.read_string(old.decode("utf-16"))
    sets = [("Scripting", "AutoLoad", "1"), ("PathSettings", "Lua", out), ("PathSettings", "StateSlots", out),
            ("Main", "BackgroundPause", "0"), ("FrameLimit", "FrameLimit", "0")]
    for sec, key, val in sets + ([("PathSettings", "Battery", out)] if battery else []):
        if not c.has_section(sec):
            c.add_section(sec)
        c.set(sec, key, val)
    with open(path, "w", encoding="utf-16") as f:
        c.write(f, space_around_delimiters=False)
    return path, old


_JOB = None
_CAP_JOB = None
_CAP_JOB_LOCAL = None
_CAP_JOB_NAME = r"Local\translate-retro-game-emu-cpu-cap"


def cpu_cap_pct():
    """Parse env EMU_CPU_CAP: 1..99 caps combined headless emulator CPU to that percentage; empty/0/100 = uncapped."""
    raw = (os.environ.get("EMU_CPU_CAP") or "").strip()
    if not raw:
        return None
    try:
        pct = int(raw)
    except ValueError:
        sys.exit(f"EMU_CPU_CAP={raw!r}: want an integer 1..99 (or 0/100 for uncapped)")
    if pct in (0, 100):
        return None
    if not (1 <= pct <= 99):
        sys.exit(f"EMU_CPU_CAP={raw!r}: want 1..99 (or 0/100 for uncapped)")
    return pct


def _kernel32():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.OpenProcess.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
    k.SetInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD)
    k.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    k.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    k.QueryInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p)
    k.CloseHandle.argtypes = (w.HANDLE,)
    return k


def cpu_times(handle=None):
    """Windows: (CPU seconds of the process behind handle, busy and total CPU seconds of the machine); else None."""
    if os.name != "nt":
        return None
    import ctypes
    k, t = ctypes.WinDLL("kernel32"), [ctypes.c_ulonglong() for _ in range(7)]
    k.GetSystemTimes(*map(ctypes.byref, t[:3]))  # idle, kernel (idle included), user
    if handle is not None:
        k.GetProcessTimes(ctypes.c_void_p(int(handle)), *map(ctypes.byref, t[3:]))
    total = t[1].value + t[2].value
    return (t[5].value + t[6].value) / 1e7, (total - t[0].value) / 1e7, total / 1e7


def starved(before, after, seconds):
    """What to add to a timeout message: emulators run at idle priority, so on a busy machine a good run stands still."""
    if not before or not after:
        return ""
    busy = 100 * (after[1] - before[1]) / max(after[2] - before[2], 0.01)
    text = f"; the emulator got {after[0]:.0f} s of CPU in {seconds:.0f} s, the machine was {busy:.0f}% busy"
    if after[0] < seconds / 5 and busy >= 80:
        text += ": probably starved by other programs. Rerun when they are done before you change the ROM or route"
    return text


def cap_cpu(pid, pct=None):
    """Windows: when env EMU_CPU_CAP=1..99 (or pct) is set, assign pid to a shared job object with a hard CPU rate
    cap so parallel headless emulators cannot exceed that percentage of total host CPU. Call BEFORE kill_with_us so
    the per-run kill-on-close job nests inside the shared cap job. Falls back to an anonymous job if another parent
    job tree already owns the shared name. Elsewhere a no-op."""
    global _CAP_JOB, _CAP_JOB_LOCAL
    if pct is None:
        pct = cpu_cap_pct()
    if os.name != "nt" or not pct:
        return False
    import ctypes
    from ctypes import wintypes as w
    k = _kernel32()

    class CpuRate(ctypes.Structure):  # JOBOBJECT_CPU_RATE_CONTROL_INFORMATION
        _fields_ = [("ControlFlags", w.DWORD), ("CpuRate", w.DWORD)]

    info = CpuRate(0x1 | 0x4, pct * 100)  # JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | HARD_CAP (0.01% units)
    if _CAP_JOB is None:
        _CAP_JOB = k.CreateJobObjectW(None, _CAP_JOB_NAME)
    h = k.OpenProcess(0x0101, False, pid)  # PROCESS_TERMINATE | PROCESS_SET_QUOTA
    if not h:
        return False
    try:
        # 15 = JobObjectCpuRateControlInformation
        if _CAP_JOB and k.SetInformationJobObject(_CAP_JOB, 15, ctypes.byref(info), ctypes.sizeof(info)):
            if k.AssignProcessToJobObject(_CAP_JOB, h):
                return True
        if _CAP_JOB_LOCAL is None:
            _CAP_JOB_LOCAL = k.CreateJobObjectW(None, None)
        if _CAP_JOB_LOCAL and k.SetInformationJobObject(_CAP_JOB_LOCAL, 15, ctypes.byref(info), ctypes.sizeof(info)):
            return bool(k.AssignProcessToJobObject(_CAP_JOB_LOCAL, h))
        return False
    finally:
        k.CloseHandle(h)


def kill_with_us(pid):
    """Windows: put pid in a kill-on-close job, so the OS kills it and everything it starts whenever this process
    ends, however it ends (a killed or cancelled caller left a hung pcsx-redux.main holding the .bin for hours).
    Elsewhere a no-op; a failed assign (a parent job forbidding it) leaves only the timeout's kill_tree."""
    global _JOB
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes as w
    k = _kernel32()
    if _JOB is None:
        class Basic(ctypes.Structure):  # JOBOBJECT_BASIC_LIMIT_INFORMATION
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", ctypes.c_size_t),
                        ("d", ctypes.c_size_t), ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]

        class Extended(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("i", ctypes.c_size_t * 4)]
        info = Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        job = k.CreateJobObjectW(None, None)  # 9 below = JobObjectExtendedLimitInformation
        if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            return
        _JOB = job  # never closed: the handle dies with this process, which is what kills the job
    h = k.OpenProcess(0x0101, False, pid)  # PROCESS_TERMINATE | PROCESS_SET_QUOTA
    if h:
        k.AssignProcessToJobObject(_JOB, h)
        k.CloseHandle(h)


def job_cpu():
    """CPU seconds used by everything ever put in kill_with_us's job (a launcher's children too), or None when that
    can't tell a hang: not Windows, or nothing of ours runs in the job."""
    if _JOB is None:
        return None
    import ctypes
    info = (ctypes.c_uint32 * 12)()  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION: 4 int64 times, 4 counts
    if not _kernel32().QueryInformationJobObject(_JOB, 1, info, ctypes.sizeof(info), None) or not info[10]:
        return None  # [10] = ActiveProcesses
    user, kernel = ctypes.cast(info, ctypes.POINTER(ctypes.c_int64))[:2]
    return (user + kernel) / 1e7


HEADLESS = "mesen-headless" + (".exe" if os.name == "nt" else "")
PCSX_QA = b"agent-qa: no audio device"  # -headless help text: only the QA fork of PCSX-Redux has it
DS_HEADLESS = "desmume-headless.exe"  # QA fork of DeSmuME (Windows)
PS2_HEADLESS = "pcsx2-headless" + (".exe" if os.name == "nt" else "")  # QA fork of PCSX2

# Windows: emulators run uncapped, so idle priority lets interactive apps preempt them immediately
LOW_PRIORITY = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)


SLOT_WAIT, SLOT_TAKEN = "waiting for a free emulator slot", "got an emulator slot"  # pool.run_cmd reads these


def emu_slot():
    """Block until one of EMU_SLOTS machine-wide emulator slots (default half the cores) is free; returns the open
    lock file: close it to free the slot. The OS frees it when the holder dies. Parallel playtesters, tours and
    scene runs together filled RAM and CPU."""
    n = int(os.environ.get("EMU_SLOTS") or max(1, (os.cpu_count() or 2) // 2))
    d = os.path.join(tempfile.gettempdir(), "emu-slots")
    os.makedirs(d, exist_ok=True)
    said = False
    while True:
        for i in range(n):
            f = open(os.path.join(d, f"slot{i}"), "a+b")
            f.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if said:
                    print(SLOT_TAKEN, flush=True)
                return f
            except OSError:
                f.close()
        if not said:
            print(f"{SLOT_WAIT} ({n} in use; env EMU_SLOTS raises the limit)", flush=True)
            said = True
        time.sleep(1)


def kill_tree(p):
    """A timeout kills only the child: also kill anything it started (PCSX-Redux's launcher leaves pcsx-redux.main)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    p.kill()


class Hung(TimeoutError):
    """The emulator was given up on: it crashes in a loop or has frozen."""


FROZEN = 180  # s without any progress. Idle priority on a full PC still gets a slice every few seconds
LOG = "emulator.log"
LOG_HEAD, LOG_TAIL = 16 << 20, 1 << 20
ERROR = re.compile(rb"SIGSEGV|exception|\berror\b|fatal|\babort|crash", re.I)


class CappedLog(threading.Thread):
    """Copies an emulator's output to path: the first LOG_HEAD bytes as they come (the first error is the useful one),
    of the rest only the last LOG_TAIL, written by close(). A crash loop filled 2 GB per run (kanoyan, PSP)."""
    def __init__(self, path):  # opened before the emulator starts: a failure here leaves nothing running
        super().__init__(daemon=True)
        self.path, self.file = path, open(path, "wb", buffering=0)

    def copy(self, stream):
        self.stream = stream
        self.start()

    def run(self):
        left, cut, tail = LOG_HEAD, 0, bytearray()
        with self.file as f, self.stream as s:
            while chunk := s.read1(1 << 16):  # always drained, or a full pipe would hang the emulator
                try:
                    f.write(chunk[:left])
                except OSError:  # disk full
                    pass
                tail += chunk[left:]
                left -= min(left, len(chunk))
                if len(tail) > 2 * LOG_TAIL:
                    cut += len(tail) - LOG_TAIL
                    del tail[:-LOG_TAIL]
            f.write((b"\n[... %d bytes cut ...]\n" % cut if cut else b"") + tail)

    def close(self):
        self.join(10)


def why_stopped(what, log, advice):
    """The two lines a stopped run ends with (scene_states.py shows the last two): what happened; error, log, advice."""
    with open(log, "rb") as f:
        first = next((ln.strip()[:300].decode("utf-8", "replace") for ln in f if ERROR.search(ln)), None)
    return f"STOPPED: {what}\n{f'first error: {first}; ' if first else ''}log: {os.path.abspath(log)}. {advice}"


CRASHED = "The same steps on this build will crash again: change the build, the start state or the route before a rerun"
FROZE = "One rerun tells a one-off hang from a real one; if it stops here again, change the build, the start state or the route"


def wait(p, timeout, out, stall=None):
    """p's exit code. Raises TimeoutExpired after timeout s, or with stall once no file in out but the emulator's own
    log has changed for stall s (tokyo-majin: a DeSmuME hung at an early frame under parallel load and --timeout, scaled
    to the frames, waited 2.7 h); Hung once the emulator has used no CPU for FROZEN s."""
    end, idle, used = time.time() + timeout, 0, job_cpu()
    while True:
        tick = max(1, min(10, stall or 10, end - time.time()))
        try:
            return p.wait(tick)
        except subprocess.TimeoutExpired:
            now, cpu = time.time(), job_cpu()
            if None in (cpu, used) or cpu - used > 0.1:
                idle, used = 0, cpu
            else:
                idle += tick  # ticks, not the clock: a PC that slept is no hang
            if idle >= FROZEN:
                raise Hung(f"the emulator froze: no CPU used for {idle:.0f} s")
            if stall and now - max((e.stat().st_mtime for e in os.scandir(out) if e.name != LOG), default=0) > stall:
                print(f"stalled: nothing in {out} changed for {stall} s", file=sys.stderr, flush=True)
                raise
            if now >= end:
                raise


_LUT15 = []  # PS1 15-bit pixel -> RGB bytes, built on first use


def to_png(path):
    """DeSmuME .gd (big-endian header, ARGB), Mesen .mraw (<w, h, ARGB uint32 LE) and the PCSX driver's .psx
    (w, h, bpp + 15/24-bit pixels) -> .png."""
    d = open(path, "rb").read()
    if path.endswith(".mraw"):
        w, h = struct.unpack("<HH", d[:4])
        rows = []
        for y in range(h):
            src, rgb = d[4 + y * w * 4:4 + (y + 1) * w * 4], bytearray(w * 3)
            rgb[0::3], rgb[1::3], rgb[2::3] = src[2::4], src[1::4], src[0::4]
            rows.append(bytes(rgb))
    elif path.endswith(".gd"):
        w, h = struct.unpack(">HH", d[2:6])
        rows = []
        for y in range(h):
            src, rgb = d[11 + y * w * 4:11 + (y + 1) * w * 4], bytearray(w * 3)
            rgb[0::3], rgb[1::3], rgb[2::3] = src[1::4], src[2::4], src[3::4]
            rows.append(bytes(rgb))
    else:
        w, h, bpp = struct.unpack("<HHB", d[:5])
        px = d[5:]
        if not w or not h:  # display off (PCSX returns 0x0): store one black pixel so --smoke reads it as blank
            w, h, rows = 1, 1, [b"\0\0\0"]
        elif bpp:
            rows = [px[y * w * 3:(y + 1) * w * 3] for y in range(h)]
        else:  # 15-bit: one pass through a 64K table (bit 15, the mask bit, maps like 0); 3x faster per shot
            if not _LUT15:
                _LUT15.extend(bytes(((v & 31) * 255 // 31, (v >> 5 & 31) * 255 // 31, (v >> 10 & 31) * 255 // 31))
                              for v in range(65536))
            # shortcut: cast("H") reads host byte order, fine on x86/ARM; byte-swap first on a big-endian host
            flat = b"".join(map(_LUT15.__getitem__, memoryview(px[:w * h * 2]).cast("H")))
            rows = [flat[y * w * 3:(y + 1) * w * 3] for y in range(h)]
    sheetmod.write_png(os.path.splitext(path)[0] + ".png", w, h, rows)
    os.remove(path)


def is_psp(path):
    """A PSP UMD image: ISO9660 whose root directory names PSP_GAME (CSO is compressed: go by the extension)."""
    if path.lower().endswith(".cso"):
        return True
    with open(path, "rb") as f:
        f.seek(16 * 2048)
        return b"PSP_GAME" in f.read(64 * 2048)


def _cue_bin(path):
    """First FILE target in a .cue sheet, resolved relative to the .cue directory."""
    for line in open(path, encoding="utf-8", errors="replace"):
        s = line.strip()
        if s.upper().startswith("FILE "):
            rest = s[5:].strip()
            target = rest[1:rest.find('"', 1)] if rest.startswith('"') else rest.split()[0]
            return target if os.path.isabs(target) else os.path.join(os.path.dirname(os.path.abspath(path)), target)
    return path


def ps2_bios(path=None):
    path = (path or os.environ.get("PS2_BIOS")
            or next(iter(sorted(glob.glob(os.path.join("tools", "bios", "ps2-*.bin")))), None)
            or next(iter(sorted(glob.glob(os.path.join("tools", "bios", "scph*000*.bin")))), None))
    if not path:
        sys.exit("PS2 BIOS not found: run scripts/fetch_emu.py ps2-bios, or pass --bios / env PS2_BIOS")
    return os.path.abspath(path)


def is_ps2(path):
    """A PS2 CD (.cue/.bin Mode2/2352) or DVD (.iso 2048): ISO9660 SYSTEM.CNF contains BOOT2 =."""
    low = path.lower()
    if not low.endswith((".cue", ".bin", ".iso")):
        return False
    try:
        if low.endswith(".cue"):
            path = _cue_bin(path)
        with open(path, "rb") as f:
            # Detect 2048-byte vs 2352-byte Mode2/Form1 sectors via PVD at LBA 16
            f.seek(16 * 2048)
            pvd = f.read(2048)
            if pvd[1:6] == b"CD001":
                sec_sz, hdr_off = 2048, 0
            else:
                f.seek(16 * 2352 + 24)
                pvd = f.read(2048)
                if pvd[1:6] != b"CD001":
                    return False
                sec_sz, hdr_off = 2352, 24
            root_lba = struct.unpack_from("<I", pvd, 158)[0]
            root_sz = struct.unpack_from("<I", pvd, 166)[0]
            data = bytearray()
            for i in range((root_sz + 2047) // 2048):
                f.seek((root_lba + i) * sec_sz + hdr_off)
                data.extend(f.read(2048))
            pos = 0
            while pos < min(len(data), root_sz):
                rlen = data[pos]
                if rlen == 0:
                    pos = ((pos // 2048) + 1) * 2048
                    continue
                nlen = data[pos + 32]
                name = bytes(data[pos + 33:pos + 33 + nlen]).decode("latin1").split(";")[0].upper()
                if name == "SYSTEM.CNF":
                    elba = struct.unpack_from("<I", data, pos + 2)[0]
                    esz = struct.unpack_from("<I", data, pos + 10)[0]
                    f.seek(elba * sec_sz + hdr_off)
                    cnf = f.read(min(esz, 2048))
                    return b"BOOT2" in cnf.upper()
                pos += rlen
    except OSError:
        return False
    return False


def clear_shots(out):
    """A rerun into the same --out kept the old run's later shots, and --sheet showed them (gloria-union-en, PSP)."""
    for old in glob.glob(os.path.join(out, "f[0-9]*.*")) + glob.glob(os.path.join(out, "sheet*.png")) + \
            [os.path.join(out, n) for n in ("final.png", "lua_error.txt")]:
        if os.path.exists(old):
            os.remove(old)


def run_psp(a):
    import psp
    clear_shots(a.out)
    argv = [a.rom, "--out", a.out, "--timeout", str(a.timeout)]
    for flag, val in (("--route", a.route), ("--route-str", a.route_str), ("--frames", a.frames), ("--shots", a.shots),
                      ("--shot-every", a.shot_every or None), ("--state", a.state_in), ("--save-state", a.state_out),
                      ("--emu", a.emu), ("--memstick", a.memstick), ("--sav", a.sav)):
        if val:
            argv += [flag, str(val)]
    argv += [f"--emu-arg={x}" for x in a.emu_arg]
    if a.smoke:
        argv.append("--smoke")
    try:
        psp.main(argv)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 2
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)  # a mistyped key ended in a silent exit 2
    else:
        code = 0
    if a.sheet and code in (0, 3) and glob.glob(os.path.join(a.out, "f[0-9]*.png")):
        sheetmod.make(a.out)
    return code


def run(a):
    if a.state_in and os.path.exists(a.state_in):
        built = max(os.path.getmtime(f) for f in glob.glob(glob.escape(os.path.splitext(a.rom)[0]) + ".*") + [a.rom])
        if os.path.getmtime(a.state_in) < built:  # stale states looked like translation bugs (garbled, frozen boxes)
            print(f"warning: {a.state_in} is older than the ROM; it carries the old build's code and text pointers",
                  file=sys.stderr)
    ext = os.path.splitext(a.rom)[1].lower()
    if ext in (".iso", ".cso") and is_psp(a.rom):
        return run_psp(a)
    system = "ps2" if ext in (".cue", ".bin", ".iso") and is_ps2(a.rom) else SYSTEMS.get(ext)
    if not system:
        sys.exit(f"unsupported ROM type {ext}")
    if not (a.route or a.route_str or a.frames):
        sys.exit("give --route, --route-str or --frames")
    # absolute: DeSmuME and PCSX-Redux start in their own folder, where a relative --emu no longer resolves
    exe = os.path.abspath(a.emu) if a.emu else find_emu(system)
    mesen = os.path.basename(exe).lower().startswith("mesen")
    side = HEADLESS if mesen else DS_HEADLESS if system == "nds" else None
    if side and not a.emu and os.path.isfile(os.path.join(os.path.dirname(exe), side)):
        exe = os.path.join(os.path.dirname(exe), side)
    headless = os.path.basename(exe).lower() in (HEADLESS, DS_HEADLESS, PS2_HEADLESS)
    nulls = system == "nds" and os.environ.get("NULLREAD")
    if nulls:  # hooks that must fire need the interpreter, ~4x slower
        a.debugger, a.timeout = True, a.timeout * 4
        a.script = (a.script or []) + [os.path.join(HERE, "lua", "probes", "nullread.lua")]
    native = headless and not (a.script or a.var)  # --script/--var run the Lua driver library instead
    tmp = os.path.normcase(os.path.realpath(tempfile.gettempdir())) + os.sep
    if system == "nds" and not headless and os.path.normcase(os.path.realpath(exe)).startswith(tmp):
        sys.exit(f"{exe}: DeSmuME under the system temp dir switches to a per-user settings path and crashes at "
                 "start; keep the game repo (or --emu) outside it")
    if mesen and system == "gba" and not os.path.exists(os.path.join(os.path.dirname(exe), "Firmware", "gba_bios.bin")):
        sys.exit("Mesen has no built-in GBA BIOS (games boot black): run scripts/fetch_emu.py gba-bios "
                 f"(or put a dump at {os.path.join(os.path.dirname(exe), 'Firmware', 'gba_bios.bin')})")
    # the QA fork of DeSmuME (references/setup.md) adds --headless/--ini/--lua, path savestates, PNG shots, JIT exec hooks
    dsfork = system == "nds" and (headless or b"--headless" in open(exe, "rb").read())
    if a.state_every and system == "nds" and not dsfork:
        sys.exit("--state-every: stock DeSmuME saves numbered slots only; use the QA fork or --state-out per route")
    out = os.path.abspath(a.out)
    rom = os.path.abspath(a.rom)
    stem = os.path.splitext(os.path.basename(rom))[0]
    os.makedirs(out, exist_ok=True)
    if a.state_out:
        os.makedirs(os.path.dirname(os.path.abspath(a.state_out)), exist_ok=True)
    clear_shots(out)
    route = a.route and os.path.abspath(a.route)
    if a.route_str:
        route = os.path.join(out, "route.txt")
        with open(route, "w") as f:
            f.write("\n".join(s.strip() for s in a.route_str.split(";")) + "\n")
    shots = [int(x) for x in a.shots.split(",")] if a.shots else None
    end = a.frames or (route and sum(n for n, _ in read_route(route)))
    if shots and end and max(shots) > end:
        print(f"warning: --shots past the end of the run (frame {end}): {[s for s in shots if s > end]}",
              file=sys.stderr)
    err = os.path.join(out, "lua_error.txt")
    # ROOT: the emulator's cwd is its own folder, so scripts dofile(ROOT .. "tools/debug/x.lua") from the repo
    g = {"OUT": out + "/", "ROOT": os.getcwd().replace("\\", "/") + "/", "ERRFILE": err, "FRAMES": a.frames, "SHOT_EVERY": a.shot_every, "SHOTS": shots,
         "MASH": a.mash, "MASH_KEY": a.mash_key or MASH_KEY.get(system, "a"), "STATE_EVERY": a.state_every,
         "SYSTEM": system, "DEBUGGER": a.debugger, "MASH_HOLD": getattr(a, "mash_hold", 6)}
    if mesen:  # Mesen starts in OUT/_mesen; mesen_lib resolves relative paths ("../debug/x") from the real Mesen folder
        g["MESEN_HOME"] = os.path.dirname(os.path.abspath(exe)).replace("\\", "/") + "/"
    if system in ("psx", "ps2"):  # pass the route inline
        g["ROUTE_STEPS"] = route and read_route(route)
    else:
        g["ROUTE"] = route
    if mesen and a.state_in and not headless:  # mesen-headless loads it itself, between frames (--state-in)
        g["STATE_IN"] = mesen_state(exe, os.path.abspath(a.state_in), out)
    if system in ("psx", "ps2") or dsfork:
        g["STATE_IN"] = a.state_in and os.path.abspath(a.state_in)
    if system == "nds":
        # desmume-headless --lua: auto-skip unshot frames unless a script may shoot, save or stop dynamically
        src = "\n".join(re.sub(r"--[^\n]*", "", open(s, encoding="utf-8").read()) for s in (a.script or []))
        g["AUTO_SKIP"] = not re.search(
            r"\b(L\.(shot|stop|save_state)|gui\.(savepng|gdscreenshot|getpixel)|savestate\.save|dofile)\b", src)
    if system == "nds" and not dsfork:  # stock DeSmuME saves/loads numbered slots only: <out>/<rom name>.ds<N>
        if a.state_in:
            shutil.copy(a.state_in, os.path.join(out, f"{stem}.ds{DS_SLOT_IN}"))
            g["STATE_IN_SLOT"] = DS_SLOT_IN
        if a.state_out:
            g["STATE_OUT_SLOT"] = DS_SLOT_OUT
    else:
        g["STATE_OUT"] = a.state_out and os.path.abspath(a.state_out)
    head = "\n".join(f"{k} = {lua_value(v)}" for k, v in g.items() if v is not None)
    reserved = set(g) | {"L", "VSYNC", "PAUSED", "ROUTE", "ROUTE_STEPS", "STATE_IN", "STATE_OUT", "STATE_IN_SLOT",
                         "STATE_OUT_SLOT"}

    def guarded(src, chunk, assign=""):  # compiled at run time inside L.safe: a syntax or top-level error exits 2, not a timeout
        eq = "="
        while f"]{eq}]" in src:
            eq += "="
        return (f"L.safe(function() local f, e = (loadstring or load)([{eq}[\n{src}]{eq}], {lua_value(chunk)}); "
                f"if not f then error(e, 0) end; {assign}f() end)()")
    driver = open(os.path.join(HERE, "lua", LIB["snes" if mesen else system]), encoding="utf-8").read()
    for names in re.findall(r"^local (?:function )?([\w, ]+)", driver, re.M):
        reserved.update(re.split(r"[, ]+", names.strip()))  # --var KEYS set the driver's own key table, not the script's KEYS
    parts = [head, driver]
    for kv in a.var or []:
        name, sep, value = kv.partition("=")
        name = name.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
            sys.exit(f"--var {name!r}: use NAME=LUA")
        if name in reserved:  # guardian passed its own route as --var ROUTE=...
            sys.exit(f"--var {name!r} is a driver global: rename your script's variable (e.g. W{name}); "
                     "the driver's route comes from --route/--route-str")
        # guarded: an unquoted string (--var X=0x10=237) in the raw head was a syntax error that idled to --timeout
        parts.append(guarded("return " + value, f"=--var {name}", f"{name} = "))
    for s in a.script or []:
        parts.append(guarded(open(s, encoding="utf-8").read(), "@" + os.path.basename(s)))
    lua = os.path.join(out, f"{stem}.lua" if system == "nds" and not dsfork else "_run.lua")
    with open(lua, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")

    restore = []  # (path, old bytes or None): files outside --out that this run changes
    cwd = None
    sav = None
    if (mesen or headless) and system != "ps2":  # a fresh battery folder per run: a save left by an earlier run changed the game's boot
        exe, saves = (exe, tempfile.mkdtemp(prefix="saves-", dir=out)) if headless else mesen_run(exe, out)
        sav = os.path.join(saves, stem + {"gba": ".sav", "nds": ".dsv"}.get(system, ".srm"))
    if a.sav:  # fresh copy per run: the game writes to the copy, never to the user's file
        if system == "ps2":
            sav = os.path.abspath(a.sav)  # pcsx2-headless copies --memcard into OUT/memcard1.ps2
        else:
            dest = {"gba": os.path.join(out, stem + ".sav"), "nds": os.path.join(out, stem + ".dsv"),
                    "psx": os.path.join(out, "memcard1.mcd")}.get(system)
            if mesen or headless:
                dest = sav
            shutil.copy(a.sav, dest)
            sav = dest
    portable = os.path.join(os.path.dirname(exe), "memcard1.mcd")
    if system == "psx" and not sav and os.path.isfile(portable):  # guardian: parallel runs raced on the shared card
        sav = os.path.join(out, "memcard1.mcd")
        shutil.copy(portable, sav)
    if system == "ps2":
        bios = ps2_bios(a.bios)
        opts = {"route": route, "frames": a.frames, "shot-every": a.shot_every, "shots": a.shots,
                "state-in": a.state_in and os.path.abspath(a.state_in), "state-out": g.get("STATE_OUT"),
                "state-every": a.state_every, "mash": a.mash, "mash-hold": g["MASH_HOLD"],
                "mash-key": g["MASH_KEY"]} if native else {"lua": lua}
        if sav:
            opts["memcard"] = sav
        cmd = [exe, rom, "--out", out, "--bios", bios, "--timeout", str(a.timeout)]
        cmd += [x for k, v in opts.items() if v for x in (f"--{k}", str(v))]
        if os.environ.get("EMU_PS2_RENDERER") and not any(x.startswith("--renderer") for x in (a.emu_arg or [])):
            cmd += ["--renderer", os.environ["EMU_PS2_RENDERER"]]
        cmd += list(a.emu_arg or [])
        cwd = os.path.dirname(exe)
    elif headless:  # native: the same run as the Lua driver library's, in the host
        opts = {"route": route, "frames": a.frames, "shot-every": a.shot_every, "shots": a.shots,
                "state-out": g.get("STATE_OUT"), "state-every": a.state_every, "mash": a.mash, "mash-hold": g["MASH_HOLD"],
                "mash-key": g["MASH_KEY"]} if native else {"lua": lua}
        if mesen or native:  # desmume_lib.lua loads STATE_IN itself
            opts["state-in"] = a.state_in and os.path.abspath(a.state_in)
        cmd = [exe, rom, "--out", out, "--saves", saves, "--timeout", str(a.timeout)]
        cmd += [x for k, v in opts.items() if v for x in (f"--{k}", str(v))]
        cmd += ["--interp"] if system == "nds" and a.debugger else []  # DeSmuME exec hooks miss calls under the JIT
        cwd = os.path.dirname(exe)
    elif mesen:
        cmd = [exe, "--testRunner", f"--timeout={a.timeout}", rom, lua]
    elif dsfork:  # own ini per run: nothing shared to restore, parallel runs are fine
        ini = os.path.join(out, "desmume.ini")
        with open(ini, "w") as f:
            f.write(f"[PathSettings]\nBattery={out}\n" if sav else "")
        jit = [] if a.debugger else ["--jit-enable"]
        cmd = [exe, "--ini", ini, "--headless", "--disable-limiter", "--disable-sound", *jit, "--lua", lua, rom]
        cwd = os.path.dirname(exe)
    elif system == "nds":
        restore.append(desmume_ini(exe, out, bool(sav)))
        jit = [] if a.debugger else ["--jit-enable"]  # ~1.5x; stock exec hooks (L.on_exec) need the interpreter
        cmd, cwd = [exe, "--disable-sound", *jit, rom], os.path.dirname(exe)
    else:
        bios = a.bios or os.environ.get("PSX_BIOS") or next(iter(glob.glob(os.path.join("tools", "bios", "scph*.bin"))), None)
        # Windows: pcsx-redux.exe is a ShellExecute launcher that drops our pipes, so -no-ui opens a console window;
        # the real binary beside it inherits them and runs with no window at all
        main = os.path.splitext(exe)[0] + ".main"
        run = main if os.name == "nt" and os.path.isfile(main) else exe
        # the QA fork (references/setup.md): -headless (no audio device or speed limit, ~2x faster, a third of the
        # RAM) and breakpoints under the dynarec; stock hooks need the interpreter (~5-8x slower)
        qa = os.path.isfile(run) and PCSX_QA in open(run, "rb").read()
        cmd = [run, "-portable", "-noupdate", "-no-ui", *(["-headless"] if qa else []), "-run", "-fastboot", "-loadiso",
               rom, "-dofile", lua]
        cmd += ["-debugger" if a.debugger else "-no-debugger", "-interpreter" if a.debugger and not qa else "-dynarec"]
        if bios:
            cmd += ["-bios", os.path.abspath(bios)]
        if sav:
            cmd += ["-memcard1", sav]
        cwd = os.path.dirname(exe)  # -portable keeps settings and (without --sav) memory cards beside the exe
    cap = cpu_cap_pct()
    slot = emu_slot()  # before t0: time queued for a slot is not the emulator's --timeout
    t0 = time.time()
    logfile = os.path.join(out, LOG)
    extra, hungry, hung = {"creationflags": LOW_PRIORITY}, "", None
    if os.name == "nt" and not a.show:  # open the emulator window minimized without stealing focus (no popups)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7  # SW_SHOWMINNOACTIVE
        extra["startupinfo"] = si
    try:
        for _ in range(3):
            log = CappedLog(logfile)
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=cwd, **extra)
            log.copy(p.stdout)
            cap_cpu(p.pid, cap)
            kill_with_us(p.pid)
            began, cpu = time.time(), cpu_times()
            print(f"emulator pid {p.pid} (to stop only this run: taskkill /T /F /PID {p.pid})", flush=True)
            try:
                rc = wait(p, a.timeout + 30, out, getattr(a, "stall", None))
            except (subprocess.TimeoutExpired, Hung) as e:  # kill the whole tree and reap it, so the next run can start
                kill_tree(p)
                p.wait()
                rc, hung = 124, e if isinstance(e, Hung) else None
            log.close()
            if rc:
                hungry = starved(cpu, cpu and cpu_times(p._handle), time.time() - began)
            if rc != DLL_INIT_FAILED:
                break
            print("emulator failed to start (0xC0000142: too many processes on this desktop): retrying in 10 s",
                  file=sys.stderr, flush=True)
            time.sleep(10)
    finally:
        slot.close()
        if (mesen or headless) and system != "ps2":
            mesen_cleanup(exe, sav, out, runtime=not headless)
        if restore:
            time.sleep(0.5)
        for path, old in restore:
            if path == sav and os.path.exists(path):  # keep what the game wrote before putting the old file back
                shutil.copy(path, os.path.join(out, os.path.basename(path)))
            if old is None:
                os.remove(path)
            else:
                open(path, "wb").write(old)
    if rc not in (0, 2) and time.time() - t0 >= a.timeout:  # Mesen's own --timeout exits 127 or -1
        rc = 124
    if os.path.exists(err):
        print("Lua error:", open(err, encoding="utf-8").read().strip())
        rc = 2
    elif rc not in (0, 124):
        with open(logfile, encoding="utf-8", errors="replace") as f:
            print("\n".join(f.read().strip().splitlines()[-10:]))
    for raw in [f for ext in ("gd", "psx", "mraw") for f in glob.glob(os.path.join(out, f"*.{ext}"))]:
        to_png(raw)
    if system == "nds" and not dsfork and a.state_out:
        slot = os.path.join(out, f"{stem}.ds{DS_SLOT_OUT}")
        if os.path.exists(slot):
            shutil.move(slot, os.path.abspath(a.state_out))
    shots = sorted(glob.glob(os.path.join(out, "f[0-9]*.png")))
    final = os.path.join(out, "final.png")
    # rom: a tour script defaulting to the original ROM ran two "English" tours on Japanese, reported all ok (tybo)
    print(f"exit {rc}  shots {len(shots)}  final {'yes' if os.path.exists(final) else 'NO'}  rom {os.path.basename(rom)}"
          f"  dir {out}")
    if nulls:  # copied out now: tours move and delete their run folders
        lines, log = [], os.path.join(out, "log.txt")
        if os.path.exists(log):
            with open(log, encoding="utf-8", errors="replace") as f:
                lines = [ln for ln in f if ln.startswith(("NULLREAD", "NULLWRITE"))]
        with open(os.path.join(nulls, f"{time.time_ns()}_{p.pid}.txt"), "w", encoding="utf-8") as f:
            f.writelines([f"{rc}\t{out}\n", *lines])
    if hung:
        print(why_stopped(hung, logfile, FROZE))
    elif rc == 124:
        print(why_stopped(f"timeout after {a.timeout} s{hungry}", logfile,
                          "Raise --timeout, shorten the route, or check the route reaches its end"))
    if rc == 0 and a.smoke:
        if not os.path.exists(final) or sheetmod.is_blank(sheetmod.read_png(final)):
            print("SMOKE FAIL: final frame is one flat colour (black screen / hang)")
            rc = 3
        else:
            print("smoke ok: final frame has content")
    if a.sheet and shots:
        sheetmod.make(out)
    return rc


def winpath(p):
    """Git Bash /c/x -> C:/x: Windows Python would read /c/x as C:\\c\\x."""
    return re.sub(r"^/([a-zA-Z])(/|$)", lambda m: m.group(1).upper() + ":/", p) if p and os.name == "nt" else p


def default_timeout(a):
    """A fixed 300 s killed a ~30,000-frame run (exit 124): scale with the run's length."""
    n = a.frames or 0
    if not n and a.route_str:
        n = sum(int(s.split()[0]) for s in a.route_str.split(";") if s.strip())
    elif not n and a.route:
        n = sum(k for k, _ in read_route(a.route))
    return max(300, n // 50 + 60)


def case_clash(out):
    """Windows folders ignore case: an existing work/qa/Menu is the --out work/qa/menu, and this run overwrites it."""
    parent, name = os.path.split(os.path.abspath(out))
    if os.name == "nt" and os.path.isdir(parent):
        return next((n for n in os.listdir(parent) if n.lower() == name.lower() and n != name), None)


CONFIRM = {"nds": ("a", "start", "t128,96"), "snes": ("start", "a"), "gba": ("start", "a")}  # else PlayStation


def selfcheck(a):
    """setup.md's done-when in one call: boots (smoke), Start changes the screen, a Lua probe's log line lands.
    Start at frame 900 lands on a logo or a movie in half the games, so a failure is tried once more with every
    confirm key in turn up to frame 4,000; --frames or --mash-key asks for one exact press instead."""
    out = os.path.abspath(a.out)
    ext = os.path.splitext(a.rom)[1].lower()
    lua = not (ext in (".iso", ".cso") and is_psp(a.rom))  # PPSSPP has no Lua
    os.makedirs(out, exist_ok=True)
    probe = os.path.join(out, "selfcheck_probe.lua")
    with open(probe, "w") as f:
        f.write('L.log("SELFCHECK lua ok")\n')

    def attempt(presses, frames, what, smoke):
        rc = {}
        for name, r in (("idle", f"{frames} -"), ("start", presses)):
            b = argparse.Namespace(**vars(a))
            # only the Start run must show content: the idle run may sit on a black fade or attract-mode gap at that frame
            b.out, b.route, b.route_str, b.frames, b.smoke, b.sheet = os.path.join(out, name), None, r, None, name == "start" and smoke, False
            b.shots, b.shot_every, b.state_every, b.state_in, b.state_out, b.mash = None, 0, 0, None, None, 0
            b.script = (a.script or []) + ([probe] if lua else [])
            rc[name] = run(b)
        fails = [f"{n} run: exit {c}" for n, c in rc.items() if c]
        if not fails:
            if sheetmod.diff(*(sheetmod.read_png(os.path.join(out, n, "final.png")) for n in ("idle", "start"))) == 0:
                fails.append(f"{what} changed nothing: input doesn't reach the game, or press later "
                             "(--frames) or another key (--mash-key circle; a touch-only NDS game: t128,96)")
            log = os.path.join(out, "start", "log.txt")
            if lua and "SELFCHECK lua ok" not in (open(log, encoding="utf-8").read() if os.path.exists(log) else ""):
                fails.append("the probe's L.log line is missing from start/log.txt: --script Lua doesn't run")
        return fails
    wait, key = a.frames or 900, a.mash_key or "start"  # guardian's card prompt took only circle
    fails = attempt(f"{wait} -;6 {key};240 -", wait + 246, f"{key} at frame {wait}", True)
    if fails and not a.frames and not a.mash_key and not any("L.log" in f for f in fails):
        keys = CONFIRM.get(SYSTEMS.get(ext), ("start", "circle", "cross"))
        steps = [f"6 {k};120 -" for k in keys] * (3150 // (126 * len(keys)))
        print("selfcheck: " + "; ".join(fails) + f". Trying {', '.join(keys)} in turn up to frame {900 + 126 * len(steps)}")
        fails = attempt(";".join(["900 -", *steps]), 900 + 126 * len(steps), f"{', '.join(keys)} from frame 900 on", False)
    print("SELFCHECK " + ("FAIL\n  " + "\n  ".join(fails) if fails else "ok: boots, input, " + ("Lua" if lua else "no Lua (PSP)")))
    return 1 if fails else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("--out", required=True)
    ap.add_argument("--route")
    ap.add_argument("--route-str")
    ap.add_argument("--frames", type=int)
    ap.add_argument("--shot-every", type=int, default=0)
    ap.add_argument("--shots")
    ap.add_argument("--state-in")
    ap.add_argument("--state-out")
    ap.add_argument("--state-every", type=int, default=0, help="save DIR/s<frame>.<ext> every N frames (not NDS)")
    ap.add_argument("--sav", "--memcard", help="battery save, PS1 memory card or PSP save folder; a fresh copy is used each run")
    ap.add_argument("--mash", type=int, default=0, help="press --mash-key every N frames once the route ends")
    ap.add_argument("--mash-hold", type=int, default=6, help="frames to hold each mash press (default 6)")
    ap.add_argument("--mash-key", help="default a (cross on PS1)")
    ap.add_argument("--script", action="append", help="Lua appended after the driver (repeatable)")
    ap.add_argument("--var", action="append", help="NAME=LUA global set before the scripts (repeatable)")
    ap.add_argument("--emu")
    ap.add_argument("--bios", help="PS1 BIOS image (else env PSX_BIOS, else tools/bios/scph*.bin, else PCSX-Redux's OpenBIOS)")
    ap.add_argument("--debugger", action="store_true",
                    help="PS1/NDS: interpreter, no JIT. Needed for PS1 hooks and stock-DeSmuME L.on_exec (not the QA fork)")
    ap.add_argument("--timeout", type=int, help="wall-clock seconds (default max(300, frames/50 + 60))")
    ap.add_argument("--stall", type=int, help="exit 124 once no file in --out changed for SEC s: a hung emulator "
                    "on a long run (tours: with --shot-every)")
    ap.add_argument("--sheet", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--selfcheck", action="store_true", help="emulator, input and Lua check (see above); exit 1 on failure")
    ap.add_argument("--show", action="store_true", help="Windows: leave the emulator window visible (else it starts minimized; PS1 has no window either way)")
    ap.add_argument("--memstick", help="PSP: keep the memstick in DIR across runs (default: a fresh one per run)")
    ap.add_argument("--emu-arg", action="append", default=[],
                    help="PSP: PPSSPPHeadless flag, written --emu-arg=--appendconfig=F (a value starting '-' needs the '=')")
    a = ap.parse_args(argv)
    for k in ("rom", "out", "route", "state_in", "state_out", "sav", "emu", "bios", "memstick"):
        setattr(a, k, winpath(getattr(a, k)))
    a.script = [winpath(s) for s in a.script or []] or None
    if a.timeout is None:
        a.timeout = default_timeout(a)
    if (other := case_clash(a.out)):
        print(f"warning: --out {a.out} is the existing folder {other} (Windows ignores case): this run overwrites it",
              file=sys.stderr)
    return selfcheck(a) if a.selfcheck else run(a)


if __name__ == "__main__":
    sys.exit(main())
