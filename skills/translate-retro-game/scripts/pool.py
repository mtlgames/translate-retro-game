"""Run many emulator jobs (tour blocks, viewer blocks, choice checks) with the limits measured to matter.

    from pool import run_pool, run_cmd, current, mark
    results = run_pool(names, lambda n: run_cmd(cmd_for(n), log_for(n)), key=lambda n: hash_of_inputs(n),
                       marker=lambda n: out / n / "done")

- Workers: default min(10, cores // 2). More than ~10 emulators made runs hang without finishing sooner.
- Timeout and retry: run_cmd kills the whole process tree on timeout (a hung emulator keeps its log open, so the
  folder can't be deleted until it is dead); run_pool retries a failed job once, alone at the end.
- Skip: a job whose `marker` file holds the same `key` is not run. Key = hash of that job's own inputs plus the
  engine/build code, so an edit reruns only the jobs it touches. The marker is written only after success.

`python pool.py --selftest`
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nostdin
from emu import SLOT_TAKEN, SLOT_WAIT

MAX_WORKERS = 10


def default_workers():
    return max(1, min(MAX_WORKERS, (os.cpu_count() or 2) // 2))


def kill_tree(proc):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def queued(log):
    """True while the log's last word on emulator slots is that the run waits for one."""
    text = Path(log).read_bytes()
    return text.rfind(SLOT_WAIT.encode()) > text.rfind(SLOT_TAKEN.encode())


def run_cmd(cmd, log, timeout):
    """Run cmd with output to `log`; return its exit code, or 124 after killing it at `timeout` seconds.
    Time queued for an emulator slot (other projects' runs hold them) doesn't count."""
    timeout *= 4 if os.environ.get("NULLREAD") else 1  # like emu.py's own
    with open(log, "wb") as f:
        proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT)
        end = time.time() + timeout
        while True:
            try:
                return proc.wait(timeout=max(0, min(1, end - time.time())))
            except subprocess.TimeoutExpired:
                if queued(log):
                    end = time.time() + timeout
                elif time.time() >= end:
                    kill_tree(proc)
                    return 124


def current(marker, key):
    try:
        return Path(marker).read_text(encoding="utf-8").strip() == str(key)
    except OSError:
        return False


def mark(marker, key):
    Path(marker).parent.mkdir(parents=True, exist_ok=True)
    Path(marker).write_text(str(key), encoding="utf-8")


def run_pool(names, run, workers=None, key=None, marker=None, retries=1, cost=None):
    """run(name) -> exit code (0 = ok). Returns {name: "ok" | "skipped" | "FAIL <code>"}.
    Longest jobs (by cost(name), default 0) start first; failures are retried after the pool drains."""
    workers = workers or default_workers()
    out = {}
    todo = []
    for n in names:
        if key and marker and current(marker(n), key(n)):
            out[n] = "skipped"
        else:
            todo.append(n)
    todo.sort(key=lambda n: -(cost(n) if cost else 0))

    def one(n):
        code = run(n)
        if code == 0 and key and marker:
            mark(marker(n), key(n))
        return n, code

    failed = []
    with ThreadPoolExecutor(workers) as ex:
        for n, code in ex.map(one, todo):
            if code == 0:
                out[n] = "ok"
            else:
                failed.append(n)
                out[n] = f"FAIL {code}"
    for _ in range(retries):
        again, failed = failed, []
        for n, code in map(one, again):  # alone: a hang under load often passes with the machine quiet
            out[n] = "ok" if code == 0 else f"FAIL {code}"
            if code != 0:
                failed.append(n)
    return out


class T(unittest.TestCase):
    def test_workers_capped(self):
        self.assertTrue(1 <= default_workers() <= MAX_WORKERS)

    def test_timeout_kills(self):
        with tempfile.TemporaryDirectory() as d:
            t = time.time()
            code = run_cmd([sys.executable, "-c", "import time; time.sleep(60)"], Path(d) / "log", 1)
            self.assertEqual(code, 124)
            self.assertLess(time.time() - t, 20)

    def test_time_in_the_slot_queue_does_not_count(self):
        job = "import time; print({!r}, flush=True); time.sleep(3); print({!r}, flush=True); time.sleep({})"
        with tempfile.TemporaryDirectory() as d:
            for after, want in ((0, 0), (60, 124)):  # queued then done; queued then hung
                cmd = [sys.executable, "-c", job.format(SLOT_WAIT, SLOT_TAKEN, after)]
                self.assertEqual(run_cmd(cmd, Path(d) / "log", 2), want)

    def test_skip_and_retry(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            calls = []

            def run(n):
                calls.append(n)
                return 1 if n == "b" and calls.count("b") == 1 else 0  # b fails once, then passes

            r = run_pool(["a", "b"], run, workers=2, key=lambda n: "k1", marker=lambda n: d / n / "done")
            self.assertEqual(r, {"a": "ok", "b": "ok"})
            self.assertEqual(calls.count("b"), 2)
            calls.clear()
            r = run_pool(["a", "b"], run, key=lambda n: "k1", marker=lambda n: d / n / "done")
            self.assertEqual(r, {"a": "skipped", "b": "skipped"})
            r = run_pool(["a", "b"], run, key=lambda n: "k2", marker=lambda n: d / n / "done")
            self.assertEqual(r, {"a": "ok", "b": "ok"})

    def test_persistent_failure_has_no_marker(self):
        with tempfile.TemporaryDirectory() as d:
            m = Path(d) / "x" / "done"
            r = run_pool(["x"], lambda n: 3, key=lambda n: "k", marker=lambda n: m)
            self.assertEqual(r, {"x": "FAIL 3"})
            self.assertFalse(m.exists())


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        unittest.main(argv=[sys.argv[0]])
    print(__doc__)
