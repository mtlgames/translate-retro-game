"""Read on-screen text back from SNES video memory instead of trusting screenshots (emulator-qa.md §Screen tour).
Per text line, the non-blank tile columns in its tilemap rows must equal the expected string's non-space characters:
that catches lost characters, a wrap into the next row and stray tiles, in any language, with no OCR.

    python -X utf8 vramtext.py DUMPDIR --text TEXT.tsv [--bg 3] [--blank 0FF,100] [--sheet]
    python -X utf8 vramtext.py DUMPDIR [--bg 3]      no --text: each dump's non-blank map rows, to write TEXT.tsv

DUMPDIR   searched recursively for NAME.vram.bin + NAME.ppu.txt (probes/ppudump.lua, L.dump_ppu). A dump's key is
          its path under DUMPDIR without the suffix: ppu_000850, case3/ppu_000850.
TEXT.tsv  "dump<TAB>rows<TAB>text[<TAB>cols]" per on-screen line (# comments ok). rows = a tilemap row, or R0-R1 when
          the font is taller than one tile; cols = C0-C1 to leave box borders out (default: the whole map width).
--bg      BG layer 1-4 holding the text (default 3, the usual mode-1 text layer). Tilemap and chr base, map size and
          bpp come from each dump's .ppu.txt (Mesen ppu.layers[n].tilemapAddress / chrAddress, word addresses, and
          ppu.bgMode), so scenes with different bases need no settings. Tile index = entry & 0x3FF.
Blank tile: all-zero pixels, the map's most common tile (the box fill), or a --blank tile index (hex).
--sheet   render each listed dump's layer to NAME.text.png, and all of them to DUMPDIR/text_sheet.png.
Exit 1 on any mismatch or missing dump.
"""
import argparse
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sheet as sheetmod  # noqa: E402
import tiles  # noqa: E402

# bits per pixel of BG1-4 per BG mode (mode 7: 8 bpp, but its own map layout: not handled)
BPP = {0: (2, 2, 2, 2), 1: (4, 4, 2), 2: (4, 4), 3: (8, 4), 4: (8, 2), 5: (4, 2), 6: (4,)}


def load_ppu(path):
    ppu = {}
    for line in open(path, encoding="utf-8"):
        k, _, v = line.strip().partition("=")
        ppu[k.lower()] = 1 if v == "true" else 0 if v == "false" else int(float(v)) if v else 0
    return ppu


class Layer:
    """One BG layer of one dump: entry(x, y) -> tile index, blank(tile)."""

    def __init__(self, prefix, bg, extra_blank=()):
        self.vram = open(prefix + ".vram.bin", "rb").read()
        ppu = load_ppu(prefix + ".ppu.txt")
        key = f"ppu.layers[{bg - 1}]."
        try:
            self.map_at = ppu[key + "tilemapaddress"] * 2 % len(self.vram)
            self.chr_at = ppu[key + "chraddress"] * 2 % len(self.vram)
            self.bpp = BPP[ppu["ppu.bgmode"]][bg - 1]
        except (KeyError, IndexError):
            sys.exit(f"{prefix}.ppu.txt: no BG{bg} tilemap/chr address or BG mode {ppu.get('ppu.bgmode')} has no BG{bg}")
        self.w = 64 if ppu.get(key + "doublewidth") else 32
        self.h = 64 if ppu.get(key + "doubleheight") else 32
        self.size = 8 * self.bpp
        common = Counter(self.entry(x, y) for y in range(self.h) for x in range(self.w)).most_common(1)[0][0]
        self.blanks = {common, *extra_blank}

    def entry(self, x, y):
        k = (y // 32) * (self.w // 32) * 1024 + (x // 32) * 1024 + (y % 32) * 32 + x % 32  # 32x32 screens
        a = (self.map_at + 2 * k) % len(self.vram)
        return int.from_bytes(self.vram[a:a + 2], "little") & 0x3FF

    def blank(self, tile):
        a = (self.chr_at + tile * self.size) % len(self.vram)
        return tile in self.blanks or not any(self.vram[a:a + self.size])

    def columns(self, r0, r1, c0=0, c1=None):
        """Columns c0..c1 holding a non-blank tile in any of rows r0..r1."""
        c1 = self.w - 1 if c1 is None else c1
        return [x for x in range(c0, c1 + 1) if any(not self.blank(self.entry(x, y)) for y in range(r0, r1 + 1))]


def span(s):
    lo, _, hi = s.partition("-")
    return int(lo), int(hi or lo)


def dumps(root):
    return {p.relative_to(root).as_posix()[:-len(".vram.bin")]: str(p)[:-len(".vram.bin")]
            for p in sorted(Path(root).rglob("*.vram.bin")) if Path(str(p)[:-len(".vram.bin")] + ".ppu.txt").exists()}


def check(root, text_path, bg, blank=()):
    """-> (problems, keys of the dumps used)."""
    found, layers, bad = dumps(root), {}, []
    for n, line in enumerate(open(text_path, encoding="utf-8"), 1):
        line = line.rstrip("\r\n")
        if not line.strip() or line.startswith("#"):
            continue
        key, rows, text, *cols = line.split("\t")
        if key not in found:
            bad.append(f"{text_path}:{n}: no dump {key!r} in {root}")
            continue
        if key not in layers:
            layers[key] = Layer(found[key], bg, blank)
        got = len(layers[key].columns(*span(rows), *(span(cols[0]) if cols and cols[0] else ())))
        want = len("".join(text.split()))
        if got != want:
            bad.append(f"{key} rows {rows}: {got} tile columns, text has {want}: {text}")
    return bad, list(layers)


def render(found, keys, bg, blank, out):
    pngs = []
    for k in keys:
        lay = Layer(found[k], bg, blank)
        pal = found[k] + ".pal.bin"
        pngs.append(found[k] + ".text.png")
        tiles.render_map(lay.vram, f"snes{lay.bpp}", lay.map_at, lay.chr_at, lay.w, lay.h,
                         pal if os.path.exists(pal) else None, 1, pngs[-1])
    if pngs:
        sheetmod.sheet([sheetmod.read_png(p) for p in pngs], min(4, len(pngs)), out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dumpdir")
    ap.add_argument("--text")
    ap.add_argument("--bg", type=int, default=3, choices=range(1, 5))
    ap.add_argument("--blank", default="", help="extra blank tile indices, hex, comma-separated")
    ap.add_argument("--sheet", action="store_true")
    a = ap.parse_args(argv)
    blank = {int(t, 16) for t in a.blank.split(",") if t}
    found = dumps(a.dumpdir)
    if not a.text:
        for key, prefix in found.items():
            lay = Layer(prefix, a.bg, blank)
            for y in range(lay.h):
                cols = lay.columns(y, y)
                if cols:
                    print(f"{key}\trow {y}\t{len(cols)} columns\t{cols[0]}-{cols[-1]}")
        return 0
    bad, used = check(a.dumpdir, a.text, a.bg, blank)
    if a.sheet:
        out = os.path.join(a.dumpdir, "text_sheet.png")
        render(found, used, a.bg, blank, out)
        print(f"sheet: {out}")
    for p in bad:
        print(p)
    print(f"vramtext: {len(bad)} problems")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
