"""The Orca tab for humanqa.py (`humanqa.py serve`): a local page over the report inbox.

The page polls /api/state. The user accepts a fix or sends it back, edits the note, boxes the problem on the shot,
and starts play sessions (a build, or a report's rewind point on the newest build). Every user action lands in
report.json history with by=user, which `humanqa.py watch` prints for the agent. Binds 127.0.0.1 only.
"""
import collections, glob, json, os, re, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import emu  # noqa: E402
import humanqa as hq  # noqa: E402

BUILD_EXT = tuple(e for e in hq.SYSTEM_OF if e != ".bin")
FILE = re.compile(r"^(shot\.png|accepted\.png|(repro|regress)/[\w.-]+/(compare|final)\.png)$")


class Session:
    """At most one play session, started from the tab; its output is kept for the session log."""
    def __init__(self):
        self.proc, self.desc, self.log, self.lock = None, "", collections.deque(maxlen=200), threading.Lock()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, argv, desc):
        with self.lock:
            if self.running():
                return False
            self.log.clear()
            self.log.append("$ humanqa.py " + " ".join(argv))
            self.proc = subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(HERE, "humanqa.py"), *argv],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         encoding="utf-8", errors="replace")
            emu.kill_with_us(self.proc.pid)
            self.desc = desc
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
            return True

    def _read(self, proc):
        for line in proc.stdout:
            self.log.append(line.rstrip())
        proc.wait()
        self.log.append(f"(exited {proc.returncode})")

    def stop(self):
        with self.lock:
            if self.running():
                emu.kill_tree(self.proc)

    def state(self):
        return {"running": self.running(), "desc": self.desc, "log": list(self.log)[-40:]}


def builds():
    """Candidate builds for a session, newest first: ROMs and disc images under build/ (a disc's .cue, not its .bin)."""
    paths = [p for ext in BUILD_EXT for p in glob.glob(os.path.join("build", "**", "*" + ext), recursive=True)]
    return sorted((os.path.abspath(p) for p in paths), key=os.path.getmtime, reverse=True)


def play_argv(inbox, rom, extra, report=None):
    argv = ["--inbox", inbox, "play", rom, *extra]
    if report:  # replay the report's capture settings, so the new session names strings the same way
        argv += ["--report", str(report["n"])]
        if report.get("strings") and not any(a.startswith("--strings") for a in extra):
            argv += ["--strings", report["strings"]]
        for h in report.get("hooks") or []:
            argv += ["--hook", h]
        if report.get("text_convert") and not any(a.startswith("--text-convert") for a in extra):
            argv += ["--text-convert", report["text_convert"]]
        for v in report.get("vars") or []:
            argv += [f"--var={v}"]
        if report.get("ranges") and not report.get("hooks"):
            argv += ["--ranges", report["ranges"]]
        if report.get("mask") not in (None, hq.NOMASK):
            argv += ["--mask", hex(report["mask"])]
        if report.get("script_dir"):
            argv += ["--script-dir", report["script_dir"]]
    return argv


def check_build(report, default_rom):
    """The build to check a report's fix on: its newest repro on another build, else the newest build of the same
    system (a state never loads on another system's ROM), else the reported build."""
    for p in reversed(report.get("repros") or []):
        if not p["same"] and os.path.exists(p["rom"]):
            return p["rom"]
    system = hq.SYSTEM_OF.get(os.path.splitext(report["rom"])[1].lower())
    same = [p for p in ([default_rom] if default_rom else []) + builds()
            if hq.SYSTEM_OF.get(os.path.splitext(p)[1].lower()) == system]
    return same[0] if same else report["rom"]


def coverage(inbox, strings, mask):
    """Strings people have seen across every play session (each session's log.txt, mapped by the strings.tsv copied
    beside it), grouped by id prefix (r001_0141 -> r001) with the unseen ids of each group."""
    import textcover
    if not strings or not os.path.exists(strings):
        return {"error": "no strings.tsv: serve --strings build/strings.tsv"}
    table = textcover.load(strings, mask)
    logs = os.path.join(inbox, "_incoming")
    seen = set().union(*textcover.shown(logs, table, mask).values()) if os.path.isdir(logs) else set()
    seen &= set(table)
    groups = {}
    for i in table:
        g = groups.setdefault(re.split(r"[_.:-]", i, maxsplit=1)[0], {"seen": 0, "total": 0, "unseen": []})
        g["total"] += 1
        if i in seen:
            g["seen"] += 1
        elif len(g["unseen"]) < 50:
            g["unseen"].append(i)
    order = sorted(groups.items(), key=lambda kv: (kv[1]["seen"] / kv[1]["total"], kv[0]))
    return {"strings": strings, "seen": len(seen), "total": len(table),
            "groups": [{"name": k, **v} for k, v in order]}


def make_handler(inbox, session, opts):
    page = os.path.join(HERE, "humanqa_ui.html")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def json(self, obj, code=200):
            self.send(code, json.dumps(obj, ensure_ascii=False))

        def local_host(self):
            """DNS rebinding: a page on evil.example re-pointed at 127.0.0.1 reaches us same-origin but still sends
            Host: evil.example. Answer only requests addressed to this server by its local name."""
            if self.headers.get("Host") in (f"127.0.0.1:{opts.port}", f"localhost:{opts.port}"):
                return True
            self.send(403, "wrong Host", "text/plain")
            return False

        def do_GET(self):
            if not self.local_host():
                return
            path = self.path.split("?")[0]
            if path == "/":
                return self.send(200, open(page, "rb").read(), "text/html; charset=utf-8")
            if path == "/help":  # the player's quick start, as plain text
                return self.send(200, open(os.path.join(HERE, "..", "references", "human-qa-player.md"), "rb").read(),
                                 "text/plain; charset=utf-8")
            if path == "/api/state":
                roms = builds()
                return self.json({"inbox": inbox, "reports": [dict(r, noting=hq.noting(r)) for r in hq.reports(inbox)], "session": session.state(),
                                  "prefs": hq.load_prefs(inbox), "playing": bool(hq.playing(inbox)),
                                  "roms": roms, "default_rom": opts.rom or (roms[0] if roms else None)})
            if path == "/api/coverage":
                strings = opts.strings or ("build/strings.tsv" if os.path.exists("build/strings.tsv") else None)
                return self.json(coverage(inbox, strings and os.path.abspath(strings), opts.mask))
            m = re.match(r"^/files/(\d{1,4})/(.+)$", path)
            if m and FILE.match(m.group(2)):
                f = os.path.join(hq.report_dir(inbox, m.group(1)), *m.group(2).split("/"))
                if os.path.isfile(f):
                    return self.send(200, open(f, "rb").read(), "image/png")
            self.send(404, "not found", "text/plain")

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}") if n < 1 << 20 else {}

        def do_POST(self):
            if not self.local_host():
                return
            if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{opts.port}",
                                                  f"http://localhost:{opts.port}"):
                return self.json({"error": "cross-origin request refused"}, 403)  # no other page drives this
            try:
                b = self.body()
            except ValueError:
                return self.json({"error": "bad JSON"}, 400)
            m = re.match(r"^/api/report/(\d{1,4})$", self.path)
            if m:
                return self.report_action(int(m.group(1)), b)
            if self.path == "/api/session":
                return self.session_action(b)
            if self.path == "/api/prefs":
                if b.get("fix_when") not in hq.FIX_WHEN:
                    return self.json({"error": "fix_when is live or after"}, 400)
                return self.json({"ok": True, "prefs": hq.save_prefs(inbox, fix_when=b["fix_when"])})
            self.json({"error": "unknown endpoint"}, 404)

        def report_action(self, n, b):
            if not os.path.isfile(os.path.join(hq.report_dir(inbox, n), "report.json")):
                return self.json({"error": f"no report {n}"}, 404)
            r = hq.load_report(inbox, n)
            act, note = b.get("action"), str(b.get("note") or "").strip()
            if act == "delete":
                if hq.noting(r):  # the play session still writes to it
                    return self.json({"error": "finish its note in the game first"}, 409)
                hq.delete_report(inbox, n)
                return self.json({"ok": True})
            rule = {"rule": True} if b.get("rule") is True and act in ("reject", "note") and note else {}
            if act == "verify":
                hq.add_history(r, "verified", note, by="user")
                hq.snapshot_accepted(inbox, r)
            elif act == "reject":
                if not note:
                    return self.json({"error": "say what is still wrong"}, 400)
                hq.add_history(r, "open", note, by="user", **rule)
            elif act == "reopen":
                hq.add_history(r, "open", note, by="user")
            elif act == "wontfix":
                hq.add_history(r, "wontfix", note, by="user")
            elif act == "note":
                r["note"] = note
                if rule:
                    r["note_rule"] = True
                else:
                    r.pop("note_rule", None)
                hq.add_history(r, None, f"note: {note}", by="user", **rule)
            elif act == "box":
                box = b.get("box")
                if box is not None and not (isinstance(box, list) and len(box) == 4
                                            and all(isinstance(v, int) and 0 <= v < 4096 for v in box)):
                    return self.json({"error": "box is [x, y, w, h] in frame pixels"}, 400)
                r["box"] = box
                hq.add_history(r, None, f"box {box}" if box else "box cleared", by="user")
            else:
                return self.json({"error": f"unknown action {act!r}"}, 400)
            hq.save_report(inbox, r)
            self.json({"ok": True, "report": r})

        def session_action(self, b):
            if b.get("action") == "stop":
                session.stop()
                return self.json({"ok": True})
            if b.get("action") != "start":
                return self.json({"error": "action is start or stop"}, 400)
            known = builds()
            default = opts.rom or (known[0] if known else None)
            report, extra = None, []
            if b.get("report"):
                n = int(b["report"])
                if not os.path.isfile(os.path.join(hq.report_dir(inbox, n), "report.json")):
                    return self.json({"error": f"no report {n}"}, 404)
                report = hq.load_report(inbox, n)
                rom = check_build(report, default)
                extra = [report["rom"]] + [p["rom"] for p in report.get("repros") or []]
            else:
                rom = b.get("rom") or default
            # only builds this server lists, was given, or a report names: the page never picks an arbitrary file
            allowed = {os.path.normcase(os.path.abspath(p)) for p in known + extra + [opts.rom or ""] if p}
            if not rom or os.path.normcase(os.path.abspath(rom)) not in allowed:
                return self.json({"error": "no such build"}, 400)
            desc = os.path.basename(rom) + (f" from report {report['n']:03d}" if report else "")
            if not session.start(play_argv(inbox, rom, opts.play_arg, report), desc):
                return self.json({"error": "a session is already running: stop it first"}, 409)
            self.json({"ok": True, "desc": desc})

    return H


def open_in_orca(url):
    exe = os.environ.get("ORCA_CLI_COMMAND") or shutil.which("orca")
    if not exe:
        print(f"no Orca CLI found: open {url} yourself")
        return
    try:
        r = subprocess.run([exe, "tab", "create", "--url", url, "--split", "right", "--json"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        ok = r.returncode == 0
        print(f"Orca tab {'opened' if ok else 'failed'}: {(r.stdout if ok else r.stderr or r.stdout).strip()[:300]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"Orca tab failed ({e}): open {url} yourself")


class Server(ThreadingHTTPServer):
    # on Windows address reuse lets two servers bind one port, so a second project's tab would share the first's
    allow_reuse_address = os.name != "nt"


def serve(opts):
    inbox = os.path.abspath(opts.inbox)
    os.makedirs(inbox, exist_ok=True)
    if opts.rom:
        opts.rom = os.path.abspath(opts.rom)
    session = Session()
    server = None
    for port in range(opts.port, opts.port + 10):
        try:
            server = Server(("127.0.0.1", port), None)
            break
        except OSError:
            continue
    if not server:
        sys.exit(f"ports {opts.port}-{opts.port + 9} are all in use")
    opts.port = port
    server.RequestHandlerClass = make_handler(inbox, session, opts)
    url = f"http://127.0.0.1:{port}/"
    print(f"human QA tab at {url}  (inbox {inbox})", flush=True)
    if opts.orca:
        open_in_orca(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        session.stop()
    return 0
