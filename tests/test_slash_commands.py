"""User slash commands (/dp-*): installed by init, hidden from the model's context, and the command each runs is valid."""
import re
import unittest

from helpers import DIST, Project

ARGS = {"dp-status": "aa --since today", "dp-questions": "--module aa", "dp-digest": "--since 2h", "dp-deliver": "aa"}


class SlashCommands(unittest.TestCase):
    def test_installed_and_runnable(self):
        p = Project()
        self.addCleanup(p.cleanup)
        p.ok("init")
        p.commit_all("init")
        p.ok("module", "new", "aa", "--code", "AA")
        self.assertEqual(sorted(d.name for d in (DIST / "skills").glob("dp-*")), sorted(ARGS))
        for name, args in ARGS.items():
            text = (p.root / f".claude/skills/{name}/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("disable-model-invocation: true", text, name)
            self.assertNotIn("{{", text, name)
            cmd = re.search(r"^!`\.dpcli/dpcli (.+?) \$ARGUMENTS( --dry)?", text, re.M)
            self.assertNotIn("$", cmd[1], name)  # Claude Code refuses shell expansions in an injected command
            p.ok(cmd[1], *args.split(), *(cmd[2] or "").split())


if __name__ == "__main__":
    unittest.main()
