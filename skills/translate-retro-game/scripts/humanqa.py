"""Human QA: a person plays a build in the Mesen window and presses a key on each problem; an agent fixes them.

    python -X utf8 humanqa.py play ROM [--strings build/strings.tsv] [--ranges C3AA38-C3BE32] [--mask 0x7FFFFF]
                                       [--hook F.lua].. [--var NAME=LUA].. [--script-dir script]
                                       [--inbox work/qa/human] [--sav F.srm] [--state F.mss | --report N]
                                       [--hotkey Insert] [--no-prompt] [--emu EXE]
    python -X utf8 humanqa.py watch [--all]            one line per new report, for the agent (run under Monitor)
    python -X utf8 humanqa.py list [--open]
    python -X utf8 humanqa.py show N
    python -X utf8 humanqa.py repro N [--rom NEW.sfc]  replay the report headless; compare with what the player saw
    python -X utf8 humanqa.py status N open|fixing|fixed|verified|wontfix|dup [--note TEXT] [--by agent|user]
    python -X utf8 humanqa.py regress --rom NEW.sfc  verified reports replayed on a build vs their accepted frames
    python -X utf8 humanqa.py serve [--orca] [--strings build/strings.tsv] [--rom BUILD] [--port 8765] [--play-arg=--strings=build/strings.tsv]..
                                    the Orca tab (humanqa_ui.py): sessions, report feed, before/after, accept or
                                    send back; each user action lands in history (by=user) and watch prints it

play (SNES, MesenCE or Mesen2): opens the Mesen window with lua/humanqa.lua running. On HOTKEY (default Insert:
Mesen binds every F-key) a small window shows the captured frame and asks what is wrong; Enter files it, Esc files
it with no note, Discard drops it. Each report lands in INBOX/NNN/:
  shot.png      the frame at the press
  now.mss       savestate at the press;  rewind.mss  one from 2-10 s earlier
  route.txt     inputs from rewind.mss to the press: emu.py --state-in rewind.mss --route route.txt replays it
  sram.srm      battery save at the press (works on any build; a state can hold the old build's text pointers)
  text.txt      text addresses the game read in the last minute, newest first (raw)
  report.json   note, build sha1, status, and "text": the strings.tsv ids read last, newest first, with their
                script rows (any script/*.tsv|csv row whose id column matches)
Text ids need strings.tsv (id<TAB>hex address, textcover.py's format): --ranges defaults to the address clusters it
lists. Compressed or RAM-buffered text, or keys that aren't CPU addresses: pass the project's text hook with --hook
(its globals with --var; no ranges are derived then); any "TEXT <hex>" it logs (or L.text(id) it calls) counts. The run's own Mesen copy keeps your key mappings (from the project Mesen's
settings.json) and pauses while the note window has focus. Keep Mesen's script window open: closing it stops capture.
Session battery save is kept as INBOX/_run/<session>/<rom>.srm: continue with --sav.
"""
import argparse, csv, glob, hashlib, json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import emu  # noqa: E402
import sheet  # noqa: E402

PARTS = {".mraw": "shot.mraw", ".png": "shot.png",".now.mss": "now.mss", ".rewind.mss": "rewind.mss", ".route.txt": "route.txt",
         ".text.txt": "text.txt", ".srm": "sram.srm"}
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
            if len(r) > col and r[col] in ids:
                row = {head[i] if i < len(head) and head[i] else f"c{i}": v for i, v in enumerate(r)}
                row["_file"] = os.path.relpath(path).replace("\\", "/")
                found.setdefault(r[col], []).append(row)
    for path in sorted(glob.glob(os.path.join(script_dir, "**", "*.json"), recursive=True)):
        try:
            doc = json.load(open(path, encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        stack = [doc]
        while stack:  # any object with an "id" in ids, at any depth
            o = stack.pop()
            if isinstance(o, dict):
                if o.get("id") in ids:
                    row = {k: v for k, v in o.items() if isinstance(v, (str, int, float))}
                    row["_file"] = os.path.relpath(path).replace("\\", "/")
                    found.setdefault(o["id"], []).append(row)
                stack.extend(o.values())
            elif isinstance(o, list):
                stack.extend(o)
    return found


def resolve_text(text_file, strings, frame, script_dir, mask=NOMASK, limit=8):
    """Newest-first strings.tsv ids among the addresses the game read, with frames before the press."""
    hits, seen = [], set()
    if os.path.exists(text_file):
        for line in open(text_file, encoding="utf-8"):
            p = line.split()
            if len(p) < 3 or p[0] != "TEXT":
                continue
            sid = strings.get(int(p[1], 16) & mask)
            if sid and sid not in seen:
                seen.add(sid)
                hits.append({"id": sid, "addr": p[1], "frames_before": frame - int(p[2][1:])})
                if len(hits) >= limit:
                    break
    rows = script_rows(script_dir, {h["id"] for h in hits})
    for h in hits:
        h["rows"] = rows.get(h["id"], [])
    return hits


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
            if title.value.startswith("Mesen"):  # the game window, not the script window
                found.append(hwnd)
        return True
    end = time.time() + timeout
    while time.time() < end and not found:
        u.EnumWindows(each, 0)
        if not found:
            time.sleep(0.5)
    if not found:
        return False
    hwnd = found[0]
    u.keybd_event(0x12, 0, 0, 0)  # VK_MENU down/up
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
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)
    for _ in range(20):  # Windows refuses the replace while a reader has the file open
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, path)


def add_history(rep, status=None, note="", by="agent", **extra):
    """status None keeps the current one (a note, a box). by: agent (CLI) or user (the Orca tab)."""
    if status:
        rep["status"] = status
    rep.setdefault("history", []).append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "status": rep["status"],
                                          "note": note or "", "by": by, **extra})


def summary(rep):
    t = rep.get("text") or []
    likely = ""
    if t:
        row = (t[0].get("rows") or [{}])[0]
        en = next((v for k, v in row.items() if k.lower() in ("en", "english", "text_en", "tl")), "")
        likely = f"  likely {t[0]['id']}" + (f" {en[:60]!r}" if en else "")
    return f"{rep['n']:03d} [{rep['status']}] {rep.get('note') or '(no note)'}{likely}"


def finalize(signal, inbox, ctx):
    """Move one Lua report out of the staging dir into INBOX/NNN with its PNG, note and resolved text."""
    meta = json.load(open(signal, encoding="utf-8"))
    stage, rid = os.path.dirname(signal), meta["id"]
    nums = [int(os.path.basename(d)[:3]) for d in glob.glob(os.path.join(inbox, "[0-9][0-9][0-9]*"))]
    n = max(nums, default=0) + 1
    dest = report_dir(inbox, n)
    os.makedirs(dest)
    for suffix, name in PARTS.items():
        src = os.path.join(stage, rid + suffix)
        if os.path.exists(src):
            shutil.move(src, os.path.join(dest, name))
    os.remove(signal)
    shot = os.path.join(dest, "shot.png")
    if os.path.exists(os.path.join(dest, "shot.mraw")):
        emu.to_png(os.path.join(dest, "shot.mraw"))
    note, keep = ("", True) if ctx["no_prompt"] else ask_note(n, shot)
    if not keep or note.lower() == "x":
        shutil.rmtree(dest)
        print(f"report {n:03d} discarded", flush=True)
        return None
    rep = {"n": n, "id": rid, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "note": note, "status": "open",
           "rom": ctx["rom"], "rom_sha1": ctx["rom_sha1"], "strings": ctx["strings"], "ranges": ctx["ranges"],
           "hooks": ctx["hooks"], "vars": ctx.get("vars", []), "mask": ctx["mask"],
           "script_dir": os.path.abspath(ctx["script_dir"]), "frame": meta["frame"], "rewind_frame": meta.get("rewind_frame"),
           "text": resolve_text(os.path.join(dest, "text.txt"), ctx["table"], meta["frame"], ctx["script_dir"],
                                ctx["mask"]),
           "history": []}
    save_report(inbox, rep)
    with open(os.path.join(inbox, "inbox.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"n": n, "note": note, "dir": dest.replace("\\", "/")}, ensure_ascii=False) + "\n")
    print("REPORT " + summary(rep), flush=True)
    return rep


def cmd_play(a):
    rom = os.path.abspath(a.rom)
    if os.path.splitext(rom)[1].lower() not in (".sfc", ".smc"):
        sys.exit("humanqa play: SNES (.sfc/.smc) on Mesen only for now")
    src_exe = os.path.abspath(a.emu) if a.emu else emu.find_emu("snes")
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
    ranges = a.ranges or (None if a.hook else ranges_for(table))
    if not ranges and not a.hook:
        print("warning: no --strings/--ranges/--hook: reports carry screenshot, states and route, no string ids",
              file=sys.stderr)
    state = a.state
    sav = a.sav
    if a.report:
        r = report_dir(inbox, a.report)
        state = state or next((p for p in (os.path.join(r, "rewind.mss"), os.path.join(r, "now.mss"))
                               if os.path.exists(p)), None)
        rep = load_report(inbox, a.report)
        if rep.get("rom_sha1") and rep["rom_sha1"] != sha1(rom):
            print(f"note: report {a.report} was filed on another build; its state can show stale text. If the "
                  f"screen looks garbled, restart with --sav {os.path.join(r, 'sram.srm')} instead", file=sys.stderr)
    g = {"OUT": stage.replace("\\", "/") + "/", "ROOT": os.getcwd().replace("\\", "/") + "/",
         "ERRFILE": os.path.join(stage, "lua_error.txt").replace("\\", "/"), "SYSTEM": "snes", "LIVE": True,
         "SESSION": session, "HOTKEY": a.hotkey, "QA_RANGES": ranges or None,
         "MESEN_HOME": os.path.dirname(src_exe).replace("\\", "/") + "/"}
    if state:
        g["STATE_IN"] = emu.mesen_state(src_exe, os.path.abspath(state), rundir).replace("\\", "/")
    head = "\n".join(f"{k} = {emu.lua_value(v)}" for k, v in g.items() if v is not None)
    for kv in a.var or []:  # globals for --hook scripts, raw Lua as emu.py --var
        name, sep, value = kv.partition("=")
        if not sep or name.strip() in g:
            sys.exit(f"--var {kv!r}: use NAME=LUA with a name humanqa doesn't set ({', '.join(g)})")
        head += f"\n{name.strip()} = {value}"
    parts = [head] + [open(os.path.join(HERE, "lua", n), encoding="utf-8").read()
                      for n in ("mesen_lib.lua", "humanqa.lua")]
    parts += [open(h, encoding="utf-8").read() for h in a.hook or []]
    lua = os.path.join(rundir, "humanqa_live.lua")
    with open(lua, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")
    exe, saves = emu.mesen_run(src_exe, rundir)
    cfg_path = os.path.join(os.path.dirname(exe), "settings.json")
    cfg = json.load(open(cfg_path, encoding="utf-8-sig"))
    cfg.setdefault("Preferences", {})["PauseWhenInBackground"] = True  # the game waits while you type the note
    sw = cfg.setdefault("Debug", {}).setdefault("ScriptWindow", {})
    sw.update(AutoStartScriptOnLoad=True, AutoRestartScriptAfterPowerCycle=True)
    json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), indent=2)
    stem = os.path.splitext(os.path.basename(rom))[0]
    srm = os.path.join(saves, stem + ".srm")
    if sav:
        shutil.copy(sav, srm)
    ctx = {"rom": rom, "rom_sha1": sha1(rom), "strings": a.strings and os.path.abspath(a.strings),
           "ranges": ranges, "hooks": [os.path.abspath(h) for h in a.hook or []], "vars": a.var or [], "table": table,
           "script_dir": a.script_dir, "no_prompt": a.no_prompt, "mask": a.mask}
    p = subprocess.Popen([exe, rom, lua])
    emu.kill_with_us(p.pid)
    print(f"playing {os.path.basename(rom)}: press {a.hotkey} in the game window to report. Reports: {inbox}",
          flush=True)
    time.sleep(1.5)  # the script window opens after the game window and takes focus; raise the game after it
    if not bring_to_front(p.pid) and os.name == "nt":
        print("could not raise the Mesen window: switch to it (the game waits while it's in the background)",
              flush=True)
    err = os.path.join(stage, "lua_error.txt")
    try:
        while True:
            done = p.poll() is not None
            for sig in sorted(glob.glob(os.path.join(stage, "*.json"))):
                finalize(sig, inbox, ctx)
            if os.path.exists(err):
                print("Lua error (capture stopped):", open(err, encoding="utf-8").read().strip(), flush=True)
                os.remove(err)
            if done:
                break
            time.sleep(0.3)
    finally:
        if p.poll() is None:
            emu.kill_tree(p)
        emu.mesen_cleanup(exe, srm, rundir)
    kept = os.path.join(rundir, os.path.basename(srm))
    print(f"session over. Battery save: {kept}" if os.path.exists(kept) else "session over")
    return 0


def user_events(r):
    """(key, line) per thing the agent must act on: the report itself, then each entry the user made in the Orca
    tab (still wrong, verified, note edited, box drawn)."""
    yield (r["n"], -1), "REPORT " + summary(r)
    for i, h in enumerate(r.get("history") or []):
        if h.get("by") == "user":
            what = {"open": "REOPENED", "verified": "VERIFIED"}.get(h["status"], "USER")
            yield (r["n"], i), f"{what} {r['n']:03d} [{r['status']}] {h.get('note') or ''}".rstrip()


def cmd_watch(a):
    inbox = os.path.abspath(a.inbox)
    seen = set() if a.all else {k for r in reports(inbox) for k, _ in user_events(r)}
    print(f"watching {inbox}", flush=True)
    while True:
        for r in reports(inbox):
            for key, line in user_events(r):
                if key not in seen:
                    seen.add(key)
                    if key[1] >= 0 or r["status"] == "open":
                        print(f"{line}  dir {report_dir(inbox, r['n'])}", flush=True)
        time.sleep(1)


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


def cmd_repro(a):
    inbox = os.path.abspath(a.inbox)
    r = load_report(inbox, a.n)
    d = report_dir(inbox, a.n)
    rw, route = os.path.join(d, "rewind.mss"), os.path.join(d, "route.txt")
    if not os.path.exists(rw):
        sys.exit(f"report {a.n} has no rewind state (filed in the first seconds of the session)")
    rom = os.path.abspath(a.rom or r["rom"])
    same = sha1(rom) == r["rom_sha1"]
    out = os.path.join(d, "repro", ("orig" if same else os.path.splitext(os.path.basename(rom))[0]))
    argv = [rom, "--out", out, "--state-in", rw, "--route", route]
    if a.emu:
        argv += ["--emu", a.emu]
    if r.get("ranges") and not r.get("hooks"):  # the replay's log.txt then lists the text read, like textcover
        argv += ["--script", os.path.join(HERE, "lua", "probes", "textcover.lua"), "--var", f"RANGES='{r['ranges']}'"]
    for h in r.get("hooks") or []:
        argv += ["--script", h]
    for v in r.get("vars") or []:
        argv += ["--var", v]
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
    r.setdefault("repros", []).append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "rom": rom, "sha1": sha1(rom),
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
    cases = [r for r in reports(inbox) if r["status"] == "verified" and r.get("accepted")]
    skipped = [r["n"] for r in reports(inbox) if r["status"] == "verified" and not r.get("accepted")]
    changed, failed = [], []
    for r in cases:
        d = report_dir(inbox, r["n"])
        out = os.path.join(d, "regress", os.path.splitext(os.path.basename(rom))[0])
        argv = [rom, "--out", out, "--state-in", os.path.join(d, "rewind.mss"), "--route", os.path.join(d, "route.txt")]
        for h in r.get("hooks") or []:
            argv += ["--script", h]
        for v in r.get("vars") or []:
            argv += ["--var", v]
        if a.emu:
            argv += ["--emu", a.emu]
        rc = emu.main(argv)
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
        print(f"verified without an accepted frame (no repro before verify), not checked: {skipped}")
    print(f"{len(cases) - len(changed) - len(failed)}/{len(cases)} verified reports unchanged on {os.path.basename(rom)}")
    if changed:
        print("A change is not always a regression (other text in the frame edited since): read each compare.png; "
              "a real one goes back to open with humanqa.py status N open --note ...")
    return 1 if changed or failed else 0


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
    p.add_argument("--hook", action="append", help="project Lua text hook logging 'TEXT <hex>' (repeatable)")
    p.add_argument("--var", action="append", help="NAME=LUA global for the hooks, as emu.py --var (repeatable)")
    p.add_argument("--script-dir", default="script", help="where to look up string ids (default script/)")
    p.add_argument("--mask", type=lambda v: int(v, 0), default=NOMASK,
                   help="AND on both sides, as textcover.py --mask (SNES bank mirrors: 0x7FFFFF)")
    p.add_argument("--sav", help="battery save to start from (a copy is used)")
    p.add_argument("--state", help="Mesen savestate to start from")
    p.add_argument("--report", type=int, help="start from report N's rewind state (check a fix in place)")
    p.add_argument("--hotkey", default="Insert", help="Mesen key name (default Insert)")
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
    sv = sub.add_parser("serve", help="the Orca tab: report feed, before/after, accept or send back, play sessions")
    sv.add_argument("--rom", help="default build for 'Start session' (default: newest build/*.sfc)")
    sv.add_argument("--port", type=int, default=8765)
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
            "status": cmd_status, "regress": cmd_regress}[a.cmd](a)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
