"""Build, gate and package one release (the skill's references/pipeline.md §Release). Never publishes.

    python -X utf8 tools/release.py --version 1.0 [--force] [--skip-tour]

Stops at the first failure: build, tests, smoke, jp_left, qa_gate on every work/qa/**/manifest.tsv, textcover, boxes,
docs/polish.md all ticked, README.md filled in, debug off, patch, re-apply to the clean original, zip (patch + README).
Copied from the skill's assets/release.py: fill in the CONFIG section; the rest is shared.
"""
import argparse, glob, hashlib, os, re, shutil, subprocess, sys, tempfile, zipfile, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-X", "utf8"]

# ---- CONFIG: this game's files and commands (paths from the repo root) ----
GAME = "Game_EN"              # release/Game_EN_v1.0.bps, release/Game_EN_v1.0.zip
ORIGINAL = "rom/game.sfc"     # the clean dump; rom.sha1 pins it
BUILT = "build/game_en.sfc"   # the playable patched image; stays in build/ for the user
ZIP_README = "README.md"      # the README that goes in the zip (filled in, like the repo's); {VERSION}, {BASE},
                              # {PATCHED} in it become the version and the original's and the build's size, CRC32, SHA-1
XDELTA = "xdelta3"            # for discs, NDS and images over 16 MiB: path from the repo root, or on PATH;
                              # "xdelta3" also finds fetch_emu.py's tools/xdelta3/xdelta3-<version>.exe
# Command lists run from the repo root; "{scripts}" becomes the skill's scripts/ folder. None = not filled in yet
# (fails); [] = this game has no such step (skipped, and said so).
STEPS = {
    "build": None,      # PY + ["build.py"]
    "tests": None,      # PY + ["tools/check.py"]
    "smoke": None,      # PY + ["{scripts}/emu.py", BUILT, "--out", "work/qa/release-smoke", "--route", "tools/routes/boot.txt", "--smoke"]
    "jp_left": None,    # PY + ["{scripts}/jp_left.py", BUILT, "--orig", ORIGINAL, "--tbl", "tbl/jp.tbl", "--known", "docs/jp_kept.txt"]
    "textcover": None,  # PY + ["{scripts}/textcover.py", "work/qa/cover", "build/strings.tsv", "--waive", "docs/text_unshown.tsv"]
    "boxes": None,      # PY + ["{scripts}/boxes.py", "build/text.tsv", "docs/boxes.tsv"]
    "debug_off": None,  # a command that exits 1 when the debug tool is compiled into BUILT
    "finalize": [],     # SNES: PY + ["{scripts}/bps.py", "snes-checksum", BUILT] (checksum in the release, not the build)
}
# ---- end of CONFIG ----


def run(name, scripts):
    cmd = STEPS[name]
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
    for m in mans:
        rec = Path(m + ".build")  # tybo's named a frozen copy of the tour ROM, so the gate passed every later build
        named = rec.exists() and (Path(m).parent / rec.read_text(encoding="utf-8").rstrip("\n").split("\t", 1)[-1]).resolve()
        if named and named != (ROOT / BUILT).resolve():
            return f"{os.path.relpath(rec, ROOT)} names {named.name}, not {BUILT}: re-run qa_gate.py init --build {BUILT}"
        if subprocess.run(PY + [f"{scripts}/qa_gate.py", "check", m, str(Path(m).parent / "verdicts")], cwd=ROOT).returncode:
            return f"qa_gate.py check fails on {os.path.relpath(m, ROOT)}"


def polish(_):
    p = ROOT / "docs/polish.md"
    left = re.findall(r"(?m)^\s*[-*]\s*\[ \].*$", p.read_text(encoding="utf-8")) if p.exists() else []
    return left and f"{len(left)} unticked in docs/polish.md, first: {left[0].strip()}"


def readme(scripts):
    sys.path.insert(0, os.path.join(scripts, "hooks"))
    from guard_bash import PLACEHOLDER
    for name in {"README.md", ZIP_README}:
        if not (ROOT / name).exists():
            return f"no {name}"
        left = sorted(set(PLACEHOLDER.findall((ROOT / name).read_text(encoding="utf-8"))))
        if left:
            return f"{name} still has template placeholders: {' '.join(f'<{x}>' for x in left[:8])}"


def patch_kind():
    orig, built = ROOT / ORIGINAL, ROOT / BUILT  # an expanded build (e.g. a GBA grown past 16 MiB) needs xdelta too
    big = max(orig.stat().st_size, built.stat().st_size) > 16 << 20
    return "xdelta" if orig.suffix.lower() in (".iso", ".bin", ".img", ".cso", ".nds") or big else "bps"


def xdelta():  # Windows resolves a relative exe against the caller's cwd, not ROOT
    local = [ROOT / XDELTA] + sorted((ROOT / "tools/xdelta3").glob("xdelta3*"))
    exe = next((str(p) for p in local if p.is_file()), None) or shutil.which(XDELTA)
    if not exe:
        sys.exit(f"release stopped at patch: no {XDELTA}: run fetch_emu.py xdelta3, or set XDELTA")
    return exe


def make_patch(scripts, out):
    orig, built = ROOT / ORIGINAL, ROOT / BUILT
    pins = (ROOT / "rom.sha1").read_text(encoding="utf-8").splitlines() if (ROOT / "rom.sha1").exists() else []
    want = next((l.split()[0].lower() for l in pins if l.strip() and not l.startswith("#")), None)  # skip the template's comment
    if want and hashlib.sha1(orig.read_bytes()).hexdigest() != want:
        return f"{ORIGINAL} is not the dump rom.sha1 pins"
    if patch_kind() == "bps":
        cmd = PY + [f"{scripts}/bps.py", "make", str(orig), str(built), str(out)]
    else:  # -B: by default xdelta only matches within 64 MB, and a disc patch came out 994 MB instead of 8 MB
        cmd = [xdelta(), "-f", "-e", "-9", "-B", str(max(orig.stat().st_size, 1 << 20)), "-s", str(orig), str(built), str(out)]
    return subprocess.run(cmd, cwd=ROOT).returncode and "patch tool failed"


def reapply(scripts, patch):
    with tempfile.TemporaryDirectory() as tmp:
        clean, out = Path(tmp, "clean" + Path(ORIGINAL).suffix), Path(tmp, "out")
        shutil.copy(ROOT / ORIGINAL, clean)
        if patch.suffix == ".bps":
            cmd = PY + [f"{scripts}/bps.py", "apply", str(clean), str(patch), str(out)]
        else:
            cmd = [xdelta(), "-f", "-d", "-B", str(max(clean.stat().st_size, 1 << 20)), "-s", str(clean), str(patch), str(out)]
        if subprocess.run(cmd, cwd=ROOT).returncode:
            return "applying the patch failed"
        if out.read_bytes() != (ROOT / BUILT).read_bytes():
            return "the patch applied to a clean original does not reproduce the build"


def make_zip(patch, zpath, version):
    """The README goes in with {VERSION}, {BASE} and {PATCHED} (size, CRC32, SHA-1) filled in: hand-typed values
    went stale (tybo's README gave the 4 MiB patched ROM as 2,097,152 bytes for three releases)."""
    def ids(p):
        data = (ROOT / p).read_bytes()
        return f"{len(data):,} bytes, CRC32 {zlib.crc32(data):08X}, SHA-1 {hashlib.sha1(data).hexdigest()}"
    text = (ROOT / ZIP_README).read_text(encoding="utf-8")
    text = text.replace("{VERSION}", version).replace("{BASE}", ids(ORIGINAL)).replace("{PATCHED}", ids(BUILT))
    mode = zipfile.ZIP_STORED if patch.suffix == ".xdelta" else zipfile.ZIP_DEFLATED  # xdelta is compressed already
    with zipfile.ZipFile(zpath, "w", mode) as z:
        z.write(patch, patch.name)
        z.writestr(Path(ZIP_README).name, text)
    print(f"{zpath.relative_to(ROOT).as_posix()}: {patch.name} + {Path(ZIP_README).name}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", required=True, help="X.Y, used in the file names")
    ap.add_argument("--force", action="store_true", help="overwrite this version's existing release files")
    ap.add_argument("--skip-tour", action="store_true", help="skip the qa_gate check, for iteration only: not a release")
    a = ap.parse_args(argv)
    out_dir = ROOT / "release"
    stem = f"{GAME}_v{a.version}"
    existing = [p for p in (out_dir / f"{stem}.{x}" for x in ("bps", "xdelta", "zip")) if p.exists()]
    if existing and not a.force:
        sys.exit(f"{', '.join(p.name for p in existing)} already exist: pick a new --version, or --force to overwrite")
    sys.path.insert(0, str(ROOT / "tools"))
    from skill import SCRIPTS
    scripts = SCRIPTS.replace("\\", "/")

    chain = [(n, lambda s, n=n: run(n, s)) for n in ("build", "tests", "smoke", "jp_left")]
    chain += [("qa_gate", tour)] if not a.skip_tour else []
    chain += [(n, lambda s, n=n: run(n, s)) for n in ("textcover", "boxes")]
    chain += [("polish", polish), ("readme", readme), ("debug_off", lambda s: run("debug_off", s)),
              ("finalize", lambda s: run("finalize", s))]
    for name, step in chain:
        print(f"== {name}", flush=True)
        err = step(scripts)
        if err:
            sys.exit(f"release stopped at {name}: {err}")

    out_dir.mkdir(exist_ok=True)
    patch = out_dir / f"{stem}.{patch_kind()}"
    for name, step in [("patch", lambda: make_patch(scripts, patch)), ("re-apply", lambda: reapply(scripts, patch))]:
        print(f"== {name}", flush=True)
        err = step()
        if err:
            sys.exit(f"release stopped at {name}: {err}")
    make_zip(patch, out_dir / f"{stem}.zip", a.version)
    if a.skip_tour:
        print("--skip-tour: the QA gate did not run, so this is not a release to ship")


if __name__ == "__main__":
    main()
