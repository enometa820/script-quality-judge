"""판정기 웹의 한도, 거절, 예시를 시험한다. 실행: python3 -m unittest tests.test_web"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from judge import llm
from judge.llm import JudgeError
from web.server import Quota, load_examples, make_handler

GOOD = {"source": "원문이다", "script": "첫 장면\n\n둘째 장면", "kind": ""}


class WebTest(unittest.TestCase):
    """모델을 부르지 않는 가짜 판정으로 실제 HTTP 를 부른다."""

    def start(self, run=lambda item: {"verdict": "pass"}, total=3, per=2, slots=2):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "usage.json"
        self.fb = Path(folder.name) / "feedback.jsonl"
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler([], Quota(self.state, total, per), run, slots, self.fb))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{server.server_port}"

    def post(self, body=GOOD, visitor="1.1.1.1"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + "/api/judge", data, {"X-Forwarded-For": visitor})) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def test_judges_and_limits(self):
        self.start()
        self.assertEqual(self.post()[1]["scenes"], ["첫 장면", "둘째 장면"])
        self.assertEqual(self.post(visitor="9.9.9.9, 1.1.1.1")[0], 200)
        self.assertEqual(self.post(visitor="8.8.8.8, 1.1.1.1")[0], 429)
        self.assertEqual(self.post(visitor="2.2.2.2")[0], 200)
        self.assertEqual(self.post(visitor="3.3.3.3")[0], 429)

    def test_bad_input_costs_nothing(self):
        self.start()
        for bad in (b"{", b"[]", {}, {**GOOD, "source": " "}, {**GOOD, "source": "가" * 3001}, {**GOOD, "script": "가\n" * 13}, {**GOOD, "script": "가" * 301}, {**GOOD, "kind": "x"}, {**GOOD, "kind": ["news"]}):
            self.assertEqual(self.post(bad)[0], 400, bad if isinstance(bad, bytes) else list(bad))
        self.assertFalse(self.state.exists())

    def test_model_failure_is_not_a_verdict(self):
        def broken(item):
            raise JudgeError("비밀 경로")
        self.start(run=broken)
        code, body = self.post()
        self.assertEqual(code, 502)
        self.assertNotIn("비밀", body["error"])

    def test_busy(self):
        started, go = threading.Event(), threading.Event()
        def slow(item):
            started.set()
            go.wait(5)
            return {}
        self.start(run=slow, slots=1)
        first = threading.Thread(target=self.post)
        first.start()
        started.wait(5)
        self.assertEqual(self.post(visitor="2.2.2.2")[0], 503)
        go.set()
        first.join()

    def test_feedback_keeps_no_text(self):
        self.start()
        post = lambda body: urllib.request.urlopen(urllib.request.Request(self.base + "/api/feedback", json.dumps(body).encode())).status
        self.assertEqual(post({"target": "s003", "agree": True}), 200)
        for bad in ({"target": "../x", "agree": True}, {"target": "new", "agree": "yes"}, {"target": "new"}):
            with self.assertRaises(urllib.error.HTTPError):
                post(bad)
        self.assertEqual(json.loads(self.fb.read_text()), {"day": json.loads(self.fb.read_text())["day"], "target": "s003", "agree": True})

    def test_doc_page_is_served(self):
        """설계서 페이지와 화면이 열리고, 없는 주소는 404 다."""
        self.start()
        for path in ("/", "/doc"):
            with urllib.request.urlopen(self.base + path) as r:
                self.assertEqual(r.status, 200)
                self.assertIn("text/html", r.headers["Content-Type"])
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.base + "/docs")
        self.assertEqual(e.exception.code, 404)

    def test_broken_counter_stops(self):
        self.start()
        self.state.write_text("깨짐")
        self.assertEqual(self.post()[0], 429)

    def test_examples_need_no_model(self):
        before = llm.call_model
        items, made = load_examples()
        self.assertEqual(made["F3"][0] >= made["F3"][1] > 0, True)
        self.assertIs(llm.call_model, before)
        self.assertEqual((len(items), sum(i["label"] is not None for i in items), sum(bool(i["final"]) for i in items) >= 4), (53, 30, True))


if __name__ == "__main__":
    unittest.main()
