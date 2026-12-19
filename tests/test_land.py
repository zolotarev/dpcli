"""Friction: accepting and merging one task took the coordinator 4-6 turns (event accepted, merge, accept --here, event
merged), finishing it took the executor 3-4 (sync, accept --dry, report --template, report with the results copied by
hand), each re-reading the whole context. land and report --check do the known steps in one call, stop at the first failure."""
import json
import unittest

from helpers import Project, git


class Task(unittest.TestCase):
    TYPE = "dp-writer"

    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        self.flag = self.p.tmp / "broken"  # the check fails while this file exists
        self.tc = self.task("AA-1", "a.txt")

    def task(self, tid, path, *extra):
        self.ok("task", "new", "aa", tid, "--type", self.TYPE, "--title", tid, "--goal", "g", "--scope", path,
                "--check", "c", f"test ! -e {self.flag}", "exit=0", *extra)
        tc = self.p.copies / "proj" / f"aa-{tid}"
        (tc / path).write_text(tid)
        self.p.commit_all(f"work {tid}", cwd=tc)
        return tc

    def ok(self, *args, cwd=None):
        return self.p.ok(*args, cwd=cwd or self.mc)

    def refused(self, *args, cwd=None):
        code, out, err = self.p.run(*args, cwd=cwd or self.mc)
        self.assertEqual(code, 1, out + err)
        return out + err

    def kinds(self, tid="AA-1"):
        ev = [json.loads(x) for x in (self.mc / "docs/plan/aa/events.jsonl").read_text().splitlines()]
        return [e["ev"] for e in ev if e.get("task") == tid]

    def merged(self, path="a.txt"):
        return (self.mc / path).exists()


class Land(Task):
    def test_accepted_task_lands_in_one_call(self):
        self.ok("task", "new", "aa", "AA-2", "--type", self.TYPE, "--title", "n", "--goal", "g", "--scope", "b.txt",
                "--check", "c", "true", "exit=0", "--after", "AA-1")
        self.ok("accept", "AA-1")
        out = self.ok("land", "AA-1")
        self.assertTrue(self.merged())
        self.assertEqual(self.kinds(), ["created", "accepted", "accepted", "merged"])  # second: the check after the merge
        self.assertIn("ready AA-2", out.splitlines()[-1])
        self.assertEqual(out.count("cards merged"), 1, out)  # one progress line to forward
        self.assertIn("already merged", self.refused("land", "AA-1"))

    def test_not_accepted_is_refused(self):
        self.assertIn("accept AA-1", self.refused("land", "AA-1"))
        self.flag.touch()
        self.refused("accept", "AA-1")
        self.assertIn("accept AA-1", self.refused("land", "AA-1", "--by-report"))  # checked, but with a FAIL
        self.assertFalse(self.merged())

    def test_commit_after_acceptance_is_refused(self):
        self.ok("accept", "AA-1")
        (self.tc / "a.txt").write_text("later")
        self.p.commit_all("later", cwd=self.tc)
        self.assertIn("1 commit(s) after acceptance", self.refused("land", "AA-1"))
        self.assertFalse(self.merged())

    def test_conflict_leaves_the_module_branch_alone(self):
        self.ok("accept", "AA-1")
        (self.mc / "a.txt").write_text("other")
        self.p.commit_all("other", cwd=self.mc)
        self.assertIn("conflict", self.refused("land", "AA-1"))
        self.assertEqual((self.mc / "a.txt").read_text(), "other")
        self.assertNotIn("merged", self.kinds())

    def test_fail_after_the_merge_is_not_merged_and_resumes(self):
        self.ok("accept", "AA-1")
        self.task("AA-2", "b.txt")
        self.ok("merge", "aa/AA-2")  # other code now: the check runs again after the merge
        self.flag.touch()
        self.assertIn("is merged into feature/aa, but its checks fail there", self.refused("land", "AA-1"))
        self.assertNotIn("merged", self.kinds())
        self.flag.unlink()
        self.ok("land", "AA-1")
        self.assertEqual(self.kinds()[-1], "merged")

    def test_long_checks_land_in_the_background(self):
        self.ok("accept", "AA-1")
        self.task("AA-2", "b.txt")
        self.ok("merge", "aa/AA-2")
        res = self.mc / "build/dpcli/AA-1/results.json"
        d = json.loads(res.read_text())
        d["c"]["dur"] = 500
        res.write_text(json.dumps(d))
        out = self.ok("land", "AA-1")
        self.assertIn("NOT done yet: land AA-1", out.splitlines()[-1])
        self.assertIn("job wait dp-accept-AA-1", out)
        self.assertNotIn("merged", self.kinds())
        self.ok("job", "wait", "dp-accept-AA-1", "60")
        self.assertEqual(self.kinds()[-1], "merged")


class LandReviewed(Task):
    TYPE = "dp-engineer"

    def test_by_report_or_by_review(self):
        self.ok("accept", "AA-1")
        self.assertIn("--by-report", self.refused("land", "AA-1"))
        self.ok("review", "AA-1", "--verdict", "rework", "--note", "x")
        self.refused("land", "AA-1", "--by-report")  # a rework verdict is not waived
        self.ok("accept", "AA-1")
        self.ok("review", "AA-1", "--verdict", "accept", "--note", "fine")
        self.ok("land", "AA-1")
        self.assertIn("by review", self.ok("log", "AA-1"))
        tc = self.task("AA-2", "b.txt")
        self.ok("accept", "AA-2")
        self.ok("land", "AA-2", "--by-report")
        self.assertIn("by report", self.ok("log", "AA-2"))
        self.assertTrue(tc.is_dir() and self.merged("b.txt"))

    def test_commit_after_review_is_refused_before_any_event(self):
        self.ok("accept", "AA-1")
        self.ok("review", "AA-1", "--verdict", "accept", "--note", "fine")
        (self.tc / "a.txt").write_text("later")
        self.p.commit_all("later", cwd=self.tc)
        self.assertIn("1 commit(s) after review", self.refused("land", "AA-1"))
        self.assertNotIn("accepted", self.kinds())


class ReportCheck(Task):
    def write(self, **kw):
        f = self.tc / "build/dpcli/AA-1/report.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"status": "done", "summary": "s", "id": "AA-1", **kw}))

    def saved(self):
        return json.loads((self.mc / "docs/plan/aa/tasks/AA-1.report.json").read_text())

    def test_syncs_checks_and_fills_the_report(self):
        (self.mc / "n.txt").write_text("n")
        self.p.commit_all("neighbour", cwd=self.mc)
        self.write()
        out = self.ok("report", "AA-1", "--check", cwd=self.tc)
        self.assertIn("AA-1: report done", out)
        self.assertTrue((self.tc / "n.txt").exists())
        r = self.saved()
        self.assertEqual([(c["name"], c["pass"]) for c in r["checks"]], [("c", True)])
        self.assertEqual(r["commits"], [git("log", "--no-merges", "--grep", "work AA-1", "--format=%h %s", cwd=self.tc)])

    def test_fail_files_nothing(self):
        self.write()
        self.flag.touch()
        out = self.refused("report", "AA-1", "--check", cwd=self.tc)
        self.assertIn("FAIL c", out)
        self.assertIn("not filed", out)
        self.assertNotIn("reported", self.kinds())

    def test_plain_report_takes_only_a_pass_on_the_committed_code(self):
        self.write()
        self.assertIn("missing check results: c", self.refused("report", "AA-1", cwd=self.tc))
        self.ok("accept", "AA-1", "--dry", cwd=self.tc)
        (self.tc / "a.txt").write_text("dirty")
        self.assertIn("missing check results: c", self.refused("report", "AA-1", cwd=self.tc))
        self.p.commit_all("more", cwd=self.tc)  # the result is of the older commit
        self.assertIn("missing check results: c", self.refused("report", "AA-1", cwd=self.tc))
        self.ok("accept", "AA-1", "--dry", cwd=self.tc)
        self.ok("report", "AA-1", cwd=self.tc)
        self.assertEqual(len(self.saved()["commits"]), 2)

    def test_own_results_are_kept(self):
        own = [{"name": "c", "value": "by hand", "pass": False}]
        self.write(checks=own, commits=["abc1234 x"])
        self.ok("accept", "AA-1", "--dry", cwd=self.tc)
        self.ok("report", "AA-1", cwd=self.tc)
        self.assertEqual((self.saved()["checks"], self.saved()["commits"]), (own, ["abc1234 x"]))

    def test_long_checks_report_from_the_background(self):
        self.write()
        res = self.tc / "build/dpcli/AA-1/results.json"
        res.write_text(json.dumps({"c": {"ok": True, "dur": 500}}))
        last = self.ok("report", "AA-1", "--check", cwd=self.tc).splitlines()[-1]
        self.assertIn("NOT done yet: report AA-1", last)  # the executor answered "reported" before the report was filed
        self.assertIn("job wait dp-accept-AA-1", last)
        self.assertNotIn("result in events", last)
        self.ok("job", "wait", "dp-accept-AA-1", "60", cwd=self.tc)
        self.assertEqual(self.kinds()[-1], "reported")


if __name__ == "__main__":
    unittest.main()
