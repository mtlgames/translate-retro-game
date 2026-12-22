"""boxcmp: planted defects in a drawn box must never come out ok.   python -X utf8 tests/test_boxcmp.py"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import boxcmp as b  # noqa: E402

FONT = {c: b.glyph(4, r) for c, r in {
    " ": ".../.../.../.../...", "a": "###/#.#/###/#.#/#.#", "b": "##./#.#/##./#.#/##.", "c": "###/#../#../#../###",
    "l": "#../#../#../#../###", ".": ".../.../.../.../#.."}.items()}
AREA, AT, PITCH, OFF = (2, 2, 40, 16), (4, 4), 7, (36, 12, 6, 6)
LINES = [("1", "ab c"), ("2", "abba\\nca."), ("3", "ab c"), ("4", "ab cab")]


def frame(text="", at=AT):
    a = np.full((24, 48, 3), 30, np.uint8)
    a[14:16, 38:40] = 255  # the page icon, inside the keep-off rect
    for n, row in enumerate(text.split("\n")):
        for k, ch in enumerate(row):
            _, ys, xs, _, _ = FONT[ch]
            a[ys + at[1] + n * PITCH, xs + at[0] + 4 * k] = 250
    return a


def run(*frames, lines=LINES):
    out, problems = b.check([(str(i), f) for i, f in enumerate(frames)], lines, FONT, AT, PITCH, AREA, keep_off=[OFF])
    return [s for _, s, _ in out], [i for _, _, i in out], [p for p in problems if "NOT SHOWN" not in p]


class BoxCmp(unittest.TestCase):
    def test_clean_scene(self):
        full = [frame("ab"), frame("ab c"), frame(), frame("abba\nca."), frame("ab c"), frame("ab cab")]
        self.assertEqual(run(*full), (["typing", "ok", "blank", "ok", "ok", "ok"], ["1", "1", "", "2", "3", "4"], []))

    def test_planted_defects(self):
        clip = frame("abba\nca.")
        clip[8, 4:7] = 30
        stray = frame("ab c")
        stray[16, 30] = 255
        for name, f in {"wrong glyph": frame("abbc\nca."), "clipped": clip, "bad wrap": frame("ab\nba ca."),
                        "shifted": frame("ab c", (5, 4)), "one row low": frame("ab c", (4, 5)), "stray ink": stray,
                        "stale string": frame("cab"), "no break": frame("abba ca.")}.items():
            states, _, problems = run(f)
            self.assertNotEqual(states, ["ok"], name)
            self.assertTrue(problems, name)

    def test_line_that_never_completes(self):
        for tail in (frame(), frame("cab"), None):
            problems = run(*[f for f in (frame("ab "), tail) if f is not None], lines=[("1", "ab c"), ("2", "cab")])[2]
            self.assertIn("CUT OFF", problems[0])
        _, problems = b.check([("0", frame("ab c"))], LINES[:2], FONT, AT, PITCH, AREA, keep_off=[OFF])
        self.assertEqual(problems, ["2: NOT SHOWN complete in this scene"])

    def test_line_that_cannot_fit(self):
        for text, why in {"abcabcabca": "OVERFLOW", "a\\nabcabcaba": "OVERFLOW", "aXb": "no glyph"}.items():
            _, problems = b.check([("0", frame())], [("1", text)], FONT, AT, PITCH, AREA, keep_off=[OFF])
            self.assertIn(why, problems[0])

    def test_art_in_the_box(self):
        clean, art, soft = frame("ab c"), frame("ab c"), frame("ab c")
        art[10, 30] = (90, 60, 120)  # a portrait behind the plate: not ink, not the box's colour
        soft[4, 5] = 140  # a blended pixel of the "a"
        font = {**FONT, "a": b.glyph(4, "#?#/#.#/###/#.#/#.#")}
        for f, state in ((clean, "ok"), (art, "MISMATCH"), (soft, "ok")):
            out, _ = b.check([("0", f)], [("1", "ab c")], font, AT, PITCH, AREA, keep_off=[OFF], paper=(30, 30, 30))
            self.assertEqual(out[0][1], state)
        empty = frame()
        empty[10, 30] = (90, 60, 120)
        out, _ = b.check([("0", empty)], [("1", "ab c")], font, AT, PITCH, AREA, keep_off=[OFF], paper=(30, 30, 30))
        self.assertEqual(out[0][1], "MISMATCH")

    def test_window_shapes(self):
        left = frame("ab c")
        left[2:6, 46] = (0, 200, 255)  # a piece of an older plate, outside the text area
        self.assertEqual(b.shapes([("0", frame("ab")), ("1", left), ("2", frame("cab"))], (0, 200, 255)), [["0", "2"], ["1"]])


if __name__ == "__main__":
    unittest.main()
