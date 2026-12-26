"""humanqa.py: report staging, string lookup, status; with MESEN set, the live Lua capture on a tiny LoROM."""
import argparse
import configparser
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import emu  # noqa: E402
import humanqa  # noqa: E402
import sheet  # noqa: E402


def run(*args, cwd=None):
    return subprocess.run([sys.executable, "-X", "utf8", *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", cwd=cwd)


class Lookup(unittest.TestCase):
    def test_ranges_split_on_gaps_and_banks(self):
        r = humanqa.ranges_for([0x848000, 0x848100, 0x84F000, 0x858000])
        # 0x84F000 is past the 0x1000 gap: own range; 0x858000 another bank; tails stay inside the bank
        self.assertEqual(r, "848000-848300 84F000-84F200 858000-858200")
        self.assertEqual(humanqa.ranges_for([0x84FF80]), "84FF80-84FFFF")
        self.assertEqual(humanqa.ranges_for([]), "")

    def test_resolve_newest_first_with_script_rows(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "strings.tsv").write_text("# id\taddr\nb01\t84B930\nb02\t84B960\nblk\t10000023930\n")
            Path(d, "text.txt").write_text("TEXT 84B961 f899\nTEXT 84B960 f890\nTEXT 10000023930 f880\n"
                                           "TEXT 84B930 f700\nTEXT 84B960 f600\n")
            os.makedirs(Path(d, "script", "sub"))
            Path(d, "script", "a.tsv").write_text("id\tjp\ten\nb02\tあ\tHello\n", encoding="utf-8")
            Path(d, "script", "sub", "b.json").write_text(json.dumps(
                {"entries": [{"id": "b01", "en": "Enter the true name", "jp": "い"}, {"id": "zz"}]}),
                encoding="utf-8")
            table = humanqa.load_strings(str(Path(d, "strings.tsv")))
            hits = humanqa.resolve_text(str(Path(d, "text.txt")), table, 900, str(Path(d, "script")))
            # 84B961 is mid-string (no id); block keys wider than 32 bits survive the default mask
            self.assertEqual([(h["id"], h["frames_before"]) for h in hits], [("b02", 10), ("blk", 20), ("b01", 200)])
            self.assertEqual(hits[0]["rows"][0]["en"], "Hello")
            self.assertEqual(hits[2]["rows"][0]["en"], "Enter the true name")
            self.assertEqual(hits[1]["rows"], [])
            masked = humanqa.load_strings(str(Path(d, "strings.tsv")), 0x7FFFFF)
            self.assertEqual(masked[0x04B930], "b01")


class Inbox(unittest.TestCase):
    def stage(self, d, rid, frame):
        stage = Path(d, "_incoming", "s")
        stage.mkdir(parents=True, exist_ok=True)
        sheet.write_png(str(stage / f"{rid}.png"), 2, 1, [b"\xff\0\0\0\xff\0"])
        for suffix, data in ((".now.mss", b"MSS"), (".rewind.mss", b"MSS"), (".route.txt", b"30 -\n"),
                             (".text.txt", b"TEXT 84B930 f%d\n" % (frame - 5)), (".srm", b"\0" * 8)):
            (stage / (rid + suffix)).write_bytes(data)
        sig = stage / f"{rid}.json"
        sig.write_text(json.dumps({"id": rid, "frame": frame, "rewind_frame": frame - 30, "rom": "t.sfc"}))
        return sig

    def test_finalize_numbers_reports_and_status_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "strings.tsv").write_text("b01\t84B930\n")
            ctx = {"rom": "t.sfc", "rom_sha1": "0" * 40, "strings": None, "ranges": "848000-84FFFF", "hooks": [],
                   "vars": [], "table": humanqa.load_strings(str(Path(d, "strings.tsv"))),
                   "script_dir": str(Path(d, "none")), "no_prompt": True, "mask": humanqa.NOMASK}
            r1 = humanqa.finalize(str(self.stage(d, "s_f0000100", 100)), d, ctx)
            r2 = humanqa.finalize(str(self.stage(d, "s_f0000200", 200)), d, ctx)
            self.assertEqual((r1["n"], r2["n"]), (1, 2))
            self.assertEqual(sorted(os.listdir(Path(d, "001"))), ["now.mss", "report.json", "rewind.mss",
                                                                  "route.txt", "shot.png", "sram.srm", "text.txt"])
            self.assertEqual(os.listdir(Path(d, "_incoming", "s")), [])  # staging emptied: nothing filed twice
            self.assertEqual(r2["text"][0]["id"], "b01")
            self.assertEqual(len(Path(d, "inbox.jsonl").read_text().splitlines()), 2)
            r = run(SCRIPTS / "humanqa.py", "--inbox", d, "status", "1", "fixed", "--note", "shortened")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = run(SCRIPTS / "humanqa.py", "--inbox", d, "list", "--open")
            self.assertEqual(r.stdout.splitlines(),
                             ["002 [open] (no note)  likely b01  maybe dup of 001 (same string b01)"])
            self.assertEqual(r1["similar"], [])
            # no string ids: a near-identical screen is the hint; a fixed-then-verified report no longer counts
            ctx["table"] = {}
            r3 = humanqa.finalize(str(self.stage(d, "s_f0000300", 300)), d, ctx)
            # 001 is fixed, not yet verified: still live
            self.assertEqual(r3["similar"], [{"n": 1, "why": "same screen"}, {"n": 2, "why": "same screen"}])
            r = run(SCRIPTS / "humanqa.py", "--inbox", d, "status", "2", "dup", "--note", "same as 001")
            r4 = humanqa.finalize(str(self.stage(d, "s_f0000400", 400)), d, ctx)
            self.assertEqual([s["n"] for s in r4["similar"]], [1, 3])
            rep = json.loads(Path(d, "001", "report.json").read_text(encoding="utf-8"))
            self.assertEqual((rep["status"], rep["history"][0]["note"]), ("fixed", "shortened"))
            r = run(SCRIPTS / "humanqa.py", "--inbox", d, "show", "1")
            self.assertIn("text b01", r.stdout)


class Rulings(unittest.TestCase):
    """Preference learning: the user's wording notes become glossary rules that check enforces."""
    def test_note_to_rule_to_glossary_and_sweep(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "strings.tsv").write_text("b01\t84B930\n")
            script = Path(d, "script")
            script.mkdir()
            Path(script, "a.tsv").write_text("id\tjp\ten\nb01\tよく来た\tThou art welcome\n"
                                             "b02\tまた来い\tCome back, thou fool\n", encoding="utf-8")
            gloss, dec = Path(d, "glossary.md"), Path(d, "docs", "decisions.md")
            gloss.write_text((SCRIPTS.parent / "assets" / "glossary.md").read_text(encoding="utf-8"), encoding="utf-8")
            ctx = {"rom": "t.sfc", "rom_sha1": "0" * 40, "strings": None, "ranges": None, "hooks": [], "vars": [],
                   "table": humanqa.load_strings(str(Path(d, "strings.tsv"))), "script_dir": str(script),
                   "no_prompt": True, "mask": humanqa.NOMASK}
            inbox = os.path.join(d, "inbox")
            r1 = humanqa.finalize(str(Inbox.stage(None, inbox, "s_f0000100", 100)), inbox, ctx)
            r2 = humanqa.finalize(str(Inbox.stage(None, inbox, "s_f0000200", 200)), inbox, ctx)
            for r, note in ((r1, "sounds archaic, nobody says thou"), (r2, "text runs off the box")):
                r["note"] = note
                humanqa.save_report(inbox, r)
            self.assertEqual([len(humanqa.candidates(r)) for r in humanqa.reports(inbox)], [1, 0])  # overflow: no
            Path(script, "a.tsv").write_text("id\tjp\ten\nb01\tよく来た\tYou are welcome\n"
                                             "b02\tまた来い\tCome back, thou fool\n", encoding="utf-8")  # the fix
            base = ["--inbox", inbox]
            out = run(SCRIPTS / "humanqa.py", *base, "rulings", "--script-dir", script).stdout
            self.assertIn("'sounds archaic, nobody says thou'", out)
            self.assertIn("then: 'Thou art welcome'", out)
            self.assertIn("now:  'You are welcome'", out)
            files = ["--glossary", gloss, "--script-dir", script]
            r = run(SCRIPTS / "humanqa.py", *base, "rule", "1", "Plain modern English: no archaic pronouns",
                    "--avoid", "thou art/thou", "--prefer", "you", "--decisions", dec, *files)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("1 line(s) to fix", r.stdout)  # b02 still says thou
            g = gloss.read_text(encoding="utf-8")
            self.assertLess(g.index("## Phrasing (from play)"), g.index("## Decisions from earlier batches"))
            self.assertIn("| thou art/thou | you | Plain modern English: no archaic pronouns | human QA 001", g)
            self.assertIn("the user said “sounds archaic, nobody says thou”", dec.read_text(encoding="utf-8"))
            self.assertEqual(humanqa.candidates(humanqa.load_report(inbox, 1)), [])  # handled
            r = run(SCRIPTS / "humanqa.py", *base, "rulings", "--check", *files)
            self.assertEqual(r.returncode, 1)
            self.assertIn("b02  avoid 'thou'", r.stdout)
            # a style rule (no phrase to check) lands after the Style rules bullets, above the tables' intro
            r = run(SCRIPTS / "humanqa.py", *base, "rule", "2", "Keep menu labels to one word",
                    "--decisions", dec, *files)
            self.assertEqual(r.returncode, 0, r.stderr)
            g = gloss.read_text(encoding="utf-8").splitlines()
            i = next(k for k, line in enumerate(g) if line.startswith("- Keep menu labels to one word (human QA 002"))
            self.assertTrue(g[i - 1].startswith("- "))
            self.assertLess(i, next(k for k, line in enumerate(g) if line.startswith("Tables below")))
            self.assertEqual(len(dec.read_text(encoding="utf-8").splitlines()), 5)  # title, blank, head, 2 rulings
            # the tab's "make this a rule" flag: a candidate even without wording words, and watch says RULE
            rep = humanqa.load_report(inbox, 2)
            humanqa.add_history(rep, "open", "the second line too", by="user", rule=True)
            self.assertEqual([t for _, t, ask in humanqa.candidates(rep) if ask], ["the second line too"])
            self.assertIn("RULE: the user wants this game-wide", list(humanqa.user_events(rep))[-1][1])
            humanqa.add_history(rep, None, "note: edited", by="user")  # an edit on an open report: no REOPENED
            self.assertTrue(list(humanqa.user_events(rep))[-1][1].startswith("USER 002"))
            d1 = dec.read_text(encoding="utf-8")
            self.assertIn("Ruling: Plain modern English: no archaic pronouns. Avoid “thou art/thou”, prefer “you”. In", d1)
            self.assertIn("Ruling: Keep menu labels to one word. In", d1)
            r = run(SCRIPTS / "humanqa.py", *base, "rule", "3", "--none")
            self.assertNotEqual(r.returncode, 0)  # no report 3


@unittest.skipUnless(os.name == "nt", "Windows' speech recognizer")
class Voice(unittest.TestCase):
    def test_dictation_of_a_spoken_note(self):
        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "note.wav")
            ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "$s.SetOutputToWaveFile($env:W); $s.Speak('This menu text is cut off. Call him the captain instead.');"
                  " $s.Dispose()")
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=dict(os.environ, W=wav), check=True)
            text, err = humanqa.dictate(wav)
            self.assertIsNone(err)
            words = set(re.findall(r"\w+", text.lower()))
            self.assertGreaterEqual(len(words & {"menu", "text", "cut", "off", "call", "captain", "instead"}), 5, text)


CONVERTER = '''import sys
from pathlib import Path


def convert(logdir, outdir, tag=""):
    """textcov.py's shape: every log.txt -> outdir/<run>/log.txt, keys only (no frames, sorted)."""
    for log in sorted(Path(logdir).rglob("log.txt")):
        keys = set()
        for line in log.read_text(encoding="utf-8").splitlines():
            f = line.split()
            if len(f) == 2 and f[0] == "SCR":  # exact field count, as textcov.py checks
                keys.add(0x10000000 + int(f[1], 16))
        if keys:
            d = outdir / (tag + str(log.parent.relative_to(logdir)).replace("\\\\", "/").replace("/", "__"))
            d.mkdir(parents=True, exist_ok=True)
            (d / "log.txt").write_text("".join("TEXT %X\\n" % k for k in sorted(keys)), encoding="utf-8")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
'''


class TextConvert(unittest.TestCase):
    """Raw hook events (NDS script pcs, table ids) named through the project's own converter, both call forms."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        os.makedirs(Path(self.d, "tools"))
        Path(self.d, "tools", "conv.py").write_text(CONVERTER, encoding="utf-8")
        Path(self.d, "strings.tsv").write_text("rom.00A\t1000000A\nrom.00B\t1000000B\nmenu\t84B930\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_function_and_command_forms_keep_each_events_frame(self):
        events = [(900, "SCR A"), (850, "TAB 201419C 7C"), (700, "SCR B"), (650, "SCR A")]
        for spec in ("tools/conv.py:convert", f'"{sys.executable}" tools/conv.py {{in}} {{out}}'):
            reads, err = humanqa.convert_events(events, spec, self.d, press=950)
            self.assertIsNone(err, spec)
            self.assertEqual(reads, [("1000000A", 900), ("1000000B", 700), ("1000000A", 650)], spec)
        self.assertIn("no file", humanqa.convert_events(events, "tools/none.py:convert", self.d)[1])
        self.assertIn("{in}", humanqa.convert_events(events, "python tools/conv.py", self.d)[1])

    def test_report_named_at_filing_and_backfilled_by_retext(self):
        inbox = os.path.join(self.d, "inbox")
        stage = Path(inbox, "_incoming", "s")
        stage.mkdir(parents=True)
        Path(stage, "strings.tsv").write_text(Path(self.d, "strings.tsv").read_text())
        Path(stage, "log.txt").write_text("humanqa ready\nSCR A\nTAB 201419C 7C\nSCR B\n")

        def file_one(rid, frame, conv):
            sheet.write_png(str(stage / f"{rid}.png"), 1, 1, [b"\0\0\0"])
            (stage / f"{rid}.text.txt").write_text(f"TEXT 84B930 f{frame - 300}\n")
            (stage / f"{rid}.raw.txt").write_text(f"f{frame - 10}\tSCR B\nf{frame - 40}\tSCR A\n")
            (stage / f"{rid}.json").write_text(json.dumps({"id": rid, "frame": frame, "rewind_frame": None}))
            ctx = {"rom": "b.nds", "rom_sha1": "0" * 40, "strings": str(Path(self.d, "strings.tsv")), "ranges": None,
                   "hooks": [], "vars": [], "table": humanqa.load_strings(str(Path(self.d, "strings.tsv"))),
                   "script_dir": self.d, "no_prompt": True, "mask": humanqa.NOMASK, "text_convert": conv,
                   "root": self.d}
            return humanqa.finalize(str(stage / f"{rid}.json"), inbox, ctx)
        r1 = file_one("s_f0001000", 1000, "tools/conv.py:convert")
        self.assertEqual([(t["id"], t["frames_before"]) for t in r1["text"]],
                         [("rom.00B", 10), ("rom.00A", 40), ("menu", 300)])  # converted and Lua reads, merged
        self.assertEqual(r1["text_convert"], "tools/conv.py:convert")
        r2 = file_one("s_f0002000", 2000, None)  # filed before the project had a converter: raw.txt kept
        self.assertEqual([t["id"] for t in r2["text"]], ["menu"])
        self.assertTrue(Path(humanqa.report_dir(inbox, 2), "raw.txt").exists())
        cwd = os.getcwd()
        os.chdir(self.d)
        try:
            r = run(SCRIPTS / "humanqa.py", "--inbox", inbox, "retext", "--text-convert", "tools/conv.py:convert")
        finally:
            os.chdir(cwd)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([t["id"] for t in humanqa.load_report(inbox, 2)["text"]], ["rom.00B", "rom.00A", "menu"])
        # the session's coverage log, converted beside it: the tab counts what this session showed
        self.assertIn("coverage s: converted", r.stdout)
        import humanqa_ui
        cov = humanqa_ui.coverage(inbox, str(Path(self.d, "strings.tsv")), humanqa.NOMASK)
        self.assertEqual(cov["seen"], 2)


class Settled(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows refuses to move a file another handle holds open")
    def test_a_file_the_emulator_holds_is_copied_not_fatal(self):
        # PCSX-Redux QA fork qa-1 kept its PNG shot open: the move threw and the play session died
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "s.png"), os.path.join(d, "shot.png")
            Path(src).write_bytes(b"PNG")
            with open(src, "rb"):
                humanqa.move_settled(src, dst, wait=0.3)
            self.assertEqual(Path(dst).read_bytes(), b"PNG")
            humanqa.move_settled(src, os.path.join(d, "again.png"))  # free now: a real move
            self.assertFalse(os.path.exists(src))


class EmulatorCheck(unittest.TestCase):
    def test_release_fork_mixed_install_and_changed_emulator(self):
        with tempfile.TemporaryDirectory() as d:
            mesen = os.path.join(d, "mesen")
            os.makedirs(mesen)
            exe = os.path.join(mesen, "Mesen.exe")
            Path(exe).write_bytes(b"MZ stock")
            Path(mesen, "SOURCE.txt").write_text("mesen 2.1.0\nhttps://example.invalid\n")
            stock = humanqa.emulator_id("snes", exe)
            self.assertEqual((stock["release"], stock["fork"]), ("mesen 2.1.0", False))
            notes = humanqa.emulator_notes("snes", stock)
            self.assertTrue(len(notes) == 1 and notes[0].startswith("note: Mesen.exe is a stock build"), notes)
            # the fork: mesen-headless beside it; one copied in a month later reads as a mixed install
            head = os.path.join(mesen, "mesen-headless.exe")
            Path(head).write_bytes(b"MZ headless")
            Path(mesen, "SOURCE.txt").write_text("mesen qa-3\n")
            fork = humanqa.emulator_id("snes", exe)
            self.assertTrue(fork["fork"])
            self.assertEqual(humanqa.emulator_notes("snes", fork), [])
            os.utime(head, (fork["mtime"] + 40 * 86400,) * 2)
            mixed = humanqa.emulator_notes("snes", humanqa.emulator_id("snes", exe))
            self.assertTrue(mixed and "installed at different times" in mixed[0], mixed)
            # repro: same release says nothing; a newer one is named
            r = {"n": 4, "emulator": {"exe": "Mesen.exe", "release": "mesen qa-3", "fork": True, "size": 1}}
            self.assertIsNone(humanqa.emulator_changed(r, fork))
            fork["release"] = "mesen qa-4"
            self.assertIn("filed on Mesen.exe mesen qa-3; this replay runs on Mesen.exe mesen qa-4",
                          humanqa.emulator_changed(r, fork))
            self.assertIsNone(humanqa.emulator_changed({"n": 5}, fork))  # filed before reports recorded it


class Noting(unittest.TestCase):
    def test_report_waits_for_its_note_only_while_the_session_lives(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        self.assertTrue(humanqa.noting({"noting": os.getpid()}))
        self.assertFalse(humanqa.noting({"noting": dead.pid}))  # session stopped mid-note: the report counts
        self.assertFalse(humanqa.noting({}))


class Platforms(unittest.TestCase):
    """PS1/NDS bundles: the rewind state is a ring file named in the JSON, the save comes from the session."""
    def test_disk_ring_bundle_and_builds(self):
        import humanqa_ui
        with tempfile.TemporaryDirectory() as d:
            inbox, stage = os.path.join(d, "inbox"), Path(d, "inbox", "_incoming", "s")
            stage.mkdir(parents=True)
            ring = Path(d, "ring3.dst")
            ring.write_bytes(b"RING")
            card = Path(d, "beet.dsv")
            card.write_bytes(b"\0" * 4)
            rid = "s_f0000500"
            sheet.write_png(str(stage / f"{rid}.png"), 1, 1, [b"\0\0\0"])
            for suffix, data in ((".now.dst", b"NOW"), (".route.txt", b"10 t128,88\n"), (".text.txt", b"")):
                (stage / (rid + suffix)).write_bytes(data)
            (stage / f"{rid}.json").write_text(json.dumps(
                {"id": rid, "frame": 500, "rewind_frame": 360, "system": "nds", "state_ext": "dst",
                 "rewind_path": str(ring).replace("\\", "/")}))
            ctx = {"rom": "b.nds", "rom_sha1": "0" * 40, "strings": None, "ranges": None, "hooks": [], "vars": [],
                   "table": {}, "script_dir": d, "no_prompt": True, "mask": humanqa.NOMASK, "system": "nds",
                   "save_file": str(card)}
            r = humanqa.finalize(str(stage / f"{rid}.json"), inbox, ctx)
            rd = humanqa.report_dir(inbox, r["n"])
            self.assertEqual(sorted(os.listdir(rd)), ["now.dst", "report.json", "rewind.dst", "route.txt",
                                                      "save.dsv", "shot.png", "text.txt"])
            self.assertEqual(Path(humanqa.state_file(rd, "rewind")).read_bytes(), b"RING")
            self.assertEqual(humanqa.save_file(rd), os.path.join(rd, "save.dsv"))
            self.assertEqual(r["system"], "nds")
            # the tab offers every system's build, a disc by its .cue only
            os.makedirs(Path(d, "proj", "build", "cd"))
            for n in ("a.sfc", "b.gba", "c.nds", "cd/d.cue", "cd/d.bin", "notes.txt"):
                Path(d, "proj", "build", n).write_bytes(b"x")
            cwd = os.getcwd()
            os.chdir(Path(d, "proj"))
            try:
                names = sorted(os.path.basename(p) for p in humanqa_ui.builds())
            finally:
                os.chdir(cwd)
            self.assertEqual(names, ["a.sfc", "b.gba", "c.nds", "d.cue"])

    def test_live_lua_is_lib_core_backend_hooks(self):
        with tempfile.TemporaryDirectory() as d:
            hook = Path(d, "h.lua")
            hook.write_text("-- project hook\n")
            out = Path(d, "live.lua")
            for lib, backend in (("mesen_lib.lua", "humanqa.lua"), ("pcsx_lib.lua", "humanqa_pcsx.lua"),
                                 ("desmume_lib.lua", "humanqa_desmume.lua"), ("pcsx2_lib.lua", "humanqa_pcsx2.lua")):
                humanqa.write_lua(str(out), "LIVE = true", lib, backend, [str(hook)])
                text = out.read_text(encoding="utf-8")
                marks = [text.index(m) for m in ("LIVE = true", "function L.write_file", "function HQ.start",
                                                 "HQ.start({", "-- project hook")]
                self.assertEqual(marks, sorted(marks), backend)


def ps2_iso(path, boot=b"BOOT2 = cdrom0:\\SLPS_000.00;1\r\n"):
    """The least ISO9660 that emu.is_ps2 reads: a volume descriptor, a root directory, SYSTEM.CNF."""
    img = bytearray(24 * 2048)
    name = b"SYSTEM.CNF;1"
    rec = bytearray(33 + len(name) + (len(name) + 1) % 2)
    rec[0], rec[32] = len(rec), len(name)
    struct.pack_into("<I", rec, 2, 21)
    struct.pack_into("<I", rec, 10, len(boot))
    rec[33:33 + len(name)] = name
    img[16 * 2048:16 * 2048 + 6] = b"\x01CD001"
    struct.pack_into("<I", img, 16 * 2048 + 158, 20)
    struct.pack_into("<I", img, 16 * 2048 + 166, 2048)
    img[20 * 2048:20 * 2048 + len(rec)] = rec
    img[21 * 2048:21 * 2048 + len(boot)] = boot
    Path(path).write_bytes(img)


class PS2(unittest.TestCase):
    def test_disc_images_are_told_apart(self):
        import humanqa_ui
        with tempfile.TemporaryDirectory() as d:
            ps2, ps1 = os.path.join(d, "a.iso"), os.path.join(d, "b.iso")
            ps2_iso(ps2)
            ps2_iso(ps1, b"BOOT = cdrom:\\SLPS_000.00;1\r\n")
            self.assertEqual((humanqa.system_of(ps2), humanqa.system_of(ps1)), ("ps2", "psx"))
            self.assertEqual(humanqa.system_of(os.path.join(d, "gone.cue")), "psx")  # a deleted build: by extension
            # a PS2 report is never opened on a PS1 build that happens to be newer
            with mock.patch.object(humanqa_ui, "builds", lambda: [ps1, ps2]):
                self.assertEqual(humanqa_ui.check_build({"rom": "old.iso", "system": "ps2"}, None), ps2)

    def test_rewind_state_keeps_its_own_memory_card(self):
        with tempfile.TemporaryDirectory() as d:
            inbox, stage = os.path.join(d, "inbox"), Path(d, "inbox", "_incoming", "s")
            stage.mkdir(parents=True)
            ring, card, rid = Path(d, "ring3.p2s"), Path(d, "memcard1.ps2"), "s_f0000500"
            ring.write_bytes(b"RING")
            Path(d, "ring3.p2s.card").write_bytes(b"BEFORE SAVING")
            card.write_bytes(b"AT THE PRESS")
            sheet.write_png(str(stage / f"{rid}.png"), 1, 1, [b"\0\0\0"])
            for suffix, data in ((".now.p2s", b"NOW"), (".route.txt", b"10 cross+lx=-0.52\n"), (".text.txt", b"")):
                (stage / (rid + suffix)).write_bytes(data)
            (stage / f"{rid}.json").write_text(json.dumps(
                {"id": rid, "frame": 500, "rewind_frame": 360, "system": "ps2", "state_ext": "p2s",
                 "rewind_path": str(ring).replace("\\", "/")}))
            ctx = {"rom": "b.iso", "rom_sha1": "0" * 40, "strings": None, "ranges": None, "hooks": [], "vars": [],
                   "table": {}, "script_dir": d, "no_prompt": True, "mask": humanqa.NOMASK, "system": "ps2",
                   "save_file": str(card)}
            r = humanqa.finalize(str(stage / f"{rid}.json"), inbox, ctx)
            rd = humanqa.report_dir(inbox, r["n"])
            self.assertEqual(Path(humanqa.state_file(rd, "rewind")).read_bytes(), b"RING")
            self.assertEqual(Path(humanqa.save_file(rd)).read_bytes(), b"AT THE PRESS")
            sav = humanqa.rewind_card(rd)
            self.assertEqual((sav[0], Path(sav[1]).read_bytes()), ("--sav", b"BEFORE SAVING"))
            self.assertEqual(humanqa.rewind_card(d), [])

    def test_play_needs_the_fork_with_a_window(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d, emu.PS2_HEADLESS)
            exe.write_bytes(b"MZ qa-1")
            a = argparse.Namespace(emu=str(exe), var=[], hook=[], sav=None)
            with self.assertRaises(SystemExit) as e:
                humanqa.launch_pcsx2(a, "g.iso", {}, d)
            self.assertIn("qa-2 or later", str(e.exception))
            exe.write_bytes(b"MZ --pause-unfocused")
            bios = Path(d, "ps2-bios.bin")
            bios.write_bytes(b"")
            with mock.patch.dict(os.environ, {"PS2_BIOS": str(bios)}), \
                    mock.patch.object(humanqa.subprocess, "Popen") as popen:
                _, card, _, kept = humanqa.launch_pcsx2(a, "g.iso", {}, d)
            cmd = popen.call_args[0][0]
            self.assertEqual(cmd[:2] + cmd[4:6], [str(exe), "g.iso", "--bios", str(bios)])
            self.assertIn("--play", cmd)
            self.assertEqual((card, kept), (os.path.join(d, "memcard1.ps2"),) * 2)
            self.assertEqual(humanqa.emulator_notes("ps2", humanqa.emulator_id("ps2", str(exe))), [])


class ReportKey(unittest.TestCase):
    def swap_key(self, hotkey, ini=""):
        cp = configparser.RawConfigParser(strict=False)
        cp.optionxform = str
        cp.read_string(ini)
        humanqa.free_desmume_key(cp, hotkey)
        return cp.get("Hotkeys", "LCDsSwap", fallback=None)

    def test_page_down_no_longer_swaps_desmume_screens(self):
        self.assertEqual(self.swap_key("PageDown"), "0")
        self.assertEqual(self.swap_key("Page Down", "[Hotkeys]\nLCDsSwap=34\n"), "0")
        self.assertEqual(self.swap_key("PageDown", "[Hotkeys]\nLCDsSwap=112\n"), "112")  # the user's own key stays
        self.assertIsNone(self.swap_key("Insert"))


class AcceptAndCoverage(unittest.TestCase):
    def test_verify_keeps_the_fix_builds_frame_and_coverage_groups_sessions(self):
        import humanqa_ui
        with tempfile.TemporaryDirectory() as d:
            inbox = os.path.join(d, "inbox")
            Inbox.stage(None, inbox, "s_f0000100", 100)
            ctx = {"rom": "t.sfc", "rom_sha1": "0" * 40, "strings": None, "ranges": None, "hooks": [], "vars": [],
                   "table": {}, "script_dir": d, "no_prompt": True, "mask": humanqa.NOMASK}
            r = humanqa.finalize(os.path.join(inbox, "_incoming", "s", "s_f0000100.json"), inbox, ctx)
            rd = humanqa.report_dir(inbox, 1)
            for name, px in (("orig", b"\x01\x01\x01"), ("new", b"\x02\x02\x02")):
                sheet.write_png(os.path.join(rd, "repro", name, "final.png"), 1, 1, [px])
            r["repros"] = [{"rom": "new.sfc", "sha1": "n", "same": False, "compare": "repro/new/compare.png"},
                           {"rom": "t.sfc", "sha1": "0", "same": True, "compare": "repro/orig/compare.png"}]
            self.assertEqual(humanqa.snapshot_accepted(inbox, r)["rom"], "new.sfc")  # the fix build, not the newest
            self.assertEqual(sheet.read_png(os.path.join(rd, "accepted.png"))[3][0], b"\x02\x02\x02")
            r["repros"] = []
            self.assertIsNone(humanqa.snapshot_accepted(inbox, r))
            self.assertNotIn("accepted", r)
            # coverage: two sessions; the old one mapped by its own strings.tsv copy (text moved since)
            Path(d, "strings.tsv").write_text("r001_01\t848000\nr001_02\t848100\nb04_B930\t84B930\n")
            for sess, log, strings in (("old", "TEXT 849000 f5\n", "r001_01\t849000\n"), ("new", "TEXT 84B930 f9\n", None)):
                os.makedirs(os.path.join(inbox, "_incoming", sess))
                Path(inbox, "_incoming", sess, "log.txt").write_text(log)
                if strings:
                    Path(inbox, "_incoming", sess, "strings.tsv").write_text(strings)
            cov = humanqa_ui.coverage(inbox, str(Path(d, "strings.tsv")), humanqa.NOMASK)
            self.assertEqual((cov["seen"], cov["total"]), (2, 3))
            self.assertEqual([(g["name"], g["seen"], g["unseen"]) for g in cov["groups"]],
                             [("r001", 1, ["r001_02"]), ("b04", 1, [])])


class Tab(unittest.TestCase):
    """humanqa_ui (the Orca tab): user actions land in history with by=user and watch reports them."""
    def setUp(self):
        import threading
        import urllib.request
        import humanqa_ui
        from http.server import ThreadingHTTPServer
        self.urllib = urllib.request
        self.tmp = tempfile.mkdtemp()
        self.inbox = os.path.join(self.tmp, "inbox")
        Inbox.stage(None, self.inbox, "s_f0000100", 100)
        ctx = {"rom": os.path.join(self.tmp, "t.sfc"), "rom_sha1": "0" * 40, "strings": None, "ranges": None,
               "hooks": [], "vars": [], "table": {}, "script_dir": self.tmp, "no_prompt": True, "mask": humanqa.NOMASK}
        humanqa.finalize(os.path.join(self.inbox, "_incoming", "s", "s_f0000100.json"), self.inbox, ctx)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        port = self.server.server_address[1]
        opts = type("O", (), {"rom": None, "port": port, "play_arg": []})()
        self.server.RequestHandlerClass = humanqa_ui.make_handler(self.inbox, humanqa_ui.Session(), opts)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, path, body=None, origin=None):
        import urllib.error
        req = self.urllib.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                                  headers={"Content-Type": "application/json", **({"Origin": origin} if origin else {})})
        try:
            with self.urllib.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_second_project_gets_the_next_port(self):
        import contextlib
        import io
        from unittest import mock
        import humanqa_ui
        with humanqa_ui.Server(("127.0.0.1", 0), None) as first:
            port = first.server_address[1]
            opts = type("O", (), {"rom": None, "port": port, "inbox": self.inbox, "orca": False})()
            with mock.patch.object(humanqa_ui.Server, "serve_forever"), contextlib.redirect_stdout(io.StringIO()):
                humanqa_ui.serve(opts)
            self.assertGreater(opts.port, port)

    def test_actions_history_watch_and_guards(self):
        code, page = self.call("/")
        self.assertEqual(code, 200)
        self.assertIn(b"Human QA", page)
        code, helptext = self.call("/help")
        self.assertEqual(code, 200)
        self.assertIn(b"Press **Page Down**", helptext)
        code, data = self.call("/api/state")
        self.assertEqual(json.loads(data)["reports"][0]["n"], 1)
        self.assertEqual(self.call("/files/1/shot.png")[0], 200)
        self.assertEqual(self.call("/files/1/now.mss")[0], 404)  # only images, by name
        self.assertEqual(self.call("/files/1/..%2Freport.json")[0], 404)
        self.assertEqual(self.call("/api/report/1", {"action": "reject"})[0], 400)  # sending back needs a reason
        self.assertEqual(self.call("/api/report/1", {"action": "box", "box": [1, 2]})[0], 400)
        self.assertEqual(self.call("/api/report/1", {"action": "verify"}, origin="https://evil.example")[0], 403)
        rebound = self.urllib.Request(self.url + "/api/state", headers={"Host": "evil.example:8765"})
        with self.assertRaises(Exception) as cm:  # DNS rebinding: same IP, foreign Host
            self.urllib.urlopen(rebound)
        self.assertEqual(getattr(cm.exception, "code", None), 403)
        self.assertEqual(self.call("/api/session", {"action": "start", "rom": "C:/Windows/notepad.exe"})[0], 400)
        r = humanqa.load_report(self.inbox, 1)
        humanqa.add_history(r, "fixed", "shortened")
        humanqa.save_report(self.inbox, r)
        seen = {k for k, _ in humanqa.user_events(humanqa.load_report(self.inbox, 1))}
        self.assertEqual(self.call("/api/report/1", {"action": "box", "box": [10, 20, 30, 8]})[0], 200)
        self.assertEqual(self.call("/api/report/1", {"action": "reject", "note": "still clipped"})[0], 200)
        r = humanqa.load_report(self.inbox, 1)
        self.assertEqual((r["status"], r["box"]), ("open", [10, 20, 30, 8]))
        self.assertEqual([h["by"] for h in r["history"]], ["agent", "user", "user"])
        new = [line for k, line in humanqa.user_events(r) if k not in seen]
        self.assertEqual(len(new), 2)
        self.assertTrue(new[1].startswith("REOPENED 001 [open] still clipped"), new)
        out = run(SCRIPTS / "humanqa.py", "--inbox", self.inbox, "show", "1").stdout
        self.assertIn("boxed x=10 y=20 w=30 h=8", out)

    def test_delete_removes_the_files_and_keeps_the_number(self):
        d = Path(humanqa.report_dir(self.inbox, 1))
        (d / "repro" / "a").mkdir(parents=True)
        r = humanqa.load_report(self.inbox, 1)
        humanqa.save_report(self.inbox, dict(r, noting=os.getpid()))
        self.assertEqual(self.call("/api/report/1", {"action": "delete"})[0], 409)  # its note is being typed
        humanqa.save_report(self.inbox, r)
        self.assertEqual(self.call("/api/report/1", {"action": "delete"})[0], 200)
        self.assertEqual([(p.name, p.stat().st_size) for p in d.iterdir()], [("deleted", 0)])
        self.assertEqual(json.loads(self.call("/api/state")[1])["reports"], [])
        self.assertEqual(self.call("/api/report/1", {"action": "delete"})[0], 404)
        with self.assertRaises(SystemExit):  # an agent's repro that ends now doesn't bring it back
            humanqa.save_report(self.inbox, r)
        Inbox.stage(None, self.inbox, "s_f0000200", 200)
        ctx = {"rom": r["rom"], "rom_sha1": r["rom_sha1"], "strings": None, "ranges": None, "hooks": [], "vars": [],
               "table": {}, "script_dir": self.tmp, "no_prompt": True, "mask": humanqa.NOMASK}
        new = humanqa.finalize(os.path.join(self.inbox, "_incoming", "s", "s_f0000200.json"), self.inbox, ctx)
        self.assertEqual(new["n"], 2)

    def test_fix_after_play_holds_watch_until_the_session_ends(self):
        import threading
        import time
        self.assertEqual(self.call("/api/prefs", {"fix_when": "soon"})[0], 400)
        self.assertEqual(self.call("/api/prefs", {"fix_when": "after"})[0], 200)
        st = json.loads(self.call("/api/state")[1])
        self.assertEqual((st["prefs"]["fix_when"], st["playing"]), ("after", False))
        game = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # stands in for play
        try:
            humanqa.set_playing(self.inbox, {"pid": game.pid, "session": "s", "rom": "t.sfc", "system": "snes"})
            humanqa.set_playing(self.inbox, None)  # another process's live session: its marker stays
            self.assertTrue(json.loads(self.call("/api/state")[1])["playing"])
            self.assertEqual(run(SCRIPTS / "humanqa.py", "--inbox", self.inbox, "fix-when").stdout.strip(),
                             "after  (playing t.sfc now)")
            w = subprocess.Popen([sys.executable, "-X", "utf8", str(SCRIPTS / "humanqa.py"), "--inbox", self.inbox,
                                  "watch"], stdout=subprocess.PIPE, text=True, encoding="utf-8")
            lines = []
            threading.Thread(target=lambda: [lines.append(x.strip()) for x in w.stdout], daemon=True).start()
            try:
                for _ in range(50):  # watch is up (and has taken report 001 as already known)
                    if any(x.startswith("HOLDING") for x in lines):
                        break
                    time.sleep(0.2)
                self.assertTrue(any(x.startswith("HOLDING") for x in lines), lines)
                ctx = {"rom": "t.sfc", "rom_sha1": "0" * 40, "strings": None, "ranges": None, "hooks": [],
                       "vars": [], "table": {}, "script_dir": self.tmp, "no_prompt": True, "mask": humanqa.NOMASK}
                humanqa.finalize(str(Inbox.stage(None, self.inbox, "s_f0000200", 200)), self.inbox, ctx)
                time.sleep(2.5)
                self.assertFalse(any(x.startswith("REPORT") for x in lines), lines)  # held while playing
                game.kill()
                game.wait()
                for _ in range(50):
                    if any(x.startswith("REPORT 002") for x in lines):
                        break
                    time.sleep(0.2)
                i = next(i for i, x in enumerate(lines) if x.startswith("SESSION ENDED"))
                self.assertEqual(lines[i], "SESSION ENDED: 1 new item(s) to work through now")
                self.assertTrue(lines[i + 1].startswith("REPORT 002"), lines)
            finally:
                w.kill()
                w.wait()
        finally:
            game.kill()


@unittest.skipUnless(os.environ.get("MESEN"), "set MESEN to a Mesen.exe to run the live capture on a tiny ROM")
class Capture(unittest.TestCase):
    def test_report_has_rom_text_address_route_and_replays_exactly(self):
        # last-battle: an $84 ROM range came back as $82:824A (Mesen hands ROM callbacks the PRG offset, mesen_lib
        # converted it again as a CPU address), so no report ever named a string
        rom = bytearray(0x40000)  # LoROM, 8 banks: $84:B930 = file 0x23930
        code = bytes.fromhex("7818FB" "A90185" "00" "AF30B984" "E600" "80F8")
        # sei clc xce; lda #$01 sta $00 (dp); loop: lda $84B930; inc $00; bra loop (frame-varying RAM, one read)
        rom[0:len(code)] = code
        rom[0x23930:0x23934] = b"TXT\xff"
        rom[0x7FC0:0x7FD8] = b"HUMANQA TEST".ljust(21) + b"\x20\x00\x08"
        rom[0x7FFC:0x7FFE] = (0x8000).to_bytes(2, "little")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.sfc").write_bytes(rom)
            # a project hook of each kind: an old one logging a raw line once per run, a new one using L.event
            Path(d, "hook.lua").write_text(
                "local seen = {}\nL.on_frame(function(f)\n"
                "  if f == 20 and not seen.x then seen.x = true; L.log('SCR 8D0') end\n"
                "  if f == 30 or f == 45 then if L.event then L.event('TAB 201419C 7C') end end\nend)\n")
            r = run(SCRIPTS / "emu.py", "t.sfc", "--out", "out", "--frames", "80", "--script",
                    SCRIPTS / "lua" / "humanqa_core.lua", "--script", SCRIPTS / "lua" / "humanqa.lua", "--var", "SESSION='t'", "--var", "REPORT_AT={[50]=true}",
                    "--var", "RING_EVERY=10", "--var", "MIN_BACK=15", "--var", "QA_RANGES='848000-84FFFF'",
                    "--script", "hook.lua", cwd=d)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = Path(d, "out")
            meta = json.loads((out / "t_f0000050.json").read_text())
            self.assertEqual((meta["frame"], meta["rewind_frame"]), (50, 30))
            self.assertIn("TEXT 84B930", (out / "t_f0000050.text.txt").read_text())
            # raw events, newest frame each (L.event at 45 refreshed 30); log.txt has each line once, as before
            self.assertEqual((out / "t_f0000050.raw.txt").read_text().splitlines(),
                             ["f45\tTAB 201419C 7C", "f20\tSCR 8D0"])
            log = (out / "log.txt").read_text()
            self.assertEqual((log.count("TAB 201419C 7C"), log.count("SCR 8D0")), (1, 1))
            route = (out / "t_f0000050.route.txt").read_text().split()
            self.assertEqual(sum(int(n) for n in route[0::2]), 20)
            r = run(SCRIPTS / "emu.py", "t.sfc", "--out", "rep", "--state-in", out / "t_f0000050.rewind.mss",
                    "--route", out / "t_f0000050.route.txt", cwd=d)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(sheet.diff(sheet.read_png(str(out / "t_f0000050.png")),
                                        sheet.read_png(str(Path(d, "rep", "final.png")))), 0.0)
            self.assertTrue(re.search(r"humanqa ready", (out / "log.txt").read_text()))


@unittest.skipUnless(os.environ.get("PCSX2_QA") and os.environ.get("PS2_GAME"),
                     "set PCSX2_QA (pcsx2-headless.exe, qa-2 or later), PS2_GAME (a disc image) and PS2_BIOS")
class PS2Capture(unittest.TestCase):  # not a game showing a video at frames 300-700: states resume those a few frames off
    def test_a_played_report_replays_exactly(self):
        exe, game, popen = os.environ["PCSX2_QA"], os.environ["PS2_GAME"], subprocess.Popen

        def unfocused(cmd, *a, **k):  # the window opens behind the desktop: it must not wait for the focus
            return popen([c for c in cmd if c != "--pause-unfocused"] if isinstance(cmd, list) else cmd, *a, **k)

        with tempfile.TemporaryDirectory() as d:
            quit_ = Path(d, "quit.lua")
            quit_.write_text("L.on_frame(function(f) if f == 800 then pcsx2.quit(0) end end)\n")
            with mock.patch.object(subprocess, "Popen", unfocused), \
                    mock.patch.object(humanqa, "bring_to_front", lambda *a, **k: True):
                humanqa.main(["--inbox", d, "play", game, "--emu", exe, "--no-prompt", "--hook", str(quit_),
                              "--var", "REPORT_AT={[700]=true}"])
            rd = humanqa.report_dir(d, 1)
            for name in ("rewind.p2s", "now.p2s", humanqa.REWIND_CARD, "card.ps2", "route.txt"):
                self.assertTrue(os.path.getsize(os.path.join(rd, name)), name)
            rows = sheet.read_png(os.path.join(rd, "shot.png"))[3]
            self.assertGreater(len({bytes(r) for r in rows}), 8, "a blank frame proves nothing: use another PS2_GAME")
            humanqa.main(["--inbox", d, "repro", "1", "--emu", exe])
            self.assertEqual(humanqa.load_report(d, 1)["repros"][-1]["verdict"], "exact")


if __name__ == "__main__":
    unittest.main()
