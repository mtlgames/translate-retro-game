"""Visual-QA verdicts for qa_gate.py chunks, by the review agent (review_agent.py), batched and in parallel.

    python vqa.py SPEC CHUNK.txt.. --verdicts work/qa/verdicts [--brief docs/visual-qa-brief.md] [--glossary glossary.md]
                  [--jp work/qa/tour_jp] [--batch 8] [--jobs 3] [--passes 2]

SPEC is the review agent (agent[:model[:effort]], review_agent.py). A chunk is `qa_gate.py todo --out-dir` output
(id<TAB>path). Each chunk is sent in batches of --batch sheets (one reviewer call each; smaller batches miss less),
--jobs calls at a time. The prompt is the brief (from "## Judge" on), the glossary and the numbered ids; the reviewer
answers `id<TAB>ok|issue<TAB>note` lines (an answer by number is mapped back to its id). With --jp, a sheet that has a
same-id twin under that dir (id.png) goes out as one EN|JP pair (sheet.py --compare): reviewers told the game's own
behaviour from a bug only with the original beside it. A sheet under 900 px wide is zoomed (sheet.py --zoom) first:
half-size GBA sheets came back "unreadable at sheet scale", and old gates had passed them unread. A sheet with no
answer is retried once alone. --passes N reviews every sheet N times in reshuffled batches and keeps an issue any
pass raised: reviewers miss defects at random (benchmark on 175 labeled sheets from 23 games: one pass found 68-78%
of confirmed defects where 30-sheet chunks found 59-68%; two passes 78-85%, false alarms 10% -> 15%). Writes
VERDICTS/<chunk stem>.tsv with every answered id (an unanswered one keeps failing qa_gate.py check) and the raw
answers under VERDICTS/../vqa_raw/. Exit 1 if any id got no verdict.
13 of 25 projects ran this loop with their own script (vqa_run.py, vqa_review.py, qa_codex.py...); use this one.
"""
import argparse, os, random, re, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nostdin
import qa_gate

HERE = Path(__file__).resolve().parent
LINE = re.compile(r"^\W*?([^\s|`]+?)`?\s*(?:\t|\s{2,}|\s*\|\s*)(ok|issue)\b\W*(.*)$", re.I)


def rules(brief):
    text = Path(brief).read_text(encoding="utf-8")
    return text[text.index("## Judge"):] if "## Judge" in text else text


def prompt(rows, brief, glossary, paired):
    ids = "\n".join(f"{n}. {i}" + ("  (left: English build | right: original Japanese)" if i in paired else "")
                    for n, (i, _) in enumerate(rows, 1))
    gl = f"\n\n## Glossary\n{Path(glossary).read_text(encoding='utf-8')}" if glossary else ""
    return (f"You are a read-only visual-QA reviewer for a Japanese-to-English fan translation. Each image is a contact"
            f" sheet from the English build's QA tour. Read every image whole; look closely at every text box, menu,"
            f" choice row and name plate. You cannot run commands or zoom: judge what you see, and say `issue`"
            f" \"unreadable at sheet scale\" rather than guess.\n\n{rules(brief)}{gl}\n\n## This batch\n"
            f"{len(rows)} images, in this order (image n = id n):\n{ids}\n\n## Answer\nExactly one line per id, nothing"
            f" else: `id<TAB>ok|issue<TAB>what and where` (a real tab; for an issue: which tile, which text, what is"
            f" wrong).\n")


def parse(text, rows):
    ids, got = [i for i, _ in rows], {}
    for line in text.splitlines():
        m = LINE.match(line.strip())
        if not m:
            continue
        key = m[1].replace("\\", "/")
        if key.isdigit() and 1 <= int(key) <= len(ids):
            key = ids[int(key) - 1]
        if key in ids:
            got[key] = (m[2].lower(), m[3].strip().replace("\t", " "))
    return got


MIN_W = 900  # narrower sheets are zoomed: 244-488 px GBA sheets came back "unreadable", and earlier gates passed them


def width(png):
    try:
        with open(png, "rb") as f:
            head = f.read(24)
    except OSError:
        return 0  # left to the reviewer, who reports it
    return int.from_bytes(head[16:20], "big") if head[:4] == b"\x89PNG" else 0


def prepare(sheet, jp, tmp):
    """What the reviewer gets: EN|JP side by side when the original has the same id, zoomed when small."""
    w = width(sheet) * (2 if jp else 1)
    zoom = -(-MIN_W // w) if 0 < w < MIN_W else 1
    if not jp and zoom == 1:
        return sheet
    out = os.path.join(tmp, re.sub(r"\W", "_", sheet) + "_review.png")
    r = subprocess.run([sys.executable, "-X", "utf8", str(HERE / "sheet.py"), sheet, *(["--compare", jp] if jp else []),
                        "--zoom", str(min(zoom, 4)), "--out", out], capture_output=True)
    return out if r.returncode == 0 and os.path.exists(out) else sheet


def review(spec, rows, brief, glossary, raw, images):
    out = Path(raw)
    p = prompt(rows, brief, glossary, {i for i, _ in rows if images[i][1]})
    cmd = [sys.executable, "-X", "utf8", str(HERE / "review_agent.py"), spec, "--out", str(out)]
    for i, _ in rows:
        cmd += ["--image", os.path.abspath(images[i][0])]
    r = subprocess.run(cmd, input=p.encode("utf-8"), capture_output=True)
    text = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
    if r.returncode:
        print(f"{out.name}: review_agent exit {r.returncode}: {r.stderr.decode(errors='replace')[-300:]}", file=sys.stderr)
    return parse(text, rows)


def run(spec, a, tmp):
    """Every chunk's batches share one pool of --jobs calls; then one verdict file per chunk."""
    chunks = {c: [tuple(line.split("\t")[:2]) for line in Path(c).read_text(encoding="utf-8").splitlines()
                  if "\t" in line] for c in a.chunks}
    images = {}
    for i, path in (r for rows in chunks.values() for r in rows):
        twin = Path(a.jp) / f"{i}.png" if a.jp else None
        twin = str(twin) if twin and twin.exists() else None
        images[i] = (prepare(path, twin, tmp), bool(twin))
    raw = Path(a.verdicts).parent / "vqa_raw"
    raw.mkdir(parents=True, exist_ok=True)
    jobs = []
    for p in range(a.passes):  # each pass sees other batch-mates: reviewers miss defects at random
        for c, rows in chunks.items():
            rows = rows if p == 0 else random.Random(p).sample(rows, len(rows))
            jobs += [(raw / f"{Path(c).stem}_p{p}_{k // a.batch:02d}.md", rows[k:k + a.batch])
                     for k in range(0, len(rows), a.batch)]
    got = {}
    call = lambda job: review(spec, job[1], a.brief, a.glossary, job[0], images)

    def merge(part):  # an issue from any pass stands; notes of every pass that flagged it are kept
        for i, (v, note) in part.items():
            old = got.get(i)
            if old is None or (old[0] == "ok" and v == "issue"):
                got[i] = (v, note)
            elif old[0] == v == "issue" and note not in old[1]:
                got[i] = (v, f"{old[1]} | {note}")
    with ThreadPoolExecutor(a.jobs) as ex:
        for part in ex.map(call, jobs):
            merge(part)
        skipped = [r for rows in chunks.values() for r in rows if r[0] not in got]  # in a batch: once more, alone
        skipped = [(raw / f"retry_{n:03d}_{re.sub(r'[^\w-]', '_', r[0])}.md", [r]) for n, r in enumerate(skipped)]
        for part in ex.map(call, skipped):
            merge(part)
    Path(a.verdicts).mkdir(parents=True, exist_ok=True)
    ok = True
    for c, rows in chunks.items():
        path = Path(a.verdicts) / f"{Path(c).stem}.tsv"
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.writelines(f"{i}\t{got[i][0]}\t{got[i][1]}\n" for i, _ in rows if i in got)
        qa_gate.forget_time(path)  # the same words again are a new review
        lost = [i for i, _ in rows if i not in got]
        issues = sum(got[i][0] == "issue" for i, _ in rows if i in got)
        print(f"{c}: {len(rows) - len(lost)}/{len(rows)} verdicts, {issues} issue(s)"
              + (f"; NO VERDICT: {', '.join(lost)}" if lost else ""))
        ok &= not lost
    return ok


def _selftest():
    for i in ("s@1f_00", "a+b.sheet", "exe~1"):  # dropped as NO VERDICT, asked again and dropped again
        assert parse(f"- `{i}`\tissue\tclipped", [(i, "")]) == {i: ("issue", "clipped")}, i
    rows = [("s01/sheet", "a.png"), ("s02/sheet_2", "b.png"), ("s03", "c.png")]
    got = parse("Here you go:\ns01/sheet\tok\tfine\n2\tissue\toverflow in tile 3\n`s03`  issue  JP left\nnoise\tok\tx", rows)
    assert got == {"s01/sheet": ("ok", "fine"), "s02/sheet_2": ("issue", "overflow in tile 3"),
                   "s03": ("issue", "JP left")}, got
    assert "image n = id n" in prompt(rows, __file__, None, {"s03"})
    global review
    real, calls, raws = review, [], []

    def fake(spec, batch, brief, glossary, raw, images):  # skips b2, b3 in a shared batch; sees a2's flaw 2nd time
        calls.append([i for i, _ in batch])
        raws.append(raw)
        seen = sum(i == "a2" for c in calls for i in c)
        return {i: ("issue" if i == "a1" or (i == "a2" and seen == 2) else "ok", "x") for i, _ in batch
                if i not in ("b2", "b3") or len(batch) == 1}
    review = fake
    try:
        with tempfile.TemporaryDirectory() as d:
            for name, ids in (("chunk_a", ["a1", "a2", "a3"]), ("chunk_b", ["b1", "b2", "b3"])):
                Path(d, name + ".txt").write_text("".join(f"{i}\t{i}.png\n" for i in ids), encoding="utf-8")
            a = argparse.Namespace(chunks=[str(Path(d, "chunk_a.txt")), str(Path(d, "chunk_b.txt"))], jp=None, batch=2,
                                   jobs=1, brief=None, glossary=None, verdicts=str(Path(d, "verdicts")), passes=1)
            assert run("spec", a, d)
            assert sorted(calls) == [["a1", "a2"], ["a3"], ["b1", "b2"], ["b2"], ["b3"]], calls
            assert len(set(raws)) == len(raws), raws  # retries run side by side: each needs its own answer file
            assert Path(d, "verdicts", "chunk_a.tsv").read_text() == "a1\tissue\tx\na2\tok\tx\na3\tok\tx\n"
            assert Path(d, "verdicts", "chunk_b.tsv").read_text() == "b1\tok\tx\nb2\tok\tx\nb3\tok\tx\n"
            calls.clear()
            a.passes = 2  # the second pass's issue on a2 wins over the first pass's ok
            assert run("spec", a, d)
            assert Path(d, "verdicts", "chunk_a.tsv").read_text() == "a1\tissue\tx\na2\tissue\tx\na3\tok\tx\n"
            qa_gate.read_verdicts(a.verdicts)
            seen = Path(d, "verdicts", ".mtimes")
            seen.write_text(re.sub(r"\t[\d.]+\n", "\t1.0\n", seen.read_text()))  # that review was long ago
            assert run("spec", a, d) and qa_gate.read_verdicts(a.verdicts)["a1"][3] > 1, "same words, new review"
    finally:
        review = real
    sys.path.insert(0, str(HERE))
    import sheet
    with tempfile.TemporaryDirectory() as d:
        small, big = os.path.join(d, "s.png"), os.path.join(d, "b.png")
        sheet.write_png(small, 240, 80, [bytes(240 * 3)] * 80)
        sheet.write_png(big, 1000, 8, [bytes(3000)] * 8)
        assert width(prepare(small, None, d)) >= MIN_W and prepare(big, None, d) == big
    print("selftest ok")


def main():
    if sys.argv[1:] == ["--selftest"]:
        return _selftest()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("chunks", nargs="+")
    ap.add_argument("--verdicts", required=True)
    ap.add_argument("--brief", default="docs/visual-qa-brief.md")
    ap.add_argument("--glossary")
    ap.add_argument("--jp", help="the original ROM's tour dir, sheets at the same ids")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--passes", type=int, default=1, help="independent reviews per sheet; issue if any flags it")
    a = ap.parse_args()
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        ok = run(a.spec, a, tmp)
    print(f"{len(a.chunks)} chunks in {time.time() - t0:.0f} s", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
