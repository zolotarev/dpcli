"""accept runs the quickest checks first and stops at the first FAIL; what did not run is named and never counts as passed."""
import json
import unittest

from helpers import Project


class FailFast(unittest.TestCase):
    CFG = {"checks": {"env": {"PIP_PROGRESS_BAR": "on"}}}

    def setUp(self):
        self.p = Project(self.CFG)
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        self.tc = self.p.copies / "proj" / "aa-AA-1"
        self.runs = self.p.tmp / "runs.txt"

    def task(self, **checks):
        """Each check logs its name when it runs, then runs its command."""
        args = [x for n, cmd in checks.items() for x in ("--check", n, f"echo {n} >> {self.runs}; {cmd}", "exit=0")]
        self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", ".", *args, cwd=self.mc)

    def commit(self, text):
        (self.tc / "a.txt").write_text(text)
        self.p.commit_all(text, cwd=self.tc)

    def accept(self, *a):
        """(code, output, names of the checks that ran)."""
        self.runs.write_text("")
        code, out, _ = self.p.run("accept", "AA-1", *a, cwd=self.mc)
        return code, out, self.runs.read_text().split()

    def note(self):
        return json.loads((self.mc / "docs/plan/aa/events.jsonl").read_text().splitlines()[-1])

    def durations(self, **sec):
        f = self.mc / "build/dpcli/AA-1/results.json"
        st = json.loads(f.read_text())
        for n, d in sec.items():
            st[n]["dur"] = d
        f.write_text(json.dumps(st))

    def test_quick_first_unknown_last(self):
        self.task(slow="true", quick="true")
        self.assertEqual(self.accept("--dry")[2], ["slow", "quick"])  # no history: the card's order
        self.durations(slow=50, quick=1)
        self.p.ok("task", "set", "AA-1", "--check", "added", f"echo added >> {self.runs}", "exit=0", cwd=self.mc)
        self.assertEqual(self.accept("--dry", "--fresh")[2], ["quick", "slow", "added"])

    def test_stops_and_continues(self):
        self.task(a="true", b="test -f ok.txt", c="true", d="true")
        code, out, ran = self.accept()
        self.assertEqual((code, ran), (1, ["a", "b"]), out)
        self.assertIn("NOT RUN 2: c, d", out)
        self.assertIn("--all", out)
        self.assertIn("AA-1: 1/4", out)
        ev = self.note()
        self.assertEqual(ev["ev"], "checked")
        self.assertTrue(ev["note"].startswith("1/4 "), ev["note"])
        self.assertIn("not run: c, d", ev["note"])
        self.assertEqual(sorted(ev["durs"]), ["a", "b"])
        self.assertEqual(self.accept("--dry")[2], ["b"])  # same code: the passed one is ready, the failed one again
        (self.tc / "ok.txt").write_text("x")
        self.p.commit_all("fix", cwd=self.tc)
        code, out, ran = self.accept()
        self.assertEqual((code, sorted(ran)), (0, ["a", "b", "c", "d"]), out)
        self.assertEqual(self.note()["ev"], "accepted")

    def test_all_and_baseline_run_everything(self):
        self.task(a="false", b="false", c="true")
        self.commit("x")
        for flag in ("--all", "--baseline"):
            code, out, ran = self.accept("--dry", "--fresh", flag)
            self.assertEqual((code, ran[:3]), (1, ["a", "b", "c"]), out)
            self.assertNotIn("NOT RUN", out)

    def test_parallel_running_ones_finish(self):
        self.task(bad="sleep 0.5; false", other="sleep 1", later="true", last="true")
        code, out, ran = self.accept("--dry", "-j", "2")
        self.assertEqual((code, sorted(ran)), (1, ["bad", "other"]), out)
        self.assertIn("PASS other", out)
        self.assertIn("NOT RUN 2: later, last", out)

    def test_old_pass_of_a_check_not_run_does_not_count(self):
        self.task(a="true", b="test ! -f bad.txt", c="true")
        self.assertEqual(self.accept("--dry")[0], 0)
        self.durations(a=1, b=2, c=3)
        (self.tc / "bad.txt").write_text("x")  # uncommitted: HEAD is the same, the passes are of other code
        code, out, ran = self.accept()
        self.assertEqual(ran, ["a", "b"])
        self.assertTrue(self.note()["note"].startswith("1/3 "), self.note()["note"])
        (self.tc / "bad.txt").unlink()
        self.assertEqual(sorted(self.accept("--dry")[2]), ["a", "b", "c"])

    def test_pass_on_uncommitted_work_is_not_reused_without_it(self):
        self.task(a="test -f wip.txt")
        (self.tc / "wip.txt").write_text("x")
        self.assertEqual(self.accept("--dry")[0], 0)
        (self.tc / "wip.txt").unlink()
        code, out, ran = self.accept("--dry")
        self.assertEqual((code, ran), (1, ["a"]), out)

    def test_result_of_uncommitted_work_does_not_count_later(self):
        self.task(a="test -f wip.txt", b="true")
        (self.tc / "wip.txt").write_text("x")
        code, out, _ = self.accept("--only", "a")
        self.assertEqual(code, 0, out)
        (self.tc / "wip.txt").unlink()  # clean again, same commit: a's PASS was of other code
        code, out, _ = self.accept("--only", "b")
        self.assertEqual(code, 0, out)
        self.assertIn("missing: a=stale", out)
        self.assertEqual(self.note()["ev"], "checked")

    def test_only_with_a_wrong_name(self):
        self.task(a="true", b="true")
        code, out, err = self.p.run("accept", "AA-1", "--only", "a", "--only", "typo", cwd=self.mc)
        self.assertEqual(code, 1)
        self.assertIn("typo", err)
        self.assertIn("a, b", err)

    def test_env_no_pager_no_progress_project_wins(self):
        self.task(a='test "$PAGER$GIT_PAGER$TQDM_DISABLE$PIP_PROGRESS_BAR" = catcat1on')
        code, out, _ = self.p.run("accept", "AA-1", "--dry", cwd=self.mc, env={"PAGER": "less"})
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
