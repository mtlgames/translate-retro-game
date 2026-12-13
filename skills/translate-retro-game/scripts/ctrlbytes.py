"""ctrlbytes.py: count every control byte (0x01-0x1F) that sits inside Shift-JIS text, per byte, with examples.

    python -X utf8 ctrlbytes.py FILE [FILE ...] [--examples 3]
    python -X utf8 ctrlbytes.py --selftest

Run it before writing an extraction validity rule (which bytes a string may contain): a filter that allowed pad-button
icons 0x10-0x12 but not 0x13 silently dropped every yes/no prompt. A byte counts when it touches a full-width char on
one side, text or a 00 terminator on the other, and kana is within 16 bytes. Rare bytes with odd examples are usually
data; bytes in many strings are codes the rule must allow (or the extractor must decode).
"""
import argparse, collections, sys

KANA_RANGES = ((0x829F, 0x82F1), (0x8340, 0x8396))


def wide(b, i):
    """True if a full-width SJIS char (symbol, kana or kanji) starts at i."""
    if i < 0 or i + 1 >= len(b):
        return False
    c, lo = b[i] << 8 | b[i + 1], b[i + 1]
    return 0x40 <= lo <= 0xFC and lo != 0x7F and (0x8140 <= c <= 0x84BE or 0x889F <= c <= 0x9FFC or 0xE040 <= c <= 0xEAA4)


def has_kana(b, s, e):
    for i in range(max(0, s), min(len(b) - 1, e)):
        c = b[i] << 8 | b[i + 1]
        if any(lo <= c <= hi for lo, hi in KANA_RANGES):
            return True
    return False


def show(b, s, e):
    """SJIS text around b[s:e] with non-text bytes as [XX]."""
    out, i = [], s
    while i < e:
        if wide(b, i):
            out.append(b[i:i + 2].decode("cp932", "replace")); i += 2
        elif 0x20 <= b[i] < 0x7F:
            out.append(chr(b[i])); i += 1
        else:
            out.append(f"[{b[i]:02X}]"); i += 1
    return "".join(out)


def survey(b):
    """{byte: [offsets]} for control bytes found inside SJIS text."""
    hits, i = collections.defaultdict(list), 0
    while i < len(b):
        if not 1 <= b[i] < 0x20:
            i += 1; continue
        s = i
        while i < len(b) and 1 <= b[i] < 0x20:
            i += 1
        L = 0
        while wide(b, s - 2 * (L + 1)): L += 1
        R = 0
        while wide(b, i + 2 * R): R += 1
        lt = L >= 2 and has_kana(b, s - 2 * L, s)
        rt = R >= 2 and has_kana(b, i, i + 2 * R)
        end = i < len(b) and b[i] == 0
        start = s > 0 and b[s - 1] == 0
        if i - s <= 4 and L + R >= 3 and ((lt and rt) or (lt and end) or (start and rt)):
            for k in range(s, i):
                hits[b[k]].append(k)
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--examples", type=int, default=3)
    a = ap.parse_args(argv)
    total, ex = collections.Counter(), collections.defaultdict(list)
    where = collections.defaultdict(set)
    for f in a.files:
        b = open(f, "rb").read()
        for byte, offs in survey(b).items():
            total[byte] += len(offs); where[byte].add(f)
            for o in offs[:a.examples - len(ex[byte])]:
                ex[byte].append(f"{f}@{o:X}: {show(b, max(0, o - 12), o + 12)}")
    if not total:
        print("no control bytes inside SJIS text"); return
    print("byte  count  files  examples")
    for byte in sorted(total):
        print(f"0x{byte:02X} {total[byte]:6d} {len(where[byte]):6d}  " + "\n                    ".join(ex[byte]))
    print("allow: " + " ".join(f"{b:02X}" for b in sorted(total)))


def selftest():
    t = lambda s: s.encode("cp932")
    b = (b"\0" + t("はい") + b"\x12" + t("勝ち") + b"\x13" + t("負けた") + b"\0"   # icons inside text
         + b"\0\x0a\x0d" + t("かなだ") + b"\0"                                 # codes at string start
         + bytes([0x11, 0x05, 0x40, 0x22, 0x03]) * 8)                       # image data: no SJIS neighbours
    h = survey(b)
    assert sorted(h) == [0x0A, 0x0D, 0x12, 0x13], sorted(h)
    assert show(b, 1, 6) == "はい[12]", show(b, 1, 6)
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]: selftest(); sys.exit()
    main()
