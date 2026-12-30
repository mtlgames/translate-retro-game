"""Exercise the review launcher without starting a CLI or touching the keyring."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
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
            with patch.object(sys, "argv", argv), patch.object(sys, "stdin", stdin), \
                 patch("shutil.which", side_effect=lambda name: name), \
                 patch("review_agent.call", return_value=(0, b"Approved")) as run:
                review_agent.main()
            run.assert_called_once()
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
        self.assertEqual(call.args[1], b"")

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
                child = call.args[2]
                if child is None:
                    child = os.environ
                self.assertEqual(child.get("SSH_CONNECTION"), expected)
                self.assertEqual(child["KEEP"], "yes")
                self.assertEqual(os.environ["SSH_CONNECTION"], connection)
                if agent == "claude":
                    self.assertEqual(call.args[1], b"test")

    def agent(self, body, report=None, timeout=60):
        """call() on a stand-in agent: exit code, stdout, seconds."""
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "agent.py"
            script.write_text("import subprocess, sys, time\nfrom pathlib import Path\n" + body, encoding="utf-8")
            report = report and Path(d) / report
            t = time.time()
            code, out = review_agent.call([sys.executable, str(script), str(report)], b"brief", None, timeout, report)
            return code, out, time.time() - t

    def test_a_child_left_behind_does_not_hang_the_review(self):
        code, out, took = self.agent("subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])\n"
                                     "print(sys.stdin.read() + ' Approved')")
        self.assertEqual((code, out.strip()), (0, b"brief Approved"))
        self.assertLess(took, 15)

    def test_a_hung_agent_is_stopped(self):
        with patch.object(review_agent, "GRACE", 1), patch("subprocess.Popen", wraps=subprocess.Popen) as popen:
            hung = "Path(sys.argv[1]).write_text('Approved')\ntime.sleep(60)"
            self.assertEqual(self.agent(hung, "r.md")[0], 0)  # its report is there: the review counts
            self.assertEqual(popen.call_args_list[0].kwargs["creationflags"], review_agent.LOW_PRIORITY)
            self.assertEqual(self.agent("time.sleep(60)", "r.md", timeout=2)[0], 124)
