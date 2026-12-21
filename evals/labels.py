"""판정기 결과를 사람 라벨과 견준다.

주요 기능: 조정용(1 · 2회차 라벨 30개)은 여러 번 재고, 시험용(3회차 라벨 10개)은 판정기를 고정한 뒤 한 번만 잰다.
2회차 라벨은 판정기의 지적을 보고 다시 붙인 것이 있으면 그것을 쓴다.
불리는 곳: python3 -m evals.labels --split dev | --freeze | --split test
입력: data/labels/round1 ~ round3.json · split3.json, data/scripts/.
`--split reviewed` 는 지적을 본 뒤 다시 붙인 라벨(round2-reviewed.json)로 다시 센다.
출력: 표준 출력과 data/evals/labels-v7-<split>.json. 앞 버전의 결과는 labels-v5-* · labels-v6-*.json 에 있다(git 태그 judge-v5 · judge-v6).
부작용: 모델 호출. --freeze 는 data/labels/freeze-v7.json 을 쓴다.
"""
import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from evals.mutations import wilson
from judge import llm
from judge.core import judge, load

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ("judge/prompts.py", "judge/core.py", "judge/rules.py", "judge/llm.py")
FREEZE, OUT = "data/labels/freeze-v7.json", "data/evals/labels-v7-{}.json"


def fingerprint() -> str:
    """판정에 영향을 주는 코드와 모델 이름의 해시를 낸다."""
    text = "".join((ROOT / f).read_text(encoding="utf-8") for f in FROZEN) + llm.MODEL
    return hashlib.sha256(text.encode()).hexdigest()


def read(path: str) -> dict:
    """레포 안의 JSON 파일을 읽는다."""
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def run(item_id: str) -> dict:
    """대본 하나를 판정한다. 판정 못 함은 error 로 남긴다."""
    try:
        return {"id": item_id, **judge(load(read(f"data/scripts/{item_id}.json")))}
    except llm.JudgeError as error:
        return {"id": item_id, "verdict": "error", "issues": [], "error": str(error)}


def report(rows: list[dict], labels: dict) -> None:
    """맞은 수를 사람의 「수정 필요」와 「통과」로 나눠 낸다. 한쪽으로만 답하는 판정기를 드러내기 위해서다."""
    for value, title in (("fix", "사람이 수정 필요로 본 것을 잡음"), ("pass", "사람이 통과로 본 것을 통과시킴")):
        part = [r for r in rows if labels[r["id"]]["verdict"] == value]
        hit = sum(r["verdict"] == value for r in part)
        low, high = wilson(hit, len(part))
        print(f"{title}: {hit}/{len(part)}" + (f" (95% 구간 {low:.0%} ~ {high:.0%})" if part else ""))
    hit = sum(r["verdict"] == labels[r["id"]]["verdict"] for r in rows)
    low, high = wilson(hit, len(rows))
    print(f"전체 일치: {hit}/{len(rows)} (95% 구간 {low:.0%} ~ {high:.0%})")
    fixes = sum(labels[r["id"]]["verdict"] == "fix" for r in rows)
    print(f"견줄 값, 늘 한쪽으로만 답할 때: {max(fixes, len(rows) - fixes)}/{len(rows)}")
    for r in rows:
        label = labels[r["id"]]
        mark = "같음" if r["verdict"] == label["verdict"] else "다름"
        print(f"\n[{mark}] {r['id']} 사람 {label['verdict']} {label['reasons']}{' 애매함' if label['unsure'] else ''} · 판정기 {r['verdict']}")
        if label["note"]:
            print(f"  사람: {label['note']}")
        for i in r["issues"]:
            print(f"  판정기 {i['id']} {i['votes']}: {i['reason'][:130]}")


def main() -> int:
    """고르거나 고정하거나 잰다. 규칙을 어기면 2 를 돌려준다."""
    parser = argparse.ArgumentParser(description="사람 라벨과 견준다")
    parser.add_argument("--split", choices=["dev", "test", "reviewed", "clean"])
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    frozen = ROOT / FREEZE
    if args.freeze:
        if frozen.exists():
            print("이미 고정했다", file=sys.stderr)
            return 2
        frozen.write_text(json.dumps({"sha256": fingerprint(), "model": llm.MODEL, "at": datetime.now().astimezone().isoformat(timespec="seconds")}, indent=1) + "\n", encoding="utf-8")
        print("판정기를 고정했다")
        return 0
    if not args.split:
        parser.error("--split 이나 --freeze 가 필요하다")
    if args.split == "reviewed":
        # 판정기의 지적을 본 뒤 다시 붙인 라벨로 저장된 시험 결과를 다시 센다. 모델을 부르지 않는다.
        labels = read("data/labels/round3-reviewed.json")
        rows = [r for r in read(OUT.format("test")) if r["id"] in labels]
        print(f"판정기의 의견을 본 뒤 사람이 고른 최종 판단과 견준다({len(rows)}개). 독립된 정확도가 아니라 동의율이다.")
        report(rows, labels)
        return 0
    out = ROOT / OUT.format(args.split)
    if args.split == "clean":
        # 고치는 데 쓰지 않은 4회차 대본을 고정한 판정기로 한 번만 판정한다. 채점은 evals/clean.py 가 한다.
        out = ROOT / OUT.format("clean")
        if not frozen.exists() or read(FREEZE)["sha256"] != fingerprint() or out.exists():
            print("판정기가 고정한 것과 다르거나 이미 쟀다", file=sys.stderr)
            return 2
        with ThreadPoolExecutor(4) as pool:
            rows = list(pool.map(run, read("data/labels/split4.json")["order"]))
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print("판정을 저장했다:", {v: sum(r["verdict"] == v for r in rows) for v in ("pass", "fix", "error")})
        return 2 if any(r["verdict"] == "error" for r in rows) else 0
    if args.split == "test":
        if not frozen.exists() or read(FREEZE)["sha256"] != fingerprint():
            print("판정기가 고정되지 않았거나 고정한 뒤에 바뀌었다", file=sys.stderr)
            return 2
        if out.exists():
            print(f"시험용은 이미 쟀다. 결과는 {out} 에 있다", file=sys.stderr)
            return 2
        ids, labels = read("data/labels/split3.json")["order"], None  # 3회차는 판정기의 의견을 먼저 보고 붙인다
    else:
        labels = {**read("data/labels/round1.json"), **read("data/labels/round2.json"), **read("data/labels/round2-reviewed.json")}
        ids = sorted(labels)
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(run, ids))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if labels is None:
        print("판정을 저장했다:", {v: sum(r["verdict"] == v for r in rows) for v in ("pass", "fix", "error")})
    else:
        report(rows, labels)
    return 2 if any(r["verdict"] == "error" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
