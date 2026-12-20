"""Which screenshots still show Japanese? A local-OCR backstop for the graphics survey (phase 1) and the phase-8
"still Japanese in graphics" check. Optional: without rapidocr it runs the prefilter only and says so.

    pip install rapidocr_onnxruntime          # CPU, ~50 MB of models on first use
    python -X utf8 ocr_jp.py PNG|DIR .. [--out work/qa/ocr_jp.tsv] [--min 1] [--scale 2]

Prefilter (no OCR): a flat frame (fades, blank screens) can't hold text and is skipped. OCR: the frame is scaled up
nearest-neighbour (pixel fonts read badly at 1x) and flagged when it reads --min or more CJK characters. The bundled
model is Chinese: it reads kanji and turns kana into look-alike hanzi, so treat the text as a hint, not a
transcription; only "flagged or not" is meant. Writes path<TAB>CJK count<TAB>text for flagged frames.
"""
import argparse
from pathlib import Path
import re
import sys

from PIL import Image, ImageStat

CJK = re.compile(r"[぀-ヿ㐀-鿿]")


def flat(im):
    """Fades and blank screens: almost one colour."""
    return max(ImageStat.Stat(im.convert("L")).stddev) < 6


def frames(paths):
    for p in map(Path, paths):
        yield from sorted(p.rglob("*.png")) if p.is_dir() else [p]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--min", type=int, default=1)
    ap.add_argument("--scale", type=int, default=2)
    a = ap.parse_args(argv)
    try:
        import numpy as np
        from rapidocr_onnxruntime import RapidOCR
        # shortcut: 2 threads, so parallel runs across projects do not each take every core; raise if one big run is too slow
        engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    except ImportError:
        engine = None
        print("rapidocr_onnxruntime not installed: prefilter only (pip install rapidocr_onnxruntime)", file=sys.stderr)
    rows, seen, skipped = [], 0, 0
    for path in frames(a.paths):
        seen += 1
        im = Image.open(path).convert("RGB")
        if flat(im):
            skipped += 1
            continue
        if engine is None:
            rows.append(f"{path}\t\t(not OCR'd)")
            continue
        found, _ = engine(np.array(im.resize((im.width * a.scale, im.height * a.scale), Image.NEAREST)))
        text = " ".join(t for _, t, _ in found or [])
        if len(CJK.findall(text)) >= a.min:
            rows.append(f"{path}\t{len(CJK.findall(text))}\t{text}")
    print(f"{seen} frames, {skipped} flat, {len(rows)} " + ("flagged" if engine else "to check by eye"))
    print("\n".join(rows[:200]))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text("".join(r + "\n" for r in rows), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
