"""vramtext.py, jp_left.py --log (+ drawlog.lua's line format), boxes.py --widest, and --help of the CLI scripts.
Synthetic data only: no ROM or emulator."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import boxes
import jp_left
import textcover
import vramtext


def run(*args):
    return subprocess.run([sys.executable, "-X", "utf8", *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8")


def snes_dump(prefix):
    """Mode 1, BG3 (2 bpp): chr at word 0x4000, double-height map at word 0x7800. Box fill tile 0x20 everywhere
    (the most common tile), border tile 0x30 in columns 0 and 31, HELLO on row 5, A B on row 40 (second screen)."""
    vram = bytearray(0x10000)
    chr_at, map_at = 0x8000, 0xF000
    for t in (0x20, 0x30, 0x101, 0x102):  # every tile but 0 has pixels; 0x101: needs bits 8-9 of the entry
        vram[chr_at + t * 16:chr_at + t * 16 + 16] = b"\x55" * 16

    def put(x, y, tile, attr=0x2000):  # palette/priority bits must not change the tile index
        k = (y // 32) * 1024 + y % 32 * 32 + x
        vram[map_at + 2 * k:map_at + 2 * k + 2] = (attr | tile).to_bytes(2, "little")
    for y in range(64):
        for x in range(32):
            put(x, y, 0x30 if x in (0, 31) else 0x20)
    for x in range(2, 7):
        put(x, 5, 0x101 if x % 2 else 0x102, 0x3C00)
    put(3, 40, 0x101)
    put(5, 40, 0x102)
    put(9, 40, 0)  # zero pixels: blank
    Path(prefix + ".vram.bin").write_bytes(vram)
    Path(prefix + ".pal.bin").write_bytes(bytes(512))
    Path(prefix + ".ppu.txt").write_text("ppu.bgMode=1\nppu.layers[2].chrAddress=16384\n"
                                         "ppu.layers[2].doubleHeight=true\nppu.layers[2].doubleWidth=false\n"
                                         "ppu.layers[2].tilemapAddress=30720\n")


class VramText(unittest.TestCase):
    def test_line_check_and_sheet(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(f"{d}/case1")
            snes_dump(f"{d}/case1/ppu_000100")
            lay = vramtext.Layer(f"{d}/case1/ppu_000100", 3)
            self.assertEqual(lay.columns(5, 5), [0, 2, 3, 4, 5, 6, 31])  # borders count without a column range
            Path(d, "text.tsv").write_text("# dump\trows\ttext\tcols\n"
                                           "case1/ppu_000100\t5\tHELLO\t1-30\n"
                                           "case1/ppu_000100\t40\tA B\t1-30\n"
                                           "case1/ppu_000100\t4-5\tHELLO!\t1-30\n"
                                           "case1/nope\t1\tx\n", encoding="utf-8")
            bad, used = vramtext.check(d, f"{d}/text.tsv", 3)
            self.assertEqual(used, ["case1/ppu_000100"])
            self.assertEqual(len(bad), 2, bad)
            self.assertIn("5 tile columns, text has 6", bad[0])
            self.assertIn("no dump 'case1/nope'", bad[1])
            r = run(SCRIPTS / "vramtext.py", d, "--text", f"{d}/text.tsv", "--sheet")
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertTrue(Path(d, "text_sheet.png").exists() and Path(d, "case1/ppu_000100.text.png").exists())
            Path(d, "ok.tsv").write_text("case1/ppu_000100\t5\tHELLO\t1-30\n", encoding="utf-8")
            self.assertEqual(run(SCRIPTS / "vramtext.py", d, "--text", f"{d}/ok.tsv").returncode, 0)
            r = run(SCRIPTS / "vramtext.py", d)  # discovery listing
            self.assertIn("case1/ppu_000100\trow 40\t4 columns\t0-31", r.stdout)


class DrawLog(unittest.TestCase):
    def test_drawlog_format_parses(self):
        fmt = re.search(r'format\("(TEXT [^"]+)"', (SCRIPTS / "lua/probes/drawlog.lua").read_text(encoding="utf-8")).group(1)
        line = fmt % (0x83AA38, 120, "1011") + "\n"  # Lua's %X %d %s mean the same in Python
        self.assertEqual(jp_left.LOG.findall(line), [("83AA38", "120", "1011")])
        self.assertEqual(textcover.TEXT.findall(line), ["83AA38"])

    def test_textcover_runs_for_nothing_says_why(self):  # guardian: --runs-for printed nothing for changed text
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(f"{d}/cover/run1")
            Path(d, "cover/run1/log.txt").write_text("TEXT 1234\n")
            Path(d, "strings.tsv").write_text("a\t1234\nb\t5678\n")
            self.assertEqual(run(SCRIPTS / "textcover.py", f"{d}/cover", f"{d}/strings.tsv", "--runs-for", "a").returncode, 0)
            r = run(SCRIPTS / "textcover.py", f"{d}/cover", f"{d}/strings.tsv", "--runs-for", "b")
            self.assertEqual(r.returncode, 1)
            self.assertIn("copy the build's strings.tsv", r.stderr)

    def test_jp_left_spaced_text(self):
        # Doronbow v1.0 shipped 8 boss lines in Japanese: one character per 14-byte script record, no run to find
        def records(text, gap=14):
            return b"".join(c.encode("cp932")[::-1] + bytes(gap - 2) for c in text)
        line = "「たのんだぞっ！"
        with tempfile.TemporaryDirectory() as d:
            def scan(data, *args):
                Path(d, "a.exe").write_bytes(data)
                return run(SCRIPTS / "jp_left.py", f"{d}/a.exe", "--sjis", *args)
            data = bytes(32) + records(line) + bytes(32)
            r = scan(data)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn(f"0x000020 spaced, every 14B  {line}", r.stdout)
            self.assertIn("1 spaced lines", r.stdout)  # not again at 28 bytes
            self.assertEqual(scan(data, "--gba-ptrs").returncode, 1)  # no pointer names it: never filtered out
            self.assertIn("spaced", run(SCRIPTS / "jpscan.py", f"{d}/a.exe").stdout)
            Path(d, "orig.exe").write_bytes(bytes(32) + records("Aのんだぞっ！".replace("A", "ん")) + bytes(32))
            self.assertEqual(scan(data, "--orig", f"{d}/a.exe").returncode, 1)
            self.assertEqual(scan(data, "--orig", f"{d}/orig.exe").returncode, 0)  # a character changed: not left over
            Path(d, "known.txt").write_text("2E # second character\n")
            self.assertEqual(scan(data, "--known", f"{d}/known.txt").returncode, 0)
            self.assertEqual(scan(data, "--range", "0-1F").returncode, 0)
            self.assertEqual(scan(bytes(32) + records("たのんだぞ") + bytes(32)).returncode, 0)  # 5 characters: too short
            self.assertEqual(scan(bytes(32) + records("がぐごじぜだづ") + bytes(32)).returncode, 0)  # a kana table
            ptrs = b"".join(int.from_bytes(c.encode("cp932"), "big").to_bytes(2, "little") + b"\x08\x80" for c in line)
            self.assertEqual(scan(bytes(32) + ptrs + bytes(32)).returncode, 0)  # a pointer table
            self.assertEqual(scan(bytes(32) + records("殻交ユユ初王窓使") + bytes(32)).returncode, 0)  # code, not text
            r = scan(data + bytes(4 << 20))  # a whole ROM is too noisy: says so instead
            self.assertEqual(r.returncode, 0)
            self.assertIn("scan its program files", r.stderr)
            r = scan(b"\0" + "これはのこりのぶんしょうです".encode("cp932") + bytes(9))  # a plain run at an odd offset
            self.assertNotIn("spaced", r.stdout)

    def test_jp_left_log(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "jp.tbl").write_text("10=あ\n11=い\n20=A\n21=B\n", encoding="utf-8")
            os.makedirs(f"{d}/run1")
            Path(d, "run1/log.txt").write_text("TEXT 83AA40 f12 2021\nnoise\nTEXT 83AA38 f30 20211011\n"
                                               "TEXT 83AA38 f40 20211011\nTEXT 83AA50 f50 \n")
            r = run(SCRIPTS / "jp_left.py", "--log", d, "--tbl", f"{d}/jp.tbl")
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("f30 0x83AA38  ABあい", r.stdout)
            self.assertIn("1 drawn strings with Japanese", r.stdout)
            Path(d, "clean.txt").write_text("TEXT 83AA40 f12 2021\n")
            self.assertEqual(run(SCRIPTS / "jp_left.py", "--log", f"{d}/clean.txt", "--tbl", f"{d}/jp.tbl").returncode, 0)
            self.assertNotEqual(run(SCRIPTS / "jp_left.py", "--tbl", f"{d}/jp.tbl").returncode, 0)  # no BUILT, no --log
            Path(d, "dead.txt").write_text("final frame 0\n")  # guardian: the run died, the scan passed blind
            r = run(SCRIPTS / "jp_left.py", "--log", f"{d}/dead.txt", "--tbl", f"{d}/jp.tbl")
            self.assertEqual(r.returncode, 2)
            self.assertIn("no TEXT lines", r.stderr)

    def test_jp_left_outside_extracted_ranges(self):
        # a dots-only line and one kana with dots between two extracted strings, and a table right after the last one
        sj = [t.encode("cp932") + b"\0" for t in ("こんにちは", "・・・！", "う・・・", "さようなら", "ほのおのけん", "こおりのやり")]
        at = [sum(map(len, sj[:i])) for i in range(7)]
        with tempfile.TemporaryDirectory() as d:
            Path(d, "rom.bin").write_bytes(b"".join(sj) + bytes(0x80) + b"Press start" + bytes(0x800) + sj[0])
            Path(d, "got.txt").write_text(f"{at[0]:X}-{at[1] - 1:X}  # first\n{at[3]:X}-{at[4] - 1:X}\n")
            r = run(SCRIPTS / "jp_left.py", f"{d}/rom.bin", "--sjis", "--outside", f"{d}/got.txt")
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertEqual([ln.split()[-1] for ln in r.stdout.splitlines()[:-1]], ["・・・！", "う・・・", "ほのおのけん", "こおりのやり"])
            Path(d, "known.txt").write_text("".join(f"{at[i]:X} # why\n" for i in (1, 2, 4, 5)))
            self.assertEqual(run(SCRIPTS / "jp_left.py", f"{d}/rom.bin", "--sjis", "--outside", f"{d}/got.txt",
                                 "--known", f"{d}/known.txt").returncode, 0)
            # kuro: a speaker and a dots line, both ended by a two-character \\n escape
            Path(d, "esc.bin").write_bytes(sj[0] + "シノブ\\n「・・・？」\\n".encode("cp932") + b"\0")
            Path(d, "esc.txt").write_text(f"0-{len(sj[0]) - 1:X}\n")
            r = run(SCRIPTS / "jp_left.py", f"{d}/esc.bin", "--sjis", "--outside", f"{d}/esc.txt")
            self.assertEqual([ln.split()[-1] for ln in r.stdout.splitlines()[:-1]], ["シノブ", "「・・・？」"])
            # one byte per character: runs of opcodes (digits, Latin) and a lone kana are not text; the log shows all
            Path(d, "jp.tbl").write_text("10=あ\n11=い\n20=A\n30=・\nFE={nl}\nFF={end}\n", encoding="utf-8")
            Path(d, "b.bin").write_bytes(bytes.fromhex("10 11 FF 30 30 30 FE 11 30 FF 20 20 20 10 FF 10 FF 11 11 10 20"))
            Path(d, "b.txt").write_text("0-2\n")
            r = run(SCRIPTS / "jp_left.py", f"{d}/b.bin", "--tbl", f"{d}/jp.tbl", "--outside", f"{d}/b.txt")
            self.assertEqual([ln.split()[0] for ln in r.stdout.splitlines()[:-1]], ["--", "0x000003", "0x000007", "0x000011"])
            # 80 kana, every pair of the first 72 extracted: real text lists first, a repeat on its row, data is counted
            kana = "".join(map(chr, range(0x3042, 0x3042 + 80)))
            Path(d, "k.tbl").write_text("".join(f"{i + 0x20:02X}={c}\n" for i, c in enumerate(kana)) + "FF={end}\n", encoding="utf-8")
            got = b"".join(bytes([0x20 + i, 0x20 + j]) for i in range(72) for j in range(72)) + b"\xff"
            data, pair, text = bytes([0x69, 0x6C, 0x6E, 0x68]), bytes([0x6A, 0x6D]), bytes([0x30, 0x45, 0x21, 0x3A])
            Path(d, "k.bin").write_bytes(got + b"\xff".join([data, pair, text, text, b""]))
            Path(d, "k.txt").write_text(f"0-{len(got) - 1:X}\n")
            cmd = (SCRIPTS / "jp_left.py", f"{d}/k.bin", "--tbl", f"{d}/k.tbl", "--outside", f"{d}/k.txt")
            n, (r, full) = len(got), (run(*cmd), run(*cmd, "--all"))
            rows = [ln.split()[0] for ln in r.stdout.splitlines()]
            self.assertEqual(rows[:3], [f"0x{n + 8:06X}", "--", f"0x{n + 5:06X}"], r.stdout)
            self.assertIn(f"(also 0x{n + 13:06X})", r.stdout)
            self.assertIn("1 runs counted as data", r.stdout)
            self.assertIn(f"0x{n:06X}", full.stdout)
            Path(d, "log.txt").write_text("TEXT 8001 f5 11\nTEXT 808003 f9 303030\nTEXT 808010 f9 20\nTEXT 808011 f9 FE\n")
            Path(d, "log_ranges.txt").write_text("008000-008002\n")
            r = run(SCRIPTS / "jp_left.py", "--log", f"{d}/log.txt", "--tbl", f"{d}/jp.tbl", "--mask", "7FFFFF",
                    "--outside", f"{d}/log_ranges.txt")
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertEqual(r.stdout.splitlines(), ["f9 0x808003  ・・・", "f9 0x808010  A",
                                                     "2 drawn strings outside the extracted ranges"])

    def test_jp_left_skips_control_arguments(self):
        # tybo: "{pause:1}" followed by its argument byte read as kana made every English line "Japanese"
        with tempfile.TemporaryDirectory() as d:
            Path(d, "jp.tbl").write_text("10=あ\n20=A\nF9={pause:1}\nF3={jump:2}\n", encoding="utf-8")
            Path(d, "log.txt").write_text("TEXT 84C950 f5 20F91020F3101020\n")
            r = run(SCRIPTS / "jp_left.py", "--log", f"{d}/log.txt", "--tbl", f"{d}/jp.tbl")
            self.assertEqual(r.returncode, 0, r.stdout)
            Path(d, "log.txt").write_text("TEXT 84C950 f5 20F9101020\n")
            r = run(SCRIPTS / "jp_left.py", "--log", f"{d}/log.txt", "--tbl", f"{d}/jp.tbl")
            self.assertIn("A{pause:1}あA", r.stdout)

    def test_jp_left_slots_end_at_the_tables_end_code(self):
        # Hachiemon: 00=あ and FF ends a string; reach stopped at the first あ (NUL), so --slots passed with kana left
        with tempfile.TemporaryDirectory() as d:
            Path(d, "jp.tbl").write_text("00=あ\n02=う\n0A=こ\n15=そ\n25=よ\n30=に\n20=A\nFF={end:1}\n", encoding="utf-8")
            Path(d, "rom.gba").write_bytes((0x08000008).to_bytes(4, "little") + b"\x20" * 4
                                           + bytes.fromhex("000A30250215 00 FF00"))
            Path(d, "slots.txt").write_text("0\n")
            r = run(SCRIPTS / "jp_left.py", f"{d}/rom.gba", "--tbl", f"{d}/jp.tbl", "--slots", f"{d}/slots.txt")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("あこにようそあ", r.stdout)

    @unittest.skipUnless(os.environ.get("MESEN"), "set MESEN to a Mesen.exe to run drawlog.lua on a tiny ROM")
    def test_drawlog_follows_jump_codes(self):
        rom = bytearray(0x8000)  # LoROM, bank 00: $8000 code, $9000/$9100 strings, $A000 the "draw routine"
        rom[0:14] = bytes.fromhex("7818FBC230A000902200A00080FE")  # sei clc xce rep#$30 ldy#$9000 jsl$00A000 bra*
        rom[0x1000:0x1005] = bytes.fromhex("41F30091FF")  # "A", then F3 lo hi: continue at $00:9100
        rom[0x1100:0x1103] = bytes.fromhex("4243FF")
        rom[0x2000] = 0x6B  # rtl
        rom[0x7FC0:0x7FD5] = b"DRAWLOG TEST".ljust(21)
        rom[0x7FFC:0x7FFE] = (0x8000).to_bytes(2, "little")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.sfc").write_bytes(rom)
            r = run(SCRIPTS / "emu.py", f"{d}/t.sfc", "--out", f"{d}/out", "--frames", "30",
                    "--script", SCRIPTS / "lua/probes/drawlog.lua", "--var", "DRAW_PC=0x00A000",
                    "--var", "PTR='dbr:y'", "--var", "EOS=0xFF", "--var", "JUMP='F3=00'")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertRegex(Path(d, "out/log.txt").read_text(), r"TEXT 9000 f\d+ 414243\n")
            # tybo's $C2:1421 is called once per character: log the string once, not once per position
            rom[5:20] = bytes.fromhex("A000902200A000C8C00390D0F680FE")  # ldy#$9000 loop: jsl$00A000 iny cpy#$9003 bne bra*
            rom[0x1000:0x1004] = bytes.fromhex("414243FF")
            Path(d, "t.sfc").write_bytes(rom)
            r = run(SCRIPTS / "emu.py", f"{d}/t.sfc", "--out", f"{d}/out2", "--frames", "30",
                    "--script", SCRIPTS / "lua/probes/drawlog.lua", "--var", "DRAW_PC=0x00A000",
                    "--var", "PTR='dbr:y'", "--var", "EOS=0xFF")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(re.findall(r"TEXT \S+", Path(d, "out2/log.txt").read_text()), ["TEXT 9000"])

    @unittest.skipUnless(os.environ.get("MESEN"), "set MESEN to a Mesen.exe to run hooks on a tiny ROM")
    def test_mesen_hooks_catch_mirrors_and_mash_drifts(self):
        # tybo: $C2 code ran as $82 (hooks never fired), WRAM writes came back as 0xFCA000, L.safe dropped the
        # write callback's return, a fixed-period --mash missed every press, ppudump died on a --route-only run
        rom = bytearray(0x10000)  # HiROM: file = $C0:0000-FFFF; $00/$40/$80:8000-FFFF mirror its upper half
        rom[0x8000:0x801D] = bytes.fromhex("7818FBC230A981008D0042A934128D80048F00A07EAF0090005C3080C0")
        # sei clc xce rep#$30 lda#$0081 sta$4200 (NMI, joypad) lda#$1234 sta$0480 sta$7EA000 lda$009000 jml$C08030
        rom[0x8030:0x803E] = bytes.fromhex("AF0090C0F48282ABAB8D800480FE")  # lda$C09000 pea$8282 plb plb sta$0480 bra*
        rom[0x8060] = 0x40  # rti
        rom[0xFFC0:0xFFD8] = b"MIRROR TEST".ljust(21) + b"\x21\x00\x06"
        rom[0xFFEA:0xFFEC] = (0x8060).to_bytes(2, "little")
        rom[0xFFFC:0xFFFE] = (0x8000).to_bytes(2, "little")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.sfc").write_bytes(rom)
            Path(d, "inc.lua").write_text('''
local function log(tag) return function(a) L.log(string.format("%s pc=%06X a=%06X", tag, L.pc(), a)) end end
L.on_exec(0xC08000, 0xC08000, log("x"))
L.on_exec(0x008030, 0x008030, log("x"))
L.on_read(0xC09000, 0xC09000, log("r"))
L.on_write(0x7EA000, 0x7EA000, log("w"))
L.on_write(0x7E0480, 0x7E0480, function(a) log("w")(a) return 0x77 end)
L.on_frame(function(f) if emu.read(0x4218, emu.memType.snesMemory) & 0x80 ~= 0 then L.log("A " .. f) end
  if f == 59 then L.log(string.format("ram480=%02X", emu.read(0x480, emu.memType.snesWorkRam))) end end)
''')
            Path(d, "p.lua").write_text('dofile(ROOT .. "inc.lua")')
            r = subprocess.run([sys.executable, "-X", "utf8", SCRIPTS / "emu.py", "t.sfc", "--out", "out", "--frames", "60",
                                "--mash", "8", "--mash-hold", "1", "--script", "p.lua"], cwd=d, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            log = Path(d, "out/log.txt").read_text()
            self.assertEqual(re.findall(r"^[xrw] .*", log, re.M), [
                "x pc=008000 a=C08000", "w pc=008011 a=7E0480", "w pc=008015 a=7EA000", "r pc=008019 a=C09000",
                "x pc=C08030 a=008030", "r pc=C08034 a=C09000", "w pc=C0803C a=7E0480"])
            self.assertIn("ram480=77", log)
            presses = [int(f) for f in re.findall(r"^A (\d+)", log, re.M)]
            self.assertGreater(len({b - a for a, b in zip(presses, presses[1:])}), 1, presses)
            r = run(SCRIPTS / "emu.py", f"{d}/t.sfc", "--out", f"{d}/route", "--route-str", "5 -",
                    "--script", SCRIPTS / "lua/probes/ppudump.lua")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(list(Path(d, "route").glob("ppu_*.vram.bin")))


class Widest(unittest.TestCase):
    def test_widest_per_group(self):
        text = [["a", "menu", "あ", "Ill"], ["b", "menu", "あ", "Wow"], ["c", "menu", "あ", "Potion"],
                ["d", "name", "あ", "Bob"], ["e", "name", "あ", "Alexandra\\nX"]]
        box = [["menu", "px", "", "s.png"], ["name", "none", "8", "s.png"]]
        px = {"I": 2, "l": 2, "W": 8, "o": 5, "w": 7}
        out = boxes.widest(text, box, 2, px)
        # menu ranks by pixels (unknown chars count as the widest, 8): Potion 6 chars wider than Wow; Ill last
        self.assertEqual(out[:2], ["menu\t42 px\tc\tPotion", "menu\t20 px\tb\tWow"])
        self.assertEqual(out[2:], ["name\t9 cells\te\tAlexandra\\nX", "name\t3 cells\td\tBob"])
        self.assertEqual(boxes.widest(text, box, 1)[0], "menu\t6 cells\tc\tPotion")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.tsv").write_text("".join("\t".join(r) + "\n" for r in text), encoding="utf-8")
            Path(d, "b.tsv").write_text("".join("\t".join(r) + "\n" for r in box), encoding="utf-8")
            Path(d, "w.tsv").write_text("".join(f"{c}\t{w}\n" for c, w in px.items()) + "#\t3\n", encoding="utf-8")
            r = run(SCRIPTS / "boxes.py", f"{d}/t.tsv", f"{d}/b.tsv", "--widest", "1", "--widths", f"{d}/w.tsv")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines(), ["menu\t42 px\tc\tPotion", "name\t9 cells\te\tAlexandra\\nX"])


class Bps(unittest.TestCase):
    def test_moved_original_data_is_source_copied_not_shipped(self):
        r = run(SCRIPTS / "bps.py", "--selftest")  # tybo: relocated text banks once put 92 KB of ROM in the patch
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_selftests(self):  # tybo: guard blocked `&& git commit` on a later line; sheet --crop outside the frame;
        # qa_gate init --glob took frame dirs; jp_left needed ~1300 --range args; textcover lost old builds' sweeps
        # Hachiemon: batches' comma-separated Avoid forms never matched; merge added "status" to every entry
        for script in ("hooks/guard_bash.py", "sheet.py", "qa_gate.py", "jp_left.py", "textcover.py", "../assets/batches.py",
                       "str2352.py", "ctrlbytes.py", "vqa.py", "subframes.py", "fmv_asr.py", "pool.py"):
            r = run(SCRIPTS / script, "--selftest")
            self.assertEqual(r.returncode, 0, script + r.stderr)


class PatchAudit(unittest.TestCase):
    """hachiemon v1.0 shipped 32 KB of ROM verbatim; gloria v1.0 427 MB re-encrypted at new offsets, no byte compare
    could see it; guardian v1.2 124 + 169 MB of re-encoded FMV."""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        rnd = __import__("random").Random(7)
        self.orig = bytes(rnd.getrandbits(8) for _ in range(1 << 20))

    def test_bps_carrying_original_bytes_fails(self):
        import bps, zlib
        tgt = self.orig[:0x1000] + b"EN" * 0x800 + self.orig[0x2000:]
        body = b"BPS1" + bps.num(len(self.orig)) + bps.num(len(tgt)) + bps.num(0) + bps.num(((len(tgt) - 1) << 2) | 1) + tgt
        body += zlib.crc32(self.orig).to_bytes(4, "little") + zlib.crc32(tgt).to_bytes(4, "little")
        body += zlib.crc32(body).to_bytes(4, "little")
        (self.tmp / "o.bin").write_bytes(self.orig), (self.tmp / "p.bps").write_bytes(body)
        r = run(SCRIPTS / "patchaudit.py", self.tmp / "o.bin", self.tmp / "p.bps")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("verbatim", r.stdout)
        good = bps.make(self.orig, tgt)
        (self.tmp / "g.bps").write_bytes(good)
        r = run(SCRIPTS / "patchaudit.py", self.tmp / "o.bin", self.tmp / "g.bps")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_xdelta_counts_stay_sector_aligned_across_chunks(self):
        # dk4 PS1: 16 MiB chunks split a 2352-byte sector, every later count shifted and 688 blocks failed as verbatim
        import patchaudit
        built = bytes(range(1, 256)) * 36 + b"\0" * (4 * 2352 - 255 * 36)  # 4 raw sectors, the last mostly zero
        (self.tmp / "o.bin").write_bytes(b"\0" * len(built)), (self.tmp / "t.bin").write_bytes(built)
        decode, chunk = patchaudit.xdelta_decode, patchaudit.CHUNK
        patchaudit.xdelta_decode = lambda exe, src, patch, out: Path(out).write_bytes(built)  # all of it carried
        patchaudit.CHUNK = 5000
        try:
            per, _ = patchaudit.carried_xdelta("xdelta3", self.tmp / "o.bin", None, self.tmp / "t.bin", self.tmp)
        finally:
            patchaudit.xdelta_decode, patchaudit.CHUNK = decode, chunk
        self.assertEqual(per, [sum(1 for b in built[i:i + 2352] if b not in (0, 255)) for i in range(0, len(built), 2352)])

    def test_verbatim_skips_filler_blocks_but_not_tiles(self):
        # doki-doki-majo NDS: 512-byte blocks of 90-99.8% one byte failed the release; two-colour tiles are real art
        import patchaudit
        blank = b"\x20" * 461 + b"\x11" * 43 + b"\x0b" * 8
        tiles = bytes(b"\x00\x11"[b & 1] for b in self.orig[:512])
        data = self.orig[:512] + blank + tiles
        (self.tmp / "o.nds").write_bytes(data), (self.tmp / "t.nds").write_bytes(data)
        self.assertEqual(patchaudit.verbatim(self.tmp / "o.nds", self.tmp / "t.nds", [512] * 3), [512, 0, 512])
        for pad in (bytes(176) + b"\xff" * 336, b"DMY " * 512, (b"\xcc" * 28 + b"\xc0\x0c\xcc\xcc") * 16):
            self.assertTrue(patchaudit.filler(pad), pad[:8])  # each stopped a release that carried nothing

    @unittest.skipUnless(__import__("shutil").which("xdelta3"), "xdelta3 not on PATH")
    def test_xdelta_reencrypted_move_counts_as_carried(self):
        moved = bytes(b ^ 0x5A for b in self.orig[:0x40000])  # a moved, re-encrypted block: new bytes to xdelta
        tgt = self.orig[0x40000:] + moved
        for name, data in (("o.bin", self.orig), ("t.bin", tgt)):
            (self.tmp / name).write_bytes(data)
        subprocess.run(["xdelta3", "-f", "-e", "-9", "-B", str(1 << 20), "-s", self.tmp / "o.bin", self.tmp / "t.bin",
                        self.tmp / "p.xdelta"], check=True)
        args = (SCRIPTS / "patchaudit.py", self.tmp / "o.bin", self.tmp / "p.xdelta", "--built", self.tmp / "t.bin")
        r = run(*args, "--max-carry", "0.1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("over --max-carry", r.stdout)
        self.assertEqual(run(*args, "--max-carry", "1").returncode, 0)


class Help(unittest.TestCase):
    def test_help_exits_zero_with_usage(self):
        for name in ("bps", "romdiff", "tbl", "iso9660", "typeset", "vramtext", "jp_left", "boxes", "patchaudit"):
            r = run(SCRIPTS / f"{name}.py", "--help")
            self.assertEqual(r.returncode, 0, f"{name}: {r.stderr}")
            self.assertGreater(len(r.stdout.strip()), 40, name)


if __name__ == "__main__":
    unittest.main()
