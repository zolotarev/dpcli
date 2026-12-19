"""Time per task and per plan from the journal: parallel tasks count once in "elapsed", pauses between tasks not at all."""
import datetime as dt
import json
import re
import unittest

from helpers import Project


class TaskTimes(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "init", "web", "--code", "WB")
        for n in range(1, 4):
            self.p.ok("task", "new", "web", f"WB-{n}", "--type", "dp-writer", "--title", f"Title {n}", "--no-copy")
        self.f = self.p.root / "docs/plan/web/events.jsonl"
        self.f.write_text("")  # `created` of today would put every task into any period
        self.log(("2026-10-05T09:00:00", "WB-1", "started"), ("2026-10-05T09:30:00", "WB-2", "started"),
                 ("2026-10-05T10:30:00", "WB-1", "merged"), ("2026-10-05T11:00:00", "WB-2", "cancelled"),
                 ("2026-10-05T12:00:00", "WB-1", "merged"),  # logged again: the first one counts
                 ("2026-10-06T09:00:00", "WB-3", "started"), ("2026-10-06T09:30:00", "WB-3", "merged"))

    def log(self, *evs):
        with self.f.open("a") as f:
            f.writelines(json.dumps({"t": t, "by": "coordinator", "task": i, "ev": k}) + "\n" for t, i, k in evs)

    def test_plan_and_tasks(self):
        total = "time: work 3.5h · elapsed 2.5h · ×1.4 parallel"
        self.assertIn(total, self.p.ok("stats"))
        self.assertNotIn("Title 1", self.p.ok("stats"))
        out = self.p.ok("stats", "web")
        self.assertIn(total, out)
        rows = re.findall(r"^  (WB-\d) +(\S+) +(Title \d)$", out, re.M)
        self.assertEqual(rows, [("WB-1", "1.5h", "Title 1"), ("WB-2", "1.5h", "Title 2"), ("WB-3", "30m", "Title 3")])
        page = self.p.ok("status", "--html")
        self.assertIn(total, page)
        self.assertIn("<th>time", page)
        self.assertIn("<td>1.5h</td>", page)

    def test_since_keeps_whole_tasks_of_the_period(self):
        out = self.p.ok("stats", "web", "--since", "2026-10-05T10:45")
        self.assertIn("time: work 3.5h", out)
        out = self.p.ok("stats", "web", "--since", "2026-10-06T09:10")
        self.assertIn("WB-3", out)
        self.assertNotIn("WB-1", out)

    def test_unfinished_and_without_a_start(self):
        self.p.ok("task", "new", "web", "WB-4", "--type", "dp-writer", "--title", "Title 4", "--no-copy")
        self.p.ok("task", "new", "web", "WB-5", "--type", "dp-writer", "--title", "Title 5", "--no-copy")
        ago = (dt.datetime.now() - dt.timedelta(minutes=120)).isoformat(timespec="seconds")
        self.log((ago, "WB-4", "started"), (ago, "WB-5", "merged"))
        out = self.p.ok("stats", "web")
        self.assertRegex(out, r"WB-4 +2\.0h\+ +Title 4")
        self.assertRegex(out, r"WB-5 +- +Title 5")
        self.assertIn("no start logged: 1", out)


if __name__ == "__main__":
    unittest.main()
