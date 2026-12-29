"""Does a re-encoded or rebuilt movie still sound like the original, over its whole length? Nothing is played aloud.

    python -X utf8 moviesound.py ORIGINAL PATCHED [--ffmpeg PATH] [--stream N] [-v]

Decodes both sound tracks with ffmpeg and compares every half second: the original's window is looked for within half a
second in the patched one. A window fails when the waveforms match below 0.6 (static and wrong sound score about 0, a
lossy re-encode 0.9 and up, 0.68 at worst in a quiet spot), when the level is over 6 dB off, or when silence isn't silent
any more. The length may differ by 0.1 s and the sound may drift by 0.1 s.
Inputs: what that ffmpeg reads with its sound. PS1 .STR: raw 2352-byte sectors (str2352.py). DS .mods: the ffmpeg of
mobipeg (github.com/quatric/mobipeg); the stock one has the pictures only. PSP .pmf: ffmpeg misses its ATRAC3+, compare
the packets instead (platform-psp.md). Also .npy (samples or samples x channels at 44100 Hz): sound caught in an emulator.
Exit 0: same sound. 1: the seconds that differ, or the patched one has no sound. 2: the ORIGINAL doesn't decode cleanly,
so this proves nothing: a decoder that loses its place drops the same sound from both files.
"""
import argparse
import subprocess
import sys

import numpy as np

RATE = 44100
MATCH, LEVEL_DB, QUIET, SLACK = 0.6, 6, 30, 0.1  # QUIET: RMS of 16-bit samples


def decode(path, ffmpeg="ffmpeg", stream=0):
    """(mono float samples at RATE, ffmpeg's errors). Sound the decoder drops stays as silence, so the rest keeps its time."""
    if str(path).endswith(".npy"):
        a = np.load(path).astype(np.float64)
        return (a.mean(axis=1) if a.ndim > 1 else a), ""
    r = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-map", f"0:a:{stream}", "-af", "aresample=async=1:first_pts=0",
                        "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], capture_output=True, stdin=subprocess.DEVNULL)
    return (np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], np.int16).astype(np.float64),
            r.stderr.decode("utf-8", "replace").strip())


def compare(a, b, rate=RATE):
    """(problems, rows): problems as text, rows of (second, level a, level b, match, shift in seconds)."""
    win = reach = rate // 2
    size = 1 << int(np.ceil(np.log2(4 * win)))
    pad = np.concatenate([np.zeros(reach), b, np.zeros(max(len(a) - len(b), 0) + win + reach)])
    rows, bad = [], []
    for at in range(0, max(len(a) - win // 2, 1), win):
        p = a[at:at + win]
        q = pad[at:at + len(p) + 2 * reach]
        level, now = np.sqrt((p ** 2).mean()), np.sqrt((q[reach:reach + len(p)] ** 2).mean())
        match, off = 1.0, 0
        if level < QUIET:
            ok = now < 2 * QUIET
        else:
            cross = np.fft.irfft(np.fft.rfft(q, size) * np.conj(np.fft.rfft(p, size)), size)[:2 * reach + 1]
            power = np.concatenate([[0], np.cumsum(q ** 2)])
            power = power[len(p):len(p) + 2 * reach + 1] - power[:2 * reach + 1]
            score = cross / np.sqrt((p ** 2).sum() * power + 1)
            off = int(score.argmax())
            match, now, off = float(score[off]), np.sqrt(power[off] / len(p)), off - reach
            ok = match >= MATCH and abs(20 * np.log10((now + 1e-9) / level)) <= LEVEL_DB
        rows.append((at / rate, level, now, match, off / rate))
        if not ok:
            bad.append(at / rate)
    problems, spans = [], []
    for s in bad:
        if spans and s - spans[-1][1] <= 0.5:
            spans[-1][1] = s
        else:
            spans.append([s, s])
    if bad:
        problems.append(f"{len(bad) / 2:g} of {len(rows) / 2:g} s differ: " + ", ".join(f"{s:g}-{e + 0.5:g}" for s, e in spans[:20])
                        + (" ..." if len(spans) > 20 else ""))
    if abs(len(a) - len(b)) > SLACK * rate:
        problems.append(f"length {len(a) / rate:.2f} s, now {len(b) / rate:.2f} s")
    shifts = [r[4] for r in rows if r[1] >= QUIET and r[3] >= MATCH]
    if shifts and np.percentile(np.abs(shifts), 90) > SLACK:
        problems.append(f"out of step by up to {max(shifts, key=abs):+.2f} s")
    return problems, rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("original")
    ap.add_argument("patched")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--stream", type=int, default=0, help="which sound track (default 0)")
    ap.add_argument("-v", action="store_true", help="every half second: levels, match, shift")
    a = ap.parse_args(argv)
    (x, wrong), (y, wrong_now) = (decode(p, a.ffmpeg, a.stream) for p in (a.original, a.patched))
    if len(x) < RATE // 10:
        print(f"{a.original}: no sound that {a.ffmpeg} can decode. {wrong[:300]}")
        return 2
    problems, rows = compare(x, y)
    if a.v:
        for r in rows:
            print("%7.1f s  level %6.0f %6.0f  match %.3f  shift %+.3f" % r)
    if wrong_now:
        problems.append(f"it doesn't decode cleanly: {wrong_now[:300]}")
    worst = min((r[3] for r in rows if r[1] >= QUIET), default=1)
    print(f"{a.patched}: {'; '.join(problems) if problems else 'same sound'} ({len(x) / RATE:.1f} s, worst match {worst:.2f})")
    if wrong:
        print(f"{a.original}: proves nothing, the original doesn't decode cleanly either: compare its sound packets. {wrong[:300]}")
        return 2
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
