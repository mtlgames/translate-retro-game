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
        self.assertEqual(run(batches.main, ["merge", "b001"])[0], 0)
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
            self.assertEqual(run(batches.main, ["merge", "b001"])[0], 0)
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

    def test_chapters_follow_synopsis_and_report_gaps(self):
        self.script("01_intro.json", [{"id": "i1", "speaker": "Ann", "jp": "やあ", "en": "Hi"}])
        self.script("02_end.json", [{"id": "e1", "jp": "終わり", "en": "The end"}])
        syn = self.root / "docs/synopsis.md"
        syn.parent.mkdir()
        syn.write_text("# Plot\n## Chapter 1: Intro\nscripts: 01_*.json\n", encoding="utf-8")
        code, text = run(batches.main, ["chapters"])
        self.assertEqual(code, 1)
        self.assertIn("1 entries in no chapter", text)
        syn.write_text(syn.read_text(encoding="utf-8") + "## Chapter 2\nscripts: 02_end.json\n", encoding="utf-8")
        self.assertEqual(run(batches.main, ["chapters"])[0], 0)
        out = self.root / "work/qa/story/chapters"
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["01_chapter_1_intro.txt", "02_chapter_2.txt"])
        self.assertEqual((out / "01_chapter_1_intro.txt").read_text(encoding="utf-8"), ">> i1 | Ann | やあ\n   Hi\n")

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

    def test_control_code_case_and_blank_padding_pass(self):
        self.assertEqual(self.check("[color 0f]イザ！[sound fe]", "[color 0F]Now![sound FE]"), [])
        self.assertEqual(self.check("　　　", "   "), [])
        self.assertIn("empty English", self.check("はい", "   "))

    def test_stub_skips_variables_cries_punctuation_and_fixed_layouts(self):
        for jp, en in (("たちさった[n]X", "Suddenly,\\n[var 0000] left."), ("王様[n]！？", "King\\n!?"),
                       ("王様[n]……", "King\\n...."), ("シルフィ[n]え？", "Sylphie\\nHuh?"),
                       ("こうげきりょくが\\nアップ", "Attack\\nup")):
            self.assertFalse([p for p in self.check(jp, en) if p.startswith("stub")], en)
        self.assertTrue([p for p in self.check("ホントはさみしがりの\\nふりょうショウネン。", "a lonely delinquent\\nboy")
                         if p.startswith("stub")])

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
