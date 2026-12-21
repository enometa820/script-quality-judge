"""라벨 서버의 거절과 저장을 시험한다. 실행: python3 -m unittest tests.test_label_server"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from tools.label.server import Store, load_items, make_handler


class LabelServerTest(unittest.TestCase):
    """임시 폴더에 저장하는 서버를 켜고 실제 HTTP 로 부른다."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "round1.json"
        self.items = load_items()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.items, Store(self.path)))
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.dir.cleanup()

    def post(self, origin=None, site=None, **change):
        """기본 통과 라벨에 바꿀 칸을 얹어 보내고 상태 코드를 돌려준다."""
        body = {"id": self.items[0]["id"], "verdict": "pass", "reasons": [], "scenes": [], "note": "", "seconds": 3, **change}
        req = urllib.request.Request(self.base + "/api/labels", json.dumps(body).encode(), {"Origin": origin or self.base, **({"Sec-Fetch-Site": site} if site else {})})
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as err:
            return err.code

    def test_saves_and_replaces(self):
        self.assertEqual(self.post(), 200)
        self.assertEqual(self.post(verdict="fix", reasons=["F4"], scenes=[1], note="조건이 빠졌다"), 200)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[self.items[0]["id"]]["verdict"], "fix")

    def test_saves_through_a_proxy_host(self):
        self.assertEqual(self.post(origin="http://app.orca.localhost:62306", site="same-origin"), 200)

    def test_review_keeps_first_verdict(self):
        from tools.label.server import add_opinions
        items = load_items("split2.json")
        add_opinions(items)
        self.server.RequestHandlerClass = make_handler(items, Store(self.path), review=True)
        self.items = items
        self.assertEqual(self.post(verdict="fix", reasons=["F3"], note=""), 200)
        saved = json.loads(self.path.read_text(encoding="utf-8"))[items[0]["id"]]
        self.assertEqual((saved["verdict"], saved["first_verdict"], saved["judge_verdict"]), ("fix", items[0]["first"]["verdict"], items[0]["judge"]["verdict"]))

    def test_rejects(self):
        for bad in ({"verdict": None}, {"id": "s001"}, {"verdict": "fix"}, {"verdict": "fix", "reasons": ["F1"], "note": " "},
                    {"reasons": ["F9"]}, {"scenes": [True]}, {"note": None}):
            self.assertEqual(self.post(**bad), 400, bad)
        self.assertEqual(self.post(origin="http://example.com"), 403)
        self.assertEqual(self.post(origin="http://example.com", site="cross-site"), 403)
        self.assertFalse(self.path.exists())

    def test_hides_split_and_service_checks(self):
        raw = urllib.request.urlopen(self.base + "/api/items").read().decode()
        for word in ("ungrounded", '"dev"', '"test"'):
            self.assertNotIn(word, raw)
        self.assertEqual(len(self.items), 20)


if __name__ == "__main__":
    unittest.main()
