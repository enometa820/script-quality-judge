"""명령줄에서 대본 파일을 판정한다.

불리는 곳: python3 -m judge <파일> [--json]
입력: 대본 JSON 파일. 출력: 표준 출력. 부작용: 모델 호출과 답 저장.
종료 코드: 0 통과, 1 수정 필요, 2 판정 못 함이나 입력 오류.
"""
import argparse
import json
import sys
from pathlib import Path

from judge.core import judge, load
from judge.llm import JudgeError

VERDICT = {"pass": "통과", "fix": "수정 필요"}


def render(result: dict) -> str:
    """결과를 사람이 읽는 글로 바꾼다. 막는 이유를 먼저, 제안과 분량을 뒤에 둔다."""
    lines = [f"결과: {VERDICT[result['verdict']]}"]
    for n, i in enumerate(result["issues"], 1):
        where = f" · 장면 {i['scene']}" if i["scene"] else ""
        lines.append(f"\n{n}. {i['name']} ({i['id']}{where} · {i['votes']} 일치)\n   {i['reason']}")
        if i["script_quote"]:
            lines.append(f"   대본: {i['script_quote']}")
        if i["source_quote"]:
            lines.append(f"   원문: {i['source_quote']}")
    if result["unsure"]:
        lines.append("\n확인해 볼 것 (판정이 갈려 막지 않았다)")
        lines += [f"- {i['name']} ({i['id']}): {i['reason']}" for i in result["unsure"]]
    if result["suggestions"]:
        lines.append("\n개선 제안")
        lines += [f"- 장면 {s['scene']}: {s['advice']} ({s['id']})" for s in result["suggestions"]]
    a = result["amount"]
    text = f"\n분량: {a['chars']}자, 낭독 {'약 ' if a['estimated'] else ''}{a['narration_sec']}초"
    if "target_sec" in a:
        text += f" / 목표 {a['target_sec']}초 ({a['filled']:.0%})" + (f", 약 {a['chars_short']}자 부족" if a["chars_short"] else "")
    return "\n".join([*lines, text])


def main() -> int:
    """파일을 읽어 판정하고 종료 코드를 돌려준다."""
    parser = argparse.ArgumentParser(prog="judge", description="쇼츠 대본을 판정한다")
    parser.add_argument("file", type=Path)
    parser.add_argument("--json", action="store_true", help="JSON 으로 낸다")
    args = parser.parse_args()
    try:
        item = load(json.loads(args.file.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"입력을 읽지 못했다: {error!r}", file=sys.stderr)
        return 2
    try:
        result = judge(item)
    except JudgeError as error:
        print(json.dumps({"verdict": "error", "reason": str(error)}, ensure_ascii=False) if args.json else f"결과: 판정 못 함\n{error}")
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=1) if args.json else render(result))
    return 1 if result["verdict"] == "fix" else 0


if __name__ == "__main__":
    sys.exit(main())
