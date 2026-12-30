"""Visual-QA gate: every contact sheet in the QA tour gets a verdict from a read-only reviewer before release.

    python qa_gate.py init  work/qa/manifest.tsv work/qa/tour [more dirs..] [--glob "*sheet*.png"] [--build build/game.sfc]
    python qa_gate.py todo  work/qa/manifest.tsv work/qa/verdicts [--size 30] [--out-dir work/qa/chunks]
    python qa_gate.py check work/qa/manifest.tsv work/qa/verdicts [--polish docs/polish.md]
    python qa_gate.py scope work/qa/manifest.tsv
    python qa_gate.py waive work/qa/manifest.tsv "why this build needs no new tour"
    python qa_gate.py verdict REPORT.md work/qa/story/verdicts/<chapter>.tsv [--polish docs/polish.md]

init   adds every matching PNG under the dirs to the manifest, one "id<TAB>path<TAB>sha1<TAB>changed" line (id = path
       relative to the first dir, without extension), and re-hashes the sheets already in it. Re-run it after every
       tour: a sheet whose pixels changed gets a new "changed" time, and verdicts written before that no longer
       count. Unchanged sheets keep theirs. --build records the hash of the ROM the tour ran on (MANIFEST.build), and
       tags each sheet written after that ROM with its hash (a sheet older than the ROM keeps its old tag).
       Scoped re-tours: --text-src GLOB.. (the repo's text files) --export TEXT.tsv (the build's id,group,jp,en
       export) --cover DIR --strings STRINGS.tsv [--mask M] (the tour's textcover logs, one run dir per scene)
       [--ignore GLOB..] snapshot, per build, every git-tracked file's hash, each string's English and the strings
       each scene showed (MANIFEST.snap/<build>.json; the options are kept in MANIFEST.scope for later inits).
       --new-round first moves the verdicts dir beside the manifest to archive/verdicts-<time>/, so every sheet
       needs a fresh verdict. --exclude GLOB.. (path under the first dir, or file name: "sheet_*.png" "*/frames/*")
       leaves files out and drops them from the manifest; the globs are kept in MANIFEST.exclude for later inits.
scope  prints the scenes to re-tour for the current build, with the reason: with a snapshot of the build a sheet
       ran on, a change only to text files makes stale only the scenes that showed a changed string; any other
       tracked file changed (code, font, tables, graphics) makes every sheet stale. Without one, every sheet.
       A sheet with no verdict of its own passes as "carried" when its pixels (sha1) match a sheet that once got a
       current ok/fixed (MANIFEST.ok keeps those hashes; --new-round clears it): re-tours redraw most screens unchanged.
todo   lists the sheets with no current verdict, in chunks of --size: one chunk = one visual-QA subagent. Prints them,
       or with --out-dir writes one chunk_<round>_NNN.txt per chunk (id<TAB>path) and prints the file names. The count goes
       to stderr.
check  exit 1 unless every manifest id has a current verdict "ok" or "fixed", and no sheet changed since init; and,
       when init recorded a build, unless every sheet ran on that file's current hash or `scope` leaves it out.
       Sheets alone can't show this: with no new tour they stay unchanged, and their verdicts pass on a build nobody
       looked at.
       A verdict file is TSV "id<TAB>ok|issue|fixed<TAB>note"; every *.tsv under the verdicts dir is read, oldest file
       first, so a later line for the same id (a re-check after a fix) overrides an earlier "issue".
       --polish also fails while the polish file has an unticked "- [ ]" line.
verdict turns a reviewer's report into a verdict file: its "id<TAB>ok|issue<TAB>note" lines if it has any (visual
       QA), else one line for OUT's name from "### Assessment" (ok/Approved, issue/Needs fixes; any Critical or
       Important finding makes it issue), dated as the report: one written before the last change doesn't count. With --polish, appends each Minor finding as "- [ ] <finding>".
waive  accepts the current build without a new tour, for a hotfix whose scenes were re-checked some other way. The
       reason is recorded in MANIFEST.waive and holds for this exact build only.
Each visual-QA subagent writes its own verdicts/<chunk>.tsv with its file-write tool, so parallel reviewers never
share a file. references/emulator-qa.md §Visual QA has the dispatch; assets/visual-qa-brief.md is the brief.
"""
import argparse, fnmatch, glob, hashlib, json, os, re, shutil, subprocess, sys, time, uuid

import nostdin

GOOD = {"ok", "fixed"}


def sha1(path):
    if not os.path.exists(path):
        return "missing"
    h = hashlib.sha1()
    with open(path, "rb") as f:  # in chunks: a disc image can be over 1 GB
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def build_files(path):
    """The build's files: a .cue only names its tracks, so it reads the same for every build of the disc."""
    if not path.lower().endswith(".cue") or not os.path.exists(path):
        return [path]
    with open(path, encoding="utf-8", errors="replace") as f:
        tracks = re.findall(r'(?im)^\s*FILE\s+"?(.+?)"?\s+\w+\s*$', f.read())
    return [path] + [os.path.join(os.path.dirname(path), t) for t in tracks]


def build_sha1(path):
    """One hash per build: the file's own, or for a .cue that of its files' hashes."""
    all_ = [sha1(p) for p in build_files(path)]
    return all_[0] if len(all_) == 1 else hashlib.sha1("".join(all_).encode()).hexdigest()


def recorded_build(manifest):
    """(sha1, absolute path) from MANIFEST.build, or None. The path is stored relative to the manifest."""
    try:
        with open(manifest + ".build", encoding="utf-8") as f:
            digest, rel = f.read().rstrip("\n").split("\t", 1)
    except OSError:
        return None
    return digest, os.path.join(os.path.dirname(os.path.abspath(manifest)), rel)


IGNORE = ["docs/**", "work/**", "tests/**", "*.md", ".*/**"]  # tracked files that never reach the build


def scope_conf(manifest):
    try:
        with open(manifest + ".scope", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def git_root(manifest):
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=os.path.dirname(os.path.abspath(manifest)),
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def snapshot(manifest, conf):
    """{files: path -> sha1, text: id -> English, shown: scene -> [ids]} of the working tree now."""
    root = git_root(manifest)
    if root is None:
        return None
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True).stdout.decode("utf-8")
    ignore = conf.get("ignore") or IGNORE
    files = {f: sha1(os.path.join(root, f)) for f in out.split("\0")
             if f and not any(fnmatch.fnmatch(f, g) for g in ignore)}
    text, shown = {}, {}
    exp = conf.get("export") and os.path.join(root, conf["export"])
    if exp and os.path.exists(exp):
        with open(exp, encoding="utf-8-sig") as f:
            head = f.readline().rstrip("\n").split("\t")
            col = head.index("en") if "en" in head else None
            for line in f:
                r = line.rstrip("\n").split("\t")
                if r[0]:
                    text[r[0]] = r[col] if col is not None and col < len(r) else "\t".join(r[1:])
    cover, strings = (conf.get(k) and os.path.join(root, conf[k]) for k in ("cover", "strings"))
    if cover and strings and os.path.exists(strings):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import textcover
        mask = int(str(conf.get("mask") or "0xFFFFFFFF"), 0)
        for run, ids in textcover.shown(cover, textcover.load(strings, mask), mask).items():
            scene = os.path.relpath(run, cover).replace("\\", "/").split("/")[0]
            shown[scene] = sorted(set(shown.get(scene, [])) | ids)
    return {"files": files, "text": text, "shown": shown}


def text_src(conf, path):
    return any(fnmatch.fnmatch(path, g) for g in conf.get("text_src") or [])


def stale_sheets(manifest, m=None):
    """id -> why its sheet doesn't show the current build (none: every sheet does, or no build recorded)."""
    rec = recorded_build(manifest)
    if rec is None:
        return {}
    digest, path = rec
    now = build_sha1(path)
    m = m or read_manifest(manifest)
    old = {i: r[3] or digest for i, r in m.items() if (r[3] or digest) != now}
    if not old:
        return {}
    try:
        with open(manifest + ".waive", encoding="utf-8") as f:
            waived, reason = f.read().rstrip("\n").split("\t", 1)
    except (OSError, ValueError):
        waived, reason = "", ""
    if waived == now and reason.strip():
        print(f"WAIVED      build {now[:8]} has no tour: {reason}")
        return {}
    conf, live, why, unseen, snaps = scope_conf(manifest), None, {}, set(), {}
    for tag in set(old.values()):
        try:
            with open(os.path.join(manifest + ".snap", tag + ".json"), encoding="utf-8") as f:
                snap = json.load(f)
        except (OSError, ValueError):
            snap = None
        if snap is not None and conf is not None and live is None:
            live = snapshot(manifest, conf) or {}
        if not snap or not live:
            why[tag] = (None, f"ran on build {tag[:8]}, {path} is now {now[:8]} (no snapshot to scope by)")
            continue
        a, b = snap["files"], live["files"]
        diff = [f for f in set(a) | set(b) if a.get(f) != b.get(f)]
        # text files changed but no export to tell which strings: no scoping
        code = sorted(f for f in diff if not text_src(conf, f) or not (snap["text"] and live["text"]))
        if code:
            why[tag] = (None, f"build {tag[:8]} -> {now[:8]} changed non-text files: {', '.join(code[:4])}")
            continue
        ids = {i for i in set(snap["text"]) | set(live["text"]) if snap["text"].get(i) != live["text"].get(i)}
        hit = {s: sorted(ids & set(v)) for s, v in snap["shown"].items() if ids & set(v)}
        unseen |= ids - {i for v in hit.values() for i in v}
        why[tag] = (hit, f"build {tag[:8]} -> {now[:8]} changed text it showed")
        snaps[tag] = snap
    if unseen:
        print(f"warning: {len(unseen)} changed strings no toured scene showed (textcover.py covers them): "
              + ", ".join(sorted(unseen)[:8]))
    out = {}
    for i, tag in old.items():
        hit, msg = why[tag]
        scene = i.split("/")[0]
        if hit is None:
            out[i] = msg
        elif scene not in snaps[tag]["shown"] and (hit or unseen):
            out[i] = f"{msg}, and no text log for {scene} tells which"
        elif scene in hit:
            out[i] = f"{msg}: {', '.join(hit[scene][:4])}"
    return out


def waive(manifest, reason):
    rec = recorded_build(manifest)
    if rec is None or not reason.strip():
        print("waive needs a reason and a manifest whose init recorded --build")
        return 1
    now = build_sha1(rec[1])
    with open(manifest + ".waive", "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{now}\t{reason.strip()}\n")
    print(f"waived for build {now[:8]}")
    return 0


def read_manifest(path):
    """id -> [path, sha1, changed, build it ran on]; older manifests read with no hash, changed 0, no build."""
    if not os.path.exists(path):
        return {}
    out = {}
    for line in open(path, encoding="utf-8"):
        r = line.rstrip("\n").split("\t")
        if len(r) >= 2 and r[0]:
            out[r[0]] = [r[1], r[2] if len(r) > 2 else "", float(r[3]) if len(r) > 3 else 0.0, r[4] if len(r) > 4 else ""]
    return out


def read_verdicts(vdir):
    """id -> (verdict, note, file, file mtime); files read oldest first, so later lines win.
    Each file's first-seen mtime is kept in vdir/.mtimes (by path and content): a copy or clone of work/qa resets
    mtimes, which reordered yggdra's verdicts (4 fixed sheets read as issues) and made old verdicts look current."""
    seen_path, seen = os.path.join(vdir, ".mtimes"), {}
    if os.path.exists(seen_path):
        for line in open(seen_path, encoding="utf-8"):
            r = line.rstrip("\n").split("\t")
            if len(r) == 3 and r[2]:  # a row cut by a gate run at the same moment: that file's own time counts again
                seen[r[0]] = (r[1], float(r[2]))
    times = {}
    for f in glob.glob(os.path.join(vdir, "**", "*.tsv"), recursive=True):
        name, digest = os.path.relpath(f, vdir).replace("\\", "/"), sha1(f)
        old = seen.get(name)
        times[f] = old[1] if old and old[0] == digest else os.path.getmtime(f)
        seen[name] = (digest, times[f])
    if times:
        with open(seen_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.writelines(f"{n}\t{d}\t{t!r}\n" for n, (d, t) in sorted(seen.items()))
    out = {}
    for f in sorted(times, key=lambda f: (times[f], f)):
        mt = times[f]
        for n, line in enumerate(open(f, encoding="utf-8-sig"), 1):
            r = [c.strip() for c in line.rstrip("\n").split("\t")]
            if len(r) < 2 or not r[0] or r[0].startswith("#"):
                continue
            out[r[0]] = (r[1].lower(), r[2] if len(r) > 2 else "", f"{f}:{n}", mt)
    return out


def forget_time(path):
    """A re-review with the same words is a new verdict: drop the first-seen time read_verdicts keeps for its file."""
    path = os.path.abspath(path)
    d = os.path.dirname(path)
    for _ in range(3):  # the verdict dir itself, or a subfolder of it
        seen = os.path.join(d, ".mtimes")
        if os.path.exists(seen):
            name = os.path.relpath(path, d).replace("\\", "/")
            lines = open(seen, encoding="utf-8").readlines()
            with open(seen, "w", encoding="utf-8", newline="\n") as f:
                f.writelines(x for x in lines if x.split("\t")[0] != name)
            return
        d = os.path.dirname(d)


def init(manifest, dirs, pattern, build=None, scope=None, new_round=False, exclude=()):
    vdir = os.path.join(os.path.dirname(os.path.abspath(manifest)), "verdicts")
    if new_round and os.path.isdir(vdir):
        dest = os.path.join(os.path.dirname(vdir), "archive", "verdicts-" + time.strftime("%Y%m%d-%H%M%S"))
        shutil.move(vdir, dest)
        if os.path.exists(manifest + ".ok"):
            shutil.move(manifest + ".ok", os.path.join(dest, "manifest.ok"))
        print(f"new round: old verdicts moved to {dest}")
    known = read_manifest(manifest)
    base, now = dirs[0], time.time()
    new = changed = 0
    xfile = manifest + ".exclude"  # kept, so a later init without --exclude doesn't add them back
    exclude = sorted(set(exclude) | set(open(xfile, encoding="utf-8").read().split() if os.path.exists(xfile) else ()))
    if exclude:
        os.makedirs(os.path.dirname(manifest) or ".", exist_ok=True)
        with open(xfile, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(exclude) + "\n")
    skip = lambda rel: any(fnmatch.fnmatch(rel, x) or fnmatch.fnmatch(rel.rsplit("/", 1)[-1], x) for x in exclude)
    for i in [i for i, row in known.items() if skip(i + os.path.splitext(row[0])[1])]:
        del known[i]
        print(f"--exclude: dropped {i}")
    for i in [i for i, row in known.items() if not os.path.exists(row[0])]:   # a rerun wrote fewer pages
        del known[i]
        print(f"gone: dropped {i}")
    for d in dirs:
        for p in sorted(glob.glob(os.path.join(d, "**", pattern), recursive=True)):
            i = os.path.splitext(os.path.relpath(p, base))[0].replace("\\", "/")
            if skip(i + os.path.splitext(p)[1]):
                continue
            if i not in known:
                known[i] = [p, "", 0.0, ""]
                new += 1
    if build and not os.path.exists(build):
        print(f"--build: {build} does not exist")
        return 1
    prev = (recorded_build(manifest) or ("",))[0]
    bh, bt = (build_sha1(build), max(map(os.path.getmtime, filter(os.path.exists, build_files(build))))) if build else ("", 0)
    for i, row in known.items():
        h = sha1(row[0])
        if h != row[1]:
            changed += bool(row[1])  # a first hash (new sheet, old manifest) is not a change
            row[1:3] = [h, now]
        if build:  # a sheet written after the build ran on it; an older one keeps the build it ran on
            row[3] = bh if os.path.exists(row[0]) and os.path.getmtime(row[0]) >= bt else row[3] or prev or bh
    os.makedirs(os.path.dirname(manifest) or ".", exist_ok=True)
    with open(manifest, "w", encoding="utf-8", newline="\n") as f:
        for i, (p, h, t, b) in known.items():
            f.write(f"{i}\t{p}\t{h}\t{t!r}".replace("\\", "/") + (f"\t{b}" if b else "") + "\n")  # readable on any OS
    if build:
        rel = os.path.relpath(os.path.abspath(build), os.path.dirname(os.path.abspath(manifest))).replace("\\", "/")
        with open(manifest + ".build", "w", encoding="utf-8", newline="\n") as f:
            f.write(f"{bh}\t{rel}\n")
        conf = scope or scope_conf(manifest)
        if scope:
            with open(manifest + ".scope", "w", encoding="utf-8", newline="\n") as f:
                json.dump(scope, f, indent=1)
        snap = conf and snapshot(manifest, conf)
        if snap:
            os.makedirs(manifest + ".snap", exist_ok=True)
            with open(os.path.join(manifest + ".snap", bh + ".json"), "w", encoding="utf-8", newline="\n") as f:
                json.dump(snap, f)
    print(f"{new} sheets added, {changed} changed since their verdicts, {len(known)} in manifest")
    have = {os.path.normcase(os.path.abspath(row[0])) for row in known.values()}
    left = [f for d in dirs for f in glob.glob(os.path.join(d, "**", "*.png"), recursive=True)
            if os.path.normcase(os.path.abspath(f)) not in have and not skip(os.path.relpath(f, base).replace(os.sep, "/"))
            and not re.fullmatch(r"([fm]\d{5,}|final)\.png", os.path.basename(f))]  # emu.py's own frames
    if left or not known:
        print(f"warning: {len(left)} PNGs match neither --glob {pattern!r} nor --exclude, so nobody will review them"
              + (f" (first: {left[0]}); pass --glob \"*.png\"" if left else ""))
    return 0


def passed_hashes(manifest, m, v, current):
    """Sheet hashes that ever got a current ok/fixed, kept in MANIFEST.ok: the same pixels need no second look
    (a re-tour that redraws an unchanged screen, a scene shot twice). Every project had built this by hand."""
    path, ok = manifest + ".ok", set()
    if os.path.exists(path):
        ok = set(open(path, encoding="utf-8").read().split())
    new = {m[i][1] for i in m if current(i) and v[i][0] in GOOD and m[i][1] not in ("", "missing")} - ok
    if new:
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.writelines(h + "\n" for h in sorted(new))
    return ok | new


def problems(manifest, vdir):
    """manifest, ids with no current verdict, (id, verdict) not ok, ids whose sheet changed after init, ids carried.
    A sheet with no verdict of its own is carried (passes) when its pixels match a sheet that passed."""
    m, v = read_manifest(manifest), read_verdicts(vdir)
    current = lambda i: i in v and v[i][3] >= m[i][2]
    ok = passed_hashes(manifest, m, v, current)
    carried = [i for i in m if not current(i) and m[i][1] in ok]
    missing = [i for i in m if not current(i) and i not in carried]
    bad = [(i, v[i]) for i in m if current(i) and v[i][0] not in GOOD]
    moved = [i for i in m if m[i][1] and sha1(m[i][0]) != m[i][1]]
    return m, missing, bad, moved, carried


def todo(manifest, vdir, size, out_dir=None):
    m, missing, _, moved, carried = problems(manifest, vdir)
    if carried:
        print(f"{len(carried)} sheets carried: same pixels as a sheet that passed", file=sys.stderr)
    chunks = [missing[k:k + size] for k in range(0, len(missing), size)]
    round_id = uuid.uuid4().hex[:12]
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    for n, part in enumerate(chunks):
        if out_dir:
            path = os.path.join(out_dir, f"chunk_{round_id}_{n:03d}.txt").replace("\\", "/")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write("".join(f"{i}\t{m[i][0]}\n".replace("\\", "/") for i in part))
            print(path)
        else:
            print(f"# chunk {n:03d}")
            for i in part:
                print(f"{i}\t{m[i][0]}")
    print(f"{len(missing)} of {len(m)} sheets without a current verdict", file=sys.stderr)
    if moved:
        print(f"warning: {len(moved)} sheets changed since init; re-run init first", file=sys.stderr)
    return 0


def check(manifest, vdir, polish=None):
    m, missing, bad, moved, carried = problems(manifest, vdir)
    if not m:
        print("manifest empty: run init after the QA tour")
        return 1
    open_ = []
    if polish and os.path.exists(polish):
        open_ = [(n, line.strip()) for n, line in enumerate(open(polish, encoding="utf-8-sig"), 1)
                 if line.lstrip().startswith("- [ ]")]
    elif polish:
        print(f"no {polish}: no Minor findings recorded")
    for n, line in open_[:50]:
        print(f"UNTICKED    {polish}:{n}  {line}")
    for i in moved[:50]:
        print(f"CHANGED     {i}  {m[i][0]}  (sheet differs from init: re-run init, then review it)")
    old = read_verdicts(vdir) if missing else {}
    for i in missing[:50]:
        print(f"NO VERDICT  {i}  {m[i][0]}" + ("  (changed after its last review: review it again)" if i in old else ""))
    for i, (verdict, note, where, _) in bad:
        print(f"{verdict.upper():10s}  {i}  {note}  ({where})")
    stale = stale_sheets(manifest, m)
    for i, why in list(stale.items())[:50]:
        print(f"STALE       {i}  {why}")
    print(f"{len(m)} sheets: {len(missing)} without a current verdict ({len(carried)} more carried: same pixels as a "
          f"sheet that passed), {len(bad)} not ok, {len(moved)} changed since init, "
          f"{len(stale)} stale" + (f", {len(open_)} polish lines unticked" if polish else ""))
    if stale:
        print(f"re-tour the scenes `qa_gate.py scope {manifest}` lists, then init --build; "
              f'for a hotfix re-checked some other way: qa_gate.py waive {manifest} "<reason>"')
    return 1 if missing or bad or moved or stale or open_ else 0


def verdict(report, out, polish=None):
    """Reviewer report -> verdict file (and its Minor findings -> the polish file); see the module doc."""
    text = open(report, encoding="utf-8-sig").read()
    rows = [line.strip() for line in text.splitlines() if re.match(r"\S+\t(ok|issue|fixed)\t", line.strip() + "\t")]
    sections, cur, cur_name, none = {}, None, "", set()
    for line in text.splitlines():
        if h := re.match(r"#{2,4}\s*(\w+)", line):
            cur_name = h[1].lower()
            cur = sections.setdefault(cur_name, [])
        elif cur is not None and line.strip():
            item = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", line).strip()
            if not cur and re.match(r"(?i)[\W_]*none\b(?! of\b| but\b)", item):
                none.add(cur_name)  # "None. All callbacks hold:" and the praise under it is an empty section
            elif not re.fullmatch(r"(?i)\(?(none|n/a|-)\.?\)?", item):
                cur.append(item)
    if not rows:
        said = re.sub(r"[`*]", "", (sections.get("assessment") or [""])[0])
        m = re.match(r"(?i)\s*(ok|approved|issue|needs fixes)\b\W*(.*)", said)
        if not m:
            print(f"{report}: no ### Assessment starting with ok/issue (or Approved/Needs fixes); nothing written")
            return 1
        v = "ok" if m[1].lower() in ("ok", "approved") else "issue"
        if any(sections.get(k) and k not in none for k in ("critical", "important")):
            v = "issue"
        rows = [f"{os.path.splitext(os.path.basename(out))[0]}\t{v}\t{m[2].strip()}"]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    os.utime(out, (os.path.getmtime(report),) * 2)  # a report from before the last change read other text: no verdict on it
    forget_time(out)
    minors = sections.get("minor", [])
    if polish:
        old = open(polish, encoding="utf-8").read() if os.path.exists(polish) else ""
        add = [m for m in dict.fromkeys(minors) if f"] {m}\n" not in old]
        with open(polish, "a", encoding="utf-8", newline="\n") as f:
            f.write(("\n" if old and not old.endswith("\n") else "") + "".join(f"- [ ] {m}\n" for m in add))
    print(f"{out}: {len(rows)} verdicts ({', '.join(r.split(chr(9))[1] for r in rows[:5])}), {len(minors)} Minor"
          + (f" -> {polish}" if polish else ""))
    return 0


def scope(manifest):
    scenes = {}
    for i, why in stale_sheets(manifest).items():
        scenes.setdefault(i.split("/")[0], why)
    for s, why in sorted(scenes.items()):
        print(f"{s}\t{why}")
    print(f"{len(scenes)} scenes to re-tour", file=sys.stderr)
    return 0


def _selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        tour, vd, man = os.path.join(d, "tour"), os.path.join(d, "verdicts"), os.path.join(d, "manifest.tsv")
        os.makedirs(os.path.join(tour, "s01"))
        os.makedirs(vd)

        def put(name, data, stamp=None):
            open(name, "wb" if isinstance(data, bytes) else "w").write(data)
            if stamp:
                os.utime(name, (stamp, stamp))
        for n in ("s01/sheet", "s02_sheet"):
            put(os.path.join(tour, n + ".png"), b"a")
        assert init(man, [tour], "*sheet*.png") == 0 and init(man, [tour], "*sheet*.png") == 0
        assert sorted(read_manifest(man)) == ["s01/sheet", "s02_sheet"]
        assert check(man, vd) == 1
        t = time.time()
        put(os.path.join(vd, "c000.tsv"), "s01/sheet\tok\t\ns02_sheet\tissue\toverflow\n", t)
        assert check(man, vd) == 1
        put(os.path.join(vd, "recheck.tsv"), "s02_sheet\tfixed\tre-wrapped\n", t)
        assert check(man, vd) == 0
        put(os.path.join(tour, "s01/sheet.png"), b"b")  # a new tour changed one sheet
        assert check(man, vd) == 1  # changed since init
        init(man, [tour], "*sheet*.png")
        assert problems(man, vd)[1] == ["s01/sheet"]  # its old verdict no longer counts; s02's still does
        todo(man, vd, 30, os.path.join(d, "chunks"))
        chunks = glob.glob(os.path.join(d, "chunks", "chunk_*.txt"))
        assert len(chunks) == 1 and open(chunks[0]).read().startswith("s01/sheet\t")
        todo(man, vd, 30, os.path.join(d, "chunks"))
        assert len(glob.glob(os.path.join(d, "chunks", "chunk_*.txt"))) == 2
        put(os.path.join(vd, "c001.tsv"), "s01/sheet\tok\t\n", time.time() + 30)
        assert check(man, vd) == 0
        os.makedirs(os.path.join(tour, "s04"))  # a re-tour into a new dir: same pixels as s01 pass, a new screen doesn't
        put(os.path.join(tour, "s04", "sheet.png"), b"b")
        put(os.path.join(tour, "s05_sheet.png"), b"new screen")
        init(man, [tour], "*sheet*.png")
        _, missing, _, _, carried = problems(man, vd)
        assert carried == ["s04/sheet"] and missing == ["s05_sheet"], (carried, missing)
        put(os.path.join(vd, "c002.tsv"), "s04/sheet\tissue\tseen again: clipped\ns05_sheet\tok\t\n", time.time() + 40)
        assert check(man, vd) == 1  # its own issue verdict wins over the carry
        put(os.path.join(vd, "c003.tsv"), "s04/sheet\tok\t\n", time.time() + 50)
        assert check(man, vd) == 0
        for n in ("s04/sheet", "s05_sheet"):
            os.remove(os.path.join(tour, n + ".png"))
        init(man, [tour], "*sheet*.png")
        rom = os.path.join(d, "game.sfc")  # a rebuild with no new tour: every sheet unchanged, so only the hash tells
        put(rom, b"build 1")
        assert waive(man, "no build recorded") == 1
        assert init(man, [tour], "*sheet*.png", rom) == 0 and check(man, vd) == 0
        put(rom, b"build 2")
        assert check(man, vd) == 1
        assert waive(man, "  ") == 1 and check(man, vd) == 1
        assert waive(man, "text-only hotfix, route re-checked") == 0 and check(man, vd) == 0
        put(rom, b"build 3")
        assert check(man, vd) == 1  # a waiver holds for one build
        put(rom, b"build 1")
        assert check(man, vd) == 0  # a rebuild from the same source passes
        os.remove(rom)
        assert check(man, vd) == 1
        put(os.path.join(tour, "sheet_2.png"), b"page 2")  # tybo: --glob "*.png" took sheet pages and frame dirs
        os.makedirs(os.path.join(tour, "s01", "frames"))
        put(os.path.join(tour, "s01", "frames", "f000001.png"), b"f")
        init(man, [tour], "*.png")
        assert "s01/frames/f000001" in read_manifest(man)
        init(man, [tour], "*.png", exclude=["sheet_*.png", "*/frames/*"])
        init(man, [tour], "*.png")
        assert sorted(read_manifest(man)) == ["s01/sheet", "s02_sheet"]
        ch, rep, vf = os.path.join(d, "story"), os.path.join(d, "r.md"), os.path.join(d, "sv", "ch1.tsv")
        os.makedirs(ch)
        put(os.path.join(ch, "ch1.txt"), b"one")
        good = "### Critical\nNone. The callbacks hold:\n- the bell\n### Minor\nNone.\n### Assessment\nok\n"
        sman = os.path.join(d, "s.tsv")
        init(sman, [ch], "*.txt")
        put(rep, good)
        assert verdict(rep, vf) == 0 and check(sman, os.path.dirname(vf)) == 0
        put(os.path.join(ch, "ch1.txt"), b"two")
        time.sleep(0.05)
        init(sman, [ch], "*.txt")
        assert check(sman, os.path.dirname(vf)) == 1  # the old verdict does not cover the new text
        put(vf, open(vf, "rb").read())
        assert check(sman, os.path.dirname(vf)) == 1  # nor does a copy of it
        assert verdict(rep, vf) == 0 and check(sman, os.path.dirname(vf)) == 1  # nor the old report recorded again
        time.sleep(0.05)
        put(rep, good)
        assert verdict(rep, vf) == 0 and check(sman, os.path.dirname(vf)) == 0  # a re-review in the same words does
        for bad in ("None of the callbacks survive.", "1. ch1:4 wrong speaker"):
            time.sleep(0.05)
            put(rep, f"### Critical\n{bad}\n### Assessment\nok\n")
            assert verdict(rep, vf) == 0 and check(sman, os.path.dirname(vf)) == 1
        import contextlib, io
        put(os.path.join(tour, "menu.png"), b"menu")
        for args, want in (({}, True), ({"exclude": ["menu.png"]}, False)):
            with contextlib.redirect_stdout(io.StringIO()) as o:
                init(os.path.join(d, "g.tsv"), [tour], "*sheet*.png", **args)
            assert ("nobody will review" in o.getvalue()) == want, o.getvalue()
    _selftest_scope()
    print("selftest ok")


def _selftest_scope():
    """A text change re-tours only the scenes that showed it; a code change re-tours all."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        def put(rel, data, ahead=0):
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w", newline="\n").write(data)
            t = time.time() + ahead
            os.utime(p, (t, t))
        git = lambda *a: subprocess.run(["git", *a], cwd=d, capture_output=True, check=True)
        git("init", "-q")
        put("tools/insert.py", "v1")
        put("script/a.json", "A one\nB two")
        put(".gitignore", "build/\nwork/\n")
        git("add", "-A")
        put("build/text.tsv", "id\tgroup\tjp\ten\nA\tdlg\tx\tone\nB\tdlg\ty\ttwo\n")
        put("build/strings.tsv", "A\t100\nB\t200\n")
        put("build/game.bin", "rom 1")
        put("work/qa/cover/s01/log.txt", "TEXT 100\n", 1)
        put("work/qa/cover/s02/log.txt", "TEXT 200\n", 1)
        for s in ("s01", "s02"):
            put(f"work/qa/tour/{s}/sheet.png", s, 1)
        man, vd = os.path.join(d, "work/qa/manifest.tsv"), os.path.join(d, "work/qa/verdicts")
        rel = lambda p: os.path.join(d, p)
        args = ["init", man, rel("work/qa/tour"), "--build", rel("build/game.bin"), "--text-src", "script/**",
                "--export", rel("build/text.tsv"), "--cover", rel("work/qa/cover"), "--strings", rel("build/strings.tsv")]
        assert main(args) == 0
        put("work/qa/verdicts/c0.tsv", "s01/sheet\tok\t\ns02/sheet\tok\t\n", 2)
        assert check(man, vd) == 0
        put("script/a.json", "A uno\nB two")  # text change, shown only by s01
        put("build/text.tsv", "id\tgroup\tjp\ten\nA\tdlg\tx\tuno\nB\tdlg\ty\ttwo\n")
        put("build/game.bin", "rom 2", 3)
        assert sorted(stale_sheets(man)) == ["s01/sheet"]
        assert check(man, vd) == 1
        put("work/qa/tour/s01/sheet.png", "s01 new", 4)  # re-tour s01 only
        put("work/qa/cover/s01/log.txt", "TEXT 100\n", 4)
        assert main(args[:5]) == 0  # options come back from MANIFEST.scope
        assert read_manifest(man)["s02/sheet"][3] != read_manifest(man)["s01/sheet"][3]
        put("work/qa/verdicts/c1.tsv", "s01/sheet\tok\t\n", 5)
        assert check(man, vd) == 0  # s02 ran on rom 1, but nothing it showed changed
        put("tools/insert.py", "v2")  # code change: every sheet that didn't run on it is stale
        put("build/game.bin", "rom 3", 6)
        assert sorted(stale_sheets(man)) == ["s01/sheet", "s02/sheet"]
        put("tools/insert.py", "v1")
        put("work/qa/tour/s03/sheet.png", "s03", 7)  # a scene with no text log
        put("build/game.bin", "rom 2", 6)
        assert main(args[:5]) == 0
        put("build/game.bin", "rom 4", 8)
        put("build/text.tsv", "id\tgroup\tjp\ten\nA\tdlg\tx\tuno\nB\tdlg\ty\tdos\n")
        put("script/a.json", "A uno\nB dos")
        assert sorted(stale_sheets(man)) == ["s02/sheet", "s03/sheet"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["init", "todo", "check", "scope", "waive", "verdict"])
    ap.add_argument("manifest", help="verdict: the reviewer's report")
    ap.add_argument("paths", nargs="*",
                    help="init: tour dirs; todo/check: the verdicts dir; waive: the reason; verdict: the verdict file")
    ap.add_argument("--polish", help="check: fail on unticked lines; verdict: append Minor findings (docs/polish.md)")
    ap.add_argument("--new-round", action="store_true", help="init: archive the verdicts dir beside the manifest")
    ap.add_argument("--glob", default="*sheet*.png")
    ap.add_argument("--exclude", nargs="+", help="init: globs (path under the first dir, or file name) to leave out")
    ap.add_argument("--size", type=int, default=30)
    ap.add_argument("--out-dir", help="todo: write unique chunk_<round>_NNN.txt files containing id<TAB>path")
    ap.add_argument("--build", help="init: the ROM or disc image the tour ran on")
    ap.add_argument("--text-src", nargs="+", help="init: globs of the repo's text files (scoped re-tours)")
    ap.add_argument("--export", help="init: the build's text export, TSV with a header holding id and en")
    ap.add_argument("--cover", help="init: the tour's textcover log dir, one run dir per scene")
    ap.add_argument("--strings", help="init: the build's id<TAB>hex address table (textcover.py)")
    ap.add_argument("--mask", help="init: address mask for --cover, e.g. 0x7FFFFF")
    ap.add_argument("--ignore", nargs="+", help=f"init: tracked files that never reach the build (default {IGNORE})")
    a = ap.parse_args(argv)
    if a.cmd != "scope" and not a.paths:
        ap.error(f"{a.cmd} needs paths")
    if a.cmd == "init":
        conf = {k: getattr(a, k) for k in ("text_src", "export", "cover", "strings", "mask", "ignore")}
        os.makedirs(os.path.dirname(os.path.abspath(a.manifest)), exist_ok=True)   # git_root runs git in it
        root = git_root(a.manifest) or os.getcwd()  # stored relative to the repo, read back from there
        for k in ("export", "cover", "strings"):
            conf[k] = conf[k] and os.path.relpath(os.path.abspath(conf[k]), root).replace("\\", "/")
        return init(a.manifest, a.paths, a.glob, a.build, conf if any(conf.values()) else None, a.new_round,
                    a.exclude or ())
    if a.cmd == "scope":
        return scope(a.manifest)
    if a.cmd == "waive":
        return waive(a.manifest, " ".join(a.paths))
    if a.cmd == "todo":
        return todo(a.manifest, a.paths[0], a.size, a.out_dir)
    if a.cmd == "verdict":
        return verdict(a.manifest, a.paths[0], a.polish)
    return check(a.manifest, a.paths[0], a.polish)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--selftest"]:
        _selftest()
    else:
        sys.exit(main())
