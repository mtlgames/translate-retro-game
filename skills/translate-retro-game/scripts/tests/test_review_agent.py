"""Exercise the review launcher without starting a CLI or touching the keyring."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_agent


class ReviewAgent(unittest.TestCase):
    def launch(self, spec, prompt="test", images=()):
        with tempfile.TemporaryDirectory(prefix="review test ") as d:
            out = Path(d) / "report.md"
            argv = ["review_agent.py", spec, "--out", str(out)]
            for image in images:
                argv.extend(["--image", image])
            stdin = io.TextIOWrapper(io.BytesIO(prompt.encode("utf-8")))
            result = subprocess.CompletedProcess([], 0, b"Approved")
            with patch.object(sys, "argv", argv), patch.object(sys, "stdin", stdin), \
                 patch("shutil.which", side_effect=lambda name: name), \
                 patch("subprocess.run", return_value=result) as run:
                review_agent.main()
            run.assert_called_once()
            self.assertEqual(run.call_args.kwargs["creationflags"],
                             getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
            self.assertEqual(out.read_text(encoding="utf-8"), "Approved")
            prompt_file = out.with_name("report.md.prompt.md")
            if prompt_file.exists():
                self.assertIn(prompt_file.resolve().as_posix(), run.call_args.args[0][-1])
                self.assertIn(prompt, prompt_file.read_text(encoding="utf-8"))
                for image in images:
                    self.assertIn(image, prompt_file.read_text(encoding="utf-8"))
            return run.call_args

    def test_antigravity_large_prompt_and_image(self):
        call = self.launch("antigravity:gemini-4-neon-high:high", "辞書" * 20000, ["qa shots/one.png"])
        cmd = call.args[0]
        self.assertEqual(cmd[:-1], ["agy", "--mode", "plan", "--model", "gemini-4-neon-high", "--effort", "high"])
        self.assertTrue(cmd[-1].startswith("-p="))
        self.assertIn("report.md.prompt.md", cmd[-1])
        self.assertNotIn("辞書", cmd[-1])
        self.assertEqual(call.kwargs["input"], b"")

    def test_only_orca_local_antigravity_omits_ssh_marker(self):
        marker = "127.0.0.1 0 127.0.0.1 0"
        remote = "192.0.2.1 41000 192.0.2.2 22"
        loopback = "127.0.0.1 41000 127.0.0.1 22"
        for agent, terminal, connection, expected in [
            ("antigravity", "Orca", marker, None),
            ("antigravity", "Orca", remote, remote),
            ("antigravity", "Orca", loopback, loopback),
            ("antigravity", "other", marker, marker),
            ("claude", "Orca", marker, marker),
        ]:
            env = {"TERM_PROGRAM": terminal, "SSH_CONNECTION": connection, "KEEP": "yes"}
            with self.subTest(agent=agent, terminal=terminal, connection=connection), patch.dict(os.environ, env):
                call = self.launch(agent)
                child = call.kwargs.get("env")
                if child is None:
                    child = os.environ
                self.assertEqual(child.get("SSH_CONNECTION"), expected)
                self.assertEqual(child["KEEP"], "yes")
                self.assertEqual(os.environ["SSH_CONNECTION"], connection)
                if agent == "claude":
                    self.assertEqual(call.kwargs["input"], b"test")
