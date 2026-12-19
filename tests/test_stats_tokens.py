"""stats --tokens: what agents spent per module and task, read from Claude Code's subagent logs (their first message
is a dpcli brief, so the task ID is there)."""
import json
import re
import subprocess
import sys
import unittest

from helpers import REPO, Project


def turn(ctx, out):
    return {"type": "assistant", "message": {"usage": {"input_tokens": 0, "cache_read_input_tokens": ctx,
                                                       "cache_creation_input_tokens": 0, "output_tokens": out}}}


class StatsTokens(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "init", "web", "--code", "WB")
        for _ in range(2):
            self.p.ok("task", "new", "web", "--type", "dp-engineer", "--title", "T", "--goal", "g", "--scope", "src",
                      "--check", "c", "true", "exit=0", "--no-copy")
        logs = self.p.tmp / "home" / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.p.root)) / "s1" / "subagents"
        logs.mkdir(parents=True)

        def agent(name, first, turns):
            rows = [{"type": "user", "message": {"role": "user", "content": first}}] + turns
            (logs / f"agent-{name}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        agent("e1", "WB-1 dp-engineer: T\nCopy: …", [turn(100_000, 1_000), turn(200_000, 2_000)])
        agent("r1", "Review WB-1: no task copy …", [turn(50_000, 500)])
        agent("e2", "WB-2 dp-engineer: T", [turn(300_000, 3_000)])
        agent("c1", "Module web: copy …, branch feature/web. Plan: …", [turn(400_000, 4_000)])
        agent("x", "Translate the README", [turn(999_000, 9_000)])  # not dpcli work: not counted
        agent("c2", "Модуль web: копия …", [turn(25_000_000, 1)])  # the Russian protocol of older journals

    def test_tokens_per_module_role_and_task(self):
        out = self.p.ok("stats", "web", "--tokens")
        self.assertIn("tokens", out)
        self.assertIn("executors 0.6M (2)", out)
        self.assertIn("reviewers 0.05M (1)", out)
        self.assertIn("coordinators 25M (2)", out)  # 0.4M + 25M, printed without scientific notation
        self.assertIn("per task median 0.33M", out)  # WB-1: executor 0.3M + review 0.05M; WB-2: 0.3M


class RepeatedLines(unittest.TestCase):
    """Claude Code logs one answer as several lines (a line per content block), each with the same id and usage."""
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.logs = self.p.tmp / "home" / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.p.root))
        self.logs.mkdir(parents=True)

    def write(self, *rows):
        (self.logs / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    def answer(self, mid, read, new):
        return {"type": "assistant", "timestamp": "2026-01-02T00:00:00Z", "message": {"id": mid, "model": "m", "usage": {
            "input_tokens": 0, "cache_read_input_tokens": read, "cache_creation_input_tokens": new, "output_tokens": 100_000}}}

    def cost(self):
        r = subprocess.run([sys.executable, str(REPO / "skills/dp-retro/cost.py"), "--dir", str(self.p.root)],
                           env=self.p.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return next(x for x in r.stdout.splitlines() if x.startswith("main m")).split()[2:]

    def test_an_answer_counts_once(self):
        self.write(*[self.answer("a", 0, 1_000_000)] * 3, *[self.answer("b", 1_000_000, 1_000_000)] * 2)
        self.assertEqual(self.cost(), ["2", "1500k", "3.0", "0.0", "0.2", "100%"])
        self.assertIn("main sessions (all modules): 3M in 1", self.p.ok("stats", "--tokens"))

    def test_weighted_cost_per_agent_type(self):
        self.write(self.answer("a", 1_000_000, 0))  # 0.1 read + 0.5 output
        sub = self.logs / "s1" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-x.jsonl").write_text(json.dumps(self.answer("b", 0, 1_000_000)) + "\n")  # 1.25 write + 0.5 output
        (sub / "agent-x.meta.json").write_text(json.dumps({"agentType": "dp-reviewer"}))
        r = subprocess.run([sys.executable, str(REPO / "skills/dp-retro/cost.py"), "--dir", str(self.p.root)],
                           env=self.p.env(), capture_output=True, text=True)
        rows = {x.split()[0]: x.split()[1:] for x in r.stdout.splitlines() if x.startswith(("dp-reviewer ", "main "))}
        self.assertEqual(rows["dp-reviewer"], ["1", "1", "1.8", "74%"], r.stdout)

    def test_rebilled_context(self):
        self.write(self.answer("a", 0, 1_000_000), self.answer("b", 200_000, 900_000))
        self.assertEqual(self.cost()[3], "0.8")

    def test_compaction_is_not_rebilled(self):
        self.write(self.answer("a", 0, 1_000_000), {"type": "system", "subtype": "compact_boundary"},
                   self.answer("b", 200_000, 900_000))
        self.assertEqual(self.cost()[3], "0.0")


class LogDir(unittest.TestCase):
    def test_every_non_alphanumeric_character_is_a_dash(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
        from dpcli.commands.feedback import claude_logs
        self.assertEqual(claude_logs("/home/u/my app+x_1.2").name, "-home-u-my-app-x-1-2")  # a space or + found no logs


if __name__ == "__main__":
    unittest.main()
