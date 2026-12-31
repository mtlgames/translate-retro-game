"""fmv_asr.py: transcribe each FMV twice, voice detection (VAD) on and off, and list where the two runs differ
(translation.md §Voiced FMV).

    python -X utf8 fmv_asr.py OUTDIR MOVIE_OR_AUDIO.. [--device cuda]
    python -X utf8 fmv_asr.py --check OUTDIR      exit 1 while a listed line has no decision
    python -X utf8 fmv_asr.py --selftest

Needs ffmpeg and `pip install faster-whisper`; the large-v3 model (2.9 GB) downloads on first use. --device cuda also
needs NVIDIA's cuBLAS and cuDNN 9 on PATH.
Writes per movie NAME.vad.tsv and NAME.novad.tsv (start, end, ja: subframes.py reads them) and NAME.diff.tsv:
start, end, run, ja, other (what the other run has at that time, empty: nothing), decision (fill in every row).
Files that exist are kept, so a stopped batch continues and decisions survive: delete a movie's files to redo it.
"""
import difflib
from pathlib import Path
import subprocess
import sys
import unicodedata

import nostdin
import subframes

RUNS = ("vad", "novad")
HEAD = "start\tend\trun\tja\tother\tdecision"


def norm(s):
    """Letters and digits only, katakana as hiragana: punctuation and マユ/まゆ are not differences."""
    s = "".join(c for c in unicodedata.normalize("NFKC", s).casefold() if c.isalnum())
    return "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in s)


def differs(text, other):
    """Under 60 % of the line is in the other run's text, or a kanji or 2+ characters in a row are simply absent from it."""
    a, b = norm(text), norm(other)
    if not a:
        return False
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    same = sum(i2 - i1 for op, i1, i2, _, _ in ops if op == "equal" and i2 - i1 >= min(2, len(a)))
    return same < 0.6 * len(a) or any(
        op == "delete" and (i2 - i1 >= 2 or "一" <= a[i1] <= "鿿") for op, i1, i2, _, _ in ops)


def diff(vad, novad):
    """[(start, end, run, text, other run's text at that time)] for every line of either run the other lacks."""
    out = []
    for run, mine, theirs in (("vad", vad, novad), ("novad", novad, vad)):
        for a, b, text in mine:
            other = " / ".join(t for c, d, t in theirs if c < b and d > a)
            if differs(text, other):
                out.append((a, b, run, text, other))
    return sorted(out)


def samples(path):
    """16 kHz mono float32, decoded by ffmpeg: faster-whisper cannot open files itself with a new PyAV."""
    import numpy as np
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                       capture_output=True)
    if r.returncode or not r.stdout:
        raise ValueError(f"{path}: ffmpeg found no audio ({r.stderr.decode(errors='replace').strip()[-200:]})")
    return np.frombuffer(r.stdout, np.float32)


def read(path):
    return subframes.parse(path.read_text(encoding="utf-8"), ".tsv")


def main(out, movies, device):
    stems = [Path(m).stem for m in movies]
    if len(set(stems)) < len(stems):
        raise ValueError("two movies share a file name: give each its own OUTDIR")
    out, model = Path(out), None
    out.mkdir(parents=True, exist_ok=True)
    for movie, stem in zip(movies, stems):
        tsv, audio = {run: out / f"{stem}.{run}.tsv" for run in RUNS}, None
        for run in RUNS:
            if tsv[run].exists():
                continue
            if audio is None:
                audio = samples(movie)
            if model is None:
                from faster_whisper import WhisperModel
                model = WhisperModel("large-v3", device=device, compute_type="float16" if device == "cuda" else "int8")
            segs, _ = model.transcribe(audio, language="ja", vad_filter=run == "vad", word_timestamps=True,
                                       condition_on_previous_text=False)
            rows = [f"{s.start:.2f}\t{s.end:.2f}\t{' '.join(s.text.split())}\n" for s in segs]
            tsv[run].write_text("start\tend\tja\n" + "".join(rows), encoding="utf-8")
        d = out / f"{stem}.diff.tsv"
        if d.exists():
            print(f"{d}: kept")
            continue
        rows = diff(*(read(tsv[run]) for run in RUNS))
        d.write_text("\n".join([HEAD] + [f"{a:.2f}\t{b:.2f}\t{run}\t{t}\t{o}\t" for a, b, run, t, o in rows]) + "\n",
                     encoding="utf-8")
        print(f"{d}: {len(rows)} lines to decide")


def check(out):
    """[file:line text] of the rows without a decision, and of transcribed movies without a diff."""
    out = Path(out)
    stems = {p.name[:-len(f".{run}.tsv")] for run in RUNS for p in out.glob(f"*.{run}.tsv")}
    diffs = [out / f"{s}.diff.tsv" for s in sorted(stems | {p.name[:-9] for p in out.glob("*.diff.tsv")})]
    if not diffs:
        raise ValueError(f"{out}: no transcripts")
    bad = []
    for p in diffs:
        if not p.exists():
            bad.append(f"{p}: missing, run fmv_asr.py again")
            continue
        for n, row in enumerate(p.read_text(encoding="utf-8-sig").splitlines()[1:], 2):
            r = row.split("\t")
            if row.strip() and (len(r) < 6 or not r[5].strip()):
                bad.append(f"{p}:{n} {' '.join(r[:4])}")
    return bad


def selftest():
    import tempfile
    # guardian v1.2 M0115: 夢 only with VAD off; M2215: 25 s collapsed into one wrong line with VAD off
    assert diff([(10.0, 10.56, "また…")], [(8.56, 9.28, "夢・・・"), (9.82, 11.38, "また・・・")]) == [
        (8.56, 9.28, "novad", "夢・・・", "")]
    assert diff([(10.0, 10.56, "また…")], [(9.52, 11.24, "夢、また、あの…")]) == [
        (9.52, 11.24, "novad", "夢、また、あの…", "また…")]
    lost = [(5.36, 7.7, "これが東京"), (8.2, 10.36, "ここが日本の首都だったなんて"), (11.14, 11.94, "18年前")]
    assert [r[3] for r in diff(lost, [(5.36, 29.98, "東京大地震")]) if r[2] == "vad"] == [t for _, _, t in lost]
    # same speech cut, spelled or punctuated differently is not listed; a phrase missing from a long line is
    assert not diff([(1, 2, "私ね"), (2.4, 4, "ここで生まれたんだって")], [(1, 4, "私ね、ここで生まれたんだって!")])
    assert not differs("マユちゃん!", "まゆちゃん") and not differs("…", "")
    assert differs("緊急事態です。生徒は今すぐ避難してください、また", "緊急事態です!生徒は今すぐ避難してください")
    assert differs("夢、また緊急事態です", "また緊急事態です") and not differs("ここで生まれたんだよ", "ここで生まれたんだ")
    assert differs("夢", "") and differs("そっちこそ", "おあいにくだね")
    with tempfile.TemporaryDirectory() as d:
        for run, text in (("vad", "10.00\t10.56\tまた…\n"), ("novad", "8.56\t9.28\t夢\n9.82\t11.38\tまた\n")):
            Path(d, f"M.{run}.tsv").write_text("start\tend\tja\n" + text, encoding="utf-8")
        Path(d, "S.vad.tsv").write_text("start\tend\tja\n", encoding="utf-8")  # a movie nobody speaks in
        Path(d, "S.novad.tsv").write_text("start\tend\tja\n", encoding="utf-8")
        assert len(check(d)) == 2, check(d)  # transcribed, not compared yet
        main(d, ["M.str", "S.str"], "cpu")
        p = Path(d, "M.diff.tsv")
        assert p.read_text(encoding="utf-8") == HEAD + "\n8.56\t9.28\tnovad\t夢\t\t\n" and len(check(d)) == 1
        p.write_text(HEAD + "\n8.56\t9.28\tnovad\t夢\t\tkeep\n", encoding="utf-8")
        main(d, ["M.str"], "cpu")
        assert not check(d), "a second run lost the decision"
    print("selftest ok")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--selftest"]: selftest(); sys.exit()
    dev = "cpu"
    if "--device" in args[:-1]:
        i = args.index("--device")
        dev = args[i + 1]
        del args[i:i + 2]
    try:
        if len(args) == 2 and args[0] == "--check":
            bad = check(args[1])
            print("\n".join(bad + [f"{len(bad)} without a decision"]))
            sys.exit(bool(bad))
        if len(args) < 2 or any(a.startswith("--") for a in args): sys.exit(__doc__)
        main(args[0], args[1:], dev)
    except (ValueError, OSError, subprocess.SubprocessError) as e: sys.exit(str(e))
