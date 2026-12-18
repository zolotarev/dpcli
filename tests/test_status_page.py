"""status --html / --serve: one read-only page for all working copies, built only when somebody looks."""
import json
import re
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request

from helpers import Project

EVIL = '<script>alert(1)</script>" onload="x'


class Page(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        for m, code in (("aa", "AA"), ("bb", "BB")):
            self.p.ok("module", "new", m, "--code", code)
            self.p.ok("task", "new", m, "--type", "dp-writer", "--title", f"{m} {EVIL}", "--goal", "g", "--scope", ".",
                      cwd=self.copy(m))
        self.p.ok("event", "AA-1", "started", cwd=self.copy("aa"))
        self.p.ok("event", "BB-1", "blocked", "--note", EVIL, cwd=self.copy("bb"))
        self.p.ok("decide", "bb", f"Which? {EVIL}", "--ask", cwd=self.copy("bb"))

    def copy(self, m):
        return self.p.copies / "proj" / m

    def test_all_copies_escaped_and_the_repository_untouched(self):
        before = self.p.ok("status")
        page = self.p.ok("status", "--html")
        for x in ("aa &lt;script&gt;", "bb &lt;script&gt;", "bb/Q1", "Which? &lt;script&gt;"):
            self.assertIn(x, page)
        self.assertNotIn("<script>alert", page)
        self.assertNotIn('" onload="x', page)
        self.assertRegex(page, r'<td>AA-1</td>.*started.*data-t="\d{13}" data-live')
        self.assertEqual(self.p.ok("status"), before)
        self.assertNotIn("html", subprocess.run(["git", "status", "--short"], cwd=self.p.root, capture_output=True, text=True).stdout)

    def test_task_branch_last_commit_shown_as_status_does(self):
        # an executor commits without journal events: the page must show that work, as status does
        c = self.p.copies / "proj" / "aa-AA-1"
        (c / "work.txt").write_text("x")
        self.p.commit_all("work", cwd=c)
        h = subprocess.run(["git", "log", "-1", "--format=%h"], cwd=c, capture_output=True, text=True).stdout.strip()
        self.assertIn(f"aa/AA-1 {h} ", self.p.ok("status", "aa"))
        self.assertRegex(next(x for x in self.p.ok("status", "--html").splitlines() if "AA-1" in x),
                         rf'<td>{h} <span data-t="\d{{13}}"')

    def test_not_started_is_not_stuck_and_a_finished_module_is_folded(self):
        self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "later", "--goal", "g", "--scope", ".", cwd=self.copy("aa"))
        self.p.ok("event", "AA-1", "merged", cwd=self.copy("aa"))
        page = self.p.ok("status", "--html")
        self.assertNotIn("data-live", next(x for x in page.splitlines() if "AA-2" in x))
        self.assertNotIn('id="m-aa"', page)
        self.p.ok("event", "AA-2", "cancelled", cwd=self.copy("aa"))
        self.assertIn('<details id="m-aa"', self.p.ok("status", "--html"))

    def test_tokens_follow_a_growing_log_and_survive_a_broken_cache(self):
        d = self.p.tmp / "home" / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.p.root)) / "s" / "subagents"
        d.mkdir(parents=True)
        turn = json.dumps({"type": "assistant", "message": {"usage": {"cache_read_input_tokens": 3_000_000}}}) + "\n"
        log = d / "agent-1.jsonl"
        log.write_text(json.dumps({"type": "user", "message": {"content": "AA-1 dp-writer: T"}}) + "\n" + turn)
        for want in ("3M", "3M"):  # counted, then from the cache
            self.assertIn(f"executors {want} (1)", self.p.ok("status", "--html"))
        with log.open("a") as f:
            f.write(turn)
        self.assertIn("executors 6M (1)", self.p.ok("status", "--html"))
        next((self.p.tmp / "home" / ".cache").rglob("usage.json")).write_text("{torn")
        self.assertIn("executors 6M (1)", self.p.ok("status", "--html"))

    def get(self, url, **headers):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            e.close()
            return e.code, ""

    def test_serve(self):
        # started in a module copy: the page must not depend on it
        pr = subprocess.Popen([sys.executable, self.p.cli, "status", "--serve", "0"], cwd=self.copy("aa"),
                              env=self.p.env(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(pr.stdout.close)
        self.addCleanup(pr.wait)
        self.addCleanup(pr.kill)
        guard = threading.Timer(60, pr.kill)
        guard.start()
        self.addCleanup(guard.cancel)
        url = re.search(r"http://localhost:\d+/", pr.stdout.readline())[0].replace("localhost", "127.0.0.1")
        self.assertIn("AA-1", self.get(url)[1])
        self.p.ok("event", "AA-1", "reported", cwd=self.copy("aa"))
        self.assertIn("reported", self.get(url)[1])
        self.assertEqual(self.get(url + "dpcli.json")[0], 404)
        self.assertEqual(self.get(url, Host="evil.example:80")[0], 403)
        cfg = self.p.root / "dpcli.json"
        good = cfg.read_text()
        cfg.write_text("{broken <b>")
        code, page = self.get(url)
        self.assertEqual(code, 200)
        self.assertIn("not updated:", page)
        self.assertIn("reported", page)  # the last good page stays
        cfg.write_text(good)
        self.assertNotIn("not updated:", self.get(url)[1])


if __name__ == "__main__":
    unittest.main()
