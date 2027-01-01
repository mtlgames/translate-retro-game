"""fmv_asr.py: transcribe each FMV or song twice, voice detection (VAD) on and off, and list where the two runs differ
and where a second voice detector (FireRedVAD) disagrees with them (translation.md §Voiced FMV).

    python -X utf8 fmv_asr.py OUTDIR MOVIE_OR_AUDIO.. [--device cuda]
    python -X utf8 fmv_asr.py --check OUTDIR      exit 1 while a listed line has no decision
    python -X utf8 fmv_asr.py --selftest

Needs ffmpeg and (no NVIDIA card needed: FireRedVAD always runs on the CPU)
    pip install faster-whisper fireredvad==0.0.2 torch --extra-index-url https://download.pytorch.org/whl/cpu
The large-v3 model (2.9 GB) and FireRedVAD's (2.4 MB) download on first use. --device cuda also needs NVIDIA's cuBLAS
and cuDNN 9 on PATH.
Writes per movie NAME.vad.tsv and NAME.novad.tsv (start, end, ja: subframes.py reads them) and NAME.diff.tsv:
start, end, run, ja, other (what the other run has at that time, empty: nothing), voice ("none": no voice heard under
this line; "no line": voice heard, neither run has a line), decision (fill in every row).
It only lists: no line is ever removed from a transcript, and FireRedVAD is sometimes wrong too.
Files that exist are kept, so a stopped batch continues and decisions survive: delete a movie's files to redo it. A
NAME.diff.tsv from before the voice check gets it added, with its rows and decisions kept.
"""
import difflib
import hashlib
from pathlib import Path
import subprocess
import sys
import unicodedata

import nostdin
import subframes

RUNS = ("vad", "novad")
HEAD = "start\tend\trun\tja\tother\tvoice\tdecision"
INSTALL = "pip install faster-whisper fireredvad==0.0.2 torch --extra-index-url https://download.pytorch.org/whl/cpu"
VAD_REPO, VAD_REV = "FireRedTeam/FireRedVAD", "7990aaccc6b7aec1e527743bd30201f2c4a03b8c"
VAD_SHA256 = "63f4fb1b00a6b8607c118dd48efc18d5e40d67d99b7bf9aa7a8d61540cf23d71"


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


def at(lines, a, b):
    return " / ".join(t for c, d, t in lines if c < b and d > a)


def diff(vad, novad):
    """[(start, end, run, text, other run's text at that time)] for every line of either run the other lacks."""
    out = []
    for run, mine, theirs in (("vad", vad, novad), ("novad", novad, vad)):
        for a, b, text in mine:
            other = at(theirs, a, b)
            if differs(text, other):
                out.append((a, b, run, text, other))
    return sorted(out)


def listing(vad, novad, probs):
    """{(start, end, run, text): [other, voice]}: diff()'s lines, lines with under 0.2 s of voice, and voice of 0.3 s or
    more (pauses up to 0.3 s joined) that no line of either run touches. probs: voice probability per 10 ms."""
    rows = {(a, b, run, t): [o, ""] for a, b, run, t, o in diff(vad, novad)}
    for run, mine, theirs in (("vad", vad, novad), ("novad", novad, vad)):
        for a, b, t in mine:
            if norm(t) and sum(p >= 0.5 for p in probs[int(a * 100):int(b * 100) + 1]) < 20:
                rows.setdefault((a, b, run, t), [at(theirs, a, b), ""])[1] = "none"
    spans = []
    for i, p in enumerate(probs):
        if p >= 0.5:
            if spans and i - spans[-1][1] <= 30:
                spans[-1][1] = i + 1
            else:
                spans.append([i, i + 1])
    for a, b in ((a / 100, b / 100) for a, b in spans if b - a >= 30):
        if not any(c < b and d > a for c, d, _ in vad + novad):
            rows[a, b, "", ""] = ["", "no line"]
    return rows


def detector():
    """FireRedVAD: 16 kHz samples -> voice probability per 10 ms."""
    try:
        from fireredvad import FireRedVad
        from huggingface_hub import hf_hub_download
    except ImportError as e:
        raise ValueError(f"the voice check is not installed ({e}). Run: {INSTALL}")
    model = [Path(hf_hub_download(VAD_REPO, f"VAD/{f}", revision=VAD_REV)) for f in ("cmvn.ark", "model.pth.tar")][1]
    if hashlib.sha256(model.read_bytes()).hexdigest() != VAD_SHA256:  # a pickle: loading it can run code
        raise ValueError(f"{model}: not the pinned FireRedVAD model, delete it and run again")
    vad = FireRedVad.from_pretrained(str(model.parent))
    return lambda audio: vad.detect((audio.clip(-1, 1) * 32767).astype("int16"), do_postprocess=False)[1].tolist()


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
    out, model, voice = Path(out), None, None
    out.mkdir(parents=True, exist_ok=True)
    for movie, stem in zip(movies, stems):
        tsv, audio = {run: out / f"{stem}.{run}.tsv" for run in RUNS}, None
        d = out / f"{stem}.diff.tsv"
        old = d.read_text(encoding="utf-8-sig").splitlines() if d.exists() else []
        done = old[:1] == [HEAD]
        if not done and voice is None:
            voice = detector()  # before the hours of Whisper: a missing package must stop the run here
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
        if done:
            print(f"{d}: kept")
            continue
        rows = {(f"{a:.2f}", f"{b:.2f}", run, t): v + [""] for (a, b, run, t), v in listing(
            *(read(tsv[run]) for run in RUNS), voice(samples(movie) if audio is None else audio)).items()}
        for r in (row.split("\t") + [""] * 6 for row in old[1:] if row.strip()):
            rows.setdefault(tuple(r[:4]), [r[4], "", ""])[2] = r[5]
        d.write_text("\n".join([HEAD] + ["\t".join(k + tuple(v)) for k, v in sorted(
            rows.items(), key=lambda kv: float(kv[0][0]))]) + "\n", encoding="utf-8")
        print(f"{d}: {sum(not v[2].strip() for v in rows.values())} lines to decide")


def check(out):
    """[file:line text] of the rows without a decision, and of transcribed movies without a diff or a voice check."""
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
        head, *rows = p.read_text(encoding="utf-8-sig").splitlines() or [""]
        if head != HEAD:
            bad.append(f"{p}: no voice check yet, run fmv_asr.py again")
        for n, row in enumerate(rows, 2):
            r = row.split("\t") + [""] * 7
            if row.strip() and not r[6 if head == HEAD else 5].strip():
                bad.append(f"{p}:{n} {' '.join(filter(None, r[:4] + r[5:6]))}")
    return bad


def selftest():
    import tempfile
    from unittest import mock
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
    # voice at 8.5-9.3 s and 20-21 s, a 0.1 s click at 30 s; both runs invent a line over music at 40 s
    probs = [float(850 <= i < 930 or 2000 <= i < 2100 or 3000 <= i < 3010) for i in range(5000)]
    both = [(8.56, 9.28, "夢"), (40.0, 42.0, "ご視聴ありがとうございました")]
    assert listing(both, both, probs) == {(20.0, 21.0, "", ""): ["", "no line"],
                                          (*both[1][:2], "vad", both[1][2]): [both[1][2], "none"],
                                          (*both[1][:2], "novad", both[1][2]): [both[1][2], "none"]}
    assert listing([], [(8.4, 9.4, "夢")], probs[:1000]) == {(8.4, 9.4, "novad", "夢"): ["", ""]}
    assert INSTALL in __doc__
    with tempfile.TemporaryDirectory() as d, mock.patch.dict(sys.modules, fireredvad=None):
        try:
            main(d, ["M.str"], "cpu")
            raise AssertionError("no FireRedVAD and no error")
        except ValueError as e:
            assert INSTALL in str(e) and not list(Path(d).iterdir())
    with tempfile.TemporaryDirectory() as d, mock.patch.dict(
            globals(), samples=lambda movie: movie, detector=lambda: lambda movie: probs if movie == "M.str" else []):
        for run, text in (("vad", "10.00\t10.56\tまた…\n"), ("novad", "8.56\t9.28\t夢\n9.82\t11.38\tまた\n")):
            Path(d, f"M.{run}.tsv").write_text("start\tend\tja\n" + text, encoding="utf-8")
        Path(d, "S.vad.tsv").write_text("start\tend\tja\n", encoding="utf-8")  # a movie nobody speaks in
        Path(d, "S.novad.tsv").write_text("start\tend\tja\n", encoding="utf-8")
        assert len(check(d)) == 2, check(d)  # transcribed, not compared yet
        main(d, ["M.str", "S.str"], "cpu")
        p = Path(d, "M.diff.tsv")
        rows = ["8.56\t9.28\tnovad\t夢\t\t\t", "9.82\t11.38\tnovad\tまた\tまた…\tnone\t",
                "10.00\t10.56\tvad\tまた…\tまた\tnone\t", "20.00\t21.00\t\t\t\tno line\t"]
        assert p.read_text(encoding="utf-8").splitlines() == [HEAD] + rows and len(check(d)) == 4, check(d)
        # a list from before the voice check fails, then gets it; its decisions and hand-added rows stay
        p.write_text("start\tend\trun\tja\tother\tdecision\n8.56\t9.28\tnovad\t夢\t\tkeep\n50.00\t51.00\tear\tあ\t\tkeep\n",
                     encoding="utf-8")
        assert len(check(d)) == 1 and "voice check" in check(d)[0]
        main(d, ["M.str"], "cpu")
        rows = [rows[0] + "keep"] + rows[1:] + ["50.00\t51.00\tear\tあ\t\t\tkeep"]
        assert p.read_text(encoding="utf-8").splitlines() == [HEAD] + rows and len(check(d)) == 3
        p.write_text("\n".join([HEAD] + [r if r.endswith("keep") else r + "drop" for r in rows]), encoding="utf-8")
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
