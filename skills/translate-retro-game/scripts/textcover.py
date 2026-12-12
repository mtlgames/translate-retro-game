"""Text coverage: which strings a warp or tour run reached, so a release can't ship text nobody displayed.

    python -X utf8 textcover.py LOGDIR STRINGS.tsv [--waive docs/text_unshown.tsv] [--mask 0x7FFFFF]

STRINGS.tsv  one "id<TAB>hex address" per string, written by the build from its own layout (the address the game
             reads the string's first byte from, so it follows relocation).
LOGDIR       searched for log.txt files holding "TEXT <hex address>" lines: lua/probes/textcover.lua on Mesen, or
             the same line logged from the project's own text hook on other emulators.
--waive      "id<TAB>reason" lines: strings accepted as unreachable. A line with no reason doesn't count.
--mask       AND applied to both sides, for bank mirrors ($03 and $83 on SNES: 0x7FFFFF).
--runs-for   comma-separated ids: print instead each run directory whose log showed any of them, so a fix re-runs
             only those cases.
Addresses move on rebuilds: copy the build's strings.tsv into each run dir (or the dir of one sweep). A log is read
with the nearest strings.tsv above it inside LOGDIR, else STRINGS.tsv, so runs from older builds keep counting by id.

Prints each string never shown; exit 1 if any isn't waived. A string counts as shown when the game read its first
byte, which proves it was reached, not that it drew correctly: that stays with visual QA.
"""
import argparse, glob, os, re, sys

TEXT = re.compile(r"^TEXT ([0-9A-Fa-f]+)", re.M)


def read_rows(path):
    """Non-comment lines of a TSV, split into cells."""
    with open(path, encoding="utf-8-sig") as f:
        return [r for r in (line.rstrip("\n").split("\t") for line in f) if r[0] and not r[0].startswith("#")]


def load(strings, mask):
    return {r[0]: int(r[1], 16) & mask for r in read_rows(strings)}


def shown(logdir, table, mask):
    """{run dir: ids its log.txt shows}. A strings.tsv in the run dir (or a dir between it and LOGDIR) maps that
    log instead of STRINGS.tsv: runs from an older build keep counting after a rebuild moves the strings."""
    out, tables = {}, {}
    for log in glob.glob(os.path.join(logdir, "**", "log.txt"), recursive=True):
        d, own = os.path.abspath(os.path.dirname(log)), None
        while not own:
            own = os.path.join(d, "strings.tsv") if os.path.exists(os.path.join(d, "strings.tsv")) else None
            if os.path.normcase(d) == os.path.normcase(os.path.abspath(logdir)) or os.path.dirname(d) == d:
                break
            d = os.path.dirname(d)
        if own and own not in tables:
            tables[own] = load(own, mask)
        t = tables[own] if own else table
        with open(log, encoding="utf-8", errors="replace") as f:
            addrs = {int(a, 16) & mask for a in TEXT.findall(f.read())}
        out[os.path.dirname(log).replace("\\", "/")] = {i for i, a in t.items() if a in addrs}
    return out


def report(logdir, strings, waive=None, mask=0xFFFFFFFF):
    table = load(strings, mask)
    waived = {r[0]: r[1].strip() for r in read_rows(waive) if len(r) > 1 and r[1].strip()} if waive else {}
    seen = set().union(*shown(logdir, table, mask).values())
    missing = [i for i in table if i not in seen]
    bad = [i for i in missing if i not in waived]
    for i in bad:
        print(f"NEVER SHOWN  {i}  {table[i]:X}")
    print(f"{len(table) - len(missing)}/{len(table)} strings shown, {len(missing) - len(bad)} waived, {len(bad)} failing")
    if not table:
        print("no strings listed: check STRINGS.tsv")
        return 1
    return 1 if bad else 0


def runs_for(logdir, strings, ids, mask=0xFFFFFFFF):
    """Run directories whose log.txt showed any of the given string ids."""
    return sorted(d for d, got in shown(logdir, load(strings, mask), mask).items() if got & ids)


def _selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        logs, tsv, wv = os.path.join(d, "cover", "s1"), os.path.join(d, "s.tsv"), os.path.join(d, "w.tsv")
        os.makedirs(logs)
        with open(os.path.join(logs, "log.txt"), "w") as f:
            f.write("TEXT 83AA38 f10\nnoise\nTEXT 03BB00 f20\n")
        with open(tsv, "w") as f:
            f.write("# id\taddr\na\t83AA38\nb\t83BB00\nc\t83CC00\n")
        cover = os.path.join(d, "cover")
        assert report(cover, tsv) == 1  # b is only reached through the mirror, c never
        assert report(cover, tsv, mask=0x7FFFFF) == 1  # c still missing
        with open(wv, "w") as f:
            f.write("c\t\n")
        assert report(cover, tsv, wv, 0x7FFFFF) == 1  # a waiver with no reason doesn't count
        with open(wv, "w") as f:
            f.write("c\tdebug-only string\n")
        assert report(cover, tsv, wv, 0x7FFFFF) == 0
        assert runs_for(cover, tsv, {"b"}, 0x7FFFFF) == [logs.replace("\\", "/")] and runs_for(cover, tsv, {"c"}, 0x7FFFFF) == []
        old = os.path.join(cover, "old_build", "s2")  # tybo: a sweep on an older build, before c moved to 83CC00
        os.makedirs(old)
        with open(os.path.join(cover, "old_build", "strings.tsv"), "w") as f:
            f.write("a\t83AA38\nc\t849000\n")
        with open(os.path.join(old, "log.txt"), "w") as f:
            f.write("TEXT 849000 f5\n")
        assert report(cover, tsv, mask=0x7FFFFF) == 0  # c counts by id, not by its new address
        assert runs_for(cover, tsv, {"c"}, 0x7FFFFF) == [old.replace("\\", "/")]
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logdir")
    ap.add_argument("strings")
    ap.add_argument("--waive")
    ap.add_argument("--mask", type=lambda s: int(s, 0), default=0xFFFFFFFF)
    ap.add_argument("--runs-for")
    a = ap.parse_args()
    if a.runs_for:
        runs = runs_for(a.logdir, a.strings, set(a.runs_for.split(",")), a.mask)
        print(*runs, sep="\n")
        if not runs:  # guardian: silent for a string whose key changed since its run
            print("no run shows these ids. If their text or address changed since, copy the build's strings.tsv into "
                  "each run dir after its pass (old runs then map by id), or re-run the scene that shows them.",
                  file=sys.stderr)
        return 0 if runs else 1
    return report(a.logdir, a.strings, a.waive, a.mask)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--selftest"]:
        _selftest()
    else:
        sys.exit(main())
