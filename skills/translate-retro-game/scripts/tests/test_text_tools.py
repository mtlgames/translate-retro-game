"""batches.py text tools and qa_gate.py report/polish handling, on temp dirs only."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import qa_gate

spec = importlib.util.spec_from_file_location("batches_tt", SCRIPTS.parent / "assets/batches.py")
batches = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batches)


def run(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = fn(*args)
    return code, out.getvalue()


class Batches(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.patch = patch.multiple(batches, ROOT=root, TL=root / "work/tl", SCRIPT=root / "script",
                                    GLOSSARY=root / "glossary.md")
        self.patch.start()
        batches.SCRIPT.mkdir()
        batches.TL.mkdir(parents=True)
        self.root = root

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def script(self, name, entries):
        (batches.SCRIPT / name).write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")

    def test_guardian_script_formats(self):  # quotes in TSV, {"strings": [...]} JSON, sprintf'd text
        tsv = 'id\tjp\ten\nq\t猫\t"I\'m starving!" she laughed.\n'
        (batches.SCRIPT / "a.tsv").write_text(tsv, encoding="utf-8")
        self.assertEqual(batches.index()["q"]["en"], '"I\'m starving!" she laughed.')
        path, doc, _ = next(batches.docs())
        batches.write_doc(path, doc)
        self.assertEqual(path.read_text(encoding="utf-8"), tsv)
        (batches.SCRIPT / "b.json").write_text(json.dumps({"strings": [{"id": "s", "jp": "犬", "en": ""}]}))
        with patch.object(batches, "ENTRIES", "strings"):
            self.assertIn("s", batches.index())
        entry = {"id": "p", "jp": "%dの%s"}
        self.assertEqual(batches.problems({"id": "x", "jp": "全部"}, "100% done", []), [])
        self.assertEqual(batches.problems(entry, "%s's %d", []), ["printf conversions differ: JP ['d', 's'] EN ['s', 'd']"])
        self.assertEqual(batches.problems(entry, "%d of %s", []), [])
        terms = [(["美由紀"], ["Miyuki"], [])]
        with patch.object(batches, "HONORIFICS", {"さん": "-san"}):
            self.assertEqual(batches.problems({"id": "h", "jp": "みなさん、お疲れさん"}, "Good work, all.", terms), [])
            self.assertEqual(batches.problems({"id": "h", "jp": "美由紀さん"}, "Miyuki", terms),
                             ["honorific さん needs -san"])
        # gloria-union-en: Avoid fired on lines without the term; a title row (海賊王様) still demanded -sama
        terms = [(["ガングル"], ["Gangr"], ["Gang"]), (["海賊王"], ["Pirate King"], []), (["海賊王様"], ["Pirate King"], [])]
        with patch.object(batches, "HONORIFICS", {"様": "-sama"}):
            self.assertEqual(batches.problems({"id": "g", "jp": "盗賊団"}, "The gang", terms), [])
            self.assertEqual(batches.problems({"id": "g", "jp": "ガングル"}, "Gang came", terms),
                             ["glossary: ガングル -> Gangr", "glossary Avoid: Gang"])
            self.assertEqual(batches.problems({"id": "k", "jp": "海賊王様"}, "Pirate King", terms), [])

    def test_help_exits_zero(self):
        r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS.parent / "assets/batches.py"), "--help"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        self.assertIn("lint", r.stdout)

    def test_json_output_stub_blanks_and_japanese(self):
        self.script("s.json", [{"id": "a", "jp": "猫", "en": ""}, {"id": "b", "jp": "　犬", "en": ""}])
        (batches.TL / "b001.tsv").write_text("a\t\t\t\t猫\nb\t\t\t\t　犬\n", encoding="utf-8")
        out = batches.TL / "b001.out.json"
        out.write_text(json.dumps({"a": "The cat sat on\\nmat.", "b": "Dog 犬"}), encoding="utf-8")
        code, text = run(batches.main, ["check", "b001"])
        self.assertEqual(code, 1)
        self.assertIn("stub last line 'mat.'", text)
        self.assertIn("leading blank differs", text)
        self.assertIn("Japanese left in the English", text)
        self.assertNotIn("unencodable", text)  # the kana is reported once, as Japanese
        out.write_text(json.dumps({"a": "The cat sat\\non the mat.", "b": " Dog"}), encoding="utf-8")
        self.assertEqual(run(batches.main, ["merge", "b001", "--overwrite"])[0], 0)
        self.assertEqual(batches.index()["b"]["en"], " Dog")

    def test_csv_columns_repeated_ids_and_merge_back(self):
        """tybo layout: label,max_bytes,jp,en,notes; a name-map CSV beside it; labels repeated across files."""
        cols = dict(batches.COLUMNS, id="label", max="max_bytes")
        with patch.multiple(batches, COLUMNS=cols, WIDTH_UNIT="bytes", NEWLINE="[nl]", TABLES=["t.tbl"], _glyphs=None):
            (self.root / "t.tbl").write_text("# font\nCD=‼\n", encoding="utf-8")
            self.assertTrue(batches.encodable("‼"))
            self.assertFalse(batches.encodable("～"))
            head = "label,max_bytes,jp,en,notes\n"
            (batches.SCRIPT / "dialog_a.csv").write_text(head + "L1,10,ねこ,,keep me\nL2,4,いぬ,Dog,\n", encoding="utf-8")
            (batches.SCRIPT / "dialog_b.csv").write_text(head + "L1,10,とり,,\nL3,0,あ[nl]い,,\n", encoding="utf-8")
            (batches.SCRIPT / "monster_full.csv").write_text("jp,short,full\nスライム,Slm,Slime\n", encoding="utf-8")
            keys = sorted(batches.index())
            self.assertEqual(keys, ["L2", "L3", "dialog_a:L1", "dialog_b:L1"])
            self.assertEqual(batches.index()["L2"]["max"], 4)
            self.assertIn("over the 4 limit", batches.problems(batches.index()["L2"], "Doggo", []))
            self.assertEqual(batches.problems(batches.index()["L2"], "Dog", []), [])
            self.assertEqual(batches.problems(batches.index()["L3"], "Ahh,[nl]okay.", []), [])  # NEWLINE is layout
            self.assertEqual(run(batches.split, 3500)[0], None)
            (batches.TL / "b001.out.tsv").write_text("dialog_a:L1\tCat\ndialog_b:L1\tBird\nL3\tAhh,[nl]okay.\n", encoding="utf-8")
            self.assertEqual(run(batches.main, ["merge", "b001", "--overwrite"])[0], 0)
            a = (batches.SCRIPT / "dialog_a.csv").read_text(encoding="utf-8")
            self.assertEqual(a, head + "L1,10,ねこ,Cat,keep me\nL2,4,いぬ,Dog,\n")
            self.assertIn("L1,10,とり,Bird,", (batches.SCRIPT / "dialog_b.csv").read_text(encoding="utf-8"))

    def test_lint_needs_english_or_keep_list(self):
        self.script("s.json", [{"id": "a", "jp": "猫", "en": "Cat"}, {"id": "b", "jp": "犬", "en": ""}])
        self.assertEqual(run(batches.main, ["check"])[0], 0)  # shipped English only
        code, text = run(batches.main, ["lint"])
        self.assertEqual(code, 1)
        self.assertIn("b: no English", text)
        keep = batches.SCRIPT / "keep_jp.txt"
        keep.write_text("b\n", encoding="utf-8")
        self.assertIn("no reason", run(batches.main, ["lint"])[1])
        keep.write_text("# id reason\nb  shown as a Japanese sign on purpose\n", encoding="utf-8")
        self.assertEqual(run(batches.main, ["lint"])[0], 0)
        # tybo: 40 rows were only codes ("{color}{sub}{end}"): nothing to translate, not "no English"
        self.script("t.json", [{"id": "c", "jp": "[color 0B][var][end]　", "en": ""}])
        self.assertEqual(run(batches.main, ["lint"])[0], 0)

    def test_fit_by_id_runs_every_check(self):  # tybo's fit ID: a row's own limit, codes and glossary
        self.script("s.json", [{"id": "a", "jp": "[c]猫", "en": "", "max": 6}])
        code, text = run(batches.main, ["fit", "--id", "a", "Kitty"])
        self.assertEqual(code, 1)
        self.assertIn("control codes differ", text)
        self.assertEqual(run(batches.main, ["fit", "--id", "a", "[c]Cat"])[0], 0)
        self.assertIn("over the 6 limit", run(batches.main, ["fit", "--id", "a", "[c]Kittens"])[1])

    def test_fix_file_checks_then_overwrites(self):  # tybo: review fixes span batches; merge takes whole ones
        self.script("s.json", [{"id": "a", "jp": "猫", "en": "Cat"}, {"id": "b", "jp": "犬", "en": "Dog"}])
        fix = self.root / "work/fix.tsv"
        fix.write_text("a\tKitty\nz\tWho\n", encoding="utf-8")
        code, text = run(batches.main, ["fix", "work/fix.tsv"])
        self.assertEqual(code, 1)
        self.assertIn("z: unknown id", text)
        fix.write_text("a\tKitty\n", encoding="utf-8")
        self.assertEqual(run(batches.main, ["fix", "work/fix.tsv", "--dry"])[0], 0)
        self.assertEqual(batches.index()["a"]["en"], "Cat")
        self.assertEqual(run(batches.main, ["fix", "work/fix.tsv"])[0], 0)
        self.assertEqual(batches.index()["a"]["en"], "Kitty")

    def test_list_keeps_line_count(self):  # tybo: a reflow joined 12-record place lists; 8 records showed blank
        with patch.object(batches, "LISTS", {"places"}):
            entry = {"id": "p", "jp": "まち\\nむら\\nしろ", "box": "places"}
            self.assertIn("list has 2 lines, JP 3", batches.problems(entry, "Town village\\nCastle", []))
            self.assertEqual(batches.problems(entry, "Town\\nVillage\\nCastle", []), [])

    def test_pairs_with_context_and_second_language(self):
        self.script("s.json", [{"id": f"l{n}", "jp": f"行{n}", "en": f"Line {n}", "vi": f"Dong {n}"} for n in range(8)])
        (batches.TL / "b001.tsv").write_text("l5\t\t\t\t行5\n", encoding="utf-8")
        (batches.TL / "b001.out.tsv").write_text("l5\tNew five\n", encoding="utf-8")
        self.assertEqual(run(batches.main, ["pairs", "b001", "--out", "work/review/p.txt", "--lang2", "vi"])[0], 0)
        text = (self.root / "work/review/p.txt").read_text(encoding="utf-8")
        self.assertIn(">> l5 | 行5\n   New five\n   [vi] Dong 5", text)
        self.assertIn("   l3 | 行3", text)
        self.assertIn("   l7 | 行7", text)
        self.assertNotIn("l2 |", text)
        self.assertTrue(text.endswith("## END - 1 entries\n"))
        self.assertEqual(run(batches.main, ["merge", "b001", "--overwrite"])[0], 0)
        fix = self.root / "work/fix.tsv"
        fix.write_text("l5\tFixed five\n", encoding="utf-8")
        self.assertEqual(run(batches.main, ["fix", "work/fix.tsv"])[0], 0)
        os.utime(self.root / "script/s.json", (time.time() + 5,) * 2)
        self.assertEqual(run(batches.main, ["pairs", "b001", "--out", "work/review/p.txt"])[0], 0)
        self.assertIn(">> l5 | 行5\n   Fixed five", (self.root / "work/review/p.txt").read_text(encoding="utf-8"))

    def test_rest_leaves_out_what_a_batch_or_a_current_story_review_read(self):  # 6 games: 3,539 of 3,578 were read
        row = lambda i, jp, en: {"id": i, "jp": jp, "en": en}
        self.script("one.json", [row("story", "猫", "Cat\n\nMeow"), row("story2", "犬", "Dog")])
        self.script("two.json", [row("old", "鳥", "Bird"), row("old2", "魚", "Fish")])
        self.script("menu.json", [row("batch", "決定", "OK"), row("batch2", "戻る", "Back"), row("never", "開始", "Start"),
                                  row("never2", "開始", "Start"), row("again", "猫", "Cat\n\nMeow")])
        (self.root / "docs").mkdir()
        (self.root / "docs/synopsis.md").write_text("## One\nscripts: one.json\n## Two\nscripts: two.json\n", encoding="utf-8")
        (batches.TL / "b001.tsv").write_text("batch\t\t\t\t決定\nbatch2\t\t\t\t戻る\n", encoding="utf-8")
        (self.root / "tools").mkdir()
        for name in ("batches.py", "skill.py"):
            (self.root / "tools" / name).write_bytes((SCRIPTS.parent / "assets" / name).read_bytes())
        report = self.root / "report.md"
        report.write_text("### Assessment\nok\n")

        def tool(*args, code=0):
            r = subprocess.run([sys.executable, "-X", "utf8", *map(str, args)], cwd=self.root, capture_output=True, text=True,
                               encoding="utf-8", env={**os.environ, "TRANSLATE_SKILL": str(SCRIPTS.parent)})
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
            return r.stdout

        def init():
            tool("tools/batches.py", "chapters", code=1)  # menu.json is in no chapter
            tool(SCRIPTS / "qa_gate.py", "init", "work/qa/story/manifest.tsv", "work/qa/story/chapters", "--glob", "*.txt")

        def verdict(chapter, age=0):
            os.utime(report, (time.time() - age,) * 2)
            tool(SCRIPTS / "qa_gate.py", "verdict", "report.md", f"work/qa/story/verdicts/{chapter}.tsv")

        def rest():
            out = tool("tools/batches.py", "pairs", "--rest", "--out", "work/review/rest.txt")
            listed = [x.split(" ")[1] for x in (self.root / "work/review/rest.txt").read_text(encoding="utf-8").splitlines()
                      if x.startswith(">> ")]
            return listed, out

        tool("tools/batches.py", "pairs", "b001", "--out", "work/review/b001.txt")
        listed, out = rest()  # no story review yet; "again" has the text of "story": one of them stands for both
        self.assertEqual(listed, ["never2", "story", "story2", "old", "old2"])
        self.assertIn("5 different texts (7 script rows)", out)
        init()
        verdict("01_one")
        verdict("02_two", 60)  # a report from before the text: outdated
        self.assertEqual(rest()[0], ["never2", "old", "old2"])
        verdict("02_two")
        self.assertEqual(rest()[0], ["never2"])
        # changed after its review: by a batch, by a story chapter (a page cut off the end), by one written again since
        self.script("one.json", [row("story", "猫", "Cat"), row("story2", "犬", "Dog")])
        self.assertEqual(rest()[0], ["never2", "again", "story"])
        self.script("menu.json", [row("batch", "決定", "Confirm"), row("batch2", "戻る", "Back"), row("never", "開始", "Start")])
        self.assertEqual(rest()[0], ["batch", "never", "story"])
        self.script("two.json", [row("old", "鳥", "A bird"), row("old2", "魚", "Fish")])
        tool("tools/batches.py", "chapters", code=1)  # menu.json is in no chapter
        self.assertEqual(rest()[0], ["batch", "never", "story", "story2", "old", "old2"])  # not hashed again by init yet
        init()
        self.assertEqual(rest()[0], ["batch", "never", "story", "story2", "old", "old2"])

    def test_chapters_follow_synopsis_and_report_gaps(self):
        self.script("01_intro.json", [{"id": "i1", "speaker": "Ann", "jp": "やあ", "en": "Hi"}])
        self.script("02_end.json", [{"id": "e1", "jp": "終わり", "en": "The end"}])
        syn = self.root / "docs/synopsis.md"
        syn.parent.mkdir()
        syn.write_text("# Plot\n## Chapter 1: Intro\nscripts: 01_*.json\n", encoding="utf-8")
        code, text = run(batches.main, ["chapters"])
        self.assertEqual(code, 1)
        self.assertIn("1 entries in no chapter", text)
        syn.write_text(syn.read_text(encoding="utf-8") + "## Who is who\nAnn\n## Chapter 2\nscripts: 02_end.json\n", encoding="utf-8")
        self.assertEqual(run(batches.main, ["chapters"])[0], 0)
        out = self.root / "work/qa/story/chapters"
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["01_chapter_1_intro.txt", "02_chapter_2.txt"])
        self.assertEqual((out / "01_chapter_1_intro.txt").read_text(encoding="utf-8"), ">> i1 | Ann | やあ\n   Hi\n## END - 1 entries\n")

    def test_fit_uses_the_box_limit(self):
        self.script("s.json", [{"id": "a", "jp": "猫", "en": "", "box": "dlg", "max": 10}])
        code, text = run(batches.main, ["fit", "Short\\nmuch too long here", "--box", "dlg"])
        self.assertEqual(code, 1)
        self.assertIn("   18  much too long here", text)
        self.assertIn("over the 10 limit", text)
        self.assertEqual(run(batches.main, ["fit", "Fine", "--box", "dlg"])[0], 0)

    def test_terms_recurring_and_missing_from_glossary(self):
        batches.GLOSSARY.write_text("| JP | EN |\n|---|---|\n| ミンミン | Minmin |\n", encoding="utf-8")
        (batches.TL / "b001.tsv").write_text("a\t\t\t\tクジャクとミンミン『秘宝』ファイア弱\n", encoding="utf-8")
        (batches.TL / "b002.tsv").write_text("b\t\t\t\tクジャクとミンミン『秘宝』ファイア強\n", encoding="utf-8")
        (batches.TL / "b003.tsv").write_text("c\t\t\t\tヒラニプラ\n", encoding="utf-8")
        text = run(batches.main, ["terms"])[1]
        self.assertIn("クジャク\t2 batches\tb001 b002", text)
        self.assertIn("秘宝\t2 batches", text)
        self.assertIn("ファイア弱/強\t2 batches", text)
        self.assertNotIn("ミンミン", text)
        self.assertNotIn("ヒラニプラ", text)  # one batch only


REPORT = """## Story review
### Issues
#### Critical
None.
#### Important
#### Minor
- s01_004 - 待て - "Wait up" reads flat - "Hold it!"
- s01_009 - ok - comma splice - split the sentence
### Assessment
`ok` - voices hold across the chapter.
"""


class LintOnRealLines(unittest.TestCase):
    """False positives and a true positive found running lint over a finished SNES translation (tybo)."""

    def check(self, jp, en):
        return batches.problems({"id": "x", "jp": jp}, en, [])

    def test_skill_built_tybo_false_positives(self):
        """Centring pads, retimed pauses under a FREE prefix, a 3-line bio whose JP last line is exactly STUB long."""
        self.assertEqual(self.check("プレイヤー", " Player"), [])
        self.assertIn("leading blank differs from the JP", self.check("　犬", "Dog"))
        with patch.object(batches, "PADS", {"[F4]"}):
            self.assertEqual(self.check("　コンピュータ", "[F4]Computer"), [])  # a pad glyph code is a blank
        self.assertFalse(batches.needs_english({"jp": "THE[F4]END{end}", "en": ""}))  # already English
        with patch.object(batches, "FREE", {"[n]", "{pause:"}):
            self.assertEqual(self.check("あ{pause:10}い", "Ah{pause:20} ha"), [])
        self.assertEqual(batches.stub("A brave little\\nthief and a lonely\\ngirl.", "いち\\nにいさん\\nおんなのこだ"), [])

    def test_control_code_case_and_blank_padding_pass(self):
        self.assertEqual(self.check("[color 0f]イザ！[sound fe]", "[color 0F]Now![sound FE]"), [])
        self.assertEqual(self.check("　　　", "   "), [])
        self.assertIn("empty English", self.check("はい", "   "))

    def test_stub_skips_variables_cries_punctuation_and_fixed_layouts(self):
        for jp, en in (("たちさった[n]X", "Suddenly,\\n[var 0000] left."), ("王様[n]！？", "King\\n!?"),
                       ("王様[n]……", "King\\n...."), ("シルフィ[n]え？", "Sylphie\\nHuh?"),
                       ("こうげきりょくが\\nアップ", "Attack\\nup"),
                       ("ゆうしゃ[n]ありがとうございました", "Hero\\nThanks.")):  # speaker label above
            self.assertFalse([p for p in self.check(jp, en) if p.startswith("stub")], en)
        self.assertTrue([p for p in self.check("ホントはさみしがりの\\nふりょうショウネン。", "a lonely delinquent\\nboy")
                         if p.startswith("stub")])

    def test_space_padding_to_force_a_wrap_is_caught(self):  # beet: "a ... mo / nster" in a 38-wide box
        self.assertTrue([p for p in self.check("つよいモンスターのツメ", "A claw from a     strong monster")
                         if p.startswith("run of spaces")])
        self.assertEqual(self.check("なまえ　　レベル", "Name    Level"), [])  # the JP aligns with blanks too

    def test_ordinal_after_variable_is_caught(self):
        self.assertTrue([p for p in self.check("第[var 0000]回", "the [var 0000]th Rostia Hero Contest")
                         if p.startswith("ordinal")])


class QaGate(unittest.TestCase):
    def test_verdict_from_assessment_and_polish_gate(self):
        with tempfile.TemporaryDirectory() as d:
            rep, out, pol = (os.path.join(d, n) for n in ("r.md", "verdicts/01_intro.tsv", "polish.md"))
            Path(rep).write_text(REPORT, encoding="utf-8")
            self.assertEqual(run(qa_gate.main, ["verdict", rep, out, "--polish", pol])[0], 0)
            self.assertEqual(Path(out).read_text(), "01_intro\tok\tvoices hold across the chapter.\n")
            run(qa_gate.main, ["verdict", rep, out, "--polish", pol])  # a re-run adds no duplicates
            self.assertEqual(Path(pol).read_text(encoding="utf-8").count("- [ ] "), 2)
            Path(rep).write_text(REPORT.replace("#### Important\n", "#### Important\n- s01_002 - voice lost\n"),
                                 encoding="utf-8")
            run(qa_gate.main, ["verdict", rep, out])
            self.assertTrue(Path(out).read_text().startswith("01_intro\tissue\t"))
            Path(rep).write_text("no assessment here", encoding="utf-8")
            self.assertEqual(run(qa_gate.main, ["verdict", rep, out])[0], 1)
            Path(rep).write_text("Summary\ns01/sheet\tok\t\ns02/sheet\tissue\tclipped\n", encoding="utf-8")
            run(qa_gate.main, ["verdict", rep, out])  # visual QA: the TSV lines as given
            self.assertEqual(Path(out).read_text(), "s01/sheet\tok\ns02/sheet\tissue\tclipped\n")

            chapters, man, vd = os.path.join(d, "ch"), os.path.join(d, "manifest.tsv"), os.path.join(d, "verdicts")
            os.makedirs(chapters)
            Path(chapters, "01_intro.txt").write_text(">> a | | x\n")
            run(qa_gate.main, ["init", man, chapters, "--glob", "*.txt"])
            for f in os.listdir(vd):
                os.remove(os.path.join(vd, f))
            Path(vd, "01_intro.tsv").write_text("01_intro\tok\t\n")
            t = time.time() + 5
            os.utime(Path(vd, "01_intro.tsv"), (t, t))
            self.assertEqual(run(qa_gate.main, ["check", man, vd])[0], 0)
            code, text = run(qa_gate.main, ["check", man, vd, "--polish", pol])
            self.assertEqual(code, 1)
            self.assertIn("UNTICKED", text)
            Path(pol).write_text(Path(pol).read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
            self.assertEqual(run(qa_gate.main, ["check", man, vd, "--polish", pol])[0], 0)

            self.assertEqual(run(qa_gate.main, ["init", man, chapters, "--glob", "*.txt", "--new-round"])[0], 0)
            self.assertFalse(os.path.exists(vd))
            self.assertEqual(len(os.listdir(os.path.join(d, "archive"))), 1)
            self.assertEqual(run(qa_gate.main, ["check", man, vd])[0], 1)  # every chapter needs a new verdict


if __name__ == "__main__":
    unittest.main()
