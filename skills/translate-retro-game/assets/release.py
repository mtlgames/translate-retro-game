"""Build, gate and package one release (the skill's references/pipeline.md §Release). Never publishes.

    python -X utf8 tools/release.py --version 1.0 [--force] [--skip-tour]

Stops at the first failure: build, tests, smoke, jp_left, qa_gate on every work/qa/**/manifest.tsv, 4 page
screenshots committed in docs/screenshots/, textcover, boxes, docs/polish.md and docs/bugs.md all ticked,
NDS menu title in English, NDS console freezes (nullread, melonDS), README.md filled in, debug off, patch, re-apply to the clean original, patchaudit (no original data in the patch), zip (patch + README).
Copied from the skill's assets/release.py: fill in the CONFIG section; the rest is shared.
"""
import argparse, filecmp, glob, hashlib, os, re, shutil, subprocess, sys, tempfile, zipfile, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-X", "utf8"]

# ---- CONFIG: this game's files and commands (paths from the repo root) ----
GAME = "Game_EN"              # release/Game_EN_v1.0.bps, release/Game_EN_v1.0.zip
ORIGINAL = "rom/game.sfc"     # the clean dump; rom.sha1 pins it. Several discs: a list of each disc's .bin
BUILT = "build/game_en.sfc"   # the playable patched image; stays in build/ for the user (a list, in ORIGINAL's order)
ZIP_README = "README.md"      # the README that goes in the zip (filled in, like the repo's); {VERSION}, {BASE},
                              # {PATCHED} in it become the version and the original's and the build's size, CRC32, SHA-1
XDELTA = "xdelta3"            # for discs, NDS and images over 16 MiB: path from the repo root, or on PATH;
                              # "xdelta3" also finds fetch_emu.py's tools/xdelta3/xdelta3-<version>.exe
MAX_CARRY_MB = 16             # what a patch may carry of its own (patchaudit.py); raise it only for content the
                              # translation made, with the owner's ruling in docs/decisions.md
# Command lists run from the repo root; "{scripts}" becomes the skill's scripts/ folder. None = not filled in yet
# (fails); [] = this game has no such step (skipped, and said so).
STEPS = {
    "build": None,      # PY + ["build.py"]
    "tests": None,      # PY + ["tools/check.py"]
    "smoke": None,      # PY + ["{scripts}/emu.py", BUILT, "--out", "work/qa/release-smoke", "--route", "tools/routes/boot.txt", "--smoke"]
    "jp_left": None,    # PY + ["{scripts}/jp_left.py", BUILT, "--orig", ORIGINAL, "--tbl", "tbl/jp.tbl", "--known", "docs/jp_kept.txt"]
    "textcover": None,  # PY + ["{scripts}/textcover.py", "work/qa/cover", "build/strings.tsv", "--waive", "docs/text_unshown.tsv"]
    "boxes": None,      # PY + ["{scripts}/boxes.py", "build/text.tsv", "docs/boxes.tsv"]
    # The next two are read for .nds builds only (references/platform-nds.md §Console-only freezes)
    "nullread": None,   # PY + ["{scripts}/nullread.py", ORIGINAL, BUILT, "tools/tour.py --rom {rom} --out {out}"]
    "melonds": None,    # PY + ["{scripts}/melon.py", BUILT, "--route", "tools/routes/opening.txt"]
    "debug_off": None,  # a command that exits 1 when the debug tool is compiled into BUILT
    "finalize": [],     # SNES: PY + ["{scripts}/bps.py", "snes-checksum", BUILT] (checksum in the release, not the build)
}
# ---- end of CONFIG ----


def images():
    """[(original, built)]: one pair, or one per disc when ORIGINAL and BUILT are lists (guardian: 2 discs)."""
    orig, built = ([x] if isinstance(x, str) else list(x) for x in (ORIGINAL, BUILT))
    if len(orig) != len(built) or any(Path(p).suffix.lower() == ".cue" for p in orig + built):
        sys.exit("CONFIG: ORIGINAL and BUILT need one image per disc, in the same order (the .bin, never the .cue)")
    return list(zip(orig, built))


def sums(path):
    """(size, CRC32, SHA-1) read in chunks: disc images are 700 MB each."""
    crc, sha = 0, hashlib.sha1()
    with open(ROOT / path, "rb") as f:
        while chunk := f.read(1 << 24):
            crc, _ = zlib.crc32(chunk, crc), sha.update(chunk)
    return (ROOT / path).stat().st_size, f"{crc:08X}", sha.hexdigest()


def run(name, scripts):
    cmd = STEPS.get(name)
    if cmd is None:
        return f"STEPS[{name!r}] is not filled in: set its command, or [] if this game has none"
    if not cmd:
        print(f"-- {name}: none for this game")
        return None
    r = subprocess.run([str(c).replace("{scripts}", scripts) for c in cmd], cwd=ROOT)
    return r.returncode and f"exit {r.returncode}"


def tour(scripts):
    mans = sorted(glob.glob(str(ROOT / "work/qa/**/manifest.tsv"), recursive=True))  # manifest.tsv.retired is skipped
    if not mans:
        return "no work/qa/**/manifest.tsv: run the visual tour and story pass first"
    story = ROOT / "work/qa/story/manifest.tsv"
    if story.exists() and (ROOT / "tools/batches.py").exists():  # stale parts passed 116 unreviewed rephrasings (gloria)
        for cmd in (PY + ["tools/batches.py", "chapters"],
                    PY + [f"{scripts}/qa_gate.py", "init", str(story), "work/qa/story/chapters", "--glob", "*.txt"]):
            if subprocess.run(cmd, cwd=ROOT).returncode:
                return f"regenerating the story pass parts failed: {' '.join(map(str, cmd[3:5]))}"
    for m in mans:
        rec = Path(m + ".build")  # tybo's named a frozen copy of the tour ROM, so the gate passed every later build
        named = rec.exists() and (Path(m).parent / rec.read_text(encoding="utf-8").rstrip("\n").split("\t", 1)[-1]).resolve()
        ok = {p for _, b in images() for p in ((ROOT / b).resolve(), (ROOT / b).resolve().with_suffix(".cue"))}
        if named and named not in ok:
            return f"{os.path.relpath(rec, ROOT)} names {named.name}, not {BUILT}: re-run qa_gate.py init --build <BUILT>"
        if subprocess.run(PY + [f"{scripts}/qa_gate.py", "check", m, str(Path(m).parent / "verdicts")], cwd=ROOT).returncode:
            return f"qa_gate.py check fails on {os.path.relpath(m, ROOT)}"


def pages(scripts):
    sys.path.insert(0, os.path.join(scripts, "hooks"))
    from guard_bash import page_shots
    return page_shots(ROOT)

def polish(_):
    for name in ("docs/polish.md", "docs/bugs.md"):  # play.py --export files the playtester's bugs in the second
        p = ROOT / name
        left = re.findall(r"(?m)^\s*[-*]\s*\[ \].*$", p.read_text(encoding="utf-8")) if p.exists() else []
        if left:
            return f"{len(left)} unticked in {name}, first: {left[0].strip()}"


def menu_title(_):
    """An NDS banner holds the title the console's menu shows; only the Japanese slot may stay Japanese."""
    for rom in [BUILT] if isinstance(BUILT, str) else BUILT:
        if rom.lower().endswith(".nds"):
            d = (ROOT / rom).read_bytes()
            at = int.from_bytes(d[0x68:0x6C], "little") + 0x340
            title = d[at:at + 0x100].decode("utf-16le", "replace").split("\0")[0]
            if int.from_bytes(d[0x68:0x6C], "little") and re.search("[\u3040-\u30ff\u4e00-\u9fff]", title):
                return (f"{rom}: the menu title is still {title!r}. Write the English one (UTF-16, up to 3 lines) at banner "
                        "+0x240 and +0x340, then CRC-16 of +0x20..+0x83F at +2")


def readme(scripts):
    sys.path.insert(0, os.path.join(scripts, "hooks"))
    from guard_bash import PLACEHOLDER
    for name in {"README.md", ZIP_README}:
        if not (ROOT / name).exists():
            return f"no {name}"
        left = sorted(set(PLACEHOLDER.findall((ROOT / name).read_text(encoding="utf-8"))))
        if left:
            return f"{name} still has template placeholders: {' '.join(f'<{x}>' for x in left[:8])}"


def patch_kind(orig, built):
    orig, built = ROOT / orig, ROOT / built  # an expanded build (e.g. a GBA grown past 16 MiB) needs xdelta too
    big = max(orig.stat().st_size, built.stat().st_size) > 16 << 20
    return "xdelta" if orig.suffix.lower() in (".iso", ".bin", ".img", ".cso", ".nds") or big else "bps"


def xdelta():  # Windows resolves a relative exe against the caller's cwd, not ROOT
    local = [ROOT / XDELTA] + sorted((ROOT / "tools/xdelta3").glob("xdelta3*"))
    exe = next((str(p) for p in local if p.is_file()), None) or shutil.which(XDELTA)
    if not exe:
        sys.exit(f"release stopped at patch: no {XDELTA}: run fetch_emu.py xdelta3, or set XDELTA")
    return exe


def make_patch(scripts, orig, built, out):
    pins = (ROOT / "rom.sha1").read_text(encoding="utf-8").splitlines() if (ROOT / "rom.sha1").exists() else []
    want = {l.split()[0].lower() for l in pins if l.strip() and not l.startswith("#")}  # one line per disc
    if want and sums(orig)[2] not in want:
        return f"{orig} is not a dump rom.sha1 pins"
    kind, orig, built = patch_kind(orig, built), ROOT / orig, ROOT / built
    if kind == "bps":
        cmds = [PY + [f"{scripts}/bps.py", "make", str(orig), str(built), str(out)]]
    else:  # -B: by default xdelta only matches within 64 MB, and a disc patch came out 994 MB instead of 8 MB
        # -W, -I: one big target window and no cap on matches, or blocks the original holds elsewhere go in the patch and
        # patchaudit.py refuses it. -C (coarser index) halves the memory of a disc: 2.6 GB instead of 5.6 GB for 547 MB.
        # -A=: no header, which otherwise names both files with their full local path, user name included
        # 2 GiB at most: above it xdelta3 3.1.0 matches nothing and the patch holds the whole disc. Out of memory: again
        # with 64 MB (0.9 GB of memory), which does when no file moved far; patchaudit.py refuses the patch otherwise
        size = min(max(orig.stat().st_size, 1 << 20), 1 << 31)
        cmds = [[xdelta(), "-f", "-e", "-9", "-A=", "-B", str(b), "-W", str(min(b, 1 << 26)), "-I", "0",
                 *(["-C", "16,8,4,128,16,64,128"] if b > 400 << 20 else []), "-s", str(orig), str(built), str(out)]
                for b in sorted({size, min(size, 1 << 26)}, reverse=True)]
    return None if any(not subprocess.run(cmd, cwd=ROOT).returncode for cmd in cmds) else "patch tool failed"


def reapply(scripts, orig, built, patch):
    with tempfile.TemporaryDirectory() as tmp:
        clean, out = Path(tmp, "clean" + Path(orig).suffix), Path(tmp, "out")
        shutil.copy(ROOT / orig, clean)
        if patch.suffix == ".bps":
            cmd = PY + [f"{scripts}/bps.py", "apply", str(clean), str(patch), str(out)]
        else:
            cmd = [xdelta(), "-f", "-d", "-s", str(clean), str(patch), str(out)]  # -B only costs memory here
        if subprocess.run(cmd, cwd=ROOT).returncode:
            return "applying the patch failed"
        if not filecmp.cmp(out, ROOT / built, shallow=False):
            return "the patch applied to a clean original does not reproduce the build"


def audit(scripts, orig, built, patch):
    """patchaudit.py: no original data in the patch, verbatim or moved and re-encrypted; no plain PSP EBOOT."""
    cmd = PY + [f"{scripts}/patchaudit.py", str(ROOT / orig), str(patch), "--built", str(ROOT / built),
                "--max-carry", str(MAX_CARRY_MB)] + (["--xdelta", xdelta()] if patch.suffix == ".xdelta" else [])
    return subprocess.run(cmd, cwd=ROOT).returncode and "the patch carries original data (patchaudit.py above)"


def make_zip(patches, zpath, version):
    """The README goes in with {VERSION}, {BASE} and {PATCHED} (size, CRC32, SHA-1; one line per disc) filled in:
    hand-typed values went stale (tybo's README gave the 4 MiB patched ROM as 2,097,152 bytes for three releases)."""
    def ids(i):
        many = len(images()) > 1
        return "\n".join((f"{Path(p[i]).name}: " if many else "") + "{:,} bytes, CRC32 {}, SHA-1 {}".format(*sums(p[i]))
                         for p in images())
    text = (ROOT / ZIP_README).read_text(encoding="utf-8")
    text = text.replace("{VERSION}", version).replace("{BASE}", ids(0)).replace("{PATCHED}", ids(1))
    # gloria's {BASE_SHA1} shipped raw; yggdra's own release.py filled @PATCH@ tokens, which would ship raw here
    if left := sorted(set(re.findall(r"\{[A-Z][A-Z0-9_]*\}|@[A-Z][A-Z0-9_]*@", text))):
        sys.exit(f"release stopped at zip: {ZIP_README} has {' '.join(left)}; only {{VERSION}} {{BASE}} {{PATCHED}} are filled")
    mode =zipfile.ZIP_STORED if patches[0].suffix == ".xdelta" else zipfile.ZIP_DEFLATED  # xdelta is compressed already
    with zipfile.ZipFile(zpath, "w", mode) as z:
        for patch in patches:
            z.write(patch, patch.name)
        z.writestr(Path(ZIP_README).name, text)
    print(f"{zpath.relative_to(ROOT).as_posix()}: {' + '.join(p.name for p in patches)} + {Path(ZIP_README).name}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", required=True, help="X.Y, used in the file names")
    ap.add_argument("--force", action="store_true", help="overwrite this version's existing release files")
    ap.add_argument("--skip-tour", action="store_true", help="skip the qa_gate, page_shots, nullread and melonds checks, for iteration only: not a release")
    a = ap.parse_args(argv)
    out_dir = ROOT / "release"
    stem = f"{GAME}_v{a.version}"
    existing = [p for x in ("bps", "xdelta", "zip") for p in out_dir.glob(f"{stem}*.{x}")]
    if existing and not a.force:
        sys.exit(f"{', '.join(p.name for p in existing)} already exist: pick a new --version, or --force to overwrite")
    sys.path.insert(0, str(ROOT / "tools"))
    from skill import SCRIPTS
    scripts = SCRIPTS.replace("\\", "/")

    chain = [(n, lambda s, n=n: run(n, s)) for n in ("build", "tests", "smoke", "jp_left")]
    chain += [("qa_gate", tour), ("page_shots", pages)] if not a.skip_tour else []
    chain += [(n, lambda s, n=n: run(n, s)) for n in ("textcover", "boxes")]
    chain += [("polish", polish), ("menu_title", menu_title), ("readme", readme), ("debug_off", lambda s: run("debug_off", s)),
              ("finalize", lambda s: run("finalize", s))]
    if images()[0][1].lower().endswith(".nds") and not a.skip_tour:  # last: minutes of play, on the image that ships
        chain += [(n, lambda s, n=n: run(n, s)) for n in ("nullread", "melonds")]
    for name, step in chain:
        print(f"== {name}", flush=True)
        err = step(scripts)
        if err:
            sys.exit(f"release stopped at {name}: {err}")

    out_dir.mkdir(exist_ok=True)
    pairs, patches = images(), []
    for n, (orig, built) in enumerate(pairs, 1):  # one patch per disc: release/<GAME>_v1.0_Disc2.xdelta
        patch = out_dir / f"{stem}{f'_Disc{n}' if len(pairs) > 1 else ''}.{patch_kind(orig, built)}"
        for name, step in [("patch", lambda: make_patch(scripts, orig, built, patch)),
                           ("re-apply", lambda: reapply(scripts, orig, built, patch)),
                           ("audit", lambda: audit(scripts, orig, built, patch))]:
            print(f"== {name} {built}", flush=True)
            err = step()
            if err:
                sys.exit(f"release stopped at {name}: {err}")
        patches.append(patch)
    make_zip(patches, out_dir / f"{stem}.zip", a.version)
    if a.skip_tour:
        print("--skip-tour: the QA and page screenshot gates did not run, so this is not a release to ship")


if __name__ == "__main__":
    main()
