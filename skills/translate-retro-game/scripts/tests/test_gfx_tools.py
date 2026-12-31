"""Graphics and PSP tools on synthetic data: tiles sweep, rectcover --new, vramfind --poison, gim scan/roundtrip,
--help on the argparse CLIs, fetch_emu SOURCE.txt and tool asset picks. No ROMs, no network."""
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import fetch_emu
import gim
import sheet
import tiles
import vramfind


def run(script, *args, cwd=None):
    return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / script), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", cwd=cwd)


def make_gim(seed):
    """16x8 idx8 image with a 256-entry RGBA8888 palette after it."""
    rnd = random.Random(seed)

    def block(kind, payload):
        return struct.pack("<HHIII", kind, 0, 16 + len(payload), 0, 16) + payload

    def data(fmt, w, h, pix):
        head = bytearray(48)
        struct.pack_into("<HHHHHHHHH", head, 0, 48, 0, fmt, 0, w, h, 8, 0, 0)
        struct.pack_into("<III", head, 24, 0, 48, 48 + len(pix))
        return bytes(head) + pix

    image = block(4, data(5, 16, 8, bytes(rnd.randrange(16) for _ in range(128))))
    pal = block(5, data(3, 256, 1, b"".join(bytes([i, 255 - i, seed & 255, 255]) for i in range(256))))
    return b"MIG.00.1PSP".ljust(16, b"\0") + block(2, block(3, image + pal))


class GfxTools(unittest.TestCase):
    def test_sweep_renders_every_bank_and_lists_skips(self):
        rnd = random.Random(2)
        with tempfile.TemporaryDirectory() as d:
            rom = Path(d, "game.sfc")
            rom.write_bytes(bytes(rnd.randrange(256) for _ in range(0x100)) + b"\xff" * 0x100)
            blocks = Path(d, "blocks")
            blocks.mkdir()
            (blocks / "a.bin").write_bytes(bytes(rnd.randrange(256) for _ in range(64)))
            (blocks / "tiny.bin").write_bytes(b"\1\2")
            out = Path(d, "sweep")
            r = run("tiles.py", "sweep", rom, blocks, "--fmt", "snes4,gba4", "--out", out, "--bank", "100")
            self.assertEqual(r.returncode, 0, r.stderr)
            index = (out / "index.tsv").read_text(encoding="utf-8").splitlines()[1:]
            self.assertEqual([(row.split("\t")[2], row.split("\t")[4]) for row in index],
                             [("0", "snes4"), ("0", "gba4"), ("0", "snes4"), ("0", "gba4")])
            self.assertEqual(sorted(p.name for p in out.glob("*.png")), [f"0000{i}.png" for i in range(1, 5)])
            self.assertEqual(sheet.read_png(str(out / "00001.png"))[:2], (128, 8))  # 8 snes4 tiles, 16 cols
            skipped = (out / "skipped.tsv").read_text(encoding="utf-8")
            self.assertEqual(skipped.count("flat fill FF"), 2)
            self.assertEqual(skipped.count("less than one"), 2)
            self.assertIn("skipped", r.stdout)

    def test_rectcover_new_fails_on_pixels_changed_outside_rects(self):
        white, black = (255, 255, 255), (0, 0, 0)

        def png(path, ink):
            rows = [b"".join(bytes(black if (x, y) in ink else white) for x in range(8)) for y in range(8)]
            sheet.write_png(str(path), 8, 8, rows)

        with tempfile.TemporaryDirectory() as d:
            orig, inside, outside = Path(d, "o.png"), Path(d, "i.png"), Path(d, "x.png")
            png(orig, {(3, 3)})
            png(inside, {(2, 2), (4, 4)})
            png(outside, {(3, 3), (7, 0)})
            self.assertEqual(run("rectcover.py", orig, "2,2,3,3", "--new", inside).returncode, 0)
            r = run("rectcover.py", orig, "2,2,3,3", "--new", outside)
            self.assertEqual(r.returncode, 1)
            self.assertIn("(7,0)", r.stdout)

    def test_vramfind_poison_fills_each_run(self):
        a, b = bytes(range(32)), bytes(range(32, 64))
        rom = b"\0" * 64 + a + b + b"\x11" * 32 + a[::-1]
        sources = [("dir/game.gba", rom)]
        runs, _ = vramfind.match(a + b + a[::-1], sources, 32)
        with tempfile.TemporaryDirectory() as d:
            paths = vramfind.poison(runs, sources, 32, d)
            self.assertEqual([os.path.basename(p) for p in paths], ["01_000040-00007F_game.gba",
                                                                    "02_0000A0-0000BF_game.gba"])
            first = Path(paths[0]).read_bytes()
            self.assertEqual(first[64:128], b"\xff" * 64)
            self.assertEqual(first[:64] + first[128:], rom[:64] + rom[128:])
        with tempfile.TemporaryDirectory() as d:  # two VRAM spots loaded from one ROM run: one copy (tybo)
            runs, _ = vramfind.match(a + b + a + b, sources, 32)
            self.assertEqual(len(vramfind.poison(runs, sources, 32, d)), 1)

    def test_gim_scan_keys_copies_and_roundtrip(self):
        g1, g2 = make_gim(1), make_gim(2)
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "unpack")
            src.mkdir()
            (src / "0.bin").write_bytes(b"junk" + g1 + b"pad" + g1)
            (src / "1.bin").write_bytes(g2 + b"MIG.00.1PSP")  # truncated header at the end
            out = Path(d, "gim")
            r = run("gim.py", "scan", src, "--out", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            o2 = 4 + len(g1) + 3
            self.assertEqual(sorted(p.name for p in out.glob("*.gim")), ["000_4.gim", "001_0.gim"])
            rows = [line.split("\t") for line in (out / "index.tsv").read_text(encoding="utf-8").splitlines()[1:]]
            self.assertEqual([(k, c) for k, *_, c in rows], [("000_4", "000_4"), (f"000_{o2:X}", "000_4"),
                                                             ("001_0", "001_0")])
            self.assertIn(f"skipped 001_{len(g2):X}", r.stdout)
            self.assertEqual((out / "000_4.gim").read_bytes(), g1)
            self.assertEqual([st for *_, st in gim.roundtrip(str(out))], ["bytes", "bytes"])
            self.assertEqual(run("gim.py", "roundtrip", out).returncode, 0)

    def test_cli_help_exits_zero(self):
        for script in ("gim.py", "cpk.py", "sfo.py", "showgim.py", "tiles.py", "rectcover.py", "vramfind.py",
                       "fetch_emu.py"):
            r = run(script, "--help")
            self.assertEqual(r.returncode, 0, f"{script}: {r.stderr}")

    def test_cpk_rebuild_list_names_and_kept_compressed_sizes(self):
        def utf(cols, rows):  # @UTF table, every column stored per row; cols: (name, type 2/4/6/0xA)
            strs, fmt = bytearray(b"<NULL>\0"), {2: ">H", 4: ">I", 6: ">Q", 0xA: ">I"}
            def s(x):
                strs[len(strs):] = x.encode() + b"\0"
                return len(strs) - len(x) - 1
            schema = b"".join(bytes([0x50 | t]) + struct.pack(">I", s(n)) for n, t in cols)
            body = b"".join(struct.pack(fmt[t], s(row[n]) if t == 0xA else row[n]) for row in rows for n, t in cols)
            rowlen = sum(struct.calcsize(fmt[t]) for _, t in cols)
            rows_off = 24 + len(schema)
            hdr = struct.pack(">IIIIHHI", rows_off, rows_off + len(body), rows_off + len(body) + len(strs), 0,
                              len(cols), rowlen, len(rows))
            return b"@UTF" + struct.pack(">I", 24 + len(schema) + len(body) + len(strs)) + hdr + schema + body + strs
        toc = utf([("DirName", 0xA), ("FileName", 0xA), ("FileSize", 4), ("ExtractSize", 4), ("FileOffset", 6)],
                  [{"DirName": "d", "FileName": "a.bin", "FileSize": 5, "ExtractSize": 5, "FileOffset": 0x800},
                   {"DirName": "d", "FileName": "b.bin", "FileSize": 4, "ExtractSize": 9, "FileOffset": 0x1000}])
        info = utf([("TocOffset", 6), ("TocSize", 6), ("ContentOffset", 6), ("ContentSize", 6), ("Align", 2)],
                   [{"TocOffset": 0x800, "TocSize": 16 + len(toc), "ContentOffset": 0x1000, "ContentSize": 0x804,
                     "Align": 0x800}])
        img = bytearray(0x1804)
        img[:16 + len(info)] = b"CPK ".ljust(16, b"\0") + info
        img[0x800:0x810 + len(toc)] = b"TOC ".ljust(16, b"\0") + toc
        img[0x1000:0x1005], img[0x1800:0x1804] = b"AAAAA", b"CMP!"
        with tempfile.TemporaryDirectory() as d:
            src, new, out = Path(d, "x.cpk"), Path(d, "a.new"), Path(d, "out.cpk")
            src.write_bytes(img)
            new.write_bytes(b"EN" * 1500)
            self.assertIn("6144         4         9 d/b.bin", run("cpk.py", "list", src).stdout)
            r = run("cpk.py", "rebuild", src, out, f"d/a.bin={new}")  # the name as `list` prints it
            self.assertEqual(r.returncode, 0, r.stderr)
            import cpk
            _, ents = cpk.open_cpk(str(out))
            data = out.read_bytes()
            self.assertEqual([(e.name, e.csize, e.size) for e in ents], [("a.bin", 3000, 3000), ("b.bin", 4, 9)])
            self.assertEqual(data[ents[0].off:ents[0].off + 3000], b"EN" * 1500)
            self.assertEqual(data[ents[1].off:ents[1].off + 4], b"CMP!")
            r = run("cpk.py", "rebuild", src, out, f"c.bin={new}")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not in the CPK: c.bin", r.stderr)
            # twinkle-crusaders KCARD.CPK: TOC and ETOC behind the content came out broken without an error; two rows on
            # one copy of a file (time-travelers) doubled it
            toc = utf([("DirName", 0xA), ("FileName", 0xA), ("FileSize", 4), ("ExtractSize", 4), ("FileOffset", 6)],
                      [{"DirName": "d", "FileName": n, "FileSize": z, "ExtractSize": z, "FileOffset": o}
                       for n, z, o in (("a.bin", 5, 0), ("b.bin", 4, 0x800), ("c.bin", 4, 0x800))])
            info = utf([("TocOffset", 6), ("TocSize", 6), ("EtocOffset", 6), ("EtocSize", 6), ("ContentOffset", 6), ("Align", 2)],
                       [{"TocOffset": 0x1800, "TocSize": 16 + len(toc), "EtocOffset": 0x2000, "EtocSize": 4,
                         "ContentOffset": 0x800, "Align": 0x800}])
            img = bytearray(0x2004)
            img[:16 + len(info)] = b"CPK ".ljust(16, b"\0") + info
            img[0x800:0x805], img[0x1000:0x1004], img[0x2000:0x2004] = b"AAAAA", b"BBBB", b"ETOC"
            img[0x1800:0x1810 + len(toc)] = b"TOC ".ljust(16, b"\0") + toc
            src.write_bytes(img)
            self.assertEqual(cpk.rebuild(str(src), {}), bytes(img))
            out.write_bytes(cpk.rebuild(str(src), {"a.bin": b"EN" * 1500}))
            r, ents = cpk.open_cpk(str(out))
            data = out.read_bytes()
            self.assertEqual([data[e.off:e.off + e.csize] for e in ents], [b"EN" * 1500, b"BBBB", b"BBBB"])
            self.assertEqual((r["TocOffset"], data[r["EtocOffset"]:]), (0x2000, b"ETOC"))

    def test_cpk_itoc_only_lists_and_rebuilds_by_id(self):
        # gloria-union-en DATA.DNS: an ITOC-only CPK (no names) listed nothing and rebuild refused it
        import cpk
        def utf(cols, rows, blob=b""):  # @UTF table, every column per row; types 2/4/6, 0xB = (offset, size) into blob
            fmt = {2: ">H", 4: ">I", 6: ">Q", 0xB: ">II"}
            strs = b"<NULL>\0" + b"".join(n.encode() + b"\0" for n, _ in cols)
            offs = [7 + sum(len(n) + 1 for n, _ in cols[:i]) for i in range(len(cols))]
            schema = b"".join(bytes([0x50 | t]) + struct.pack(">I", o) for (_, t), o in zip(cols, offs))
            body = b"".join(struct.pack(fmt[t], *(r[n] if t == 0xB else (r[n],))) for r in rows for n, t in cols)
            ro = 24 + len(schema); so = ro + len(body); do = so + len(strs)
            hdr = struct.pack(">IIIIHHI", ro, so, do, 0, len(cols), sum(struct.calcsize(fmt[t]) for _, t in cols), len(rows))
            return b"@UTF" + struct.pack(">I", do + len(blob)) + hdr + schema + body + strs + blob
        sub = lambda w, rows: cpk._subtable(utf([("ID", 2), ("FileSize", w), ("ExtractSize", w)], []),
                                            b"".join(struct.pack(">H" + "HI"[w == 4] * 2, *x) for x in rows))
        low, high = sub(2, [(0, 5, 5), (1, 4, 9)]), sub(4, [])  # id 1 kept CRILAYLA-compressed: 4 stored, 9 unpacked
        outer = utf([("FilesL", 4), ("FilesH", 4), ("DataL", 0xB), ("DataH", 0xB)],
                    [{"FilesL": 2, "FilesH": 0, "DataL": (0, len(low)), "DataH": (len(low), len(high))}], low + high)
        itoc = b"ITOC\xff\0\0\0" + struct.pack("<I", len(outer)) + bytes(4) + outer
        info = utf([(n, 6) for n in ("ItocOffset", "ItocSize", "ContentOffset", "ContentSize", "EnabledDataSize",
                                     "EnabledPackedSize")] + [("Align", 2)],
                   [{"ItocOffset": 0x800, "ItocSize": len(itoc), "ContentOffset": 0x1000, "ContentSize": 0x1000,
                     "EnabledDataSize": 9, "EnabledPackedSize": 14, "Align": 0x800}])
        img = bytearray(0x1804)
        img[:16 + len(info)] = b"CPK ".ljust(16, b"\0") + info
        img[0x800:0x800 + len(itoc)] = itoc
        img[0x1000:0x1005], img[0x1800:0x1804] = b"AAAAA", b"CMP!"
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "x.cpk"); src.write_bytes(img)
            self.assertEqual(run("cpk.py", "list", src).stdout.split("\n")[:2],
                             ["      4096         5         5 0", "      6144         4         9 1"])
            self.assertEqual(cpk.rebuild(str(src), {}), bytes(img))  # identity
            out = Path(d, "out.cpk"); out.write_bytes(cpk.rebuild(str(src), {"0": b"EN" * 0x9000}))  # > 0xFFFF: DataH
            _, ents = cpk.open_cpk(str(out))
            self.assertEqual([(e.name, e.csize, e.size) for e in ents], [("0", 0x12000, 0x12000), ("1", 4, 9)])
            self.assertEqual(out.read_bytes()[ents[1].off:ents[1].off + 4], b"CMP!")
            with self.assertRaisesRegex(ValueError, "not in the CPK: 7"):
                cpk.rebuild(str(src), {"7": b""})
            # dramatic-dungeon faCpkData.cpk: the ITOC behind the content, no ContentSize column
            info = utf([(n, 6) for n in ("ItocOffset", "ItocSize", "ContentOffset", "EnabledDataSize", "EnabledPackedSize")]
                       + [("Align", 2)], [{"ItocOffset": 0x1800, "ItocSize": len(itoc), "ContentOffset": 0x800,
                                           "EnabledDataSize": 9, "EnabledPackedSize": 14, "Align": 0x800}])
            img = bytearray(0x1800) + itoc
            img[:16 + len(info)] = b"CPK ".ljust(16, b"\0") + info
            img[0x800:0x805], img[0x1000:0x1004] = b"AAAAA", b"CMP!"
            src.write_bytes(img)
            self.assertEqual(cpk.rebuild(str(src), {}), bytes(img))
            out.write_bytes(cpk.rebuild(str(src), {"0": b"EN" * 0x9000}))
            _, ents = cpk.open_cpk(str(out))
            self.assertEqual([(e.name, e.csize) for e in ents], [("0", 0x12000), ("1", 4)])
            self.assertEqual(out.read_bytes()[ents[1].off:ents[1].off + 4], b"CMP!")

    def test_inpaint_dark_lettering_keeps_the_arts_whites(self):
        # gloria-union-en: black letters with a white rim; the white-only mask also ate the art's own white
        from PIL import Image
        import typeset
        img = Image.new("RGBA", (40, 12), (90, 120, 200, 255))
        for x in range(4, 12):
            for y in range(3, 9):
                img.putpixel((x, y), (255, 255, 255, 255))   # rim
        for x in range(6, 10):
            for y in range(5, 7):
                img.putpixel((x, y), (0, 0, 0, 255))          # letter
        for x in range(30, 36):
            img.putpixel((x, 6), (255, 255, 255, 255))       # a white highlight in the art, far from any letter
        out = typeset.inpaint(img, (0, 0, 40, 12), dark_max=60)
        self.assertGreater(min(out.getpixel((7, 5))[:3]), 60)           # the letter is gone
        self.assertEqual(out.getpixel((32, 6)), (255, 255, 255, 255))   # the highlight stays

    def test_sfo_sets_a_title_with_multibyte_past_the_old_length(self):
        import sfo
        keys, data = b"CATEGORY\0TITLE\0\0\0", b"UG\0\0" + b"Cube\0".ljust(32, b"\0")
        sfo_bytes = (b"\0PSF" + struct.pack("<IIII", 0x101, 52, 52 + len(keys), 2)
                     + struct.pack("<HHIII", 0, 0x204, 3, 4, 0) + struct.pack("<HHIII", 9, 0x204, 5, 32, 4)
                     + keys + data)
        out = sfo.read(sfo.set_str(sfo_bytes, "TITLE", "Cubeテスト"))  # テ straddles the old len 5
        self.assertEqual((out["TITLE"][1], out["TITLE"][4], out["CATEGORY"][4]), (14, "Cubeテスト", "UG"))
        with tempfile.TemporaryDirectory() as d:
            Path(d, "P.SFO").write_bytes(sfo_bytes)
            r = run("sfo.py", Path(d, "P.SFO"), "NOPE=x", "-o", Path(d, "o.SFO"))
            self.assertIn("NOPE: not in the SFO", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_showgim_explains_missing_work_gim(self):
        with tempfile.TemporaryDirectory() as d:
            r = run("showgim.py", "out.png", "*", cwd=d)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("gim.py scan", r.stderr)
            self.assertNotIn("max()", r.stderr)

    def test_fetch_writes_source_and_picks_tool_assets(self):
        assets = {"RPGHacker/asar": ["asar191.zip"], "Kingcom/armips": ["armips-v0.11.0-windows-x86.7z"],
                  "Alcaro/Flips": ["flips-linux.zip", "flips-windows.zip"],
                  "jmacd/xdelta-gpl": ["xdelta3-3.1.0-i686.exe.zip", "xdelta3-3.1.0-x86_64.exe.zip.sign",
                                       "xdelta3-3.1.0-x86_64.exe.zip", "xdelta3-3.1.0.tar.gz"],
                  "Lameguy64/mkpsxiso": ["mkpsxiso-2.30-Darwin.zip", "mkpsxiso-2.30-Linux.deb",
                                         "mkpsxiso-2.30-Linux.zip", "mkpsxiso-2.30-win64.zip"],
                  "mtlgames/pcsx-redux": ["pcsx-redux-qa-745a0a76-win64.zip"],
                  "melonDS-emu/melonDS": ["melonDS-1.1-ubuntu-x86_64.zip", "melonDS-1.1-windows-aarch64.zip",
                                          "melonDS-1.1-windows-x86_64.zip"]}

        def fake_get(url, as_json=False):
            repo = url.split("/repos/")[1].split("/releases")[0]
            return {"tag_name": "v9", "assets": [{"name": n, "browser_download_url": "https://dl/" + n}
                                                 for n in assets[repo]]}

        want = {"asar": "asar191.zip", "armips": "armips-v0.11.0-windows-x86.7z", "flips": "flips-windows.zip",
                "xdelta3": "xdelta3-3.1.0-x86_64.exe.zip", "mkpsxiso": "mkpsxiso-2.30-win64.zip",
                "pcsx": "pcsx-redux-qa-745a0a76-win64.zip", "melonds": "melonDS-1.1-windows-x86_64.zip"}
        with patch.object(fetch_emu, "get", fake_get):
            for tool, name in want.items():
                self.assertEqual(fetch_emu.pick(tool, "windows", "x64"), (name, "https://dl/" + name, "v9"))
            self.assertEqual(fetch_emu.pick("mkpsxiso", "linux", "x64")[0], "mkpsxiso-2.30-Linux.zip")
        gone = fetch_emu.urllib.error.HTTPError("u", 404, "Not Found", None, None)
        with patch.object(fetch_emu, "get", side_effect=gone), self.assertRaisesRegex(SystemExit, "no release yet"):
            fetch_emu.pick("pcsx2-headless", "windows", "x64")
        with tempfile.TemporaryDirectory() as d, \
                patch.object(fetch_emu, "pick", return_value=("x.zip", "https://dl/x.zip", "v9")), \
                patch.object(fetch_emu, "get", return_value=b""), patch.object(fetch_emu, "unpack"), \
                patch.object(sys, "argv", ["fetch_emu.py", "flips", "--dest", d]):
            fetch_emu.main()
            self.assertEqual(Path(d, "flips", "SOURCE.txt").read_text(encoding="utf-8"), "flips v9\nhttps://dl/x.zip\n")

    def test_fetch_force_replaces_all_or_nothing(self):
        real_open = open
        with tempfile.TemporaryDirectory() as d:
            new, dest = Path(d, "new"), Path(d, "dest")
            for root, text in ((new, "new"), (dest, "old")):
                (root / "sub").mkdir(parents=True)
                for f in ("a.dll", "sub/z.exe"):
                    (root / f).write_text(text)
            (dest / "settings.ini").write_text("mine")

            def locked(path, mode="r", *args, **kw):  # as Windows does for the exe of a running emulator
                if str(path).endswith("z.exe") and "+" in mode:
                    raise PermissionError(13, "Permission denied")
                return real_open(path, mode, *args, **kw)

            with patch.object(fetch_emu, "open", locked, create=True), self.assertRaisesRegex(SystemExit, "nothing was changed"):
                fetch_emu.install(str(new), str(dest))
            self.assertEqual((dest / "a.dll").read_text(), "old")
            fetch_emu.install(str(new), str(dest))
            self.assertEqual([(dest / f).read_text() for f in ("a.dll", "sub/z.exe", "settings.ini")], ["new", "new", "mine"])


if __name__ == "__main__":
    unittest.main()
