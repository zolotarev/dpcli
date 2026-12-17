"""A coordinator re-reads its whole context on every turn: after a merge dpcli tells it to hand over when that got long."""
import json
import os
import time
import unittest

from helpers import Project

SID = "11111111-2222-3333-4444-555555555555"


class Handover(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        for _ in range(2):
            self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", ".", cwd=self.mc)

    def log(self, ctx, first="Module aa: copy x", name="a", age=0):
        d = self.p.tmp / "home" / ".claude" / "projects" / "any" / SID / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"agent-{name}.jsonl"
        rows = [{"type": "attachment"}, {"type": "user", "message": {"content": first}},
                {"type": "assistant", "isSidechain": True, "message": {"usage": {"input_tokens": 1, "cache_read_input_tokens": ctx}}}]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n{torn")
        os.utime(f, (time.time() - age,) * 2)

    def merged(self, kind="merged", **env):
        return self.p.ok("event", "AA-1", kind, cwd=self.mc, env={"CLAUDE_CODE_SESSION_ID": SID, **env}).splitlines()

    def test_long_context(self):
        self.log(160_000)
        out = self.merged()
        self.assertIn("160k > 150k", out[1])
        self.assertIn("hand over", out[1])
        self.assertNotIn("start no new", out[1])
        self.assertIn("cards merged", out[-1])  # the line the coordinator forwards
        self.p.ok("event", "AA-2", "started", cwd=self.mc)
        self.assertIn("finish AA-2, then", self.merged()[1])
        self.assertEqual(len(self.merged("started")), 2)  # not in the middle of a task

    def test_silent(self):
        self.assertEqual(len(self.merged()), 2)  # no logs
        self.log(160_000, age=3600)  # finished long ago
        self.log(160_000, first="Module aab: copy x", name="b")
        self.log(160_000, first="AA-1 dp-writer: T", name="c")
        self.assertEqual(len(self.merged()), 2)
        self.log(140_000)
        self.assertEqual(len(self.merged()), 2)
        self.assertEqual(len(self.merged(DPCLI_CONTEXT_MAX="100000")), 3)
        self.assertEqual(len(self.merged(DPCLI_CONTEXT_MAX="100k")), 2)  # not a number: the default, no traceback
        self.log(160_000)
        self.assertEqual(len(self.merged(CLAUDE_CODE_SESSION_ID="../*")), 2)


if __name__ == "__main__":
    unittest.main()
