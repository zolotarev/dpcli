"""accept: cognitive complexity of the functions a task adds or makes more complex."""
import json
import shutil
import sys
import unittest
from unittest import mock

from helpers import LIB, Project

sys.path.insert(0, str(LIB))
from dpcli import complexity  # noqa: E402

AST = unittest.skipUnless(shutil.which("ast-grep"), "ast-grep not installed")


def nested(n, name="f", pre=""):  # score 1 + 2 + … + n
    return pre + f"def {name}(a):\n" + "".join("    " * (i + 1) + "if a:\n" for i in range(n)) + "    " * (n + 1) + "pass\n"


class Score(unittest.TestCase):
    """Scoring and comparison without ast-grep: nodes are given as (text, category)."""
    def score(self, src, *nodes):
        at, pos = [], {}
        for text, cat in nodes:
            i = src.index(text, pos.get(text, 0))
            pos[text] = i + 1
            at.append((i, i + len(text), cat))
        return {f["name"]: f["score"] for f in complexity.functions(src.encode(), sorted(at, key=lambda n: (n[0], -n[1])))}

    def test_nesting_costs_more(self):
        self.assertEqual(self.score("def f(): IF[FOR[IF]]", ("def f(): IF[FOR[IF]]", "fn"), ("IF[FOR[IF]]", "nest"),
                                    ("FOR[IF]", "nest"), ("IF]]", "nest")), {"f": 1 + 2 + 3})

    def test_else_if_is_flat(self):
        src = "function f() { if(a){} else if(b){} else if(c){} }"
        self.assertEqual(self.score(src, (src, "fn"), ("if(a){} else if(b){} else if(c){}", "nest"),
                                    ("if(b){} else if(c){}", "nest"), ("if(c){}", "nest")), {"f": 3})

    def test_a_run_of_one_operator_counts_once(self):
        src = "def f(): a&b&c|d"
        self.assertEqual(self.score(src, (src, "fn"), ("a&b&c|d", "||"), ("a&b&c", "&&"), ("a&b", "&&")), {"f": 2})

    def test_nested_function_is_on_its_own(self):
        src = "function f() { if(x){ const g = ()=>{ if(y){} } } }"
        self.assertEqual(self.score(src, (src, "fn"), ("if(x){ const g = ()=>{ if(y){} } }", "nest"),
                                    ("()=>{ if(y){} }", "anon"), ("if(y){}", "nest")), {"f": 1, "g": 1})

    def check(self, new, old, limit=10):
        """new, old: (name, score, reason) of the task's file and of the base."""
        sides = {b"new": new, b"old": old}
        fns = lambda src, _: [{"name": n, "line": 1, "score": s, "reason": r} for n, s, r in sides[src]]
        with mock.patch.multiple(complexity, parse=lambda lang, src: [], functions=fns), \
                mock.patch("shutil.which", return_value="/bin/ast-grep"):
            return complexity.check(["a.py"], lambda f: b"new", lambda f: b"old", ["a.py"], limit)

    def test_only_new_or_grown(self):
        self.assertIs(self.check([("f", 30, None)], [("f", 30, None)])[0], True)
        self.assertIs(self.check([("f", 20, None)], [("f", 30, None)])[0], True)  # got simpler, still over
        self.assertIs(self.check([("f", 31, None)], [("f", 30, None)])[0], False)
        self.assertIs(self.check([("f", 11, None)], [])[0], False)
        self.assertIs(self.check([("f", 10, None)], [])[0], True)

    def test_one_old_function_vouches_for_one_new(self):
        ok, text = self.check([("run", 30, None), ("run", 30, None)], [("run", 30, None)])
        self.assertIs(ok, False)
        self.assertEqual(text.count("run 30 > 10"), 1)

    def test_reason(self):
        self.assertEqual(self.check([("f", 30, "a parser")], []), ("warn", "a.py:1 f 30 > 10 — a parser"))
        self.assertIs(self.check([("f", 30, "a parser"), ("g", 30, None)], [])[0], False)

    def test_reason_comment(self):
        why = lambda src: complexity.reason(src.encode(), src.index("FN"))
        self.assertEqual(why("# complexity: a state machine\n@cached\nFN"), "a state machine")
        self.assertEqual(why("/* complexity: table */\nexport FN"), "table")
        self.assertIsNone(why("# complexity:\nFN"))
        self.assertIsNone(why("/* complexity: */\nFN"))
        self.assertIsNone(why("# complexity: of another one\nx = 1\nFN"))

    def test_other_languages_are_named(self):
        self.assertIsNone(complexity.check(["a.md", "b.json"], None, None, [], 10))
        self.assertIn("no support for .php", complexity.check(["a.php"], None, None, [], 10)[1])


@AST
class Languages(unittest.TestCase):
    CASES = {  # if 1, && 1, loop 2, else if 1
        "JavaScript": ("function f(a) { if (a && b) { for (const x of a) {} } else if (c) {} }", "f"),
        "TypeScript": ("const f = async (a: X): Promise<Y> => { if (a && b) { while (a) {} } else if (c) {} }", "f"),
        "Tsx": ("const F = memo(() => { if (a && b) { for (;;) {} } else if (c) {} return <b/> })", "F"),
        "Python": ("async def f(a):\n  if a and b:\n    for x in a: pass\n  elif c: pass\n", "f"),
        "Go": ("package a\nfunc (s *T) f(a int) { if a > 0 && b { for { } } else if c { } }", "f"),
        "Rust": ("pub fn f(a: i32) { if a > 0 && b { loop {} } else if c { } }", "f"),
        "Java": ("class A { @Test(\"q\") public void f() { if (a && b) { for (;;) {} } else if (c) {} } }", "f"),
    }

    def test_each_language(self):
        self.assertEqual(set(self.CASES), set(complexity.LANGS))
        for lang, (src, name) in self.CASES.items():
            with self.subTest(lang):
                src = ("// é\n" if lang != "Python" else "# é\n").encode() + src.encode()  # offsets are in bytes
                fns = complexity.functions(src, complexity.parse(lang, src))
                self.assertEqual([(f["name"], f["score"]) for f in fns], [(name, 5)])


class Accept(unittest.TestCase):
    def setUp(self):
        self.p = Project({"checks": {"complexity": 5}})
        self.addCleanup(self.p.cleanup)
        self.src = self.p.root / "a.py"
        self.src.write_text(nested(4, "old"))
        self.p.commit_all("base")
        self.p.ok("module", "new", "aa", "--code", "AA")
        self.mc = self.p.copies / "proj" / "aa"
        self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--goal", "g", "--scope", "a.py", "--scope", "b.py",
                  "--check", "c", "true", "exit=0", cwd=self.mc)
        self.tc = self.p.copies / "proj" / "aa-AA-1"

    def accept(self, *a, **kw):
        return self.p.run("accept", "AA-1", *a, cwd=self.mc, **kw)

    def note(self):
        return [json.loads(x) for x in (self.mc / "docs/plan/aa/events.jsonl").read_text().splitlines()][-1]

    @AST
    def test_fail_then_simplified(self):
        (self.tc / "b.py").write_text(nested(3, "new"))
        code, out, _ = self.accept()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL complexity b.py:1 new 6 > 5", out)
        self.assertIn("+ FAIL complexity", out)
        self.assertIn("complexity=FAIL:b.py:1 new 6 > 5", self.note()["note"])
        self.assertEqual(self.note()["ev"], "checked")
        (self.tc / "b.py").write_text(nested(2, "new"))
        code, out, _ = self.accept()
        self.assertEqual(code, 0, out)
        self.assertIn("PASS complexity", out)
        self.assertNotIn("complexity", self.note()["note"])

    @AST
    def test_old_code_moved_passes_grown_fails(self):
        (self.tc / "a.py").unlink()
        (self.tc / "b.py").write_text(nested(4, "old"))
        self.assertEqual(self.accept("--dry")[0], 0)
        (self.tc / "b.py").write_text(nested(5, "old"))
        self.assertEqual(self.accept("--dry")[0], 1)

    @AST
    def test_reason_is_a_warning_in_the_journal(self):
        (self.tc / "b.py").write_text(nested(3, "new", "# complexity: a decision table\n"))
        code, out, _ = self.accept()
        self.assertEqual(code, 0, out)
        self.assertIn("WARN complexity b.py:2 new 6 > 5 — a decision table", out)
        self.assertIn("complexity=WARN:", self.note()["note"])

    def test_without_ast_grep(self):
        (self.tc / "b.py").write_text(nested(3, "new"))
        bin_ = self.p.tmp / "bin"
        bin_.mkdir()
        for t in ("git", "bash", "python3", "true"):
            (bin_ / t).symlink_to(shutil.which(t))
        code, out, _ = self.accept(env={"PATH": str(bin_)})
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP complexity skipped: ast-grep not installed", out)
        self.assertIn("complexity=SKIP:", self.note()["note"])

    def test_off(self):
        cfg = self.tc / "dpcli.json"
        for c in (cfg, self.mc / "dpcli.json"):
            c.write_text(c.read_text().replace('"complexity": 5', '"complexity": 0'))
        (self.tc / "b.py").write_text(nested(3, "new"))
        self.assertNotIn("complexity", self.accept("--dry")[1])


if __name__ == "__main__":
    unittest.main()
