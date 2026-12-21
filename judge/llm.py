"""모델을 불러 정해진 꼴의 JSON 을 받는다. 받은 답은 파일에 남겨 다시 쓴다.

주요 기능: 연결 고르기, 재시도, 답 저장.
불리는 곳: judge/core.py
입력: 프롬프트와 JSON Schema. 출력: dict.
부작용: 모델 호출, data/judge-cache/ 와 logs/errors.jsonl 쓰기.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = os.environ.get("JUDGE_MODEL", "claude-sonnet-5-5")
TIMEOUT = 180
RETRIES = 2


class JudgeError(Exception):
    """판정을 끝내지 못했다. 이 오류가 나면 통과로 세지 않는다."""


def log_error(kind: str, message: str) -> None:
    """오류를 JSON 한 줄로 남긴다. fingerprint 는 같은 오류를 묶는 값이다."""
    path = ROOT / "logs/errors.jsonl"
    path.parent.mkdir(exist_ok=True)
    row = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "kind": kind,
        "message": message[:500],
        "fingerprint": hashlib.sha256(f"{kind}:{message[:80]}".encode()).hexdigest()[:12],
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def via_command(prompt: str, schema: dict) -> dict:
    """실행기나 claude CLI 로 부른다.

    Why: 빈 임시 폴더에서 부른다. 레포의 지침 파일이 판정에 섞이지 않게 하기 위해서다.
    Exception: 종료 코드가 0 이 아니거나 구조화된 답이 없으면 JudgeError.
    """
    schema_text = json.dumps(schema, ensure_ascii=False)
    runner = os.environ.get("JUDGE_RUNNER")
    if runner:
        cmd = [runner, "--label", "script-quality-judge", "--model", MODEL, "--max-turns", "3", "--tools", "", "--isolate", "--raw", "--json-schema", schema_text, "--", prompt]
    else:
        cmd = ["claude", "-p", prompt, "--model", MODEL, "--max-turns", "3", "--tools", "", "--output-format", "json", "--json-schema", schema_text, "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "project"]
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, cwd=folder, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise JudgeError(f"명령 종료 코드 {done.returncode}: {(done.stderr or done.stdout)[:300]}")
    answer = json.loads(done.stdout).get("structured_output")
    if not isinstance(answer, dict):
        raise JudgeError("구조화된 답이 없다")
    return answer


def via_sdk(prompt: str, schema: dict) -> dict:
    """공식 SDK 로 부른다. 키는 SDK 가 환경 변수에서 읽는다."""
    import anthropic  # 이 길을 쓸 때만 필요하다

    reply = anthropic.Anthropic(timeout=TIMEOUT).messages.create(
        model=MODEL,
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
    )
    if reply.stop_reason != "end_turn":
        raise JudgeError(f"답이 끝나지 않았다: {reply.stop_reason}")
    return json.loads("".join(b.text for b in reply.content if b.type == "text"))


def call_model(prompt: str, schema: dict) -> dict:
    """되는 연결을 골라 한 번 부른다. 연결이 없으면 JudgeError."""
    if os.environ.get("JUDGE_RUNNER"):
        return via_command(prompt, schema)
    if os.environ.get("ANTHROPIC_API_KEY"):
        return via_sdk(prompt, schema)
    if shutil.which("claude"):
        return via_command(prompt, schema)
    raise JudgeError("모델 연결이 없다. ANTHROPIC_API_KEY 를 넣거나 claude CLI 에 로그인한다")


def ask(prompt: str, schema: dict, run: int = 0, check=lambda answer: None, folder: Path | None = None) -> dict:
    """저장된 답이 있으면 쓰고, 없으면 불러서 저장한다.

    What: 모델 · 프롬프트 · 스키마 · 회차가 같으면 같은 답을 돌려준다.
    Why: 기준을 고친 뒤 다시 셀 때 비용이 들지 않고, 결과를 다른 사람이 재현할 수 있다.
    Input: run 은 같은 질문을 되풀이할 때의 회차다. check 는 답이 불완전하면 JudgeError 를 내는 함수다. 불완전한 답은 저장하지 않고 다시 묻는다.
    Output: 스키마를 따른 dict.
    Exception: 재시도까지 실패하면 JudgeError. 원인은 logs/errors.jsonl 에 남는다.
    """
    key = hashlib.sha256(json.dumps([MODEL, prompt, schema, run], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
    path = (folder or ROOT / "data/judge-cache") / f"{key}.json"
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))["answer"]
        try:
            check(saved)
            return saved
        except JudgeError as error:
            log_error("BadCache", f"{path.name}: {error}")
    for attempt in range(RETRIES + 1):
        try:
            answer = call_model(prompt, schema)
            check(answer)
            break
        except Exception as error:  # SDK 와 명령의 오류 종류가 달라 한곳에서 받고 기록한다
            log_error(type(error).__name__, str(error))
            if attempt == RETRIES:
                raise JudgeError(str(error)) from error
            time.sleep(2 * (attempt + 1))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{run}.tmp")
    tmp.write_text(json.dumps({"model": MODEL, "run": run, "answer": answer}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return answer
