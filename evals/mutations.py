"""한 가지 결함을 심은 대본으로 판정기를 시험한다.

주요 기능: 정상 대본, 뜻이 같은 변형, 결함 대본을 판정해 유형별로 센다.
불리는 곳: python3 -m evals.mutations [--limit N]
입력: evals/mutations.json, 예시 원문. 출력: 표준 출력과 data/evals/mutations.json.
부작용: 판정기를 거쳐 모델을 부른다. 라벨 대상 대본은 쓰지 않는다.
"""
import argparse
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from judge import rules
from judge.core import judge, load
from judge.llm import JudgeError

ROOT = Path(__file__).resolve().parents[1]


def wilson(hit: int, total: int) -> tuple[float, float]:
    """비율의 95% Wilson 구간을 돌려준다. 표본이 적을 때 얼마나 모르는지 보인다."""
    if not total:
        return 0.0, 1.0
    z, p = 1.96, hit / total
    mid, half = p + z * z / (2 * total), z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return max(0.0, (mid - half) / (1 + z * z / total)), min(1.0, (mid + half) / (1 + z * z / total))


def edit(scenes: list[str], change: dict) -> list[str]:
    """장면 번호별로 문장을 바꾸거나(null 이면) 지운다. 없는 번호면 KeyError."""
    table = dict(enumerate(scenes, 1))
    for number, text in change.items():
        if int(number) not in table:
            raise KeyError(number)
        table[int(number)] = text
    return [t for t in table.values() if t]


def cases() -> list[dict]:
    """시험 파일을 한 줄에 대본 하나인 목록으로 편다."""
    out = []
    for base in json.loads((ROOT / "evals/mutations.json").read_text(encoding="utf-8"))["bases"]:
        source = base.get("source") or json.loads((ROOT / f"data/scripts/{base['source_from']}.json").read_text(encoding="utf-8"))["source_text"]
        common = {"base": base["id"], "source": source, "kind": base["kind"]}
        out.append({**common, "group": "정상", "type": "정상", "expect": [], "scenes": base["scenes"]})
        out += [{**common, "group": "정상", "type": "뜻이 같은 변형", "expect": [], "scenes": edit(base["scenes"], c)} for c in base["same"]]
        out += [{**common, "group": "결함", "type": d["type"], "expect": d["expect"], "scenes": edit(base["scenes"], d["edit"])} for d in base["defects"]]
    return out


def run(case: dict) -> dict:
    """대본 하나를 판정하고 기대와 견준다. 판정 못 함은 맞은 것으로 세지 않는다."""
    row = {k: case[k] for k in ("base", "group", "type", "expect", "scenes")}
    row["number_rule"] = bool(rules.new_numbers(case["source"], case["scenes"]))
    try:
        result = judge(load(case))
    except JudgeError as error:
        return {**row, "verdict": "error", "error": str(error), "issues": [], "ok": False}
    ids = {i["id"] for i in result["issues"]}
    ok = result["verdict"] == "pass" if case["group"] == "정상" else bool(ids & set(case["expect"]))
    return {**row, "verdict": result["verdict"], "issues": result["issues"], "dropped": result["dropped"], "ok": ok}


def main() -> int:
    """모두 판정해 표와 어긋난 사례를 낸다. 판정 못 함이 있으면 2 를 돌려준다."""
    parser = argparse.ArgumentParser(description="결함을 심은 대본으로 시험한다")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(run, cases()[: args.limit]))
    out = ROOT / "data/evals/mutations.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for group, title in (("결함", "심은 결함을 알맞은 이유로 잡음"), ("정상", "정상 대본을 통과시킴")):
        part = [r for r in rows if r["group"] == group]
        hit = sum(r["ok"] for r in part)
        low, high = wilson(hit, len(part))
        print(f"{title}: {hit}/{len(part)} (95% 구간 {low:.0%} ~ {high:.0%})")
        for kind in dict.fromkeys(r["type"] for r in part):
            same = [r for r in part if r["type"] == kind]
            print(f"  {kind}: {sum(r['ok'] for r in same)}/{len(same)}")
    broken = [r for r in rows if r["group"] == "결함"]
    print(f"견줄 값, 숫자 대조만 썼을 때 잡은 결함: {sum(r['number_rule'] for r in broken)}/{len(broken)}")
    print("\n어긋난 사례")
    for r in rows:
        if not r["ok"]:
            print(f"- {r['base']} · {r['type']} · 결과 {r['verdict']} · 기대 {r['expect'] or '통과'}")
            for i in r["issues"]:
                print(f"    {i['id']} {i['votes']} {i['reason'][:110]}")
    return 2 if any(r["verdict"] == "error" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
