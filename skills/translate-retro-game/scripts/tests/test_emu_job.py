"""emu.kill_with_us: an emulator dies with emu.py even when emu.py is hard-killed (no cleanup code runs)."""
import os
import subprocess
import sys
import time

import pytest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = ("import subprocess, sys, time; sys.path.insert(0, sys.argv[1]); import emu; "
          "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
          "emu.kill_with_us(p.pid); print(p.pid, flush=True); time.sleep(60)")


@pytest.mark.skipif(os.name != "nt", reason="job objects are Windows only")
def test_child_dies_with_killed_parent():
    par = subprocess.Popen([sys.executable, "-c", PARENT, SCRIPTS], stdout=subprocess.PIPE, text=True)
    child = int(par.stdout.readline())
    par.kill()  # TerminateProcess
    par.wait()
    time.sleep(1)
    out = subprocess.run(["tasklist", "/FI", f"PID eq {child}"], capture_output=True, text=True).stdout
    assert str(child) not in out
