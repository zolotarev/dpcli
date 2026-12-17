"""Frictions: accept named an unrelated stderr line as the failure; a leftover background process hung the check;
job start "a; b" exited 127; waiting for a lock looked like a hung test."""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from helpers import Project

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from dpcli.util import run_bash  # noqa: E402


def running(pattern):
    return subprocess.run(["pgrep", "-x", "-f", pattern], capture_output=True, text=True).stdout.split()


class FailureOutput(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "init", "aa", "--code", "AA")

    def accept(self, cmd, *args, timeout="30"):
        self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--scope", "src", "--check", "c", cmd,
                  "exit=0", "--check-timeout", "c", timeout, "--no-copy")
        return self.p.run("accept", "AA-1", "--fg", *args)[:2]

    def test_failure_is_shown_not_the_stderr_warning(self):
        cmd = "echo 'WARNING: pip as root' >&2; echo 'FAILED test_x - 1 == 2'; echo '1 failed, 3 passed'; exit 1"
        code, out = self.accept(cmd, "--dry")
        self.assertEqual(code, 1)
        self.assertIn("exit 1 · 1 failed, 3 passed", out)
        self.assertIn("FAILED test_x - 1 == 2", out)
        self.assertNotIn("FAILED test_x", self.p.run("accept", "AA-1", "--fg")[1])  # the coordinator: the table only

    def test_first_error_and_tail_of_a_long_output(self):
        _, out = self.accept("echo start; echo 'error: no foo.h'; seq 1 500; printf 'load 1%%\\rload 100%%\\n'; exit 2", "--dry")
        self.assertIn("error: no foo.h", out)
        self.assertIn("\n  500\n", out)
        self.assertNotIn("\n  400\n", out)
        self.assertIn("\n  load 100%\n", out)
        n = next(int(x.split(":")[0]) for x in out.splitlines() if "error: no foo.h" in x and x.strip()[0].isdigit())
        log = (self.p.root / "build" / "dpcli" / "AA-1" / "c.log").read_text().splitlines()
        self.assertIn("error: no foo.h", log[n - 1])

    def test_timeout_names_its_limit(self):
        self.assertIn("timeout 1 s (--check-timeout)", self.accept("echo begun; sleep 20", "--dry", timeout="1")[1])

    def test_background_process_neither_hangs_nor_outlives_the_check(self):
        t = time.time()
        code, out = self.accept("sleep 41.75 & echo ok", "--dry")
        self.assertEqual(code, 0, out)
        self.assertLess(time.time() - t, 15)
        self.assertEqual(running("sleep 41.75"), [])


class RunBash(unittest.TestCase):
    def test_late_writer_is_waited_for(self):
        self.assertEqual(run_bash("echo a > >(sleep 0.5; cat)", 10), (0, "a\n"))

    def test_reopened_stderr_keeps_earlier_output(self):
        self.assertEqual(run_bash("echo a; echo b > /dev/stderr; echo c", 10), (0, "a\nb\nc\n"))

    def test_setup_may_leave_a_daemon(self):
        code, _ = run_bash("sleep 42.75 & true", 10, keep_bg=True)
        pids = running("sleep 42.75")
        for pid in pids:
            os.kill(int(pid), 15)
        self.assertEqual((code, len(pids)), (0, 1))


class JobCommand(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def test_quoted_command_line(self):
        self.p.ok("job", "start", "j", "20", "--no-tmux", "echo a; exit 3")
        code, out, _ = self.p.run("job", "wait", "j", "20")
        self.assertEqual(code, 3, out)
        code, out, _ = self.p.run("lock", "cpu", "me", "--", "echo b; exit 4")
        self.assertEqual((code, out.strip()), (4, "b"))

    def test_busy_lock_names_its_holder(self):
        first = subprocess.Popen([sys.executable, str(self.p.cli), "lock", "gpu", "first", "--", "bash", "-c", "echo in; sleep 2"],
                                 cwd=self.p.root, env=self.p.env(), stdout=subprocess.PIPE, text=True)
        self.addCleanup(first.stdout.close)
        self.addCleanup(first.wait)
        self.assertEqual(first.stdout.readline(), "in\n")
        code, _, err = self.p.run("lock", "gpu", "second", "--", "true")
        self.assertEqual(code, 0)
        self.assertEqual(err.count("lock gpu: waiting, held by first"), 1)


if __name__ == "__main__":
    unittest.main()
