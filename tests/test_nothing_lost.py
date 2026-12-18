"""Review remarks tracked up to deliver, checks.always, warnings about scope."""
import json
import unittest

from helpers import Project

MAJOR = {"file": "a.txt", "line": 1, "severity": "major", "what": "archived items not filtered", "fix": "filter"}
MINOR = {**MAJOR, "severity": "minor", "what": "wording"}


class Base(unittest.TestCase):
    CFG = None

    def setUp(self):
        self.p = Project(self.CFG)
        self.addCleanup(self.p.cleanup)
        for f in ("a.txt", "src/billing.py", "src/cart.py", "lib/deep/money.py"):
            (self.p.root / f).parent.mkdir(parents=True, exist_ok=True)
            (self.p.root / f).write_text("x\n")
        self.p.commit_all("base")
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        self.tc = self.p.copies / "proj" / "aa-AA-1"

    def task(self, *args, scope=("a.txt",)):
        return self.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g",
                       *[x for s in scope for x in ("--scope", s)], "--check", "c", "true", "exit=0", *args)

    def ok(self, *a, **kw):
        return self.p.ok(*a, cwd=self.mc, **kw)

    def fails(self, *a, **kw):
        code, out, err = self.p.run(*a, cwd=self.mc, **kw)
        self.assertNotEqual(code, 0, out)
        return err


class Remarks(Base):
    def setUp(self):
        super().setUp()
        self.task()
        (self.tc / "a.txt").write_text("y\n")
        self.p.commit_all("work", cwd=self.tc)

    def review(self, *issues, verdict="accept"):
        return self.ok("review", "AA-1", "--verdict", verdict, "--from", "-", input=json.dumps({"summary": "s", "issues": issues}))

    def close(self):
        self.ok("event", "AA-1", "accepted")
        self.ok("merge", "aa/AA-1")

    def test_open_until_resolved(self):
        out = self.review(MINOR, {**MAJOR, "resolved": "by the reviewer itself"})
        self.assertIn("1 major remark(s) stay open", out)
        self.close()
        self.assertIn("! AA-1 review remark 2: a.txt — archived items not filtered", self.ok("status", "aa"))
        self.assertIn("AA-1: review remark 2 open", self.fails("deliver", "aa", "--dry"))
        self.assertIn("no remark 3", self.fails("review", "AA-1", "--resolve", "3", "x"))
        self.assertIn("AA-9", self.fails("review", "AA-1", "--resolve", "2", "AA-9"))  # no such task
        self.assertIn("reason", self.fails("review", "AA-1", "--resolve", "2", " "))
        self.ok("review", "AA-1", "--resolve", "2", "archive is removed in the next module")
        self.assertIn("resolved: archive is removed", self.ok("review", "AA-1", "--show"))
        self.assertNotIn("remark", self.ok("status", "aa"))
        self.assertIn("remark 2 → archive is removed", self.ok("log", "AA-1"))
        self.ok("deliver", "aa", "--into", "main", "--no-review")
        self.assertIn("- archived items not filtered → archive is removed", (self.p.root / "docs/plan/aa/summary.md").read_text())

    def test_force_leaves_a_trace(self):
        self.review(MAJOR)
        self.close()
        self.ok("deliver", "aa", "--into", "main", "--no-review", "--force")
        self.assertIn("- archived items not filtered → open", (self.p.root / "docs/plan/aa/summary.md").read_text())

    def test_what_does_not_block(self):
        self.review(MAJOR, verdict="rework")
        self.assertNotIn("remark", self.ok("status", "aa"))
        self.review(MINOR)
        self.close()
        self.ok("deliver", "aa", "--into", "main", "--no-review", "--dry")
        f = self.mc / "docs/plan/aa/tasks/AA-1.review.json"  # recorded by an older dpcli
        f.write_text(json.dumps({"verdict": "accept", "summary": "s", "issues": [MAJOR]}))
        self.assertNotIn("remark", self.ok("status", "aa"))
        self.ok("deliver", "aa", "--into", "main", "--no-review", "--dry")


class Always(Base):
    CFG = {"checks": {"always": [{"name": "lint", "cmd": "grep x a.txt", "expect": "exit=0"}, {"name": "c", "cmd": "false"}]}}

    def test_added_to_every_card(self):
        self.task()
        self.assertIn("lint", self.ok("task", "show", "AA-1"))
        code, out, _ = self.p.run("accept", "AA-1", cwd=self.mc)
        self.assertEqual(code, 0, out)  # the card's own `c` replaces the common one
        self.assertRegex(out, r"PASS lint")
        self.assertIn("AA-1: 2/2", out)
        (self.tc / "a.txt").write_text("y\n")
        code, out, _ = self.p.run("accept", "AA-1", cwd=self.mc)
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"FAIL lint")
        self.assertEqual([c["name"] for c in json.loads((self.mc / "docs/plan/aa/tasks/AA-1.json").read_text())["accept"]], ["c"])


class AlwaysBroken(Base):
    CFG = {"checks": {"always": [{"cmd": "true"}]}}

    def test_error_names_the_setting(self):
        self.task()
        self.assertIn("config checks.always", self.fails("accept", "AA-1"))


class Scope(Base):
    def test_unknown_paths(self):
        out = self.task("--dont-touch", "secrets/", scope=("src/biling.py", "src/money.py", "src/cart.py — totals", "new/*.md", "lib"))
        self.assertIn("scope «src/biling.py» matches no file of feature/aa (did you mean src/billing.py?) — fine for a new file", out)
        self.assertIn("«src/money.py» matches no file of feature/aa (did you mean lib/deep/money.py?)", out)
        self.assertIn("scope «new/*.md» matches no file of feature/aa — fine", out)
        self.assertIn("dont_touch «secrets/» matches no file of feature/aa — protects nothing", out)
        self.assertNotIn("cart", out)
        self.assertNotIn("«lib»", out)

    def test_shared_with_an_unfinished_task(self):
        self.assertNotIn("shared", self.task(scope=("src/*.py", "new.md")))
        out = self.task(scope=("src/cart.py", "new.md"))
        self.assertIn("scope shared with AA-1 (created): src/cart.py, new.md", out)
        self.assertIn("shared with AA-2", self.ok("task", "set", "AA-1", "scope+=README.md"))
        self.assertNotIn("shared", self.ok("task", "set", "AA-1", "scope=README.md"))
        self.ok("event", "AA-2", "cancelled")
        self.assertNotIn("shared", self.task(scope=("src/cart.py",)))


if __name__ == "__main__":
    unittest.main()
