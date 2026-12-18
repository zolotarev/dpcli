"""Push notification on a gate: decide --ask and the module's last merge POST a short text to notify.url."""
import http.server
import socket
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # also runs as tests.test_notify from the repo root
from helpers import Project  # noqa: E402

NO_PROXY = {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}


class Sink(http.server.BaseHTTPRequestHandler):
    got = []

    def do_POST(self):
        Sink.got.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


class Notify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), Sink)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def project(self, url):
        Sink.got.clear()
        p = Project({"notify": {"url": url}} if url is not None else None)
        self.addCleanup(p.cleanup)
        p.ok("module", "init", "aa", "--code", "AA")
        for _ in range(3):
            p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--check", "c", "true", "exit=0", "--no-copy")
        return p

    def test_gate_and_last_merge_are_sent(self):
        p = self.project(f"http://127.0.0.1:{self.srv.server_port}/topic")
        p.ok("decide", "aa", "which?", "--ask", env=NO_PROXY)
        p.ok("decide", "aa", "a plain decision", env=NO_PROXY)
        self.assertEqual(Sink.got, ["proj/aa: Q1 waits for you"])
        p.ok("event", "AA-3", "cancelled", env=NO_PROXY)
        p.ok("event", "AA-1", "merged", env=NO_PROXY)
        self.assertEqual(len(Sink.got), 1)  # not on an earlier merge
        p.ok("event", "AA-2", "merged", env=NO_PROXY)
        self.assertEqual(Sink.got[1:], ["proj/aa: all cards merged"])
        p.ok("event", "AA-2", "merged", env=NO_PROXY)  # a repeated merge is not a new gate
        self.assertEqual(len(Sink.got), 2)

    def test_off_by_default(self):
        for url in (None, ""):
            p = self.project(url)
            p.ok("decide", "aa", "which?", "--ask", env=NO_PROXY)
            for t in ("AA-1", "AA-2", "AA-3"):
                p.ok("event", t, "merged", env=NO_PROXY)
            self.assertEqual(Sink.got, [])

    def test_unreachable_url_never_fails_the_command(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]  # closed once the block ends
        p = self.project(f"http://127.0.0.1:{port}/secret-topic")  # an ntfy topic is a secret: never printed
        code, out, err = p.run("decide", "aa", "which?", "--ask", env=NO_PROXY)
        self.assertEqual(code, 0, err)
        self.assertIn("Q1 recorded", out)
        self.assertEqual(len([x for x in err.splitlines() if "notify" in x]), 1, err)
        self.assertNotIn("secret-topic", out + err)

    def test_bad_url_neither_fails_nor_leaks(self):
        for url in ("ntfy.sh/secret-topic", "http://user:secret-pass@127.0.0.1/x", "http://[bad/secret"):
            code, out, err = self.project(url).run("decide", "aa", "which?", "--ask", env=NO_PROXY)
            self.assertEqual(code, 0, err)
            self.assertEqual(len(err.splitlines()), 1, err)
            self.assertIn("notify: not sent", err)
            self.assertNotIn("secret", out + err)


if __name__ == "__main__":
    unittest.main()
