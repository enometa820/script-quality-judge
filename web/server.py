"""판정기를 웹에서 써 보게 한다.

주요 기능: 모은 대본 23개의 저장된 결과를 보여 주고, 새 원문과 대본을 받아 판정한다.
불리는 곳: python3 -m web.server --port 4710
입력: data/scripts · data/labels · data/judge-cache, 화면이 보낸 원문과 대본. 출력: HTTP 응답.
부작용: 새 판정은 모델을 부른다. 하루 횟수를 <state>/usage.json 에 센다. 보낸 글은 저장하지 않는다.
"""
import argparse
import functools
import json
import os
import re
import tempfile
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from judge import llm
from judge.core import judge, load
from judge.prompts import BEATS

ROOT = Path(__file__).resolve().parents[1]
PAGE = Path(__file__).with_name("index.html")
DOC = ROOT / "docs/doc-page.html"  # archify 로 만든 한 장짜리 설계서. 원본은 docs/doc-page.archify.md
KST = timezone(timedelta(hours=9))
FEATURED = ["s003", "s002", "s054", "s050", "s052", "s007", "s046", "s040"]  # 기준마다 걸린 예와 통과 예
KINDS = {"news", "knowledge", "product", "community", "blog"}
MAX_SOURCE, MAX_SCENES, MAX_SCENE, MAX_BODY = 3000, 12, 300, 40_000


def refuse(*_args) -> dict:
    """모델 호출을 막는다."""
    raise llm.JudgeError("저장된 답이 없다")


def load_examples() -> tuple[list[dict], dict]:
    """대본 23개의 원문, 판정, 사람 라벨을 읽는다.

    Why: 예시를 여는 데 모델 비용이 들지 않게, 읽는 동안에는 저장된 답만 쓴다.
    Exception: 저장된 답이 없으면 JudgeError. 요청을 받기 전에 한 번만 부른다.
    """
    real, llm.call_model = llm.call_model, refuse
    try:
        return read_examples()
    finally:
        llm.call_model = real


def read_examples() -> tuple[list[dict], dict]:
    """대본마다 판정과 라벨을 묶는다."""
    read = lambda p: json.loads((ROOT / p).read_text(encoding="utf-8"))  # noqa: E731
    labels, split = {**read("data/labels/round1.json"), **read("data/labels/round2.json")}, read("data/labels/split.json")
    final = {**read("data/labels/round2-reviewed.json"), **read("data/labels/round3-reviewed.json")}
    blind = {r["id"]: r for r in read("data/labels/round4-ai-blind.json")}
    tests = read("data/evals/mutations.json")
    made = {k: [sum(k in t["expect"] for t in tests), sum(k in t["expect"] and t["ok"] for t in tests)] for k in ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8")}
    out = []
    for path in sorted((ROOT / "data/scripts").glob("s*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("round") == 4 and not (ROOT / "data/evals/labels-v7-clean.json").exists():
            continue  # 3회차 대본은 시험을 마친 뒤에 보인다
        item, label = load(raw), labels.get(raw["id"])
        group = "4회차 · 깨끗한 검증" if raw.get("round") == 4 else "3회차 · 판정을 먼저 봄" if raw.get("round") == 3 else "2회차 시험용" if raw.get("round") == 2 else "조정용" if raw["id"] in split["test"] + split["dev"] else "기준의 예시"
        out.append({
            "id": raw["id"], "kind": raw["kind"], "source": item["source"], "scenes": item["scenes"],
            "origin": raw["source_license"], "url": raw.get("source_url"), "group": group,
            "label": label and {"verdict": label["verdict"], "note": label["note"]},
            "final": final.get(raw["id"], {}).get("verdict"),
            "ai": blind.get(raw["id"], {}).get("verdict"),
            "beat": item["format"] in BEATS, "result": judge(item),
        })
    return out, made


def check_input(body) -> dict | str:
    """새 대본을 검사한다.

    Input: 화면이 보낸 값. Output: 판정 입력, 또는 고칠 점을 적은 글.
    """
    if not isinstance(body, dict):
        return "보낸 값의 꼴이 틀렸습니다"
    source, script, kind = body.get("source"), body.get("script"), body.get("kind") or None
    if not isinstance(source, str) or not source.strip():
        return "원문을 넣어 주세요"
    if not isinstance(script, str) or not script.strip():
        return "대본을 넣어 주세요"
    if len(source) > MAX_SOURCE:
        return f"원문은 {MAX_SOURCE:,}자까지 넣을 수 있습니다. 지금은 {len(source):,}자입니다"
    scenes = [line.strip() for line in script.splitlines() if line.strip()]
    if len(scenes) > MAX_SCENES or any(len(s) > MAX_SCENE for s in scenes):
        return f"대본은 {MAX_SCENES}줄까지, 한 줄은 {MAX_SCENE}자까지 넣을 수 있습니다"
    if kind is not None and (not isinstance(kind, str) or kind not in KINDS):
        return "모르는 글 종류입니다"
    return load({"source": source.strip(), "scenes": scenes, "kind": kind, "target_sec": 35})


class Quota:
    """하루 판정 횟수를 센다. 다시 켜도 전체 횟수가 남게 파일에 쓴다."""

    def __init__(self, path: Path, total: int, per_visitor: int):
        self.path, self.total, self.per_visitor = path, total, per_visitor
        self.lock, self.day, self.visitors = threading.Lock(), None, defaultdict(int)

    def used(self) -> int:
        """오늘 쓴 전체 횟수를 읽는다. 파일이 깨졌으면 한도를 다 쓴 것으로 본다."""
        today = datetime.now(KST).date().isoformat()
        if self.day != today:
            self.day = today
            self.visitors.clear()
        if not self.path.exists():
            return 0
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            return int(saved["count"]) if saved["day"] == today else 0
        except (ValueError, KeyError, TypeError) as error:
            llm.log_error("Quota", repr(error))
            return self.total

    def left(self) -> int:
        """오늘 남은 전체 횟수를 돌려준다."""
        with self.lock:
            return max(0, self.total - self.used())

    def take(self, visitor: str) -> str | None:
        """한 번을 쓴다. 한도를 넘으면 쓰지 않고 이유를 돌려준다."""
        with self.lock:
            used = self.used()
            if used >= self.total:
                return "오늘 준비한 판정 횟수를 다 썼습니다. 예시 23개는 계속 볼 수 있습니다"
            if self.visitors[visitor] >= self.per_visitor:
                return f"한 사람이 하루에 {self.per_visitor}번까지 판정할 수 있습니다"
            self.visitors[visitor] += 1
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"day": self.day, "count": used + 1}), encoding="utf-8")
            os.replace(tmp, self.path)
            return None


def judge_new(item: dict) -> dict:
    """새 대본을 판정한다. 답을 임시 폴더에만 두고 끝나면 지운다."""
    with tempfile.TemporaryDirectory() as folder:
        return judge(item, ask=functools.partial(llm.ask, folder=Path(folder)))


def make_handler(examples: list[dict], quota: Quota, run=judge_new, slots: int = 2, feedback: Path | None = None, made: dict | None = None):
    """예시와 한도를 쥔 요청 처리기를 만든다. run 은 시험에서 바꾼다."""
    gate, vote_lock = threading.BoundedSemaphore(slots), threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        """GET / 화면, GET /doc 설계서, GET /api/examples 예시, POST /api/judge 새 판정, GET /healthz 상태."""

        timeout = 30

        def reply(self, code: int, value, kind: str = "application/json") -> None:
            """상태 코드와 본문을 보낸다."""
            body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            for name, text in {
                "Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body)), "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline' https://cdn.jsdelivr.net; font-src https://cdn.jsdelivr.net data:; img-src data: blob:; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'",
            }.items():
                self.send_header(name, text)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_GET(self) -> None:
            """화면, 예시, 상태를 준다."""
            if self.path == "/":
                self.reply(200, PAGE.read_bytes(), "text/html")
            elif self.path == "/doc" and DOC.exists():
                self.reply(200, DOC.read_bytes(), "text/html")
            elif self.path == "/api/examples":
                self.reply(200, {"examples": examples, "featured": FEATURED, "left": quota.left()})
            elif self.path == "/healthz":
                self.reply(200, {"ok": True})
            else:
                self.reply(404, {"error": "없는 주소입니다"})

        do_HEAD = do_GET

        def do_POST(self) -> None:
            """새 대본을 판정한다. 검사 → 자리 → 한도 순서로 보고, 막힌 요청은 횟수를 쓰지 않는다."""
            if self.path == "/api/feedback":
                return self.vote()
            if self.path != "/api/judge":
                return self.reply(404, {"error": "없는 주소입니다"})
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= MAX_BODY:
                    raise ValueError("크기")
                item = check_input(json.loads(self.rfile.read(size)))
            except ValueError:
                return self.reply(400, {"error": "보낸 글을 읽을 수 없습니다"})
            if isinstance(item, str):
                return self.reply(400, {"error": item})
            if not gate.acquire(blocking=False):
                return self.reply(503, {"error": "다른 판정이 진행 중입니다. 30초 뒤에 다시 눌러 주세요"})
            try:
                # 앞단의 프록시가 붙인 마지막 주소만 믿는다. 앞쪽 값은 보내는 사람이 꾸밀 수 있다.
                visitor = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[-1].strip()
                stop = quota.take(visitor)
                if stop:
                    return self.reply(429, {"error": stop})
                started = time.monotonic()
                result = run(item)
                return self.reply(200, {"source": item["source"], "scenes": item["scenes"], "result": result, "seconds": round(time.monotonic() - started), "left": quota.left()})
            except llm.JudgeError:
                return self.reply(502, {"error": "모델이 답하지 않아 판정하지 못했습니다. 잠시 뒤 다시 눌러 주세요"})
            finally:
                gate.release()

        def vote(self) -> None:
            """판정에 동의했는지를 한 줄로 남긴다. 글과 방문자 주소는 남기지 않는다. 파일이 2MB 를 넘으면 더 쓰지 않는다."""
            try:
                size = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(size)) if 0 < size <= 200 else None
                target, agree = body["target"], body["agree"]
                if not (isinstance(target, str) and re.fullmatch(r"s\d{3}|new", target) and isinstance(agree, bool)):
                    raise ValueError("꼴")
            except (ValueError, KeyError, TypeError):
                return self.reply(400, {"error": "보낸 값을 읽을 수 없습니다"})
            if feedback and (not feedback.exists() or feedback.stat().st_size < 2_000_000):
                with vote_lock, feedback.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"day": datetime.now(KST).date().isoformat(), "target": target, "agree": agree}) + "\n")
            return self.reply(200, {"ok": True})

        def log_message(self, *args) -> None:
            """요청 기록을 끈다. 방문자의 주소와 글을 남기지 않는다."""

    return Handler


def main() -> None:
    """인자를 읽고 서버를 켠다."""
    parser = argparse.ArgumentParser(description="판정기 웹")
    parser.add_argument("--port", type=int, default=4710)
    parser.add_argument("--daily", type=int, default=30, help="하루 전체 판정 횟수")
    parser.add_argument("--per-visitor", type=int, default=5, help="한 사람의 하루 판정 횟수")
    parser.add_argument("--state", type=Path, default=ROOT / "logs")
    args = parser.parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    examples, made = load_examples()
    handler = make_handler(examples, Quota(args.state / "usage.json", args.daily, args.per_visitor), feedback=args.state / "feedback.jsonl", made=made)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    print(f"http://127.0.0.1:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
