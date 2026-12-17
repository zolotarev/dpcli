"""The coordinator's progress line: one ready line after every step, forwarded to the main session as is."""
import json
import re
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

    def test_tokens_of_the_module_and_its_tasks(self):
        d = self.p.tmp / "home" / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.p.root)) / "s" / "subagents"
        d.mkdir(parents=True)
        turn = json.dumps({"type": "assistant", "message": {"usage": {"cache_read_input_tokens": 3_000_000}}})
        log = d / "agent-1.jsonl"
        log.write_text(json.dumps({"type": "user", "message": {"content": "AA-1 dp-writer: T"}}) + "\n" + turn + "\n" + turn)
        self.assertEqual(self.last("event", "AA-1", "started"), "aa: 0/4 cards merged · AA-1 started · 3 not started · 3M tokens")
        with log.open("a") as f:  # the line being written is counted once whole
            f.write("\n")
        self.assertTrue(self.last("event", "AA-2", "started").endswith(" · 6M tokens"))
        st = self.p.ok("status")
        self.assertIn("| 6M tokens", st.splitlines()[0])
        self.assertRegex(st, r"AA-1 started .* 6M tokens")


if __name__ == "__main__":
    unittest.main()
