"""An emulator that crashes in a loop or freezes is stopped and says why; a slow one is left alone (kanoyan-kanojo, PSP:
three play.py runs resumed the same crash for 3 h, each holding an emulator slot and writing a 2 GB log)."""
import itertools
import os
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import emu  # noqa: E402
import psp  # noqa: E402

# PPSSPPHeadless as psp.py sees it: a WebSocket debugger. MODE: crash = every resume hits the same bad read; few = five
# bad reads, then the game runs on; dies = the crash ends PPSSPP; stuck = stops without end that are no crash; slow = the clock creeps and no stop comes for 6 s; frozen = the clock stands still
FAKE = r'''
import base64, json, os, socket, struct, sys, time
mode = os.environ["FAKE_MODE"]
open(os.environ["FAKE_PID"], "w").write(str(os.getpid()))
port = int(next(a for a in sys.argv if a.startswith("--debugger=")).split("=")[1])
srv = socket.create_server(("127.0.0.1", port))
c = srv.accept()[0]
f = c.makefile("rb")
while f.readline().strip(): pass
c.sendall(b"HTTP/1.1 101 ok\r\n\r\n")
def send(**d):
    p = json.dumps(d).encode()
    c.sendall(b"\x81" + (bytes([len(p)]) if len(p) < 126 else b"\x7e" + struct.pack(">H", len(p))) + p)
us, target, began, stops, stepping = 0, 0, 0, 0, True
while True:
    n = f.read(2)[1] & 127
    if n == 126: n = struct.unpack(">H", f.read(2))[0]
    m = f.read(4)
    q = json.loads(bytes(b ^ m[i & 3] for i, b in enumerate(f.read(n))))
    ev, r = q["event"], {"event": q["event"], "ticket": q.get("ticket")}
    if not stepping and mode == "slow":
        us = min(target, int((time.time() - began) / 6 * target))
    if ev == "cpu.runUntilTime":
        target, began = q["us"], time.time()
        if mode == "dies": sys.exit("Read Word: SIGSEGV at 00000014")
        if mode == "stuck": send(**r); send(event="cpu.stepping", pc=0, ticks=0, reason="cpu.breakpoint"); continue
        bad = mode == "crash" or mode == "few" and stops < 5
        if bad:
            stops += 1; us += 1
            print(f"Read Word: SIGSEGV at 00000014 (size: 4 bytes) JIT: (PC approximate)=08858df0\nHost:MIPS call stack:\n  stop {stops}", flush=True)
        elif mode in ("few", "crash"):
            us = target
        stepping = mode in ("few", "crash")
        send(**r)
        if stepping: send(event="cpu.stepping", pc=0x08858df0, ticks=us, reason="memory.exception" if bad else "cpu.runUntilTime")
        continue
    if ev == "cpu.stepping":
        stepping = True
        send(event="cpu.stepping", pc=0, ticks=us)
        continue
    if ev == "game.status": r["game"] = {"id": "X"}
    if ev == "cpu.status": r.update(us=us, stepping=stepping)
    if ev == "gpu.buffer.screenshot": r["uri"] = "x," + base64.b64encode(open(os.environ["FAKE_PNG"], "rb").read()).decode()
    send(**r)
'''


def launcher(d, code):
    """An executable that runs code as a child process, as an emulator with its own launcher does."""
    (d / "fake.py").write_text(code)
    exe = d / ("fake.bat" if os.name == "nt" else "fake.sh")
    exe.write_text(f'@"{sys.executable}" "{d / "fake.py"}" %*\n' if os.name == "nt" else
                   f'#!/bin/sh\nexec "{sys.executable}" "{d / "fake.py"}" "$@"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


def alive(pid):
    if os.name == "nt":
        return str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
    return os.path.exists(f"/proc/{pid}")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    slots = tmp_path / "temp"
    slots.mkdir()
    for k in ("TEMP", "TMP", "TMPDIR"):  # its own single emulator slot, here and in child processes
        monkeypatch.setenv(k, str(slots))
    monkeypatch.setattr(emu.tempfile, "tempdir", str(slots))
    monkeypatch.setenv("EMU_SLOTS", "1")
    monkeypatch.setattr(emu, "LOW_PRIORITY", 0)  # at idle priority the fakes crawl when real emulators fill the PC
    emu.sheetmod.write_png(str(tmp_path / "shot.png"), 2, 1, [b"\0\0\0\xff\xff\xff"])
    monkeypatch.setenv("FAKE_PNG", str(tmp_path / "shot.png"))
    monkeypatch.setenv("FAKE_PID", str(tmp_path / "pid"))
    monkeypatch.setenv("PPSSPP_HEADLESS", launcher(tmp_path, FAKE))
    (tmp_path / "g.cso").write_bytes(b"")

    def run(mode, *args):
        monkeypatch.setenv("FAKE_MODE", mode)
        with pytest.raises(SystemExit) as e:
            psp.main([str(tmp_path / "g.cso"), "--out", str(tmp_path / "out"), "--frames", "60", *args])
        assert not alive((tmp_path / "pid").read_text())
        with monkeypatch.context() as m:
            m.setattr(emu.time, "sleep", lambda s: pytest.fail("the run still holds the only slot"))
            emu.emu_slot().close()
        return e.value.code
    run.dir, run.env = tmp_path, monkeypatch.setenv
    return run


def test_play_stops_a_psp_crash_loop_and_says_why(fake):
    fake.env("FAKE_MODE", "crash")
    r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(SCRIPTS, "play.py"), str(fake.dir / "s"), "--rom",
                        str(fake.dir / "g.cso"), "--every", "45"], capture_output=True, text=True)
    assert r.returncode
    log = fake.dir / "s" / "_run" / "ppsspp.log"
    assert "STOPPED: the game crashed at frame 0" in r.stderr and "will crash again" in r.stderr
    assert "first error: Read Word: SIGSEGV at 00000014" in r.stderr and str(log) in r.stderr
    assert "  stop 1" in log.read_text().splitlines()[2]  # the first error, not the last
    assert not alive((fake.dir / "pid").read_text())


def test_psp_game_that_runs_on_after_bad_reads_is_not_stopped(fake):
    assert fake("few") == 0


def test_psp_crash_that_ends_ppsspp_names_the_first_error(fake, capsys):
    assert fake("dies") == 2
    out = capsys.readouterr().out
    assert "STOPPED: the game crashed and PPSSPP ended\nfirst error: Read Word: SIGSEGV at 00000014; log: " in out


def test_psp_slow_run_outlives_the_freeze_limit(fake, monkeypatch):
    monkeypatch.setattr(psp, "FROZEN", 3)
    assert fake("slow") == 0  # 6 s without a stop, picture or log line


def test_psp_frozen_clock_is_stopped(fake, monkeypatch, capsys):
    monkeypatch.setattr(psp, "FROZEN", 3)
    assert fake("frozen") == 124
    assert "PPSSPP froze: the emulated clock stood still for 3 s" in capsys.readouterr().out


def test_psp_timeout_ends_a_run_whose_stops_keep_coming(fake, capsys):
    assert fake("stuck", "--timeout", "3") == 124
    assert "timeout after 3 s" in capsys.readouterr().out


def test_psp_crash_loop_cut_short_by_the_timeout_is_still_a_crash(fake, monkeypatch, capsys):
    monkeypatch.setattr(psp, "CRASH_STOPS", 10 ** 9)  # a full PC: too few stops before --timeout
    assert fake("crash", "--timeout", "3") == 2
    assert "STOPPED: the game crashed" in capsys.readouterr().out  # not "Raise --timeout"


class CrashingWS:
    """A game that crashes at every resume, STOPS times; after that no stop comes, and its clock then says US."""
    s = SimpleNamespace(gettimeout=lambda: 30, settimeout=lambda t: None)

    def __init__(self, stops=10 ** 9, us=0):
        self.stops, self.us = stops, us

    def call(self, ev, **kw):
        return {"stepping": self.stops >= 0, "us": 0 if self.stops >= 0 else self.us}

    def wait(self, ev):
        self.stops -= 1
        if self.stops < 0:
            raise TimeoutError
        return {"reason": "memory.exception", "ticks": 1, "pc": 0}


@pytest.mark.parametrize("route, sent", [
    ("9 aup;9 -;9 adown;9 aleft;9 aright", [(0, 1), (0, 0), (0, -1), (-1, 0), (1, 0), (0, 0)]),  # the route's end lets go
    ("9 aup+aright;9 aright+cross;9 cross", [(1, 1), (1, 0), (0, 0)]),
    ("9 aup+adown;9 up+cross;9 -", [])])  # opposites cancel out; a route without the stick never sends it
def test_psp_stick_keys_tilt_and_let_go(route, sent):
    calls = []
    run = psp.Run.__new__(psp.Run)
    run.keys, run.ws = None, SimpleNamespace(call=lambda ev, **kw: calls.append((ev, kw)))
    for _, _, keys in psp.plan(psp.parse_route(route), 60, set()):
        run.press(keys)
    assert [(kw["x"], kw["y"]) for ev, kw in calls if ev == "input.analog.send"] == sent
    assert not any(k in psp.ANALOG for ev, kw in calls for k in kw.get("buttons", ()))  # PPSSPP refuses unknown buttons


def test_emu_names_a_wrong_psp_key(tmp_path, capsys):
    (tmp_path / "g.cso").write_bytes(b"")
    assert emu.main([str(tmp_path / "g.cso"), "--out", str(tmp_path / "o"), "--route-str", "5 aupp"]) == 2
    assert "unknown button(s) {'aupp'}" in capsys.readouterr().err


@pytest.mark.parametrize("ws, end, error", [
    (CrashingWS(), 100.5, psp.Crashed), (CrashingWS(), 101.5, psp.Crashed),  # just before or after a stop is looked at
    (CrashingWS(50), 55.5, psp.Crashed),  # a full PC: the next crash is over 1 s away
    (CrashingWS(50, 10 ** 6), 55.5, TimeoutError)])  # the game got past its crashes and ran on
def test_psp_timeout_during_a_crash_loop_is_a_crash(monkeypatch, ws, end, error):
    clock = itertools.count()
    monkeypatch.setattr(psp, "time", SimpleNamespace(time=lambda: next(clock)))  # each look at the clock takes 1 s
    run = psp.Run.__new__(psp.Run)
    run.ws, run.base, run.end = ws, 0, end
    with pytest.raises((psp.Hung, TimeoutError)) as e:
        run.run_to(600)
    assert e.type is error


def start(code, log):
    log = emu.CappedLog(log)
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log.copy(p.stdout)
    emu.kill_with_us(p.pid)
    return p, log


def test_an_error_repeated_forever_fills_neither_the_log_nor_the_stall_check(tmp_path, monkeypatch):
    monkeypatch.setattr(emu, "LOG_HEAD", 100_000)
    monkeypatch.setattr(emu, "LOG_TAIL", 10_000)
    p, log = start("import itertools\nfor i in itertools.count(): print('SIGSEGV number', i, flush=True)", tmp_path / emu.LOG)
    with pytest.raises(subprocess.TimeoutExpired):
        emu.wait(p, 60, tmp_path, stall=2)  # its log is written all the time and is no progress
    emu.kill_tree(p)
    p.wait()
    log.close()
    text = (tmp_path / emu.LOG).read_bytes()
    assert len(text) < 121_000 and text.startswith(b"SIGSEGV number 0") and b"bytes cut" in text
    assert "first error: SIGSEGV number 0;" in emu.why_stopped("x", tmp_path / emu.LOG, "")


@pytest.mark.skipif(os.name != "nt", reason="CPU use of the job is read on Windows only")
def test_no_cpu_is_a_freeze_and_a_quiet_busy_run_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(emu, "FROZEN", 3)
    p, log = start("import time\nend = time.time() + 6\nwhile time.time() < end: pass", tmp_path / emu.LOG)
    assert emu.wait(p, 8, tmp_path) == 0
    log.close()
    p, log = start("import time; time.sleep(60)", tmp_path / emu.LOG)
    with pytest.raises(emu.Hung, match="no CPU"):
        emu.wait(p, 6, tmp_path)
    p.kill()


@pytest.mark.skipif(os.name != "nt", reason="CPU use of the job is read on Windows only")
def test_emu_run_reports_a_frozen_emulator(fake, monkeypatch, capsys):
    monkeypatch.setattr(emu, "FROZEN", 3)
    exe = launcher(fake.dir, "import os, time\nopen(os.environ['FAKE_PID'], 'w').write(str(os.getpid()))\n"
                             "print('fatal: disc read', flush=True)\ntime.sleep(300)")
    (fake.dir / "g.cue").write_text("")
    assert emu.main([str(fake.dir / "g.cue"), "--out", str(fake.dir / "o"), "--frames", "60", "--emu", exe]) == 124
    out = capsys.readouterr().out
    assert "STOPPED: the emulator froze" in out and "first error: fatal: disc read" in out and emu.LOG in out
    assert not alive((fake.dir / "pid").read_text())
