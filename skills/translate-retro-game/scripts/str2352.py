"""str2352.py: turn a dumpsxiso STR (2336-byte Mode 2 sectors) into 2352-byte raw sectors for ffmpeg's psxstr demuxer.

    python -X utf8 str2352.py IN.STR OUT.STR
    ffmpeg -f psxstr -i OUT.STR -vf fps=0.5 frames/%04d.png
    python -X utf8 str2352.py --selftest

Prepends sync + a dummy MSF/mode-2 header to each sector; ffmpeg ignores EDC/ECC. jPSXdec reads the 2336-byte file as
it is; keep that one for re-inserting.
"""
import sys

SYNC = b"\x00" + b"\xff" * 10 + b"\x00"
HEAD = b"\x00\x02\x00\x02"  # dummy MSF + mode 2


def convert(d):
    if len(d) % 2352 == 0 and all(d[i:i + 12] == SYNC for i in range(0, len(d), 2352)):
        raise ValueError("already 2352-byte raw sectors")
    if len(d) % 2336:
        raise ValueError(f"size {len(d)} is not a multiple of 2336: not a dumpsxiso Mode 2 STR")
    return b"".join(SYNC + HEAD + d[i:i + 2336] for i in range(0, len(d), 2336))


def selftest():
    d = bytes(range(256)) * 73  # 18688 = 8 sectors of 2336
    out = convert(d)
    assert len(out) == 8 * 2352 and out[:12] == SYNC and out[16:2352] == d[:2336] and out[2352 + 16:2 * 2352] == d[2336:4672]
    for bad in (d[:-1], out):
        try: convert(bad); raise AssertionError("accepted bad input")
        except ValueError: pass
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]: selftest(); sys.exit()
    if len(sys.argv) != 3: sys.exit(__doc__)
    try: out = convert(open(sys.argv[1], "rb").read())
    except ValueError as e: sys.exit(f"{sys.argv[1]}: {e}")
    open(sys.argv[2], "wb").write(out)
    print(f"{sys.argv[2]}: {len(out) // 2352} sectors")
