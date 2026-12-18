"""limits.rework_rounds: from that rework round on, review and the progress line suggest a fresh executor or the user."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))  # also as `python3 -m unittest tests.test_rework_cap` from the root
from helpers import Project  # noqa: E402

WARN = "⚠ AA-1 rework round {}: a fresh executor, or ask the user (decide --ask)"


class ReworkCap(unittest.TestCase):
    def project(self, **cfg):
        p = Project(config=cfg or None)
        self.addCleanup(p.cleanup)
        p.ok("module", "init", "aa", "--code", "AA")
        for _ in range(2):
            p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--check", "c", "true", "exit=0", "--no-copy")
        return p

    def rework(self, p):
        return p.ok("review", "AA-1", "--verdict", "rework", "--note", "x")

    def test_default_cap_is_round_three(self):
        p = self.project()
        p.ok("event", "AA-1", "started")
        for _ in range(2):
            self.assertNotIn("⚠", self.rework(p))
        self.assertNotIn("⚠", p.ok("event", "AA-2", "started").splitlines()[-1])
        self.assertIn(WARN.format(3), self.rework(p))
        self.assertIn(WARN.format(3), p.ok("event", "AA-2", "reported").splitlines()[-1])
        self.assertNotIn("rework round", p.ok("review", "AA-2", "--verdict", "rework", "--note", "x"))  # other tasks stay silent
        p.ok("accept", "AA-1")
        self.assertNotIn("rework round", p.ok("event", "AA-1", "merged").splitlines()[-1])

    def test_configured_cap(self):
        p = self.project(limits={"rework_rounds": 2})
        self.assertNotIn("⚠", self.rework(p))
        self.assertIn(WARN.format(2), self.rework(p))
        self.assertIn(WARN.format(2), p.ok("event", "AA-2", "started").splitlines()[-1])
        p.ok("event", "AA-1", "accepted")
        self.assertNotIn("rework round", p.ok("event", "AA-2", "reported").splitlines()[-1])


if __name__ == "__main__":
    unittest.main()
