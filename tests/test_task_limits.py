"""limits.task_minutes / task_tokens: a task over its limit is flagged to the coordinator; nothing is stopped."""
import datetime as dt
import json
import re
import unittest

from helpers import Project


class TaskLimits(unittest.TestCase):
    def setUp(self):
        self.p = Project(config={"limits": {"task_minutes": 60, "task_tokens": 5_000_000}})
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "init", "aa", "--code", "AA")
        for _ in range(3):
            self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--check", "c", "true", "exit=0", "--no-copy")

    def test_over_tokens_and_minutes(self):
        self.assertNotIn("⚠", self.p.ok("event", "AA-2", "started"))  # under both limits
        d = self.p.tmp / "home" / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.p.root)) / "s" / "subagents"
        d.mkdir(parents=True)
        turn = json.dumps({"type": "assistant", "message": {"usage": {"cache_read_input_tokens": 3_000_000}}})
        (d / "agent-1.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "AA-1 dp-writer: T"}}) + "\n"
                                         + turn + "\n" + turn + "\n")
        ev = next((self.p.root / "docs" / "plan").rglob("events.jsonl"))
        old = (dt.datetime.now() - dt.timedelta(minutes=90)).isoformat(timespec="seconds")
        ev.write_text("".join(json.dumps({**e, "t": old}) + "\n" if e.get("task") in ("AA-2", "AA-3") else json.dumps(e) + "\n"
                              for e in map(json.loads, ev.read_text().splitlines())))
        line = self.p.ok("event", "AA-1", "started").splitlines()[-1]
        self.assertTrue(line.endswith(" · ⚠ over limit: AA-1 6M tokens, AA-2 90 min"), line)
        self.assertIn("⚠ over limit: AA-1 6M tokens, AA-2 90 min", self.p.ok("status"))
        self.assertIn("over limit", self.p.ok("status", "--html"))
        self.p.ok("event", "AA-2", "cancelled")  # finished tasks are not flagged
        self.assertIn("⚠ over limit: AA-1 6M tokens", self.p.ok("event", "AA-1", "reported").splitlines()[-1])
        self.assertNotIn("AA-2 9", self.p.ok("status"))


if __name__ == "__main__":
    unittest.main()
