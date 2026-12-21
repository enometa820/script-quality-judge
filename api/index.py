"""Vercel 함수로 판정기 웹을 연다.

주요 기능:
    1. web.server 의 요청 처리기를 그대로 써서 화면, 설계서, 예시, 새 판정을 준다.
왜: 개인 노트북의 서버가 꺼지거나 닿지 않아도 새 대본 판정이 되게 한다.
불리는 곳: Vercel 이 모든 주소를 이 함수로 넘긴다(vercel.json 의 rewrites).
입력: 환경 변수 ANTHROPIC_API_KEY.
출력: web.server 와 같은 HTTP 응답.
부작용: 모델 호출. 판정 횟수와 오류 기록은 /tmp 에 쓴다. 함수가 새로 뜨면 횟수가 0 으로 돌아간다.
관련 결정: docs/decision-log.md D46
"""
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
STATE = Path("/tmp/script-quality-judge")
STATE.mkdir(parents=True, exist_ok=True)

from judge import llm  # noqa: E402
from web.server import Quota, load_examples, make_handler  # noqa: E402


def log_to_tmp(kind: str, message: str) -> None:
    """오류를 /tmp 에 한 줄로 남긴다. 함수의 파일 시스템은 /tmp 만 쓸 수 있다. 실패: 던지지 않는다."""
    try:
        with (STATE / "errors.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"kind": kind, "message": message[:500]}, ensure_ascii=False) + "\n")
    except OSError:
        print(kind, message[:200], file=sys.stderr)


llm.log_error = log_to_tmp  # 고정한 판정 코드(judge/llm.py)는 고치지 않고 기록 자리만 바꾼다

_examples, _made = load_examples()
_Base = make_handler(_examples, Quota(STATE / "usage.json", 30, 5), feedback=STATE / "feedback.jsonl", made=_made)


class handler(_Base):
    """Vercel 이 찾는 이름이다. 동작은 web.server 의 처리기 그대로다."""

    def parse_request(self) -> bool:
        """요청을 읽고, rewrite 가 넘긴 원래 경로(__p)로 path 를 되돌린다. 실패: 부모와 같다."""
        ok = super().parse_request()
        if ok and self.path.startswith("/api/index"):
            self.path = parse_qs(urlsplit(self.path).query).get("__p", ["/"])[0]
        return ok
