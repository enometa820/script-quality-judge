"""라벨 화면을 이 컴퓨터에서만 열고 라벨을 파일에 저장한다.

주요 기능: 라벨할 대본을 순서대로 주고, 받은 라벨을 검사해 저장한다.
불리는 곳: python3 tools/label/server.py --port 4700
입력: data/labels/split.json, data/scripts/s*.json, 화면이 보낸 라벨 JSON
출력: data/labels/<round>.json
부작용: 라벨 파일을 쓴다. 127.0.0.1 밖에서는 접속할 수 없다.
"""
import argparse
import json
import os
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = Path(__file__).with_name("index.html")
REASONS = {"F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "fun", "order", "etc"}
MAX_BODY = 20_000


def check_label(body: dict, ids: set[str], need_note: bool = True) -> str | None:
    """라벨이 저장할 만한지 본다.

    What: 필수 칸과 값의 범위를 검사한다.
    Why: 이유 없는 「수정 필요」는 기준을 고칠 근거가 못 된다.
    Input: body 는 화면이 보낸 값, ids 는 라벨할 대본 id 다.
    Output: 문제가 있으면 고칠 말, 없으면 None.
    """
    if body.get("id") not in ids:
        return "모르는 대본이다"
    if body.get("verdict") not in ("pass", "fix"):
        return "통과나 수정 필요를 고른다"
    reasons, scenes, note = body.get("reasons"), body.get("scenes"), body.get("note")
    if not isinstance(reasons, list) or not all(isinstance(r, str) and r in REASONS for r in reasons):
        return "모르는 이유가 있다"
    if not isinstance(scenes, list) or not all(type(n) is int and 0 <= n < 20 for n in scenes):
        return "장면 번호가 틀렸다"
    if not isinstance(note, str) or len(note) > 1000:
        return "이유는 1,000자까지 적는다"
    if body["verdict"] == "fix" and (not reasons or (need_note and not note.strip())):
        return "수정 필요에는 문제 종류와 이유 한 줄이 필요하다"
    return None


class Store:
    """라벨 파일 하나를 읽고 쓴다. 요청이 겹쳐도 한 번에 하나씩 쓴다."""

    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()

    def read(self) -> dict:
        """저장된 라벨을 id 로 묶어 돌려준다. 파일이 없으면 빈 값이다."""
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def save(self, body: dict, extra: dict | None = None) -> None:
        """라벨 하나를 더하거나 바꾼다. extra 는 검토 단계가 붙이는 칸이다. 임시 파일에 쓴 뒤 바꿔 도중에 꺼져도 앞 라벨이 남는다."""
        with self.lock:
            labels = self.read()
            seconds = body.get("seconds")
            labels[body["id"]] = {
                "verdict": body["verdict"],
                "reasons": body["reasons"],
                "scenes": body["scenes"],
                "note": body["note"].strip(),
                "unsure": bool(body.get("unsure")),
                "seconds": seconds if type(seconds) is int and seconds >= 0 else None,
                "labeled_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                **(extra or {}),
            }
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(labels, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)


def load_items(split: str = "split.json") -> list[dict]:
    """라벨할 대본을 화면 순서로 읽는다. 조정용 · 시험용 구분과 쇼더스의 자체 검사 결과는 보내지 않는다."""
    order = json.loads((ROOT / "data/labels" / split).read_text(encoding="utf-8"))["order"]
    items = []
    for item_id in order:
        raw = json.loads((ROOT / f"data/scripts/{item_id}.json").read_text(encoding="utf-8"))
        items.append({
            "id": item_id,
            "kind": raw["kind"],
            "format": raw["applied_format"],
            "source": raw["source_text"],
            "scenes": [s["text"] for s in raw["script"]["sections"]],
        })
    return items


RESULTS = {"round2": "labels-v6-test.json", "round3": "labels-v7-test.json"}


def add_opinions(items: list[dict], round_name: str = "round2") -> None:
    """검토 단계용으로 대본마다 처음 라벨과 판정기의 의견을 붙인다. 처음 라벨을 다 붙인 뒤에만 쓴다."""
    path = ROOT / f"data/labels/{round_name}.json"
    first = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}  # 없으면 의견을 먼저 보는 회차다
    judged = {r["id"]: r for r in json.loads((ROOT / "data/evals" / RESULTS[round_name]).read_text(encoding="utf-8"))}
    for item in items:
        result = judged[item["id"]]
        item["first"] = first.get(item["id"])
        item["judge"] = {"verdict": result["verdict"], "issues": result["issues"], "unsure": result.get("unsure", [])}


def make_handler(items: list[dict], store: Store, review: bool = False):
    """대본과 저장소를 쥔 요청 처리기를 만든다. review 면 판정기의 의견을 본 뒤의 최종 판단을 받는다."""
    ids = {i["id"] for i in items}

    class Handler(BaseHTTPRequestHandler):
        """GET / 는 화면, GET /api/items 는 대본과 라벨, POST /api/labels 는 저장이다."""

        def reply(self, code: int, body: bytes, kind: str = "application/json") -> None:
            """상태 코드와 본문을 보낸다."""
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def reply_json(self, code: int, value) -> None:
            """값을 JSON 으로 보낸다."""
            self.reply(code, json.dumps(value, ensure_ascii=False).encode())

        def do_GET(self) -> None:
            """화면과 대본을 준다."""
            if self.path == "/":
                self.reply(200, PAGE.read_bytes(), "text/html")
            elif self.path == "/api/items":
                self.reply_json(200, {"items": items, "labels": self.labels()})
            else:
                self.reply_json(404, {"error": "없는 주소다"})

        def do_POST(self) -> None:
            """라벨을 검사하고 저장한다. 다른 사이트가 보낸 요청은 거절한다.

            프록시를 거치면 Host 가 바뀌어 Origin 과 달라진다. 그래서 브라우저가 붙이는 Sec-Fetch-Site 를 먼저 본다.
            """
            if self.path != "/api/labels":
                return self.reply_json(404, {"error": "없는 주소다"})
            same = self.headers.get("Sec-Fetch-Site") == "same-origin" or self.headers.get("Origin") == f"http://{self.headers.get('Host')}"
            if not same:
                return self.reply_json(403, {"error": "이 화면에서만 저장한다"})
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= MAX_BODY:
                    raise ValueError("크기")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("꼴")
            except ValueError:
                return self.reply_json(400, {"error": "읽을 수 없는 요청이다"})
            problem = check_label(body, ids, need_note=not review)
            if problem:
                return self.reply_json(400, {"error": problem})
            first = next((i["first"] for i in items if review and i["id"] == body["id"]), None)
            judged = next((i["judge"]["verdict"] for i in items if review and i["id"] == body["id"]), None)
            extra = {"reviewed": "판정기의 지적과 원문 근거를 본 뒤 붙였다", "first_verdict": first and first["verdict"], "judge_verdict": judged}
            store.save(body, extra if review else None)
            return self.reply_json(200, {"labels": self.labels()})

        def labels(self) -> dict:
            """저장된 라벨을 준다. 검토 단계에서는 검토를 마친 것만 준다."""
            saved = store.read()
            return {k: v for k, v in saved.items() if v.get("reviewed")} if review else saved

        def log_message(self, *args) -> None:
            """요청마다 찍는 기록을 끈다. 오류는 응답으로 알린다."""

    return Handler


def main() -> None:
    """인자를 읽고 서버를 켠다."""
    parser = argparse.ArgumentParser(description="대본 라벨 화면")
    parser.add_argument("--port", type=int, default=4700)
    parser.add_argument("--round", default="round1", choices=["round1", "round2", "round3", "test"])
    parser.add_argument("--review", action="store_true", help="2회차 라벨을 판정기의 의견과 같이 다시 본다")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "data/labels")
    args = parser.parse_args()
    if args.review and args.round not in RESULTS:
        parser.error("--review 는 --round round2 나 round3 과 같이 쓴다")
    items = load_items({"round2": "split2.json", "round3": "split3.json"}.get(args.round, "split.json"))
    if args.review:
        add_opinions(items, args.round)
    name = f"{args.round}-reviewed" if args.review else args.round
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(items, Store(args.out_dir / f"{name}.json"), args.review))
    print(f"http://127.0.0.1:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
