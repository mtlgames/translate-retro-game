"""Find Japanese text still sitting in a built ROM/file: the "is anything left untranslated?" scan.

TEXT THE EXTRACTOR MISSED (run on the ORIGINAL, one unpacked file at a time; EXTRACTED.txt holds one "lo-hi" hex line
per extracted string; needs no build and no emulator; details at --outside below):
    python -X utf8 jp_left.py ORIG --outside EXTRACTED.txt (--sjis | --tbl jp.tbl) --limit 0

Other modes:
    python jp_left.py BUILT [--orig ORIG] (--sjis | --tbl jp.tbl [--rows] [--le16]) [--min 4] [--range 80000-BFFFF ... | --ranges FILE]
                      [--limit 200] [--gba-ptrs | --slots FILE] [--known FILE]
    python jp_left.py --log OUT/log.txt (--sjis | --tbl jp.tbl [--le16]) [--min 1]
    python jp_left.py --log OUT --outside EXTRACTED (--sjis | --tbl jp.tbl) [--mask 1FFFFFF]

--outside FILE  text the extractor missed, from the ORIGINAL ROM (or unpacked file). FILE: the bytes of every extracted
             string, "lo-hi" hex per line, written by the extractor. Dots-only lines and one kana with dots count as
             text here. With ORIG: runs in the gaps between those ranges and up to --near bytes (hex) beside them, where
             sibling tables sit; a run under 4 kana/kanji must end at a control byte, a \\n escape or the table's {code}. --min is 2
             here: a lone kana is noise in the ROM, only the log shows it. With --log: each drawn string that starts
             outside them, whatever it holds (ranges in the log's address space; --mask is ANDed to both sides:
             1FFFFFF turns GBA addresses into file offsets, 7FFFFF folds SNES bank mirrors). --known works for both.
             A RAM address is a copy: log the address it was copied or unpacked from instead.
             With --tbl the list ends with runs that share no character pair with the extracted text: mostly data.
             Those of 4+ characters are only counted once the extracted text has 5,000 pairs to compare with; --all
             lists them. Hold-out on one game: 5 of 18,400 real strings had no known pair at 6,100 pairs, 49 of
             22,400 (names) at 4,400.
--log LOG    runtime scan: the "TEXT <addr> f<frame> <hex bytes>" lines lua/probes/drawlog.lua writes (a log.txt or a
             directory of runs). Prints each distinct drawn string holding Japanese with the frame it first showed.
             Exit 2 when no log holds a TEXT line (the hook never fired: not a clean pass).

--sjis       Shift-JIS games (most GBA/NDS/PS1): runs of kana/kanji double-byte codes. Also reports text stored one
             character per script record ("spaced, every 14B"): 6+ little-endian codes at one even gap of 4-32 bytes,
             half or more of them kana. Only in files up to 4 MB: scan the program files (EXE, overlays, arm9.bin) one
             by one, not only the ROM or disc image. No pointer names such text, so --slots and --gba-ptrs do not
             filter it; --known takes any character's offset. Not seen: big-endian codes, odd offsets, wider or uneven
             gaps, --tbl encodings.
--tbl FILE   custom encodings (most SNES): Thingy table "XX=char" / "XXYY=char"; entries whose char is kana/kanji
             count as Japanese. Longest match wins, so multi-byte entries work. Control codes as in tbl.py
             ("F9={pause:1}") skip their argument bytes, so an argument is never read as kana.
--rows       (with --tbl) row-format table: "0A0=りるれろ..." maps consecutive codes 0A0, 0A1, ... to its chars.
--le16       (with --tbl) codes are 16-bit little-endian in the data ("0A0=り" matches bytes A0 00). Both word
             phases are scanned: scripts with odd-sized opcode arguments put text at odd offsets.
--orig ORIG  report only runs whose bytes are unchanged from the original (= text you never touched). Without it,
             every Japanese-looking run is reported, including ones you meant to keep (credits in kanji).
--range      limit to hex offset ranges (text banks); graphics and code produce false runs, so narrow it once
             you know where text lives. --ranges FILE reads one "lo-hi" per line (per-row slots from the build);
             adjacent and overlapping ranges merge.
--kanji-runs also report kana-free runs. Without it a run needs ~1/4 kana, so names (castles, skills, places, items)
             are skipped: run once with it and --min 2 (on every decompressed file too) before calling a scan clean.
             Noisier: some hits are data that decodes to rare kanji.
--halfwidth  (with --sjis) also count half-width katakana bytes A6-DF (ｸﾚｽ): debug menus, names, system text.
             Noisier, because single bytes in that range are common in data.
--gba-ptrs   keep only runs that some aligned 0x08xxxxxx pointer in the ROM points into. Relocating text leaves
             the old Japanese behind, unreferenced: on one game this cut ~1,950 runs to the few the game can still
             show, including broken pointers that land mid-line. Each run prints the first pointer slot that
             reaches it ("<- 0x0123A8 +2" = two more). Old pointer arrays your build no longer uses still count,
             so after relocation pass --slots (exact) or list the confirmed-dead runs in --known.
--slots FILE pointers the game really uses (each reaches up to its string's NUL, or the --tbl's {end} code, so runs
             after leading control codes count), one per line: "SLOT" (hex file offset of a 4-byte GBA pointer) or
             "SLOT TARGET" (target file offset given, for any platform's pointer format). Keeps only runs these
             reach; replaces the --gba-ptrs word scan. Dump it from your extractor's pointer list: string pointers
             only. A pointer into code reads on to the next {end} byte, which with a table mapping 00 to a kana is
             noise (Yggdra: 285 runs); with NUL as the end such a gate used to pass because every reach stopped at
             the first 00, real text included.
--known FILE runs to stop reporting, one hex offset per line (anything after it is a note): Japanese you keep on
             purpose, kana order tables, dead arrays you checked. A run is dropped if a listed offset falls in it (or 2 bytes before).
--dbcs       (with --sjis --slots) the engine reads every byte >= 0x80 as the lead of a 2-byte code: walk each
             pointed-to string from its start in those steps instead of scanning byte by byte, so English packed
             into private 2-byte codes (build-time VWF cells) is not misread as kanji out of step.
Exit 1 when anything is found, 0 when clean, so it can gate a release.
"""
import argparse, array, bisect, os, re, struct, sys

JP = re.compile(r"[぀-ヿ㐀-鿿ｦ-ﾟ]")
KANA = re.compile(r"[぀-ヿｦ-ﾟ]")
HALF = re.compile(r"[ｦ-ﾟ]")
KANJI = re.compile(r"[㐀-鿿]")
MARKS = re.compile(r"[\W_・･ーｰ]+")  # punctuation, dots, notes, hearts, spaces: no letter, kana or kanji
CTRL_ARGS = re.compile(r"\{\w+:(\d+)\}$")  # tbl.py control code with argument bytes


def text_like(s):
    """Heuristic: does a decoded run read like text rather than data that happens to decode?
    Prose is >= ~1/4 kana (data decodes to rare kanji), is not one or two chars repeated, and is not a run of
    consecutive code points (font maps, kana order tables)."""
    if "�" in s or len(set(s)) * 2 < len(s):
        return False
    steps = sum(0 < abs(ord(b) - ord(a)) <= 2 for a, b in zip(s, s[1:]))
    if steps * 2 > len(s):
        return False
    if HALF.search(s) and KANJI.search(s):  # real half-width text never mixes in kanji; data bytes do
        return False
    return len(KANA.findall(s)) * 4 >= len(JP.findall(s))


def sjis_char(b, i):
    """Length of the Japanese SJIS char at i (2), or 0."""
    if i + 1 >= len(b):
        return 0
    c = b[i] << 8 | b[i + 1]
    kana = 0x829F <= c <= 0x82F1 or 0x8340 <= c <= 0x8396
    kanji = (0x889F <= c <= 0x9FFC or 0xE040 <= c <= 0xEAA4) and 0x40 <= b[i + 1] <= 0xFC and b[i + 1] != 0x7F
    return 2 if kana or kanji else 0


def sjis_char_hw(b, i):
    return sjis_char(b, i) or (1 if i < len(b) and 0xA6 <= b[i] <= 0xDF else 0)


def gba_ptrs(b):
    """(target, slot) for every aligned little-endian 0x08xxxxxx word in the ROM, sorted by target."""
    hi = 0x08000000 + len(b)
    return sorted((w - 0x08000000, i * 4) for i, (w,) in enumerate(struct.iter_unpack("<I", b[:len(b) & ~3]))
                  if 0x08000000 <= w < hi)


def hex_lines(path):
    """First hex token(s) of each non-comment line."""
    for line in open(path, encoding="utf-8-sig"):
        tok = line.split("#")[0].replace(",", " ").split()
        if tok:
            yield [int(t, 16) for t in tok[:2] if all(c in "0123456789abcdefABCDEFxX" for c in t)]


def merge_ranges(spans):
    """"lo-hi" hex strings -> sorted inclusive (lo, hi); overlapping and adjacent ones merge, so a run crossing two
    rows' slots stays whole."""
    out = []
    for lo, hi in sorted(tuple(int(x, 16) for x in s.split("-")) for s in spans):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def load_slots(path, b):
    return sorted((t[1], t[0]) if len(t) > 1 else (int.from_bytes(b[t[0]:t[0] + 4], "little") - 0x08000000, t[0])
                  for t in hex_lines(path) if t)


def refs(ptrs, s, e):
    """Slots of the pointers that land in [s, e)."""
    k, out = bisect.bisect_left(ptrs, (s, -1)), []
    while k < len(ptrs) and ptrs[k][0] < e:
        out.append(ptrs[k][1])
        k += 1
    return out


def slot_reach(ptrs, b, cap=0x10000, ends=(b"\0",)):
    """--slots: each pointer reaches from its target to the string's terminator (NUL, or the --tbl's {end}/{goto}
    codes), so a run that follows leading control codes ("n0S075「...") still counts. -> sorted (target, end, slot)."""
    out = []
    for t, slot in ptrs:
        end = min((e for e in (b.find(x, t, t + cap) for x in ends) if e >= 0), default=-1)
        out.append((t, end if end >= 0 else t + 1, slot))
    return sorted(out)


def refs_reach(reach, s, e):
    """Slots whose [target, end) overlaps the run [s, e)."""
    return [slot for t, end, slot in reach[:bisect.bisect_left(reach, (e, -1, -1))] if end > s]


def pointed(offsets, s, e):
    k = bisect.bisect_left(offsets, s)
    return k < len(offsets) and offsets[k] < e


def load_tbl(path, rows=False, le16=False):
    entries = {}
    for line in open(path, encoding="utf-8-sig"):
        line = line.rstrip("\r\n")
        if "=" not in line or line.startswith(("#", ";", "/", "*")):
            continue
        hexpart, ch = line.split("=", 1)
        try:
            base = int(hexpart, 16)
        except ValueError:
            continue
        width = 2 if le16 else (len(hexpart.strip()) + 1) // 2
        for i, c in enumerate(ch if rows else [ch]):
            # keep non-Japanese entries too: a longer non-JP code (e.g. 2-byte "F0EC=-") must win over a
            # shorter JP reading of the same bytes
            entries[(base + i).to_bytes(width, "little" if le16 else "big")] = c
    return entries, max((len(k) for k in entries), default=1)


def tbl_char(entries, longest, even=False, phase=0):
    """even: 16-bit codes, read only at offsets of the given phase (0 even, 1 odd). --le16 scans both phases:
    a script whose opcodes take odd-sized arguments flips its text to odd offsets, and an even-only scan read
    one game's live level-up talk out of step as garbage ("力道さ" for 魔力が), so it was filed as noise."""
    def f(b, i):
        if even and (i & 1) != phase:
            return 0
        for n in range(longest, 0, -1):
            k = bytes(b[i:i + n])
            ch = entries.get(k) if len(k) == n else None  # near the end a slice is shorter than n
            if ch:
                ctrl = CTRL_ARGS.match(ch)  # "{pause:1}": skip the argument bytes too
                return n if JP.search(ch) else -n - int(ctrl[1] if ctrl else 0)  # -n: a non-JP code, skip it
        return 0
    return f


def scan(b, char_at, lo, hi, min_chars):
    runs, i = [], lo
    while i < hi:
        n = char_at(b, i)
        if n <= 0:
            i += -n or 1
            continue
        start, count = i, 0
        while i < hi and n > 0:
            i += n
            count += 1
            n = char_at(b, i)
        if count >= min_chars:
            runs.append((start, i))
    return runs


SPACED_MAX = 4 << 20  # a program file fits in RAM (NDS 4 MB, PS1 2 MB); whole cartridges gave up to 2,445 false hits


def _spaced_kinds():
    """For each 16-bit code: 1 for kana, common kanji and dialogue punctuation, else 0."""
    k = bytearray(0x10000)
    for lead in range(0x88, 0x98):
        for trail in range(0x40, 0xFD):
            k[lead << 8 | trail] = trail != 0x7F
    for c in (0x8141, 0x8142, 0x8148, 0x8149, 0x8158, 0x815B, 0x8175, 0x8176):
        k[c] = 1
    for c in (*range(0x829F, 0x82F2), *range(0x8340, 0x8397)):
        k[c] = c != 0x837F
    return bytes(k)


def spaced_runs(b, n=6):
    """Text stored one character per script record, which scan() can't see: n+ little-endian codes at one even gap of
    4-32 bytes, half or more of them kana. Doronbow shipped 8 boss lines in Japanese this way.
    -> [(offset, gap, text)]. n=5 or fewer kana flagged MIPS code in 60 EXEs of one game."""
    if len(b) > SPACED_MAX:
        print("over 4 MB: not scanned for text stored one character per record; scan its program files", file=sys.stderr)
        return []
    words = array.array("H", b[:len(b) & ~1])
    if sys.byteorder == "big":
        words.byteswap()
    kinds, rx, hits = bytes(map(_spaced_kinds().__getitem__, words)), re.compile(rb"[\1]{%d,}" % n), []
    for gap in range(2, 17):
        for col in range(gap):
            for m in rx.finditer(kinds[col::gap]):
                at, end = col + m.start() * gap, col + m.end() * gap
                codes = words[at:end:gap]
                if len(set(codes)) < 4 or list(codes) == sorted(codes):  # in code order: a kana table
                    continue
                if all(w >> 8 == 0x80 for w in words[at + 1:end:gap]):  # low halves of PS1 pointers (0x8008836C)
                    continue
                text = b"".join(c.to_bytes(2, "big") for c in codes).decode("cp932", "replace")
                if len(KANA.findall(text)) * 2 >= len(JP.findall(text)):
                    hits.append((at * 2, gap * 2, text))
    out, seen = [], set()
    for off, gap, text in sorted(hits, key=lambda h: (-len(h[2]), h[1])):  # a line also shows at twice its gap
        at = range(off, off + gap * len(text), gap)
        if not seen.issuperset(at):
            seen.update(at)
            out.append((off, gap, text))
    return sorted(out)


def scan_dbcs(b, char_at, reach, lo, hi, min_chars):
    """--dbcs with --slots: walk each pointed-to string from its start, 2 bytes per byte >= 0x80, so private
    2-byte codes (an English VWF packed into unused lead bytes) are never read out of step as kanji."""
    runs = set()
    for t, end, _ in reach:
        if not lo <= t < hi:
            continue
        i, start, count = t, None, 0
        while i <= end:
            jp = i < end and b[i] >= 0x80 and char_at(b, i) == 2
            if jp:
                if start is None:
                    start, count = i, 0
                count += 1
            elif start is not None:
                if count >= min_chars:
                    runs.add((start, i))
                start = None
            if i == end:
                break
            i += 2 if b[i] >= 0x80 else 1
    return sorted(runs)


def visible(char_at, entries=None):
    """char_at that also counts punctuation, digits and Latin as characters: a control code still breaks a run."""
    def f(b, i):
        n = char_at(b, i)
        if n > 0:
            return n
        if entries is None:  # Shift-JIS: 8140-81FC symbols, 824F-829A fullwidth digits and Latin
            c = int.from_bytes(b[i:i + 2], "big")
            return 2 if 0x8140 <= c <= 0x81FC or 0x824F <= c <= 0x829A else 0
        ch = next((entries[k] for k in (bytes(b[i:i + w]) for w in range(-n, 0, -1)) if k in entries), "{")
        return n if ch[0] in "{[" else -n
    return f


def outside_runs(b, char_at, decode, ranges, near, min_chars):
    """--outside on a ROM: text-like runs within near bytes of an extracted range but in none. -> [(start, end)]"""
    out, windows = set(), merge_ranges(f"{max(0, lo - near):X}-{hi + near:X}" for lo, hi in ranges)
    for lo, hi in windows:
        edges = [(lo - 1, lo - 1)] + [r for r in ranges if lo <= r[0] <= hi] + [(hi + 1, hi + 1)]
        for (_, a), (z, _) in zip(edges, edges[1:]):
            for s, e in scan(b, char_at, a + 1, min(z, len(b)), min_chars):
                text = decode(b[s:e])
                core = MARKS.sub("", text)
                jp, ended = len(JP.findall(core)), e >= len(b) or b[e] < 0x20 or b[e] == 0x5C or char_at(b, e) < 0
                if jp * 2 < len(core) or "\ufffd" in text:  # mostly digits and Latin: opcodes read as text
                    continue
                if text_like(core) if jp > 3 else ended and (jp or re.search("[・･…‥•.。！？!?]", text)):
                    out.add((s, e))
    return sorted(out)


def pairs(text):
    """Adjacent character pairs of a decoded string; a {code} breaks the chain."""
    return {p for part in re.split(r"\{[^}]*\}|\[[^\]]*\]|[.\n]", text) for p in zip(part, part[1:])}


LOG = re.compile(r"^TEXT ([0-9A-Fa-f]+) f(\d+) ([0-9A-Fa-f]*)[ \t]*$", re.M)


def log_hits(path, char_at, min_chars, keep=lambda addr: True):
    """drawlog.lua lines in a log.txt (or every log.txt under a directory) -> (frame, address, bytes) for each
    distinct drawn string holding a run of char_at's characters whose address keep() accepts, in frame order.
    Exits 2 when no run logged a string at all."""
    paths = [os.path.join(r, "log.txt") for r, _, fs in os.walk(path) if "log.txt" in fs] or [path]
    hits, lines = {}, 0
    for p in paths:
        for addr, frame, hx in LOG.findall(open(p, encoding="utf-8", errors="replace").read()):
            s, lines = bytes.fromhex(hx), lines + 1
            if (addr, s) not in hits and keep(int(addr, 16)) and scan(s, char_at, 0, len(s), min_chars):
                hits[(addr, s)] = (int(frame), int(addr, 16), s)
    if not lines:  # guardian: a run that died before the hook fired passed as "0 drawn strings with Japanese"
        print(f"{path}: no TEXT lines: the draw hook never fired (DRAW_PC/PTR, --debugger on PS1, or the run failed)",
              file=sys.stderr)
        sys.exit(2)
    return sorted(hits.values())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("built", nargs="?")
    ap.add_argument("--log", help="drawlog.lua log.txt (or a directory of runs) instead of BUILT")
    ap.add_argument("--orig")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sjis", action="store_true")
    g.add_argument("--tbl")
    ap.add_argument("--min", type=int, help="minimum run length in characters (default 4, 1 with --log)")
    ap.add_argument("--range", action="append", default=[])
    ap.add_argument("--ranges", help="file of hex ranges, one lo-hi per line")
    ap.add_argument("--limit", type=int, default=200, help="maximum rows to print; 0 = unlimited")
    ap.add_argument("--kanji-runs", action="store_true", help="also report kana-free runs (names, kanji lists)")
    ap.add_argument("--halfwidth", action="store_true")
    ap.add_argument("--gba-ptrs", action="store_true")
    ap.add_argument("--slots")
    ap.add_argument("--known")
    ap.add_argument("--dbcs", action="store_true")
    ap.add_argument("--rows", action="store_true")
    ap.add_argument("--le16", action="store_true")
    ap.add_argument("--outside", metavar="FILE", help="extracted ranges, one lo-hi per line: report text outside them")
    ap.add_argument("--all", action="store_true", help="with --outside: also list the runs counted as data")
    ap.add_argument("--near", type=lambda s: int(s, 16), default=0x400, help="hex bytes beside a range (default 400)")
    ap.add_argument("--mask", type=lambda s: int(s, 16), default=0xFFFFFFFF, help="hex, for --log --outside")
    a = ap.parse_args(argv)
    if not a.built and not a.log:
        ap.error("give BUILT or --log LOG")
    if a.min is None:
        a.min = 1 if a.log else 2 if a.outside else 4
    if a.sjis:
        char_at = sjis_char_hw if a.halfwidth else sjis_char
        decode = lambda s: s.decode("shift_jis", "replace")  # noqa: E731
    else:
        entries, longest = load_tbl(a.tbl, a.rows, a.le16)
        char_at = tbl_char(entries, longest, a.le16)

        def decode(s):
            out, i = [], 0
            while i < len(s):
                n = abs(char_at(s, i)) or 1
                key = next((bytes(s[i:i + k]) for k in range(n, 0, -1) if bytes(s[i:i + k]) in entries), None)
                out.append(entries[key] if key else ".")  # a control code's key is shorter than code + arguments
                i += n
            return "".join(out)
    known = sorted(t[0] for t in hex_lines(a.known) if t) if a.known else []
    if a.outside:
        spans = [ln.split("#")[0].strip() for ln in open(a.outside, encoding="utf-8-sig")]
        listed = merge_ranges("-".join(f"{int(x, 16) & a.mask:X}" for x in s.split("-")) for s in spans if s)
        if not listed:
            ap.error(f"{a.outside}: no lo-hi ranges")
        seen = visible(char_at, None if a.sjis else entries)
    if a.log:
        def missed(addr):
            k = bisect.bisect_right(listed, (addr & a.mask, float("inf"))) - 1
            return (k < 0 or listed[k][1] < addr & a.mask) and not pointed(known, addr, addr + 1)
        found = log_hits(a.log, seen, a.min, missed) if a.outside else log_hits(a.log, char_at, a.min)
        for frame, addr, s in found[:a.limit or None]:
            print(f"f{frame} 0x{addr:06X}  {decode(s)}")
        print(f"{len(found)} drawn strings " + ("outside the extracted ranges" if a.outside else "with Japanese"))
        return 1 if found else 0
    b = open(a.built, "rb").read()
    if a.outside:
        phases = [seen] + ([visible(tbl_char(entries, longest, True, 1), entries)] if a.le16 else [])
        found = sorted({r for f in phases for r in outside_runs(b, f, decode, listed, a.near, a.min)
                        if not pointed(known, *r)})
        # one-byte codes read almost any data as kana; Shift-JIS lead bytes already sort that out
        used = set().union(*(pairs(decode(b[lo:hi + 1])) for lo, hi in listed)) if a.tbl else set()
        like, odd, data = {}, {}, 0
        for s, e in found:
            text = decode(b[s:e])
            if not a.tbl or pairs(text) & used:
                like.setdefault(text, []).append((s, e))
            elif a.all or len(text) < 4 or len(used) < 5000:
                odd.setdefault(text, []).append((s, e))
            else:
                data += 1
        rows = [f"0x{at[0][0]:06X} {at[0][1] - at[0][0]:4d}B  {text}"
                + ("  (also " + " ".join(f"0x{s:06X}" for s, _ in at[1:]) + ")" if at[1:] else "")
                for text, at in [*like.items(), *odd.items()]]
        if odd:
            rows.insert(len(like), "-- less likely: no character pair in common with the extracted text")
        print("\n".join(rows[:a.limit or None]))
        if a.limit and len(rows) > a.limit:
            print(f"... {len(rows) - a.limit} more rows: --limit 0")
        print(f"{len(like)} likely texts beside the extracted ranges, {len(odd)} less likely"
              + (f"; {data} runs counted as data (--all lists them)" if data else ""))
        return 1 if like or odd else 0
    orig = open(a.orig, "rb").read() if a.orig else None
    ptrs = load_slots(a.slots, b) if a.slots else gba_ptrs(b) if a.gba_ptrs else None
    # a table whose 00 is a character (Hachiemon 00=あ) ends strings at its {end} code: NUL there emptied every reach
    ends = [k for k, c in entries.items() if c.startswith(("{end", "{goto"))] if a.tbl else []
    reach = slot_reach(ptrs, b, ends=ends or (b"\0",)) if a.slots else None
    spans = a.range + ([ln.split("#")[0].strip() for ln in open(a.ranges, encoding="utf-8-sig")] if a.ranges else [])
    ranges = merge_ranges([s for s in spans if s]) or [(0, len(b) - 1)]
    found, skipped = [], 0
    for lo, hi in ranges:
        hi = min(hi + 1, len(b))
        if a.dbcs and reach:
            runs = scan_dbcs(b, char_at, reach, lo, hi, a.min)
        elif a.tbl and a.le16:     # both word phases (tbl_char)
            runs = sorted(set(scan(b, char_at, lo, hi, a.min))
                          | set(scan(b, tbl_char(entries, longest, True, 1), lo, hi, a.min)))
        else:
            runs = scan(b, char_at, lo, hi, a.min)
        for s, e in runs:
            if orig is not None and orig[s:e] != b[s:e]:
                continue
            if not a.kanji_runs and not text_like(decode(b[s:e])):
                continue
            slots = (refs_reach(reach, s, e) if a.slots else refs(ptrs, s, e)) if ptrs is not None else None
            if slots == []:
                continue
            if pointed(known, s - 2, e):  # 2 before: skipping a code's argument moved yggdra's known 6E31 run to 6E32
                skipped += 1
                continue
            found.append((s, e, slots))
    spaced = []
    if a.sjis:
        plain = {i for s, e in scan(b, char_at, 0, len(b), a.min) for i in range(s, e)}  # a run at an odd offset
        for off, gap, text in spaced_runs(b, max(a.min, 6)):                             # reads as spaced codes too
            at = range(off, off + gap * len(text), gap)
            if (plain.issuperset(at) or not any(lo <= off <= hi for lo, hi in ranges)
                    or orig is not None and any(orig[i:i + 2] != b[i:i + 2] for i in at)
                    or not a.kanji_runs and not text_like(text)):
                continue
            if any(k in at for k in known):
                skipped += 1
                continue
            spaced.append((off, gap, text))
    for s, e, slots in found[:a.limit or None]:
        via = f"  <- 0x{slots[0]:06X}" + (f" +{len(slots) - 1}" if len(slots) > 1 else "") if slots else ""
        print(f"0x{s:06X} {e - s:4d}B  {decode(b[s:e])}{via}")
    for off, gap, text in spaced[:a.limit or None]:
        print(f"0x{off:06X} spaced, every {gap}B  {text}")
    total = sum(e - s for s, e, _ in found)
    print(f"{len(found)} Japanese runs, {total} bytes" + (" (unchanged from original)" if orig else "")
          + (f"; {len(spaced)} spaced lines" if spaced else "")
          + (f"; {skipped} known runs skipped" if skipped else ""))
    return 1 if found or spaced else 0


def _selftest():
    sj = "こんにちは".encode("shift_jis")
    blob = b"\x00\x01" + sj + b"\x00" + "Hello".encode() + b"\x00" + "少し".encode("shift_jis")
    assert scan(blob, sjis_char, 0, len(blob), 4) == [(2, 12)]
    assert scan(blob, sjis_char, 0, len(blob), 2) == [(2, 12), (19, 23)]
    assert text_like("こんにちは") and not text_like("国咲城")  # kana-free names need --kanji-runs
    entries = {b"\x10": "あ", b"\x11": "い", b"\xf0\x01": "漢"}
    f = tbl_char(entries, 2)
    data = b"\x41\x10\x11\xf0\x01\x10\x42"
    assert scan(data, f, 0, len(data), 4) == [(1, 6)]
    hw = b"\x00*" + "ｸﾚｽﾀｰ".encode("shift_jis") + b"\x00"
    assert scan(hw, sjis_char, 0, len(hw), 4) == []
    assert scan(hw, sjis_char_hw, 0, len(hw), 4) == [(2, 7)]
    rom = struct.pack("<II", 0x08000010, 0x08000099) + bytes(8) + b"text"
    p = gba_ptrs(rom)
    assert p == [(0x10, 0)] and refs(p, 0x0E, 0x12) == [0] and refs(p, 0x11, 0x14) == []
    assert pointed([5], 3, 6) and not pointed([5], 6, 9)
    assert merge_ranges(["10-1F", "40-41", "20-2F", "0-5", "3-4"]) == [(0, 5), (0x10, 0x2F), (0x40, 0x41)]
    # private 2-byte codes whose trail+next lead look like kanji out of step: byte scan misreads, --dbcs does not
    priv = b"\xa1\xe7\xb8\x82\xcf\xe8\xb6\x9a\xae\x5a\x00" + "こんにちは".encode("shift_jis") + b"\x00"
    reach = [(0, 10, 0), (11, 21, 4)]
    assert scan_dbcs(priv, sjis_char, reach, 0, len(priv), 2) == [(11, 21)]
    import os, tempfile
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, "t.tbl"), "w", encoding="utf-8").write("# rows\n0A0=りるAれ\n")
        e, n = load_tbl(os.path.join(d, "t.tbl"), rows=True, le16=True)
        assert e == {b"\xa0\x00": "り", b"\xa1\x00": "る", b"\xa2\x00": "A", b"\xa3\x00": "れ"} and n == 2
        f = tbl_char(e, n, even=True)
        data = b"\x00" + b"\xa0\x00\xa1\x00\xa3\x00\xa0\x00"
        open(os.path.join(d, "m.tbl"), "w", encoding="utf-8").write("F0=カ\nEC=キ\nF0EC=-\n")
        e2, n2 = load_tbl(os.path.join(d, "m.tbl"))
        f2 = tbl_char(e2, n2)
        assert f2(b"\xf0\xec", 0) == -2 and f2(b"\xec", 0) == 1  # longer non-JP code wins over JP prefix
        assert scan(b"\xf0\xec" * 4, f2, 0, 8, 2) == []  # no false run starting mid-code on EC
        assert scan(data, f, 0, len(data), 4) == [] and scan(b"\x00\x00" + data[1:], f, 0, 10, 4) == [(2, 10)]
        assert scan(data, tbl_char(e, n, even=True, phase=1), 0, len(data), 4) == [(1, 9)]  # odd-phase text
        open(os.path.join(d, "s.txt"), "w").write("0x0  # real\n8 12\n")
        assert load_slots(os.path.join(d, "s.txt"), rom) == [(0x10, 0), (0x12, 8)]
    print("selftest ok")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # --help and results hold Japanese; Windows consoles default to cp1252
    if sys.argv[1:] == ["--selftest"]:
        _selftest()
    else:
        sys.exit(main())
