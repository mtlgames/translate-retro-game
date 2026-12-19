"""Blinded A/B pilot: which of two translations of the same batches reads better, judged without knowing which is which.

    python -X utf8 ab.py ballot BATCH.tsv .. --a A_OUT --b B_OUT --out DIR [--scene 12] [--seed N]
    python review_agent.py claude:claude-opus-5-5:high --out DIR/verdicts.tsv < DIR/ballot.md
    python -X utf8 ab.py score DIR [DIR/verdicts.tsv]

A_OUT / B_OUT: a directory of bNNN.out.tsv (or .out.json) files, or one id<TAB>English file holding every id (the
shipped script dumped that way). ballot cuts the batches into scenes of --scene consecutive lines, hides each arm
behind "1"/"2" drawn per scene, shuffles the scene order and writes DIR/ballot.md (judge prompt and scenes, no arm
names) and DIR/key.json (the draw). Lines where the arms agree stay in as context. The judge answers one
scene<TAB>1|2|tie<TAB>deciding id: reason row per scene. score unblinds: wins, ties and losses per arm, and the
deciding lines. Run a second judge on the same ballot (another --out) to report judge agreement.
"""
import argparse
import json
import random
import sys
from pathlib import Path

BRIEF = """You judge two English translations of the same Japanese game script, scene by scene. The versions are
labelled 1 and 2; the labels are drawn per scene and mean nothing. For each scene, pick the version a player would
rather read: faithful to the Japanese (who acts, what is known, what is hidden), each speaker's voice, natural English
read aloud, no translationese. Ties are fine when neither is clearly better. Judge only from this file.

Answer with nothing but one line per scene, tab-separated: scene number, then 1, 2 or tie, then the id of the line
that decided it and a short reason. Example:
3\t2\tb004:17: 1 explains the joke instead of making it
"""


def read_rows(path):
    return [line.split("\t") for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def arm(src):
    """{id: English} from a directory of bNNN.out.tsv / .out.json, or one id<TAB>English file."""
    src = Path(src)
    if src.is_file():
        return {r[0]: "\t".join(r[1:]) for r in read_rows(src)}
    out = {}
    for p in sorted(src.glob("b*.out.tsv")):
        out.update({r[0]: "\t".join(r[1:]) for r in read_rows(p)})
    for p in sorted(src.glob("b*.out.json")):
        out.update(json.loads(p.read_text(encoding="utf-8")))
    return out


def ballot(batches, a, b, out, scene=12, seed=None):
    rng = random.Random(seed)
    A, B = arm(a), arm(b)
    scenes = []
    for path in batches:
        rows = [r for r in read_rows(Path(path)) if r[0] in A and r[0] in B]  # batch TSV: id, speaker, box, max, JP
        scenes += [(Path(path).stem, rows[i:i + scene]) for i in range(0, len(rows), scene)]
    scenes = [s for s in scenes if any(A[r[0]] != B[r[0]] for r in s[1])]  # identical scenes decide nothing
    rng.shuffle(scenes)
    key, text = {}, [BRIEF]
    for n, (batch, rows) in enumerate(scenes, 1):
        flip = rng.random() < 0.5
        key[n] = {"1": "b" if flip else "a", "batch": batch, "ids": [r[0] for r in rows]}
        one, two = (B, A) if flip else (A, B)
        text.append(f"\n## Scene {n}")
        for r in rows:
            who = f" [{r[1]}]" if len(r) > 4 and r[1] else ""
            text.append(f"{r[0]}{who} JP: {r[-1]}\n  1: {one[r[0]]}\n  2: {two[r[0]]}")
    text.append(f"\n## END - {len(scenes)} scenes")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "ballot.md").write_text("\n".join(text) + "\n", encoding="utf-8", newline="\n")
    (out / "key.json").write_text(json.dumps({"a": str(a), "b": str(b), "scenes": key}, indent=1), encoding="utf-8")
    print(f"{len(scenes)} scenes to {out / 'ballot.md'}")
    return 0


def score(out, verdicts=None):
    out = Path(out)
    key = json.loads((out / "key.json").read_text(encoding="utf-8"))
    tally, why, seen = {"a": 0, "b": 0, "tie": 0}, [], set()
    for r in read_rows(Path(verdicts or out / "verdicts.tsv")):
        n = r[0].strip().lstrip("#")
        if n not in key["scenes"] or len(r) < 2 or r[1].strip() not in ("1", "2", "tie") or n in seen:
            continue  # chatter around the table, or a repeated scene
        seen.add(n)
        pick = r[1].strip()
        won = "tie" if pick == "tie" else key["scenes"][n]["1"] if pick == "1" else "ab".replace(key["scenes"][n]["1"], "")
        tally[won] += 1
        why.append(f"{n}\t{won}\t{r[2] if len(r) > 2 else ''}")
    missing = len(key["scenes"]) - len(seen)
    print(f"a={key['a']}\nb={key['b']}\nwins a {tally['a']}, b {tally['b']}, ties {tally['tie']}"
          + (f", {missing} scenes unjudged" if missing else ""))
    print("\n".join(why))
    return 1 if missing else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("ballot")
    b.add_argument("batches", nargs="+")
    b.add_argument("--a", required=True)
    b.add_argument("--b", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--scene", type=int, default=12)
    b.add_argument("--seed", type=int)
    s = sub.add_parser("score")
    s.add_argument("out")
    s.add_argument("verdicts", nargs="?")
    a = ap.parse_args(argv)
    if a.cmd == "ballot":
        return ballot(a.batches, a.a, a.b, a.out, a.scene, a.seed)
    return score(a.out, a.verdicts)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
