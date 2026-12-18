"""Task dependencies: `after` makes brief wait for merged tasks; status, --md, the page and progress name the ready ones."""
import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # card check runs it as tests.test_after
from helpers import Project  # noqa: E402


class After(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "init", "aa", "--code", "AA")
        for extra in ((), (), ("--after", "AA-1", "--after", "AA-2")):
            self.new(*extra)

    def new(self, *extra):
        return self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", ".",
                         "--check", "c", "true", "exit=0", "--no-copy", *extra)

    def test_brief_waits_for_merged_after_tasks(self):
        code, out, err = self.p.run("task", "brief", "AA-3")
        self.assertEqual(code, 1)
        self.assertIn("AA-3: waits for AA-1, AA-2 (not merged)", err)
        self.assertIn("dpcli status aa", err)
        self.p.ok("event", "AA-1", "merged")
        self.assertIn("waits for AA-2 (not merged)", self.p.run("task", "brief", "AA-3")[2])
        self.p.ok("event", "AA-2", "accepted")  # accepted is not merged yet
        self.assertEqual(self.p.run("task", "brief", "AA-3")[0], 1)
        self.p.ok("event", "AA-2", "merged")
        self.assertIn("AA-3 dp-writer: T", self.p.ok("task", "brief", "AA-3"))

    def test_after_must_name_a_task_and_set_edits_it(self):
        code, _, err = self.p.run("task", "new", "aa", "--type", "dp-writer", "--after", "AA-9", "--no-copy")
        self.assertEqual(code, 1)
        self.assertIn("task AA-9 not found", err)
        self.p.ok("task", "set", "AA-3", "after-=AA-2")
        self.assertEqual(json.loads(self.p.ok("task", "show", "AA-3", "--json"))["after"], ["AA-1"])
        self.p.ok("task", "set", "AA-2", "after=AA-1")
        self.assertEqual(json.loads(self.p.ok("task", "show", "AA-2", "--json"))["after"], ["AA-1"])

    def test_ready_list_everywhere(self):
        self.assertEqual(self.p.ok("event", "AA-1", "started").splitlines()[-1],
                         "aa: 0/3 cards merged · AA-1 started · 2 not started · ready AA-2")
        self.assertIn("  ready: AA-2", self.p.ok("status"))
        self.p.ok("event", "AA-1", "merged")
        self.assertEqual(self.p.ok("event", "AA-2", "merged").splitlines()[-1], "aa: 2/3 cards merged · 1 not started · ready AA-3")
        self.assertIn("  ready: AA-3", self.p.ok("status"))
        self.assertIn("ready: AA-3", self.p.ok("status", "--md"))
        self.assertIn("ready: AA-3", self.p.ok("status", "--html"))
        self.p.ok("event", "AA-3", "started")
        for args in (("status",), ("status", "--md"), ("status", "--html")):
            self.assertNotIn("ready:", self.p.ok(*args))

    def test_old_card_without_after_reads_as_before(self):
        q = Project()
        self.addCleanup(q.cleanup)
        q.ok("module", "init", "bb", "--code", "BB")
        q.ok("task", "new", "bb", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", ".",
             "--check", "c", "true", "exit=0", "--no-copy")
        card = q.root / "docs" / "plan" / "bb" / "tasks" / "BB-1.json"
        old = json.loads(card.read_text())
        old.pop("after", None)
        card.write_text(json.dumps(old))
        self.assertIn("BB-1 dp-writer: T", q.ok("task", "brief", "BB-1"))
        self.assertEqual(q.ok("event", "BB-1", "started").splitlines()[-1], "bb: 0/1 cards merged · BB-1 started")
        self.assertNotIn("ready", q.ok("status") + q.ok("status", "--md") + q.ok("status", "--html"))

    def test_after_that_can_never_merge_is_refused(self):
        for bad, why in (("AA-99", "task AA-99 not found"), ("AA-2", "cannot wait for itself")):
            for op in ("after=", "after+="):
                code, _, err = self.p.run("task", "set", "AA-2", op + bad)
                self.assertEqual(code, 1)
                self.assertIn(why, err)
        self.assertEqual(json.loads(self.p.ok("task", "show", "AA-2", "--json"))["after"], [])
        code, _, err = self.p.run("task", "new", "aa", "--type", "dp-writer", "--no-copy", "--from", "-", input='{"after": ["AA-99"]}')
        self.assertEqual(code, 1)
        self.assertIn("task AA-99 not found", err)

    def test_cancelled_dependency_is_said(self):
        out = self.p.ok("event", "AA-1", "cancelled").splitlines()
        self.assertIn("AA-3 waits for cancelled AA-1: .dpcli/dpcli task set AA-3 after-=AA-1", out)
        self.assertTrue(out[-1].startswith("aa: "), out)  # the progress line stays last
        self.assertNotIn("waits for", self.p.ok("event", "AA-3", "cancelled"))
        code, _, err = self.p.run("task", "set", "AA-2", "after=AA-1")
        self.assertEqual(code, 1)
        self.assertIn("AA-1 is cancelled", err)

    def test_delivered_module_no_longer_blocks(self):
        self.p.ok("module", "init", "bb", "--code", "BB")
        self.p.ok("task", "new", "bb", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", ".",
                  "--check", "c", "true", "exit=0", "--no-copy", "--after", "AA-1")
        self.assertIn("waits for AA-1", self.p.run("task", "brief", "BB-1")[2])
        shutil.rmtree(self.p.root / "docs/plan/aa")  # deliver folds the journal, gc removes the module copy
        self.assertIn("BB-1 dp-writer: T", self.p.ok("task", "brief", "BB-1"))
        self.assertIn("Review BB-1", self.p.ok("task", "brief", "BB-1", "--review"))
        self.assertIn("  ready: BB-1", self.p.ok("status"))
        self.p.ok("task", "new", "bb", "--type", "dp-writer", "--no-copy")
        self.p.ok("task", "set", "BB-1", "after+=BB-2")  # the gone AA-1 stays in the list and is not checked again


if __name__ == "__main__":
    unittest.main()
