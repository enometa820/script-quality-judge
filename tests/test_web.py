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
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler([], Quota(self.state, total, per), run, slots))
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

    def test_broken_counter_stops(self):
        self.start()
        self.state.write_text("깨짐")
        self.assertEqual(self.post()[0], 429)

    def test_examples_need_no_model(self):
        before = llm.call_model
        items = load_examples()
        self.assertIs(llm.call_model, before)
        self.assertEqual((len(items), sum(i["label"] is not None for i in items)), (23, 20))


if __name__ == "__main__":
    unittest.main()
