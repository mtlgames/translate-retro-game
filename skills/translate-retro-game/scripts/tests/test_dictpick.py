"""dictpick.py: picks repeated names, round-trips, saves bytes."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dictpick


class DictPick(unittest.TestCase):
    texts = ["Princess Catharin waits in Cardic Castle.", "Go to Cardic Castle now!",
             "Catharin said: Cardic Castle fell.", "Catharin's sword", "A cat sat."]

    def test_pick_and_roundtrip(self):
        entries = [e for e, _ in dictpick.pick(self.texts, code_bytes=2)]
        self.assertEqual(entries[0], "Cardic Castle")
        self.assertIn("Catharin", entries)
        for t in self.texts:
            enc = dictpick.encode(t, entries)
            self.assertEqual(dictpick.expand(enc, entries), t)
        self.assertIn("A cat sat.", [dictpick.encode(t, entries) for t in self.texts])  # no partial-word hits

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            src, dct = Path(d, "s.txt"), Path(d, "dict.tsv")
            src.write_text("\n".join(self.texts), encoding="utf-8")
            self.assertEqual(dictpick.main(["pick", str(src), "--out", str(dct)]), 0)
            self.assertEqual(dictpick.main(["check", str(src), "--dict", str(dct)]), 0)


if __name__ == "__main__":
    unittest.main()
