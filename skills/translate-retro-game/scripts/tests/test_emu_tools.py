import time
"""emu.py path/timeout/selfcheck helpers, play.py shot-pixel touches, scene_states.py and freeze.py with a faked emu.py."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import emu  # noqa: E402
import freeze  # noqa: E402
import play  # noqa: E402
import scene_states as scenes  # noqa: E402
import sheet  # noqa: E402


def png(path, rgb=(0, 0, 0), dot=None):
    rows = [bytearray(bytes(rgb) * 4) for _ in range(4)]
    if dot:
        rows[0][0:3] = bytes(dot)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sheet.write_png(path, 4, 4, [bytes(r) for r in rows])


class EmuTest(unittest.TestCase):
    def test_timeout_message_names_a_starved_emulator(self):
        self.assertIn("starved", emu.starved((0, 0, 0), (1, 95, 100), 60))
        for hung in ((50, 95, 100), (1, 20, 100)):  # it had the CPU, or the machine was idle
            self.assertNotIn("starved", emu.starved((0, 0, 0), hung, 60))
        self.assertEqual(emu.starved(None, None, 60), "")

    def test_winpath(self):
        with patch.object(emu.os, "name", "nt"):
            self.assertEqual(emu.winpath("/c/Users/x.sfc"), "C:/Users/x.sfc")
            self.assertEqual(emu.winpath("/d"), "D:/")
            self.assertEqual(emu.winpath("/tmp/x"), "/tmp/x")
            self.assertEqual(emu.winpath("rom/game.sfc"), "rom/game.sfc")
            self.assertIsNone(emu.winpath(None))

    def test_main_converts_paths_and_defaults_timeout(self):
        got = {}
        with patch.object(emu.os, "name", "nt"), patch.object(emu, "case_clash", lambda out: None), \
                patch.object(emu, "run", lambda a: got.setdefault("a", a) and 0):
            emu.main(["/c/r/game.sfc", "--out", "/c/w/qa", "--script", "/c/s.lua", "--sav", "/c/s.srm",
                      "--frames", "30000"])
        a = got["a"]
        self.assertEqual((a.rom, a.out, a.script, a.sav), ("C:/r/game.sfc", "C:/w/qa", ["C:/s.lua"], "C:/s.srm"))
        self.assertEqual(a.timeout, 660)
        with patch.object(emu, "run", lambda a: got.update(a=a) or 0):
            emu.main(["g.sfc", "--out", "o", "--route-str", "900 -;4 start", "--timeout", "50"])
            self.assertEqual(got["a"].timeout, 50)
            emu.main(["g.sfc", "--out", "o", "--route-str", "900 -;4 start"])
            self.assertEqual(got["a"].timeout, 300)

    @unittest.skipUnless(os.name == "nt", "case-insensitive folders")
    def test_case_clash(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "Menu"))
            self.assertEqual(emu.case_clash(os.path.join(d, "menu")), "Menu")
            self.assertIsNone(emu.case_clash(os.path.join(d, "Menu")))
            self.assertIsNone(emu.case_clash(os.path.join(d, "other")))

    def test_desmume_in_temp_refused(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            a = SimpleNamespace(state_in=None, rom="game.nds", route=None, route_str=None, frames=1,
                                emu=os.path.join(d, "DeSmuME.exe"))
            with self.assertRaisesRegex(SystemExit, "temp dir"):
                emu.run(a)

    def test_nds_auto_skip_detection(self):
        from types import SimpleNamespace
        for body, want in (
            ('L.on_frame(function(n) end)\n-- L.shot("commented")\n', "AUTO_SKIP = true"),
            ('L.on_frame(function(n) L.shot("dyn.png") end)\n', "AUTO_SKIP = false"),
            ('L.on_frame(function(n) L.stop() end)\n', "AUTO_SKIP = false"),
        ):
            with tempfile.TemporaryDirectory() as d:
                scr = os.path.join(d, "probe.lua")
                open(scr, "w", encoding="utf-8").write(body)
                a = SimpleNamespace(state_in=None, rom="game.nds", route=None, route_str=None, frames=10,
                                    emu=os.path.join(d, "desmume-headless.exe"), state_every=0, out=d,
                                    state_out=None, shots=None, shot_every=0, mash=0, mash_key=None,
                                    debugger=False, script=[scr], var=None, bios=None, sav=None, show=False,
                                    timeout=60)
                with self.assertRaises(OSError):
                    emu.run(a)
                self.assertIn(want, open(os.path.join(d, "_run.lua"), encoding="utf-8").read())

    def test_help_lists_buttons_and_saves(self):
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(SCRIPTS, "emu.py"), "--help"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        for s in ("ltrigger", "aup adown aleft aright", "memcard1.mcd", "--selfcheck", "t<x>,<y>"):
            self.assertIn(s, r.stdout)

    def selfcheck(self, same, log_line, rc=0, key=None, routes=None):
        def fake_run(b):
            (routes if routes is not None else []).append(b.route_str)
            png(os.path.join(b.out, "final.png"), dot=None if same or not b.out.endswith("start") else (255, 0, 0))
            with open(os.path.join(b.out, "log.txt"), "w") as f:
                f.write(log_line)
            return rc
        with tempfile.TemporaryDirectory() as d, patch.object(emu, "run", fake_run):
            a = emu.argparse.Namespace(rom="g.sfc", out=d, frames=None, script=None, mash_key=key)
            return emu.selfcheck(a)

    def test_selfcheck(self):
        self.assertEqual(self.selfcheck(False, "SELFCHECK lua ok\n"), 0)
        routes = []  # half the games are still in a logo at frame 900: tried again with every confirm key
        self.assertEqual(self.selfcheck(True, "SELFCHECK lua ok\n", routes=routes), 1)
        self.assertEqual(len(routes), 4)
        self.assertTrue(routes[3].startswith("900 -;6 start;120 -;6 a;120 -;6 start;"), routes[3])
        routes = []
        self.assertEqual(self.selfcheck(True, "SELFCHECK lua ok\n", key="circle", routes=routes), 1)
        self.assertEqual(len(routes), 2)  # an exact press was asked for: no second try
        self.assertEqual(self.selfcheck(False, ""), 1)                     # probe never logged
        self.assertEqual(self.selfcheck(False, "SELFCHECK lua ok\n", rc=3), 1)
        routes = []  # guardian (PS1): the boot card prompt ignores Start, takes circle
        self.assertEqual(self.selfcheck(False, "SELFCHECK lua ok\n", key="circle", routes=routes), 0)
        self.assertEqual(routes[1], "900 -;6 circle;240 -")


class PlayTest(unittest.TestCase):
    def test_shot_pixel_touch(self):
        self.assertEqual(play.route(["T100,500*30", "a+T0,767"], 20, 60), "30 t50,58;20 -;6 a+t0,191;60 -")
        self.assertEqual(play.route(["t5,6"], 20, 60), "6 t5,6;60 -")
        with self.assertRaises(SystemExit):
            play.route(["T100,300"], 20, 60)  # top screen

    def test_back_drops_undone_steps_from_route(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "rom.txt"), "w").write("game.nds")
            with open(os.path.join(d, "log.tsv"), "w", encoding="utf-8") as f:
                for k, r in enumerate(["60 -", "6 a;10 -", "6 b;10 -"]):
                    png(os.path.join(d, f"{k:04d}.png"))
                    f.write(f"{k:04d}\tx\t{r}\n")
            play_py = [sys.executable, "-X", "utf8", os.path.join(SCRIPTS, "play.py"), d]
            subprocess.run(play_py + ["--back", "1"], check=True, capture_output=True)
            r = subprocess.run(play_py + ["--route"], capture_output=True, text=True, check=True)
            self.assertEqual(r.stdout.strip(), "60 -;6 a;10 -")

    def test_ruler_keeps_shot_pixels_and_marks_touches(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "rom.txt"), "w").write("game.nds")
            black = 256, 384, 3, [bytes(256 * 3)] * 384
            shot = os.path.join(d, "0000.png")
            sheet.sheet([sheet.zoom(black, 2)], 1, shot)  # as play.py writes a step
            before = open(shot, "rb").read()
            r = play.route(["T100,500*30", "a"], 20, 60)
            open(os.path.join(d, "log.tsv"), "w", encoding="utf-8").write(f"0000\tT100,500*30 a\t{r}\n")
            cmd = [sys.executable, "-X", "utf8", os.path.join(SCRIPTS, "play.py"), d, "--ruler"]
            out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(os.path.basename(out), "0000.ruler.png")
            self.assertEqual(open(shot, "rb").read(), before)
            self.assertEqual(play.last_step(d), 0)  # the ruler image is not a step
            (w, h, _, old), (W, H, _, new) = sheet.read_png(shot), sheet.read_png(out)
            self.assertTrue(W > w and H > h)
            self.assertEqual([r[:w * 3] for r in new[:384]], old[:384])  # top screen untouched, nothing shifted
            crossed = {(x, y) for y in range(H) for x in range(W) if new[y][x * 3:x * 3 + 3] == b"\xff\x00\xff"}
            crossed -= {(x, y) for x, y in crossed if x < w and y < h and old[y][x * 3:x * 3 + 3] == b"\xff\x00\xff"}
            self.assertIn((101, 501), crossed)
            self.assertEqual(play.touch("T101,501"), "t50,58")  # the pixel under the cross is the touch played
            self.assertTrue(all(abs(x - 101) < 10 and abs(y - 501) < 10 for x, y in crossed))
            open(os.path.join(d, "rom.txt"), "w").write("game.sfc")
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)

    def test_s9x_help(self):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "s9x_state.py"), "--help"], capture_output=True)
        self.assertEqual(r.returncode, 0)


class ScenesTest(unittest.TestCase):
    def fake(self, outcome):
        """emu_run stand-in: outcome(name) -> (rc, last log mark or None)."""
        def run(rom, out, *args):
            name = os.path.basename(out)
            rc, mark = outcome(name)
            png(os.path.join(out, "final.png"))
            with open(os.path.join(out, "log.txt"), "w") as f:
                f.write("SCENE_FAIL x frame 1\n" + (f"{mark} x frame 9\n" if mark else ""))
            if "--state-out" in args:
                open(args[args.index("--state-out") + 1], "wb").write(b"MSS")
            return rc, "emu out"
        return run

    def test_regen(self):
        outcome = {"ok": (0, "SCENE_OK"), "lost": (0, "SCENE_FAIL"), "silent": (0, None), "black": (3, "SCENE_OK"),
                   "stress_a": (0, "SCENE_OK"), "stress_b": (0, "SCENE_FAIL")}
        with tempfile.TemporaryDirectory() as d:
            tsv = os.path.join(d, "scenes.tsv")
            with open(tsv, "w") as f:
                f.write("# scene\tflag\nok\t0x7E0F12=0x03\nlost\t0x7E0F12=3\nsilent\t1=1\nblack\t1=1\n")
            for s in ("stress_a", "stress_b"):
                open(os.path.join(d, s + ".srm"), "wb").close()
            out = os.path.join(d, "states")
            with patch.object(scenes, "emu_run", self.fake(outcome.get)), patch("builtins.print") as pr:
                rc = scenes.main(["regen", tsv, "--rom", "g.sfc", "--warp", "w.lua", "--out", out, "--jobs", "2",
                                  "--sav-cases", os.path.join(d, "stress_*.srm"), "--sav-flag", "0x7E0100=1"])
            self.assertEqual(rc, 1)
            self.assertEqual(sorted(f for f in os.listdir(out) if f != "_run" and f != "_sav"), ["ok.mss", "ok.png"])
            text = "\n".join(" ".join(map(str, c.args)) for c in pr.call_args_list)
            for name in ("lost", "silent", "black", "stress_b"):
                self.assertIn(f"MISS {name}" if name != "stress_b" else "stress_b.srm", text)
            self.assertNotIn("stress_a.srm", text)
            self.assertIn("2/6 ok", text)

    def test_bad_line(self):
        with tempfile.TemporaryDirectory() as d:
            tsv = os.path.join(d, "s.tsv")
            open(tsv, "w").write("ch1 0x10\n")
            with self.assertRaisesRegex(SystemExit, "addr=val"):
                scenes.read_scenes(tsv)

    def test_scene_frames_column(self):  # tybo: budgets 900..32000 frames; one --frames fits no scene list
        with tempfile.TemporaryDirectory() as d:
            tsv = os.path.join(d, "s.tsv")
            open(tsv, "w").write("title\t7E0DDD=0\t900\nending\t7E0DDD=1D\n")
            self.assertEqual(scenes.read_scenes(tsv), [("title", 0x7E0DDD, 0, 900), ("ending", 0x7E0DDD, 0x1D, None)])
            seen = {}
            def run(rom, out, *args):
                seen[os.path.basename(out)] = args[args.index("--frames") + 1]
                return 2, ""
            with patch.object(scenes, "emu_run", run), patch("builtins.print"):
                scenes.main(["regen", tsv, "--rom", "g.sfc", "--warp", "w.lua", "--out", os.path.join(d, "o"),
                             "--frames", "21000"])
            self.assertEqual(seen, {"title": "900", "ending": "21000"})

    def test_resume_skips_scenes_already_proven(self):  # 93 of 347 phase-8 sessions lost a run to memory/disk
        with tempfile.TemporaryDirectory() as d:
            tsv, rom, warp, out = (os.path.join(d, n) for n in ("s.tsv", "g.sfc", "w.lua", "o"))
            for p in (rom, warp):
                open(p, "wb").write(b"x")
            seen = []

            def run(r, o, *args):
                seen.append((os.path.basename(o), "--debugger" in args))
                return self.fake(lambda n: (0, "SCENE_OK"))(r, o, *args)

            def regen(rows, *extra):
                open(tsv, "w").write(rows)
                seen.clear()
                with patch.object(scenes, "emu_run", run), patch("builtins.print") as pr:
                    self.assertEqual(scenes.main(["regen", tsv, "--rom", rom, "--warp", warp, "--out", out, *extra]), 0)
                return sorted(seen), "\n".join(" ".join(map(str, c.args)) for c in pr.call_args_list)
            ran, text = regen("a\t1=1\n", "--debugger")
            self.assertEqual(ran, [("a", True)])
            self.assertNotIn("SAME PICTURE", text)
            ran, text = regen("a\t1=1\nb\t1=1\n", "--resume")  # the killed run's a is kept
            self.assertEqual(ran, [("b", False)])
            self.assertIn("SAME PICTURE a b", text)
            self.assertEqual(regen("a\t2=1\nb\t1=1\n", "--resume")[0], [("a", False)])  # a's flag changed
            later = os.path.getmtime(os.path.join(out, "b.mss")) + 5
            os.utime(warp, (later, later))
            self.assertEqual(len(regen("a\t2=1\nb\t1=1\n", "--resume")[0]), 2)  # the warp script changed

    def test_bare_hex_as_in_re_notes(self):
        self.assertEqual(scenes.flag("7E1FF0=5A"), (0x7E1FF0, 0x5A))
        self.assertEqual(scenes.flag("0x7E0F12=0x03"), (0x7E0F12, 3))


class FreezeTest(unittest.TestCase):
    def test_freeze(self):
        def run(rom, out, *args):
            name = os.path.basename(out)
            if name == "black":
                return 3, ""
            png(os.path.join(out, "f000008.png"))
            png(os.path.join(out, "final.png"), dot=None if name == "stuck" else (9, 9, 9))
            return 0, ""
        with tempfile.TemporaryDirectory() as d:
            for n in ("fine", "stuck", "black"):
                open(os.path.join(d, n + ".mss"), "wb").close()
            with patch.object(scenes, "emu_run", run), patch("builtins.print") as pr:
                rc = freeze.main([d, "--rom", "g.sfc", "--route-str", "8 a;30 -", "--out", os.path.join(d, "o")])
            self.assertEqual(rc, 1)
            text = "\n".join(" ".join(map(str, c.args)) for c in pr.call_args_list)
            self.assertIn("1/3 states", text)
            self.assertIn("stuck: FROZEN", text)
            self.assertIn("black: BLANK", text)


class RecordReplayTest(unittest.TestCase):
    def test_non_ps1_input_is_refused_up_front(self):
        import record, replay  # noqa: E401
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as e:  # was "pcsx-redux.exe not found" on an SNES ROM
                record.main(["g.sfc", "--out", f"{d}/rec"])
            self.assertEqual(e.exception.code, 2)
            self.assertFalse(os.path.exists(f"{d}/rec"))
            with self.assertRaises(SystemExit) as e:  # was a FileNotFoundError traceback
                replay.main([d, "--out", f"{d}/qa"])
            self.assertEqual(e.exception.code, 2)



class EmuSlot(unittest.TestCase):
    def test_full_slots_wait_until_one_is_closed(self):  # parallel runs filled RAM and starved the desktop
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"EMU_SLOTS": "1"}), \
                patch.object(emu.tempfile, "gettempdir", return_value=d), \
                patch.object(emu.time, "sleep", side_effect=TimeoutError):
            held = emu.emu_slot()
            with self.assertRaises(TimeoutError):  # reached sleep: no slot free
                emu.emu_slot()
            held.close()
            emu.emu_slot().close()

    def test_idle_priority_and_cpu_cap_pct(self):
        if os.name == "nt":
            self.assertEqual(emu.LOW_PRIORITY, subprocess.IDLE_PRIORITY_CLASS)
        for val, want in ((None, None), ("", None), ("0", None), ("100", None), (" 55 ", 55), ("1", 1), ("99", 99)):
            env = {} if val is None else {"EMU_CPU_CAP": val}
            with patch.dict(os.environ, env, clear=False):
                if val is None:
                    os.environ.pop("EMU_CPU_CAP", None)
                self.assertEqual(emu.cpu_cap_pct(), want)
        for bad in ("abc", "-5", "101"):
            with patch.dict(os.environ, {"EMU_CPU_CAP": bad}), self.assertRaises(SystemExit):
                emu.cpu_cap_pct()


@unittest.skipUnless(os.name == "nt", "Windows job objects")
class KilledCaller(unittest.TestCase):
    def test_emulator_dies_with_a_hard_killed_caller(self):  # gloria: a timed-out run left PPSSPPHeadless running
        code = ("import sys, subprocess, time; sys.path.insert(0, sys.argv[1]); from emu import kill_with_us\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); kill_with_us(p.pid)\n"
                "print(p.pid, flush=True); time.sleep(60)")
        par = subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS)], stdout=subprocess.PIPE, text=True)
        pid = int(par.stdout.readline())
        par.kill(), par.wait()
        time.sleep(1)
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
        self.assertNotIn(str(pid), out)

    def test_cpu_cap_nests_with_kill_with_us(self):
        code = ("import ctypes, sys, subprocess, time; from ctypes import wintypes as w\n"
                "sys.path.insert(0, sys.argv[1]); import emu\n"
                "emu._CAP_JOB_NAME = f'Local\\\\translate-retro-game-test-cap-{os.getpid()}'\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "ok = emu.cap_cpu(p.pid, 35); emu.kill_with_us(p.pid)\n"
                "class CpuRate(ctypes.Structure): _fields_ = [('ControlFlags', w.DWORD), ('CpuRate', w.DWORD)]\n"
                "k = emu._kernel32(); k.QueryInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p)\n"
                "r = CpuRate(); job = emu._CAP_JOB or emu._CAP_JOB_LOCAL\n"
                "q = k.QueryInformationJobObject(job, 15, ctypes.byref(r), ctypes.sizeof(r), None)\n"
                "print(p.pid, int(ok), int(q), r.ControlFlags, r.CpuRate, flush=True); time.sleep(60)")
        par = subprocess.Popen([sys.executable, "-c", "import os;" + code, str(SCRIPTS)], stdout=subprocess.PIPE, text=True)
        pid, ok, q, flags, rate = map(int, par.stdout.readline().split())
        self.assertEqual((ok, q, flags, rate), (1, 1, 0x5, 3500))
        par.kill(), par.wait()
        time.sleep(1)
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
        self.assertNotIn(str(pid), out)

if __name__ == "__main__":
    unittest.main()
