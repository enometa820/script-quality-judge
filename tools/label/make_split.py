"""라벨할 대본 20개를 조정용 8개와 시험용 12개로 나눈다.

주요 기능: 원문 종류마다 정한 수만큼 뽑고 라벨 화면에 보일 순서를 섞는다.
불리는 곳: 손으로 한 번 실행한다. 규칙은 docs/spec/labeling.md 다.
입력: data/scripts/s*.json
출력: data/labels/split.json (dev · test · order)
부작용: 라벨이 이미 있으면 나누기를 바꾸지 않고 멈춘다.
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = 20261222
EXAMPLES = {"s001", "s002", "s003"}  # 기준 문서의 예시로 써서 라벨에서 뺀다
FORCED_DEV = {"s011", "s013"}  # 라벨 전에 대화에서 언급했다
SAME_SOURCE = {"s010": "s024"}  # 원문이 같아 같은 쪽에 둔다
DEV_QUOTA = {"news": 3, "knowledge": 2, "community": 1, "blog": 2}


def split(kinds: dict[str, str]) -> dict:
    """종류별 할당량으로 나눈다.

    What: 대본 id 를 dev · test 로 가르고 표시 순서를 만든다.
    Why: 무작위로만 나누면 8개에 한 종류가 몰린다.
    Input: kinds 는 id → 원문 종류다.
    Output: {"seed", "dev", "test", "order"}.
    Exception: dev 가 8개가 아니면 ValueError 를 낸다.
    """
    rng = random.Random(SEED)
    dev = set(FORCED_DEV)
    for kind, quota in DEV_QUOTA.items():
        need = quota - sum(kinds[i] == kind for i in dev)
        # 짝의 뒤쪽 id 는 빼고 뽑는다. 앞쪽이 뽑히면 짝을 같이 넣는다.
        pool = sorted(i for i, k in kinds.items() if k == kind and i not in dev and i not in SAME_SOURCE.values())
        rng.shuffle(pool)
        for item in pool:
            group = {item, SAME_SOURCE.get(item, item)}
            if len(group) <= need:
                dev |= group
                need -= len(group)
    if len(dev) != sum(DEV_QUOTA.values()):
        raise ValueError(f"조정용이 {len(dev)}개다")
    order = sorted(kinds)
    rng.shuffle(order)
    return {"seed": SEED, "dev": sorted(dev), "test": sorted(set(kinds) - dev), "order": order}


def main() -> int:
    """대본을 읽어 나누고 저장한다. 라벨이 있으면 1 을 돌려준다."""
    if (ROOT / "data/labels/round1.json").exists():
        print("라벨이 이미 있어 나누기를 바꾸지 않는다", file=sys.stderr)
        return 1
    kinds = {}
    for path in sorted((ROOT / "data/scripts").glob("s*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        if item["id"] not in EXAMPLES:
            kinds[item["id"]] = item["kind"]
    result = split(kinds)
    out = ROOT / "data/labels/split.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"조정용 {len(result['dev'])}개 · 시험용 {len(result['test'])}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
