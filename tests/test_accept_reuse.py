"""Frictions: the same checks ran up to four times per task (executor --dry, coordinator, reviewer, after merge) —
a passing result on the same tree is reused; files outside scope cost a rework round — now a warning."""
import json
import unittest

from helpers import Project


class Reuse(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        # each run of the check appends a line to a file outside the repository: the count = how many times it ran
        self.runs = self.p.tmp / "runs.txt"
        out = self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--scope", "src/",
                        "--check", "c", f"echo x >> {self.runs}", "exit=0", cwd=self.mc)
        self.tid = out.split(":")[0]
        self.tc = self.p.copies / "proj" / f"aa-{self.tid}"
        (self.tc / "src").mkdir()
        (self.tc / "src" / "a.py").write_text("x", encoding="utf-8")
        self.p.commit_all("work", cwd=self.tc)

    def count(self):
        return len(self.runs.read_text().splitlines()) if self.runs.exists() else 0

    def test_dry_pass_is_reused_by_the_coordinator(self):
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        out = self.p.ok("accept", self.tid, cwd=self.mc)
        self.assertEqual(self.count(), 1, out)
        self.assertIn("reused", out)
        self.assertIn("accepted", self.p.ok("log", self.tid, cwd=self.mc))

    def test_new_commit_dirty_tree_changed_check_or_fresh_rerun(self):
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.p.ok("accept", self.tid, "--dry", "--fresh", cwd=self.tc)
        self.assertEqual(self.count(), 2)
        (self.tc / "src" / "a.py").write_text("y", encoding="utf-8")  # uncommitted
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.assertEqual(self.count(), 3)
        self.p.commit_all("more", cwd=self.tc)
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.assertEqual(self.count(), 4)
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.assertEqual(self.count(), 4)
        self.p.ok("task", "set", self.tid, "--drop-check", "c", cwd=self.mc)
        self.p.ok("task", "set", self.tid, "--check", "c", f"echo y >> {self.runs}", "exit=0", cwd=self.mc)
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.assertEqual(self.count(), 5)

    def merge(self, tid):
        self.p.ok("merge", f"aa/{tid}", cwd=self.mc)
        return self.p.ok("accept", tid, "--here", cwd=self.mc)

    def neighbour(self):
        """Another task merged into the module branch."""
        out = self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "N", "--scope", "n/", "--check", "c",
                        "true", "exit=0", cwd=self.mc)
        tid = out.split(":")[0]
        tc = self.p.copies / "proj" / f"aa-{tid}"
        (tc / "n.txt").write_text("n", encoding="utf-8")
        self.p.commit_all("n", cwd=tc)
        self.p.ok("merge", f"aa/{tid}", cwd=self.mc)

    def test_merge_of_the_checked_code_is_not_rerun(self):
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.p.ok("accept", self.tid, cwd=self.mc)
        self.assertIn("reused", self.merge(self.tid))  # the module branch differs by the journal only
        self.assertEqual(self.count(), 1)
        ev = [json.loads(x) for x in (self.mc / "docs/plan/aa/events.jsonl").read_text().splitlines()]
        self.assertEqual([e.get("reused") for e in ev if e["ev"] == "accepted"], [1, 1])
        (self.mc / "late.txt").write_text("x", encoding="utf-8")
        self.p.commit_all("code outside the journal", cwd=self.mc)
        self.p.ok("accept", self.tid, "--here", cwd=self.mc)
        self.assertEqual(self.count(), 2)

    def test_merge_with_a_neighbour_is_rerun_unless_synced(self):
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.neighbour()
        self.p.ok("accept", self.tid, cwd=self.mc)
        self.p.ok("task", "sync", self.tid, cwd=self.tc)
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        self.assertEqual(self.count(), 2)  # other code: the old result does not count
        self.p.ok("accept", self.tid, cwd=self.mc)
        self.merge(self.tid)
        self.assertEqual(self.count(), 2)

    def test_merge_over_a_neighbour_without_sync_runs_again(self):
        self.p.ok("accept", self.tid, cwd=self.mc)
        self.neighbour()
        self.merge(self.tid)
        self.assertEqual(self.count(), 2)

    def test_long_check_taken_ready_stays_in_the_foreground(self):
        self.p.ok("accept", self.tid, "--dry", cwd=self.tc)
        res = self.tc / "build/dpcli" / self.tid / "results.json"
        d = json.loads(res.read_text())
        d["c"]["dur"] = 500
        res.write_text(json.dumps(d))
        self.assertNotIn("background", self.p.ok("accept", self.tid, "--dry", cwd=self.tc))
        self.assertIn("background", self.p.ok("accept", self.tid, "--dry", "--fresh", cwd=self.tc))

    def test_failed_result_is_not_reused(self):
        self.p.ok("task", "set", self.tid, "--drop-check", "c", cwd=self.mc)
        self.p.ok("task", "set", self.tid, "--check", "c", f"echo x >> {self.runs}; false", "exit=0", cwd=self.mc)
        self.assertEqual(self.p.run("accept", self.tid, "--dry", cwd=self.tc)[0], 1)
        self.assertEqual(self.p.run("accept", self.tid, "--dry", cwd=self.tc)[0], 1)
        self.assertEqual(self.count(), 2)

    def test_check_without_cmd_fails_without_traceback(self):
        self.p.ok("task", "set", self.tid, "--check", "nocmd", "", "exit=0", cwd=self.mc)
        code, out, err = self.p.run("accept", self.tid, cwd=self.mc)
        self.assertEqual(code, 1, out + err)
        self.assertNotIn("Traceback", err)
        self.assertIn("FAIL nocmd", out)
        self.assertIn("checked", self.p.ok("log", self.tid, cwd=self.mc))

    def test_outside_scope_warns_and_passes(self):
        (self.tc / "other.txt").write_text("x", encoding="utf-8")
        self.p.commit_all("extra", cwd=self.tc)
        code, out, _ = self.p.run("accept", self.tid, cwd=self.mc)
        self.assertEqual(code, 0, out)
        self.assertIn("WARN scope", out)
        self.assertIn("other.txt", out)
        log = self.p.ok("log", self.tid, cwd=self.mc)
        self.assertIn("accepted", log)
        self.assertIn("other.txt", log)


if __name__ == "__main__":
    unittest.main()
