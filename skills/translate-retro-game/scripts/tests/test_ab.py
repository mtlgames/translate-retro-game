"""ab.py: ballot hides the arms, score unblinds them."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ab


class AB(unittest.TestCase):
    def test_ballot_and_score(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "b001.tsv").write_text("".join(f"b001:{i}\tAki\t\t\tこんにちは{i}\n" for i in range(6)), encoding="utf-8")
            (d / "a").mkdir()
            (d / "a/b001.out.tsv").write_text("".join(f"b001:{i}\tGood {i}\n" for i in range(6)), encoding="utf-8")
            (d / "b.tsv").write_text("".join(f"b001:{i}\t{'Good' if i < 3 else 'Bad'} {i}\n" for i in range(6)), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                ab.ballot([d / "b001.tsv"], d / "a", d / "b.tsv", d / "o", scene=3, seed=1)
            text = (d / "o/ballot.md").read_text(encoding="utf-8")
            self.assertIn("## Scene 1", text)
            self.assertNotIn("## Scene 2", text)  # the scene where the arms agree is dropped
            self.assertNotIn("a/b001", text)
            key = json.loads((d / "o/key.json").read_text(encoding="utf-8"))["scenes"]["1"]
            good = "1" if key["1"] == "a" else "2"  # the label the a arm got
            (d / "o/verdicts.tsv").write_text(f"here you go\n1\t{good}\tb001:4: reads better\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(ab.score(d / "o"), 0)
            self.assertIn("wins a 1, b 0, ties 0", out.getvalue())


if __name__ == "__main__":
    unittest.main()
