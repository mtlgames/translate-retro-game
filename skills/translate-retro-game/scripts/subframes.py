"""subframes.py: one frame per subtitle line, for naming each FMV line's speaker (translation.md §Voiced FMV).

    python -X utf8 subframes.py MOVIE SUBS.srt|.ass|.tsv OUTDIR
    python -X utf8 subframes.py --selftest

Grabs the frame at each line's midpoint with ffmpeg (OUTDIR/NNN_SS.mmm.png) and writes OUTDIR/lines.tsv:
n, start, end, frame, speaker (empty: fill it in from the frame and the voice; `?` if unsure), text.
TSV: seconds (Whisper CLI's integer milliseconds are detected); header with start/end (text from ja, text or en)
or bare start, end, text. A TSV with an id column holding several movies (S01B_00, S02_00 ..) is cut to the
ids that start with MOVIE's file stem + "_".
MOVIE is anything ffmpeg reads (PSP .pmf works). A PS1 .str is read as psxstr; dumpsxiso's 2336-byte sectors are converted
(str2352.py) to a temporary copy in OUTDIR. FFMPEG_IN="-f fmt .." overrides the input options.
"""
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

import nostdin
import str2352

SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def secs(h, m, s, frac):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(frac) / 10 ** len(frac)


def parse(text, ext, movie=None):
    """[(start, end, text)] from SRT, ASS or TSV text; movie (a file stem) picks its rows from a multi-movie TSV."""
    lines = []
    if ext == ".srt":
        for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
            rows = block.split("\n")
            for i, row in enumerate(rows):
                m = SRT_TIME.search(row)
                if m:
                    g = m.groups()
                    lines.append((secs(*g[:4]), secs(*g[4:]), " / ".join(rows[i + 1:]).strip()))
                    break
    elif ext == ".ass":
        fmt = section = None
        for row in text.replace("\r", "").split("\n"):
            if row.startswith("["):
                section = row.strip().lower()
            elif row.startswith("Format:") and section == "[events]":
                fmt = [f.strip().lower() for f in row[7:].split(",")]
            elif row.startswith("Dialogue:") and fmt:
                vals = row[9:].split(",", len(fmt) - 1)
                d = dict(zip(fmt, (v.strip() for v in vals)))
                t = [secs(*re.match(r"(\d+):(\d+):(\d+)\.(\d+)", d[k]).groups()) for k in ("start", "end")]
                body = re.sub(r"\{[^}]*\}", "", d["text"]).replace("\\N", " / ").replace("\\n", " / ")
                lines.append((t[0], t[1], body))
    elif ext == ".tsv":  # seconds; header with start/end (+ en/ja/text) or bare start, end, text
        rows = [r.split("\t") for r in text.replace("\r", "").split("\n") if r.strip()]
        head = [c.strip().lower() for c in rows[0]] if rows else []
        if "start" in head:
            rows = rows[1:]
            col = next((head.index(c) for c in ("ja", "text", "en") if c in head), len(head) - 1)
            a, b = head.index("start"), head.index("end")
            if movie and "id" in head:
                i, pre = head.index("id"), movie.lower() + "_"
                mine = [r for r in rows if r[i].lower().startswith(pre)]
                if not mine and any("_" in r[i] for r in rows):
                    raise ValueError(f"no id starting {pre!r}: pass the movie whose stem names its rows")
                rows = mine or rows
        else:
            a, b, col = 0, 1, 2
        # Whisper's CLI writes integer milliseconds; seconds files carry decimals
        ms = rows and all(re.fullmatch(r"\d+", r[k].strip()) for r in rows for k in (a, b))
        lines = [(float(r[a]) / (1000 if ms else 1), float(r[b]) / (1000 if ms else 1),
                  r[col].strip() if col < len(r) else "") for r in rows]
    else:
        raise ValueError(f"unknown subtitle type {ext}: want .srt, .ass or .tsv")
    return sorted(lines)


def main(movie, subs, out):
    lines = parse(Path(subs).read_text(encoding="utf-8-sig"), Path(subs).suffix.lower(), Path(movie).stem)
    if not lines:
        sys.exit(f"{subs}: no subtitle lines")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    pre, tmp = shlex.split(os.environ.get("FFMPEG_IN", "")), None
    if not pre and Path(movie).suffix.lower() == ".str":
        pre, d = ["-f", "psxstr"], Path(movie).read_bytes()
        if len(d) % 2352 or d[:12] != str2352.SYNC:
            tmp = out / ".movie.2352.str"
            tmp.write_bytes(str2352.convert(d))
            movie = str(tmp)
    rows = ["n\tstart\tend\tframe\tspeaker\ttext"]
    for n, (a, b, text) in enumerate(lines, 1):
        mid = (a + b) / 2
        png = out / f"{n:03d}_{mid:06.3f}.png"
        ss = ["-ss", f"{mid:.3f}"]
        for args in (ss + pre + ["-i", movie], pre + ["-i", movie] + ss):  # fast seek, then decode-from-start
            png.unlink(missing_ok=True)  # PSP .pmf: fast seek lands off a keyframe and h264 fails
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", *args, "-frames:v", "1", str(png)],
                               capture_output=True, text=True)
            if not r.returncode and png.exists():
                break
        else:
            print(f"line {n} at {mid:.3f}s: no frame ({r.stderr.strip()[-200:]})", file=sys.stderr)
        rows.append(f"{n}\t{a:.3f}\t{b:.3f}\t{png.name if png.exists() else ''}\t\t{text}")
    if tmp:
        tmp.unlink()
    (out / "lines.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"{out}: {len(lines)} lines, {sum(1 for r in rows[1:] if r.split(chr(9))[3])} frames, lines.tsv")


def selftest():
    srt = "1\r\n00:00:01,000 --> 00:00:02,500\r\nおはよう\r\n\r\n2\n00:01:00.20 --> 00:01:01.00\nまた\n明日\n"
    assert parse(srt, ".srt") == [(1.0, 2.5, "おはよう"), (60.2, 61.0, "また / 明日")], parse(srt, ".srt")
    ass = ("[V4+ Styles]\nFormat: Name, Fontname\n[Events]\n"
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
           "Dialogue: 0,0:00:03.50,0:00:05.00,Default,,0,0,0,,{\\an2}Wait, what?\\NNo!\n"
           "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,First\n")
    assert parse(ass, ".ass") == [(1.0, 2.0, "First"), (3.5, 5.0, "Wait, what? / No!")], parse(ass, ".ass")
    assert parse("0.00\t7.04\tああ\n7.04\t8.90\t何\n", ".tsv") == [(0.0, 7.04, "ああ"), (7.04, 8.9, "何")]
    assert parse("id\tstart\tend\tja\ten\nx\t1.5\t2\tはい\tYes\n", ".tsv") == [(1.5, 2.0, "はい")]
    multi = "id\tstart\tend\tja\ten\nS01_00\t1\t2.5\tA\ta\nS01B_00\t3.0\t4\tB\tb\nS01B_01\t5\t6\tC\tc\n"
    assert parse(multi, ".tsv", "S01B") == [(3.0, 4.0, "B"), (5.0, 6.0, "C")]
    assert parse(multi, ".tsv", "S01") == [(1.0, 2.5, "A")]
    try: parse(multi, ".tsv", "S99"); raise AssertionError("accepted unknown movie")
    except ValueError: pass
    assert parse("start\tend\ttext\n0\t1500\tA\n1500\t3020\tB\n", ".tsv") == [(0.0, 1.5, "A"), (1.5, 3.02, "B")]
    try: parse("", ".vtt"); raise AssertionError("accepted .vtt")
    except ValueError: pass
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]: selftest(); sys.exit()
    if len(sys.argv) != 4: sys.exit(__doc__)
    try: main(*sys.argv[1:])
    except (ValueError, OSError) as e: sys.exit(str(e))
