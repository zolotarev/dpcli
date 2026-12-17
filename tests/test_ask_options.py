"""Questions to the user: several at once (--from) and with options to answer by number; old journals keep reading."""
import json
import unittest

from helpers import Project


class AskOptions(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.p.ok("module", "init", "aa", "--code", "AA")
        dec = self.p.root / "docs/plan/aa/decisions.jsonl"  # a question of an old journal: no options
        dec.write_text(json.dumps({"t": "2026-01-01T00:00:00", "by": "coordinator", "text": "Old one?", "kind": "question", "id": "Q1"}) + "\n")

    def test_options_and_answer_by_number(self):
        out = self.p.ok("decide", "aa", "Refunds?", "--ask", "--option", "full only", "--option", "partial too (recommended)")
        self.assertIn("Q2 recorded", out)
        for cmd in (("questions",), ("status",), ("inbox", "aa", "--by", "coordinator"), ("status", "--html")):
            self.assertIn("2) partial too (recommended)", self.p.ok(*cmd), cmd)
        self.assertIn("Old one?", self.p.ok("questions"))
        self.assertIn("answer to Q2", self.p.ok("answer", "Q2", "2"))
        last = json.loads((self.p.root / "docs/plan/aa/decisions.jsonl").read_text().splitlines()[-1])
        self.assertEqual((last["text"], last["option"]), ("partial too (recommended)", 2))
        self.assertIn("partial too", self.p.ok("questions", "--all"))
        self.p.ok("answer", "Q1", "3")  # no options: the text as is
        self.assertNotEqual(self.p.run("answer", "Q2", "1")[0], 0)  # already answered
        code, _, err = self.p.run("decide", "aa", "Bad", "--ask", "--option", "a", "--answers", "Q1")
        self.assertNotEqual(code, 0)

    def test_number_out_of_range_is_refused(self):
        self.p.ok("decide", "aa", "Which?", "--ask", "--option", "a", "--option", "b")
        code, _, err = self.p.run("answer", "Q2", "3")
        self.assertEqual(code, 1)
        self.assertIn("1–2", err)

    def test_batch(self):
        qs = [{"text": "Colour?", "options": ["red", "blue"], "why": "the logo"}, "Ship on Friday?"]
        out = self.p.ok("decide", "aa", "--ask", "--from", "-", input=json.dumps(qs))
        self.assertIn("Q2, Q3 recorded", out)
        self.assertIn("gate Q1, Q2, Q3", out)
        listed = self.p.ok("questions")
        self.assertIn("Colour?", listed)
        self.assertIn("1) red", listed)
        self.assertIn("Ship on Friday?", listed)
        for bad in ("{}", "[1]", '[{"options": ["a"]}]', "not json"):
            self.assertNotEqual(self.p.run("decide", "aa", "--ask", "--from", "-", input=bad)[0], 0, bad)
        self.assertNotEqual(self.p.run("decide", "aa", "--from", "-", input="[]")[0], 0)  # --from needs --ask
        self.assertNotEqual(self.p.run("decide", "aa")[0], 0)  # no text


if __name__ == "__main__":
    unittest.main()
