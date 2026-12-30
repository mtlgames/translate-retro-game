"""Regression fixtures for the promoted script gotchas; no ROMs or emulator processes needed."""
import importlib.util
import io
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import boxes as boxes_mod
import emu
import fetch_emu
import gim
import psp
import qa_gate
import review_agent
import romdiff

spec = importlib.util.spec_from_file_location("batches", SCRIPTS.parent / "assets/batches.py")
batches = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batches)


class Gotchas(unittest.TestCase):
    def test_compare_fits_a_play_step_shot_to_an_emu_frame(self):
        # yggdra: play.py --route replay vs the step shot came out 256 px beside 514 px, crops misaligned
        import sheet
        img = (2, 2, 3, [bytes([1] * 3 + [2] * 3), bytes([3] * 3 + [4] * 3)])
        with tempfile.TemporaryDirectory() as d:
            sheet.sheet([sheet.zoom(img, 2)], 1, os.path.join(d, "0001.png"))  # as play.py writes a step
            step = sheet.read_png(os.path.join(d, "0001.png"))
        self.assertEqual(sheet.fit(step, 2, 2)[3], img[3])
        self.assertEqual(sheet.fit(img, 4, 4)[:2], (4, 4))

    def test_known_run_survives_skipping_a_code_argument(self):
        # yggdra: once {col:1}'s argument byte was skipped, the known noise run at 6E31 started at 6E32 and failed the gate
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.tbl").write_text("FC={col:1}\n10=ね\n11=こ\n12=が\n13=す\n14=き\n15=だ\nFF={end}\n", encoding="utf-8")
            Path(d, "t.bin").write_bytes(bytes([0xFF, 0xFC, 0x14, 0x10, 0x11, 0x12, 0x13, 0x15, 0xFF]))
            Path(d, "t.known").write_text("2 noise, as the old scan started it\n", encoding="utf-8")
            r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / "jp_left.py"), "t.bin", "--tbl", "t.tbl",
                                "--known", "t.known"], cwd=d, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_verdict_order_survives_a_copy(self):
        # yggdra: cp -r of work/qa reset the verdict mtimes; 4 later "fixed" lines lost to older "issue" lines
        import shutil
        with tempfile.TemporaryDirectory() as d:
            v = Path(d, "verdicts"); v.mkdir()
            Path(v, "s1.tsv").write_text("x\tissue\tclipped\n", encoding="utf-8"); os.utime(v / "s1.tsv", (100, 100))
            Path(v, "a_fix.tsv").write_text("x\tfixed\tok now\n", encoding="utf-8"); os.utime(v / "a_fix.tsv", (200, 200))
            self.assertEqual(qa_gate.read_verdicts(str(v))["x"][0], "fixed")
            c = Path(d, "copy"); shutil.copytree(v, c)
            os.utime(c / "s1.tsv", (300, 300))  # the copy's order: issue now looks newest
            self.assertEqual(qa_gate.read_verdicts(str(c))["x"][:2], ("fixed", "ok now"))
            self.assertEqual(qa_gate.read_verdicts(str(c))["x"][3], 200)

    def test_new_manifest_rejects_old_verdict_and_preserves_unchanged_time(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "sheet.png").write_bytes(b"pixels")
            (root / "verdicts").mkdir()
            verdict = root / "verdicts/old.tsv"
            verdict.write_text("sheet\tok\n")
            os.utime(verdict, (10, 10))
            man = str(root / "manifest.tsv")
            with patch.object(qa_gate.time, "time", return_value=100):
                qa_gate.init(man, [d], "*.png")
            self.assertEqual(qa_gate.problems(man, str(verdict.parent))[1], ["sheet"])
            with patch.object(qa_gate.time, "time", return_value=200):
                qa_gate.init(man, [d], "*.png")
            self.assertEqual(qa_gate.read_manifest(man)["sheet"][2], 100)

    def test_qa_gate_sees_a_new_build_behind_the_same_cue(self):  # kaitou-ranma: scope listed nothing after a change
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "g.cue").write_text('FILE "g (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\nFILE "g (Track 2).bin" BINARY\n')
            for n in (1, 2):
                (d / f"g (Track {n}).bin").write_bytes(b"one")
            (d / "tour").mkdir()
            (d / "tour/a_sheet.png").write_bytes(b"x")
            man = str(d / "manifest.tsv")
            qa_gate.init(man, [str(d / "tour")], "*sheet*.png", build=str(d / "g.cue"))
            self.assertEqual(qa_gate.stale_sheets(man), {})
            (d / "g (Track 2).bin").write_bytes(b"two")
            self.assertIn("a_sheet", qa_gate.stale_sheets(man))

    @unittest.skipUnless(os.name == "nt", "Windows handles")
    def test_dead_stdin_does_not_stop_captured_calls(self):  # 19 of 22 failed phase checks were this WinError 6
        import msvcrt
        for lib, mod in ((SCRIPTS, "nostdin"), (SCRIPTS, "clean"), (SCRIPTS.parent / "assets", "skill")):
            code = (f"import sys; sys.path.insert(0, {str(lib)!r}); import {mod}, subprocess; "
                    "sys.exit(subprocess.run([sys.executable, '-V'], capture_output=True).returncode)")
            si = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES, hStdInput=0x7FF0)
            with tempfile.TemporaryFile() as out:
                os.set_inheritable(out.fileno(), True)
                si.hStdOutput = si.hStdError = msvcrt.get_osfhandle(out.fileno())
                r = subprocess.run([sys.executable, "-c", code], startupinfo=si, close_fds=False,
                                   env={**os.environ, "TRANSLATE_SKILL": str(SCRIPTS.parent)})
                out.seek(0)
                self.assertEqual(r.returncode, 0, out.read().decode("utf-8", "replace"))

    def test_qa_gate_init_into_a_new_folder(self):
        # gloria-union-en: init work/qa/<new>/manifest.tsv died in git_root (WinError 267: cwd did not exist yet)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "sheet.png").write_bytes(b"pixels")
            man = Path(d, "new", "manifest.tsv")
            with patch("builtins.print"):
                qa_gate.main(["init", str(man), d, "--glob", "*.png"])
            self.assertIn("sheet", qa_gate.read_manifest(str(man)))
            # a rerun with fewer pages deleted sheet.png: its entry stayed NO VERDICT forever
            (Path(d) / "sheet.png").unlink()
            with patch("builtins.print"):
                qa_gate.main(["init", str(man), d, "--glob", "*.png"])
            self.assertNotIn("sheet", qa_gate.read_manifest(str(man)))

    def test_palette_before_image_does_not_leak_between_pictures(self):
        def block(kind, payload):
            return struct.pack("<HHIII", kind, 0, 16 + len(payload), 0, 16) + payload

        def data(fmt, width):
            raw = bytearray(48)
            struct.pack_into("<HHHHHHHHH", raw, 0, 48, 0, fmt, 0, width, 1, 8, 0, 0)
            struct.pack_into("<III", raw, 24, 0, 48, 48)
            return raw

        image = block(4, data(5, 1))
        p1, p2 = block(5, data(3, 16)), block(5, data(3, 32))
        for first, second in ((image + p1, p2 + image), (p1 + image, image + p2)):
            raw = b"MIG.00.1PSP".ljust(16, b"\0") + block(2, block(3, first) + block(3, second))
            images = gim.parse(raw)
            self.assertEqual([i.pal[1] for i in images], [16, 32])

    def test_psp_rerun_clears_the_old_runs_shots(self):
        # gloria-union-en: a shorter PSP rerun into the same --out put the old run's later frames on its --sheet
        with tempfile.TemporaryDirectory() as d:
            for n in ("f003600.png", "sheet_2.png", "final.png"):
                Path(d, n).write_bytes(b"old")
            with patch.object(emu, "is_psp", return_value=True), patch.object(psp, "main"):
                emu.main(["game.iso", "--out", d, "--frames", "60"])
            self.assertEqual(sorted(os.listdir(d)), [])

    def test_websocket_close_and_non_utf8_log(self):
        ws = psp.WS.__new__(psp.WS)
        payload = b'{"event":"log","text":"\x82\xa0"}'
        ws.buf = bytes([0x81, len(payload)]) + payload
        self.assertEqual(ws.recv()["event"], "log")
        class BytesShim:   # gloria-union-en gu.py's psp.json replacement calls data.decode(): a str broke every warp
            dumps = staticmethod(json.dumps)
            loads = staticmethod(lambda data: json.loads(data.decode("utf-8", "replace")))
        ws.buf = bytes([0x81, 15]) + b'{"event":"ok"}'.ljust(15)
        with patch.object(psp, "json", BytesShim):
            self.assertEqual(ws.recv()["event"], "ok")
        ws.buf = b"\x88\x00"
        with self.assertRaises(EOFError):
            ws.recv()

    def test_psp_failed_start_kills_the_emulator(self):
        # gloria-union-en: a missing --state left PPSSPPHeadless running and holding the ISO (run was still None)
        class FakeWS:
            def __init__(self, *a, **k): pass
            def call(self, ev, **k):
                if ev == "game.state.load": raise RuntimeError("LoadStateDoesntExist")
                return {"game": True, "us": 0}
        with tempfile.TemporaryDirectory() as d, patch.object(psp, "WS", FakeWS), \
                patch.object(psp.subprocess, "Popen") as popen, patch.object(psp.atexit, "register") as at_exit, \
                patch.object(psp, "kill_tree") as kill:
            popen.return_value.poll.return_value = None
            popen.return_value.stdout = io.BytesIO()
            with self.assertRaisesRegex(RuntimeError, "LoadStateDoesntExist"):
                psp.Run("emu.exe", "game.iso", d, state="missing.ppst")
            kill.assert_called_once()
            popen.return_value.stdout = io.BytesIO()
            run = psp.Run("emu.exe", "game.iso", d)   # a probe that never calls close(): killed at interpreter exit
            at_exit.assert_called_with(run.close)
            run.close()

    def test_fetch_uses_explicit_ca_bundle_and_reports_certificate_failure(self):
        import ssl
        import urllib.error
        with patch.dict(os.environ, {"SSL_CERT_FILE": "trusted.pem"}), \
                patch.object(fetch_emu.ssl, "create_default_context") as context, \
                patch.object(fetch_emu.urllib.request, "urlopen") as request:
            request.side_effect = urllib.error.URLError(ssl.SSLCertVerificationError("untrusted"))
            with self.assertRaisesRegex(SystemExit, "SSL_CERT_FILE"):
                fetch_emu.get("https://example.invalid/fixture")
            context.assert_called_once_with(cafile="trusted.pem")

    def test_mesen_saves_and_config_are_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source, out = root / "source", root / "run"
            source.mkdir(); out.mkdir()
            exe = source / "Mesen.exe"
            exe.write_bytes(b"fixture")
            config = source / "settings.json"
            config.write_text('{"Preferences":{"SaveDataFolder":"shared"},"Snes":{"RamPowerOnState":"Random",'
                              '"DisableFrameSkipping":false},"Debug":{"ScriptWindow":{"ScriptTimeout":1}}}')  # GUI-saved
            private, saves = emu.mesen_run(str(exe), str(out))
            Path(saves, "game.sav").write_bytes(b"old run")
            # the first runtime's cleanup failed (a parallel run had Mesen open: Windows locks every link to it)
            with patch.object(emu.os, "remove", side_effect=PermissionError("in use")):
                private2, saves2 = emu.mesen_run(str(exe), str(out))
            self.assertNotEqual(saves, saves2)
            self.assertEqual(list(Path(saves2).iterdir()), [])
            self.assertEqual(json.loads(config.read_text())["Preferences"]["SaveDataFolder"], "shared")
            cfg = json.loads(Path(private2).with_name("settings.json").read_text())
            self.assertEqual(cfg["Preferences"]["SaveDataFolder"], saves2)
            self.assertEqual(cfg["Snes"]["RamPowerOnState"], "AllZeros")  # random WRAM made one route diverge per run
            self.assertTrue(cfg["Snes"]["DisableFrameSkipping"] and cfg["Gba"]["DisableFrameSkipping"])  # skipped frames made shots repeat a stale frame
            self.assertIs(cfg["Gba"]["BlendFrames"], False)  # maer: every GBA shot at half brightness
            self.assertGreater(cfg["Debug"]["ScriptWindow"]["ScriptTimeout"], 1)  # Hachiemon: 1 s killed tour scenes
            self.assertEqual(Path(private).read_bytes(), b"fixture")
            # Each kept runtime holds a hard link to Mesen.exe; NTFS stops at 1024, then every run is a full copy
            Path(saves2, "game.srm").write_bytes(b"sram")
            emu.mesen_cleanup(private2, os.path.join(saves2, "game.srm"), str(out))
            self.assertFalse(Path(private2).parent.exists())
            self.assertEqual((out / "game.srm").read_bytes(), b"sram")
            self.assertFalse(Path(saves2).exists())  # one saves-* folder was left per run
            self.assertEqual(exe.read_bytes(), b"fixture")

    def test_mesen_scripts_still_find_files_beside_the_mesen_folder(self):
        # Hachiemon's warp.lua: dofile("../debug/scenes.lua") broke when runs moved into OUT/_mesen
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d, "tools/mesen/Mesen.exe")
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"fixture")
            Path(d, "game.sfc").write_bytes(bytes(1024))
            with patch.object(emu.subprocess, "Popen", side_effect=RuntimeError("no emulator")), \
                    self.assertRaises(RuntimeError):
                emu.main([f"{d}/game.sfc", "--out", f"{d}/out", "--emu", str(exe), "--frames", "1"])
            lua = Path(d, "out/_run.lua").read_text(encoding="utf-8")
            self.assertIn(f'MESEN_HOME = "{exe.parent.as_posix()}/"', lua)
            self.assertIn("if MESEN_HOME then", lua)  # mesen_lib maps relative dofile/io paths onto it

    def test_mesen_headless_beside_mesen_runs_native_unless_lua(self):
        with tempfile.TemporaryDirectory() as d:
            mesen = Path(d, "tools/mesen")
            mesen.mkdir(parents=True)
            (mesen / "Mesen.exe").write_bytes(b"fixture")
            (mesen / emu.HEADLESS).write_bytes(b"fixture")
            Path(d, "game.sfc").write_bytes(bytes(1024))
            Path(d, "s.mss").write_bytes(b"MSS")
            Path(d, "probe.lua").write_text("-- probe\n")
            cmds, cwd = [], os.getcwd()
            try:
                os.chdir(d)
                for extra in ([], ["--script", "probe.lua"]):
                    with patch.object(emu.subprocess, "Popen", side_effect=lambda c, **k: cmds.append(c) or 1 / 0), \
                            self.assertRaises(ZeroDivisionError):
                        emu.main(["game.sfc", "--out", "out", "--route-str", "5 a", "--state-in", "s.mss", *extra])
            finally:
                os.chdir(cwd)
            native, lua = cmds
            self.assertEqual(Path(native[0]).name, emu.HEADLESS)
            self.assertIn("--route", native)
            self.assertNotIn("--lua", native)
            self.assertIn("--lua", lua)
            for c in cmds:  # loaded by the host between frames, not by mesen_lib
                self.assertEqual(c[c.index("--state-in") + 1], os.path.abspath(Path(d, "s.mss")))
            self.assertNotIn("STATE_IN =", Path(d, "out/_run.lua").read_text(encoding="utf-8"))

    def test_desmume_headless_beside_desmume_runs_native_unless_lua(self):
        with tempfile.TemporaryDirectory() as d:  # under the temp dir: only the GUI exe crashes there
            ds = Path(d, "tools/desmume")
            ds.mkdir(parents=True)
            (ds / "DeSmuME.exe").write_bytes(b"fixture")
            (ds / emu.DS_HEADLESS).write_bytes(b"fixture")
            Path(d, "game.nds").write_bytes(bytes(1024))
            Path(d, "s.dst").write_bytes(b"DST")
            Path(d, "old.dsv").write_bytes(b"SAVE")
            Path(d, "probe.lua").write_text("-- probe\n")
            cmds, saves, cwd = [], [], os.getcwd()

            def popen(c, **k):
                cmds.append(c)
                saves.append(Path(c[c.index("--saves") + 1], "game.dsv").read_bytes())
                raise ZeroDivisionError
            try:
                os.chdir(d)
                for extra in ([], ["--script", "probe.lua", "--debugger"]):
                    with patch.object(emu.subprocess, "Popen", side_effect=popen), self.assertRaises(ZeroDivisionError):
                        emu.main(["game.nds", "--out", "out", "--route-str", "5 a", "--state-in", "s.dst",
                                  "--sav", "old.dsv", *extra])
            finally:
                os.chdir(cwd)
            native, lua = cmds
            self.assertEqual(Path(native[0]).name, emu.DS_HEADLESS)
            self.assertIn("--route", native)
            self.assertEqual(native[native.index("--state-in") + 1], os.path.abspath(Path(d, "s.dst")))
            self.assertNotIn("--interp", native)
            self.assertIn("--lua", lua)
            self.assertIn("--interp", lua)  # --debugger: exec hooks need the interpreter
            self.assertNotIn("--state-in", lua)  # desmume_lib.lua loads it
            self.assertIn("STATE_IN =", Path(d, "out/_run.lua").read_text(encoding="utf-8"))
            self.assertEqual(saves, [b"SAVE", b"SAVE"])  # --sav: a fresh copy in the run's own battery folder
            self.assertEqual(Path(d, "out/game.dsv").read_bytes(), b"SAVE")  # kept after the run

    def test_batches_unique_keys_partial_merge_and_wrapped_terms(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with patch.multiple(batches, ROOT=root, TL=root / "tl", SCRIPT=root / "script", GLOSSARY=root / "glossary.md"):
                batches.SCRIPT.mkdir(); batches.TL.mkdir()
                path = batches.SCRIPT / "s.json"
                path.write_text(json.dumps([{"id": "same", "addr": 16, "jp": "猫", "en": ""},
                                            {"id": "same", "addr": 32, "jp": "犬", "en": ""}]))
                for name, key, en in (("b001", "same@16", "Cat"), ("b002", "same@32", "")):
                    (batches.TL / (name + ".tsv")).write_text(key + "\tJP\n")
                    (batches.TL / (name + ".out.tsv")).write_text(key + "\t" + en + "\n")
                self.assertEqual(batches.main(["merge", "b001", "b002"]), 1)
                self.assertEqual(batches.index()["same@16"]["en"], "Cat")
                self.assertEqual(batches.index()["same@32"]["en"], "")
        self.assertTrue(batches.has_term("マッスル / ハチエモン", "マッスルハチエモン"))
        self.assertEqual(batches.problems({"jp": "猫"}, "Big[n]Cat", [(["猫"], ["Big Cat"], [])]), [])

    def test_sector_diff_matches_byte_oracle(self):
        rng = random.Random(0)
        orig = bytes(rng.randrange(256) for _ in range(5000))
        new = bytearray(orig + b"\xff" * 10)
        for i in (0, 2351, 2352, 4704, 5009):
            new[i] ^= 1
        errs, count = romdiff.check(orig, new, [range(2351, 2353), range(5000, 5010)], [])
        self.assertEqual(count, 3)
        self.assertEqual(errs[-1], "2 differing bytes outside writes and allowed ranges")
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.bin", Path(d) / "b.bin"
            a.write_bytes(orig); b.write_bytes(new)
            result = subprocess.run([sys.executable, str(SCRIPTS / "romdiff.py"), str(a), str(b), "0-FFFF"], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_nds_retail_layout_rebuilds_identical(self):
        ndspy_rom = __import__("pytest").importorskip("ndspy.rom")
        from ndspy import _common
        import ndsrom
        r = ndspy_rom.NintendoDSRom(); r.files = [b"abc", b"x" * 5]
        o = bytearray(r.save())  # retail layout: last file ends unaligned, 0x80 = that end, no signature, 0xFF pad
        end = struct.unpack_from("<I", o, struct.unpack_from("<I", o, 0x48)[0] + 12)[0]
        del o[end:]; struct.pack_into("<I", o, 0x80, end); o[0x1000:0x1004] = bytes(4)
        struct.pack_into("<H", o, 0x15E, _common.crc16(o[:0x15E])); o = bytes(o + b"\xff" * (0x100000 - len(o)))
        rom = ndspy_rom.NintendoDSRom(o)
        self.assertEqual(ndsrom.save(rom, o), o)
        rom.files[1] = b"y" * 9
        new = ndsrom.save(rom, o)
        self.assertEqual(struct.unpack_from("<I", new, 0x80)[0], end + 4)  # used size follows the edit
        self.assertEqual(ndspy_rom.NintendoDSRom(new).files[1], b"y" * 9)
        # header changed, CRC kept (flashcarts key games by it) and still valid
        self.assertEqual(new[0x15E:0x160], o[0x15E:0x160])
        self.assertEqual(_common.crc16(new[:0x15E]), struct.unpack_from("<H", o, 0x15E)[0])

    def test_nds_empty_file_sharing_an_offset_and_zero_padding_rebuild_identical(self):
        ndspy_rom = __import__("pytest").importorskip("ndspy.rom")
        from ndspy import _common
        import ndsrom
        r = ndspy_rom.NintendoDSRom(); r.files = [b"", b"x" * 5, b"y" * 7]
        o = bytearray(r.save())
        fat = struct.unpack_from("<I", o, 0x48)[0]
        (one, one_end), (two, end) = (struct.unpack_from("<II", o, fat + 8 * i) for i in (1, 2))
        struct.pack_into("<II", o, fat, one, one)  # file 0 is empty and starts where file 1 does
        o[one_end:two] = bytes(two - one_end)
        del o[end:]; struct.pack_into("<I", o, 0x80, end); o[0x1000:0x1004] = bytes(4)
        struct.pack_into("<H", o, 0x15E, _common.crc16(o[:0x15E])); o = bytes(o + bytes(0x100000 - len(o)))
        self.assertEqual(ndsrom.save(ndspy_rom.NintendoDSRom(o), o), o)

    def test_snes_checksum_counts_a_mirrored_tail(self):
        import bps
        for sizes, times in (((8,), (1,)), ((8, 2), (1, 4)), ((8, 4), (1, 2)), ((16, 8, 4), (1, 1, 2))):
            rom = b"".join(bytes([i + 1]) * (n * 131072 - 1) + b"\0" for i, n in enumerate(sizes))
            want = sum((i + 1) * (n * 131072 - 1) * t for i, (n, t) in enumerate(zip(sizes, times)))
            want += 2 * 255 - 4  # the four header bytes sum to 510
            self.assertEqual(bps.snes_checksum(rom)[1], want & 0xFFFF, sizes)

    def test_iso_no_args_prints_usage(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "iso9660.py")], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"usage:", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_iso_put_takes_paths_git_bash_leaves_alone(self):
        import iso9660
        def rec(name, lba, size, flags=0):
            r = bytearray(33 + len(name) + (33 + len(name)) % 2)
            r[0], r[2:10], r[10:18], r[25], r[32] = len(r), iso9660.both(lba), iso9660.both(size), flags, len(name)
            r[33:33 + len(name)] = name
            return bytes(r)
        img = bytearray(20 * 2048)
        img[16 * 2048:16 * 2048 + 6] = b"\1CD001"
        img[16 * 2048 + 156:16 * 2048 + 190] = rec(b"\0", 18, 2048, 2)
        d = rec(b"\0", 18, 2048, 2) + rec(b"\1", 18, 2048, 2) + rec(b"A.BIN;1", 19, 5)
        img[18 * 2048:18 * 2048 + len(d)] = d
        img[19 * 2048:19 * 2048 + 5] = b"hello"
        with tempfile.TemporaryDirectory() as t:
            iso, new, out = Path(t, "in.iso"), Path(t, "new.bin"), Path(t, "out.iso")
            iso.write_bytes(img)
            new.write_bytes(b"HI")
            cli = [sys.executable, str(SCRIPTS / "iso9660.py"), "put", str(iso), str(out)]
            # "/A.BIN" from Git Bash arrives as "C:/Program Files/Git/A.BIN": the usage writes paths without the /
            subprocess.run(cli + [f"A.BIN={new}"], check=True, capture_output=True)
            with open(out, "rb") as f:
                self.assertEqual(iso9660.listing(f), [("/A.BIN", 19, 2, 18 * 2048 + 68)])
            out.unlink()
            r = subprocess.run(cli + [f"C:/Program Files/Git/A.BIN={new}"], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not in the image", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertFalse(out.exists())  # no unpatched copy left to pass an identity cmp
            raw = Path(t, "ps1.bin")  # raw 2352-byte sectors: the PVD is not at 16 * 2048
            raw.write_bytes(bytes(2352 * 2) + img)
            r = subprocess.run([sys.executable, str(SCRIPTS / "iso9660.py"), "list", str(raw)], capture_output=True, text=True)
            self.assertIn("dumpsxiso", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            cli[2:] = ["x", str(iso), str(Path(t, "o", "in"))]
            for name, safe in ((b"A.BIN;1", True), (b"..\\A.BIN", False), (b"../A.BIN", False), (b"C:A.BIN", False)):
                d = rec(b"\0", 18, 2048, 2) + rec(b"\1", 18, 2048, 2) + rec(name, 19, 5)
                img[18 * 2048:18 * 2048 + 200] = d.ljust(200, b"\0")
                iso.write_bytes(img)
                r = subprocess.run(cli, capture_output=True, text=True)
                self.assertEqual(r.returncode == 0, safe, r.stderr)
                self.assertEqual([p.name for p in Path(t).rglob("A.BIN")], ["A.BIN"], name)  # only the safe one

    def test_boxes_flags_unmeasured_self_wrapping_and_overlong(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "shot.png").write_bytes(b"png")
            text = [["mail:1", "mail", "収集特課へようこそ！\\n" + "あ" * 30, "Welcome!\\nYour data has been successfully registered."],
                    ["help:1", "help", "あ" * 30, "A short line\\nand another"],
                    ["name:1", "name", "名前", "Name"]]
            boxes = [["mail", "stored", "40", "shot.png"], ["help", "self", "35", "shot.png"]]
            bad = boxes_mod.problems(text, boxes, d)
            self.assertTrue(any(p.startswith("mail: JP lines run to 60") for p in bad), bad)
            self.assertTrue(any(p.startswith("mail: 1 English lines over 40") for p in bad), bad)
            self.assertTrue(any(p.startswith("name: no box row") for p in bad), bad)
            self.assertFalse(any(p.startswith("help") for p in bad), bad)
            boxes[1][3] = "missing.png"
            self.assertTrue(any(p.startswith("help: no shot") for p in boxes_mod.problems(text, boxes, d)))

    def test_review_agent_specs_stay_read_only(self):
        out = Path("v.md")
        claude = review_agent.command("claude:claude-opus-5-5:high", out, [])
        self.assertEqual(claude[-4:], ["--model", "claude-opus-5-5", "--effort", "high"])
        self.assertIn("dontAsk", claude)
        self.assertIn('{"disableAllHooks": true}', claude)  # a context-mode hook blocked reviewers' sheet reads
        codex = review_agent.command("codex", out, ["a.png"])
        self.assertEqual(codex[2:4], ["-s", "read-only"])
        self.assertEqual(codex[-3:], ["-i", "a.png", "-"])  # prompt on stdin
        oc = review_agent.command("opencode:opencode-go/kimi-k3.1-pro", out, [])
        self.assertEqual(oc[2:4], ["--agent", "plan"])
        self.assertIn("opencode-go/kimi-k3.1-pro", oc)
        with self.assertRaises(SystemExit):
            review_agent.command("gemini", out, [])
        events = ['{"type":"step_start"}', '{"type":"text","part":{"text":"reading"}}', '{"type":"step_start"}',
                  '{"type":"text","part":{"text":"No findings."}}', 'not json']
        self.assertEqual(review_agent.opencode_text("\n".join(events)), "No findings.")

    def test_driver_globals_cannot_be_overwritten(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            cue = os.path.join(d, "game.cue")
            Path(cue).write_text("")  # emu.py reads it to tell PS1 from PS2
            args = SimpleNamespace(state_in=None, rom=cue, route=None, route_str=None,
                                   frames=1, emu="pcsx-redux.exe", state_every=0, out=d, state_out=None,
                                   shots=None, shot_every=0, mash=0, mash_key=None, debugger=False)
            for name in ("SHOTS", "OUT", "ROOT", "FRAMES", "ROUTE", "L", "VSYNC", "PAUSED", "KEYS", "queue", "mashN"):
                args.var = [name + "={}"]
                # guardian passed --var ROUTE=...: the message names the way out
                with self.assertRaisesRegex(SystemExit, f"driver global: rename .*W{name}.*--route"):
                    emu.run(args)

    def test_stall_watchdog_and_start_failure_retry(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            Path(d, "old.png").write_bytes(b"")
            os.utime(Path(d, "old.png"), (0, 0))
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdout=subprocess.PIPE, text=True)
            t0 = time.time()
            with self.assertRaises(subprocess.TimeoutExpired):  # hung: nothing new in --out
                emu.wait(p, 60, d, stall=1)
            p.kill(); p.communicate()
            self.assertLess(time.time() - t0, 10)
        import scene_states
        runs = [emu.DLL_INIT_FAILED, 0]
        fake = lambda *a, **k: subprocess.CompletedProcess(a, runs.pop(0), "ok", "")
        with patch.object(scene_states.subprocess, "run", fake), patch.object(scene_states.time, "sleep"):
            self.assertEqual(scene_states.emu_run("g.nds", "o")[0], 0)  # tokyo-majin: 91/96 warps lost to 0xC0000142

    def test_pcsx_runs_get_a_private_card(self):  # guardian: parallel runs without --sav raced on the exe's card
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            Path(d, "emu").mkdir()
            Path(d, "emu/memcard1.mcd").write_bytes(b"MC" + bytes(126))
            args = SimpleNamespace(state_in=None, rom="game.cue", route=None, route_str=None, frames=1,
                                   emu=os.path.join(d, "emu/pcsx-redux.exe"), state_every=0, out=os.path.join(d, "o"),
                                   state_out=None, shots=None, shot_every=0, mash=0, mash_key=None, debugger=False,
                                   script=None, var=None, bios=None, sav=None, show=False)
            with self.assertRaises(OSError):  # no emulator: stops at the launch
                emu.run(args)
            self.assertEqual(Path(d, "o/memcard1.mcd").read_bytes()[:2], b"MC")

    def test_pcsx_qa_fork_runs_headless_and_hooks_under_the_dynarec(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            cmds = {}
            for name, body in (("stock", b"fixture"), ("qa", b"x" + emu.PCSX_QA + b"x")):
                Path(d, name).mkdir()
                Path(d, name, "pcsx-redux.exe").write_bytes(b"launcher")
                Path(d, name, "pcsx-redux.main").write_bytes(body)
                Path(d, name, "pcsx-redux").write_bytes(body)  # non-Windows: the binary itself
                exe = os.path.join(d, name, "pcsx-redux.exe" if os.name == "nt" else "pcsx-redux")
                for dbg in (False, True):
                    args = SimpleNamespace(state_in=None, rom="game.cue", route=None, route_str=None, frames=1,
                                           emu=exe, state_every=0, out=os.path.join(d, "o"), state_out=None, shots=None,
                                           shot_every=0, mash=0, mash_key=None, debugger=dbg, script=None, var=None,
                                           bios=None, sav=None, show=False)
                    grab = lambda c, **k: cmds.setdefault((name, dbg), c) and 1 / 0  # noqa: E731,B023
                    with patch.object(emu.subprocess, "Popen", side_effect=grab), self.assertRaises(ZeroDivisionError):
                        emu.run(args)
            self.assertNotIn("-headless", cmds["stock", False])
            self.assertIn("-interpreter", cmds["stock", True])  # stock breakpoints only fire in the interpreter
            for dbg in (False, True):
                self.assertIn("-headless", cmds["qa", dbg])
                self.assertIn("-dynarec", cmds["qa", dbg])
            self.assertIn("-debugger", cmds["qa", True])

    def test_psx_15bit_shot_colours(self):
        with tempfile.TemporaryDirectory() as d:
            vals = [0, 0x7FFF, 0x8000 | 0x1F, 0x03E0, 0x7C00, 0x1234]
            p = Path(d, "f000001.psx")
            p.write_bytes(struct.pack("<HHB", 3, 2, 0) + struct.pack("<6H", *vals))
            emu.to_png(str(p))
            w, h, _, rows = emu.sheetmod.read_png(str(Path(d, "f000001.png")))
            want = [bytes(((v & 31) * 255 // 31, (v >> 5 & 31) * 255 // 31, (v >> 10 & 31) * 255 // 31))
                    for v in vals]
            self.assertEqual((w, h), (3, 2))
            self.assertEqual([bytes(r) for r in rows], [b"".join(want[:3]), b"".join(want[3:])])

    def test_bad_var_compiles_and_fails_at_run_time(self):
        # tokyo-majin: --var POKES=0x10=237 (unquoted) in the raw head broke the whole chunk: no ERRFILE, idle to timeout
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            args = SimpleNamespace(state_in=None, rom="game.cue", route=None, route_str=None, frames=1,
                                   emu=os.path.join(d, "pcsx-redux.exe"), state_every=0, out=d, state_out=None,
                                   shots=None, shot_every=0, mash=0, mash_key=None, debugger=False, script=None,
                                   var=["POKES=0x10=237", 'OK="a]]b"'], bios=None, sav=None, show=False)
            with self.assertRaises(OSError):  # no emulator: the run stops after writing the Lua
                emu.run(args)
            src = Path(d, "_run.lua").read_text(encoding="utf-8")
        self.assertNotIn("\nPOKES = 0x10=237", src)
        self.assertIn("=--var POKES", src)
        if os.environ.get("LUA51_DLL"):
            import ctypes
            lua = ctypes.CDLL(os.environ["LUA51_DLL"])
            lua.luaL_newstate.restype = ctypes.c_void_p
            lua.luaL_loadstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            state = lua.luaL_newstate()
            self.assertEqual(lua.luaL_loadstring(state, src.encode()), 0, "the chunk compiles; L.safe reports the var")

    @unittest.skipUnless(os.environ.get("LUA51_DLL"), "set LUA51_DLL to run Lua callback fixtures")
    def test_lua_callbacks(self):
        import ctypes
        lua = ctypes.CDLL(os.environ["LUA51_DLL"])
        lua.luaL_newstate.restype = ctypes.c_void_p
        lua.luaL_openlibs.argtypes = [ctypes.c_void_p]
        lua.luaL_loadstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lua.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lua.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        lua.lua_tolstring.restype = ctypes.c_char_p
        lua.lua_close.argtypes = [ctypes.c_void_p]
        common = '''
local noop = function() end
OUT = ""; ERRFILE = "errors"; FRAMES = 100
local file = {write=noop, flush=noop, close=noop}
io.open = function() return file end
os.exit = function(code) error("unexpected exit " .. code) end
'''
        pcsx = '''
written, listeners = {}, {}
Support = {File={open=function(p) return {write=function(_, d) written[p] = (written[p] or "") .. d end,
                                          close=noop, writeMoveSlice=noop} end}}
PCSX = {settings={spu={}}, CONSTS={PAD={BUTTON={}}}, SIO0={slots={{pads={{}}}}},
  Events={createEventListener=function(name, f) listeners[name] = f; return {} end},
  addBreakpoint=function(a, k, w, n, f) bpfn = f; return {} end, resumeEmulator=noop, quit=function(c) quitcode = c end,
  getRegisters=function() return {pc=0x80012345, GPR={n={a2=0x80100010}}} end,
  getMemPtr=function() return {[0x100010]=0x82, [0x100011]=0xA0, [0x100012]=0} end,
  GPU={getVRAM=function() return setmetatable({}, {__tostring=function() return string.rep("\\0", 0x200000) end}) end,
       takeScreenShot=function() return {width=1, height=1, bpp=16, data="xx"} end}}
'''
        cases = [
            ("desmume_lib.lua", '''
gui = {}; joypad = {}; stylus = {}
emu = {registerbefore=function(f) before=f end, registerafter=function(f) after=f end, speedmode=noop}
registered = 0
memory = {registerexec=function(a, f) registered=registered+1; callback=f end,
  registerread=function(a, n, f) readcb=f end, readbyte=function(a) depth=(depth or 0)+1; assert(depth < 50, "re-fired"); readcb(a, 1); return 0 end}
''', '''
local hits = 0
L.on_exec(100, function() hits=hits+1 end)
L.on_exec(100, function() hits=hits+10 end)
callback()
assert(registered == 1 and hits == 11)
local order = ""
emu.redraw = function() order = order .. "r" end
gui.gdscreenshot = function() order = order .. "s"; return "" end
local shot; local open = io.open
io.open = function(p, m) shot = p; return open(p, m) end
L.shot("x")  -- no extension: still a picture emu.py converts, not a file sheet.py skips
io.open = open
assert(order == "rs" and shot:match("x%.gd$"), "redraw before every shot, or early shots are stale grey frames: " .. order)
os.exit = function(c) exitcode, exitframe = c, exitframe or L.frame end
L.on_frame(function(n) if n == 2 then L.stop() end end)
after(); after(); after()
assert(exitcode == 0 and exitframe == 2, "L.stop ends the run at its frame")  -- guardian had no way to drop a route
local reads = 0
L.on_read(0x100, 0x1FF, function(a) reads = reads + 1; memory.readbyte(a) end)
readcb(0x100, 1)
assert(reads == 1, "memory.readbyte inside an on_read callback must not re-enter it (tokyo-majin stack overflow)")
'''),
            ("pcsx_lib.lua", pcsx, '''
assert(not pcall(function() L.on_exec(100, function() end) end))
DEBUGGER = true
assert(pcall(function() L.on_exec(100, function() end) end))
L.frame = 1
assert(not pcall(function() L.on_exec(100, function() end) end))
'''),
            ("pcsx_lib.lua", pcsx, '''
L.dump_ppu("v")
assert(#written["v.vram.bin"] == 0x100000, "VRAM dump is the 1 MB VRAM, not getVRAM's 2 MB")
L.on_frame(function(n) if n == 3 then L.stop() end end)
for i = 1, 5 do listeners["GPU::Vsync"]() end
assert(quitcode == 0 and L.frame == 3 and written["final.psx"], "L.stop ends the run at its frame")
'''),
            ("pcsx_lib.lua", pcsx, '''
DEBUGGER = true
listeners["ExecutionFlow::Pause"]({exception=false})  -- a breakpoint hit
assert(quitcode == nil)
DEBUGGER = false
listeners["ExecutionFlow::Pause"]({exception=false})  -- guardian: a game exception paused it, run hit timeout
assert(quitcode == 2 and written["errors"]:find("pc 80012345"), "a pause fails the run, naming the pc")
'''),
            ("pcsx_lib.lua", pcsx, '''
SYSTEM, DEBUGGER, DRAW_PC, PTR = "psx", true, 0x80043A64, "a2"
''' + (SCRIPTS / "lua/probes/drawlog.lua").read_text(encoding="utf-8") + '''
for _ = 1, 2 do bpfn() end
L.finish(0)
assert(written["log.txt"]:find("TEXT 80100010 f0 82A0\\n", 1, true), "drawlog runs on PCSX (LuaJIT)")
'''),
            ("pcsx_lib.lua", pcsx, '''
SYSTEM, DEBUGGER, DRAW_PC, PTR = "psx", true, 0x80043A64, "a2"
local named = 0
''' + (SCRIPTS / "lua/probes/drawlog.lua").read_text(encoding="utf-8") + '''
L.text = function(a) assert(a == 0x80100010); named = named + 1 end  -- humanqa's core defines it
for _ = 1, 3 do bpfn() end
L.finish(0)
local _, lines = written["log.txt"]:gsub("TEXT 80100010", "")
assert(lines == 1 and named == 2, "under humanqa drawlog names a string on every draw and logs it once")
''')]
        for name, prelude, assertions in cases:
            state = lua.luaL_newstate()
            try:
                lua.luaL_openlibs(state)
                code = common + prelude + (SCRIPTS / "lua" / name).read_text() + assertions
                rc = lua.luaL_loadstring(state, code.encode()) or lua.lua_pcall(state, 0, 0, 0)
                self.assertEqual(rc, 0, lua.lua_tolstring(state, -1, None) if rc else name)
            finally:
                lua.lua_close(state)


def sfo_bytes(params):
    """A PARAM.SFO from [(key, fmt, data)]."""
    keys = b"".join(k.encode() + b"\0" for k, _, _ in params)
    keys += b"\0" * (-len(keys) % 4)
    kt = 20 + 16 * len(params)
    index, data, ko = b"", b"", 0
    for k, fmt, v in params:
        index += struct.pack("<HHIII", ko, fmt, len(v), len(v), len(data))
        ko += len(k) + 1
        data += v
    return b"\0PSF" + struct.pack("<IIII", 0x101, kt, kt + len(keys), len(params)) + index + keys + data


class ProjectGotchasDec2026(unittest.TestCase):
    """Hayate NP, Seitokai DS / Lv.2 Portable, Himiko-den Renge, Tokyo Mono-hara skill-gotchas.md."""

    def test_tsv_hook_flags_a_row_that_lost_its_trailing_tab(self):
        # Edit/Write drop a trailing tab: an empty last column vanished in 3 repos, 7 times, despite the rule
        hook = SCRIPTS / "hooks" / "tsv_cols.py"
        with tempfile.TemporaryDirectory() as d:
            def run(name, text):
                p = Path(d, name)
                p.write_text(text, encoding="utf-8")
                return subprocess.run([sys.executable, str(hook)], input=json.dumps(
                    {"tool_name": "Write", "tool_input": {"file_path": str(p)}}), capture_output=True, text=True)
            bad = run("b.tsv", "id\ten\tnotes\na\tHi\t\nb\tYo\n# comment\n\n")
            self.assertEqual(bad.returncode, 2)
            self.assertIn("line 3", bad.stderr)
            self.assertNotIn("line 2", bad.stderr)
            self.assertEqual(run("g.tsv", "id\ten\tnotes\r\na\tHi\t\r\n").returncode, 0)
            self.assertEqual(run("x.txt", "a\tb\nc\n").returncode, 0)

    def test_psp_run_to_resumes_after_a_breakpoint_stop(self):
        # hayate, seitokai2: a breakpoint stops the CPU short of the target; nothing re-issued runUntilTime: hang
        class Sock:
            t = 2
            def gettimeout(self): return self.t
            def settimeout(self, t): self.t = t
        class FakeWS:
            def __init__(self):
                self.s, self.us, self.stepping, self.bps = Sock(), 0, True, [500_000]
                self.events, self.runs = [{"event": "cpu.stepping"}], 0   # the stale entry-point stop
            def call(self, ev, **k):
                if ev == "cpu.runUntilTime":
                    self.runs += 1
                    hit = [b for b in self.bps if self.us < b < k["us"]]
                    self.us = hit[0] if hit else k["us"]
                    self.bps = [b for b in self.bps if b not in hit]
                    self.events.append({"event": "cpu.stepping"})
                return {"us": self.us, "stepping": self.stepping}
            def wait(self, ev):
                if self.events: return self.events.pop(0)
                raise psp.socket.timeout
        r = psp.Run.__new__(psp.Run)
        r.ws, r.base = FakeWS(), 0
        r.run_to(60)
        self.assertGreaterEqual(r.ws.us, 1_000_000 - 100)
        self.assertEqual(r.ws.runs, 2)

    def test_psp_appendconfig_path_made_absolute(self):
        # hayate: the EBOOT dump config was ignored silently with a relative --appendconfig path
        class FakeWS:
            def __init__(self, *a, **k): pass
            def call(self, ev, **k): return {"game": True, "us": 0}
        with tempfile.TemporaryDirectory() as d, patch.object(psp, "WS", FakeWS), \
                patch.object(psp.subprocess, "Popen") as popen, patch.object(psp.atexit, "register"), \
                patch.object(psp, "kill_tree"):
            popen.return_value.poll.return_value = None
            popen.return_value.stdout = io.BytesIO()
            psp.Run("emu.exe", "game.iso", d, extra=["--appendconfig=dump.ini"]).close()
            self.assertIn(f"--appendconfig={os.path.abspath('dump.ini')}", popen.call_args[0][0])

    def test_psp_sav_folder_takes_the_sfo_directory_name(self):
        # tokyo-mono-hara: a save copied to a folder of another name was invisible to the game
        sfo = sfo_bytes([("SAVEDATA_DIRECTORY", 0x0204, b"ULJM05000DATA00\0")])
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "slot1_backup")
            src.mkdir()
            (src / "PARAM.SFO").write_bytes(sfo)
            psp.seed_saves(os.path.join(d, "ms"), str(src))
            self.assertTrue(Path(d, "ms/PSP/SAVEDATA/ULJM05000DATA00/PARAM.SFO").exists())

    def test_sfo_binary_param_reads_as_hex(self):
        # hayate: SAVEDATA_PARAMS / SAVEDATA_FILE_LIST are fmt 0x0004 binary: UnicodeDecodeError
        import sfo
        keys = sfo.read(sfo_bytes([("SAVEDATA_PARAMS", 0x0004, b"\x80\xff\x00\x01"), ("TITLE", 0x0204, b"Hi\0")]))
        self.assertEqual(keys["SAVEDATA_PARAMS"][4], "80ff0001")
        self.assertEqual(keys["TITLE"][4], "Hi")

    def test_fetch_7z_tries_the_next_unpacker_after_a_0_byte_exe(self):
        # himiko-den: an unpack that "succeeded" left a 0-byte armips.exe ("not a valid Win32 application" at build)
        ran = []
        def run(cmd, **k):
            ran.append(cmd[0])
            Path(cmd[-1] if cmd[0] == "tar" else cmd[3][2:], "armips.exe").write_bytes(b"MZ" if cmd[0] == "tar" else b"")
            return subprocess.CompletedProcess(cmd, 0)
        with tempfile.TemporaryDirectory() as d, patch.object(fetch_emu.shutil, "which", return_value="x"), \
                patch.object(fetch_emu.subprocess, "run", run):
            fetch_emu.unpack("a.7z", "armips.7z", d)
            self.assertEqual(ran, ["7z", "7za", "tar"])
            self.assertEqual(Path(d, "armips.exe").read_bytes(), b"MZ")

    def test_disasm_raw_ps1_overlay_defaults_to_mips(self):
        # himiko-den: a raw overlay with --base 0x80... printed plausible ARM
        import disasm
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "ovl.bin")
            p.write_bytes(b"\0" * 16)
            self.assertEqual(disasm.load(str(p), 0x80100000)[2], "mips")
            self.assertEqual(disasm.load(str(p), 0x02000000)[2], "arm")
            for flags, arch in ((0x10A23001, "mips"), (0x20924001, "mips64")):  # a decrypted PSP EBOOT, a PS2 EE ELF
                p.write_bytes(b"\x7fELF\x01\x01\x01".ljust(16, b"\0")  # 32-bit little-endian, no program headers
                              + struct.pack("<HHIIIIIHHHHHH", 2, 8, 1, 0, 0, 0, flags, 52, 32, 0, 40, 0, 0))
                self.assertEqual(disasm.load(str(p), 0x08804000)[2], arch)

    def test_psp_timeout_starts_once_the_emulator_runs(self):
        # motto-nuga-cel, ore-no-dungeon, shutsugeki-2: minutes in the slot queue ate --timeout, exit 124 with no shot
        clock = [0]
        class Run:
            ws = unittest.mock.MagicMock()
            def __init__(self, *a, **k): clock[0] += 900  # the queue
            def run_to(self, f): clock[0] += 1
            shot = press = close = lambda *a: "final.png"
        for spent, want in ((1, 0), (50, 124)):  # a game slower than --timeout is still stopped
            Run.run_to = lambda self, f: clock.__setitem__(0, clock[0] + spent)
            with tempfile.TemporaryDirectory() as d, patch.object(psp, "Run", Run), patch.object(psp, "find_emu"), \
                    patch.object(psp.time, "time", lambda: clock[0]), self.assertRaises(SystemExit) as e:
                psp.main(["g.iso", "--out", d, "--frames", "60", "--shot-every", "10", "--timeout", "40"])
            self.assertEqual(e.exception.code, want)

    def test_box_gate_skips_header_rows(self):
        # fox-junction, hexamoon, seirei-shoukan, tales-of-fandom: the header was a group with no box, so the gate failed
        with tempfile.TemporaryDirectory() as d:
            Path(d, "shot.png").write_bytes(b"x")
            Path(d, "t.tsv").write_text("id\tgroup\tjp\ten\na\tmenu\tはい\tYes\n", encoding="utf-8")
            Path(d, "b.tsv").write_text("group\twrap\tline_max\tshot\tnote\nmenu\tnone\t4\tshot.png\t\n", encoding="utf-8")
            read = lambda n: boxes_mod.read_tsv(os.path.join(d, n), 4)
            self.assertEqual(boxes_mod.problems(read("t.tsv"), read("b.tsv"), d), [])

    def test_scene_names_that_are_no_file_name(self):
        # blade-maker, days-of-memories, tenshou-gakuen: "dom1:script" failed every run on Windows with WinError 267
        import argparse, scene_states
        def fake(rom, out, *args):
            os.makedirs(out)
            for p in (args[args.index("--state-out") + 1], os.path.join(out, "final.png")):
                Path(p).write_bytes(b"x")
            Path(out, "log.txt").write_text("SCENE_OK\n")
            self.assertIn('SCENE="dom1:a>b"', args)  # the warp script still gets the name as written
            return 0, ""
        with tempfile.TemporaryDirectory() as d, patch.object(scene_states, "emu_run", fake):
            a = argparse.Namespace(out=d, rom="g.nds", warp="w.lua", resume=False, frames=60, debugger=False, var=None)
            self.assertIsNone(scene_states.regen(a, "ds0", ("dom1:a>b", 1, 1, None)))
            self.assertEqual(sorted(x for x in os.listdir(d) if x != "_run"), ["dom1%3Aa%3Eb.ds0", "dom1%3Aa%3Eb.png"])

    def test_a_cut_verdict_time_row_is_ignored(self):
        # motto-nuga-cel: two gate runs at once left a cut row, and every later check died unpacking it
        with tempfile.TemporaryDirectory() as d:
            Path(d, "s1.tsv").write_text("x\tok\t\n", encoding="utf-8")
            Path(d, ".mtimes").write_text("s1.tsv\t12ab", encoding="utf-8")
            self.assertEqual(qa_gate.read_verdicts(d)["x"][0], "ok")


if __name__ == "__main__":
    unittest.main()
