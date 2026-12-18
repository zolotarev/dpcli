"""Slash commands: all named dp-*; the user's ones are installed by init, hidden from the model's context, and the command each runs is valid."""
import re
import unittest

from helpers import DIST, Project

ARGS = {"dp-status": "aa", "dp-questions": "--module aa", "dp-digest": "--since 2h", "dp-deliver": "aa --no-review",
        "dp-update": "--check"}


class SlashCommands(unittest.TestCase):
    def test_installed_and_runnable(self):
        p = Project()
        self.addCleanup(p.cleanup)
        p.ok("init")
        p.commit_all("init")
        p.ok("module", "new", "aa", "--code", "AA")
        names = {d.name for d in (DIST / "skills").iterdir()}
        self.assertEqual([n for n in names if not n.startswith("dp-")], [])
        self.assertLessEqual(set(ARGS), names)
        for name, args in ARGS.items():
            text = (p.root / f".claude/skills/{name}/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("disable-model-invocation: true", text, name)
            self.assertNotIn("{{", text, name)
            cmd = re.search(r"^!`\.dpcli/dpcli (.+?) \$ARGUMENTS( --dry)?", text, re.M)
            self.assertNotIn("$", cmd[1], name)  # Claude Code refuses shell expansions in an injected command
            p.ok(*cmd[1].split(), *args.split(), *(cmd[2] or "").split())

    def test_help_names_every_user_command(self):
        text = (DIST / "skills/dp-help/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("disable-model-invocation: true", text)
        self.assertNotIn("!`", text)  # $ARGUMENTS is a free-form question: never in a shell command
        for name in {d.name for d in (DIST / "skills").iterdir()} - {"dp-start-task"}:  # the coordinator's
            self.assertIn(f"`/{name}", text)
        self.assertTrue((DIST / re.search(r"`\.dpcli/(docs/\S+)`", text)[1]).is_file())

    def test_renamed_skill(self):
        p = Project()
        self.addCleanup(p.cleanup)
        old = p.root / ".claude/skills/start-to-do/SKILL.md"
        (p.root / ".dpcli/skills/start-to-do").mkdir()
        (p.root / ".dpcli/skills/start-to-do/SKILL.md").write_text("old\n")
        p.ok("init")
        self.assertTrue(old.is_file())
        (p.root / ".dpcli/skills/start-to-do/SKILL.md").unlink()
        _, _, err = p.run("init")
        self.assertFalse(old.exists())  # the copy under the old name goes away on update
        self.assertNotIn("is now", err)
        (p.root / ".dpcli-local/skills/start-to-do").mkdir(parents=True)
        (p.root / ".dpcli-local/skills/start-to-do/SKILL.md").write_text("mine\n")
        _, _, err = p.run("init")
        self.assertIn(".dpcli-local/skills/start-to-do: the dpcli skill is now dp-start-task", err)


if __name__ == "__main__":
    unittest.main()
