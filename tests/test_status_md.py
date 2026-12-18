"""status --md: the summary dpcli computes itself; /dp-status shows it as is (the model is the screen, not the state)."""
import datetime as dt
import json
import re
import unittest

from helpers import Project


class StatusMd(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        for m, code in (("aa", "AA"), ("bb", "BB")):
            self.p.ok("module", "new", m, "--code", code)
            for _ in range(2):
                self.p.ok("task", "new", m, "--type", "dp-writer", "--title", "a | b", "--goal", "g", "--scope", ".", cwd=self.copy(m))
        self.p.ok("event", "AA-1", "started", cwd=self.copy("aa"))
        for t in ("BB-1", "BB-2"):
            self.p.ok("event", t, "merged", cwd=self.copy("bb"))
        self.p.ok("decide", "aa", "Which?", "--ask", "--option", "red", "--option", "blue", cwd=self.copy("aa"))

    def copy(self, m):
        return self.p.copies / "proj" / m

    def md(self):
        return self.p.ok("status", "--md")

    def test_summary_and_next(self):
        out = self.md()
        self.assertIn("# proj — 1 active, 1 done · 2/4 cards merged", out)
        self.assertIn("[##########..........] 50%", out)
        self.assertIn("## Waiting for you\n- aa/Q1", out)
        self.assertIn("Which? 1) red 2) blue", out)
        self.assertIn("## aa  [....................] 0/2", out)
        self.assertRegex(out, r"\| AA-1 \| a \\\| b \| started \| \d+m \|")
        self.assertIn("Done: bb 2/2", out)
        self.assertNotIn("## bb", out)
        self.assertIn("## Next\n`/dp-questions` — 1 question waits for you: aa/Q1", out)
        self.p.ok("answer", "Q1", "2", cwd=self.copy("aa"))
        self.assertIn("## Next\n— work goes on in aa; nothing waits for you", self.md())
        ev = self.copy("aa") / "docs/plan/aa/events.jsonl"
        old = (dt.datetime.now() - dt.timedelta(hours=2)).isoformat(timespec="seconds")
        ev.write_text("".join(json.dumps({**e, "t": old}) + "\n" for e in map(json.loads, ev.read_text().splitlines())))
        self.assertRegex(self.md(), r"## Next\n`\S+ status aa --since 3h` — AA-1 quiet 2h: check the aa coordinator")
        self.assertIn("<progress", self.p.ok("status", "--html"))
        self.assertIn("AA-1 quiet 2h", self.p.ok("status", "--html"))

    def test_md_refuses_period_and_full(self):
        for extra in (("--since", "2h"), ("--full",)):
            code, _, err = self.p.run("status", "--md", *extra)
            self.assertEqual(code, 1, extra)
            self.assertIn("status --since 2h", err)

    def test_unreadable_logs_are_said(self):
        d = self.p.tmp / "home" / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.p.root)) / "s" / "subagents"
        (d / "agent-1.jsonl").mkdir(parents=True)
        self.assertIn("Tokens: unknown (", self.md())
        self.assertIn("tokens: unknown (", self.p.ok("status", "--html"))


if __name__ == "__main__":
    unittest.main()
