"""The coordinator's progress line: one ready line after every step, forwarded to the main session as is."""
import unittest

from helpers import Project


class Progress(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "init", "aa", "--code", "AA")
        for _ in range(4):
            self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--check", "c", "true", "exit=0", "--no-copy")

    def last(self, *args):
        return self.p.ok(*args).splitlines()[-1]

    def test_line_after_each_step(self):
        self.assertEqual(self.last("event", "AA-1", "started"), "aa: 0/4 cards merged · AA-1 started · 3 not started")
        self.p.ok("event", "AA-4", "cancelled")
        self.assertEqual(self.last("accept", "AA-1"), "aa: 0/3 cards merged · AA-1 accepted · 2 not started")
        self.assertEqual(self.last("decide", "aa", "which?", "--ask"),
                         "aa: 0/3 cards merged · AA-1 accepted · 2 not started · gate Q1")
        self.assertEqual(self.last("event", "AA-1", "merged"), "aa: 1/3 cards merged · 2 not started · gate Q1")

    def test_rework_verdict_is_shown(self):
        self.p.ok("review", "AA-1", "--verdict", "rework", "--note", "x")
        self.assertIn("AA-1 rev:rework", self.last("event", "AA-2", "started"))

    def test_no_line_for_notes_and_dry_runs(self):
        for args in (("event", "AA-1", "note", "--note", "x"), ("event", "aa", "note", "--note", "x"), ("accept", "AA-1", "--dry")):
            self.assertNotIn("cards merged", self.p.ok(*args))


if __name__ == "__main__":
    unittest.main()
