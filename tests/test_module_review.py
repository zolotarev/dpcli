"""Final module review: task brief <m> --review writes a review package over the whole module diff, review <m> records
the module verdict, deliver refuses without an accept module review newer than the last merge (--no-review skips)."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))  # also as `python3 -m unittest tests.test_module_review` from the root
from helpers import Project  # noqa: E402


class ModuleReview(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        (self.p.root / "src.txt").write_text("old\n")
        (self.p.root / "docs/plan").mkdir(parents=True)
        (self.p.root / "docs/plan/aa.md").write_text("# aa\n## Goal\nx\n### AA-1 Schema\ny\n")
        self.p.commit_all("base")
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        self.tid = self.merged_task("Schema", "src.txt")

    def ok(self, *args):
        return self.p.ok(*args, cwd=self.mc)

    def merged_task(self, title, path):
        tid = self.ok("task", "new", "aa", "--type", "dp-writer", "--title", title, "--check", "c", "true", "exit=0",
                      "--scope", path).split(":")[0]
        tc = self.p.copies / "proj" / f"aa-{tid}"
        (tc / path).write_text(f"{title}\n")
        self.p.commit_all(path, cwd=tc)
        self.ok("accept", tid)
        self.ok("merge", f"aa/{tid}")
        self.ok("event", tid, "merged")  # workflow, acceptance step 5
        return tid

    def refused(self, *extra):
        code, out, err = self.p.run("deliver", "aa", *extra)
        self.assertEqual(code, 1, out)
        return err.strip()

    def test_brief_writes_review_package(self):
        out = self.ok("task", "brief", "aa", "--review")
        self.assertTrue(out.startswith("Review module aa:"), out)
        self.assertIn("review aa --verdict accept|rework", out)
        pkg = self.mc / "build/dpcli/aa/review.md"
        self.assertIn("build/dpcli/aa/review.md", out)
        text = pkg.read_text()
        self.assertIn("docs/plan/aa.md", text)
        self.assertIn("AA-1 Schema", text)  # plan section list
        self.assertIn(f"- {self.tid} Schema accepted+merged", text)  # tasks with their state
        self.assertIn("diff main...feature/aa", text)
        self.assertIn("src.txt", text)  # diff stat
        self.assertNotIn("events.jsonl", text)  # the journal is not the work under review
        code, _, err = self.p.run("task", "brief", "aa", cwd=self.mc)
        self.assertEqual(code, 1)
        self.assertIn("task brief aa --review", err)

    def test_verdict_gates_deliver(self):
        err = self.refused("--dry")
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertIn("task brief aa --review", err)
        self.assertIn("--no-review", err)
        self.p.ok("deliver", "aa", "--dry", "--no-review")
        self.ok("review", "aa", "--verdict", "rework", "--note", "seams between tasks")
        self.refused("--dry")
        out = self.ok("review", "aa", "--verdict", "accept", "--note", "whole diff fine")
        self.assertIn("aa: rev:accept", out)
        ev = json.loads((self.mc / "docs/plan/aa/events.jsonl").read_text().splitlines()[-1])
        self.assertEqual((ev["ev"], ev.get("task"), ev["verdict"], ev["note"]), ("reviewed", None, "accept", "whole diff fine"))
        self.p.ok("deliver", "aa", "--dry")
        self.merged_task("Extra", "extra.txt")  # a merge after the review makes it stale
        self.refused("--dry")
        self.ok("review", "aa", "--verdict", "accept", "--note", "extra fine")
        self.p.ok("deliver", "aa")
        self.assertEqual((self.p.root / "extra.txt").read_text(), "Extra\n")

    def test_module_review_has_no_remarks_to_resolve(self):
        code, _, err = self.p.run("review", "aa", "--resolve", "1", "x", cwd=self.mc)
        self.assertEqual(code, 1)
        self.assertIn("module review has no remarks", err)


if __name__ == "__main__":
    unittest.main()
