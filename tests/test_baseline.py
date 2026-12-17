"""accept on the code before the task: --baseline (is a failure old) and --proves (do the tests fail without the change)."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import LIB, Project, git

sys.path.insert(0, str(LIB))
from dpcli import baseline  # noqa: E402

ERR = re.compile("error|fail", re.I)


class Compare(unittest.TestCase):
    def verdict(self, mine, base, ok=False, val="exit 1"):
        with tempfile.TemporaryDirectory() as d:
            logs = []
            for n, body in (("a", mine), ("b", base)):
                logs.append(Path(d) / n)
                logs[-1].write_text(f"$ cd /x/{n}\n$ run fail\n[exit 1, 3 s]\n\n{body}")
            return baseline.verdict(ok, val, *logs, ERR)

    def test_same_errors_despite_noise(self):
        self.assertEqual(self.verdict("\x1b[31ma.py:12:3 error X\x1b[0m (1.25 s)", "a.py:9:1 error X (3 s)")[0], "old")

    def test_another_error(self):
        state, text = self.verdict("error X\nerror Y", "error X\nerror: no test file")
        self.assertEqual(state, "mixed")
        self.assertIn("1 error line(s) are new: error Y", text)

    def test_nothing_to_compare(self):
        self.assertEqual(self.verdict("boom", "boom")[0], "unclear")
        self.assertEqual(self.verdict("error X", "error X", val="timeout 5 s")[0], "unclear")
        self.assertEqual(self.verdict("error X", "", ok=True)[0], "new")

    def test_moved(self):
        c = {"cmd": "cd /c/aa && cat /c/aa/x /c/aa-2/y", "cwd": "/c/aa/sub"}
        self.assertEqual(baseline.moved(c, "/c/aa", Path("/c/aa-base-1")),
                         {"cmd": "cd /c/aa-base-1 && cat /c/aa-base-1/x /c/aa-2/y", "cwd": "/c/aa-base-1/sub"})


class Accept(unittest.TestCase):
    CFG = None

    def setUp(self):
        self.p = Project(self.CFG)
        self.addCleanup(self.p.cleanup)
        (self.p.root / "a.txt").write_text("old\n")
        (self.p.root / "bad.txt").write_text("error: old one\n")
        self.p.commit_all("base")
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        self.tc = self.p.copies / "proj" / "aa-AA-1"

    def task(self, *args):
        self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", ".", *args, cwd=self.mc)
        (self.tc / "a.txt").write_text("new\n")

    def accept(self, *a):
        code, out, err = self.p.run("accept", "AA-1", *a, cwd=self.mc)
        self.assertEqual([x.name for x in self.tc.parent.glob("*-base-*")], [], "base copy left behind")
        self.assertNotIn("-base-", git("worktree", "list", cwd=self.p.root))
        return code, out, err

    def test_old_and_new_failures(self):
        self.task("--check", "old", "cat bad.txt; exit 1", "exit=0", "--check", "new", "grep old a.txt", "exit=0",
                  "--check", "fine", "true", "exit=0")
        code, out, _ = self.accept("--dry")
        self.assertNotIn("BASE", out)
        self.assertIn("accept AA-1 --baseline", out)
        code, out, err = self.accept("--baseline")
        self.assertEqual(code, 1, out)  # the verdict stays
        self.assertRegex(out, r"BASE baseline +old: not new: the base fails with the same errors")
        self.assertRegex(out, r"BASE baseline +new: new: passes on the base")
        self.assertNotIn("fine on the base", err)
        ev = [json.loads(x) for x in (self.mc / "docs/plan/aa/events.jsonl").read_text().splitlines()][-1]
        self.assertEqual(ev["ev"], "checked")
        self.assertIn("baseline=BASE:old: not new", ev["note"])
        _, out, err = self.accept("--baseline", "--dry")
        self.assertIn("not new", out)
        self.assertNotIn("on the base", err)  # kept for the same base
        self.assertIn("old on the base", self.accept("--baseline", "--dry", "--fresh")[2])
        next(self.p.root.parent.rglob("baseline/old.log")).unlink()  # logs cleaned up: run again, not a crash
        self.assertIn("old on the base", self.accept("--baseline", "--dry")[2])

    def test_proves(self):
        self.task("--check", "t", "sh tests/t.sh", "exit=0", "--proves", "t")
        self.assertIn("must fail without the change", self.p.ok("task", "show", "AA-1", cwd=self.mc))
        git("checkout", "--", "a.txt", cwd=self.tc)
        self.p.ok("task", "set", "AA-1", "--check", "t", "true", "exit=0", "--proves", "t", cwd=self.mc)
        self.assertRegex(self.accept("--dry")[1], r"SKIP proves +t: no changes of the task")
        self.p.ok("task", "set", "AA-1", "--check", "t", "sh tests/t.sh", "exit=0", "--proves", "t", cwd=self.mc)
        (self.tc / "a.txt").write_text("new\n")
        t = self.tc / "tests" / "t.sh"
        t.parent.mkdir()
        t.write_text("test -f a.txt\n")
        code, out, _ = self.accept("--dry")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"WARN proves +t: passes without the change")
        t.write_text("grep new a.txt\n")  # another test: the kept result does not count
        code, out, _ = self.accept("--dry")
        self.assertRegex(out, r"PASS proves +t: fails without the change")
        self.assertNotIn("on the base", self.accept("--dry")[2])

    def test_proves_unknown_check(self):
        code, _, err = self.p.run("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", ".",
                                  "--check", "t", "true", "exit=0", "--proves", "x", cwd=self.mc)
        self.assertNotEqual(code, 0)
        self.assertIn("--proves x: no such check", err)
        self.assertFalse(self.tc.exists())

    def test_set_proves(self):
        self.task("--check", "t", "true", "exit=0")
        self.p.ok("task", "set", "AA-1", "--proves", "t", cwd=self.mc)
        self.assertIn("WARN proves", self.accept("--dry")[1])


class BrokenSetup(Accept):
    """A base copy that is not set up must not look like an old failure."""
    CFG = {"worktree": {"setup": "case $DPCLI_COPY in *-base-*) exit 3;; esac"}}

    def test_old_and_new_failures(self):
        self.task("--check", "old", "exit 1", "exit=0")
        code, out, _ = self.accept("--baseline", "--dry")
        self.assertRegex(out, r"SKIP baseline +old: copy of the base not set up: worktree.setup: ERROR")
        self.assertNotIn("BASE", out)

    test_proves = test_set_proves = test_proves_unknown_check = None


if __name__ == "__main__":
    unittest.main()
