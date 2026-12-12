"""Pick dictionary entries for a text engine's <dict><n> code, and encode/expand with them.

  python -X utf8 dictpick.py pick TEXT... [--col en] [--max 256] [--code-bytes 2] [--out docs/dict.tsv]
  python -X utf8 dictpick.py check TEXT... --dict docs/dict.tsv [--col en]

TEXT: .tsv/.csv with a header (use --col) or plain text, one string per line.
pick: greedy; each round takes the word or 2-3 word phrase that saves the most bytes
      ((len - code_bytes) * uses - (len + 1) for the entry and its <end>), then removes it.
check: encodes every string, expands it back, fails on any mismatch; prints bytes saved.
Library use from the project encoder / width lint: load(), encode(), expand().
"""
import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

TOKEN = "\x00{}\x01"  # internal marker; the project encoder turns it into its own <dict><n> bytes
TOKEN_RE = re.compile("\x00(\\d+)\x01")
WORD = re.compile(r"[^\W\d_][\w'’-]*[^\W_]|[^\W\d_]{2,}")


def read_texts(paths, col=None):
    out = []
    for p in map(Path, paths):
        if p.suffix in (".tsv", ".csv"):
            with p.open(encoding="utf-8", newline="") as f:
                rows = csv.DictReader(f, delimiter="\t" if p.suffix == ".tsv" else ",")
                if col not in (rows.fieldnames or []):
                    sys.exit(f"{p}: no column {col!r} (have {rows.fieldnames})")
                out += [r[col] for r in rows if r[col]]
        else:
            out += [l for l in p.read_text(encoding="utf-8").splitlines() if l]
    return out


def candidates(texts):
    c = Counter()
    for t in texts:
        for seg in TOKEN_RE.split(t)[::2]:  # never span an already-picked entry
            words = [m for m in WORD.finditer(seg)]
            for n in (1, 2, 3):
                for i in range(len(words) - n + 1):
                    c[seg[words[i].start():words[i + n - 1].end()]] += 1
    return c


def pick(texts, max_entries=256, code_bytes=2, min_len=4):
    # shortcut: 1 char = 1 byte; pass texts through the project's tbl encoding first if glyphs are multi-byte
    entries, texts = [], list(texts)
    while len(entries) < max_entries:
        best, gain = None, 0
        for cand, uses in candidates(texts).items():
            if len(cand) < min_len:
                continue
            g = (len(cand) - code_bytes) * uses - (len(cand) + 1)
            if g > gain:
                best, gain = cand, g
        if not best:
            break
        entries.append((best, gain))
        texts = [encode(t, [best], start=len(entries) - 1) for t in texts]
    return entries


def encode(text, entries, start=0):
    for i, e in enumerate(entries, start):
        text = re.sub(r"(?<!\w)" + re.escape(e) + r"(?!\w)", TOKEN.format(i), text)
    return text


def expand(text, entries):
    return TOKEN_RE.sub(lambda m: entries[int(m.group(1))], text)


def load(path):
    with open(path, encoding="utf-8", newline="") as f:
        return [r["entry"] for r in csv.DictReader(f, delimiter="\t")]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["pick", "check"])
    ap.add_argument("texts", nargs="+")
    ap.add_argument("--col", default="en")
    ap.add_argument("--max", type=int, default=256)
    ap.add_argument("--code-bytes", type=int, default=2, help="bytes one <dict><n> code takes in the script")
    ap.add_argument("--min-len", type=int, default=4)
    ap.add_argument("--out")
    ap.add_argument("--dict")
    a = ap.parse_args(argv)
    texts = read_texts(a.texts, a.col)
    before = sum(map(len, texts))
    if a.cmd == "pick":
        entries = pick(texts, a.max, a.code_bytes, a.min_len)
        lines = ["id\tentry\tsaved"] + [f"{i:02X}\t{e}\t{g}" for i, (e, g) in enumerate(entries)]
        Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8") if a.out else print(*lines, sep="\n")
        print(f"{len(entries)} entries, ~{sum(g for _, g in entries)} of {before} bytes saved", file=sys.stderr)
        return 0
    if not a.dict:
        ap.error("check needs --dict")
    entries = load(a.dict)
    bad = [t for t in texts if expand(encode(t, entries), entries) != t]
    for t in bad[:10]:
        print("ROUNDTRIP FAIL:", t)
    enc = [encode(t, entries) for t in texts]
    after = sum(len(TOKEN_RE.sub("x" * a.code_bytes, t)) for t in enc) + sum(len(e) + 1 for e in entries)
    print(f"{before} -> {after} bytes ({before - after} saved, dictionary included)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
