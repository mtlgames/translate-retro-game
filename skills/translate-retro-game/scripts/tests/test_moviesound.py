"""moviesound.py on made-up sound: no movie, no ffmpeg."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import moviesound

RATE = moviesound.RATE


class MovieSound(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(1)
        t = np.arange(8 * RATE) / RATE  # a tune that never repeats, with a silent second
        self.tune = 6000 * np.sin(2 * np.pi * (200 * t + 45 * t ** 2)) * (1 + np.sin(5 * t)) / 2
        self.tune[3 * RATE:4 * RATE] = 0

    def problems(self, sound):
        return "; ".join(moviesound.compare(self.tune, sound)[0])

    def test_a_lossy_copy_passes(self):
        self.assertEqual(self.problems(self.tune * 0.9 + self.rng.normal(0, 25, len(self.tune))), "")

    def test_static_silence_cut_and_late_sound_fail(self):  # Eight Graves v1.0: static; Kenpuuchou: silent, early, cut
        static = self.tune.copy()
        static[RATE:2 * RATE] = self.rng.normal(0, 9000, RATE)
        self.assertIn("1 of 8 s differ: 1-2", self.problems(static))
        static = self.tune.copy()
        static[3 * RATE:4 * RATE] = self.rng.normal(0, 9000, RATE)
        self.assertIn("differ: 3-4", self.problems(static))
        mute = self.tune.copy()
        mute[5 * RATE:] = 0
        self.assertIn("3 of 8 s differ: 5-8", self.problems(mute))
        self.assertIn("length 8.00 s, now 6.00 s", self.problems(self.tune[:6 * RATE]))
        self.assertIn("out of step by up to +0.30 s", self.problems(np.concatenate([np.zeros(int(0.3 * RATE)), self.tune])))
        self.assertIn("differ", self.problems(self.tune[:0]))

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            for name, sound in (("jp", self.tune), ("en", self.tune), ("bad", self.tune[::-1]), ("none", self.tune[:0])):
                np.save(f"{d}/{name}.npy", np.stack([sound, sound], axis=1).astype(np.int16))

            def code(a, b):
                with contextlib.redirect_stdout(io.StringIO()):
                    return moviesound.main([f"{d}/{a}.npy", f"{d}/{b}.npy"])
            self.assertEqual([code("jp", "en"), code("jp", "bad"), code("jp", "none"), code("none", "en")], [0, 1, 1, 2])
            # a decoder that loses its place in the original drops the same sound from both: no proof
            with mock.patch.object(moviesound, "decode", return_value=(self.tune, "Invalid data found")):
                self.assertEqual(code("jp", "en"), 2)


if __name__ == "__main__":
    unittest.main()
