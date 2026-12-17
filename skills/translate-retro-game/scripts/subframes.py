"""subframes.py: one frame per subtitle line, for naming each FMV line's speaker (translation.md §Voiced FMV).

    python -X utf8 subframes.py MOVIE SUBS.srt|.ass OUTDIR
    python -X utf8 subframes.py --selftest

Grabs the frame at each line's midpoint with ffmpeg (OUTDIR/NNN_SS.mmm.png) and writes OUTDIR/lines.tsv:
n, start, end, frame, speaker (empty: fill it in from the frame and the voice; `?` if unsure), text.
MOVIE is anything ffmpeg reads; for a PS1 STR run str2352.py first and pass `-f psxstr` via FFMPEG_IN="-f psxstr".
"""
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def secs(h, m, s, frac):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(frac) / 10 ** len(frac)


def parse(text, ext):
    """[(start, end, text)] from SRT or ASS text."""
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
    else:
        raise ValueError(f"unknown subtitle type {ext}: want .srt or .ass")
    return sorted(lines)


def main(movie, subs, out):
    lines = parse(Path(subs).read_text(encoding="utf-8-sig"), Path(subs).suffix.lower())
    if not lines:
        sys.exit(f"{subs}: no subtitle lines")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    pre = shlex.split(os.environ.get("FFMPEG_IN", ""))
    rows = ["n\tstart\tend\tframe\tspeaker\ttext"]
    for n, (a, b, text) in enumerate(lines, 1):
        mid = (a + b) / 2
        png = out / f"{n:03d}_{mid:06.3f}.png"
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{mid:.3f}", *pre, "-i", movie,
                            "-frames:v", "1", str(png)], capture_output=True, text=True)
        if r.returncode or not png.exists():
            print(f"line {n} at {mid:.3f}s: no frame ({r.stderr.strip()[-200:]})", file=sys.stderr)
        rows.append(f"{n}\t{a:.3f}\t{b:.3f}\t{png.name if png.exists() else ''}\t\t{text}")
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
    try: parse("", ".vtt"); raise AssertionError("accepted .vtt")
    except ValueError: pass
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]: selftest(); sys.exit()
    if len(sys.argv) != 4: sys.exit(__doc__)
    try: main(*sys.argv[1:])
    except (ValueError, OSError) as e: sys.exit(str(e))
