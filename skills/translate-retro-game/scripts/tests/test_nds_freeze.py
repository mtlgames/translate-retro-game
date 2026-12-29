"""nullread.py and melon.py, the NDS console-freeze gates: no ROM, no emulator."""
import contextlib
import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import melon
import nullread

# stands in for a tour: one run per scene, hits as the ROM's text says, "rc" its exit code
TOUR = """import os, sys
rom, out = sys.argv[1:]
for n, line in enumerate(open(rom).read().splitlines()):
    if line.startswith("rc"):
        sys.exit(int(line[2:]))
    scene, *hits = line.split(";")
    with open(os.path.join(os.environ["NULLREAD"], f"{n}.txt"), "w") as f:
        f.write(f"0\\t{os.path.join(out, scene)}\\n" + "".join(h + "\\n" for h in hits))
"""
SHARED = "NULLREAD 28 00000010 pc=02045740 lr=020c59e4"
OURS = "NULLREAD 69 00000000 pc=0201c964 lr=020cc180"


class NullRead(unittest.TestCase):
    def gate(self, original, built, *extra):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for name, text in (("tour.py", TOUR), ("jp.nds", original), ("en.nds", built)):
                (d / name).write_text(text)
            args = [str(d / "jp.nds"), str(d / "en.nds"), f'"{(d / "tour.py").as_posix()}" {{rom}} {{out}}', "--out", str(d / "w"), *extra]
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                codes = [nullread.main(args) for _ in range(2)]
            return codes, said.getvalue(), (d / "w/original0").exists()

    def test_only_hits_the_original_lacks_fail(self):
        codes, said, _ = self.gate(f"a;{SHARED}\nb", f"a;{SHARED}\nb;{OURS}")
        self.assertEqual(codes, [1, 1])
        self.assertIn(f"b\t{OURS}", said)
        self.assertNotIn(f"a\t{SHARED}", said)
        self.assertEqual(self.gate("b", f"b;{OURS}", "--allow", "0201c964")[0], [0, 0])
        codes, said, _ = self.gate(f"a;{SHARED}", f"a;{SHARED.replace(' 28 ', ' 31 ')}")   # another frame, same access
        self.assertEqual(codes, [0, 0])
        self.assertIn("passed before", said)
        self.assertEqual(self.gate(f"a;{SHARED}\nb", f"a\nb;{SHARED}")[0], [1, 1])         # not on the same route

    def test_no_hits_need_no_original_and_no_runs_prove_nothing(self):
        self.assertEqual(self.gate("rc9", "a\nb")[::2], ([0, 0], False))
        self.assertEqual(self.gate("a", "")[0], [2, 2])
        self.assertEqual(self.gate("a", "a\nrc1")[0], [2, 2])
        self.assertEqual(self.gate("a", f"a;{OURS}\nrc1")[0], [1, 1])   # a tour that stops on its hits still lists them


class Melon(unittest.TestCase):
    def test_verdict(self):
        moving = [[bytes([n])] for n in range(9)]
        self.assertIsNone(melon.verdict("PU region 0\n", moving))
        self.assertIn("data abort (0201C96C)", melon.verdict("x\nARM9: data abort (0201C96C)\n", moving))
        self.assertIn("same picture", melon.verdict("", moving + [moving[0]] * 6))
        self.assertIsNone(melon.verdict("", moving + [moving[0]] * 5))
        self.assertIn("too short", melon.verdict("", moving[:3]))

    def test_a_clean_run_passes_only_once_looked_at(self):  # Houkago Shounen: a route stuck at the name entry ran clean
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            d = Path(d)
            (d / "a.nds").write_bytes(b"rom")
            (d / "r.txt").write_text("6 a\n30 -\n")
            args = [str(d / "a.nds"), "--route", str(d / "r.txt"), "--out", str(d)]
            self.assertEqual(melon.main([*args, "--confirm"]), 2)      # nothing played yet
            steps = [[6, "a"], [30, "-"]] + [[6, "a"], [54, "-"]] * 60
            (d / "clean.txt").write_text(hashlib.sha1(b"rom" + repr(steps).encode()).hexdigest())
            self.assertEqual([melon.main(args), melon.main([*args, "--confirm"]), melon.main(args)], [2, 0, 0])
            (d / "a.nds").write_bytes(b"new build")
            self.assertEqual(melon.main([*args, "--confirm"]), 2)


if __name__ == "__main__":
    unittest.main()
