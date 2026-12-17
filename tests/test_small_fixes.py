"""merge over a pre-commit formatter's index noise; the reason of a FAIL in accept's output."""
import unittest

from helpers import Project, git


class MergeIndexNoise(unittest.TestCase):
    """A formatter hook leaves `MM`: the index is stale, the file equals HEAD. merge refused: "copy is dirty"."""
    F = "src/[slug] page.txt"  # brackets and spaces are a literal path, not a glob

    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.f = self.p.root / self.F
        self.f.parent.mkdir()
        self.f.write_text("formatted\n")
        self.p.commit_all("base")
        git("checkout", "-q", "-b", "work", cwd=self.p.root)
        (self.p.root / "new.txt").write_text("x\n")
        self.p.commit_all("work")
        git("checkout", "-q", "main", cwd=self.p.root)
        self.f.write_text("unformatted\n")
        git("add", "-A", cwd=self.p.root)

    def status(self):
        return git("status", "--porcelain", "--untracked-files=no", cwd=self.p.root)

    def test_file_equal_to_head_does_not_block(self):
        self.f.write_text("formatted\n")
        self.assertTrue(self.status().startswith("MM"))
        self.assertIn("merged", self.p.ok("merge", "work", "--into", "main"))
        self.assertEqual(self.status(), "")

    def test_real_change_still_blocks_and_stays_staged(self):
        self.f.write_text("real work\n")
        code, out, err = self.p.run("merge", "work", "--into", "main")
        self.assertNotEqual(code, 0)
        self.assertIn("is dirty", out + err)
        self.assertTrue(self.status().startswith("MM"))
        self.assertEqual(git("show", f":{self.F}", cwd=self.p.root), "unformatted")


class FailReason(unittest.TestCase):
    def accept(self, cmd, expect="exit=0"):
        p = Project()
        self.addCleanup(p.cleanup)
        p.ok("module", "init", "aa", "--code", "AA")
        p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g", "--check", "c", cmd, expect, "--no-copy")
        return p.run("accept", "AA-1", "--dry")[1]

    def test_last_lines_of_the_output(self):
        out = self.accept("seq -f line%g 1 40; exit 3")
        self.assertIn("    … last 15 of 40 lines\n    line26\n", out)
        self.assertIn("    line40\n", out)
        self.assertNotIn("line25", out)

    def test_command_with_a_blank_line_is_not_output(self):
        self.assertNotIn("\n    exit 3", self.accept("echo one; echo two\n\nexit 3"))

    def test_only_for_fail(self):
        self.assertNotIn("line1", self.accept("echo line1; echo line2"))


if __name__ == "__main__":
    unittest.main()
