"""ocr_jp.py: flat frames skipped; without rapidocr it lists the rest and exits 0."""
import builtins
from contextlib import redirect_stdout, redirect_stderr
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ocr_jp


class OcrJp(unittest.TestCase):
    def test_prefilter_without_ocr(self):
        real_import = builtins.__import__

        def no_ocr(name, *a, **k):
            if name == "rapidocr_onnxruntime":
                raise ImportError(name)
            return real_import(name, *a, **k)

        with tempfile.TemporaryDirectory() as d:
            Image.new("RGB", (64, 64)).save(Path(d, "fade.png"))
            im = Image.new("RGB", (64, 64))
            ImageDraw.Draw(im).rectangle((8, 8, 40, 20), fill="white")
            im.save(Path(d, "box.png"))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("builtins.__import__", no_ocr), redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(ocr_jp.main([d, "--out", str(Path(d, "o.tsv"))]), 0)
            self.assertIn("not installed", err.getvalue())
            self.assertIn("2 frames, 1 flat, 1 to check", out.getvalue())
            self.assertIn("box.png", Path(d, "o.tsv").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
