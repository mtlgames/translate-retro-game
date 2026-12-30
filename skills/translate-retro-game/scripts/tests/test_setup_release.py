"""setup_repo.py, doctor.py, clean.py and assets/release.py on throwaway git repos; no network, no emulator."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
import clean
import doctor
import qa_gate
import setup_repo

AGENTS = """# Game
- Build:    `python -X utf8 build.py`
- Check:    `python -X utf8 -m pytest -q`
- Smoke:    `python -X utf8 smoke.py`
- Release:  `python -X utf8 tools/release.py --version 1.0`
"""


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        try:
            rc = fn(*a, **kw)
        except SystemExit as e:
            rc = e.code
    return rc, out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "user.email", "t@t")
        (self.repo / "rom").mkdir()
        (self.repo / "rom/game.sfc").write_bytes(bytes(range(256)) * 4)


class SetupDoctor(Base):
    def test_a_cue_pins_every_track(self):
        # hyper-crazy-climber (18 tracks), kyuutenkai (24), psychometrer-eiji: the other tracks' lines were added by hand
        for n in ("t1.bin", "t2.bin"):
            (self.repo / "rom" / n).write_bytes(n.encode())
        (self.repo / "rom/d.cue").write_text('FILE "t1.bin" BINARY\n  TRACK 01 MODE2/2352\nFILE "t2.bin" BINARY\n  TRACK 02 AUDIO\n')
        quiet(setup_repo.setup, self.repo, rom="rom/d.cue")
        self.assertEqual([l.split("  ")[1] for l in (self.repo / "rom.sha1").read_text().splitlines()],
                         ["rom/d.cue", "rom/t1.bin", "rom/t2.bin"])
        self.assertEqual(doctor.rom_sha1(self.repo), (True, "dump matches rom.sha1"))

    def test_setup_is_idempotent_and_doctor_passes(self):
        (self.repo / ".gitignore").write_text("notes/\n__pycache__/\n")
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude/settings.json").write_text(json.dumps(
            {"enabledPlugins": {"x": True}, "permissions": {"deny": ["Bash(rm:*)"]}, "env": {"PYTHONUTF8": "0"}}))
        args = dict(check="python -X utf8 -m pytest -q tests", rom="rom/game.sfc", claude=True, hooks=True,
                    skill_path=str(SKILL))
        _, out = quiet(setup_repo.setup, self.repo, **args)
        self.assertIn("core.hooksPath", out)
        self.assertEqual(quiet(setup_repo.setup, self.repo, **args)[1].strip(), "no changes: already set up")

        hook = (self.repo / "tools/hooks/pre-commit").read_text()
        self.assertIn("CHECK='python -X utf8 -m pytest -q tests'\n", hook)
        self.assertNotIn("\r", hook)
        ignore = (self.repo / ".gitignore").read_text().splitlines()
        self.assertEqual(ignore[0], "notes/")
        self.assertLess(ignore.index("tools/*/"), ignore.index("!tools/hooks/"))
        self.assertIn("*.sfc binary", (self.repo / ".gitattributes").read_text())
        self.assertTrue((self.repo / "rom.sha1").read_text().endswith("  rom/game.sfc\n"))
        s = json.loads((self.repo / ".claude/settings.json").read_text())
        self.assertEqual(s["enabledPlugins"], {"x": True})
        self.assertEqual(s["env"]["PYTHONUTF8"], "0")  # the repo's own value wins
        self.assertEqual(s["permissions"]["deny"], ["Bash(rm:*)", "WebFetch(domain:tcrf.net)"])
        guard = s["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertEqual(guard, f'python "{SKILL.as_posix()}/scripts/hooks/guard_bash.py"')
        tsv = s["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
        self.assertEqual(tsv, f'python "{SKILL.as_posix()}/scripts/hooks/tsv_cols.py"')

        # source the skill says to commit; three projects' zip README and two hooks' asm were never committed
        ignored = subprocess.run(["git", "-C", str(self.repo), "check-ignore", "docs/release/README.md", "tools/asm/x.asm",
                                  "tools/emu-config/s.json", "release/x.zip", "tools/mesen/a.exe"], capture_output=True, text=True)
        self.assertEqual(ignored.stdout.split(), ["release/x.zip", "tools/mesen/a.exe"])

        # status.json checks run from any shell through tools/skill.py, with the script's own exit code
        (self.repo / "tools").mkdir(exist_ok=True)
        shutil.copy(SKILL / "assets/skill.py", self.repo / "tools/skill.py")
        self.assertNotIn("$SKILL", (SKILL / "assets/status.json").read_text(encoding="utf-8"))
        for args, want in ("qa_gate.py --selftest", 0), ("qa_gate.py check no.tsv no", 1), ("nosuch.py", 2):
            rc = subprocess.run(f"{sys.executable} tools/skill.py {args}", shell=True, cwd=self.repo, capture_output=True,
                                env={**os.environ, "TRANSLATE_SKILL": str(SKILL)}).returncode
            self.assertEqual(rc, want, args)

        # a check run without --check keeps the repo's CHECK
        quiet(setup_repo.setup, self.repo)
        self.assertIn("pytest -q tests'", (self.repo / "tools/hooks/pre-commit").read_text())

        rc, out = quiet(doctor.doctor, self.repo)
        self.assertEqual(rc, 1)  # nothing committed, no instructions file
        self.assertIn("FAIL  hook committed", out)
        self.assertIn("FAIL  instructions", out)

        (self.repo / "AGENTS.md").write_text(AGENTS)
        (self.repo / "tests").mkdir()
        (self.repo / "tests/test_ok.py").write_text("def test_ok():\n    pass\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "setup")  # the temp repo's hook would run pytest here
        with mock.patch.dict(os.environ, TRANSLATE_SKILL=str(SKILL)):
            rc, out = quiet(doctor.doctor, self.repo, use_guard=True, smoke_cmd="exit 0")
        self.assertEqual(rc, 0, out)
        self.assertIn("PASS  hook rejects", out)
        self.assertEqual(list(self.repo.glob("tests/**/test_doctor_canary*")), [])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_doctor_flags_placeholders_and_bad_dump(self):
        quiet(setup_repo.setup, self.repo, rom="rom/game.sfc")
        (self.repo / "AGENTS.md").write_text(AGENTS.replace("`python -X utf8 build.py`", "`<python build.py>`"))
        (self.repo / "rom/game.sfc").write_bytes(b"patched")
        self.assertEqual(doctor.instructions(self.repo), (False, "build: placeholder left"))
        self.assertEqual(doctor.rom_sha1(self.repo), (False, "rom/game.sfc: sha1 differs"))
        (self.repo / "AGENTS.md").write_text(AGENTS + "- Warp: `python $SKILL/scripts/emu.py x`\n")  # guardian
        ok, msg = doctor.instructions(self.repo)
        self.assertFalse(ok)
        self.assertIn("$SKILL used but never set", msg)

    def test_doctor_flags_stale_copies_of_skill_scripts(self):
        (self.repo / "tools").mkdir(exist_ok=True)
        (self.repo / "tools/bps.py").write_text("# an old copy\n")  # tybo's copied bps.py shipped ROM data
        (self.repo / "tools/build_names.py").write_text("# game-specific: no skill script of this name\n")
        ok, msg = doctor.copies(self.repo)
        self.assertFalse(ok)
        self.assertIn("re-copy bps.py", msg)  # guardian: the build's own copies were told "call $SKILL instead"
        self.assertNotIn("call the others", msg)
        self.assertNotIn("build_names", msg)
        (self.repo / "tools/bps.py").write_bytes((SKILL / "scripts/bps.py").read_bytes().replace(b"\n", b"\r\n"))
        self.assertTrue(doctor.copies(self.repo)[0])  # an autocrlf checkout of a current copy
        (self.repo / "tools/emu.py").write_text("# QA tools are called through $SKILL, not copied\n")
        self.assertIn("call the others as $SKILL/scripts/<name>", doctor.copies(self.repo)[1])

    def test_doctor_reads_template_sha1_and_runs_smoke_in_sh(self):
        quiet(setup_repo.setup, self.repo, rom="rom/game.sfc")
        f = self.repo / "rom.sha1"
        f.write_bytes(b"# SHA-1 of the supported dump, in sha1sum format.\n" + f.read_bytes())  # the template's header
        self.assertEqual(doctor.rom_sha1(self.repo), (True, "dump matches rom.sha1"))
        self.assertNotIn("rom.sha1", quiet(setup_repo.setup, self.repo, rom="rom/game.sfc")[1])  # re-run keeps the header
        # the documented smoke line uses "$(python tools/skill.py)": cmd.exe would not expand it
        self.assertTrue(doctor.smoke(self.repo, 'test "$(echo ok)" = ok')[0])

    def test_crlf_index_skips_gitattributes(self):
        (self.repo / "a.txt").write_bytes(b"x\r\n")
        git(self.repo, "-c", "core.autocrlf=false", "add", "a.txt")
        _, out = quiet(setup_repo.setup, self.repo)
        self.assertIn(".gitattributes skipped", out)
        self.assertFalse((self.repo / ".gitattributes").exists())


class Release(Base):
    def setUp(self):
        super().setUp()
        (self.repo / "tools").mkdir()
        shutil.copy(SKILL / "assets/skill.py", self.repo / "tools/skill.py")
        shutil.copy(SKILL / "assets/release.py", self.repo / "tools/release.py")
        spec = importlib.util.spec_from_file_location("release", self.repo / "tools/release.py")
        self.rel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.rel)
        build = "import shutil; shutil.copy('rom/game.sfc', 'build/game_en.sfc'); open('build/game_en.sfc', 'ab').write(b'EN')"
        (self.repo / "build").mkdir()
        self.rel.STEPS = {k: [] for k in self.rel.STEPS}
        self.rel.STEPS["build"] = [sys.executable, "-c", build]
        (self.repo / "README.md").write_text("# Real Game\n")
        quiet(setup_repo.setup, self.repo, rom="rom/game.sfc")
        patcher = mock.patch.dict(os.environ, TRANSLATE_SKILL=str(SKILL))
        patcher.start()
        self.addCleanup(patcher.stop)

    def release(self, *argv):
        return quiet(self.rel.main, list(argv))

    def test_help_does_nothing(self):
        self.assertEqual(self.release("--help")[0], 0)
        self.assertFalse((self.repo / "build/game_en.sfc").exists())

    def test_release_chain(self):
        f = self.repo / "rom.sha1"
        f.write_text("# SHA-1 of the supported dump, in sha1sum format.\n" + f.read_text())  # the template's header
        rc, out = self.release("--version", "1.0")
        self.assertIn("qa_gate: no work/qa/", rc)
        self.assertFalse((self.repo / "release").exists())

        (self.repo / "README.md").write_text("# Real Game v{VERSION}\nApply to {BASE}\n")
        rc, out = self.release("--version", "1.0", "--skip-tour")
        self.assertIsNone(rc, out)
        with zipfile.ZipFile(self.repo / "release/Game_EN_v1.0.zip") as z:
            self.assertEqual(sorted(z.namelist()), ["Game_EN_v1.0.bps", "README.md"])
            sha = hashlib.sha1((self.repo / "rom/game.sfc").read_bytes()).hexdigest()
            size = (self.repo / "rom/game.sfc").stat().st_size
            self.assertIn(f"v1.0\nApply to {size:,} bytes, CRC32 ", z.read("README.md").decode())  # filled per version
            self.assertIn(f"SHA-1 {sha}", z.read("README.md").decode())
        self.assertIn("already exist", self.release("--version", "1.0", "--skip-tour")[0])
        self.assertIsNone(self.release("--version", "1.0", "--skip-tour", "--force")[0])
        (self.repo / "README.md").write_text("# Real Game v{VERSION}\nSHA-1 {BASE_SHA1}\n")  # gloria: shipped raw
        self.assertIn("README.md has {BASE_SHA1}", self.release("--version", "1.1", "--skip-tour")[0])
        (self.repo / "README.md").write_text("# Real Game\nxdelta3 -d -s base.nds @PATCH@ out.nds\n")  # yggdra's style
        self.assertIn("README.md has @PATCH@", self.release("--version", "1.2", "--skip-tour")[0])

    def test_nds_menu_title_must_be_english(self):
        rom = bytearray(0x1000)
        rom[0x68:0x6C] = (0x200).to_bytes(4, "little")
        (self.repo / "build").mkdir(exist_ok=True)
        with mock.patch.object(self.rel, "BUILT", "build/game.nds"):
            for title, stops in (("ダンジョン\nMAKER", True), ("Dungeon\nMaker", False)):
                raw = title.encode("utf-16le")
                rom[0x540:0x540 + 64] = raw.ljust(64, b"\0")
                (self.repo / "build/game.nds").write_bytes(rom)
                self.assertEqual(bool(self.rel.menu_title(None)), stops, title)

    def test_console_freeze_gates_are_for_nds_only(self):  # Dun-Dam v1.0 froze on consoles, not in DeSmuME
        for name in ("qa_gate", "page_shots"):
            self.addCleanup(setattr, self.rel, name, getattr(self.rel, name, None))
        self.rel.tour = self.rel.pages = lambda _: None
        del self.rel.STEPS["nullread"], self.rel.STEPS["melonds"]     # an older CONFIG under the new code
        self.assertIsNone(self.release("--version", "1.0")[0])        # .sfc: not even asked for
        (self.repo / "rom/game.nds").write_bytes((self.repo / "rom/game.sfc").read_bytes())
        self.rel.ORIGINAL, self.rel.BUILT = "rom/game.nds", "build/game_en.nds"
        self.rel.STEPS["build"] = [sys.executable, "-c", "open('build/game_en.nds', 'wb').write(bytes(0x1000))"]
        for step in ("nullread", "melonds"):
            self.assertIn(f"stopped at {step}: STEPS['{step}'] is not filled in", self.release("--version", "2.0")[0])
            self.rel.STEPS[step] = [sys.executable, "-c", "raise SystemExit(1)"]
            self.assertIn(f"stopped at {step}: exit 1", self.release("--version", "2.0")[0])
            self.rel.STEPS[step] = []

    def test_gates_stop_the_chain(self):
        (self.repo / "docs").mkdir()
        (self.repo / "docs/polish.md").write_text("- [x] done\n- [ ] title logo\n")
        self.assertIn("stopped at polish: 1 unticked", self.release("--version", "2.0", "--skip-tour")[0])
        (self.repo / "docs/polish.md").write_text("- [x] done\n")
        (self.repo / "docs/bugs.md").write_text("- [ ] step 12 - text - wrong item\n")
        self.assertIn("1 unticked in docs/bugs.md", self.release("--version", "2.0", "--skip-tour")[0])
        (self.repo / "docs/bugs.md").write_text("- [x] step 12 - text - wrong item - waived: poke\n")
        (self.repo / "README.md").write_text("# <Game title>\n")
        self.assertIn("stopped at readme: README.md still has template placeholders: <Game title>",
                      self.release("--version", "2.0", "--skip-tour")[0])
        (self.repo / "README.md").write_text("# Real Game\n")
        self.rel.STEPS["tests"] = [sys.executable, "-c", "raise SystemExit(3)"]
        self.assertEqual(self.release("--version", "2.0", "--skip-tour")[0], "release stopped at tests: exit 3")
        self.rel.STEPS["tests"] = None
        self.assertIn("STEPS['tests'] is not filled in", self.release("--version", "2.0", "--skip-tour")[0])
        self.assertFalse((self.repo / "release").exists())

    def test_xdelta_resolves_from_repo_root(self):
        fetched = self.repo / "tools/xdelta3/xdelta3-3.1.0-x86_64.exe"
        fetched.parent.mkdir()
        fetched.write_bytes(b"")
        self.assertEqual(self.rel.xdelta(), str(fetched))  # default "xdelta3": fetch_emu.py's versioned exe
        self.rel.XDELTA = "bin/xd.exe"
        (self.repo / "bin").mkdir()
        (self.repo / "bin/xd.exe").write_bytes(b"")
        self.assertEqual(self.rel.xdelta(), str(self.repo / "bin/xd.exe"))  # from the repo root, whatever the cwd
        shutil.rmtree(self.repo / "tools/xdelta3")
        self.rel.XDELTA = "no-such-xdelta3"
        with self.assertRaisesRegex(SystemExit, "fetch_emu.py xdelta3"):
            self.rel.xdelta()

    def test_xdelta_window_stays_within_2_gib(self):  # above it xdelta3 matched nothing: a 3.4 GB disc's patch held the disc
        (self.repo / "rom.sha1").unlink()
        with mock.patch.object(self.rel, "patch_kind", return_value="xdelta"), \
                mock.patch.object(self.rel, "xdelta", return_value="xd"), \
                mock.patch.object(self.rel.subprocess, "run") as run:
            run.return_value.returncode = 1  # out of memory: again with a small window
            for size, windows in ((3 << 30, [1 << 31, 1 << 26]), (600 << 20, [600 << 20, 1 << 26]), (9 << 20, [9 << 20])):
                run.reset_mock()
                with mock.patch("pathlib.Path.stat", return_value=mock.Mock(st_size=size)), \
                        mock.patch("pathlib.Path.exists", return_value=False):
                    self.assertEqual(self.rel.make_patch("s", "rom/game.iso", "build/game.iso", "o"), "patch tool failed")
                cmds = [c[0][0] for c in run.call_args_list]
                self.assertEqual([int(c[c.index("-B") + 1]) for c in cmds], windows)

    def test_gate_must_record_the_release_build(self):  # tybo: init --build on a frozen copy passed every later build
        (self.repo / "work/qa").mkdir(parents=True)
        (self.repo / "work/qa/manifest.tsv").write_text("")
        (self.repo / "work/qa/manifest.tsv.build").write_text("ad06ffa4\ttour12.sfc\n")
        self.assertIn("names tour12.sfc, not build/game_en.sfc", self.release("--version", "1.0")[0])

    def test_story_parts_are_regenerated_before_the_gate(self):  # gloria: script edits after the parts went unreviewed
        story = self.repo / "work/qa/story"
        (story / "chapters").mkdir(parents=True)
        (story / "verdicts").mkdir()
        (story / "chapters/01.txt").write_text("old English\n")
        quiet(qa_gate.main, ["init", str(story / "manifest.tsv"), str(story / "chapters"), "--glob", "*.txt"])
        (story / "verdicts/a.tsv").write_text("01\tok\tread\n")
        (self.repo / "tools/batches.py").write_text(  # stands in for `batches.py chapters` after a script edit
            "open('work/qa/story/chapters/01.txt', 'w').write('new English\\n')\n")
        self.assertIn("qa_gate.py check fails on work", self.release("--version", "1.0")[0])

    def test_two_discs_get_a_patch_each(self):  # guardian: 2-disc PS1, one config per disc had no place
        data = {n: os.urandom(4096) for n in (1, 2)}
        for n in (1, 2):
            (self.repo / f"rom/d{n}.sfc").write_bytes(data[n])
        (self.repo / "rom.sha1").write_text("".join(f"{hashlib.sha1(data[n]).hexdigest()}  rom/d{n}.sfc\n" for n in (1, 2)))
        self.rel.ORIGINAL, self.rel.BUILT = ["rom/d1.sfc", "rom/d2.sfc"], ["build/d1.sfc", "build/d2.sfc"]
        self.rel.STEPS["build"] = [sys.executable, "-c", "import shutil\nfor n in (1, 2): shutil.copy(f'rom/d{n}.sfc', "
                                   "f'build/d{n}.sfc'); open(f'build/d{n}.sfc', 'ab').write(b'EN')"]
        (self.repo / "README.md").write_text("Apply to:\n{BASE}\n")
        rc, out = self.release("--version", "1.0", "--skip-tour")
        self.assertIsNone(rc, out)
        with zipfile.ZipFile(self.repo / "release/Game_EN_v1.0.zip") as z:
            self.assertEqual(sorted(z.namelist()), ["Game_EN_v1.0_Disc1.bps", "Game_EN_v1.0_Disc2.bps", "README.md"])
            self.assertIn("d2.sfc: 4,096 bytes", z.read("README.md").decode())
        self.assertIn("already exist", self.release("--version", "1.0", "--skip-tour")[0])
        self.rel.BUILT = ["build/d1.cue", "build/d2.sfc"]
        with self.assertRaisesRegex(SystemExit, "never the .cue"):
            self.rel.images()

    def test_a_cleaned_project_still_passes_the_gates(self):
        # element-hunters and hayarigami: v1.1 stopped on records that the cleanup after v1.0 had deleted
        def put(name, data):
            p = self.repo / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data if isinstance(data, bytes) else data.encode())

        frame = b"\x89PNG\0"
        shots = [f"docs/screenshots/{n}.png" for n in range(4)]
        for name in shots + ["work/qa/tour/a_sheet.png", "work/qa/shots/box.png", "work/qa/tour/frames/f1.png"]:
            put(name, frame + name.encode())
        put("docs/boxes.tsv", "talk\tstored\t20\twork/qa/shots/box.png\t\nnote\tpx\t0\twork/disc\t\n")
        put("tools/textqa.py", "import sys; sys.exit(open('work/qa/text/seen.txt').read() != 'p1')")  # a project gate
        put("work/qa/text/seen.txt", "p1")
        put("work/qa/phase8/cover/run/log.txt", "TEXT 100\n")
        put("work/qa/phase8/cover/run/emulator.log", "noise\n")
        put("work/qa/phase8/cover/run/ram.bin", b"\0" * 9)
        put("work/disc/file.txt", "unpacked\n")
        put("build/keep.txt", "")
        put("strings.tsv", "s1\t100\n")
        put("text.tsv", "s1\ttalk\t\u3042\tHello\n")
        scripts = "{scripts}/"
        self.rel.STEPS |= {"tests": [sys.executable, "tools/textqa.py"],
                           "textcover": [sys.executable, scripts + "textcover.py", "work/qa/phase8/cover", "strings.tsv"],
                           "boxes": [sys.executable, scripts + "boxes.py", "text.tsv", "docs/boxes.tsv"]}
        man = self.repo / "work/qa/manifest.tsv"
        with contextlib.chdir(self.repo):  # the manifest names its sheets from the repo root
            quiet(qa_gate.main, ["init", "work/qa/manifest.tsv", "work/qa/tour"])
        put("work/qa/manifest.tsv.ok", man.read_text().split("\t")[2] + "\n")  # no verdict of its own: carried
        git(self.repo, "add", "docs", "README.md")
        git(self.repo, "commit", "-qm", "v1.0", "--no-verify")
        git(self.repo, "tag", "v1.0")
        self.assertIsNone(self.release("--version", "1.0")[0])

        before = {p for p in self.repo.rglob("*") if ".git" not in p.parts}
        quiet(clean.clean, self.repo.resolve(), False, False)
        self.assertEqual(before, {p for p in self.repo.rglob("*") if ".git" not in p.parts})  # a dry run
        quiet(clean.clean, self.repo.resolve(), True, False)
        for name in ("build", "work/disc", "work/qa/tour/frames", "work/qa/phase8/cover/run/emulator.log",
                     "work/qa/phase8/cover/run/ram.bin"):
            self.assertFalse((self.repo / name).exists(), name)
        (self.repo / "build").mkdir()
        for step in ("tests", "textcover", "boxes"):  # each one, not only the first to fail
            self.assertIsNone(self.rel.run(step, str(SCRIPTS)) or None, step)
        self.assertEqual(self.release("--version", "1.1")[0], None)

    def test_page_screenshots_gate(self):  # metamor-v: v1.0 shipped with only README.md in docs/screenshots/
        self.rel.tour = lambda scripts: None
        shots = self.repo / "docs/screenshots"
        (shots / "old").mkdir(parents=True)
        for name in ("README.md", "old/5.png", "01-title.png", "02-talk.JPG", "03-play.webp", "04-menu.png"):
            (shots / name).write_bytes(b"x")
        git(self.repo, "add", "docs/screenshots/README.md", "docs/screenshots/old", "docs/screenshots/01-title.png")
        git(self.repo, "commit", "-qm", "one", "--no-verify")
        self.assertIn("stopped at page_shots: docs/screenshots/ has 1 of 4", self.release("--version", "1.0")[0])
        git(self.repo, "add", "docs/screenshots")
        git(self.repo, "commit", "-qm", "all", "--no-verify")
        self.assertIsNone(self.release("--version", "1.0")[0])

    def test_guard_blocks_a_release_without_page_screenshots(self):
        manifest, verdicts = self.repo / "work/qa/manifest.tsv", self.repo / "work/qa/verdicts"
        (self.repo / "work/qa/tour").mkdir(parents=True)
        verdicts.mkdir()
        (self.repo / "work/qa/tour/01.txt").write_text("sheet\n")
        quiet(qa_gate.main, ["init", str(manifest), str(self.repo / "work/qa/tour"), "--glob", "*.txt"])
        (verdicts / "a.tsv").write_text("01\tok\tread\n")
        call = json.dumps({"tool_input": {"command": "gh release create v1.0 x.zip"}, "cwd": str(self.repo)})

        def guard():
            return subprocess.run([sys.executable, str(SCRIPTS / "hooks/guard_bash.py")], input=call, text=True,
                                  capture_output=True)
        self.assertIn("has 0 of 4", guard().stderr)
        (self.repo / "docs/screenshots").mkdir(parents=True)
        for n in range(4):
            (self.repo / f"docs/screenshots/{n}.png").write_bytes(b"x")
        git(self.repo, "add", "docs/screenshots")
        git(self.repo, "commit", "-qm", "shots", "--no-verify")
        self.assertEqual(guard().returncode, 0, guard().stderr)

    def test_retired_manifest_is_ignored(self):
        (self.repo / "work/qa/p1").mkdir(parents=True)
        (self.repo / "work/qa/p1/manifest.tsv.retired").write_text("")
        self.assertIn("no work/qa/", self.release("--version", "1.0")[0])


if __name__ == "__main__":
    unittest.main()
