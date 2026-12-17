"""prune_runs.py: drops frames of past rounds, keeps logs and cited files, lists only without --yes."""
import os
import sys
import tempfile
import unittest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import prune_runs  # noqa: E402


class PruneRunsTest(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        for p in ("cover/r1/s01/f000090.png", "cover/r1/s01/log.txt", "cover/r1/s01/a.ppst",
                  "cover/r1/s02/f000090.png", "cover/r1/s02/ppsspp.log", "cover/r1/s03/sheet.png",
                  "cover/r2/s01/f000090.png"):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write("x")
        with open("status.md", "w") as f:
            f.write("bug seen in work: cover/r1/s02 frame 90; also cover/r1/s03/sheet.png\n")

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def test_dry_run_deletes_nothing(self):
        prune_runs.main(["cover/r1"])
        self.assertTrue(os.path.exists("cover/r1/s01/f000090.png"))

    def test_prunes_frames_keeps_logs_and_cited(self):
        prune_runs.main(["cover/r1", "--refs", "status.md", "--yes"])
        self.assertFalse(os.path.exists("cover/r1/s01/f000090.png"))
        self.assertFalse(os.path.exists("cover/r1/s01/a.ppst"))
        self.assertTrue(os.path.exists("cover/r1/s01/log.txt"))
        self.assertTrue(os.path.exists("cover/r1/s02/ppsspp.log"))
        self.assertTrue(os.path.exists("cover/r1/s02/f000090.png"))  # its dir is cited
        self.assertTrue(os.path.exists("cover/r1/s03/sheet.png"))  # cited by path
        self.assertTrue(os.path.exists("cover/r2/s01/f000090.png"))  # round not named

    def test_rundir_itself_cited_does_not_keep_all(self):
        with open("status.md", "a") as f:
            f.write("round cover/r1 done\n")
        prune_runs.main(["cover/r1", "--refs", "status.md", "--yes"])
        self.assertFalse(os.path.exists("cover/r1/s01/f000090.png"))

    def test_prefix_is_not_a_citation(self):
        with open("status.md", "w") as f:
            f.write("cover/r1/s0 only\n")
        prune_runs.main(["cover/r1", "--refs", "status.md", "--yes"])
        self.assertFalse(os.path.exists("cover/r1/s01/f000090.png"))


if __name__ == "__main__":
    unittest.main()
