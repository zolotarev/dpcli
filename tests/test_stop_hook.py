"""SubagentStop hook: an executor that stops with neither a report nor commits is sent back once with the command;
everything else (reviewers, coordinators, other agents, a finished task, bad input) stops freely."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the card runs it as `-m unittest tests.test_stop_hook`
from helpers import DIST, Project  # noqa: E402

HOOK = DIST / "hooks" / "stop_guard.py"


class StopHook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = p = Project()
        p.ok("module", "new", "aa", "--code", "AA")
        for _ in range(3):  # AA-1 idle, AA-2 reported, AA-3 committed
            p.ok("task", "new", "aa", "--type", "dp-engineer", "--title", "T")
        p.ok("event", "AA-2", "reported")
        tc = p.copies / "proj" / "aa-AA-3"
        (tc / "x.txt").write_text("x")
        p.commit_all("work", cwd=tc)

    @classmethod
    def tearDownClass(cls):
        cls.p.cleanup()

    def stop(self, brief, raw=None, **extra):
        log = self.p.tmp / "agent.jsonl"
        log.write_text("not json\n" + json.dumps({"type": "user", "message": {"role": "user", "content": brief}}) + "\n")
        data = {"session_id": "s", "transcript_path": "/nonexistent", "agent_transcript_path": str(log),
                "agent_type": "dp-engineer", "cwd": str(self.p.root), "stop_hook_active": False, **extra}
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(data) if raw is None else raw, cwd=self.p.root,
                           capture_output=True, text=True, env=self.p.env())
        return r.returncode, r.stderr

    def test_idle_executor_blocked_with_the_command(self):
        code, err = self.stop("AA-1 dp-engineer: T\nCopy: …")  # no tool calls at all in its log
        self.assertEqual(code, 2, err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn("report AA-1", err)
        self.assertIn("event AA-1 blocked --note", err)

    def test_finished_executor_allowed(self):
        self.assertEqual(self.stop("AA-2 dp-engineer: T"), (0, ""))  # reported
        self.assertEqual(self.stop("AA-3 dp-engineer: T"), (0, ""))  # commits on its branch

    def test_no_second_block(self):
        self.assertEqual(self.stop("AA-1 dp-engineer: T", stop_hook_active=True), (0, ""))

    def test_other_agents_allowed(self):
        for brief in ("Review AA-1: check it", "Module aa: coordinate", "Fix the typo in README", ""):
            self.assertEqual(self.stop(brief), (0, ""), brief)
        self.assertEqual(self.stop("ZZ-9 dp-engineer: unknown task"), (0, ""))

    def test_parent_transcript_when_no_agent_one(self):
        log = self.p.tmp / "parent.jsonl"
        log.write_text(json.dumps({"type": "user", "message": {"content": [{"type": "text", "text": "AA-1 x: T"}]}}))
        self.assertEqual(self.stop("", agent_transcript_path=None, transcript_path=str(log))[0], 2)

    def test_broken_input_allows(self):
        for raw in ("", "not json", "[]", "{}"):
            self.assertEqual(self.stop("", raw=raw), (0, ""), raw)

    def test_init_installs_the_hook_once(self):
        p = Project()
        self.addCleanup(p.cleanup)
        p.ok("init")
        p.ok("init")
        st = json.loads((p.root / ".claude" / "settings.json").read_text())
        cmds = [h["command"] for e in st["hooks"]["SubagentStop"] for h in e["hooks"]]
        self.assertEqual(sum("stop_guard.py" in c for c in cmds), 1)
        self.assertIn("exit 0", cmds[0])


if __name__ == "__main__":
    unittest.main()
