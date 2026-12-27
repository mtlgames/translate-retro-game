"""Human QA: a person plays a build in the emulator window and presses a key on each problem; an agent fixes them.

    python -X utf8 humanqa.py play ROM [--strings build/strings.tsv] [--ranges C3AA38-C3BE32] [--mask 0x7FFFFF]
                                       [--hook F.lua].. [--var NAME=LUA].. [--text-convert FILE.py:FUNC|CMD]
                                       [--script-dir script]
                                       [--inbox work/qa/human] [--sav SAVE] [--state STATE | --report N]
                                       [--hotkey PageDown] [--no-prompt] [--emu EXE]
    python -X utf8 humanqa.py watch [--all]            one line per new report, for the agent (run under Monitor)
    python -X utf8 humanqa.py fix-when [live|after]    after: watch holds reports while the user plays, lists them
                                                      ("SESSION ENDED: N") when the session ends (the tab sets it too)
    python -X utf8 humanqa.py list [--open]
    python -X utf8 humanqa.py show N
    python -X utf8 humanqa.py retext [N] [--text-convert SPEC] [--strings S]   name a report's strings again (after
                                                      adding or fixing a converter, or rebuilding strings.tsv)
    python -X utf8 humanqa.py repro N [--rom NEW.sfc]  replay the report headless; compare with what the player saw
    python -X utf8 humanqa.py status N open|fixing|fixed|verified|wontfix|dup [--note TEXT] [--by agent|user]
    python -X utf8 humanqa.py regress --rom NEW.sfc  verified reports replayed on a build vs their accepted frames
    python -X utf8 humanqa.py rulings [--check]       the user's wording notes with no ruling yet; --check: script
                                                      lines breaking a glossary Phrasing rule (exit 1)
    python -X utf8 humanqa.py rule N "RULE" [--avoid PHRASE --prefer PHRASE] | --none
                                                      record a note as a rule: glossary.md + docs/decisions.md
    python -X utf8 humanqa.py serve [--orca] [--strings build/strings.tsv] [--rom BUILD] [--port 8787] [--play-arg=--strings=build/strings.tsv]..
                                    the Orca tab (humanqa_ui.py): sessions, report feed, before/after, accept or
                                    send back; each user action lands in history (by=user) and watch prints it

play: opens the emulator's window with lua/humanqa_core.lua and its backend running: SNES/GBA in MesenCE or Mesen2
(lua/humanqa.lua), PS1 in PCSX-Redux (humanqa_pcsx.lua; also a "Report issue" button), NDS in the DeSmuME QA fork
(humanqa_desmume.lua), PS2 in the PCSX2 QA fork's --play window (humanqa_pcsx2.lua). PSP: PPSSPP has no Lua. On
HOTKEY (default PageDown: emulators bind most F-keys) a small window shows the captured frame and asks what is wrong
(typed, or Speak/F2 on Windows: offline dictation); Enter files it, Esc files it with no note, Discard drops it.
Each report lands in INBOX/NNN/:
  shot.png      the frame at the press
  now.EXT       savestate at the press;  rewind.EXT  one from 2-10 s earlier (EXT: mss, sstate, dst, p2s)
  route.txt     inputs from rewind.EXT to the press: emu.py --state-in rewind.EXT --route route.txt replays it
  sram.srm      the save at the press (save.sav GBA, card.mcd PS1, save.dsv NDS, card.ps2 PS2; works on any build,
                while a state can hold the old build's text pointers). PS2 also: rewind-card.ps2, the card at
                rewind.p2s, which PCSX2 wants with that state
  text.txt      text addresses the game read in the last minute, newest first (raw)
  raw.txt       a --hook's raw events before the press (f<frame>TAB line, newest first); text.conv.txt: their keys
  report.json   note, build sha1, status, and "text": the strings.tsv ids read last, newest first, with their
                script rows (any script/*.tsv|csv row whose id column matches)
Text ids need strings.tsv (id<TAB>hex address, textcover.py's format): on SNES, and on GBA when its keys are ROM
addresses, --ranges defaults to the address clusters it lists; elsewhere pass --ranges or --hook. Compressed or RAM-buffered text, or keys that aren't CPU
addresses: pass the project's text hook with --hook (its globals with --var; no ranges are derived then); any
"TEXT <hex>" it logs (or L.text(id) it calls) counts. Other lines it logs (or L.event(line)) are raw events, kept in
raw.txt; --text-convert maps them to ids with the project's converter (FUNC(in_dir, out_dir), or a command with {in}
{out}: log.txt files of raw lines in, log.txt files of TEXT lines out, textcov.convert's contract) into
text.conv.txt, and the session's coverage into _incoming/<session>/conv/log.txt. The session keeps the user's key mappings and pauses while
the emulator is in the background (the note window has focus). Keep the Lua script window open: closing it stops
capture. The session's save is kept in INBOX/_run/<session>/: continue with --sav.
"""
import argparse, contextlib, csv, glob, hashlib, json, os, re, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import emu  # noqa: E402
import sheet  # noqa: E402

SHOT_EXT = ("mraw", "psx", "gd", "png")  # Mesen raw, PCSX raw, stock DeSmuME raw, PNG
SAVE_NAMES = {"srm": "sram.srm", "sav": "save.sav", "mcd": "card.mcd", "dsv": "save.dsv",
              "ps2": "card.ps2"}
SYSTEM_OF = {".sfc": "snes", ".smc": "snes", ".gba": "gba", ".nds": "nds",
             ".cue": "psx", ".bin": "psx", ".iso": "psx", ".chd": "psx"}
REWIND_CARD = "rewind-card.ps2"


def system_of(rom):
    """The system a build plays on, None when humanqa can't play it. PS1, PS2 and PSP share disc extensions."""
    ext = os.path.splitext(rom)[1].lower()
    system = SYSTEM_OF.get(ext)
    if system == "psx" and os.path.isfile(rom):
        if emu.is_ps2(rom):
            return "ps2"
        if ext == ".iso" and emu.is_psp(rom):
            return None
    return system


def part_name(suffix):
    """Staged '<id>.<suffix>' -> its name in the report dir."""
    if suffix in SHOT_EXT:
        return "shot." + suffix
    return SAVE_NAMES.get(suffix, suffix)


def state_file(d, kind):
    """rewind.* / now.* in a report dir, whatever the emulator's state extension."""
    return next(iter(sorted(glob.glob(os.path.join(d, kind + ".*")))), None)


def save_file(d):
    return next((os.path.join(d, n) for n in SAVE_NAMES.values() if os.path.exists(os.path.join(d, n))), None)
# open -> fixing (agent on it) -> fixed (agent: check it) -> verified (user) | open again (user: still wrong)
STATUSES = ("open", "fixing", "fixed", "verified", "wontfix", "dup")
NOMASK = (1 << 64) - 1  # keys can be wider than an address (block keys: 1 << 40 | offset)


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_strings(path, mask=NOMASK):
    """{masked address: id} from a textcover-style strings.tsv."""
    out = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            r = line.rstrip("\n").split("\t")
            if len(r) > 1 and r[0] and not r[0].startswith("#"):
                try:
                    out.setdefault(int(r[1], 16) & mask, r[0])
                except ValueError:
                    pass
    return out


def ranges_for(addrs, gap=0x1000, tail=0x200):
    """Clusters of string addresses -> 'LO-HI LO-HI' for the read hook. Gaps over `gap` split clusters so the hook
    stays off code between text blocks (every opcode fetch in a hooked range runs Lua)."""
    out, lo, hi = [], None, None
    for a in sorted(addrs):
        if lo is None:
            lo = hi = a
        elif a - hi > gap or (a >> 16) != (hi >> 16):  # one range per bank: mirrors are hooked per bank
            out.append((lo, hi))
            lo = hi = a
        else:
            hi = a
    if lo is not None:
        out.append((lo, hi))
    return " ".join(f"{lo:X}-{min(hi + tail, (hi | 0xFFFF)):X}" for lo, hi in out)


def script_rows(script_dir, ids):
    """{id: [{column: value}, ...]} from script/*.tsv|csv rows whose first or 'id' column is one of ids."""
    found = {}
    if not ids:
        return found
    for i, row in iter_script_rows(script_dir):
        if i in ids:
            found.setdefault(i, []).append(row)
    return found


def en_of(row):
    return next((str(v) for k, v in row.items() if k.lower() in ("en", "english", "text_en", "tl")), "")


def iter_script_rows(script_dir):
    """(id, {column: value, "_file": path}) for every row of script/**/*.tsv|csv (first or 'id' column) and every
    JSON object with an "id", at any depth."""
    for path in sorted(glob.glob(os.path.join(script_dir, "**", "*.tsv"), recursive=True)
                       + glob.glob(os.path.join(script_dir, "**", "*.csv"), recursive=True)):
        try:
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f, delimiter="\t" if path.endswith(".tsv") else ","))
        except (OSError, UnicodeDecodeError, csv.Error):
            continue
        if not rows:
            continue
        head = rows[0]
        col = next((i for i, h in enumerate(head) if h.strip().lower() == "id"), 0)
        for r in rows[1:]:
            if len(r) > col:
                row = {head[i] if i < len(head) and head[i] else f"c{i}": v for i, v in enumerate(r)}
                row["_file"] = os.path.relpath(path).replace("\\", "/")
                yield r[col], row
    for path in sorted(glob.glob(os.path.join(script_dir, "**", "*.json"), recursive=True)):
        try:
            doc = json.load(open(path, encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        stack = [doc]
        while stack:  # any object with an "id", at any depth
            o = stack.pop()
            if isinstance(o, dict):
                if isinstance(o.get("id"), (str, int)):
                    row = {k: v for k, v in o.items() if isinstance(v, (str, int, float))}
                    row["_file"] = os.path.relpath(path).replace("\\", "/")
                    yield o["id"], row
                stack.extend(o.values())
            elif isinstance(o, list):
                stack.extend(o)


def text_reads(*files):
    """(hex key, frame) from "TEXT <hex> f<frame>" lines of several files, newest first."""
    out = []
    for path in files:
        if path and os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                p = line.split()
                if len(p) >= 3 and p[0] == "TEXT" and p[2][:1] == "f":
                    out.append((p[1], int(p[2][1:])))
    return sorted(out, key=lambda t: -t[1])  # stable: within a frame, each file's own order


def resolve_text(text_file, strings, frame, script_dir, mask=NOMASK, limit=8):
    """Newest-first strings.tsv ids among the addresses the game read, with frames before the press. text_file: a
    path or a list (text.txt and the converter's text.conv.txt)."""
    hits, seen = [], set()
    for key, f in text_reads(*([text_file] if isinstance(text_file, str) else text_file)):
        sid = strings.get(int(key, 16) & mask)
        if sid and sid not in seen:
            seen.add(sid)
            hits.append({"id": sid, "addr": key, "frames_before": frame - f})
            if len(hits) >= limit:
                break
    rows = script_rows(script_dir, {h["id"] for h in hits})
    for h in hits:
        h["rows"] = rows.get(h["id"], [])
    return hits


# --- Text converters: a project hook logs raw events (SCR <pc>, TAB <acc> <id>), the project's tool maps them to
# strings.tsv keys offline (through the original ROM). SPEC is either
#   tools/textcov.py:convert      a function f(in_dir, out_dir) (pathlib Paths), called in a subprocess, or
#   "python tools/conv.py {in} {out}"   any command with both placeholders.
# Contract (textcover's layout, which folder converters already follow): every log.txt under in_dir becomes TEXT
# lines in out_dir/<its run dir name>/log.txt. humanqa gives each raw line its own run dir (00001, 00002...), so a
# converter that drops frames and order still maps each key back to the frame of the line it came from.
CONVERT_CALL = ("import importlib.util as u, sys; from pathlib import Path; "
                "s = u.spec_from_file_location('humanqa_text_convert', sys.argv[1]); m = u.module_from_spec(s); "
                "sys.path.insert(0, str(Path(sys.argv[1]).resolve().parent)); s.loader.exec_module(m); "
                "getattr(m, sys.argv[2])(Path(sys.argv[3]).resolve(), Path(sys.argv[4]).resolve())")
TEXT_KEY = re.compile(r"^TEXT ([0-9A-Fa-f]+)", re.M)


def run_converter(spec, in_dir, out_dir, cwd=None):
    """Run SPEC on in_dir -> out_dir. Returns an error string, or None."""
    import shlex
    m = re.match(r"^(.+\.py):(\w+)$", spec.strip())
    if m:
        path = os.path.abspath(os.path.join(cwd or ".", m[1]))
        if not os.path.isfile(path):
            return f"--text-convert: no file {path}"
        cmd = [sys.executable, "-X", "utf8", "-c", CONVERT_CALL, path, m[2], in_dir, out_dir]
    else:
        if "{in}" not in spec or "{out}" not in spec:
            return "--text-convert: give FILE.py:FUNCTION or a command with {in} and {out}"
        cmd = [t.strip('"').replace("{in}", in_dir).replace("{out}", out_dir)
               for t in shlex.split(spec, posix=False)]
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"--text-convert: {e}"
    if p.returncode:
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        return f"--text-convert exit {p.returncode}: " + (err[-1] if err else "no message")
    return None


def raw_events(path):
    """[(frame, line)] from a report's raw.txt, newest first."""
    out = []
    if path and os.path.exists(path):
        for line in open(path, encoding="utf-8", errors="replace"):
            f, sep, s = line.rstrip("\n").partition("\t")
            if sep and f[:1] == "f" and f[1:].isdigit() and s.strip():
                out.append((int(f[1:]), s))
    return out


def convert_events(events, spec, cwd=None, press=None):
    """[(hex key, frame)] newest first: each raw event converted on its own; keys the converter wrote anywhere
    else are dated at the press. Returns (reads, error)."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "in"), os.path.join(tmp, "out")
        os.makedirs(dst)
        for i, (_, line) in enumerate(events):
            os.makedirs(os.path.join(src, f"{i:05d}"))
            with open(os.path.join(src, f"{i:05d}", "log.txt"), "w", encoding="utf-8") as f:
                f.write(line + "\n")
        err = run_converter(spec, src, dst, cwd)
        if err:
            return [], err
        reads = []
        for log in glob.glob(os.path.join(dst, "**", "*.txt"), recursive=True):
            run = os.path.basename(os.path.dirname(log))
            frame = events[int(run)][0] if run.isdigit() and int(run) < len(events) else press
            for key in TEXT_KEY.findall(open(log, encoding="utf-8", errors="replace").read()):
                reads.append((key.upper(), frame if frame is not None else 0))
    return sorted(set(reads), key=lambda t: -t[1]), None


def convert_report_text(d, spec, cwd=None, press=None):
    """raw.txt -> text.conv.txt in report dir d. Returns (number of keys, error)."""
    events = raw_events(os.path.join(d, "raw.txt"))
    if not events:
        return 0, None
    reads, err = convert_events(events, spec, cwd, press)
    if err:
        return 0, err
    with open(os.path.join(d, "text.conv.txt"), "w", encoding="utf-8") as f:
        f.write("".join(f"TEXT {k} f{fr}\n" for k, fr in reads))
    return len(reads), None


def convert_session_log(stage, spec, cwd=None):
    """A session's log.txt (raw lines) -> stage/conv/log.txt (TEXT keys): textcover.py and the tab's coverage find
    it, mapped by the session's strings.tsv copy. Returns an error string or None."""
    import tempfile
    log = os.path.join(stage, "log.txt")
    if not os.path.exists(log):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "in", "session"), os.path.join(tmp, "out")
        os.makedirs(src)
        os.makedirs(dst)
        shutil.copy(log, os.path.join(src, "log.txt"))
        err = run_converter(spec, os.path.dirname(src), dst, cwd)
        if err:
            return err
        keys = set()
        for p in glob.glob(os.path.join(dst, "**", "*.txt"), recursive=True):
            keys |= {k.upper() for k in TEXT_KEY.findall(open(p, encoding="utf-8", errors="replace").read())}
    os.makedirs(os.path.join(stage, "conv"), exist_ok=True)
    with open(os.path.join(stage, "conv", "log.txt"), "w", encoding="utf-8") as f:
        f.write("".join(f"TEXT {k}\n" for k in sorted(keys)))
    return None


DICTATE_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
if ($env:HQ_WAV) { $r.SetInputToWaveFile($env:HQ_WAV) } else { $r.SetInputToDefaultAudioDevice() }
$r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(6)
$r.EndSilenceTimeout = [TimeSpan]::FromSeconds(1.0)
$parts = @(); $t0 = Get-Date
while (((Get-Date) - $t0).TotalSeconds -lt [double]$env:HQ_MAX) {
  try { $res = $r.Recognize([TimeSpan]::FromSeconds(15)) }
  catch { if ($parts.Count) { break } else { throw } }  # a WAV that ran out after speech
  if (-not $res) { break }
  $parts += $res.Text
  $r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(2)  # a pause this long after speaking ends the note
}
$parts -join ' '
"""


def dictate(wav=None, max_s=30):
    """Speech to text with Windows' built-in offline recognizer (System.Speech dictation, no install): listens on
    the default microphone (or reads WAV) until a 2 s pause after speech. Returns (text, error)."""
    if os.name != "nt":
        return "", "voice notes need Windows' speech recognizer"
    env = dict(os.environ, HQ_WAV=wav or "", HQ_MAX=str(max_s))
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", DICTATE_PS], env=env,
                           capture_output=True, timeout=max_s + 30, creationflags=0x08000000)  # no console window
    except (OSError, subprocess.TimeoutExpired) as e:
        return "", str(e)
    if p.returncode:
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        return "", next((l for l in err if l.strip()), "speech recognition failed")
    return p.stdout.decode("utf-8", "replace").strip(), None


def ask_note(n, shot):
    """(note, keep). A topmost window with the captured frame; stdin when Tk is missing."""
    try:
        import tkinter as tk
    except ImportError:
        tk = None
    if tk:
        try:
            res = {"note": "", "keep": True}
            root = tk.Tk()
            root.title(f"QA report {n:03d}")
            root.attributes("-topmost", True)
            try:
                img = tk.PhotoImage(file=shot).zoom(2)
                tk.Label(root, image=img).pack()
            except tk.TclError:
                pass
            tk.Label(root, text="What's wrong? Enter = file it, Esc = file with no note").pack(anchor="w", padx=6)
            entry = tk.Entry(root, width=80)
            entry.pack(fill="x", padx=6, pady=4)

            def done(keep=True, note=None):
                res["keep"], res["note"] = keep, entry.get().strip() if note is None else note
                root.destroy()
            bar = tk.Frame(root)
            bar.pack(fill="x", padx=6, pady=(0, 6))
            tk.Button(bar, text="File report", command=done).pack(side="left")
            tk.Button(bar, text="Discard", command=lambda: done(False, "")).pack(side="right")
            if os.name == "nt":  # voice note: Windows' offline recognizer; the text lands in the entry to correct
                import threading

                def heard(text, err):
                    if not root.winfo_exists():
                        return
                    speak.config(state="normal", text="Speak (F2)")
                    if err:
                        status.config(text=f"voice: {err}")
                        return
                    status.config(text="" if text else "voice: heard nothing")
                    if text:
                        cur = entry.get().rstrip()
                        entry.delete(0, "end")
                        entry.insert(0, (cur + " " if cur else "") + text)
                    entry.focus_set()

                def listen(_=None):
                    if str(speak.cget("state")) == "disabled":
                        return
                    speak.config(state="disabled", text="Listening... speak now")
                    status.config(text="a 2-second pause ends it")
                    def work():
                        text, err = dictate()
                        try:
                            root.after(0, heard, text, err)
                        except (RuntimeError, tk.TclError):
                            pass  # the window was closed while listening
                    threading.Thread(target=work, daemon=True).start()
                speak = tk.Button(bar, text="Speak (F2)", command=listen)
                speak.pack(side="left", padx=6)
                status = tk.Label(bar, fg="#666")
                status.pack(side="left")
                root.bind("<F2>", listen)
            root.bind("<Return>", lambda e: done())
            root.bind("<Escape>", lambda e: done(True, ""))
            root.protocol("WM_DELETE_WINDOW", lambda: done(True, ""))
            root.after(50, lambda: (root.focus_force(), entry.focus_set()))
            root.mainloop()
            return res["note"], res["keep"]
        except tk.TclError:
            pass
    try:
        return input(f"report {n:03d}: what's wrong? (empty = no note, 'x' = discard) ").strip(), True
    except EOFError:
        return "", True


def bring_to_front(pid, timeout=20):
    """Windows: raise the emulator's main window. Started from the Orca tab (a background process), Mesen opens
    behind Orca and, pausing in the background, sits there; Windows only lets the foreground process hand focus over,
    so tap Alt first (the usual way past the foreground lock). Returns whether a window was raised."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        owner = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and u.IsWindowVisible(hwnd) and u.GetWindowTextLengthW(hwnd) > 0:
            title = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, title, 256)
            if not any(w in title.value.lower() for w in ("lua", "script")):  # the game, not a script window
                rc = wintypes.RECT()
                u.GetWindowRect(hwnd, ctypes.byref(rc))
                found.append(((rc.right - rc.left) * (rc.bottom - rc.top), hwnd))
        return True
    end = time.time() + timeout
    while time.time() < end and not found:
        u.EnumWindows(each, 0)
        if not found:
            time.sleep(0.5)
    if not found:
        return False
    hwnd = max(found)[1]  # the biggest: the game window
    # Synthetic input lifts the foreground lock. A bare Alt tap would also open a Win32 menu bar (DeSmuME's): a key
    # inside the Alt press (F24, bound to nothing) cancels that.
    u.keybd_event(0x12, 0, 0, 0)  # VK_MENU down
    u.keybd_event(0x87, 0, 0, 0)  # VK_F24 down/up
    u.keybd_event(0x87, 0, 2, 0)
    u.keybd_event(0x12, 0, 2, 0)
    u.ShowWindow(hwnd, 9)  # SW_RESTORE
    return bool(u.SetForegroundWindow(hwnd))


def reports(inbox):
    out = []
    for d in sorted(glob.glob(os.path.join(inbox, "[0-9][0-9][0-9]*"))):
        p = os.path.join(d, "report.json")
        if os.path.isfile(p):
            out.append(json.load(open(p, encoding="utf-8")))
    return out


def pid_alive(pid):
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    return True


def noting(r):
    """The player is still typing this report's note (its session is alive): not ready for the agent."""
    return bool(r.get("noting")) and pid_alive(r["noting"])


FIX_WHEN = ("live", "after")  # live: the agent fixes reports as they come; after: once the play session ends


def load_prefs(inbox):
    try:
        p = json.load(open(os.path.join(inbox, "prefs.json"), encoding="utf-8"))
    except (OSError, ValueError):
        p = {}
    if p.get("fix_when") not in FIX_WHEN:
        p["fix_when"] = "live"
    return p


def save_prefs(inbox, **kv):
    p = dict(load_prefs(inbox), **kv)
    os.makedirs(inbox, exist_ok=True)
    tmp = os.path.join(inbox, "prefs.json.tmp")
    json.dump(p, open(tmp, "w", encoding="utf-8"), indent=1)
    os.replace(tmp, os.path.join(inbox, "prefs.json"))
    return p


def set_playing(inbox, info):
    """INBOX/_playing.json names the live play session (its humanqa.py pid); None removes it if it is ours."""
    f = os.path.join(inbox, "_playing.json")
    if info:
        json.dump(info, open(f, "w", encoding="utf-8"))
    elif (playing(inbox) or {}).get("pid") in (os.getpid(), None) and os.path.exists(f):
        os.remove(f)


def playing(inbox):
    """The live session's info, or None (no marker, or its process is gone: a killed session leaves one)."""
    try:
        info = json.load(open(os.path.join(inbox, "_playing.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return info if info.get("pid") and pid_alive(info["pid"]) else None


def report_dir(inbox, n):
    return os.path.join(inbox, f"{int(n):03d}")


def load_report(inbox, n):
    p = os.path.join(report_dir(inbox, n), "report.json")
    if not os.path.isfile(p):
        sys.exit(f"no report {n} in {inbox}")
    return json.load(open(p, encoding="utf-8"))


def save_report(inbox, rep):
    """Atomic: the Orca tab (serve) and the agent's CLI write the same file."""
    path = os.path.join(report_dir(inbox, rep["n"]), "report.json")
    if os.path.exists(os.path.join(os.path.dirname(path), "deleted")):  # e.g. during a long repro
        sys.exit(f"report {rep['n']} was deleted by the user")
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)
    replace_busy(tmp, path)


def replace_busy(src, dst):
    for _ in range(20):  # Windows refuses the replace while a reader has the file open
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(src, dst)


def delete_report(inbox, n):
    """Delete a report's files. NNN/ stays with an empty `deleted` marker: a reused number would be one a running
    `watch` has already seen, so the agent would never hear of the new report."""
    d = report_dir(inbox, n)
    marker = os.path.join(d, "deleted")
    replace_busy(os.path.join(d, "report.json"), marker)
    for name in os.listdir(d):
        p = os.path.join(d, name)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif p != marker:
            with contextlib.suppress(OSError):  # still open somewhere: the report is gone from the list anyway
                os.remove(p)
    open(marker, "w").close()


def add_history(rep, status=None, note="", by="agent", **extra):
    """status None keeps the current one (a note, a box). by: agent (CLI) or user (the Orca tab)."""
    if status:
        rep["status"] = status
    rep.setdefault("history", []).append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "status": rep["status"],
                                          "note": note or "", "by": by, **extra})


def similar(inbox, rep, shot):
    """Live reports this one may duplicate: same string read last, or (no string) a near-identical screen. A hint
    for the agent, who decides (status dup); nothing is merged."""
    top = (rep.get("text") or [{}])[0].get("id")
    try:
        mine = sheet.read_png(shot)
    except (OSError, ValueError):
        mine = None
    if mine and sheet.is_blank(mine):
        mine = None  # black and white frames all match each other
    out = []
    for r in reports(inbox):
        if r["n"] == rep["n"] or r["status"] in ("wontfix", "dup", "verified"):
            continue
        theirs = (r.get("text") or [{}])[0].get("id")
        if top and theirs == top:
            out.append({"n": r["n"], "why": f"same string {top}"})
        elif mine and not (top and theirs):
            p = os.path.join(report_dir(inbox, r["n"]), "shot.png")
            try:
                o = sheet.read_png(p)
            except (OSError, ValueError):
                continue
            if o[:2] == mine[:2] and sheet.diff(o, mine) < 0.01:
                out.append({"n": r["n"], "why": "same screen"})
    return out


def summary(rep):
    t = rep.get("text") or []
    likely = ""
    if t:
        row = (t[0].get("rows") or [{}])[0]
        en = next((v for k, v in row.items() if k.lower() in ("en", "english", "text_en", "tl")), "")
        likely = f"  likely {t[0]['id']}" + (f" {en[:60]!r}" if en else "")
    dup = "".join(f"  maybe dup of {s['n']:03d} ({s['why']})" for s in rep.get("similar") or [])
    return f"{rep['n']:03d} [{rep['status']}] {rep.get('note') or '(no note)'}{likely}{dup}"


FETCH_NAME = {"snes": "mesen", "gba": "mesen", "nds": "desmume", "psx": "pcsx", "ps2": "pcsx2-headless"}


def emulator_exe(system, exe=None):
    return os.path.abspath(exe) if exe else emu.find_emu(system, required=False)


def emulator_id(system, exe):
    """Which emulator build a session plays on: the fetch_emu.py release (SOURCE.txt beside it or a folder up), the
    QA fork or stock, and the exe's size (a stand-in for its version when there is no SOURCE.txt)."""
    if not exe or not os.path.isfile(exe):
        return None
    d, release = os.path.dirname(exe), None
    for up in (d, os.path.dirname(d), os.path.dirname(os.path.dirname(d))):
        src = os.path.join(up, "SOURCE.txt")
        if os.path.isfile(src):
            release = open(src, encoding="utf-8", errors="replace").readline().strip() or None
            break
    side = {"snes": emu.HEADLESS, "gba": emu.HEADLESS, "nds": emu.DS_HEADLESS}.get(system)
    headless = side and os.path.join(d, side)
    headless = headless if headless and os.path.isfile(headless) else None
    if system == "psx":  # Windows: pcsx-redux.exe is upstream's launcher; the fork's code is in pcsx-redux.main
        main = os.path.splitext(exe)[0] + ".main"
        fork = emu.PCSX_QA in open(main if os.path.isfile(main) else exe, "rb").read()
    elif system == "ps2":  # one exe plays and replays
        fork = os.path.basename(exe).lower() == emu.PS2_HEADLESS
    else:
        fork = bool(headless) or (system == "nds" and b"--headless" in open(exe, "rb").read())
    return {"exe": os.path.basename(exe), "release": release, "fork": fork, "size": os.path.getsize(exe),
            "headless": headless and os.path.basename(headless),
            "headless_mtime": headless and int(os.path.getmtime(headless)), "mtime": int(os.path.getmtime(exe))}


def emulator_notes(system, eid):
    """Session start: what could make the agent's replays of this session's reports differ from what was played."""
    if not eid:
        return []
    name, fetch = eid["exe"], FETCH_NAME[system]
    out = []
    if eid["headless"] and abs(eid["headless_mtime"] - eid["mtime"]) > 86400:
        out.append(f"warning: {eid['headless']} and {name} were installed at different times: if they come from "
                   f"different releases, the agent's replays can drift from what you play. Reinstall both: "
                   f"fetch_emu.py {fetch} --force")
    if not eid["fork"]:
        out.append(f"note: {name} is a stock build, not the QA fork (fetch_emu.py {fetch}): reports replay on it as "
                   "they are, slower; updating it later can change how older reports replay")
    return out


def emulator_changed(r, eid):
    """repro/regress: the emulator differs from the one the report was filed on (None when same or unknown)."""
    was = r.get("emulator")
    if not was or not eid:
        return None
    same = (was.get("release") and was.get("release") == eid.get("release")) or \
        (not was.get("release") and was.get("size") == eid.get("size") and was.get("exe") == eid.get("exe"))
    if same:
        return None
    label = lambda e: f"{e.get('exe')} {e.get('release') or 'size ' + str(e.get('size'))}"
    return (f"note: report {r['n']:03d} was filed on {label(was)}; this replay runs on {label(eid)}: drift can be the "
            "emulator, not the route")


def move_settled(src, dst, wait=5.0):
    """Move a file the emulator may still hold open (Windows refuses the move meanwhile). Past the wait, copy it and
    leave the original: the report is filed and the session goes on, whatever the emulator does with its handle."""
    end = time.time() + wait
    while True:
        try:
            return os.replace(src, dst)
        except PermissionError:
            if time.time() > end:
                shutil.copyfile(src, dst)
                print(f"note: {os.path.basename(src)} still open in the emulator: filed a copy", file=sys.stderr)
                return
            time.sleep(0.2)


def finalize(signal, inbox, ctx):
    """Move one Lua report out of the staging dir into INBOX/NNN with its PNG, note and resolved text."""
    meta = json.load(open(signal, encoding="utf-8"))
    stage, rid = os.path.dirname(signal), meta["id"]
    nums = [int(os.path.basename(d)[:3]) for d in glob.glob(os.path.join(inbox, "[0-9][0-9][0-9]*"))]
    n = max(nums, default=0) + 1
    dest = report_dir(inbox, n)
    os.makedirs(dest)
    os.remove(signal)
    for src in glob.glob(os.path.join(stage, glob.escape(rid) + ".*")):
        move_settled(src, os.path.join(dest, part_name(os.path.basename(src)[len(rid) + 1:])))
    if meta.get("rewind_path") and os.path.exists(meta["rewind_path"]):  # disk ring (PCSX, DeSmuME)
        shutil.copy(meta["rewind_path"], os.path.join(dest, "rewind." + meta.get("state_ext", "state")))
        if os.path.exists(meta["rewind_path"] + ".card"):
            shutil.copy(meta["rewind_path"] + ".card", os.path.join(dest, REWIND_CARD))
    sav = ctx.get("save_file")  # memory card / .dsv the emulator keeps on disk, as it stands now
    if sav and os.path.exists(sav) and not save_file(dest):
        shutil.copy(sav, os.path.join(dest, part_name(os.path.splitext(sav)[1][1:])))
    shot = os.path.join(dest, "shot.png")
    for ext in SHOT_EXT[:3]:
        if os.path.exists(os.path.join(dest, "shot." + ext)):
            emu.to_png(os.path.join(dest, "shot." + ext))
    conv = ctx.get("text_convert")
    if conv:  # the project's converter names what the raw events show (NDS script pcs, table ids...)
        _, err = convert_report_text(dest, conv, ctx.get("root"), meta["frame"])
        if err:
            print(f"report {n:03d}: {err} (raw.txt kept: humanqa.py retext {n} once it works)", flush=True)
    rep = {"n": n, "id": rid, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "note": "", "status": "open",
           "system": meta.get("system") or ctx.get("system") or "snes", "debugger": ctx.get("debugger", False),
           "rom": ctx["rom"], "rom_sha1": ctx["rom_sha1"], "strings": ctx["strings"], "ranges": ctx["ranges"],
           "hooks": ctx["hooks"], "vars": ctx.get("vars", []), "mask": ctx["mask"],
           "script_dir": os.path.abspath(ctx["script_dir"]), "frame": meta["frame"], "rewind_frame": meta.get("rewind_frame"),
           "text_convert": conv or None, "root": ctx.get("root"), "emulator": ctx.get("emulator"),
           "text": resolve_text([os.path.join(dest, "text.txt"), os.path.join(dest, "text.conv.txt")], ctx["table"],
                                meta["frame"], ctx["script_dir"], ctx["mask"]),
           "history": []}
    rep["similar"] = similar(inbox, rep, shot)
    if not ctx["no_prompt"]:
        # on disk before the note window: a session stopped mid-note keeps its report (watch waits on "noting")
        rep["noting"] = os.getpid()
        save_report(inbox, rep)
        note, keep = ask_note(n, shot)
        if not keep or note.lower() == "x":
            shutil.rmtree(dest)
            print(f"report {n:03d} discarded", flush=True)
            return None
        rep = load_report(inbox, n)  # the tab may have written meanwhile
        rep["note"] = note or rep.get("note", "")
        rep.pop("noting", None)
    save_report(inbox, rep)
    note = rep["note"]
    with open(os.path.join(inbox, "inbox.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"n": n, "note": note, "dir": dest.replace("\\", "/")}, ensure_ascii=False) + "\n")
    print("REPORT " + summary(rep), flush=True)
    return rep


def lua_head(g, extra_vars):
    head = "\n".join(f"{k} = {emu.lua_value(v)}" for k, v in g.items() if v is not None)
    for kv in extra_vars or []:  # globals for --hook scripts, raw Lua as emu.py --var
        name, sep, value = kv.partition("=")
        if not sep or name.strip() in g:
            sys.exit(f"--var {kv!r}: use NAME=LUA with a name humanqa doesn't set ({', '.join(g)})")
        head += f"\n{name.strip()} = {value}"
    return head


def write_lua(path, head, lib, backend, hooks):
    parts = [head] + [open(os.path.join(HERE, "lua", n), encoding="utf-8").read()
                      for n in (lib, "humanqa_core.lua", backend)]
    parts += [open(h, encoding="utf-8").read() for h in hooks or []]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")


def launch_mesen(a, rom, system, g, rundir):
    """SNES, GBA. Private portable Mesen (emu.mesen_run) with the user's key mappings; states in memory."""
    src = os.path.abspath(a.emu) if a.emu else emu.find_emu(system)
    if system == "gba" and not os.path.exists(os.path.join(os.path.dirname(src), "Firmware", "gba_bios.bin")):
        sys.exit("Mesen has no GBA BIOS (games boot black): run scripts/fetch_emu.py gba-bios")
    g["MESEN_HOME"] = os.path.dirname(src).replace("\\", "/") + "/"
    if g.get("STATE_IN"):
        g["STATE_IN"] = emu.mesen_state(src, g["STATE_IN"], rundir).replace("\\", "/")
    lua = os.path.join(rundir, "humanqa_live.lua")
    write_lua(lua, lua_head(g, a.var), "mesen_lib.lua", "humanqa.lua", a.hook)
    exe, saves = emu.mesen_run(src, rundir)
    cfg_path = os.path.join(os.path.dirname(exe), "settings.json")
    cfg = json.load(open(cfg_path, encoding="utf-8-sig"))
    cfg.setdefault("Preferences", {})["PauseWhenInBackground"] = True  # the game waits while you type the note
    cfg.setdefault("Debug", {}).setdefault("ScriptWindow", {}).update(AutoStartScriptOnLoad=True,
                                                                     AutoRestartScriptAfterPowerCycle=True)
    json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), indent=2)
    stem = os.path.splitext(os.path.basename(rom))[0]
    sav = os.path.join(saves, stem + (".sav" if system == "gba" else ".srm"))
    if a.sav:
        shutil.copy(a.sav, sav)
    p = subprocess.Popen([exe, rom, lua])
    return p, None, lambda: emu.mesen_cleanup(exe, sav, rundir), os.path.join(rundir, os.path.basename(sav))


def launch_pcsx(a, rom, g, rundir):
    """PS1. PCSX-Redux window (record.py's way: -portable, the user's settings); ring states on disk; a fresh copy
    of the memory card (--sav, else the portable memcard1.mcd) that reports snapshot."""
    exe = os.path.abspath(a.emu) if a.emu else emu.find_emu("psx")
    card = os.path.join(rundir, "card1.mcd")
    src_card = a.sav or os.path.join(os.path.dirname(exe), "memcard1.mcd")
    if not os.path.exists(src_card):
        sys.exit("no memory card: pass --sav FILE.mcd (any PS1 card image; a copy is used)")
    shutil.copy(src_card, card)
    g["RINGDIR"] = os.path.join(rundir, "ring").replace("\\", "/") + "/"
    os.makedirs(g["RINGDIR"])
    g["DEBUGGER"] = bool(g.get("QA_RANGES") or a.hook)  # read hooks are breakpoints: they need the debugger
    lua = os.path.join(rundir, "humanqa_live.lua")
    write_lua(lua, lua_head(g, a.var), "pcsx_lib.lua", "humanqa_pcsx.lua", a.hook)
    bios = os.environ.get("PSX_BIOS") or next(iter(sorted(glob.glob(os.path.join("tools", "bios", "scph*.bin")))), None)
    cmd = [exe, "-portable", "-noupdate", "-run", "-fastboot", "-loadiso", rom, "-dofile", lua, "-memcard1", card]
    # as emu.py: the QA fork runs hooks under the dynarec; stock needs the interpreter (half speed or less)
    fork = (emulator_id("psx", exe) or {}).get("fork")
    cmd += ["-debugger" if g["DEBUGGER"] else "-no-debugger",
            "-interpreter" if g["DEBUGGER"] and not fork else "-dynarec"]
    if bios:
        cmd += ["-bios", os.path.abspath(bios)]
    main = os.path.splitext(exe)[0] + ".main"  # the real binary behind the ShellExecute launcher: its pid owns the window
    if os.name == "nt" and os.path.isfile(main):
        cmd[0] = main
    p = subprocess.Popen(cmd, cwd=os.path.dirname(exe))
    return p, card, None, card


def free_desmume_key(cp, hotkey):
    """DeSmuME swaps the screens on Page Down (its default): unbind that in the session's ini when we report with it."""
    if hotkey.replace(" ", "").lower() != "pagedown":
        return
    if not cp.has_section("Hotkeys"):
        cp.add_section("Hotkeys")
    if cp.get("Hotkeys", "LCDsSwap", fallback="34").strip() == "34":  # VK_NEXT
        cp.set("Hotkeys", "LCDsSwap", "0")


def launch_desmume(a, rom, g, rundir):
    """NDS, DeSmuME QA fork in its window: own ini (a copy of the exe's, so the user's keys) with the battery folder
    in the run dir; ring states on disk (path savestates)."""
    import configparser
    exe = os.path.abspath(a.emu) if a.emu else emu.find_emu("nds")
    if b"--headless" not in open(exe, "rb").read():
        sys.exit(f"{exe}: humanqa needs the DeSmuME QA fork (path savestates, --lua): scripts/fetch_emu.py desmume")
    ini = os.path.join(rundir, "desmume.ini")
    cp = configparser.RawConfigParser(strict=False)
    cp.optionxform = str
    user_ini = os.path.join(os.path.dirname(exe), "desmume.ini")
    enc = "utf-16"  # DeSmuME writes its ini as UTF-16 (Windows profile API); an ANSI one stays ANSI
    if os.path.exists(user_ini):
        raw = open(user_ini, "rb").read()
        enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "mbcs" if os.name == "nt" else "latin-1"
        cp.read_string(raw.decode(enc))
    battery = os.path.join(rundir, "battery")
    os.makedirs(battery)
    for sec, key, val in (("PathSettings", "Battery", battery),
                          ("Main", "BackgroundPause", "1")):  # the game waits while you type the note
        if not cp.has_section(sec):
            cp.add_section(sec)
        cp.set(sec, key, val)
    free_desmume_key(cp, a.hotkey)
    with open(ini, "w", encoding=enc) as f:
        cp.write(f, space_around_delimiters=False)
    dsv = os.path.join(battery, os.path.splitext(os.path.basename(rom))[0] + ".dsv")
    if a.sav:
        shutil.copy(a.sav, dsv)
    g["RINGDIR"] = os.path.join(rundir, "ring").replace("\\", "/") + "/"
    os.makedirs(g["RINGDIR"])
    lua = os.path.join(rundir, "humanqa_live.lua")
    write_lua(lua, lua_head(g, a.var), "desmume_lib.lua", "humanqa_desmume.lua", a.hook)
    p = subprocess.Popen([exe, "--ini", ini, "--lua", lua, rom], cwd=os.path.dirname(exe))
    return p, dsv, None, dsv


def pcsx2_ini():
    """The user's PCSX2 settings (pad, sound, turbo keys): the project's portable PCSX2, else the installed one."""
    return next((p for p in (os.path.join("tools", "pcsx2", "inis", "PCSX2.ini"),
                             os.path.join(os.path.expanduser("~"), "Documents", "PCSX2", "inis", "PCSX2.ini"),
                             os.path.join(os.path.expanduser("~"), ".config", "PCSX2", "inis", "PCSX2.ini"))
                 if os.path.isfile(p)), None)


def launch_pcsx2(a, rom, g, rundir):
    """PS2. The PCSX2 QA fork's --play window: the core and settings emu.py replays on, plus sound and the user's pad;
    ring states on disk; a fresh copy of the memory card (--sav, else a new one)."""
    exe = os.path.abspath(a.emu) if a.emu else emu.find_emu("ps2")
    if b"--pause-unfocused" not in open(exe, "rb").read():
        sys.exit(f"{exe}: no --play window. humanqa needs the PCSX2 QA fork qa-2 or later: "
                 "scripts/fetch_emu.py pcsx2-headless --force")
    g["RINGDIR"] = os.path.join(rundir, "ring").replace("\\", "/") + "/"
    os.makedirs(g["RINGDIR"])
    lua = os.path.join(rundir, "humanqa_live.lua")
    write_lua(lua, lua_head(g, a.var), "pcsx2_lib.lua", "humanqa_pcsx2.lua", a.hook)
    cmd = [exe, rom, "--out", rundir, "--bios", emu.ps2_bios(), "--lua", lua, "--play", "--pause-unfocused"]
    ini = pcsx2_ini()
    if ini:
        cmd += ["--ini", os.path.abspath(ini)]
    if a.sav:
        cmd += ["--memcard", os.path.abspath(a.sav)]
    card = os.path.join(rundir, "memcard1.ps2")
    return subprocess.Popen(cmd, cwd=os.path.dirname(exe)), card, None, card


def cmd_play(a):
    rom = os.path.abspath(a.rom)
    system = system_of(rom)
    if not system:
        sys.exit("humanqa play: SNES/GBA (Mesen), NDS (DeSmuME QA fork), PS1 (PCSX-Redux) or PS2 (PCSX2 QA fork); "
                 "PSP has no Lua")
    inbox = os.path.abspath(a.inbox)
    session = time.strftime("%Y%m%d-%H%M%S")
    stage = os.path.join(inbox, "_incoming", session)
    rundir = os.path.join(inbox, "_run", session)
    os.makedirs(stage)
    os.makedirs(rundir)
    table = load_strings(a.strings, a.mask)
    if a.strings and os.path.exists(a.strings):  # textcover.py maps this session's log by it after rebuilds move text
        shutil.copy(a.strings, os.path.join(stage, "strings.tsv"))
    if a.strings and not table:
        print(f"warning: no addresses in {a.strings}: reports will carry no string ids", file=sys.stderr)
    # with a project hook, strings.tsv keys need not be CPU addresses (block keys, ids): the hook owns detection
    # SNES: CPU addresses; GBA: when every key is a cartridge ROM address (0x08000000-0x09FFFFFF), as textcover
    # lists them. NDS/PS1 text sits in RAM at load-dependent places (keys are block ids): the project's hook.
    derive = system == "snes" or (system == "gba" and table and all(0x08000000 <= k < 0x0A000000 for k in table))
    ranges = a.ranges or (None if a.hook or not derive else ranges_for(table))
    if a.strings and not ranges and not a.hook:
        print(f"note: --strings gives ids but no read ranges on {system}: pass --ranges (text addresses as the CPU "
              "reads them) or the project's --hook", file=sys.stderr)
    if not ranges and not a.hook:
        print("warning: no --ranges/--hook: reports carry screenshot, states and route, no string ids",
              file=sys.stderr)
    state = a.state
    if a.report:
        r = report_dir(inbox, a.report)
        if not state and not a.sav and os.path.exists(os.path.join(r, REWIND_CARD)):
            a.sav = os.path.join(r, REWIND_CARD)
        state = state or state_file(r, "rewind") or state_file(r, "now")
        rep = load_report(inbox, a.report)
        if rep.get("rom_sha1") and rep["rom_sha1"] != sha1(rom):
            print(f"note: report {a.report} was filed on another build; its state can show stale text. If the "
                  f"screen looks garbled, restart with --sav {save_file(r)} instead", file=sys.stderr)
    g = {"OUT": stage.replace("\\", "/") + "/", "ROOT": os.getcwd().replace("\\", "/") + "/",
         "ERRFILE": os.path.join(stage, "lua_error.txt").replace("\\", "/"), "SYSTEM": system, "LIVE": True,
         "SESSION": session, "HOTKEY": a.hotkey, "QA_RANGES": ranges or None,
         "STATE_IN": state and os.path.abspath(state).replace("\\", "/")}
    eid = emulator_id(system, emulator_exe(system, a.emu))
    if eid:
        print(f"emulator: {eid['exe']} ({eid['release'] or 'no SOURCE.txt'}, "
              f"{'QA fork' if eid['fork'] else 'stock'})", flush=True)
    for line in emulator_notes(system, eid):
        print(line, flush=True)
    if system in ("snes", "gba"):
        p, save_live, cleanup, kept = launch_mesen(a, rom, system, g, rundir)
    elif system == "psx":
        p, save_live, cleanup, kept = launch_pcsx(a, rom, g, rundir)
    elif system == "ps2":
        p, save_live, cleanup, kept = launch_pcsx2(a, rom, g, rundir)
    else:
        p, save_live, cleanup, kept = launch_desmume(a, rom, g, rundir)
    emu.kill_with_us(p.pid)
    set_playing(inbox, {"pid": os.getpid(), "session": session, "rom": rom, "system": system})
    ctx = {"rom": rom, "rom_sha1": sha1(rom), "strings": a.strings and os.path.abspath(a.strings),
           "ranges": ranges, "hooks": [os.path.abspath(h) for h in a.hook or []], "vars": a.var or [], "table": table,
           "script_dir": a.script_dir, "no_prompt": a.no_prompt, "mask": a.mask, "system": system,
           "save_file": save_live, "debugger": bool(g.get("DEBUGGER")), "text_convert": a.text_convert,
           "emulator": eid and {k: eid[k] for k in ("exe", "release", "fork", "size")},
           "root": os.getcwd()}
    if a.text_convert and not a.hook:
        print("note: --text-convert maps what a --hook logs; without one there are no raw events", file=sys.stderr)
    how = {"psx": f"click Report in the Human QA window (or press {a.hotkey})"}.get(system, f"press {a.hotkey}")
    print(f"playing {os.path.basename(rom)} ({system}): {how} in the game to report. Reports: {inbox}", flush=True)
    time.sleep(1.5)  # script windows open after the game window and take focus; raise the game after them
    if not bring_to_front(p.pid) and os.name == "nt":
        print("could not raise the game window: switch to it", flush=True)
    elif system == "nds":  # DeSmuME's Lua window opens once the ROM runs, seconds later; the game pauses unfocused
        time.sleep(3)
        bring_to_front(p.pid)
    err = os.path.join(stage, "lua_error.txt")
    try:
        while True:
            done = p.poll() is not None
            for sig in sorted(glob.glob(os.path.join(stage, "*.json"))):
                finalize(sig, inbox, ctx)
                if a.text_convert:  # keep the tab's coverage current: what this session showed so far
                    convert_session_log(stage, a.text_convert, ctx["root"])
            if os.path.exists(err):
                print("Lua error (capture may have stopped):", open(err, encoding="utf-8").read().strip(), flush=True)
                os.remove(err)
            if done:
                break
            time.sleep(0.3)
    finally:
        if p.poll() is None:
            emu.kill_tree(p)
        if cleanup:
            cleanup()
        if a.text_convert:
            err = convert_session_log(stage, a.text_convert, ctx["root"])
            if err:
                print(f"session coverage not converted: {err}", flush=True)
        set_playing(inbox, None)  # last: every report is filed, so watch can release them
    print(f"session over. Save: {kept}" if kept and os.path.exists(kept) else "session over")
    return 0


def cmd_retext(a):
    """Name the strings again: after adding a converter (reports filed before it keep their raw.txt), fixing one, or
    rebuilding strings.tsv. Without N: every report, and every session's coverage log when there is a converter."""
    inbox = os.path.abspath(a.inbox)
    rs = [load_report(inbox, a.n)] if a.n else reports(inbox)
    for r in rs:
        d = report_dir(inbox, r["n"])
        spec = a.text_convert or r.get("text_convert")
        cwd = os.getcwd() if a.text_convert else (r.get("root") or os.getcwd())
        note = ""
        if spec and os.path.exists(os.path.join(d, "raw.txt")):
            k, err = convert_report_text(d, spec, cwd, r["frame"])
            note = f"  ({err})" if err else f"  ({k} keys from raw events)"
            if not err:
                r["text_convert"], r["root"] = spec, cwd
        strings = a.strings or r.get("strings")
        if strings and os.path.exists(strings):
            r["strings"] = os.path.abspath(strings)
            table = load_strings(strings, r.get("mask", NOMASK))
            r["text"] = resolve_text([os.path.join(d, "text.txt"), os.path.join(d, "text.conv.txt")], table,
                                     r["frame"], r.get("script_dir") or "script", r.get("mask", NOMASK))
        else:
            note += "  (no strings.tsv: --strings)"
        save_report(inbox, r)
        print(summary(r) + note)
    if a.text_convert and not a.n:
        for stage in sorted(glob.glob(os.path.join(inbox, "_incoming", "*", ""))):
            err = convert_session_log(stage, a.text_convert, os.getcwd())
            print(f"coverage {os.path.basename(os.path.dirname(stage))}: {err or 'converted'}")
    return 0


def user_events(r):
    """(key, line) per thing the agent must act on: the report itself, then each entry the user made in the Orca
    tab (still wrong, verified, note edited, box drawn)."""
    yield (r["n"], -1), "REPORT " + summary(r)
    for i, h in enumerate(r.get("history") or []):
        if h.get("by") == "user":
            edit = (h.get("note") or "").startswith(("note: ", "box ", "box cleared"))  # status unchanged by these
            what = "USER" if edit else {"open": "REOPENED", "verified": "VERIFIED"}.get(h["status"], "USER")
            rule = f"  RULE: the user wants this game-wide (humanqa.py rule {r['n']})" if h.get("rule") else ""
            yield (r["n"], i), f"{what} {r['n']:03d} [{r['status']}] {h.get('note') or ''}".rstrip() + rule


def cmd_watch(a):
    inbox = os.path.abspath(a.inbox)
    seen = set() if a.all else {k for r in reports(inbox) if not noting(r) for k, _ in user_events(r)}
    print(f"watching {inbox}", flush=True)
    held = False
    while True:
        hold = load_prefs(inbox)["fix_when"] == "after" and playing(inbox)
        if hold and not held:
            print("HOLDING: the user is playing and wants fixes after the session (fix_when=after): reports are "
                  "listed when it ends. Don't fix or rebuild meanwhile.", flush=True)
        held_before, held = held, bool(hold)
        if hold:
            time.sleep(1)
            continue
        out = []
        for r in reports(inbox):
            if noting(r):  # picked up on a later pass, with its note
                continue
            for key, line in user_events(r):
                if key not in seen:
                    seen.add(key)
                    if key[1] >= 0 or r["status"] == "open":
                        out.append(f"{line}  dir {report_dir(inbox, r['n'])}")
        if held_before:
            print(f"SESSION ENDED: {len(out)} new item(s) to work through now", flush=True)
        for line in out:
            print(line, flush=True)
        time.sleep(1)


def cmd_fix_when(a):
    inbox = os.path.abspath(a.inbox)
    p = save_prefs(inbox, fix_when=a.when) if a.when else load_prefs(inbox)
    live = playing(inbox)
    print(p["fix_when"] + (f"  (playing {os.path.basename(live['rom'])} now)" if live else ""))
    return 0


def cmd_list(a):
    rs = [r for r in reports(os.path.abspath(a.inbox)) if not a.open or r["status"] == "open"]
    for r in rs:
        print(summary(r))
    if not rs:
        print("no reports")
    return 0


def cmd_show(a):
    inbox = os.path.abspath(a.inbox)
    r = load_report(inbox, a.n)
    d = report_dir(inbox, a.n)
    print(summary(r))
    print(f"dir      {d}\nbuild    {r['rom']} ({r['rom_sha1'][:12]})\nframe    {r['frame']} "
          f"(rewind {r.get('rewind_frame')})\nshot     {os.path.join(d, 'shot.png')}")
    for t in r.get("text") or []:
        print(f"  text {t['id']}  @{t['addr']}  {t['frames_before']} frames before the press")
        for row in t["rows"]:
            print("      " + "  |  ".join(f"{k}: {v}" for k, v in row.items() if v))
    if not r.get("text"):
        print("  no string ids (no strings.tsv hit): read the shot and search the script")
    if r.get("box"):
        x, y, w, h = r["box"]
        print(f"  the player boxed x={x} y={y} w={w} h={h} (frame pixels): sheet.py --crop {x},{y},{w},{h}")
    for p in r.get("repros") or []:
        print(f"  repro {p['at']}  {os.path.basename(p['rom'])}  {p['verdict']}  {p['compare']}")
    for h in r.get("history") or []:
        print(f"  {h['at']}  {h.get('by', 'agent'):5} {h['status']:8} {h.get('note', '')}")
    return 0


def rewind_card(d):
    """PS2: the memory card as it was at the rewind state. With any other, PCSX2 pulls the card out for a second."""
    card = os.path.join(d, REWIND_CARD)
    return ["--sav", card] if os.path.exists(card) else []


def replay_flags(r, exe=None, probe=True):
    """emu.py flags that replay a report the way it was captured: its hooks and vars, the PS1 debugger when read
    hooks were on, and (Mesen) the textcover probe so the replay's log lists the text read."""
    out = ["--emu", exe] if exe else []
    if probe and r.get("ranges") and not r.get("hooks") and r.get("system", "snes") in ("snes", "gba"):
        out += ["--script", os.path.join(HERE, "lua", "probes", "textcover.lua"), "--var", f"RANGES='{r['ranges']}'"]
    for h in r.get("hooks") or []:
        out += ["--script", h]
    for v in r.get("vars") or []:
        out += ["--var", v]
    if r.get("debugger") or (r.get("system") == "psx" and r.get("hooks")):
        out += ["--debugger"]
    return out


def cmd_repro(a):
    inbox = os.path.abspath(a.inbox)
    r = load_report(inbox, a.n)
    d = report_dir(inbox, a.n)
    rw, route = state_file(d, "rewind"), os.path.join(d, "route.txt")
    if not rw:
        sys.exit(f"report {a.n} has no rewind state (filed in the first seconds of the session)")
    rom = os.path.abspath(a.rom or r["rom"])
    digest = sha1(rom)
    same = digest == r["rom_sha1"]
    out = os.path.join(d, "repro", ("orig" if same else os.path.splitext(os.path.basename(rom))[0]))
    argv = [rom, "--out", out, "--state-in", rw, "--route", route] + rewind_card(d) + replay_flags(r, a.emu)
    changed = emulator_changed(r, emulator_id(r.get("system", "snes"), emulator_exe(r.get("system", "snes"), a.emu)))
    if changed:
        print(changed, flush=True)
    rc = emu.main(argv)
    final, shot = os.path.join(out, "final.png"), os.path.join(d, "shot.png")
    if rc != 0 or not os.path.exists(final):
        print(f"repro run failed (exit {rc}): see {out}")
        return rc or 1
    a_img, b_img = sheet.read_png(shot), sheet.read_png(final)
    diff = sheet.diff(a_img, b_img)
    cmp_png = os.path.join(out, "compare.png")
    w, h, _, rows = sheet.side(a_img, b_img)
    sheet.write_png(cmp_png, w, h, rows)
    if same:
        verdict = "exact" if diff == 0 else f"drifted ({diff:.1%} of pixels differ: the route may not replay this scene)"
        print(f"repro on the reported build: {verdict}")
    else:
        verdict = f"{diff:.1%} of pixels differ"
        print(f"new build: {verdict} from the reported frame (expected where the fix shows). "
              "Stale-state risk: a state from the old build can keep its text pointers; garbled text here is not "
              "proof the fix failed")
    print(f"compare  {cmp_png}  (left: what the player saw, right: this build)")
    r = load_report(inbox, a.n)  # re-read: the Orca tab may have written meanwhile
    r.setdefault("repros", []).append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "rom": rom, "sha1": digest,
                                       "same": same, "diff": diff, "verdict": verdict,
                                       "compare": os.path.relpath(cmp_png, d).replace("\\", "/")})
    save_report(inbox, r)
    return 0


def snapshot_accepted(inbox, r):
    """On verify: keep the frame the user accepted (the newest repro, on a fix build if any) as NNN/accepted.png.
    regress replays the report on later builds against it. Without a repro there is nothing to hold a build to."""
    reps = r.get("repros") or []
    p = next((x for x in reversed(reps) if not x["same"]), reps[-1] if reps else None)
    d = report_dir(inbox, r["n"])
    final = p and os.path.join(d, os.path.dirname(p["compare"]), "final.png")
    if not final or not os.path.exists(final):
        r.pop("accepted", None)
        return None
    shutil.copy(final, os.path.join(d, "accepted.png"))
    r["accepted"] = {"rom": p["rom"], "sha1": p["sha1"], "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    return r["accepted"]


def cmd_regress(a):
    """Replay every verified report with an accepted frame on a build; exit 1 when any frame changed."""
    inbox = os.path.abspath(a.inbox)
    rom = os.path.abspath(a.rom)
    cases = [r for r in reports(inbox) if r["status"] == "verified" and r.get("accepted")
             and state_file(report_dir(inbox, r["n"]), "rewind")]
    skipped = [r["n"] for r in reports(inbox) if r["status"] == "verified" and r["n"] not in {c["n"] for c in cases}]
    changed, failed = [], []
    for r in cases:
        d = report_dir(inbox, r["n"])
        out = os.path.join(d, "regress", os.path.splitext(os.path.basename(rom))[0])
        argv = [rom, "--out", out, "--state-in", state_file(d, "rewind"), "--route", os.path.join(d, "route.txt")]
        sysname = r.get("system", "snes")
        note = emulator_changed(r, emulator_id(sysname, emulator_exe(sysname, a.emu)))
        if note:
            print(note, flush=True)
        rc = emu.main(argv + rewind_card(d) + replay_flags(r, a.emu, probe=False))
        final = os.path.join(out, "final.png")
        if rc != 0 or not os.path.exists(final):
            failed.append(r["n"])
            print(f"REGRESS {r['n']:03d} run failed (exit {rc}): {out}")
            continue
        acc = sheet.read_png(os.path.join(d, "accepted.png"))
        now = sheet.read_png(final)
        diff = sheet.diff(acc, now)
        if diff:
            w, h, _, rows = sheet.side(acc, now)
            sheet.write_png(os.path.join(out, "compare.png"), w, h, rows)
            changed.append(r["n"])
            print(f"REGRESS {r['n']:03d} changed ({diff:.1%} of pixels) vs the frame accepted on "
                  f"{os.path.basename(r['accepted']['rom'])}: {os.path.join(out, 'compare.png')} (left: accepted)")
        else:
            print(f"REGRESS {r['n']:03d} same as accepted")
    if skipped:
        print(f"verified without an accepted frame (no repro before verify) or rewind state, not checked: {skipped}")
    print(f"{len(cases) - len(changed) - len(failed)}/{len(cases)} verified reports unchanged on {os.path.basename(rom)}")
    if changed:
        print("A change is not always a regression (other text in the frame edited since): read each compare.png; "
              "a real one goes back to open with humanqa.py status N open --note ...")
    return 1 if changed or failed else 0


# --- Preference learning: the user's wording notes become glossary rules that later batches are checked against ---
# A note "reads" as wording feedback on these words; the agent reads every candidate and decides (rule or --none).
WORDING = re.compile(r"\b(awkward|stiff|clunky|wordy|wording|words?|phras\w*|sounds?|reads?|tone|formal|casual|"
                     r"polite|rude|calls?|called|names?|say|says|should be|instead|rather|prefer|don'?t use|never|"
                     r"always|literal|unnatural|robotic|old[- ]fashioned|archaic|slang|voice|register|weird|cringe)\b"
                     r"|->|→|\"[^\"]+\"|“[^”]+”", re.I)
PHRASING = "## Phrasing (from play)"
PHRASING_TABLE = ("Enforced on every English line by `tools/batches.py check` (Avoid column) and "
                  "`humanqa.py rulings --check`. Separate alternate forms with `/`.\n\n"
                  "| Avoid | Prefer | why | from |\n|---|---|---|---|")


def feedback(r):
    """(key, text, rule_asked) per thing the user wrote about this report: the note as it stands (its key changes
    when they edit it), then each still-wrong / verify / reopen reason from the tab."""
    if r.get("note"):
        yield "note:" + hashlib.sha1(r["note"].encode("utf-8")).hexdigest()[:10], r["note"], bool(r.get("note_rule"))
    for i, h in enumerate(r.get("history") or []):
        if h.get("by") == "user" and h.get("note") and not h["note"].startswith(("note: ", "box ")):
            yield f"h{i}", h["note"], bool(h.get("rule"))


def candidates(r):
    """The user's feedback on r that reads as a wording preference (or they asked for a rule) and has no ruling."""
    done = {k for x in r.get("rulings") or [] for k in x.get("keys", [])}
    return [(k, t, ask) for k, t, ask in feedback(r) if k not in done and (ask or WORDING.search(t))]


def _cell(s):
    return " ".join(str(s or "").replace("|", "/").split())


def _insert_section(text, head, body, before=("## Decisions from earlier batches",)):
    """Add '## head' + body before the first of `before` sections, else at the end."""
    block = f"{head}\n{body}\n\n"
    for b in before:
        i = text.find("\n" + b)
        if i >= 0:
            return text[:i + 1] + block + text[i + 1:]
    return text.rstrip("\n") + "\n\n" + block


def _section_end(lines, start):
    """Index after the last non-blank line of the section starting at lines[start]."""
    end = start + 1
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            break
        if lines[j].strip():
            end = j + 1
    return end


def add_phrasing(gloss, avoid, prefer, why, src):
    text = open(gloss, encoding="utf-8").read() if os.path.exists(gloss) else ""
    if PHRASING not in text:
        text = _insert_section(text, PHRASING, PHRASING_TABLE)
    lines = text.split("\n")
    start = lines.index(PHRASING)
    end = _section_end(lines, start)
    lines.insert(end, f"| {_cell(avoid)} | {_cell(prefer)} | {_cell(why)} | {_cell(src)} |")
    open(gloss, "w", encoding="utf-8", newline="\n").write("\n".join(lines))


def add_style_rule(gloss, rule):
    text = open(gloss, encoding="utf-8").read() if os.path.exists(gloss) else ""
    if "\n## Style rules" not in "\n" + text:
        text = _insert_section(text, "## Style rules", "", before=("## Characters", "## Decisions from earlier batches"))
    lines = text.split("\n")
    start = lines.index("## Style rules")
    end = start + 1  # after the section's last bullet (its table intro paragraph stays below)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            break
        if lines[j].startswith(("- ", "  ")):
            end = j + 1
    lines.insert(end, f"- {rule}")
    open(gloss, "w", encoding="utf-8", newline="\n").write("\n".join(lines))


def add_decision(path, entry):
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else "# Decisions\n"
    head = "## Wording rulings from human QA"
    if head not in text:
        text = text.rstrip("\n") + f"\n\n{head}\n"
    lines = text.rstrip("\n").split("\n")
    lines.insert(_section_end(lines, lines.index(head)), f"- {entry}")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")


def phrasing_rules(gloss):
    """[(avoid forms, prefer, why, from)] from glossary.md's Phrasing table."""
    out, inside = [], False
    if not os.path.exists(gloss):
        return out
    for line in open(gloss, encoding="utf-8").read().splitlines():
        if line.startswith("## "):
            inside = line.strip() == PHRASING
        elif inside and line.startswith("|"):
            c = [x.strip() for x in line.strip().strip("|").split("|")] + ["", "", ""]
            if c[0] and c[0] != "Avoid" and not set(c[0]) <= set("-: "):
                out.append(([f.strip() for f in c[0].split("/") if f.strip()], c[1], c[2], c[3]))
    return out


def phrase_hit(form, en):
    return re.search(rf"(?<!\w){re.escape(form)}(?!\w)", en, re.I)


def cmd_rulings(a):
    if a.check:
        rules = phrasing_rules(a.glossary)
        if not rules:
            print(f"no Phrasing rules in {a.glossary}")
            return 0
        hits = 0
        for sid, row in iter_script_rows(a.script_dir):
            en = en_of(row)
            for forms, prefer, _, src in rules:
                for f in forms:
                    if en and phrase_hit(f, en):
                        hits += 1
                        print(f"{row['_file']}  {sid}  avoid {f!r}" + (f" (prefer {prefer!r})" if prefer else "")
                              + (f" [{src}]" if src else "") + f"\n    {en[:160]}")
        print(f"{hits} line(s) break a Phrasing rule" if hits else f"clean: {len(rules)} Phrasing rule(s)")
        return 1 if hits else 0
    inbox = os.path.abspath(a.inbox)
    n = 0
    for r in reports(inbox):
        cs = candidates(r)
        if not cs:
            continue
        n += 1
        print(f"{r['n']:03d} [{r['status']}]")
        for _, t, ask in cs:
            print(f"  user: {t!r}" + ("   <- asked to apply this game-wide" if ask else ""))
        top = (r.get("text") or [None])[0]
        if top:
            then = en_of((top.get("rows") or [{}])[0])
            now_rows = script_rows(r.get("script_dir") or a.script_dir, {top["id"]}).get(top["id"]) or [{}]
            now = en_of(now_rows[0])
            print(f"  {top['id']}  then: {then!r}" + (f"\n  {' ' * len(top['id'])}  now:  {now!r}" if now != then else
                                                     "  (unchanged)"))
        for f in r.get("repros") or []:
            if not f["same"]:
                print(f"  fix compare: {os.path.join(report_dir(inbox, r['n']), f['compare'])}")
                break
    if not n:
        print("no wording feedback without a ruling")
    else:
        print("\nPer report: humanqa.py rule N \"the general rule\" [--avoid PHRASE --prefer PHRASE], or "
              "rule N --none when it was a one-off fix. A name goes in the glossary's tables by hand (then --none).")
    return 0


def cmd_rule(a):
    inbox = os.path.abspath(a.inbox)
    r = load_report(inbox, a.n)
    cs = candidates(r)
    keys = [k for k, _, _ in cs] or [k for k, _, _ in feedback(r)]
    said = "; ".join(f"“{t}”" for _, t, _ in cs) or "; ".join(f"“{t}”" for _, t, _ in feedback(r)) or "(no note)"
    entry = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "keys": keys}
    if a.none:
        entry["none"] = True
        r.setdefault("rulings", []).append(entry)
        save_report(inbox, r)
        print(f"{a.n:03d}: no general rule (one-off fix)")
        return 0
    if not (a.rule or a.avoid):
        sys.exit("rule N needs the rule text, --avoid PHRASE, or --none")
    if a.prefer and not a.avoid:
        sys.exit("--prefer goes with --avoid")
    src = f"human QA {a.n:03d}, {time.strftime('%Y-%m-%d')}"
    if a.avoid:
        add_phrasing(a.glossary, a.avoid, a.prefer, a.rule or "", src)
    else:
        add_style_rule(a.glossary, f"{a.rule} ({src})")
    what = a.rule or ""
    if a.avoid:
        what = (what.rstrip(". ") + ". " if what else "") + f"Avoid “{a.avoid}”" + (f", prefer “{a.prefer}”" if a.prefer else "")
    what = what.strip()
    what += "" if what.endswith((".", "!", "?")) else "."
    add_decision(a.decisions, f"{time.strftime('%Y-%m-%d')} human QA {a.n:03d}: the user said {said}. Ruling: "
                              f"{what} In {os.path.basename(a.glossary)} "
                              f"({'Phrasing table' if a.avoid else 'Style rules'}).")
    entry.update(rule=a.rule or "", avoid=a.avoid or "", prefer=a.prefer or "")
    r.setdefault("rulings", []).append(entry)
    add_history(r, None, "ruling recorded: " + what.strip())
    save_report(inbox, r)
    print(f"{a.n:03d}: ruling in {a.glossary} and {a.decisions}")
    if a.avoid:  # what the rule catches in the script as it stands
        hits = [(sid, row) for sid, row in iter_script_rows(a.script_dir)
                if any(phrase_hit(f.strip(), en_of(row)) for f in a.avoid.split("/") if f.strip())]
        for sid, row in hits[:20]:
            print(f"  still in the script: {row['_file']}  {sid}  {en_of(row)[:120]}")
        print(f"  {len(hits)} line(s) to fix: humanqa.py rulings --check" if hits else "  no line in the script uses it")
    return 0


def cmd_status(a):
    inbox = os.path.abspath(a.inbox)
    r = load_report(inbox, a.n)
    add_history(r, a.status, a.note, by=a.by)
    if a.status == "verified":
        snapshot_accepted(inbox, r)
    save_report(inbox, r)
    print(summary(r))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inbox", default="work/qa/human")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("play")
    p.add_argument("rom")
    p.add_argument("--strings", help="id<TAB>hex address per string (build/strings.tsv)")
    p.add_argument("--ranges", help="text ROM ranges to hook, 'C3AA38-C3BE32 ...' (default: from --strings)")
    p.add_argument("--hook", action="append", help="project Lua text hook logging 'TEXT <hex>', or raw events for "
                   "--text-convert (repeatable)")
    p.add_argument("--text-convert", help="the project's converter from the hook's raw lines to strings.tsv keys: "
                   "FILE.py:FUNCTION (called f(in_dir, out_dir)) or a command with {in} {out}")
    p.add_argument("--var", action="append", help="NAME=LUA global for the hooks, as emu.py --var (repeatable)")
    p.add_argument("--script-dir", default="script", help="where to look up string ids (default script/)")
    p.add_argument("--mask", type=lambda v: int(v, 0), default=NOMASK,
                   help="AND on both sides, as textcover.py --mask (SNES bank mirrors: 0x7FFFFF)")
    p.add_argument("--sav", help="battery save to start from (a copy is used)")
    p.add_argument("--state", help="savestate to start from (.mss Mesen, .sstate PCSX-Redux, "
                   ".dst DeSmuME fork, .p2s PCSX2)")
    p.add_argument("--report", type=int, help="start from report N's rewind state (check a fix in place)")
    p.add_argument("--hotkey", default="PageDown", help="report key (default PageDown): a Mesen key name; DeSmuME's input.get "
                   "name; PCSX: PageDown, Insert, Home, Pause, F1-F12 or an SDL scancode; "
                   "PCSX2: its own key names. Emulators bind most F-keys")
    p.add_argument("--no-prompt", action="store_true", help="file reports without asking for a note")
    p.add_argument("--emu")
    p.add_argument("--inbox", default=argparse.SUPPRESS)
    w = sub.add_parser("watch")
    w.add_argument("--all", action="store_true", help="also print open reports filed before the watch started")
    w.add_argument("--inbox", default=argparse.SUPPRESS)
    li = sub.add_parser("list")
    li.add_argument("--open", action="store_true")
    li.add_argument("--inbox", default=argparse.SUPPRESS)
    s = sub.add_parser("show")
    s.add_argument("n", type=int)
    s.add_argument("--inbox", default=argparse.SUPPRESS)
    rp = sub.add_parser("repro")
    rp.add_argument("n", type=int)
    rp.add_argument("--rom", help="build to replay on (default: the reported build)")
    rp.add_argument("--emu")
    rp.add_argument("--inbox", default=argparse.SUPPRESS)
    st = sub.add_parser("status")
    st.add_argument("n", type=int)
    st.add_argument("status", choices=STATUSES)
    st.add_argument("--note")
    st.add_argument("--by", default="agent", choices=("agent", "user"))
    st.add_argument("--inbox", default=argparse.SUPPRESS)
    rg = sub.add_parser("regress", help="replay verified reports on a build, compare with the accepted frames")
    rg.add_argument("--rom", required=True)
    rg.add_argument("--emu")
    rg.add_argument("--inbox", default=argparse.SUPPRESS)
    rt = sub.add_parser("retext", help="name the strings again (new converter, fixed converter, rebuilt strings.tsv)")
    rt.add_argument("n", type=int, nargs="?")
    rt.add_argument("--text-convert", help="as play --text-convert (default: the one each report was filed with)")
    rt.add_argument("--strings", help="strings.tsv (default: the report's)")
    rt.add_argument("--inbox", default=argparse.SUPPRESS)
    fw = sub.add_parser("fix-when", help="when the agent fixes reports: live (as they come) or after (the session)")
    fw.add_argument("when", nargs="?", choices=FIX_WHEN, help="set it (default: print it)")
    fw.add_argument("--inbox", default=argparse.SUPPRESS)
    for name, hlp in (("rulings", "the user's wording notes with no ruling yet; --check: script lines that break one"),
                      ("rule", "record a report's wording note as a glossary rule (Phrasing table or Style rules)")):
        x = sub.add_parser(name, help=hlp)
        if name == "rule":
            x.add_argument("n", type=int)
            x.add_argument("rule", nargs="?", help="the general rule, in a sentence")
            x.add_argument("--avoid", help="phrase no English line may use (alternates with /): checked")
            x.add_argument("--prefer", help="what to write instead")
            x.add_argument("--none", action="store_true", help="a one-off fix, no general rule")
            x.add_argument("--decisions", default=os.path.join("docs", "decisions.md"))
        else:
            x.add_argument("--check", action="store_true", help="script lines using a Phrasing Avoid form: exit 1")
        x.add_argument("--glossary", default="glossary.md")
        x.add_argument("--script-dir", default="script")
        x.add_argument("--inbox", default=argparse.SUPPRESS)
    sv = sub.add_parser("serve", help="the Orca tab: report feed, before/after, accept or send back, play sessions")
    sv.add_argument("--rom", help="default build for 'Start session' (default: newest build/*.sfc)")
    sv.add_argument("--port", type=int, default=8787)
    sv.add_argument("--strings", help="strings.tsv for the coverage panel (default: build/strings.tsv)")
    sv.add_argument("--mask", type=lambda v: int(v, 0), default=NOMASK, help="as textcover.py --mask")
    sv.add_argument("--orca", action="store_true", help="open it in an Orca browser tab, split right")
    sv.add_argument("--play-arg", action="append", default=[],
                    help="extra play flag for sessions started from the tab, e.g. --play-arg=--strings=build/strings.tsv")
    sv.add_argument("--inbox", default=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    for k in ("rom", "strings", "sav", "state", "emu", "inbox"):
        if getattr(a, k, None):
            setattr(a, k, emu.winpath(getattr(a, k)))
    if a.cmd == "serve":
        import humanqa_ui
        return humanqa_ui.serve(a)
    return {"play": cmd_play, "watch": cmd_watch, "list": cmd_list, "show": cmd_show, "repro": cmd_repro,
            "status": cmd_status, "regress": cmd_regress, "rulings": cmd_rulings, "rule": cmd_rule, "retext": cmd_retext,
            "fix-when": cmd_fix_when}[a.cmd](a)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
