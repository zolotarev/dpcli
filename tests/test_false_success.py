"""Silent false success: merging unaccepted or later changed work, gutted tests, an unrecorded scope skip,
delivering a module without the work of an accepted but unmerged task."""
import json
import unittest

from helpers import Project, git


class FalseSuccess(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        for f, text in (("tests/t.sh", "grep -q good src.txt\n"), ("tests/old.sh", "true\n"), ("latest.txt", "1\n")):
            (self.p.root / f).parent.mkdir(exist_ok=True)
            (self.p.root / f).write_text(text)
        self.p.commit_all("base")
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"

    def task(self, *extra, type="dp-writer", scope=("src.txt", "tests/", "latest.txt")):
        args = [x for s in scope for x in ("--scope", s)]
        tid = self.ok("task", "new", "aa", "--type", type, "--title", "T", "--check", "c", "true", "exit=0",
                      *args, *extra).split(":")[0]
        return tid, self.p.copies / "proj" / f"aa-{tid}"

    def ok(self, *args):
        return self.p.ok(*args, cwd=self.mc)

    def write(self, root, path, text="x\n"):
        (root / path).write_text(text)
        self.p.commit_all(path, cwd=root)

    def notes(self, tid):
        evs = [json.loads(x) for x in (self.mc / "docs/plan/aa/events.jsonl").read_text().splitlines()]
        return [e.get("note", "") for e in evs if e["task"] == tid and e["ev"] in ("accepted", "checked")]

    # --- merge

    def test_merge_of_unaccepted_task_warns(self):
        tid, tc = self.task()
        self.write(tc, "src.txt")
        out = self.ok("merge", f"aa/{tid}")
        self.assertIn(f"{tid}: not accepted (created)", out)
        self.assertIn("merged aa/", out)
        self.assertNotIn("not accepted", self.ok("merge", f"aa/{tid}"))  # already merged: nothing to warn about

    def test_merge_after_accept(self):
        tid, tc = self.task()
        self.write(tc, "src.txt")
        self.ok("accept", tid)
        self.write(tc, "src.txt", "later\n")
        self.ok("event", tid, "accepted")  # by hand: does not vouch for the later commit
        self.assertIn(f"{tid}: 1 commit(s) after acceptance", self.ok("merge", f"aa/{tid}"))

    def test_merge_after_review(self):
        tid, tc = self.task(type="dp-engineer")
        self.write(tc, "src.txt")
        self.ok("accept", tid)
        self.ok("review", tid, "--verdict", "accept", "--note", "fine")
        self.write(tc, "src.txt", "later\n")
        self.ok("accept", tid)  # checks pass again, but the reviewer has not seen this commit
        self.ok("event", tid, "accepted")
        self.assertIn(f"{tid}: 1 commit(s) after review", self.ok("merge", f"aa/{tid}"))

    def test_merge_clean_after_sync(self):
        tid, tc = self.task()
        self.write(tc, "src.txt")
        self.ok("accept", tid)
        self.write(self.mc, "neighbour.txt")
        self.ok("task", "sync", tid)
        self.assertNotIn("warning", self.ok("merge", f"aa/{tid}"))

    def test_merge_old_journal_without_head(self):
        tid, tc = self.task()
        self.write(tc, "src.txt")
        self.ok("event", tid, "accepted")
        self.assertNotIn("warning", self.ok("merge", f"aa/{tid}"))

    # --- accept

    def test_changed_tests_are_named(self):
        tid, tc = self.task()
        (tc / "tests/t.sh").write_text("true\n")
        git("mv", "tests/old.sh", "tests/moved.sh", cwd=tc)
        self.write(tc, "tests/new.sh")
        self.write(tc, "latest.txt", "2\n")
        out = self.ok("accept", tid)
        line = next(x for x in out.splitlines() if x.startswith("WARN changed-tests"))
        self.assertTrue(line.endswith("tests/old.sh, tests/t.sh"), line)
        self.assertIn("changed-tests=WARN:tests/old.sh, tests/t.sh", self.notes(tid)[-1])

    def test_uncommitted_test_change_is_named(self):
        tid, tc = self.task()
        (tc / "tests/t.sh").write_text("true\n")
        self.assertIn("WARN changed-tests", self.ok("accept", tid, "--dry"))

    def test_grown_test_is_not_named(self):
        tid, tc = self.task()
        self.write(tc, "tests/t.sh", "grep -q good src.txt\ngrep -q more src.txt\n")
        self.assertNotIn("changed-tests", self.ok("accept", tid))

    def test_line_ends_are_not_a_rewrite(self):
        self.write(self.mc, "tests/nonl.sh", "true")  # no newline at the end of the file
        tid, tc = self.task()
        (tc / "tests/t.sh").write_bytes(b"grep -q good src.txt\r\n")
        self.write(tc, "tests/nonl.sh", "true\ntrue\n")
        self.assertNotIn("changed-tests", self.ok("accept", tid))

    def test_new_or_merged_in_tests_are_not_named(self):
        tid, tc = self.task()
        self.write(tc, "tests/new.sh")
        self.write(self.mc, "tests/t.sh", "grep -q better src.txt\n")
        self.ok("task", "sync", tid)
        self.assertNotIn("changed-tests", self.ok("accept", tid))

    def test_skipped_scope_is_recorded(self):
        tid, tc = self.task(scope=())
        self.write(tc, "src.txt")
        self.assertIn("SKIP scope", self.ok("accept", tid))
        self.assertIn("scope=SKIP:empty scope", self.notes(tid)[-1])
        tid, tc = self.task()
        self.write(tc, "src.txt")
        self.ok("accept", tid)
        self.assertNotIn("scope=", self.notes(tid)[-1])

    # --- deliver, status

    def test_deliver_refuses_unmerged_task(self):
        tid, tc = self.task()
        self.write(tc, "src.txt")
        self.ok("accept", tid)
        hint = f"1 commit(s) not merged: .dpcli/dpcli merge aa/{tid}"
        self.assertIn(hint, self.ok("status", "aa"))
        for extra in (("--dry",), ()):
            code, _, err = self.p.run("deliver", "aa", *extra)
            self.assertEqual(code, 1)
            self.assertIn(f"{tid}: {hint}", err)
        self.p.ok("deliver", "aa", "--dry", "--force", "--no-review")
        self.ok("merge", f"aa/{tid}")
        self.assertNotIn("not merged", self.ok("status", "aa", "--full"))
        self.p.ok("deliver", "aa", "--no-review")
        self.assertTrue((self.p.root / "src.txt").exists())

    def test_nothing_to_merge_is_delivered(self):
        empty, _ = self.task()
        self.ok("accept", empty)
        squashed, tc = self.task()
        self.write(tc, "src.txt")
        self.ok("accept", squashed)
        git("merge", "-q", "--squash", f"aa/{squashed}", cwd=self.mc)
        self.p.commit_all("squash", cwd=self.mc)
        self.ok("event", squashed, "merged")
        self.assertNotIn("not merged", self.ok("status", "aa"))
        self.p.ok("deliver", "aa", "--no-review")


if __name__ == "__main__":
    unittest.main()
